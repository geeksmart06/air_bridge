"""Bluetooth LE transport: bleak (central) + bless (peripheral).

GATT service (PLAN.md §6):
  RX   write-without-response   central -> peripheral
  TX   notify                   peripheral -> central
  INFO read                     "2|<fingerprint>|<callsign>"

Every BLE packet starts with one control byte so the peripheral can tell link
boundaries apart (bless does not report connects/disconnects):
  0x01 OPEN  + u16 mtu   central opened a new link
  0x00 DATA  + frame
  0x02 CLOSE
  0x03 KEEPALIVE         central -> peripheral every 5 s; peripheral drops after 15 s

Limits: a bless peripheral cannot address one central, so it serves one link at
a time. A second central's OPEN replaces the first. Two-person chat is unaffected;
groups should use LAN.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import struct
import sys
import time
from typing import Any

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
from .ble_caps import (
    KILLED_BY_MACOS,
    WAITING_FOR_PERMISSION,
    explain,
    macos_bluetooth_allowed,
)

log = logging.getLogger(__name__)

SERVICE = "6a0b0001-8e5b-4b9c-9f6a-41a1b7d2c0de"
RX = "6a0b0002-8e5b-4b9c-9f6a-41a1b7d2c0de"
TX = "6a0b0003-8e5b-4b9c-9f6a-41a1b7d2c0de"
INFO = "6a0b0004-8e5b-4b9c-9f6a-41a1b7d2c0de"

OPEN, DATA, CLOSE, KEEPALIVE = 0x01, 0x00, 0x02, 0x03
KEEPALIVE_EVERY = 5.0
PERIPHERAL_IDLE = 15.0
LOST_AFTER = 20.0
DEFAULT_ATT_MTU = 185
NAME_PREFIX = "ab"


def advert_name(fp: str) -> str:
    return NAME_PREFIX + fp


def parse_advert_name(name: str | None) -> str | None:
    if not name or not name.startswith(NAME_PREFIX):
        return None
    fp = name[len(NAME_PREFIX) :]
    return fp if len(fp) == 16 and all(c in "0123456789abcdef" for c in fp) else None


def link_mtu(att_mtu: int) -> int:
    """Largest frame for a link: ATT MTU minus the 3-byte ATT header and our control byte."""
    return max(20, att_mtu) - 3 - 1


class _BaseLink:
    transport: TransportName = "ble"

    def __init__(self, mtu: int) -> None:
        self.mtu = mtu
        self._q: asyncio.Queue[bytes | None] = asyncio.Queue()
        self._closed = False
        self._rssi: int | None = None

    @property
    def rssi(self) -> int | None:
        return self._rssi

    @property
    def closed(self) -> bool:
        return self._closed

    def _feed(self, frame: bytes) -> None:
        if not self._closed:
            self._q.put_nowait(frame)

    async def recv(self) -> bytes:
        if self._closed:
            raise LinkClosed()
        f = await self._q.get()
        if f is None:
            raise LinkClosed()
        return f

    def _mark_closed(self) -> None:
        if not self._closed:
            self._closed = True
            self._q.put_nowait(None)


class CentralLink(_BaseLink):
    """We connected to their peripheral."""

    def __init__(self, client: Any, mtu: int, rssi: int | None) -> None:
        super().__init__(mtu)
        self.client = client
        self._rssi = rssi
        self._lock = asyncio.Lock()
        self._keepalive: asyncio.Task[None] | None = None
        self._closing: asyncio.Future[None] | None = None

    async def open(self) -> None:
        await self.client.start_notify(TX, self._on_notify)
        await self._write(bytes([OPEN]) + struct.pack(">H", self.mtu))
        self._keepalive = asyncio.ensure_future(self._keep())

    def _on_notify(self, _char: Any, data: bytearray) -> None:
        if not data:
            return
        if data[0] == DATA:
            self._feed(bytes(data[1:]))
        elif data[0] == CLOSE:
            self._closing = asyncio.ensure_future(self.close())

    async def _write(self, data: bytes) -> None:
        async with self._lock:
            await self.client.write_gatt_char(RX, data, response=False)

    async def _keep(self) -> None:
        with contextlib.suppress(Exception):
            while not self._closed:
                await asyncio.sleep(KEEPALIVE_EVERY)
                await self._write(bytes([KEEPALIVE]))

    async def send(self, frame: bytes) -> None:
        if self._closed or not self.client.is_connected:
            await self.close()
            raise LinkClosed()
        try:
            await self._write(bytes([DATA]) + frame)
        except Exception as e:
            await self.close()
            raise LinkClosed(str(e)) from e

    def on_disconnect(self, _client: Any = None) -> None:
        self._mark_closed()

    async def close(self) -> None:
        if self._closed:
            return
        with contextlib.suppress(Exception):
            await self._write(bytes([CLOSE]))
        self._mark_closed()
        if self._keepalive:
            self._keepalive.cancel()
        with contextlib.suppress(Exception):
            await self.client.disconnect()


class PeripheralLink(_BaseLink):
    """A central connected to us."""

    def __init__(self, owner: BleTransport, mtu: int) -> None:
        super().__init__(mtu)
        self.owner = owner
        self.last_heard = time.monotonic()

    async def send(self, frame: bytes) -> None:
        if self._closed or self.owner.active is not self:
            raise LinkClosed()
        self.owner.notify(bytes([DATA]) + frame)
        await asyncio.sleep(0)

    async def close(self) -> None:
        if self._closed:
            return
        if self.owner.active is self:
            with contextlib.suppress(Exception):
                self.owner.notify(bytes([CLOSE]))
            self.owner.active = None
        self._mark_closed()


class BleTransport:
    name: TransportName = "ble"

    def __init__(self) -> None:
        self._me: LocalAdvert | None = None
        self._sink: EventSink | None = None
        self._scanner: Any = None
        self._server: Any = None
        self.can_scan = False
        self.can_advertise = False
        self.active: PeripheralLink | None = None
        # fp -> (BLEDevice, last seen, rssi)
        self._devices: dict[str, tuple[Any, float, int | None]] = {}
        self._names: dict[str, str] = {}  # fp -> callsign (from INFO)
        self._info_pending: set[str] = set()
        self._addr_fp: dict[str, str] = {}  # BLE address -> fingerprint (from INFO)
        self._ident_pending: set[str] = set()
        self._seen_addrs: set[str] = set()
        self._tasks: set[asyncio.Task[Any]] = set()
        self._loop: asyncio.AbstractEventLoop | None = None

    # lifecycle ---------------------------------------------------------------

    async def start(self, me: LocalAdvert, sink: EventSink) -> None:
        self._me, self._sink = me, sink
        self._loop = asyncio.get_running_loop()
        if not await macos_bluetooth_allowed():
            sink(Status("ble", False, KILLED_BY_MACOS))
            return
        scan = asyncio.ensure_future(self._start_scanner())
        try:
            try:
                await asyncio.wait_for(asyncio.shield(scan), 8)
            except TimeoutError:
                # First launch: macOS holds the scanner until the permission prompt is answered.
                sink(Status("ble", False, WAITING_FOR_PERMISSION))
                await scan
            self.can_scan = True
        except Exception as e:
            log.warning("ble scanner failed: %r", e)
            sink(Status("ble", False, explain(e)))
            return  # radio off / no permission: nothing else will work either
        try:
            await self._start_server(me)
            self.can_advertise = True
        except Exception as e:
            log.warning("ble peripheral unavailable: %r", e)
        if self.can_advertise:
            sink(Status("ble", True, "scanning and visible over bluetooth"))
        else:
            sink(Status("ble", True, explain(None, central_only=True)))
        log.info(
            "ble up: scanning=%s advertising=%s as %r",
            self.can_scan,
            self.can_advertise,
            advert_name(me.fingerprint),
        )
        self._spawn(self._sweep())

    async def stop(self) -> None:
        for t in list(self._tasks):
            t.cancel()
        if self.active:
            await self.active.close()
        if self._scanner:
            with contextlib.suppress(Exception):
                await self._scanner.stop()
        if self._server:
            with contextlib.suppress(Exception):
                await self._server.stop()

    async def update(self, me: LocalAdvert) -> None:
        self._me = me  # INFO is read live; the advert only carries the fingerprint

    # central -----------------------------------------------------------------

    async def _start_scanner(self) -> None:
        from bleak import BleakScanner

        self._scanner = BleakScanner(self._on_adv, service_uuids=[SERVICE])
        await self._scanner.start()

    def _on_adv(self, device: Any, adv: Any) -> None:
        name = getattr(adv, "local_name", None) or device.name
        rssi = getattr(adv, "rssi", None)
        addr = str(device.address)
        if addr not in self._seen_addrs:
            self._seen_addrs.add(addr)
            log.info("ble advert from %s name=%r rssi=%s", addr, name, rssi)
        fp = parse_advert_name(name) or self._addr_fp.get(addr)
        if fp is None:
            # macOS shortens a peripheral's advertised name when the packet is full, so
            # the fingerprint may be cut off. Our service UUID is still there: ask it.
            uuids = {str(u).lower() for u in (getattr(adv, "service_uuids", None) or [])}
            if (SERVICE in uuids or (name or "").startswith(NAME_PREFIX)) and (
                addr not in self._ident_pending
            ):
                self._ident_pending.add(addr)
                self._spawn(self._identify(device, rssi))
            return
        if self._me and fp == self._me.fingerprint:
            return
        self._devices[fp] = (device, time.monotonic(), rssi)
        if self._sink:
            self._sink(Discovered(fp, self._names.get(fp, ""), PeerAddr("ble", fp), rssi))
        if fp not in self._names and fp not in self._info_pending:
            self._info_pending.add(fp)
            self._spawn(self._read_info(fp))

    async def _identify(self, device: Any, rssi: int | None) -> None:
        """Learn a device's fingerprint (and callsign) by reading INFO over a short link."""
        from bleak import BleakClient

        addr = str(device.address)
        try:
            async with BleakClient(device, timeout=10) as c:
                raw = bytes(await c.read_gatt_char(INFO)).decode(errors="replace")
            ver, fp, callsign = [*raw.split("|", 2), "", ""][:3]
            if ver != "2" or parse_advert_name(NAME_PREFIX + fp) is None:
                log.info("ble %s: not an airbridge v2 device (%r)", addr, raw[:40])
                return
            log.info("ble %s identified as %s (%s)", addr, fp, callsign)
            self._addr_fp[addr] = fp
            self._names[fp] = callsign
            if self._me and fp == self._me.fingerprint:
                return
            self._devices[fp] = (device, time.monotonic(), rssi)
            if self._sink:
                self._sink(Discovered(fp, callsign, PeerAddr("ble", fp), rssi))
        except Exception as e:
            log.info("ble %s: could not identify: %s", addr, e)
            await asyncio.sleep(15)  # try again on a later advert
        finally:
            self._ident_pending.discard(addr)

    async def _read_info(self, fp: str) -> None:
        """One short connection to learn their callsign for the radar label."""
        from bleak import BleakClient

        try:
            device = self._devices[fp][0]
            async with BleakClient(device, timeout=10) as c:
                raw = bytes(await c.read_gatt_char(INFO)).decode(errors="replace")
            ver, got_fp, callsign = [*raw.split("|", 2), "", ""][:3]
            if ver == "2" and got_fp == fp:
                self._names[fp] = callsign
                _, _, rssi = self._devices.get(fp, (None, 0, None))
                if self._sink:
                    self._sink(Discovered(fp, callsign, PeerAddr("ble", fp), rssi))
        except Exception as e:
            log.info("could not read info from %s: %s", fp, e)
        finally:
            await asyncio.sleep(30)  # don't hammer a device that wouldn't answer
            self._info_pending.discard(fp)

    async def _sweep(self) -> None:
        while True:
            await asyncio.sleep(5)
            now = time.monotonic()
            for fp, (_, seen, _) in list(self._devices.items()):
                if now - seen > LOST_AFTER:
                    del self._devices[fp]
                    if self._sink:
                        self._sink(Lost(fp, "ble"))
            a = self.active
            if a and now - a.last_heard > PERIPHERAL_IDLE:
                await a.close()

    async def connect(self, addr: PeerAddr) -> CentralLink:
        from bleak import BleakClient

        entry = self._devices.get(addr.key)
        if entry is None:
            log.info("ble connect %s: not in range", addr.key)
            raise LinkClosed("not in bluetooth range")
        device, _, rssi = entry
        link: CentralLink | None = None

        def gone(client: Any) -> None:
            if link:
                link.on_disconnect(client)

        client = BleakClient(device, disconnected_callback=gone, timeout=15)
        log.info("ble connect %s (%s, rssi %s)…", addr.key, device.address, rssi)
        try:
            await client.connect()
        except Exception as e:
            log.warning("ble connect %s failed: %r", addr.key, e)
            raise
        att = getattr(client, "mtu_size", None) or DEFAULT_ATT_MTU
        if sys.platform == "linux" and att <= 23:
            with contextlib.suppress(Exception):  # BlueZ negotiates lazily
                await client._backend._acquire_mtu()  # type: ignore[attr-defined]
                att = client.mtu_size
        link = CentralLink(client, link_mtu(att), rssi)
        try:
            await link.open()
        except Exception as e:
            await link.close()
            log.warning("ble open %s failed: %r", addr.key, e)
            raise LinkClosed(f"bluetooth link failed: {e}") from e
        log.info("ble linked to %s as central, att mtu %s", addr.key, att)
        return link

    # peripheral --------------------------------------------------------------

    async def _start_server(self, me: LocalAdvert) -> None:
        from bless import BlessServer
        from bless import GATTAttributePermissions as Perm
        from bless import GATTCharacteristicProperties as Prop

        server = BlessServer(name=advert_name(me.fingerprint), loop=self._loop)
        server.read_request_func = self._on_read
        server.write_request_func = self._on_write
        await server.add_new_service(SERVICE)
        await server.add_new_characteristic(
            SERVICE, RX, Prop.write_without_response | Prop.write, None, Perm.writeable
        )
        await server.add_new_characteristic(SERVICE, TX, Prop.notify, None, Perm.readable)
        await server.add_new_characteristic(SERVICE, INFO, Prop.read, None, Perm.readable)
        # bless drops the service UUID from the advert when the name is > 10 chars unless
        # told otherwise. Peers scan for that UUID, so it must stay; a name macOS cuts
        # short is handled by _identify (read INFO over a short connection).
        await server.start(prioritize_local_name=False)
        self._server = server

    def _on_read(self, characteristic: Any, **_: Any) -> bytearray:
        me = self._me
        if str(characteristic.uuid).lower() == INFO and me:
            return bytearray(f"2|{me.fingerprint}|{me.callsign}".encode()[:180])
        return bytearray()

    def _on_write(self, characteristic: Any, value: Any, **_: Any) -> None:
        if str(characteristic.uuid).lower() != RX or not value:
            return
        data = bytes(value)
        # bless may call us from a CoreBluetooth thread; hop onto our loop.
        if self._loop and self._loop.is_running():
            self._loop.call_soon_threadsafe(self._handle_write, data)

    def _handle_write(self, data: bytes) -> None:
        ctl = data[0]
        a = self.active
        if ctl == OPEN:
            (mtu,) = struct.unpack(">H", data[1:3]) if len(data) >= 3 else (link_mtu(23),)
            if a:
                a._mark_closed()  # replaced by the new central
            self.active = PeripheralLink(self, mtu)
            log.info("ble central connected to us, mtu %s", mtu)
            if self._sink:
                self._sink(Incoming(self.active))
            return
        if a is None:
            return
        a.last_heard = time.monotonic()
        if ctl == DATA:
            a._feed(data[1:])
        elif ctl == CLOSE:
            a._mark_closed()
            self.active = None

    def notify(self, data: bytes) -> None:
        if not self._server:
            raise LinkClosed()
        char = self._server.get_characteristic(TX)
        char.value = bytearray(data)
        self._server.update_value(SERVICE, TX)

    def _spawn(self, coro: Any) -> None:
        t = asyncio.ensure_future(coro)
        self._tasks.add(t)
        t.add_done_callback(self._tasks.discard)
