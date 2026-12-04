"""Local HTTP + WebSocket server between the window and the core.

Serves the static UI and one token-gated WebSocket at /ws. Requests are
`{"id", "cmd", "args"}` and get `{"id", "ok", "result" | "error"}`; core events
are pushed as `{"event", "data"}`. Binds 127.0.0.1 only.
"""

from __future__ import annotations

import asyncio
import contextlib
import hmac
import json
import logging
import mimetypes
import secrets
from collections.abc import Awaitable, Callable
from http import HTTPStatus
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from websockets.asyncio.server import Server, ServerConnection, serve
from websockets.datastructures import Headers
from websockets.exceptions import ConnectionClosed
from websockets.http11 import Request, Response

log = logging.getLogger(__name__)

WEB_ROOT = Path(__file__).parent / "web"
Command = Callable[..., Awaitable[Any]]

mimetypes.add_type("font/woff2", ".woff2")
mimetypes.add_type("font/ttf", ".ttf")
mimetypes.add_type("text/javascript", ".js")


def _response(status: HTTPStatus, body: bytes, ctype: str) -> Response:
    headers = Headers(
        [
            ("Content-Type", ctype),
            ("Content-Length", str(len(body))),
            ("Cache-Control", "no-store"),
            ("X-Content-Type-Options", "nosniff"),
            (
                "Content-Security-Policy",
                "default-src 'self'; connect-src ws://127.0.0.1:*; img-src 'self' data: blob:; "
                "style-src 'self'; script-src 'self'; font-src 'self'",
            ),
        ]
    )
    return Response(status.value, status.phrase, headers, body)


class Bridge:
    def __init__(
        self,
        commands: dict[str, Command],
        web_root: Path = WEB_ROOT,
        file_lookup: Callable[[str], Path | None] | None = None,
    ) -> None:
        self.commands = commands
        self.file_lookup = file_lookup
        self.web_root = web_root.resolve()
        self.token = secrets.token_urlsafe(32)
        self.port = 0
        self._clients: set[ServerConnection] = set()
        self._server: Server | None = None
        self._sends: set[asyncio.Future[None]] = set()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/#{self.token}"

    async def start(self, port: int = 0) -> None:
        self._server = await serve(
            self._handle, "127.0.0.1", port, process_request=self._http, max_size=16 << 20
        )
        self.port = next(iter(self._server.sockets)).getsockname()[1]

    async def stop(self) -> None:
        if self._server:
            self._server.close()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._server.wait_closed(), 2)

    def _http(self, conn: ServerConnection, req: Request) -> Response | None:
        parts = urlsplit(req.path)
        if parts.path == "/ws":
            token = parse_qs(parts.query).get("t", [""])[0]
            if not hmac.compare_digest(token, self.token):
                return _response(HTTPStatus.FORBIDDEN, b"forbidden", "text/plain")
            return None  # proceed with the websocket handshake
        if parts.path.startswith("/files/"):
            return self._file(parts.path[len("/files/") :], parts.query)
        rel = parts.path.lstrip("/") or "index.html"
        path = (self.web_root / rel).resolve()
        if not path.is_relative_to(self.web_root) or not path.is_file():
            return _response(HTTPStatus.NOT_FOUND, b"not found", "text/plain")
        ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        if ctype.startswith("text/"):
            ctype += "; charset=utf-8"
        return _response(HTTPStatus.OK, path.read_bytes(), ctype)

    def _file(self, file_id: str, query: str) -> Response:
        """A sent/received file, for image previews. Token-gated like the socket."""
        token = parse_qs(query).get("t", [""])[0]
        if not hmac.compare_digest(token, self.token):
            return _response(HTTPStatus.FORBIDDEN, b"forbidden", "text/plain")
        path = self.file_lookup(file_id) if self.file_lookup else None
        if path is None or not path.is_file():
            return _response(HTTPStatus.NOT_FOUND, b"not found", "text/plain")
        ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        if not ctype.startswith("image/") or ctype == "image/svg+xml":
            ctype = "application/octet-stream"  # never render active content
        return _response(HTTPStatus.OK, path.read_bytes(), ctype)

    async def _handle(self, ws: ServerConnection) -> None:
        self._clients.add(ws)
        try:
            async for raw in ws:
                await self._dispatch(ws, raw)
        except ConnectionClosed:
            pass
        finally:
            self._clients.discard(ws)

    async def _dispatch(self, ws: ServerConnection, raw: str | bytes) -> None:
        try:
            msg = json.loads(raw)
            rid, cmd, args = msg.get("id"), msg["cmd"], msg.get("args") or {}
        except (ValueError, KeyError, AttributeError):
            return
        fn = self.commands.get(cmd)
        if fn is None:
            reply = {"id": rid, "ok": False, "error": f"unknown command {cmd}"}
        else:
            try:
                reply = {"id": rid, "ok": True, "result": await fn(**args)}
            except Exception as e:
                log.info("command %s failed: %s", cmd, e)
                reply = {"id": rid, "ok": False, "error": str(e) or type(e).__name__}
        with contextlib.suppress(ConnectionClosed):
            await ws.send(json.dumps(reply))

    def broadcast(self, event: str, data: dict[str, Any]) -> None:
        if not self._clients:
            return
        text = json.dumps({"event": event, "data": data})
        for ws in list(self._clients):
            t = asyncio.ensure_future(self._safe_send(ws, text))
            self._sends.add(t)
            t.add_done_callback(self._sends.discard)

    async def _safe_send(self, ws: ServerConnection, text: str) -> None:
        with contextlib.suppress(ConnectionClosed):
            await ws.send(text)
