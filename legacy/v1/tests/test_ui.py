"""UI Smoke Tests for Air Bridge PyQt6 Desktop Frontend."""

import os
import sys
import pytest
from PyQt6.QtWidgets import QApplication

from airbridge.crypto import generate_rsa_keypair, export_public_key_pem, get_fingerprint
from airbridge.mesh import MeshRouter
from airbridge.ui.setup_dialog import SetupDialog
from airbridge.ui.main_window import MainWindow

os.environ["QT_QPA_PLATFORM"] = "offscreen"


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication(sys.argv)
    yield app


def test_setup_dialog(qapp):
    dialog = SetupDialog(current_name="TestUser", key_fingerprint="node_1234567890abcdef")
    assert dialog.name_input.text() == "TestUser"
    assert dialog.get_username() == "TestUser"


def test_main_window_launch(qapp):
    priv_key, pub_key = generate_rsa_keypair()
    pub_pem = export_public_key_pem(pub_key)
    node_id = get_fingerprint(pub_pem)

    router = MeshRouter(node_id, "TestUser", pub_pem)

    window = MainWindow(
        mesh_router=router,
        private_key=priv_key,
        public_key_pem=pub_pem,
    )
    assert window is not None
    assert "TestUser" in window.windowTitle()
    assert window.node_id == node_id
    window.close()
