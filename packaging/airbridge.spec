# PyInstaller spec: `make build` -> dist/AirBridge.app (macOS) or dist/AirBridge/ (Windows/Linux)
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = Path(SPECPATH).parent
SRC = ROOT / "src"

hidden = []
for pkg in ("bleak", "bless", "webview", "zeroconf", "keyring.backends", "desktop_notifier",
            "websockets", "airbridge"):
    hidden += collect_submodules(pkg)

datas = [(str(SRC / "airbridge" / "ui" / "web"), "airbridge/ui/web")]
datas += collect_data_files("desktop_notifier")
if (SRC / "airbridge" / "_commit.txt").exists():  # written by `make build`
    datas.append((str(SRC / "airbridge" / "_commit.txt"), "airbridge"))

a = Analysis(
    [str(ROOT / "packaging" / "launch.py")],
    pathex=[str(SRC)],
    datas=datas,
    hiddenimports=hidden,
    excludes=["tkinter", "PyQt5", "PyQt6", "PySide2", "PySide6", "PIL", "pytest"],
    noarchive=False,
)
pyz = PYZ(a.pure)
icon = ROOT / "packaging" / ("AirBridge.icns" if sys.platform == "darwin" else "icon.ico")

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="AirBridge",
    console=False,
    icon=str(icon) if icon.exists() else None,
    target_arch=None,
)
coll = COLLECT(exe, a.binaries, a.datas, name="AirBridge")

if sys.platform == "darwin":
    app = BUNDLE(
        coll,
        name="AirBridge.app",
        icon=str(icon) if icon.exists() else None,
        bundle_identifier="app.airbridge.desktop",
        version="2.0.0",
        info_plist={
            "CFBundleName": "AirBridge",
            "CFBundleDisplayName": "AirBridge",
            "CFBundleShortVersionString": "2.0.0",
            "LSMinimumSystemVersion": "11.0",
            "NSHighResolutionCapable": True,
            "NSBluetoothAlwaysUsageDescription":
                "AirBridge uses Bluetooth to find and talk to nearby computers without the internet.",
            "NSLocalNetworkUsageDescription":
                "AirBridge looks for nearby computers on your local network when Bluetooth isn't enough.",
            "NSBonjourServices": ["_airbridge._tcp"],
        },
    )
