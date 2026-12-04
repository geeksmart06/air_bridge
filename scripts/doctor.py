"""`make doctor`: one screen to compare two machines side by side."""

from __future__ import annotations

import importlib.metadata as md
import platform
import re
import subprocess
import sys


def sh(*cmd: str) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=20).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def bluetooth() -> str:
    if sys.platform != "darwin":
        return "n/a"
    out = sh("system_profiler", "SPBluetoothDataType")
    m = re.search(r"State:\s*(\w+)", out)
    chip = re.search(r"Chipset:\s*(.+)", out)
    return (m.group(1).lower() if m else "unknown") + (
        f" ({chip.group(1).strip()})" if chip else ""
    )


def main() -> None:
    sys.path.insert(0, "src")
    from airbridge import __version__
    from airbridge.buildinfo import commit

    rows = [
        ("airbridge", f"{__version__}"),
        ("git commit", commit()),
        ("git branch", sh("git", "rev-parse", "--abbrev-ref", "HEAD") or "?"),
        ("python", f"{platform.python_version()} ({sys.executable})"),
    ]
    for pkg in (
        "bleak",
        "bless",
        "pyobjc-core",
        "cryptography",
        "zeroconf",
        "websockets",
        "pywebview",
        "keyring",
        "pyinstaller",
    ):
        try:
            rows.append((pkg, md.version(pkg)))
        except md.PackageNotFoundError:
            rows.append((pkg, "not installed"))
    if sys.platform == "darwin":
        rows += [
            ("macos", f"{sh('sw_vers', '-productVersion')} ({sh('sw_vers', '-buildVersion')})"),
            ("chip", sh("sysctl", "-n", "machdep.cpu.brand_string") or platform.machine()),
        ]
    else:
        rows.append(("os", platform.platform()))
    rows += [("bluetooth", bluetooth()), ("uv.lock sha", sh("shasum", "-a", "256", "uv.lock")[:12])]
    w = max(len(k) for k, _ in rows)
    for k, v in rows:
        print(f"{k:<{w}}  {v}")


if __name__ == "__main__":
    main()
