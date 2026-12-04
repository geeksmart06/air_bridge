"""Node: the app's public API. Owns sessions, the outbox, ordering and events.

All methods run on one asyncio loop. The UI (or a test) subscribes to `Event`s.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..buildinfo import version_string
from ..transport.base import RANK, Link, LinkClosed, LocalAdvert, Status, Transport
from ..transport.manager import TransportManager
from . import files
from .crypto import CryptoError, Identity
from .metrics import Metrics
from .peer import PeerSession, State
from .protocol import AckFlag, EnvHeader, EnvType
from .reliability import DeliveryFailed
from .storage import Message, Storage

log = logging.getLogger(__name__)

ORDER_HOLD = 10.0  # seconds a gap is held; covers ~5 back-to-back retries (0.25+0.5+1+2+4 s)
RETRY_DELAY = 2.0
AUTOCONNECT_EVERY = 1.0
YIELD_AFTER = 6.0  # the higher fingerprint connects too if nothing arrived by then
MAX_TEXT = 64 * 1024


@dataclass(frozen=True, slots=True)
class Event:
    type: str
    data: dict[str, Any] = field(default_factory=dict)


class Node:
    def __init__(
        self,
        identity: Identity,
        storage: Storage,
        transports: list[Transport],
        callsign: str,
        *,
        metrics: Metrics | None = None,
        auto_accept: bool = False,
        window: int = 16,
        channel_opts: dict[str, Any] | None = None,
        files_dir: Path | None = None,
        version: str | None = None,
    ) -> None:
        self.identity = identity
        self.version = version if version is not None else version_string()
        self.files_dir = files_dir or Path(tempfile.mkdtemp(prefix="airbridge-files-"))
        self.storage = storage
        self.callsign = callsign
        self.metrics = metrics or Metrics()
        self.auto_accept = auto_accept
        self.window = window
        self.channel_opts = channel_opts or {}
        self.manager = TransportManager(
            transports, self._on_nearby_change, self._on_incoming, self._on_transport_status
        )
        self.sessions: dict[str, PeerSession] = {}  # ready, by fingerprint
        self.pending: set[PeerSession] = set()
        self._listeners: list[Callable[[Event], None]] = []
        self._tasks: set[asyncio.Task[Any]] = set()
        self._kick: dict[str, asyncio.Event] = {}
        self._drainers: dict[str, asyncio.Task[None]] = {}
        self._inflight: set[bytes] = set()
        self._connecting: set[str] = set()
        self._next_try: dict[str, tuple[float, float]] = {}  # fp -> (time, backoff)
        self._held: dict[str, dict[int, Message]] = {}
        self._hold_timers: dict[str, asyncio.TimerHandle] = {}
        self._recv_since_prune = 0
        self._running = False

    @property
    def fingerprint(self) -> str:
        return self.identity.fingerprint

    # events ------------------------------------------------------------------

    def subscribe(self, fn: Callable[[Event], None]) -> Callable[[], None]:
        self._listeners.append(fn)
        return lambda: self._listeners.remove(fn)

    def emit(self, type_: str, **data: Any) -> None:
        ev = Event(type_, data)
        for fn in list(self._listeners):
            try:
                fn(ev)
            except Exception:
                log.exception("listener failed")

    # lifecycle ---------------------------------------------------------------

    async def start(self) -> None:
        self._running = True
        await self.manager.start(LocalAdvert(self.fingerprint, self.callsign))
        self._spawn(self._autoconnect_loop())

    async def stop(self) -> None:
        self._running = False
        for s in list(self.sessions.values()) + list(self.pending):
            await s.close("shutting down")
        for t in list(self._tasks):
            t.cancel()
        for t in list(self._tasks):
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await t
        for h in self._hold_timers.values():
            h.cancel()
        await self.manager.stop()

    # queries -----------------------------------------------------------------

    def nearby(self) -> list[dict[str, Any]]:
        out = []
        for d in self.manager.devices.values():
            j = d.to_json()
            j["paired"] = self.storage.contact(d.fingerprint) is not None
            j["connected"] = d.fingerprint in self.sessions
            out.append(j)
        return out

    def contacts(self) -> list[dict[str, Any]]:
        unread = self.storage.unread()
        return [
            {
                "fp": c.fingerprint,
                "callsign": c.callsign,
                "connected": c.fingerprint in self.sessions,
                "transport": self.sessions[c.fingerprint].transport
                if c.fingerprint in self.sessions
                else None,
                "unread": unread.get(c.fingerprint, 0),
                "last_seen": c.last_seen,
            }
            for c in self.storage.contacts()
        ]

    def messages(self, fp: str, limit: int = 500) -> list[dict[str, Any]]:
        return [m.to_json() for m in self.storage.messages(fp, limit)]

    def diagnostics(self) -> dict[str, Any]:
        return {
            "me": self.fingerprint,
            "version": self.version,
            "transports": {
                k: {"ok": v.ok, "message": v.message} for k, v in self.manager.status.items()
            },
            "links": [
                {
                    "fp": fp,
                    "transport": s.transport,
                    "mtu": s.link.mtu,
                    "rssi": s.link.rssi,
                    "version": s.peer_version,
                }
                for fp, s in self.sessions.items()
            ],
            "outbox": self.storage.outbox_size(),
            "metrics": self.metrics.snapshot(),
        }

    # actions -----------------------------------------------------------------

    async def pair(self, fp: str) -> None:
        """Connect to a nearby device; both sides then get a `pair_request` with the code."""
        link = await self.manager.connect(fp)
        self._start_session(link, initiator=True)

    def confirm_pair(self, fp: str, ok: bool) -> bool:
        for s in self.pending:
            if s.fp == fp and s.state == State.PAIRING and not s.pair_local.done():
                s.pair_local.set_result(ok)
                return True
        return False

    async def send_text(self, fp: str, text: str) -> Message:
        if self.storage.contact(fp) is None:
            raise ValueError("not paired with that device")
        body = text[:MAX_TEXT]
        ctr = self.storage.next_send_ctr(fp)
        m = self.storage.add_message(os.urandom(8), fp, "out", "text", body, ctr, "queued")
        self.storage.enqueue(m.msg_id, fp)
        self.emit("message", message=m.to_json())
        self._kick_drain(fp)
        return m

    async def send_file(self, fp: str, name: str, data: bytes) -> Message:
        if self.storage.contact(fp) is None:
            raise ValueError("not paired with that device")
        meta = files.meta_for(name, data)
        mid = os.urandom(8)
        path = files.store(self.files_dir / "sent", mid.hex(), meta, data)
        ctr = self.storage.next_send_ctr(fp)
        m = self.storage.add_message(mid, fp, "out", "file", meta.to_json(path), ctr, "queued")
        self.storage.enqueue(mid, fp)
        self.emit("message", message=m.to_json())
        self._kick_drain(fp)
        return m

    async def set_callsign(self, callsign: str) -> None:
        self.callsign = callsign
        if self._running:
            await self.manager.update(LocalAdvert(self.fingerprint, callsign))

    async def forget(self, fp: str) -> None:
        s = self.sessions.get(fp)
        self.storage.forget_contact(fp)
        if s:
            await s.close("forgotten")
        self.emit("contacts", contacts=self.contacts())

    def mark_read(self, fp: str) -> None:
        self.storage.mark_read(fp)

    # sessions ----------------------------------------------------------------

    def _on_incoming(self, link: Link) -> None:
        if self._running:
            self._start_session(link, initiator=False)

    def _start_session(self, link: Link, initiator: bool) -> PeerSession:
        s = PeerSession(self, link, initiator)
        self.pending.add(s)
        self._spawn(s.run())
        return s

    def _session_key(self, s: PeerSession) -> tuple[int, str]:
        # Both ends compute the same key, so they agree which duplicate link survives.
        return (RANK[s.transport], s.initiator_fp)

    def _on_ready(self, s: PeerSession) -> bool:
        assert s.fp
        old = self.sessions.get(s.fp)
        if old is not None and old is not s:
            if self._session_key(s) >= self._session_key(old):
                self._spawn(s.close("duplicate link"))
                return False
            if old.transport != s.transport:
                self.metrics.transport_switches += 1
            self._spawn(old.close("replaced by a better link"))
        self.pending.discard(s)
        self.sessions[s.fp] = s
        self._next_try.pop(s.fp, None)
        self.storage.touch_contact(s.fp, s.transport, s.peer_name or None)
        self.emit("peer_up", fp=s.fp, callsign=s.peer_name, transport=s.transport)
        if s.peer_version != self.version:
            theirs = s.peer_version or "an older build"
            log.warning("version mismatch with %s: %s vs %s", s.fp, self.version, theirs)
            self.emit("version_mismatch", fp=s.fp, mine=self.version, theirs=theirs)
        self._kick_drain(s.fp)
        return True

    def _on_closed(self, s: PeerSession) -> None:
        self.pending.discard(s)
        if s.fp and self.sessions.get(s.fp) is s:
            del self.sessions[s.fp]
            self.emit("peer_down", fp=s.fp, reason=s.close_reason)
            self._kick_drain(s.fp)  # lets the drainer notice and exit

    def _on_pair_request(self, s: PeerSession) -> None:
        self.emit("pair_request", fp=s.fp, callsign=s.peer_name, code=s.sas, initiator=s.initiator)
        if self.auto_accept:
            s.pair_local.set_result(True)

    def _on_paired(self, s: PeerSession) -> None:
        self.emit("paired", fp=s.fp, callsign=s.peer_name)
        self.emit("contacts", contacts=self.contacts())

    def _on_pair_failed(self, s: PeerSession, reason: str) -> None:
        self.emit("pair_failed", fp=s.fp, reason=reason)

    def _on_nearby_change(self) -> None:
        self.emit("nearby", devices=self.nearby())

    def _on_transport_status(self, st: Status) -> None:
        self.emit("transport_status", transport=st.transport, ok=st.ok, message=st.message)

    async def _autoconnect_loop(self) -> None:
        while self._running:
            now = time.monotonic()
            for fp, d in list(self.manager.devices.items()):
                if fp in self._connecting or self.storage.contact(fp) is None:
                    continue
                cur = self.sessions.get(fp)
                if cur is not None and RANK[cur.transport] <= d.best_rank():
                    continue
                if any(s.fp == fp for s in self.pending):
                    continue
                if self.fingerprint > fp and now - d.first_seen < YIELD_AFTER:
                    continue  # the lower fingerprint dials first
                at, _ = self._next_try.get(fp, (0.0, 0.0))
                if now < at:
                    continue
                self._spawn(self._dial(fp, RANK[cur.transport] - 1 if cur else 99))
            await asyncio.sleep(AUTOCONNECT_EVERY)

    async def _dial(self, fp: str, max_rank: int) -> None:
        self._connecting.add(fp)
        try:
            link = await self.manager.connect(fp, max_rank)
            self._start_session(link, initiator=True)
        except (LinkClosed, OSError) as e:
            log.info("dial %s failed: %s", fp, e)
        finally:
            self._connecting.discard(fp)
        # Back off until a session is ready (_on_ready clears this).
        _, backoff = self._next_try.get(fp, (0.0, 1.0))
        self._next_try[fp] = (time.monotonic() + backoff, min(backoff * 2, 30.0))

    # outbox ------------------------------------------------------------------

    def _kick_drain(self, fp: str) -> None:
        ev = self._kick.setdefault(fp, asyncio.Event())
        ev.set()
        if fp in self.sessions and (fp not in self._drainers or self._drainers[fp].done()):
            self._drainers[fp] = self._spawn(self._drain(fp))

    async def _drain(self, fp: str) -> None:
        sem = asyncio.Semaphore(self.window)
        kick = self._kick.setdefault(fp, asyncio.Event())
        while self._running:
            s = self.sessions.get(fp)
            if s is None:
                return
            kick.clear()
            for m in self.storage.outbox(fp):
                if m.msg_id in self._inflight:
                    continue
                await sem.acquire()
                if self.sessions.get(fp) is not s:
                    sem.release()
                    break
                self._inflight.add(m.msg_id)
                self._spawn(self._send_one(s, m, sem))
            await kick.wait()

    async def _send_one(self, s: PeerSession, m: Message, sem: asyncio.Semaphore) -> None:
        t0 = time.monotonic()
        self.metrics.messages_sent += 1
        try:
            plaintext = self._plaintext(m)
        except (OSError, files.FileError, ValueError) as e:
            log.warning("cannot send %s: %s", m.msg_id.hex(), e)
            self.storage.dequeue(m.msg_id)
            self._set_status(m, "failed")
            self._inflight.discard(m.msg_id)
            sem.release()
            return
        last = [0]

        def progress(done: int, total: int) -> None:
            if total > 1 and (done == total or done - last[0] >= max(1, total // 50)):
                last[0] = done
                self.emit(
                    "progress",
                    id=m.msg_id.hex(),
                    contact=m.contact,
                    dir="out",
                    done=done,
                    total=total,
                )

        try:
            await s.send_message(m, plaintext, lambda: self._set_status(m, "sent"), progress)
        except (DeliveryFailed, LinkClosed, CryptoError) as e:
            self.metrics.messages_failed += 1
            self.storage.bump_attempt(m.msg_id)
            log.info("send %s failed (%s); will retry", m.msg_id.hex(), type(e).__name__)
            asyncio.get_running_loop().call_later(RETRY_DELAY, self._kick_drain, m.contact)
        else:
            self.metrics.messages_delivered += 1
            self.metrics.record_latency((time.monotonic() - t0) * 1000)
            self.storage.dequeue(m.msg_id)
            self._set_status(m, "delivered")
        finally:
            self._inflight.discard(m.msg_id)
            sem.release()

    def _plaintext(self, m: Message) -> bytes:
        if m.kind == "text":
            return (m.body or "").encode()
        d = json.loads(m.body or "{}")
        data = Path(d["path"]).read_bytes()
        meta = files.FileMeta(d["name"], d["size"], d["sha256"], d["mime"])
        if len(data) != meta.size:
            raise files.FileError("the file changed on disk")
        return files.pack(meta, data)

    def _on_incoming_progress(self, s: PeerSession, mid: bytes, have: int, total: int) -> None:
        if s.fp and s.state == State.READY:
            self.emit("progress", id=mid.hex(), contact=s.fp, dir="in", done=have, total=total)

    def _set_status(self, m: Message, status: str) -> None:
        cur = self.storage.message(m.msg_id)
        if cur is None or cur.status == "delivered":
            return
        self.storage.set_status(m.msg_id, status)
        self.emit("status", id=m.msg_id.hex(), contact=m.contact, status=status)

    # receiving ---------------------------------------------------------------

    async def _on_envelope(self, s: PeerSession, hdr: EnvHeader, pt: bytes) -> AckFlag:
        fp = s.fp
        assert fp
        if self.storage.contact(fp) is None:
            return AckFlag.REJECTED
        if hdr.type not in (EnvType.TEXT, EnvType.FILE_OFFER):
            return AckFlag.DELIVERED  # unknown to this version: accept and ignore
        if self.storage.seen(fp, hdr.msg_id):
            self.metrics.duplicates_dropped += 1
            return AckFlag.DELIVERED
        if hdr.type == EnvType.TEXT:
            kind = "text"
            try:
                body = pt.decode()
            except UnicodeDecodeError:
                return AckFlag.REJECTED
        else:
            kind = "file"
            try:
                meta, data = files.unpack(pt)
                path = files.store(self.files_dir / "received", hdr.msg_id.hex(), meta, data)
            except (files.FileError, OSError) as e:
                log.warning("rejected file from %s: %s", fp, e)
                return AckFlag.REJECTED
            body = meta.to_json(path)
        m = self.storage.add_message(
            hdr.msg_id, fp, "in", kind, body, hdr.ctr, "delivered", created_at=hdr.sent_at
        )
        self.storage.mark_seen(fp, hdr.msg_id)
        self.metrics.messages_received += 1
        self._recv_since_prune += 1
        if self._recv_since_prune >= 500:
            self._recv_since_prune = 0
            self.storage.prune_seen()
        self._order(fp, m)
        return AckFlag.DELIVERED

    def _order(self, fp: str, m: Message) -> None:
        expected = self.storage.recv_ctr(fp) + 1
        if m.ctr < expected:  # late, or the peer re-paired and restarted its counter
            self._release(m)
            return
        held = self._held.setdefault(fp, {})
        held[m.ctr] = m
        nxt = expected
        while nxt in held:
            self._release(held.pop(nxt))
            nxt += 1
        self.storage.set_recv_ctr(fp, nxt - 1)
        t = self._hold_timers.pop(fp, None)
        if t:
            t.cancel()
        if held:
            loop = asyncio.get_running_loop()
            self._hold_timers[fp] = loop.call_later(ORDER_HOLD, self._flush_held, fp)

    def _flush_held(self, fp: str) -> None:
        self._hold_timers.pop(fp, None)
        held = self._held.pop(fp, {})
        for ctr in sorted(held):
            self._release(held[ctr])
        if held:
            self.storage.set_recv_ctr(fp, max(held))

    def _release(self, m: Message) -> None:
        self.storage.bump_sort_key(m.msg_id)
        self.emit("message", message=m.to_json())

    # util --------------------------------------------------------------------

    def _spawn(self, coro: Any) -> asyncio.Task[Any]:
        t = asyncio.ensure_future(coro)
        self._tasks.add(t)
        t.add_done_callback(self._tasks.discard)
        return t
