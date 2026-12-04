"""Transport interface. A transport moves opaque frames; it knows nothing about crypto."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal, Protocol

TransportName = Literal["ble", "lan", "loopback"]

# Lower is better when choosing a link to send data over (PLAN.md §1, decision 1).
RANK: dict[str, int] = {"lan": 0, "loopback": 0, "ble": 1}


class LinkClosed(Exception):
    """The link is gone."""


@dataclass(frozen=True, slots=True)
class LocalAdvert:
    fingerprint: str
    callsign: str


@dataclass(frozen=True, slots=True)
class PeerAddr:
    transport: TransportName
    key: Any  # transport-specific: (host, port) list, BLE address, loopback id


@dataclass(frozen=True, slots=True)
class Discovered:
    fingerprint: str
    callsign: str
    addr: PeerAddr
    rssi: int | None = None


@dataclass(frozen=True, slots=True)
class Lost:
    fingerprint: str
    transport: TransportName


@dataclass(frozen=True, slots=True)
class Incoming:
    link: Link


@dataclass(frozen=True, slots=True)
class Status:
    transport: TransportName
    ok: bool
    message: str  # plain words for the user


TransportEvent = Discovered | Lost | Incoming | Status
EventSink = Callable[[TransportEvent], None]


class Link(Protocol):
    transport: TransportName
    mtu: int  # max frame size in bytes for this link

    @property
    def rssi(self) -> int | None: ...

    async def send(self, frame: bytes) -> None: ...

    async def recv(self) -> bytes:
        """Next frame. Raises LinkClosed."""
        ...

    async def close(self) -> None: ...

    @property
    def closed(self) -> bool: ...


class Transport(Protocol):
    name: TransportName

    async def start(self, me: LocalAdvert, sink: EventSink) -> None: ...

    async def stop(self) -> None: ...

    async def connect(self, addr: PeerAddr) -> Link: ...
