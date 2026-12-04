"""Small-file transfer: one encrypted envelope per file (header JSON + newline + bytes).

The reliability layer already chunks to the link MTU, retries, and resumes per chunk,
so a few-MB file needs nothing more. The receiver checks size and SHA-256 before it
accepts (and ACKs) the file.
"""

from __future__ import annotations

import hashlib
import json
import mimetypes
import re
import unicodedata
from dataclasses import asdict, dataclass
from pathlib import Path

MAX_FILE = 8 * 1024 * 1024  # BLE: 8 MB is ~46k chunks at a 185-byte MTU (limit 65535)


class FileError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class FileMeta:
    name: str
    size: int
    sha256: str
    mime: str

    def to_json(self, path: Path | None = None) -> str:
        d = asdict(self)
        if path is not None:
            d["path"] = str(path)
        return json.dumps(d)


def safe_name(name: str) -> str:
    name = unicodedata.normalize("NFC", Path(str(name)).name)
    name = re.sub(r"[\x00-\x1f\x7f/\\:]", "_", name).strip(" .")
    return (name or "file")[:120]


def meta_for(name: str, data: bytes) -> FileMeta:
    if len(data) > MAX_FILE:
        raise FileError(f"that file is too big. the limit is {MAX_FILE // (1024 * 1024)} mb.")
    n = safe_name(name)
    mime = mimetypes.guess_type(n)[0] or "application/octet-stream"
    return FileMeta(n, len(data), hashlib.sha256(data).hexdigest(), mime)


def pack(meta: FileMeta, data: bytes) -> bytes:
    return meta.to_json().encode() + b"\n" + data


def unpack(payload: bytes) -> tuple[FileMeta, bytes]:
    head, sep, data = payload.partition(b"\n")
    if not sep:
        raise FileError("no file header")
    try:
        d = json.loads(head)
        meta = FileMeta(safe_name(d["name"]), int(d["size"]), str(d["sha256"]), str(d["mime"]))
    except (ValueError, KeyError, TypeError) as e:
        raise FileError("bad file header") from e
    if meta.size != len(data) or meta.size > MAX_FILE:
        raise FileError("file size mismatch")
    if hashlib.sha256(data).hexdigest() != meta.sha256:
        raise FileError("file checksum mismatch")
    return meta, data


def store(folder: Path, file_id: str, meta: FileMeta, data: bytes) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{file_id}-{meta.name}"
    tmp = path.with_suffix(path.suffix + ".part")
    tmp.write_bytes(data)
    tmp.replace(path)
    return path
