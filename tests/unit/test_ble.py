"""BLE link-control logic, without a radio."""

import asyncio
import struct

from airbridge.transport.base import Discovered, Incoming, LocalAdvert, Lost
from airbridge.transport.ble import (
    CLOSE,
    DATA,
    OPEN,
    SERVICE,
    BleTransport,
    advert_name,
    link_mtu,
    parse_advert_name,
)
from airbridge.transport.ble_caps import explain


class FakeChar:
    value = bytearray()


class FakeServer:
    def __init__(self):
        self.char = FakeChar()
        self.sent = []

    def get_characteristic(self, uuid):
        return self.char

    def update_value(self, service, uuid):
        assert service == SERVICE
        self.sent.append(bytes(self.char.value))


def make():
    t = BleTransport()
    t._server = FakeServer()
    t._me = LocalAdvert("0123456789abcdef", "kilo")
    events = []
    t._sink = events.append
    return t, events


def test_advert_name_roundtrip():
    fp = "0123456789abcdef"
    assert parse_advert_name(advert_name(fp)) == fp
    assert parse_advert_name("ab123") is None
    assert parse_advert_name("AirPods") is None
    assert parse_advert_name(None) is None


def test_link_mtu():
    assert link_mtu(185) == 181
    assert link_mtu(23) == 19
    assert link_mtu(0) == 16  # never below a usable floor


async def test_open_data_close_cycle():
    t, events = make()
    t._handle_write(bytes([OPEN]) + struct.pack(">H", 120))
    (inc,) = [e for e in events if isinstance(e, Incoming)]
    link = inc.link
    assert link.mtu == 120
    t._handle_write(bytes([DATA]) + b"hello")
    assert await asyncio.wait_for(link.recv(), 1) == b"hello"
    await link.send(b"back")
    assert t._server.sent[-1] == bytes([DATA]) + b"back"
    t._handle_write(bytes([CLOSE]))
    assert link.closed and t.active is None


async def test_second_central_replaces_first():
    t, events = make()
    t._handle_write(bytes([OPEN]) + struct.pack(">H", 100))
    t._handle_write(bytes([OPEN]) + struct.pack(">H", 100))
    first, second = [e.link for e in events if isinstance(e, Incoming)]
    assert first.closed and not second.closed and t.active is second


def test_data_without_open_ignored():
    t, events = make()
    t._handle_write(bytes([DATA]) + b"stray")
    assert events == []


def test_info_read():
    t, _ = make()

    class C:
        uuid = "6a0b0004-8e5b-4b9c-9f6a-41a1b7d2c0de"

    assert bytes(t._on_read(C())) == b"2|0123456789abcdef|kilo"


def test_adverts_ignore_self_and_strangers():
    t, events = make()
    t._spawn = lambda coro: coro.close()  # don't try to connect for INFO

    class Dev:
        name = None
        address = "BBBB-2222"

    class Adv:
        rssi = -60

        def __init__(self, n):
            self.local_name = n

    t._on_adv(Dev(), Adv(advert_name("0123456789abcdef")))  # me
    t._on_adv(Dev(), Adv("Keyboard"))
    t._on_adv(Dev(), Adv(advert_name("fedcba9876543210")))
    (d,) = events
    assert isinstance(d, Discovered) and d.fingerprint == "fedcba9876543210" and d.rssi == -60
    assert not isinstance(d, Lost)


def test_plain_words():
    assert explain(Exception("Bluetooth device is turned off")) == (
        "bluetooth is off. turn it on in settings."
    )
    assert "permission" in explain(Exception("BLE is unauthorized"))
    assert "can only look" in explain(None, central_only=True)


async def test_shortened_name_falls_back_to_reading_info():
    t, events = make()
    started = []
    t._spawn = lambda coro: (started.append(coro), coro.close())

    class Dev:
        name = None
        address = "AAAA-1111"

    class Adv:
        rssi = -70
        local_name = "abfedcba98"  # cut short by macOS
        service_uuids = (SERVICE.upper(),)

    t._on_adv(Dev(), Adv())
    assert events == [] and len(started) == 1  # asked the device who it is
    t._on_adv(Dev(), Adv())
    assert len(started) == 1  # not twice while the first attempt is pending

    t._addr_fp["AAAA-1111"] = "fedcba9876543210"  # what INFO told us
    t._on_adv(Dev(), Adv())
    (d,) = events
    assert d.fingerprint == "fedcba9876543210" and d.rssi == -70


async def test_advert_keeps_the_service_uuid(monkeypatch):
    """bless drops service UUIDs from long-named adverts by default; peers filter on it."""
    import bless

    started = {}

    class FakeServer:
        def __init__(self, name, loop):
            self.name = name

        async def add_new_service(self, *_):
            pass

        async def add_new_characteristic(self, *_):
            pass

        async def start(self, **kw):
            started.update(kw)

    monkeypatch.setattr(bless, "BlessServer", FakeServer)
    t = BleTransport()
    t._loop = asyncio.get_running_loop()
    await t._start_server(LocalAdvert("fedcba9876543210", "ann"))
    assert started.get("prioritize_local_name") is False
