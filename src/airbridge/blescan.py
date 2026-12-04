"""`airbridge ble-scan`: list what this computer hears over Bluetooth, for troubleshooting."""

from __future__ import annotations

import asyncio
import contextlib
import os
import signal
import subprocess
import sys
from typing import Any

from .transport.ble import NAME_PREFIX, SERVICE, parse_advert_name
from .transport.ble_caps import explain


async def scan(seconds: float) -> int:
    from bleak import BleakScanner

    seen: dict[str, tuple[Any, Any]] = {}

    def on(device: Any, adv: Any) -> None:
        seen[str(device.address)] = (device, adv)

    print(f"listening for {seconds:.0f} s… (the other computer should have airbridge open)")
    try:
        async with BleakScanner(on):
            await asyncio.sleep(seconds)
    except Exception as e:
        print(f"\nbluetooth problem: {explain(e)}\n  ({type(e).__name__}: {e})")
        return 2

    ours, others = [], []
    for addr, (d, adv) in seen.items():
        name = adv.local_name or d.name
        uuids = {str(u).lower() for u in (adv.service_uuids or [])}
        is_ours = SERVICE in uuids or (name or "").startswith(NAME_PREFIX)
        (ours if is_ours else others).append((adv.rssi, addr, name, SERVICE in uuids))
    print(f"\nheard {len(seen)} bluetooth devices, {len(ours)} look like airbridge:\n")
    for rssi, addr, name, has_uuid in sorted(ours, reverse=True):
        fp = parse_advert_name(name)
        print(f"  {rssi:>4} dBm  {addr}")
        print(f"            name {name!r}  → fingerprint {fp or 'NOT READABLE (name shortened?)'}")
        print(f"            airbridge service uuid in advert: {'yes' if has_uuid else 'no'}")
    if not ours:
        print("  none. on the other computer: is airbridge open, and does its top-right corner")
        print("  say 'ble ●'? its diagnostics (⌘⇧D) show the bluetooth status in words.")
    print(f"\n{len(others)} other devices (strongest first):")
    for rssi, addr, name, _ in sorted(others, reverse=True)[:12]:
        print(f"  {rssi:>4} dBm  {addr}  {name or '-'}")
    return 0 if ours else 1


def main(seconds: float) -> int:
    if sys.platform == "darwin" and not os.environ.get("AIRBRIDGE_SCAN_CHILD"):
        # macOS kills (SIGABRT) a process whose host app has no Bluetooth permission.
        # Scan in a child so we can explain instead of just dying.
        cmd = (
            [sys.executable]
            if getattr(sys, "frozen", False)
            else [sys.executable, "-m", "airbridge"]
        )
        env = {**os.environ, "AIRBRIDGE_SCAN_CHILD": "1"}
        try:
            code = subprocess.call([*cmd, "ble-scan", "--seconds", str(seconds)], env=env)
        except KeyboardInterrupt:
            return 130
        if code in (-signal.SIGABRT, 128 + signal.SIGABRT):
            print(
                "\nmacos stopped the scan: the app you ran this from (terminal, iterm…) has no\n"
                "bluetooth permission. allow it in system settings → privacy & security →\n"
                "bluetooth, then quit and reopen it and run this again."
            )
            return 3
        return code
    with contextlib.suppress(KeyboardInterrupt):
        return asyncio.run(scan(seconds))
    return 130
