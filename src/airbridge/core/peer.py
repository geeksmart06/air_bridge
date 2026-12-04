"""One connection to one peer: handshake -> auth -> (pairing) -> ready -> closed."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
from collections.abc import Callable
from enum import Enum
from typing import TYPE_CHECKING

from ..transport.base import Link, LinkClosed
from .crypto import CryptoError, Handshake, HandshakeResult, ReplayError, Session, fingerprint
from .protocol import AckFlag, EnvHeader, EnvType, Kind
from .reliability import Channel, DeliveryFailed
from .storage import Message, now_ms

if TYPE_CHECKING:
    from .node import Node

log = logging.getLogger(__name__)

HANDSHAKE_TIMEOUT = 20.0
PAIR_TIMEOUT = 60.0
READY_WAIT = 5.0


class State(Enum):
    HANDSHAKE = "handshake"
    PAIRING = "pairing"
    READY = "ready"
    CLOSED = "closed"


class PeerSession:
    def __init__(self, node: Node, link: Link, initiator: bool) -> None:
        self.node = node
        self.link = link
        self.transport = link.transport
        self.initiator = initiator
        self.channel = Channel(
            link,
            self._on_message,
            node.metrics,
            on_incoming_progress=lambda mid, have, total: node._on_incoming_progress(
                self, mid, have, total
            ),
            **node.channel_opts,
        )
        self.hs = Handshake(node.identity, node.callsign, initiator, node.version)
        self.result: HandshakeResult | None = None
        self.session: Session | None = None
        self.fp: str | None = None
        self.peer_name = ""
        self.peer_version = ""
        self.state = State.HANDSHAKE
        self.close_reason = ""
        loop = asyncio.get_running_loop()
        self._keys = asyncio.Event()
        self._ready = asyncio.Event()
        self._failed: asyncio.Future[Exception] = loop.create_future()
        self._auth: asyncio.Future[bytes] = loop.create_future()
        self._pair_remote: asyncio.Future[bool] = loop.create_future()
        self.pair_local: asyncio.Future[bool] = loop.create_future()
        self._hello_task: asyncio.Task[None] | None = None
        self._tasks: set[asyncio.Task[None]] = set()

    @property
    def sas(self) -> str | None:
        return self.result.sas if self.result else None

    @property
    def initiator_fp(self) -> str:
        return self.node.identity.fingerprint if self.initiator else (self.fp or "")

    # lifecycle ---------------------------------------------------------------

    async def run(self) -> None:
        reader = asyncio.create_task(self.channel.run())
        try:
            await asyncio.wait_for(self._establish(), HANDSHAKE_TIMEOUT)
            assert self.fp and self.result
            if self.node.storage.contact(self.fp) is None and not await self._pair():
                return
            self.state = State.READY
            self._ready.set()
            if not self.node._on_ready(self):
                return
            await self.channel.wait_closed()
        except (CryptoError, TimeoutError, DeliveryFailed, LinkClosed) as e:
            self.close_reason = self.close_reason or f"{type(e).__name__}: {e}"
            log.info("session ended: %s", self.close_reason)
        finally:
            self.state = State.CLOSED
            await self.channel.close(bye=True)
            reader.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await reader
            for t in list(self._tasks):
                t.cancel()
            self.node._on_closed(self)

    async def close(self, reason: str = "") -> None:
        self.close_reason = self.close_reason or reason
        await self.channel.close(bye=True)

    async def _establish(self) -> None:
        if self.initiator:
            self._hello_task = self._spawn(self._send_hello(self.hs.start()))
        waiter = asyncio.ensure_future(self._keys.wait())
        done, _ = await asyncio.wait(
            {waiter, self._failed, asyncio.ensure_future(self.channel.wait_closed())},
            return_when=asyncio.FIRST_COMPLETED,
        )
        if self._failed in done:
            raise self._failed.result()
        if waiter not in done:
            raise LinkClosed()
        assert self.result
        if self.initiator and self._hello_task:
            await self._hello_task  # responder must hold m3 before it can open our AUTH
        await self.send_env(EnvType.AUTH, self.result.auth_payload(self.node.identity))
        sig = await self._wait(self._auth, HANDSHAKE_TIMEOUT)
        if not self.result.check_auth(sig):
            self.node.metrics.auth_failures += 1
            raise CryptoError("peer failed to prove its identity")

    async def _pair(self) -> bool:
        assert self.fp and self.result
        self.state = State.PAIRING
        self.node._on_pair_request(self)
        try:
            ok = await self._wait(self.pair_local, PAIR_TIMEOUT)
            await self.send_env(EnvType.PAIR_CONFIRM, b"\x01" if ok else b"\x00")
            if not ok:
                self.close_reason = "you said no"
                return False
            if not await self._wait(self._pair_remote, PAIR_TIMEOUT):
                self.close_reason = "they said no"
                return False
        except TimeoutError:
            self.close_reason = "no answer"
            return False
        except LinkClosed:
            self.close_reason = "the link dropped"
            raise
        finally:
            if self.close_reason:
                self.node._on_pair_failed(self, self.close_reason)
        self.node.storage.add_contact(self.result.peer_id_pub, self.fp, self.peer_name)
        self.node._on_paired(self)
        return True

    async def _wait[T](self, fut: asyncio.Future[T], timeout: float) -> T:
        closed = asyncio.ensure_future(self.channel.wait_closed())
        try:
            done, _ = await asyncio.wait(
                {fut, closed}, timeout=timeout, return_when=asyncio.FIRST_COMPLETED
            )
        finally:
            closed.cancel()
        if fut in done:
            return fut.result()
        if closed in done:
            raise LinkClosed()
        raise TimeoutError()

    # sending -----------------------------------------------------------------

    async def _send_hello(self, msg: bytes) -> None:
        await self.channel.send(Kind.HELLO, os.urandom(8), msg)

    async def send_env(
        self,
        typ: EnvType,
        plaintext: bytes,
        msg_id: bytes | None = None,
        ctr: int = 0,
        sent_at: int | None = None,
        on_sent: Callable[[], None] | None = None,
        on_progress: Callable[[int, int], None] | None = None,
    ) -> None:
        if self.session is None:
            raise LinkClosed()
        mid = msg_id or os.urandom(8)
        env = self.session.seal(typ, mid, ctr, sent_at or now_ms(), plaintext)
        await self.channel.send(Kind.DATA, mid, env, on_sent, on_progress)

    async def send_message(
        self,
        m: Message,
        plaintext: bytes,
        on_sent: Callable[[], None] | None = None,
        on_progress: Callable[[int, int], None] | None = None,
    ) -> None:
        typ = EnvType.TEXT if m.kind == "text" else EnvType.FILE_OFFER
        await self.send_env(typ, plaintext, m.msg_id, m.ctr, m.created_at, on_sent, on_progress)

    # receiving ---------------------------------------------------------------

    async def _on_message(self, kind: Kind, msg_id: bytes, payload: bytes) -> AckFlag:
        if kind == Kind.HELLO:
            return self._on_hello(payload)
        if self.session is None:
            return AckFlag.REJECTED
        try:
            hdr, pt = self.session.open(payload)
        except ReplayError:
            self.node.metrics.replays_rejected += 1
            return AckFlag.REJECTED
        except CryptoError:
            self.node.metrics.frames_bad += 1
            return AckFlag.REJECTED
        if hdr.type == EnvType.AUTH:
            if not self._auth.done():
                self._auth.set_result(pt)
            return AckFlag.DELIVERED
        if hdr.type == EnvType.PAIR_CONFIRM:
            if not self._pair_remote.done():
                self._pair_remote.set_result(pt == b"\x01")
            return AckFlag.DELIVERED
        if not self._ready.is_set():
            try:
                await asyncio.wait_for(self._ready.wait(), READY_WAIT)
            except TimeoutError:
                return AckFlag.REJECTED
        return await self.node._on_envelope(self, hdr, pt)

    def _on_hello(self, payload: bytes) -> AckFlag:
        if self.result is not None:
            return AckFlag.DELIVERED  # late duplicate
        try:
            reply = self.hs.receive(payload)
        except CryptoError as e:
            if not self._failed.done():
                self._failed.set_result(e)
            return AckFlag.REJECTED
        if self.hs.result is not None:
            self.result = self.hs.result
            self.session = Session(self.result)
            self.fp = fingerprint(self.result.peer_id_pub)
            self.peer_name = self.result.peer_name
            self.peer_version = self.result.peer_version
            if self.fp == self.node.identity.fingerprint:
                self._failed.set_result(CryptoError("connected to myself"))
                return AckFlag.REJECTED
            self._keys.set()
        if reply is not None:
            t = self._spawn(self._send_hello(reply))
            if self.initiator:
                self._hello_task = t
        return AckFlag.DELIVERED

    def _spawn(self, coro: object) -> asyncio.Task[None]:
        t: asyncio.Task[None] = asyncio.ensure_future(coro)  # type: ignore[arg-type]
        self._tasks.add(t)
        t.add_done_callback(self._tasks.discard)
        t.add_done_callback(self._hello_done)
        return t

    def _hello_done(self, t: asyncio.Task[None]) -> None:
        if t.cancelled() or self._failed.done():
            return
        exc = t.exception()
        if exc is not None:
            self._failed.set_result(exc if isinstance(exc, Exception) else LinkClosed())

    def __repr__(self) -> str:
        return f"<PeerSession {self.fp} {self.transport} {self.state.value}>"


__all__ = ["EnvHeader", "PeerSession", "State"]
