import argparse

from airbridge.bench import local_pair, payloads, report


def test_payload_mix_is_deterministic_and_mixed():
    p = payloads(1000, seed=1)
    assert p == payloads(1000, seed=1)
    sizes = [len(x) - 7 for x in p]
    assert sum(s <= 80 for s in sizes) > 500 and sum(s >= 4000 for s in sizes) > 50


async def test_bench_loopback_smoke():
    args = argparse.Namespace(
        transport="loopback", n=40, loss=0.1, mtu=185, latency_ms="1,3", seed=2, timeout=60
    )
    r = await local_pair(args)
    assert r["delivered"] == 40 and r["delivery_rate"] == 1.0
    assert r["latency_ms"]["p95"] is not None
    assert "40/40 delivered" in report(r)
