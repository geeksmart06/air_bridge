"""Per-profile paths. A profile lets two instances run side by side on one machine."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

from platformdirs import user_data_dir


@dataclass(frozen=True, slots=True)
class Profile:
    name: str
    root: Path

    @property
    def db(self) -> Path:
        return self.root / "airbridge.db"

    @property
    def files(self) -> Path:
        return self.root / "files"


def profile(name: str = "default", base: Path | None = None) -> Profile:
    if not re.fullmatch(r"[a-z0-9_-]{1,32}", name):
        raise ValueError("profile names use a-z, 0-9, - and _")
    home = os.environ.get("AIRBRIDGE_HOME")
    root = (base or Path(home or user_data_dir("AirBridge", appauthor=False))) / name
    root.mkdir(parents=True, exist_ok=True)
    return Profile(name, root)
