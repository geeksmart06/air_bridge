import pytest

from airbridge.core.crypto import (
    CryptoError,
    Handshake,
    Identity,
    ReplayError,
    ReplayWindow,
    Session,
    fingerprint,
)
from airbridge.core.protocol import EnvType


def handshake(a: Identity, b: Identity):
    i = Handshake(a, "alice", initiator=True)
    r = Handshake(b, "bob", initiator=False)
    m1 = i.start()
    m2 = r.receive(m1)
    m3 = i.receive(m2)
    assert r.receive(m3) is None
    return i.result, r.result


def test_handshake_agrees_on_keys_and_code():
    a, b = Identity.generate(), Identity.generate()
    ri, rr = handshake(a, b)
    assert ri.send_key == rr.recv_key and ri.recv_key == rr.send_key
    assert ri.send_key != ri.recv_key
    assert ri.sas == rr.sas and len(ri.sas) == 6 and ri.sas.isdigit()
    assert ri.peer_id_pub == b.public and rr.peer_id_pub == a.public
    assert ri.peer_name == "bob" and rr.peer_name == "alice"


def test_fresh_keys_every_handshake():
    a, b = Identity.generate(), Identity.generate()
    assert handshake(a, b)[0].send_key != handshake(a, b)[0].send_key


def test_identity_auth():
    a, b = Identity.generate(), Identity.generate()
    ri, rr = handshake(a, b)
    assert rr.check_auth(ri.auth_payload(a))
    assert ri.check_auth(rr.auth_payload(b))
    # A signature reflected back, or made by a different key, fails.
    assert not ri.check_auth(ri.auth_payload(a))
    assert not rr.check_auth(ri.auth_payload(Identity.generate()))


def test_mitm_gets_different_codes():
    """Mallory runs one handshake with each side. Both codes would have to match."""
    a, b, m = Identity.generate(), Identity.generate(), Identity.generate()
    a_side, _ = handshake(a, m)
    _, b_side = handshake(m, b)
    assert a_side.sas != b_side.sas or a_side.transcript != b_side.transcript
    # and Mallory cannot pass B's identity check on A's side
    assert not a_side.check_auth(b_side.auth_payload(b))


def test_commitment_mismatch_rejected():
    a, b = Identity.generate(), Identity.generate()
    i = Handshake(a, "a", True)
    r = Handshake(b, "b", False)
    r.receive(i.start())
    other = Handshake(a, "a", True)  # reveal a different ephemeral than committed
    other.start()
    m3 = other.receive(r._m[1])
    with pytest.raises(CryptoError, match="commitment"):
        r.receive(m3)


def test_malformed_hello():
    r = Handshake(Identity.generate(), "b", False)
    with pytest.raises(CryptoError):
        r.receive(b"\x02short")


def sessions():
    ri, rr = handshake(Identity.generate(), Identity.generate())
    return Session(ri), Session(rr)


def test_seal_open():
    s, r = sessions()
    env = s.seal(EnvType.TEXT, b"12345678", 5, 1000, b"hi there")
    hdr, pt = r.open(env)
    assert pt == b"hi there" and hdr.ctr == 5 and hdr.msg_id == b"12345678"


@pytest.mark.parametrize("pos", [0, 1, 5, 12, 20, 30, 40, -1])
def test_tamper_detected(pos):
    s, r = sessions()
    env = bytearray(s.seal(EnvType.TEXT, b"12345678", 1, 1000, b"pay bob 10"))
    env[pos] ^= 0x01
    with pytest.raises(CryptoError):
        r.open(bytes(env))


def test_wrong_direction_key_fails():
    s, _ = sessions()
    env = s.seal(EnvType.TEXT, b"12345678", 1, 1000, b"x")
    with pytest.raises(CryptoError):
        s.open(env)  # sender cannot open its own message with its recv key


def test_replay_rejected():
    s, r = sessions()
    env = s.seal(EnvType.TEXT, b"12345678", 1, 1000, b"x")
    r.open(env)
    with pytest.raises(ReplayError):
        r.open(env)


def test_out_of_order_within_window_ok_and_stale_rejected():
    s, r = sessions()
    envs = [s.seal(EnvType.TEXT, b"%08d" % i, i, 0, b"x") for i in range(1, 1200)]
    r.open(envs[1100])
    r.open(envs[500])  # 600 behind: still inside the 1024 window
    with pytest.raises(ReplayError):
        r.open(envs[10])  # too old


def test_replay_window_basics():
    w = ReplayWindow(8)
    assert not w.check(0)
    for n in (1, 3, 2, 10):
        w.accept(n)
    assert not w.check(3) and w.check(9) and not w.check(2)  # 2 is now outside 8
    with pytest.raises(ReplayError):
        w.accept(10)


def test_identity_roundtrip():
    a = Identity.generate()
    b = Identity.from_bytes(a.private_bytes())
    assert a.public == b.public and a.fingerprint == fingerprint(a.public)


def test_handshake_carries_versions_and_old_peers_still_work():
    a, b = Identity.generate(), Identity.generate()
    hi, hr = Handshake(a, "ann", True, "2.0 (aaaaaaa)"), Handshake(b, "bob", False, "2.0 (bbbbbbb)")
    m2 = hr.receive(hi.start())
    hr.receive(hi.receive(m2))
    assert hi.result.peer_version == "2.0 (bbbbbbb)" and hi.result.peer_name == "bob"
    assert hr.result.peer_version == "2.0 (aaaaaaa)" and hr.result.peer_name == "ann"
    assert hi.result.sas == hr.result.sas
    # a build without the version field: still pairs, version just unknown
    hi, hr = Handshake(a, "ann", True, "2.0 (aaaaaaa)"), Handshake(b, "bob", False)
    m2 = hr.receive(hi.start())
    hr.receive(hi.receive(m2))
    assert hi.result.peer_version == "" and hi.result.sas == hr.result.sas
