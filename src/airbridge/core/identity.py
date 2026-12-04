"""Load or create this device's identity key, kept in the OS keychain."""

from __future__ import annotations

import base64
import logging
import os
from pathlib import Path

from .crypto import Identity

log = logging.getLogger(__name__)


def load_identity(profile: str, fallback_dir: Path) -> tuple[Identity, str]:
    """Returns (identity, where it is stored: 'keychain' or 'file')."""
    service = f"airbridge.{profile}"
    if os.environ.get("AIRBRIDGE_KEYSTORE") == "file":
        return _file_identity(fallback_dir / "identity.key"), "file"
    try:
        import keyring
        from keyring.errors import KeyringError

        try:
            raw = keyring.get_password(service, "identity")
            if raw:
                return Identity.from_bytes(base64.b64decode(raw)), "keychain"
            ident = Identity.generate()
            keyring.set_password(
                service, "identity", base64.b64encode(ident.private_bytes()).decode()
            )
            return ident, "keychain"
        except KeyringError as e:
            log.warning("keychain unavailable (%s); using a private file", e)
    except ImportError:
        pass
    return _file_identity(fallback_dir / "identity.key"), "file"


def _file_identity(path: Path) -> Identity:
    if path.exists():
        return Identity.from_bytes(path.read_bytes())
    path.parent.mkdir(parents=True, exist_ok=True)
    ident = Identity.generate()
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(ident.private_bytes())
    return ident
