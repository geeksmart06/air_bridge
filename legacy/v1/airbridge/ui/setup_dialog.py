"""First-time setup and identity initialization dialog for Air Bridge."""

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QDialog,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QFrame,
    QMessageBox,
)


class SetupDialog(QDialog):
    """Dialog for creating user display name and initializing E2E identity."""

    def __init__(self, current_name: str = "", key_fingerprint: str = "", parent=None):
        super().__init__(parent)
        self.setWindowTitle("Air Bridge - Setup Identity")
        self.setFixedSize(440, 360)
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.CustomizeWindowHint | Qt.WindowType.WindowTitleHint)

        self.username = current_name
        self.key_fingerprint = key_fingerprint

        self._init_ui()

    def _init_ui(self):
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(24, 24, 24, 24)

        container = QFrame()
        container.setObjectName("SetupContainer")
        container_layout = QVBoxLayout(container)
        container_layout.setSpacing(16)

        # Title & Subtitle
        title = QLabel("Air Bridge")
        title.setObjectName("TitleLabel")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)

        subtitle = QLabel("Offline Peer-to-Peer Encrypted Desktop Messenger")
        subtitle.setStyleSheet("color: #A1A1AA; font-size: 13px;")
        subtitle.setAlignment(Qt.AlignmentFlag.AlignCenter)

        container_layout.addWidget(title)
        container_layout.addWidget(subtitle)
        container_layout.addSpacing(10)

        # Username Field
        name_label = QLabel("Choose Display Name:")
        name_label.setStyleSheet("color: #E2E8F0; font-size: 13px; font-weight: bold;")
        self.name_input = QLineEdit()
        self.name_input.setPlaceholderText("e.g. Alice, Bob, Shaurya")
        self.name_input.setText(self.username)

        container_layout.addWidget(name_label)
        container_layout.addWidget(self.name_input)

        # Crypto Status Label
        crypto_box = QFrame()
        crypto_box.setStyleSheet("background-color: #202024; border-radius: 8px; padding: 10px;")
        crypto_layout = QVBoxLayout(crypto_box)
        crypto_layout.setContentsMargins(8, 8, 8, 8)

        crypto_title = QLabel("🔒 Identity & Encryption")
        crypto_title.setStyleSheet("font-size: 12px; font-weight: bold; color: #10B981;")

        fp_text = f"Node ID: {self.key_fingerprint}" if self.key_fingerprint else "RSA-2048 key pair ready"
        crypto_desc = QLabel(f"RSA-2048 / AES-256-GCM\n{fp_text}")
        crypto_desc.setStyleSheet("font-size: 11px; color: #A1A1AA;")

        crypto_layout.addWidget(crypto_title)
        crypto_layout.addWidget(crypto_desc)
        container_layout.addWidget(crypto_box)

        # Action Button
        self.start_button = QPushButton("Launch Air Bridge")
        self.start_button.setObjectName("PrimaryButton")
        self.start_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.start_button.clicked.connect(self._on_submit)

        container_layout.addWidget(self.start_button)
        main_layout.addWidget(container)

    def _on_submit(self):
        name = self.name_input.text().strip()
        if not name:
            QMessageBox.warning(self, "Validation Error", "Please enter a valid display name.")
            return

        self.username = name
        self.accept()

    def get_username(self) -> str:
        return self.username
