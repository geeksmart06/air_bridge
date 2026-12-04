"""File transfer over a lossy, small-MTU loopback radio."""

import hashlib
import json
import os
from pathlib import Path

import pytest

from airbridge.core import files
from airbridge.core.crypto import Identity
from airbridge.core.node import Node
from airbridge.core.storage import Storage
from airbridge.transport.loopback import LinkConditions, LoopbackHub, LoopbackTransport

from .conftest import Recorder, pair


async def nodes(tmp_path, cond):
    hub = LoopbackHub(cond, seed=11)
    out = []
    for name in ("alice", "bob"):
        n = Node(
            Identity.generate(),
            Storage(":memory:"),
            [LoopbackTransport(hub)],
            name,
            files_dir=tmp_path / name,
        )
        r = Recorder(n)
        await n.start()
        out += [n, r]
    return out


async def test_file_arrives_intact_with_progress(tmp_path):
    a, ra, b, rb = await nodes(tmp_path, LinkConditions(loss=0.1, latency=(0.001, 0.004), mtu=185))
    try:
        await pair(a, ra, b, rb)
        data = os.urandom(300_000)
        m = await a.send_file(b.fingerprint, "../../etc/photo.jpg", data)
        ev = await rb.wait(
            lambda e: e.type == "message" and e.data["message"]["kind"] == "file", timeout=60
        )
        body = json.loads(ev.data["message"]["body"])
        assert body["name"] == "photo.jpg" and body["mime"] == "image/jpeg"
        got = Path(body["path"])
        assert got.parent == tmp_path / "bob" / "received"
        assert hashlib.sha256(got.read_bytes()).hexdigest() == hashlib.sha256(data).hexdigest()
        await ra.wait(lambda e: e.type == "status" and e.data["status"] == "delivered", timeout=10)
        out_prog = [e.data for e in ra.of("progress")]
        in_prog = [e.data for e in rb.of("progress")]
        assert out_prog and out_prog[-1]["done"] == out_prog[-1]["total"]
        assert in_prog and in_prog[-1]["done"] == in_prog[-1]["total"]
        assert all(p["id"] == m.msg_id.hex() for p in out_prog + in_prog)
    finally:
        await a.stop()
        await b.stop()


async def test_too_big_refused(tmp_path):
    a, ra, b, rb = await nodes(tmp_path, LinkConditions())
    try:
        await pair(a, ra, b, rb)
        with pytest.raises(files.FileError, match="too big"):
            await a.send_file(b.fingerprint, "big.bin", b"x" * (files.MAX_FILE + 1))
    finally:
        await a.stop()
        await b.stop()


def test_unpack_rejects_tampered_and_resized():
    meta = files.meta_for("a.txt", b"hello")
    good = files.pack(meta, b"hello")
    assert files.unpack(good)[1] == b"hello"
    with pytest.raises(files.FileError, match="checksum"):
        files.unpack(files.pack(meta, b"jello"))
    with pytest.raises(files.FileError, match="size"):
        files.unpack(files.pack(meta, b"hello!"))
    with pytest.raises(files.FileError):
        files.unpack(b"no header")


def test_safe_name():
    assert files.safe_name("../../x/y.png") == "y.png"
    assert files.safe_name("a\x00b:c") == "a_b_c"
    assert files.safe_name("...") == "file"
