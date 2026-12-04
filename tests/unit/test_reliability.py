import asyncio
import os

import pytest

from airbridge.core.metrics import Metrics
from airbridge.core.protocol import AckFlag, Kind
from airbridge.core.reliability import Channel, DeliveryFailed
from airbridge.transport.base import LinkClosed
from airbridge.transport.loopback import LinkConditions, LoopbackHub, LoopbackLink


def link_pair(**cond):
    hub = LoopbackHub(LinkConditions(**cond), seed=7)
    a, b = LoopbackLink(hub), LoopbackLink(hub)
    a.peer, b.peer = b, a
    return hub, a, b


async def channels(handler, **cond):
    hub, la, lb = link_pair(**cond)
    m1, m2 = Metrics(), Metrics()

    async def nothing(*_):
        return AckFlag.DELIVERED

    ca = Channel(la, nothing, m1, rto=0.05)
    cb = Channel(lb, handler, m2, rto=0.05)
    tasks = [asyncio.create_task(ca.run()), asyncio.create_task(cb.run())]
    return hub, ca, cb, m1, m2, tasks


async def test_delivers_under_loss_and_reorder():
    got: dict[bytes, bytes] = {}

    async def handler(kind, mid, data):
        got[mid] = data
        return AckFlag.DELIVERED

    _, ca, _, m1, _, tasks = await channels(handler, loss=0.2, latency=(0, 0.005), mtu=40)
    msgs = {os.urandom(8): os.urandom(n) for n in (0, 5, 26, 300, 3000)}
    await asyncio.gather(*(ca.send(Kind.DATA, k, v) for k, v in msgs.items()))
    assert got == msgs
    assert m1.retries > 0
    for t in tasks:
        t.cancel()


async def test_duplicate_delivered_once():
    calls = []

    async def handler(kind, mid, data):
        calls.append(mid)
        return AckFlag.DELIVERED

    _, ca, _, _, _m2, tasks = await channels(handler, loss=0.3, latency=(0, 0.002), mtu=30)
    ca.max_attempts = 40  # this test is about dedupe, not giving up under heavy loss
    await asyncio.gather(*(ca.send(Kind.DATA, os.urandom(8), b"x" * 100) for _ in range(30)))
    assert len(calls) == len(set(calls)) == 30
    for t in tasks:
        t.cancel()


async def test_rejected_message_is_resent():
    attempts = []

    async def handler(kind, mid, data):
        attempts.append(mid)
        return AckFlag.REJECTED if len(attempts) < 3 else AckFlag.DELIVERED

    _, ca, _, _, _, tasks = await channels(handler)
    await ca.send(Kind.DATA, b"r" * 8, b"payload")
    assert len(attempts) == 3
    for t in tasks:
        t.cancel()


async def test_gives_up_when_peer_never_answers():
    _hub, la, _ = link_pair(loss=1.0)

    async def nothing(*_):
        return AckFlag.DELIVERED

    ca = Channel(la, nothing, Metrics(), rto=0.01, max_attempts=4)
    with pytest.raises(DeliveryFailed):
        await ca.send(Kind.DATA, b"z" * 8, b"x")


async def test_send_fails_when_link_closes():
    async def slow(*_):
        await asyncio.sleep(10)
        return AckFlag.DELIVERED

    _, ca, cb, _, _, tasks = await channels(slow)
    send = asyncio.create_task(ca.send(Kind.DATA, b"c" * 8, b"x"))
    await asyncio.sleep(0.05)
    await cb.close()
    with pytest.raises(LinkClosed):
        await send
    for t in tasks:
        t.cancel()


async def test_sent_callback_before_delivered():
    order = []
    release = asyncio.Event()

    async def handler(kind, mid, data):
        await release.wait()
        order.append("delivered")
        return AckFlag.DELIVERED

    _, ca, _, _, _, tasks = await channels(handler, mtu=40)
    send = asyncio.create_task(
        ca.send(Kind.DATA, b"s" * 8, b"y" * 200, on_sent=lambda: order.append("sent"))
    )
    await asyncio.sleep(0.1)
    release.set()
    await send
    assert order[0] == "sent"
    for t in tasks:
        t.cancel()
