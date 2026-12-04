"""Identity keys, the 3-message commit/reveal handshake, the 6-digit SAS, and session AEAD.

Handshake (PLAN.md §4):
  m1  I -> R : 0x01 | SHA256(eI_pub || nI)
  m2  R -> I : 0x02 | eR_pub(32) | nR(16) | idR_pub(32) | name
  m3  I -> R : 0x03 | eI_pub(32) | nI(16) | idI_pub(32) | name
  th  = SHA256(m1 || m2 || m3)
  keys = HKDF(X25519(eI, eR), salt=th, info="airbridge/v2/session") -> k_I->R || k_R->I
  sas  = HKDF(..., info="airbridge/v2/sas") as u32 mod 10^6
Each side then proves its identity with an Ed25519 signature over th (sent sealed as AUTH).
"""

from __future__ import annotations

import hashlib
import hmac
import os
import struct
from dataclasses import dataclass

from cryptography.exceptions import InvalidSignature, InvalidTag
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from .protocol import EnvHeader, EnvType, split_envelope

RAW = serialization.Encoding.Raw
PUB_RAW = serialization.PublicFormat.Raw
PRIV_RAW = serialization.PrivateFormat.Raw
NOENC = serialization.NoEncryption()

SESSION_INFO = b"airbridge/v2/session"
SAS_INFO = b"airbridge/v2/sas"
AUTH_LABEL = b"airbridge/v2/auth"
MAX_NAME = 64
MAX_VERSION = 48


class CryptoError(Exception):
    """Handshake or decryption failed (tampering, wrong key, bad input)."""


class ReplayError(CryptoError):
    """A sequence number was already used or is too old."""


def fingerprint(id_pub: bytes) -> str:
    return hashlib.sha256(id_pub).digest()[:8].hex()


class Identity:
    """A device's long-term Ed25519 key."""

    def __init__(self, key: Ed25519PrivateKey) -> None:
        self._key = key
        self.public = key.public_key().public_bytes(RAW, PUB_RAW)
        self.fingerprint = fingerprint(self.public)

    @classmethod
    def generate(cls) -> Identity:
        return cls(Ed25519PrivateKey.generate())

    @classmethod
    def from_bytes(cls, raw: bytes) -> Identity:
        return cls(Ed25519PrivateKey.from_private_bytes(raw))

    def private_bytes(self) -> bytes:
        return self._key.private_bytes(RAW, PRIV_RAW, NOENC)

    def sign(self, data: bytes) -> bytes:
        return self._key.sign(data)


def verify(id_pub: bytes, sig: bytes, data: bytes) -> bool:
    try:
        Ed25519PublicKey.from_public_bytes(id_pub).verify(sig, data)
        return True
    except (InvalidSignature, ValueError):
        return False


def _hkdf(secret: bytes, salt: bytes, info: bytes, n: int) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=n, salt=salt, info=info).derive(secret)


def _hello(tag: int, e_pub: bytes, nonce: bytes, id_pub: bytes, name: str, version: str) -> bytes:
    # name, then NUL + "version (commit)": older peers just see a longer name.
    name_b = name.encode()[:MAX_NAME].replace(b"\x00", b"")
    tail = b"\x00" + version.encode()[:MAX_VERSION] if version else b""
    return bytes([tag]) + e_pub + nonce + id_pub + name_b + tail


def _parse_hello(msg: bytes, tag: int) -> tuple[bytes, bytes, bytes, str, str]:
    if len(msg) < 81 or msg[0] != tag:
        raise CryptoError("malformed hello")
    name_b, _, ver_b = msg[81:].partition(b"\x00")
    try:
        name, version = name_b.decode(), ver_b.decode()
    except UnicodeDecodeError as e:
        raise CryptoError("malformed hello name") from e
    return msg[1:33], msg[33:49], msg[49:81], name, version


@dataclass(frozen=True, slots=True)
class HandshakeResult:
    send_key: bytes
    recv_key: bytes
    transcript: bytes
    sas: str  # "048213"
    peer_id_pub: bytes
    peer_name: str
    initiator: bool
    peer_version: str = ""  # "2.0.0a1 (a1b2c3d)"; empty for builds that predate it

    def auth_payload(self, me: Identity) -> bytes:
        return me.sign(self._auth_data(self.initiator))

    def check_auth(self, sig: bytes) -> bool:
        return verify(self.peer_id_pub, sig, self._auth_data(not self.initiator))

    def _auth_data(self, from_initiator: bool) -> bytes:
        return AUTH_LABEL + (b"I" if from_initiator else b"R") + self.transcript


class Handshake:
    """One side of a handshake. Feed it messages in order; it returns what to send next."""

    def __init__(self, me: Identity, name: str, initiator: bool, version: str = "") -> None:
        self.me = me
        self.name = name
        self.version = version
        self.initiator = initiator
        self._eph = X25519PrivateKey.generate()
        self._e_pub = self._eph.public_key().public_bytes(RAW, PUB_RAW)
        self._nonce = os.urandom(16)
        self._m: list[bytes] = []
        self._commit: bytes | None = None
        self.result: HandshakeResult | None = None

    def start(self) -> bytes:
        """Initiator only: produce m1."""
        assert self.initiator and not self._m
        m1 = b"\x01" + hashlib.sha256(self._e_pub + self._nonce).digest()
        self._m.append(m1)
        return m1

    def receive(self, msg: bytes) -> bytes | None:
        """Process the peer's next message. Returns our reply, or None when done."""
        if self.initiator:
            if len(self._m) != 1:
                raise CryptoError("unexpected handshake message")
            e_r, _n_r, id_r, name_r, ver_r = _parse_hello(msg, 0x02)
            m3 = _hello(0x03, self._e_pub, self._nonce, self.me.public, self.name, self.version)
            self._m += [msg, m3]
            self._finish(e_r, id_r, name_r, ver_r)
            return m3
        if not self._m:
            if len(msg) != 33 or msg[0] != 0x01:
                raise CryptoError("malformed commit")
            self._commit = msg[1:]
            m2 = _hello(0x02, self._e_pub, self._nonce, self.me.public, self.name, self.version)
            self._m += [msg, m2]
            return m2
        if len(self._m) == 2:
            e_i, n_i, id_i, name_i, ver_i = _parse_hello(msg, 0x03)
            if not hmac.compare_digest(hashlib.sha256(e_i + n_i).digest(), self._commit or b""):
                raise CryptoError("commitment mismatch")
            self._m.append(msg)
            self._finish(e_i, id_i, name_i, ver_i)
            return None
        raise CryptoError("unexpected handshake message")

    def _finish(self, peer_e: bytes, peer_id: bytes, peer_name: str, peer_version: str) -> None:
        try:
            ss = self._eph.exchange(X25519PublicKey.from_public_bytes(peer_e))
        except ValueError as e:  # low-order point
            raise CryptoError("bad ephemeral key") from e
        th = hashlib.sha256(b"".join(self._m)).digest()
        k = _hkdf(ss, th, SESSION_INFO, 64)
        k_i, k_r = k[:32], k[32:]
        sas_n = struct.unpack(">I", _hkdf(ss, th, SAS_INFO, 4))[0] % 1_000_000
        self.result = HandshakeResult(
            send_key=k_i if self.initiator else k_r,
            recv_key=k_r if self.initiator else k_i,
            transcript=th,
            sas=f"{sas_n:06d}",
            peer_id_pub=peer_id,
            peer_name=peer_name,
            initiator=self.initiator,
            peer_version=peer_version,
        )


class ReplayWindow:
    """Sliding window of accepted sequence numbers (RFC 4303 style)."""

    def __init__(self, size: int = 1024) -> None:
        self.size = size
        self.top = 0  # highest seq accepted; seq numbers start at 1
        self.bits = 0  # bit i set -> (top - i) accepted

    def check(self, seq: int) -> bool:
        if seq == 0:
            return False
        if seq > self.top:
            return True
        off = self.top - seq
        return off < self.size and not (self.bits >> off & 1)

    def accept(self, seq: int) -> None:
        if not self.check(seq):
            raise ReplayError(f"replayed or stale seq {seq}")
        if seq > self.top:
            shift = seq - self.top
            self.bits = ((self.bits << shift) | 1) & ((1 << self.size) - 1)
            self.top = seq
        else:
            self.bits |= 1 << (self.top - seq)


def _nonce(seq: int) -> bytes:
    return b"\x00\x00\x00\x00" + seq.to_bytes(8, "big")


class Session:
    """Directional AES-256-GCM keys for one connection."""

    def __init__(self, hs: HandshakeResult) -> None:
        self._tx = AESGCM(hs.send_key)
        self._rx = AESGCM(hs.recv_key)
        self._seq = 0
        self.window = ReplayWindow()

    def seal(self, typ: EnvType, msg_id: bytes, ctr: int, sent_at: int, plaintext: bytes) -> bytes:
        self._seq += 1
        hdr = EnvHeader(typ, msg_id, self._seq, ctr, sent_at).pack()
        return hdr + self._tx.encrypt(_nonce(self._seq), plaintext, hdr)

    def open(self, envelope: bytes) -> tuple[EnvHeader, bytes]:
        try:
            hdr, aad, ct = split_envelope(envelope)
        except ValueError as e:
            raise CryptoError(str(e)) from e
        if not self.window.check(hdr.seq):
            raise ReplayError(f"replayed or stale seq {hdr.seq}")
        try:
            pt = self._rx.decrypt(_nonce(hdr.seq), ct, aad)
        except InvalidTag as e:
            raise CryptoError("authentication failed") from e
        self.window.accept(hdr.seq)
        return hdr, pt
