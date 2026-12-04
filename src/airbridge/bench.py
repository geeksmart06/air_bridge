"""`airbridge bench`: send N mixed-size messages between two peers and measure.

  loopback        both peers in this process over the in-memory radio (--loss, --mtu)
  lan             both peers in this process over real mDNS + TCP (this machine)
  --serve         be the far end on another machine (auto-accepts pairing!)
  --peer <fp>     be the near end and benchmark against a --serve machine (lan or ble)

Latency is per message: first transmission -> DELIVERED ack (decrypted, verified,
stored on the far side). Messages queue behind a 16-message window, so queueing
time is reported separately as end-to-end.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import platform
import random
import string
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .core.crypto import Identity
from .core.metrics import percentile
from .core.node import Event, Node
from .core.storage import Storage
from .transport.base import Transport

SIZES = ((0.6, 10, 80), (0.3, 200, 1500), (0.1, 4000, 32000))


def payloads(n: int, seed: int) -> list[str]:
    rng = random.Random(seed)
    out = []
    alphabet = string.ascii_letters + string.digits + " "
    for i in range(n):
        r, acc = rng.random(), 0.0
        lo, hi = SIZES[-1][1:]
        for p, a, b in SIZES:
            acc += p
            if r < acc:
                lo, hi = a, b
                break
        size = rng.randint(lo, hi)
        out.append(f"{i:06d} " + "".join(rng.choices(alphabet, k=size)))
    return out


@dataclass
class Watch:
    """Collects events from one node."""

    events: list[Event] = field(default_factory=list)
    changed: asyncio.Event = field(default_factory=asyncio.Event)

    def __call__(self, ev: Event) -> None:
        self.events.append(ev)
        self.changed.set()

    async def until(self, pred: Any, timeout: float) -> Event:
        deadline = time.monotonic() + timeout
        while True:
            for ev in self.events:
                if pred(ev):
                    return ev
            left = deadline - time.monotonic()
            if left <= 0:
                raise TimeoutError
            self.changed.clear()
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self.changed.wait(), left)


def make_node(transport: Transport, name: str) -> tuple[Node, Watch]:
    node = Node(
        Identity.generate(),
        Storage(":memory:"),
        [transport],
        name,
        auto_accept=True,
        files_dir=Path(tempfile.mkdtemp(prefix="airbridge-bench-")),
    )
    w = Watch()
    node.subscribe(w)
    return node, w


async def pair_with(a: Node, wa: Watch, fp: str, timeout: float = 60) -> None:
    await wa.until(
        lambda e: e.type == "nearby" and any(d["fp"] == fp for d in e.data["devices"]), timeout
    )
    if a.storage.contact(fp) is None:
        await a.pair(fp)
    await wa.until(lambda e: e.type == "peer_up" and e.data["fp"] == fp, timeout)


async def run_sender(
    a: Node, wa: Watch, fp: str, n: int, seed: int, timeout: float, label: str
) -> dict[str, Any]:
    texts = payloads(n, seed)
    queued_at: dict[str, float] = {}
    e2e: dict[str, float] = {}

    def on(ev: Event) -> None:
        if ev.type == "status" and ev.data["status"] == "delivered" and ev.data["id"] in queued_at:
            e2e.setdefault(ev.data["id"], (time.monotonic() - queued_at[ev.data["id"]]) * 1000)

    a.subscribe(on)
    m0 = a.metrics.snapshot()
    t0 = time.monotonic()
    for t in texts:
        m = await a.send_text(fp, t)
        queued_at[m.msg_id.hex()] = time.monotonic()
    deadline = t0 + timeout
    while len(e2e) < n and time.monotonic() < deadline:
        await asyncio.sleep(0.05)
    elapsed = time.monotonic() - t0
    snap = a.metrics.snapshot()
    lat = a.metrics.latencies_ms[-len(e2e) :] if e2e else []
    total_bytes = sum(len(t.encode()) for t in texts)
    delivered = len(e2e)
    retries = snap["retries"] - m0["retries"]
    sizes = [len(t) for t in texts]
    return {
        "transport": label,
        "n": n,
        "delivered": delivered,
        "delivery_rate": delivered / n,
        "elapsed_s": round(elapsed, 3),
        "throughput_kib_s": round(total_bytes / 1024 / elapsed, 1),
        "msgs_per_s": round(delivered / elapsed, 1),
        "latency_ms": {
            "avg": round(sum(lat) / len(lat), 1) if lat else None,
            "p50": _r(percentile(lat, 50)),
            "p95": _r(percentile(lat, 95)),
            "p99": _r(percentile(lat, 99)),
        },
        "end_to_end_ms": {
            "p50": _r(percentile(list(e2e.values()), 50)),
            "p95": _r(percentile(list(e2e.values()), 95)),
        },
        "retries": retries,
        "retries_per_msg": round(retries / n, 3),
        "chunks_resent": snap["chunks_retransmitted"] - m0["chunks_retransmitted"],
        "link_give_ups": snap["messages_failed"] - m0["messages_failed"],
        "payload_bytes": {"total": total_bytes, "min": min(sizes), "max": max(sizes)},
        "seed": seed,
        "host": f"{platform.system()} {platform.machine()} · python {platform.python_version()}",
    }


def _r(x: float | None) -> float | None:
    return None if x is None else round(x, 1)


async def local_pair(args: argparse.Namespace) -> dict[str, Any]:
    if args.transport == "loopback":
        from .transport.loopback import LinkConditions, LoopbackHub, LoopbackTransport

        lo, hi = (float(x) / 1000 for x in args.latency_ms.split(","))
        hub = LoopbackHub(
            LinkConditions(loss=args.loss, latency=(lo, hi), mtu=args.mtu), seed=args.seed
        )
        ta: Transport = LoopbackTransport(hub)
        tb: Transport = LoopbackTransport(hub)
        label = f"loopback (loss {args.loss:.0%}, mtu {args.mtu}, latency {args.latency_ms} ms)"
    elif args.transport == "lan":
        from .transport.lan import LanTransport

        ta, tb = LanTransport(), LanTransport()
        label = "lan (both peers on this machine: real mdns + tcp, local interfaces)"
    else:
        raise SystemExit(
            "ble needs two machines. on the other one run:\n"
            "  airbridge bench --serve --transport ble\n"
            "then here:\n  airbridge bench --transport ble --peer <its fingerprint>"
        )
    a, wa = make_node(ta, "bench-a")
    b, _ = make_node(tb, "bench-b")
    await a.start()
    await b.start()
    try:
        await pair_with(a, wa, b.fingerprint)
        return await run_sender(a, wa, b.fingerprint, args.n, args.seed, args.timeout, label)
    finally:
        await a.stop()
        await b.stop()


def _transport(name: str) -> Transport:
    if name == "lan":
        from .transport.lan import LanTransport

        return LanTransport()
    if name == "ble":
        from .transport.ble import BleTransport

        return BleTransport()
    raise SystemExit("--serve/--peer work with --transport lan or ble")


async def serve(args: argparse.Namespace) -> None:
    node, _w = make_node(_transport(args.transport), "bench-server")
    await node.start()
    print(f"bench server on {args.transport}: fingerprint {node.fingerprint}")
    print("auto-accepting pairing while this runs. ctrl-c to stop.", flush=True)
    try:
        await asyncio.Event().wait()
    finally:
        await node.stop()


async def remote(args: argparse.Namespace) -> dict[str, Any]:
    a, wa = make_node(_transport(args.transport), "bench-client")
    await a.start()
    try:
        await wa.until(
            lambda e: (
                e.type == "nearby" and any(d["fp"].startswith(args.peer) for d in e.data["devices"])
            ),
            60,
        )
        fp = next(d["fp"] for d in a.nearby() if d["fp"].startswith(args.peer))
        await pair_with(a, wa, fp)
        label = f"{args.transport} (two machines)"
        return await run_sender(a, wa, fp, args.n, args.seed, args.timeout, label)
    finally:
        await a.stop()


def report(r: dict[str, Any]) -> str:
    lat, e2e = r["latency_ms"], r["end_to_end_ms"]
    return "\n".join(
        [
            f"transport ....... {r['transport']}",
            f"messages ........ {r['delivered']}/{r['n']} delivered "
            f"({r['delivery_rate']:.1%}) in {r['elapsed_s']} s",
            f"latency ......... avg {lat['avg']} · p50 {lat['p50']} · p95 {lat['p95']} "
            f"· p99 {lat['p99']} ms   (first send -> delivered ack)",
            f"end to end ...... p50 {e2e['p50']} · p95 {e2e['p95']} ms   (incl. queueing)",
            f"retries ......... {r['retries']} ({r['retries_per_msg']}/msg), "
            f"{r['chunks_resent']} chunks resent, {r['link_give_ups']} link give-ups",
            f"throughput ...... {r['throughput_kib_s']} KiB/s · {r['msgs_per_s']} msg/s",
            f"payload ......... {r['payload_bytes']['total']} bytes "
            f"({r['payload_bytes']['min']}–{r['payload_bytes']['max']} per message)",
        ]
    )


def main(args: argparse.Namespace) -> None:
    if args.serve:
        with contextlib.suppress(KeyboardInterrupt):
            asyncio.run(serve(args))
        return
    r = asyncio.run(remote(args) if args.peer else local_pair(args))
    print(report(r))
    out = Path(args.json or f"bench-{time.strftime('%Y%m%d-%H%M%S')}-{args.transport}.json")
    out.write_text(json.dumps(r, indent=2))
    print(f"saved {out}")
    if r["delivery_rate"] < 1.0:
        sys.exit(1)


def add_parser(sub: Any) -> None:
    b = sub.add_parser("bench", help="measure delivery rate, latency and retries")
    b.add_argument("--transport", choices=["loopback", "lan", "ble"], default="loopback")
    b.add_argument("--n", type=int, default=1000)
    b.add_argument("--loss", type=float, default=0.0, help="loopback only: frame loss 0..1")
    b.add_argument("--mtu", type=int, default=185, help="loopback only")
    b.add_argument("--latency-ms", default="1,5", help="loopback only: min,max one-way delay")
    b.add_argument("--seed", type=int, default=1)
    b.add_argument("--timeout", type=float, default=600)
    b.add_argument("--serve", action="store_true", help="be the far end (auto-accepts pairing)")
    b.add_argument("--peer", help="fingerprint (or prefix) of a --serve machine")
    b.add_argument("--json", help="where to save results")
