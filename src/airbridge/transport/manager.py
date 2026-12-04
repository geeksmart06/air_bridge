"""Merges discovery from every transport and picks the best link per peer."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from .base import (
    RANK,
    Discovered,
    Incoming,
    Link,
    LinkClosed,
    LocalAdvert,
    Lost,
    PeerAddr,
    Status,
    Transport,
    TransportEvent,
)

log = logging.getLogger(__name__)


@dataclass
class NearbyDevice:
    fingerprint: str
    callsign: str
    addrs: dict[str, PeerAddr] = field(default_factory=dict)
    rssi: int | None = None
    first_seen: float = field(default_factory=time.monotonic)
    last_seen: float = field(default_factory=time.monotonic)

    def best_rank(self) -> int:
        return min((RANK[t] for t in self.addrs), default=99)

    def to_json(self) -> dict[str, Any]:
        return {
            "fp": self.fingerprint,
            "callsign": self.callsign,
            "transports": sorted(self.addrs, key=RANK.__getitem__),
            "rssi": self.rssi,
        }


class TransportManager:
    def __init__(
        self,
        transports: list[Transport],
        on_change: Callable[[], None],
        on_incoming: Callable[[Link], None],
        on_status: Callable[[Status], None] = lambda s: None,
    ) -> None:
        self.transports = {t.name: t for t in transports}
        self.devices: dict[str, NearbyDevice] = {}
        self.status: dict[str, Status] = {}
        self._on_change = on_change
        self._on_incoming = on_incoming
        self._on_status = on_status
        self._me: LocalAdvert | None = None

    async def start(self, me: LocalAdvert) -> None:
        self._me = me

        async def one(t: Transport) -> None:
            try:
                await t.start(me, self._sink)
            except Exception as e:  # one broken transport must not stop the others
                log.exception("transport %s failed to start", t.name)
                self._sink(Status(t.name, False, f"{t.name} unavailable: {e}"))

        # In parallel: a slow bluetooth probe must not delay wi-fi.
        await asyncio.gather(*(one(t) for t in self.transports.values()))

    async def update(self, me: LocalAdvert) -> None:
        """New callsign: re-advertise on every transport that supports it."""
        self._me = me
        for t in self.transports.values():
            upd = getattr(t, "update", None)
            if upd is not None:
                try:
                    await upd(me)
                except Exception:
                    log.exception("transport %s failed to update", t.name)

    async def stop(self) -> None:
        for t in self.transports.values():
            try:
                await t.stop()
            except Exception:
                log.exception("transport %s failed to stop", t.name)

    def _sink(self, ev: TransportEvent) -> None:
        if isinstance(ev, Discovered):
            if self._me and ev.fingerprint == self._me.fingerprint:
                return
            d = self.devices.get(ev.fingerprint)
            if d is None:
                d = self.devices[ev.fingerprint] = NearbyDevice(ev.fingerprint, ev.callsign)
            d.callsign = ev.callsign or d.callsign
            d.addrs[ev.addr.transport] = ev.addr
            if ev.rssi is not None:
                d.rssi = ev.rssi if d.rssi is None else round(0.7 * d.rssi + 0.3 * ev.rssi)
            d.last_seen = time.monotonic()
            self._on_change()
        elif isinstance(ev, Lost):
            d = self.devices.get(ev.fingerprint)
            if d and d.addrs.pop(ev.transport, None) is not None:
                if not d.addrs:
                    del self.devices[ev.fingerprint]
                self._on_change()
        elif isinstance(ev, Incoming):
            self._on_incoming(ev.link)
        elif isinstance(ev, Status):
            self.status[ev.transport] = ev
            self._on_status(ev)

    async def connect(self, fp: str, max_rank: int = 99) -> Link:
        d = self.devices.get(fp)
        if d is None:
            raise LinkClosed("device not nearby")
        errors = []
        for name in sorted(d.addrs, key=RANK.__getitem__):
            if RANK[name] > max_rank:
                continue
            try:
                return await self.transports[name].connect(d.addrs[name])
            except Exception as e:
                errors.append(f"{name}: {e}")
        raise LinkClosed("; ".join(errors) or "no usable transport")
