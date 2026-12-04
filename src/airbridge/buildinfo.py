"""App version and the git commit it was built from, to spot mismatched peers."""

from __future__ import annotations

import functools
import subprocess
from pathlib import Path

from . import __version__

_HERE = Path(__file__).resolve().parent
_STAMP = _HERE / "_commit.txt"  # written by `make build`; not in git


@functools.cache
def commit() -> str:
    if _STAMP.exists():
        return _STAMP.read_text().strip() or "unknown"
    try:
        root = _HERE.parent.parent
        sha = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "--short=7", "HEAD"],
            capture_output=True,
            text=True,
            timeout=3,
            check=True,
        ).stdout.strip()
        dirty = subprocess.run(
            ["git", "-C", str(root), "status", "--porcelain", "--untracked-files=no"],
            capture_output=True,
            text=True,
            timeout=3,
        ).stdout.strip()
        return sha + ("-dirty" if dirty else "")
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def version_string() -> str:
    return f"{__version__} ({commit()})"
