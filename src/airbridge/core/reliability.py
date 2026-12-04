"""Reliable message channel over one Link: chunking, selective ACKs, retries, dedupe.

`Channel.send()` returns once the receiver ACKs the message as DELIVERED, or raises
DeliveryFailed after `max_attempts` retransmission rounds. Ordering is handled above
this layer (by the per-contact counter), so messages may complete out of order.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import random
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable

from ..transport.base import Link, LinkClosed
from .chunker import Reassembly, split
from .metrics import Metrics
from .protocol import (
    Ack,
    AckFlag,
    Chunk,
    FrameError,
    Kind,
    ack_for,
    decode_ack,
    decode_chunk,
    encode_ack,
    encode_chunk,
)

log = logging.getLogger(__name__)

Handler = Callable[[Kind, bytes, bytes], Awaitable[AckFlag]]
DONE_KEEP = 4096
REASSEMBLY_TIMEOUT = 30.0
ACK_EVERY = 16


class DeliveryFailed(Exception):
    """The peer did not confirm the message in time."""


class _Out:
    __slots__ = ("acked", "chunks", "contiguous", "event", "final", "sent_notified")

    def __init__(self, chunks: list[Chunk]) -> None:
        self.chunks = chunks
        self.acked: set[int] = set()
        self.contiguous = 0  # acked indexes below this are already in `acked`
        self.event = asyncio.Event()
        self.final: AckFlag | None = None
        self.sent_notified = False


class Channel:
    def __init__(
        self,
        link: Link,
        handler: Handler,
        metrics: Metrics,
        *,
        rto: float = 0.25,
        max_rto: float = 4.0,
        max_attempts: int = 8,
        ack_delay: float = 0.02,
        on_incoming_progress: Callable[[bytes, int, int], None] | None = None,
    ) -> None:
        self.link = link
        self.handler = handler
        self.metrics = metrics
        self.rto = rto
        self.max_rto = max_rto
        self.max_attempts = max_attempts
        self.ack_delay = ack_delay
        self.on_incoming_progress = on_incoming_progress
        self._out: dict[bytes, _Out] = {}
        self._in: dict[bytes, Reassembly] = {}
        self._done: OrderedDict[bytes, AckFlag | None] = OrderedDict()
        self._ack_timers: dict[bytes, asyncio.TimerHandle] = {}
        self._tasks: set[asyncio.Task[None]] = set()
        self._last_sweep = time.monotonic()
        self._closed = asyncio.Event()

    @property
    def closed(self) -> bool:
        return self._closed.is_set()

    async def wait_closed(self) -> None:
        await self._closed.wait()

    # sending -----------------------------------------------------------------

    async def send(
        self,
        kind: Kind,
        msg_id: bytes,
        payload: bytes,
        on_sent: Callable[[], None] | None = None,
        on_progress: Callable[[int, int], None] | None = None,
    ) -> None:
        if self.closed:
            raise LinkClosed()
        if msg_id in self._out:
            raise ValueError("message already in flight on this channel")
        chunks = split(kind, msg_id, payload, self.link.mtu)
        o = _Out(chunks)
        self._out[msg_id] = o
        loop = asyncio.get_running_loop()
        rto = self.rto
        attempt = 0  # rounds that made no progress
        rounds = 0
        try:
            while True:
                pending = [c for c in chunks if c.index not in o.acked] or [chunks[-1]]
                rounds += 1
                if rounds > 1:
                    self.metrics.retries += 1
                    self.metrics.chunks_retransmitted += len(pending)
                for c in pending:
                    await self._tx(encode_chunk(c))
                deadline = loop.time() + rto
                round_start = len(o.acked)
                while o.final is None:
                    remaining = deadline - loop.time()
                    if remaining <= 0:
                        break
                    o.event.clear()
                    before = len(o.acked)
                    try:
                        await asyncio.wait_for(o.event.wait(), remaining)
                    except TimeoutError:
                        break
                    if self.closed:
                        raise LinkClosed()
                    if len(o.acked) > before:  # progress: give the rest time to arrive
                        deadline = loop.time() + rto
                        if on_progress:
                            on_progress(len(o.acked), len(chunks))
                    if on_sent and not o.sent_notified and len(o.acked) == len(chunks):
                        o.sent_notified = True
                        on_sent()
                if o.final is not None and o.final & AckFlag.DELIVERED:
                    if on_progress:
                        on_progress(len(chunks), len(chunks))
                    if on_sent and not o.sent_notified:
                        on_sent()
                    return
                if o.final is not None and o.final & AckFlag.REJECTED:
                    o.final = None
                    o.acked.clear()
                    o.contiguous = 0
                elif len(o.acked) > round_start:
                    continue  # some chunks got through: resend the rest, no penalty
                attempt += 1
                if attempt >= self.max_attempts:
                    raise DeliveryFailed(msg_id.hex())
                rto = min(rto * 2, self.max_rto) * random.uniform(0.8, 1.2)
        finally:
            self._out.pop(msg_id, None)

    async def _tx(self, frame: bytes) -> None:
        if self.closed:
            raise LinkClosed()
        self.metrics.frames_sent += 1
        await self.link.send(frame)

    async def _send_ack(self, msg_id: bytes, ack: Ack) -> None:
        with contextlib.suppress(LinkClosed):
            await self._tx(encode_chunk(Chunk(Kind.ACK, msg_id, 0, 1, encode_ack(ack))))

    # receiving ---------------------------------------------------------------

    async def run(self) -> None:
        """Read frames until the link closes."""
        try:
            while True:
                frame = await self.link.recv()
                self.metrics.frames_received += 1
                try:
                    c = decode_chunk(frame)
                except FrameError:
                    self.metrics.frames_bad += 1
                    continue
                if c.kind == Kind.BYE:
                    break
                self._on_chunk(c)
        except LinkClosed:
            pass
        finally:
            await self.close()

    def _on_chunk(self, c: Chunk) -> None:
        if c.kind == Kind.ACK:
            o = self._out.get(c.msg_id)
            if o is None:
                return
            try:
                ack = decode_ack(c.payload)
            except FrameError:
                self.metrics.frames_bad += 1
                return
            n = len(o.chunks)
            o.acked.update(range(o.contiguous, min(ack.next_expected, n)))
            o.contiguous = max(o.contiguous, min(ack.next_expected, n))
            o.acked.update(i for i in range(ack.base, min(ack.base + 64, n)) if ack.has(i))
            if ack.flags:
                o.final = ack.flags
            o.event.set()
            return
        if c.kind == Kind.PING:
            return

        if c.msg_id in self._done:
            flags = self._done[c.msg_id]
            if flags is not None:  # None: still being handled, stay quiet
                self.metrics.duplicates_dropped += 1
                self._spawn(self._send_ack(c.msg_id, Ack(flags, c.total, c.total, 0)))
            return

        r = self._in.get(c.msg_id)
        try:
            if r is None:
                r = self._in[c.msg_id] = Reassembly(c.kind, c.total)
            new = r.add(c)
        except FrameError:
            self.metrics.frames_bad += 1
            return
        self._maybe_sweep()
        if new and self.on_incoming_progress and c.total >= 8:
            step = max(1, c.total // 50)
            if len(r.parts) % step == 0 or r.complete:
                self.on_incoming_progress(c.msg_id, len(r.parts), c.total)
        if r.complete:
            del self._in[c.msg_id]
            self._cancel_ack_timer(c.msg_id)
            self._done[c.msg_id] = None
            # Tell the sender every chunk arrived ("sent") before the handler finishes.
            self._spawn(self._send_ack(c.msg_id, Ack(AckFlag.NONE, r.total, r.total, 0)))
            self._spawn(self._deliver(c.kind, c.msg_id, r))
        elif new and len(r.parts) % ACK_EVERY == 0:
            self._cancel_ack_timer(c.msg_id)
            self._spawn(self._send_ack(c.msg_id, self._partial_ack(r)))
        elif c.msg_id not in self._ack_timers:
            loop = asyncio.get_running_loop()
            self._ack_timers[c.msg_id] = loop.call_later(
                self.ack_delay, self._delayed_ack, c.msg_id
            )

    def _delayed_ack(self, msg_id: bytes) -> None:
        self._ack_timers.pop(msg_id, None)
        r = self._in.get(msg_id)
        if r is not None and not self.closed:
            self._spawn(self._send_ack(msg_id, self._partial_ack(r)))

    @staticmethod
    def _partial_ack(r: Reassembly) -> Ack:
        return ack_for(r.parts, near=r.last, start=r.contiguous)

    def _cancel_ack_timer(self, msg_id: bytes) -> None:
        t = self._ack_timers.pop(msg_id, None)
        if t:
            t.cancel()

    async def _deliver(self, kind: Kind, msg_id: bytes, r: Reassembly) -> None:
        try:
            flags = await self.handler(kind, msg_id, r.join())
        except Exception:
            log.exception("handler failed")
            flags = AckFlag.REJECTED
        if flags & AckFlag.REJECTED:
            self._done.pop(msg_id, None)  # let a retransmission try again
            await self._send_ack(msg_id, Ack(AckFlag.REJECTED, 0, 1, 0))
            return
        self._done[msg_id] = flags
        while len(self._done) > DONE_KEEP:
            self._done.popitem(last=False)
        await self._send_ack(msg_id, Ack(flags, r.total, r.total, 0))

    def _maybe_sweep(self) -> None:
        now = time.monotonic()
        if now - self._last_sweep < 5:
            return
        self._last_sweep = now
        for mid in [m for m, r in self._in.items() if now - r.updated > REASSEMBLY_TIMEOUT]:
            del self._in[mid]
            self._cancel_ack_timer(mid)

    def _spawn(self, coro: Awaitable[None]) -> None:
        t: asyncio.Task[None] = asyncio.ensure_future(coro)  # type: ignore[arg-type]
        self._tasks.add(t)
        t.add_done_callback(self._tasks.discard)

    async def close(self, bye: bool = False) -> None:
        if self.closed:
            return
        if bye:
            with contextlib.suppress(LinkClosed):
                await self.link.send(encode_chunk(Chunk(Kind.BYE, b"\0" * 8, 0, 1, b"")))
        self._closed.set()
        for t in self._ack_timers.values():
            t.cancel()
        self._ack_timers.clear()
        for o in self._out.values():
            o.event.set()  # wake senders so they see the closed link
        await self.link.close()
