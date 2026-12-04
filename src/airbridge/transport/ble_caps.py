"""Turn Bluetooth failures into plain words for the user."""

from __future__ import annotations

import asyncio
import signal
import sys

_PROBE = """
import asyncio
from bleak import BleakScanner
async def main():
    s = BleakScanner()
    await s.start()
    await asyncio.sleep(0.5)
    await s.stop()
asyncio.run(main())
"""

WAITING_FOR_PERMISSION = (
    "waiting for bluetooth. if your computer asked, allow it. if not, check "
    "system settings → privacy & security → bluetooth. using wi-fi for now."
)

KILLED_BY_MACOS = (
    "macos won't let airbridge use bluetooth when it's started from here. "
    "open the airbridge app, or allow bluetooth for your terminal. using wi-fi for now."
)


async def macos_bluetooth_allowed(timeout: float = 12.0) -> bool:
    """macOS aborts (SIGABRT) a process that touches CoreBluetooth when its host app has
    no Bluetooth usage description. Try it in a throwaway child so we can't be killed."""
    if sys.platform != "darwin" or getattr(sys, "frozen", False):
        return True  # the packaged .app declares NSBluetoothAlwaysUsageDescription
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        "-c",
        _PROBE,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        code = await asyncio.wait_for(proc.wait(), timeout)
    except TimeoutError:
        proc.kill()
        return True  # probably waiting on the permission prompt; let the real start try
    return code not in (-signal.SIGABRT, 128 + signal.SIGABRT, -signal.SIGKILL)


def explain(err: BaseException | None, central_only: bool = False) -> str:
    if central_only:
        return (
            "this computer's bluetooth can only look, not be seen. "
            "you can still reach devices that are visible, or use the same wi-fi."
        )
    msg = str(err or "").lower()
    if "turned off" in msg or "powered off" in msg or "poweredoff" in msg or "not powered" in msg:
        return "bluetooth is off. turn it on in settings."
    if "unauthorized" in msg or "not authorized" in msg or "permission" in msg or "denied" in msg:
        if sys.platform == "darwin":
            return (
                "airbridge needs bluetooth permission. allow it in "
                "system settings → privacy & security → bluetooth."
            )
        if sys.platform.startswith("linux"):
            return "no permission to use bluetooth. add yourself to the 'bluetooth' group."
        return "airbridge needs bluetooth permission. allow it in settings → privacy → bluetooth."
    if "unsupported" in msg or "no bluetooth" in msg or "not found" in msg or "no adapter" in msg:
        return "no bluetooth here. using wi-fi only."
    if isinstance(err, ImportError):
        return "bluetooth support isn't installed. using wi-fi only."
    return f"bluetooth isn't working ({msg or 'unknown error'}). using wi-fi only."
