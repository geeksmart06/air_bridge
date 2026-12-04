"""Wires storage, identity, Node and the UI bridge; opens the native window.

The asyncio loop runs in a background thread; pywebview owns the main thread
(Cocoa requires it).
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import contextlib
import json
import logging
import subprocess
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .config import Profile
from .core.crypto import Identity
from .core.identity import load_identity
from .core.node import Event, Node
from .core.storage import Storage
from .transport.base import Transport
from .ui.bridge import Bridge
from .ui.notify import Notifier

log = logging.getLogger(__name__)

MAX_CALLSIGN = 24


def clean_callsign(name: str) -> str:
    name = " ".join(str(name).split())[:MAX_CALLSIGN]
    if not name:
        raise ValueError("pick a callsign")
    return name


class App:
    def __init__(
        self,
        profile: Profile,
        make_transports: Callable[[], list[Transport]],
        identity: Identity | None = None,
        storage: Storage | None = None,
    ) -> None:
        self.profile = profile
        self.make_transports = make_transports
        self.storage = storage or Storage(profile.db)
        if identity is None:
            identity, self.key_store = load_identity(profile.name, profile.root)
        else:
            self.key_store = "memory"
        self.identity = identity
        self.node: Node | None = None
        self.bridge = Bridge(self._commands(), file_lookup=self._file_path)
        self.notifier = Notifier()
        self.focused = True
        self._starting: asyncio.Future[None] | None = None

    async def start(self, port: int = 0) -> None:
        await self.bridge.start(port)
        callsign = self.storage.get_setting("callsign")
        if callsign:
            # Radios can take seconds to come up; the window shouldn't wait for them.
            self._starting = asyncio.ensure_future(self._start_node(callsign))

    async def stop(self) -> None:
        if self._starting and not self._starting.done():
            with contextlib.suppress(Exception):
                await self._starting
        if self.node:
            await self.node.stop()
        await self.bridge.stop()
        self.storage.close()

    async def _start_node(self, callsign: str) -> None:
        node = Node(
            self.identity,
            self.storage,
            self.make_transports(),
            callsign,
            files_dir=self.profile.files,
        )
        node.subscribe(self._forward)
        self.node = node  # visible to commands now; transports report in as they start
        await node.start()
        self.bridge.broadcast("contacts", {"contacts": node.contacts()})

    def _forward(self, ev: Event) -> None:
        self.bridge.broadcast(ev.type, ev.data)
        if ev.type == "message" and ev.data["message"]["dir"] == "in" and not self.focused:
            m = ev.data["message"]
            c = self.storage.contact(m["contact"])
            who = c.callsign if c else m["contact"][:6]
            text = m["body"] if m["kind"] == "text" else f"sent a file: {_file_name(m['body'])}"
            self.notifier.notify(who, text)

    def _file_path(self, file_id: str) -> Path | None:
        try:
            m = self.storage.message(bytes.fromhex(file_id))
        except ValueError:
            return None
        if m is None or m.kind != "file" or not m.body:
            return None
        return Path(json.loads(m.body)["path"])

    def _need_node(self) -> Node:
        if self.node is None:
            if self.storage.get_setting("callsign"):
                raise RuntimeError("still warming up. try again in a moment.")
            raise RuntimeError("pick a callsign first")
        return self.node

    # commands from the UI ----------------------------------------------------

    def _commands(self) -> dict[str, Callable[..., Any]]:
        return {
            "hello": self.c_hello,
            "set_callsign": self.c_set_callsign,
            "set_theme": self.c_set_theme,
            "pair": self.c_pair,
            "confirm_pair": self.c_confirm_pair,
            "send": self.c_send,
            "messages": self.c_messages,
            "mark_read": self.c_mark_read,
            "forget": self.c_forget,
            "export_history": self.c_export,
            "clear_history": self.c_clear,
            "diagnostics": self.c_diag,
            "send_file": self.c_send_file,
            "reveal": self.c_reveal,
            "focus": self.c_focus,
        }

    async def c_hello(self) -> dict[str, Any]:
        n = self.node
        return {
            "callsign": self.storage.get_setting("callsign"),
            "theme": self.storage.get_setting("theme", "dark"),
            "fp": self.identity.fingerprint,
            "nearby": n.nearby() if n else [],
            "contacts": n.contacts() if n else [],
            "links": {fp: s.transport for fp, s in n.sessions.items()} if n else {},
            "transports": {
                k: {"ok": v.ok, "message": v.message} for k, v in n.manager.status.items()
            }
            if n
            else {},
        }

    async def c_set_callsign(self, callsign: str) -> str:
        name = clean_callsign(callsign)
        self.storage.set_setting("callsign", name)
        if self.node is None:
            await self._start_node(name)
        else:
            await self.node.set_callsign(name)
        return name

    async def c_set_theme(self, theme: str) -> str:
        if theme not in ("dark", "light"):
            raise ValueError("theme is dark or light")
        self.storage.set_setting("theme", theme)
        return theme

    async def c_pair(self, fp: str) -> None:
        await self._need_node().pair(fp)

    async def c_confirm_pair(self, fp: str, ok: bool) -> bool:
        return self._need_node().confirm_pair(fp, bool(ok))

    async def c_send(self, fp: str, text: str) -> dict[str, Any]:
        text = str(text).strip()
        if not text:
            raise ValueError("nothing to send")
        return (await self._need_node().send_text(fp, text)).to_json()

    async def c_messages(self, fp: str) -> list[dict[str, Any]]:
        return self._need_node().messages(fp)

    async def c_mark_read(self, fp: str) -> None:
        self._need_node().mark_read(fp)

    async def c_forget(self, fp: str) -> None:
        await self._need_node().forget(fp)

    async def c_export(self) -> str:
        return self.storage.export_history()

    async def c_clear(self) -> None:
        self.storage.clear_history()

    async def c_diag(self) -> dict[str, Any]:
        d = self._need_node().diagnostics()
        d["key_store"] = self.key_store
        return d

    async def c_send_file(self, fp: str, name: str, data: str) -> dict[str, Any]:
        try:
            raw = base64.b64decode(data, validate=True)
        except (binascii.Error, ValueError) as e:
            raise ValueError("couldn't read that file") from e
        return (await self._need_node().send_file(fp, name, raw)).to_json()

    async def c_reveal(self, id: str) -> None:
        path = self._file_path(id)
        if path is None or not path.exists():
            raise ValueError("that file is gone")
        if sys.platform == "darwin":
            cmd = ["open", "-R", str(path)]
        elif sys.platform == "win32":
            cmd = ["explorer", f"/select,{path}"]
        else:
            cmd = ["xdg-open", str(path.parent)]
        subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    async def c_focus(self, focused: bool) -> None:
        self.focused = bool(focused)


def _file_name(body: str) -> str:
    try:
        return str(json.loads(body)["name"])
    except (ValueError, KeyError, TypeError):
        return "a file"


def run_app(app: App, window: bool = True, port: int = 0) -> None:
    """Start the backend thread, then the window (or block printing the URL)."""
    loop = asyncio.new_event_loop()
    ready = threading.Event()
    stop = asyncio.Event()

    async def main() -> None:
        await app.start(port)
        ready.set()
        await stop.wait()
        await app.stop()

    def worker() -> None:
        asyncio.set_event_loop(loop)
        loop.run_until_complete(main())

    t = threading.Thread(target=worker, name="airbridge-core", daemon=True)
    t.start()
    ready.wait(15)
    try:
        if window:
            import webview

            webview.settings["ALLOW_DOWNLOADS"] = True  # history export
            webview.create_window(
                "airbridge",
                app.bridge.url,
                width=980,
                height=720,
                min_size=(560, 480),
                background_color="#191A14",
            )
            webview.start()
        else:
            print(f"open {app.bridge.url}", flush=True)
            t.join()
    except KeyboardInterrupt:
        pass
    finally:
        loop.call_soon_threadsafe(stop.set)
        t.join(5)
