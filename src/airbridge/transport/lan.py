"""LAN transport: mDNS discovery (zeroconf) + TCP with u32 length-prefixed frames.

Needs a shared network, not the internet.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import socket
import struct

import ifaddr
from zeroconf import IPVersion, ServiceStateChange, Zeroconf
from zeroconf.asyncio import AsyncServiceBrowser, AsyncServiceInfo, AsyncZeroconf

from .base import (
    Discovered,
    EventSink,
    Incoming,
    LinkClosed,
    LocalAdvert,
    Lost,
    PeerAddr,
    Status,
    TransportName,
)

log = logging.getLogger(__name__)

SERVICE = "_airbridge._tcp.local."
LAN_MTU = 16 * 1024 + 14
MAX_FRAME = 1 << 20
LEN = struct.Struct(">I")


def local_ipv4() -> list[str]:
    ips = []
    for adapter in ifaddr.get_adapters():
        for ip in adapter.ips:
            if ip.is_IPv4 and isinstance(ip.ip, str):
                ips.append(ip.ip)
    # Real interfaces first; loopback last so same-machine instances still work.
    return sorted(set(ips), key=lambda a: a.startswith("127.")) or ["127.0.0.1"]


class LanLink:
    transport: TransportName = "lan"
    mtu = LAN_MTU

    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self._r = reader
        self._w = writer
        self._closed = False
        sock = writer.get_extra_info("socket")
        if sock is not None:
            with contextlib.suppress(OSError):
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)

    @property
    def rssi(self) -> int | None:
        return None

    @property
    def closed(self) -> bool:
        return self._closed

    async def send(self, frame: bytes) -> None:
        if self._closed:
            raise LinkClosed()
        try:
            self._w.write(LEN.pack(len(frame)) + frame)
            await self._w.drain()
        except (ConnectionError, OSError) as e:
            await self.close()
            raise LinkClosed(str(e)) from e

    async def recv(self) -> bytes:
        if self._closed:
            raise LinkClosed()
        try:
            (n,) = LEN.unpack(await self._r.readexactly(4))
            if n > MAX_FRAME:
                raise LinkClosed("frame too large")
            return await self._r.readexactly(n)
        except (asyncio.IncompleteReadError, ConnectionError, OSError) as e:
            await self.close()
            raise LinkClosed(str(e)) from e

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._w.close()
        with contextlib.suppress(Exception):
            await self._w.wait_closed()


class LanTransport:
    name: TransportName = "lan"

    def __init__(self, interfaces: list[str] | None = None) -> None:
        self.interfaces = interfaces
        self._me: LocalAdvert | None = None
        self._sink: EventSink | None = None
        self._server: asyncio.Server | None = None
        self._zc: AsyncZeroconf | None = None
        self._browser: AsyncServiceBrowser | None = None
        self._info: AsyncServiceInfo | None = None
        self._names: dict[str, str] = {}  # mDNS name -> fingerprint
        self._tasks: set[asyncio.Task[None]] = set()
        self.port = 0

    async def start(self, me: LocalAdvert, sink: EventSink) -> None:
        self._me, self._sink = me, sink
        self._server = await asyncio.start_server(self._on_conn, host="0.0.0.0", port=0)
        self.port = self._server.sockets[0].getsockname()[1]
        ips = self.interfaces or local_ipv4()
        self._zc = AsyncZeroconf(ip_version=IPVersion.V4Only)
        self._info = AsyncServiceInfo(
            SERVICE,
            f"ab-{me.fingerprint}.{SERVICE}",
            addresses=[socket.inet_aton(ip) for ip in ips],
            port=self.port,
            properties={"v": "2", "fp": me.fingerprint, "name": me.callsign[:40]},
            server=f"ab-{me.fingerprint}.local.",
        )
        await self._zc.async_register_service(self._info)
        self._browser = AsyncServiceBrowser(self._zc.zeroconf, SERVICE, handlers=[self._on_service])
        sink(Status("lan", True, "listening on the local network"))

    async def update(self, me: LocalAdvert) -> None:
        self._me = me
        if self._zc and self._info:
            self._info = AsyncServiceInfo(
                SERVICE,
                self._info.name,
                addresses=self._info.addresses,
                port=self.port,
                properties={"v": "2", "fp": me.fingerprint, "name": me.callsign[:40]},
                server=self._info.server,
            )
            await self._zc.async_update_service(self._info)

    async def stop(self) -> None:
        for t in list(self._tasks):
            t.cancel()
        if self._browser:
            await self._browser.async_cancel()
        if self._zc:
            if self._info:
                with contextlib.suppress(Exception):
                    await self._zc.async_unregister_service(self._info)
            await self._zc.async_close()
        if self._server:
            self._server.close()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._server.wait_closed(), 2)

    def _on_service(
        self, zeroconf: Zeroconf, service_type: str, name: str, state_change: ServiceStateChange
    ) -> None:
        if state_change is ServiceStateChange.Removed:
            fp = self._names.pop(name, None)
            if fp and self._sink:
                self._sink(Lost(fp, "lan"))
            return
        t = asyncio.ensure_future(self._resolve(name))
        self._tasks.add(t)
        t.add_done_callback(self._tasks.discard)

    async def _resolve(self, name: str) -> None:
        assert self._zc
        info = AsyncServiceInfo(SERVICE, name)
        if not await info.async_request(self._zc.zeroconf, 3000):
            return
        props = {k.decode(): (v or b"").decode() for k, v in info.properties.items()}
        fp = props.get("fp")
        if not fp or props.get("v") != "2" or (self._me and fp == self._me.fingerprint):
            return
        addrs = info.parsed_addresses(IPVersion.V4Only)
        if not addrs or not info.port:
            return
        self._names[name] = fp
        if self._sink:
            key = tuple((a, info.port) for a in addrs)
            self._sink(Discovered(fp, props.get("name", ""), PeerAddr("lan", key)))

    async def _on_conn(self, r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        if self._sink:
            self._sink(Incoming(LanLink(r, w)))

    async def connect(self, addr: PeerAddr) -> LanLink:
        err: Exception | None = None
        for host, port in addr.key:
            try:
                r, w = await asyncio.wait_for(asyncio.open_connection(host, port), 3)
                return LanLink(r, w)
            except (OSError, TimeoutError) as e:
                err = e
        raise LinkClosed(f"could not reach peer: {err}")
