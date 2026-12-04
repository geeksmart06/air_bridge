"""Automated Build & Packaging Script for Air Bridge."""

import os
import sys
import subprocess
from pathlib import Path


def build():
    print("==================================================")
    print(" Building Air Bridge Standalone Binary...")
    print(" Lead Developer: Shaurya Bansal")
    print("==================================================")

    root_dir = Path(__file__).parent.resolve()
    spec_file = root_dir / "AirBridge.spec"

    if not spec_file.exists():
        print("Error: AirBridge.spec file not found!")
        sys.exit(1)

    python_executable = sys.executable
    cmd = [python_executable, "-m", "PyInstaller", "--noconfirm", str(spec_file)]

    print(f"Running command: {' '.join(cmd)}")
    result = subprocess.run(cmd, cwd=root_dir)

    if result.returncode != 0:
        print("❌ Build failed! Check PyInstaller output above.")
        sys.exit(result.returncode)

    dist_dir = root_dir / "dist"
    print("\n==================================================")
    print(" 🎉 Build Completed Successfully!")
    print("==================================================")

    if sys.platform == "darwin":
        app_path = dist_dir / "AirBridge.app"
        if app_path.exists():
            print(f"📦 macOS Bundle: {app_path}")
    elif sys.platform == "win32":
        exe_path = dist_dir / "AirBridge.exe"
        if exe_path.exists():
            print(f"📦 Windows Executable: {exe_path}")
    else:
        bin_path = dist_dir / "AirBridge"
        if bin_path.exists():
            print(f"📦 Linux Binary: {bin_path}")


if __name__ == "__main__":
    build()
