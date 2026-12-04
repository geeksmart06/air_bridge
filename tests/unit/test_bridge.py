"""The UI bridge: static files, token check, commands and events over a real socket."""

import asyncio
import json
import urllib.error
import urllib.request

import pytest
from websockets.asyncio.client import connect
from websockets.exceptions import InvalidStatus

from airbridge.app import App, clean_callsign
from airbridge.config import profile
from airbridge.core.crypto import Identity
from airbridge.core.storage import Storage
from airbridge.transport.loopback import LoopbackHub, LoopbackTransport


@pytest.fixture
async def app(tmp_path):
    hub = LoopbackHub()
    a = App(
        profile("t", base=tmp_path),
        lambda: [LoopbackTransport(hub)],
        identity=Identity.generate(),
        storage=Storage(":memory:"),
    )
    await a.start()
    yield a
    await a.stop()


def get(url):
    return urllib.request.urlopen(url, timeout=3)


async def test_static_files_and_traversal(app):
    base = f"http://127.0.0.1:{app.bridge.port}"
    r = await asyncio.to_thread(get, base + "/")
    assert b"your callsign" in r.read()
    assert "default-src 'self'" in r.headers["Content-Security-Policy"]
    r = await asyncio.to_thread(get, base + "/fonts/DepartureMono-Regular.woff2")
    assert r.headers["Content-Type"] == "font/woff2"
    with pytest.raises(urllib.error.HTTPError) as e:
        await asyncio.to_thread(get, base + "/../../bridge.py")
    assert e.value.code == 404


async def test_token_required(app):
    with pytest.raises(InvalidStatus):
        async with connect(f"ws://127.0.0.1:{app.bridge.port}/ws?t=wrong"):
            pass


async def call(ws, cmd, **args):
    await ws.send(json.dumps({"id": 1, "cmd": cmd, "args": args}))
    while True:
        m = json.loads(await ws.recv())
        if m.get("id") == 1:
            return m


async def test_onboarding_then_commands(app):
    async with connect(f"ws://127.0.0.1:{app.bridge.port}/ws?t={app.bridge.token}") as ws:
        h = await call(ws, "hello")
        assert h["ok"] and h["result"]["callsign"] is None
        assert (await call(ws, "pair", fp="x"))["error"] == "pick a callsign first"
        r = await call(ws, "set_callsign", callsign="  Kilo   Nine ")
        assert r["result"] == "Kilo Nine" and app.node is not None
        assert (await call(ws, "set_theme", theme="light"))["result"] == "light"
        assert not (await call(ws, "set_theme", theme="pink"))["ok"]
        assert not (await call(ws, "nope"))["ok"]
        d = await call(ws, "diagnostics")
        assert d["result"]["metrics"]["messages_sent"] == 0


def test_clean_callsign():
    assert clean_callsign(" a  b ") == "a b"
    assert len(clean_callsign("x" * 99)) == 24
    with pytest.raises(ValueError):
        clean_callsign("   ")
