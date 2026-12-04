"""Air Bridge Entry Point.

Initializes identity, PyQt6 GUI, qasync event loop, and Bluetooth Mesh engine.
"""

import argparse
import asyncio
import json
import logging
import sys
from pathlib import Path

from PyQt6.QtWidgets import QApplication
import qasync

from airbridge.crypto import get_or_create_keypair, get_fingerprint
from airbridge.mesh import MeshRouter, AIRBRIDGE_MESH_PORT
from airbridge.ui.setup_dialog import SetupDialog
from airbridge.ui.main_window import MainWindow

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("airbridge.main")


def load_user_config() -> dict:
    config_path = Path.home() / ".airbridge" / "config.json"
    if config_path.exists():
        try:
            return json.loads(config_path.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def save_user_config(config: dict):
    config_dir = Path.home() / ".airbridge"
    config_dir.mkdir(parents=True, exist_ok=True)
    config_path = config_dir / "config.json"
    config_path.write_text(json.dumps(config, indent=2), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description="Air Bridge - Offline P2P Encrypted Messenger")
    parser.add_argument("--name", type=str, help="Override display name")
    parser.add_argument("--port", type=int, default=AIRBRIDGE_MESH_PORT, help="Port for local P2P socket mesh listener")
    args = parser.parse_args()

    # 1. Initialize RSA Keypair & Identity
    priv_key, pub_key, priv_pem, pub_pem = get_or_create_keypair()
    node_id = get_fingerprint(pub_pem)
    logger.info(f"Loaded identity node_id: {node_id}")

    # 2. Create PyQt6 Application
    app = QApplication(sys.argv)
    app.setApplicationName("Air Bridge")

    # 3. Load or Prompt for Username
    config = load_user_config()
    username = args.name or config.get("username", "")

    if not username:
        dialog = SetupDialog(current_name=username, key_fingerprint=node_id)
        if dialog.exec() == SetupDialog.DialogCode.Accepted:
            username = dialog.get_username()
            config["username"] = username
            save_user_config(config)
        else:
            logger.info("Setup canceled by user. Exiting.")
            sys.exit(0)

    # 4. Instantiate Mesh Router
    mesh_router = MeshRouter(
        node_id=node_id,
        username=username,
        public_key_pem=pub_pem,
        listen_port=args.port,
    )

    # 5. Integrate qasync Event Loop
    loop = qasync.QEventLoop(app)
    asyncio.set_event_loop(loop)

    async def main_async():
        # Start async mesh router background task
        await mesh_router.start()

        # Build and display main GUI window
        window = MainWindow(
            mesh_router=mesh_router,
            private_key=priv_key,
            public_key_pem=pub_pem,
        )
        window.show()

        # Keep running until window is closed
        await loop.create_future()

    try:
        with loop:
            loop.run_until_complete(main_async())
    except (KeyboardInterrupt, asyncio.CancelledError):
        logger.info("Shutting down Air Bridge...")
    finally:
        loop.run_until_complete(mesh_router.stop())


if __name__ == "__main__":
    main()
