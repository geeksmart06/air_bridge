"""Two full nodes (handshake, pairing, crypto, outbox) over a lossy in-memory radio."""

import asyncio
import random
import time

from airbridge.transport.loopback import LinkConditions, LoopbackHub, LoopbackTransport

from .conftest import make_node, pair

LOSSY = LinkConditions(loss=0.10, latency=(0.001, 0.006), mtu=185)


async def started(hub, name, **kw):
    n, r = make_node(LoopbackTransport(hub), name, **kw)
    await n.start()
    return n, r


async def test_pair_and_1000_messages_with_10pct_loss():
    hub = LoopbackHub(LOSSY, seed=1)
    a, ra = await started(hub, "alice")
    b, rb = await started(hub, "bob")
    try:
        await pair(a, ra, b, rb)
        rng = random.Random(2)
        texts = []
        for i in range(1000):
            size = rng.choice(
                [rng.randint(10, 80)] * 6 + [rng.randint(200, 1500)] * 3 + [rng.randint(4000, 8000)]
            )
            texts.append(f"{i:04d}:" + "x" * size)
        t0 = time.monotonic()
        sent = [await a.send_text(b.fingerprint, t) for t in texts]
        await rb.wait(lambda e: len(rb.incoming()) == 1000, timeout=120)
        # all delivered (sender side) — wait for the last acks
        deadline = time.monotonic() + 30
        while a.storage.outbox_size() and time.monotonic() < deadline:
            await asyncio.sleep(0.05)
        elapsed = time.monotonic() - t0

        got = rb.incoming()
        assert [m["body"] for m in got] == texts, "out of order or missing"
        assert len({m["id"] for m in got}) == 1000, "duplicates shown"
        assert a.storage.outbox_size() == 0
        assert all(a.storage.message(m.msg_id).status == "delivered" for m in sent)
        snap = a.metrics.snapshot()
        assert snap["messages_delivered"] == 1000
        assert hub.frames_dropped > 0 and snap["retries"] > 0
        print(
            f"\n1000 msgs, 10% loss: {elapsed:.1f}s, retries={snap['retries']}, "
            f"dropped={hub.frames_dropped}, p95={snap['latency_p95_ms']:.0f}ms"
        )
    finally:
        await a.stop()
        await b.stop()


async def test_both_directions_at_once():
    hub = LoopbackHub(LOSSY, seed=3)
    a, ra = await started(hub, "alice")
    b, rb = await started(hub, "bob")
    try:
        await pair(a, ra, b, rb)
        for i in range(100):
            await a.send_text(b.fingerprint, f"a{i}")
            await b.send_text(a.fingerprint, f"b{i}")
        await rb.wait(lambda e: len(rb.incoming()) == 100, timeout=60)
        await ra.wait(lambda e: len(ra.incoming()) == 100, timeout=60)
        assert [m["body"] for m in rb.incoming()] == [f"a{i}" for i in range(100)]
        assert [m["body"] for m in ra.incoming()] == [f"b{i}" for i in range(100)]
    finally:
        await a.stop()
        await b.stop()


async def test_store_and_forward_when_peer_returns():
    hub = LoopbackHub(LOSSY, seed=4)
    a, ra = await started(hub, "alice")
    b, rb = await started(hub, "bob")
    try:
        await pair(a, ra, b, rb)
        b_ident, b_store = b.identity, b.storage
        await b.stop()  # bob walks away
        await ra.wait(lambda e: e.type == "peer_down")
        for i in range(20):
            m = await a.send_text(b_ident.fingerprint, f"while away {i}")
        assert a.storage.outbox_size() == 20
        assert a.storage.message(m.msg_id).status == "queued"

        # bob comes back with the same identity and database
        from airbridge.core.node import Node

        from .conftest import Recorder

        b2 = Node(b_ident, b_store, [LoopbackTransport(hub)], "bob")
        rb2 = Recorder(b2)
        await b2.start()
        await rb2.wait(lambda e: len(rb2.incoming()) == 20, timeout=30)
        assert [m["body"] for m in rb2.incoming()] == [f"while away {i}" for i in range(20)]
        deadline = time.monotonic() + 10
        while a.storage.outbox_size() and time.monotonic() < deadline:
            await asyncio.sleep(0.05)
        assert a.storage.outbox_size() == 0
        await b2.stop()
    finally:
        await a.stop()


async def test_link_drop_mid_stream_no_loss_no_dupes():
    hub = LoopbackHub(LOSSY, seed=5)
    ta = LoopbackTransport(hub)
    a, ra = make_node(ta, "alice")
    await a.start()
    b, rb = await started(hub, "bob")
    try:
        await pair(a, ra, b, rb)
        for i in range(200):
            await a.send_text(b.fingerprint, f"m{i}")
            if i in (50, 120):
                await ta.drop_links()  # out of range for a moment; autoconnect redials
        await rb.wait(lambda e: len(rb.incoming()) == 200, timeout=60)
        bodies = [m["body"] for m in rb.incoming()]
        assert sorted(bodies, key=lambda s: int(s[1:])) == [f"m{i}" for i in range(200)]
        assert len(set(bodies)) == 200
        assert len(ra.of("peer_up")) >= 2
    finally:
        await a.stop()
        await b.stop()


async def test_pairing_declined():
    hub = LoopbackHub(seed=6)
    a, ra = await started(hub, "alice")
    b, rb = await started(hub, "bob")
    try:
        await ra.wait(lambda e: e.type == "nearby" and e.data["devices"])
        await a.pair(b.fingerprint)
        await rb.wait(lambda e: e.type == "pair_request")
        await ra.wait(lambda e: e.type == "pair_request")
        a.confirm_pair(b.fingerprint, True)
        b.confirm_pair(a.fingerprint, False)
        await ra.wait(lambda e: e.type == "pair_failed")
        await rb.wait(lambda e: e.type == "pair_failed")
        assert a.storage.contact(b.fingerprint) is None
        assert b.storage.contact(a.fingerprint) is None
        assert not ra.of("peer_up")
    finally:
        await a.stop()
        await b.stop()


async def test_paired_devices_reconnect_without_code():
    hub = LoopbackHub(seed=7)
    ta = LoopbackTransport(hub)
    a, ra = make_node(ta, "alice")
    await a.start()
    b, rb = await started(hub, "bob")
    try:
        await pair(a, ra, b, rb)
        await ta.drop_links()
        await ra.wait(lambda e: e.type == "peer_down")
        await ra.wait(lambda e: len(ra.of("peer_up")) == 2, timeout=15)
        assert len(ra.of("pair_request")) == 1  # no second code
    finally:
        await a.stop()
        await b.stop()
