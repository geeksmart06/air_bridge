"""In-memory transport for tests, bench, and two nodes in one process.

`LoopbackHub` simulates a radio: loss, latency jitter (which reorders frames), MTU.
"""

from __future__ import annotations

import asyncio
import itertools
import random
from dataclasses import dataclass

from .base import (
    Discovered,
    EventSink,
    Incoming,
    LinkClosed,
    LocalAdvert,
    Lost,
    PeerAddr,
    TransportName,
)

_ids = itertools.count(1)


@dataclass
class LinkConditions:
    loss: float = 0.0  # probability a frame is dropped
    latency: tuple[float, float] = (0.0, 0.0)  # uniform delay range in seconds
    mtu: int = 185
    rssi: int = -55


class LoopbackHub:
    def __init__(self, conditions: LinkConditions | None = None, seed: int | None = None) -> None:
        self.cond = conditions or LinkConditions()
        self.rng = random.Random(seed)
        self.nodes: dict[int, LoopbackTransport] = {}
        self.frames_dropped = 0

    def register(self, t: LoopbackTransport) -> None:
        for other in self.nodes.values():
            other._announce(t)
            t._announce(other)
        self.nodes[t.id] = t

    def unregister(self, t: LoopbackTransport) -> None:
        self.nodes.pop(t.id, None)
        for other in self.nodes.values():
            if other._sink and t.me:
                other._sink(Lost(t.me.fingerprint, "loopback"))


class LoopbackLink:
    transport: TransportName = "loopback"

    def __init__(self, hub: LoopbackHub) -> None:
        self.hub = hub
        self.mtu = hub.cond.mtu
        self._q: asyncio.Queue[bytes | None] = asyncio.Queue()
        self.peer: LoopbackLink | None = None
        self._closed = False

    @property
    def rssi(self) -> int | None:
        return self.hub.cond.rssi

    @property
    def closed(self) -> bool:
        return self._closed

    async def send(self, frame: bytes) -> None:
        if self._closed or self.peer is None or self.peer._closed:
            raise LinkClosed()
        if len(frame) > self.mtu:
            raise ValueError(f"frame {len(frame)} > mtu {self.mtu}")
        c = self.hub.cond
        if c.loss and self.hub.rng.random() < c.loss:
            self.hub.frames_dropped += 1
            return
        delay = self.hub.rng.uniform(*c.latency) if c.latency[1] else 0.0
        peer = self.peer
        if delay:
            asyncio.get_running_loop().call_later(delay, peer._deliver, bytes(frame))
        else:
            peer._deliver(bytes(frame))
        await asyncio.sleep(0)

    def _deliver(self, frame: bytes) -> None:
        if not self._closed:
            self._q.put_nowait(frame)

    async def recv(self) -> bytes:
        if self._closed:
            raise LinkClosed()
        f = await self._q.get()
        if f is None:
            raise LinkClosed()
        return f

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._q.put_nowait(None)
        if self.peer and not self.peer._closed:
            await self.peer.close()


class LoopbackTransport:
    name: TransportName = "loopback"

    def __init__(self, hub: LoopbackHub) -> None:
        self.hub = hub
        self.id = next(_ids)
        self.me: LocalAdvert | None = None
        self._sink: EventSink | None = None
        self.links: list[LoopbackLink] = []

    def _announce(self, other: LoopbackTransport) -> None:
        if self._sink and other.me:
            self._sink(
                Discovered(
                    other.me.fingerprint,
                    other.me.callsign,
                    PeerAddr("loopback", other.id),
                    self.hub.cond.rssi,
                )
            )

    async def start(self, me: LocalAdvert, sink: EventSink) -> None:
        self.me = me
        self._sink = sink
        self.hub.register(self)

    async def update(self, me: LocalAdvert) -> None:
        self.me = me
        for other in self.hub.nodes.values():
            if other is not self:
                other._announce(self)

    async def stop(self) -> None:
        self.hub.unregister(self)
        for link in self.links:
            await link.close()

    async def connect(self, addr: PeerAddr) -> LoopbackLink:
        other = self.hub.nodes.get(addr.key)
        if other is None or other._sink is None:
            raise LinkClosed("peer gone")
        a, b = LoopbackLink(self.hub), LoopbackLink(self.hub)
        a.peer, b.peer = b, a
        self.links.append(a)
        other.links.append(b)
        other._sink(Incoming(b))
        return a

    async def drop_links(self) -> None:
        """Test helper: cut every live link (like walking out of range)."""
        for link in list(self.links):
            await link.close()
        self.links.clear()
