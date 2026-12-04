"""Wire formats: chunk frames (what goes on a link) and envelopes (one per logical message).

See PLAN.md §3 for the byte layouts.
"""

from __future__ import annotations

import struct
from collections.abc import Container
from dataclasses import dataclass
from enum import IntEnum, IntFlag

VERSION = 2

CHUNK_HDR = struct.Struct(">BB8sHH")  # version, kind, msg_id, index, total -> 14 bytes
ENV_HDR = struct.Struct(">BB8sQQQ")  # version, type, msg_id, seq, ctr, sent_at -> 34 bytes
ACK_BODY = struct.Struct(">BHHQ")  # flags, next_expected, base, bitmap -> 13 bytes

MSG_ID_LEN = 8
MAX_CHUNKS = 0xFFFF


class FrameError(ValueError):
    """A frame or envelope could not be parsed."""


class Kind(IntEnum):
    DATA = 0x01
    ACK = 0x02
    HELLO = 0x03
    PING = 0x04
    BYE = 0x05


class EnvType(IntEnum):
    TEXT = 1
    FILE_OFFER = 2
    FILE_CHUNK = 3
    FILE_DONE = 4
    RECEIPT = 5
    PAIR_CONFIRM = 6
    NAME_UPDATE = 7
    AUTH = 8


class AckFlag(IntFlag):
    NONE = 0
    DELIVERED = 1  # receiver decrypted, verified and stored the message
    REJECTED = 2  # receiver reassembled it but could not accept it; resend all


@dataclass(frozen=True, slots=True)
class Chunk:
    kind: Kind
    msg_id: bytes
    index: int
    total: int
    payload: bytes


def encode_chunk(c: Chunk) -> bytes:
    if len(c.msg_id) != MSG_ID_LEN:
        raise FrameError("msg_id must be 8 bytes")
    if not (1 <= c.total <= MAX_CHUNKS) or not (0 <= c.index < c.total):
        raise FrameError("bad chunk index/total")
    return CHUNK_HDR.pack(VERSION, c.kind, c.msg_id, c.index, c.total) + c.payload


def decode_chunk(frame: bytes) -> Chunk:
    if len(frame) < CHUNK_HDR.size:
        raise FrameError("frame too short")
    ver, kind, msg_id, index, total = CHUNK_HDR.unpack_from(frame)
    if ver != VERSION:
        raise FrameError(f"unsupported version {ver}")
    try:
        k = Kind(kind)
    except ValueError as e:
        raise FrameError(f"unknown kind {kind}") from e
    if total == 0 or index >= total:
        raise FrameError("bad chunk index/total")
    return Chunk(k, msg_id, index, total, frame[CHUNK_HDR.size :])


@dataclass(frozen=True, slots=True)
class Ack:
    """Selective ACK: everything below `next_expected`, plus a 64-chunk window at `base`.

    The window follows the newest chunk, so a stream of ACKs reports every chunk
    that arrived even while an early one is still missing.
    """

    flags: AckFlag
    next_expected: int  # every chunk index below this has arrived
    base: int  # bit i of bitmap -> chunk (base + i)
    bitmap: int

    def has(self, index: int) -> bool:
        if index < self.next_expected:
            return True
        off = index - self.base
        return 0 <= off < 64 and bool(self.bitmap >> off & 1)


def encode_ack(a: Ack) -> bytes:
    return ACK_BODY.pack(int(a.flags), a.next_expected, a.base, a.bitmap)


def decode_ack(payload: bytes) -> Ack:
    if len(payload) != ACK_BODY.size:
        raise FrameError("bad ack body")
    flags, nxt, base, bitmap = ACK_BODY.unpack(payload)
    return Ack(AckFlag(flags), nxt, base, bitmap)


def ack_for(
    received: Container[int],
    flags: AckFlag = AckFlag.NONE,
    near: int | None = None,
    start: int = 0,
) -> Ack:
    """`near`: newest chunk index (the window ends there). `start`: a known contiguous prefix."""
    nxt = start
    while nxt in received:
        nxt += 1
    base = nxt + 1 if near is None else max(nxt + 1, near - 63)
    bitmap = 0
    for i in range(64):
        if base + i in received:
            bitmap |= 1 << i
    return Ack(flags, nxt, base, bitmap)


@dataclass(frozen=True, slots=True)
class EnvHeader:
    type: EnvType
    msg_id: bytes
    seq: int
    ctr: int
    sent_at: int  # unix ms

    def pack(self) -> bytes:
        return ENV_HDR.pack(VERSION, self.type, self.msg_id, self.seq, self.ctr, self.sent_at)


def split_envelope(data: bytes) -> tuple[EnvHeader, bytes, bytes]:
    """Returns (header, header_bytes used as AAD, ciphertext)."""
    if len(data) < ENV_HDR.size + 16:
        raise FrameError("envelope too short")
    ver, typ, msg_id, seq, ctr, sent_at = ENV_HDR.unpack_from(data)
    if ver != VERSION:
        raise FrameError(f"unsupported version {ver}")
    try:
        t = EnvType(typ)
    except ValueError as e:
        raise FrameError(f"unknown envelope type {typ}") from e
    return EnvHeader(t, msg_id, seq, ctr, sent_at), data[: ENV_HDR.size], data[ENV_HDR.size :]
