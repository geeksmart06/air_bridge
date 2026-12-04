import os

import pytest

from airbridge.core.chunker import Reassembly, split
from airbridge.core.protocol import (
    Ack,
    AckFlag,
    Chunk,
    EnvHeader,
    EnvType,
    FrameError,
    Kind,
    ack_for,
    decode_ack,
    decode_chunk,
    encode_ack,
    encode_chunk,
    split_envelope,
)


def test_chunk_roundtrip():
    c = Chunk(Kind.DATA, b"12345678", 3, 9, b"hello")
    frame = encode_chunk(c)
    assert len(frame) == 14 + 5
    assert decode_chunk(frame) == c


@pytest.mark.parametrize(
    "frame",
    [
        b"\x02\x01",  # too short
        b"\x01\x01" + b"x" * 8 + b"\x00\x00\x00\x01",  # wrong version
        b"\x02\x77" + b"x" * 8 + b"\x00\x00\x00\x01",  # unknown kind
        b"\x02\x01" + b"x" * 8 + b"\x00\x05\x00\x05",  # index >= total
        b"\x02\x01" + b"x" * 8 + b"\x00\x00\x00\x00",  # total 0
    ],
)
def test_bad_frames_rejected(frame):
    with pytest.raises(FrameError):
        decode_chunk(frame)


def test_ack_roundtrip_and_selective_bits():
    got = {0, 1, 2, 4, 7, 60}
    a = ack_for(got, AckFlag.DELIVERED)
    assert a.next_expected == 3 and a.base == 4
    b = decode_ack(encode_ack(a))
    assert b == a
    assert all(b.has(i) for i in got)
    assert not b.has(3) and not b.has(5)
    assert b.flags & AckFlag.DELIVERED


def test_ack_bad_length():
    with pytest.raises(FrameError):
        decode_ack(b"\x00")


def test_envelope_header_split():
    h = EnvHeader(EnvType.TEXT, b"abcdefgh", 7, 3, 1_700_000_000_000)
    data = h.pack() + b"c" * 20
    got, aad, ct = split_envelope(data)
    assert got == h and aad == h.pack() and ct == b"c" * 20


@pytest.mark.parametrize("mtu", [20, 23, 185, 512, 16 * 1024 + 14])
@pytest.mark.parametrize("size", [0, 1, 6, 1000, 40_000])
def test_split_and_reassemble(mtu, size):
    payload = os.urandom(size)
    chunks = split(Kind.DATA, b"m" * 8, payload, mtu)
    assert all(len(encode_chunk(c)) <= mtu for c in chunks)
    r = Reassembly(Kind.DATA, chunks[0].total)
    for c in reversed(chunks):  # out of order
        assert r.add(decode_chunk(encode_chunk(c)))
    assert r.complete and r.join() == payload


def test_reassembly_duplicates_and_mismatch():
    chunks = split(Kind.DATA, b"m" * 8, b"x" * 100, 64)
    r = Reassembly(Kind.DATA, chunks[0].total)
    assert r.add(chunks[0]) is True
    assert r.add(chunks[0]) is False
    assert not r.complete
    with pytest.raises(FrameError):
        r.join()
    with pytest.raises(FrameError):
        r.add(Chunk(Kind.DATA, b"m" * 8, 0, 99, b""))


def test_mtu_too_small():
    with pytest.raises(ValueError):
        split(Kind.DATA, b"m" * 8, b"x", 14)


def test_ack_has_beyond_bitmap():
    assert not Ack(AckFlag.NONE, 0, 1, 0).has(500)


def test_ack_window_follows_newest_chunk():
    got = set(range(1, 1000))  # chunk 0 lost, everything after arrived
    a = ack_for(got, near=999)
    assert a.next_expected == 0 and not a.has(0)
    assert all(a.has(i) for i in range(936, 1000))  # the newest 64 are reported
