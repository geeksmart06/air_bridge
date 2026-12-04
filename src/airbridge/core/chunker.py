"""Split a payload into link-sized chunk frames and put it back together."""

from __future__ import annotations

import time

from .protocol import CHUNK_HDR, MAX_CHUNKS, Chunk, FrameError, Kind


def chunk_payload_size(mtu: int) -> int:
    size = mtu - CHUNK_HDR.size
    if size < 1:
        raise ValueError(f"mtu {mtu} too small for a {CHUNK_HDR.size}-byte header")
    return size


def split(kind: Kind, msg_id: bytes, payload: bytes, mtu: int) -> list[Chunk]:
    size = chunk_payload_size(mtu)
    total = max(1, -(-len(payload) // size))
    if total > MAX_CHUNKS:
        raise ValueError("payload too large for this mtu")
    return [Chunk(kind, msg_id, i, total, payload[i * size : (i + 1) * size]) for i in range(total)]


class Reassembly:
    """Collects the chunks of one message."""

    __slots__ = ("contiguous", "kind", "last", "parts", "total", "updated")

    def __init__(self, kind: Kind, total: int) -> None:
        self.kind = kind
        self.total = total
        self.parts: dict[int, bytes] = {}
        self.updated = time.monotonic()
        self.last = 0  # newest index received
        self.contiguous = 0  # every index below this has arrived

    def add(self, c: Chunk) -> bool:
        """Add a chunk. Returns True if it was new."""
        if c.total != self.total or c.kind != self.kind:
            raise FrameError("chunk does not match its message")
        self.updated = time.monotonic()
        if c.index in self.parts:
            return False
        self.parts[c.index] = c.payload
        self.last = c.index
        while self.contiguous in self.parts:
            self.contiguous += 1
        return True

    @property
    def complete(self) -> bool:
        return len(self.parts) == self.total

    def received(self) -> frozenset[int]:
        return frozenset(self.parts)

    def join(self) -> bytes:
        if not self.complete:
            raise FrameError("message incomplete")
        return b"".join(self.parts[i] for i in range(self.total))
