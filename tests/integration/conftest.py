import asyncio
from collections.abc import Callable

from airbridge.core.crypto import Identity
from airbridge.core.node import Event, Node
from airbridge.core.storage import Storage
from airbridge.transport.base import Transport


class Recorder:
    def __init__(self, node: Node) -> None:
        self.events: list[Event] = []
        self._waiters: list[tuple[Callable[[Event], bool], asyncio.Future[Event]]] = []
        node.subscribe(self._on)

    def _on(self, ev: Event) -> None:
        self.events.append(ev)
        for pred, fut in list(self._waiters):
            if not fut.done() and pred(ev):
                fut.set_result(ev)

    async def wait(self, pred: Callable[[Event], bool], timeout: float = 10) -> Event:
        for ev in self.events:
            if pred(ev):
                return ev
        fut: asyncio.Future[Event] = asyncio.get_running_loop().create_future()
        self._waiters.append((pred, fut))
        return await asyncio.wait_for(fut, timeout)

    def of(self, type_: str) -> list[Event]:
        return [e for e in self.events if e.type == type_]

    def incoming(self) -> list[dict]:
        return [e.data["message"] for e in self.of("message") if e.data["message"]["dir"] == "in"]


def make_node(transport: Transport, name: str, **kw) -> tuple[Node, Recorder]:
    node = Node(Identity.generate(), Storage(":memory:"), [transport], name, **kw)
    return node, Recorder(node)


async def pair(a: Node, ra: Recorder, b: Node, rb: Recorder) -> None:
    await ra.wait(
        lambda e: e.type == "nearby" and any(d["fp"] == b.fingerprint for d in e.data["devices"])
    )
    await a.pair(b.fingerprint)
    ea = await ra.wait(lambda e: e.type == "pair_request")
    eb = await rb.wait(lambda e: e.type == "pair_request")
    assert ea.data["code"] == eb.data["code"]
    assert a.confirm_pair(b.fingerprint, True)
    assert b.confirm_pair(a.fingerprint, True)
    await ra.wait(lambda e: e.type == "peer_up")
    await rb.wait(lambda e: e.type == "peer_up")
