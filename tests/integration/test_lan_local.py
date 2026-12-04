"""Two nodes on this machine over real mDNS + TCP."""

from airbridge.transport.lan import LanTransport

from .conftest import make_node, pair


async def test_lan_discover_pair_chat():
    a, ra = make_node(LanTransport(), "alice")
    b, rb = make_node(LanTransport(), "bob")
    await a.start()
    await b.start()
    try:
        await ra.wait(
            lambda e: (
                e.type == "nearby" and any(d["fp"] == b.fingerprint for d in e.data["devices"])
            ),
            timeout=20,
        )
        await pair(a, ra, b, rb)
        assert ra.of("peer_up")[-1].data["transport"] == "lan"
        for i in range(50):
            await a.send_text(b.fingerprint, f"over lan {i}")
        await rb.wait(lambda e: len(rb.incoming()) == 50, timeout=20)
        assert [m["body"] for m in rb.incoming()] == [f"over lan {i}" for i in range(50)]
    finally:
        await a.stop()
        await b.stop()
