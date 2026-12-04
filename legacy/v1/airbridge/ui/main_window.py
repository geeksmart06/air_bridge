"""Main Window GUI for Air Bridge."""

import asyncio
import logging
import time
from typing import Dict, Optional

from PyQt6.QtCore import Qt, pyqtSignal, QObject
from PyQt6.QtWidgets import (
    QMainWindow,
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QListWidget,
    QListWidgetItem,
    QScrollArea,
    QFrame,
    QSplitter,
)

from airbridge.crypto import encrypt_hybrid, decrypt_hybrid, get_fingerprint
from airbridge.mesh import MeshRouter, PeerInfo, MeshPacket
from airbridge.ui.styles import DARK_THEME_QSS

logger = logging.getLogger("airbridge.ui")


class BridgeSignalHub(QObject):
    """Qt Signal Hub for thread-safe UI updates from async callbacks."""
    peer_discovered = pyqtSignal(object)  # PeerInfo
    peer_lost = pyqtSignal(str)          # node_id
    message_received = pyqtSignal(object) # MeshPacket


class PeerListItemWidget(QWidget):
    """Custom widget for peer items in the sidebar list."""

    def __init__(self, peer: PeerInfo, parent=None):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(10)

        # Avatar circle
        avatar_text = (peer.username[0] if peer.username else "?").upper()
        self.avatar = QLabel(avatar_text)
        self.avatar.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.avatar.setStyleSheet(
            "background-color: #6C5CE7; color: white; font-weight: bold; "
            "border-radius: 18px; min-width: 36px; max-width: 36px; min-height: 36px; max-height: 36px;"
        )
        layout.addWidget(self.avatar)

        # Info column
        info_layout = QVBoxLayout()
        info_layout.setSpacing(2)

        self.name_label = QLabel(peer.username)
        self.name_label.setStyleSheet("font-weight: bold; color: #F4F4F5; font-size: 14px;")

        hop_text = "Direct BLE Node" if peer.is_direct else f"Mesh Relay ({peer.hop_count} hops)"
        color = "#10B981" if peer.is_direct else "#F59E0B"
        self.sub_label = QLabel(f"🟢 {hop_text}")
        self.sub_label.setStyleSheet(f"color: {color}; font-size: 11px;")

        info_layout.addWidget(self.name_label)
        info_layout.addWidget(self.sub_label)

        layout.addLayout(info_layout)
        layout.addStretch()


class MainWindow(QMainWindow):
    """Main Application Window for Air Bridge."""

    def __init__(
        self,
        mesh_router: MeshRouter,
        private_key,
        public_key_pem: str,
        parent=None,
    ):
        super().__init__(parent)
        self.mesh_router = mesh_router
        self.private_key = private_key
        self.public_key_pem = public_key_pem
        self.node_id = mesh_router.node_id
        self.username = mesh_router.username

        self.active_peer_id: Optional[str] = None
        self.peer_map: Dict[str, PeerInfo] = {}  # node_id -> PeerInfo
        self.chat_histories: Dict[str, list] = {}  # node_id -> list of message dicts

        self.signals = BridgeSignalHub()
        self._init_signals()
        self._init_ui()
        self._register_mesh_callbacks()

        self.setStyleSheet(DARK_THEME_QSS)

    def _init_signals(self):
        self.signals.peer_discovered.connect(self._on_peer_discovered_ui)
        self.signals.peer_lost.connect(self._on_peer_lost_ui)
        self.signals.message_received.connect(self._on_message_received_ui)

    def _register_mesh_callbacks(self):
        self.mesh_router.register_callbacks(
            on_peer_discovered=lambda p: self.signals.peer_discovered.emit(p),
            on_peer_lost=lambda nid: self.signals.peer_lost.emit(nid),
            on_message_received=lambda pkt: self.signals.message_received.emit(pkt),
        )

    def _init_ui(self):
        self.setWindowTitle(f"Air Bridge - {self.username} ({self.node_id[:12]})")
        self.resize(1000, 680)

        central_widget = QWidget()
        self.setCentralWidget(central_widget)

        main_layout = QHBoxLayout(central_widget)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        splitter = QSplitter(Qt.Orientation.Horizontal)

        # ---------------- Left Sidebar ----------------
        sidebar = QWidget()
        sidebar.setObjectName("SidebarWidget")
        sidebar.setMinimumWidth(280)
        sidebar.setMaximumWidth(360)
        sidebar_layout = QVBoxLayout(sidebar)
        sidebar_layout.setContentsMargins(14, 14, 14, 14)
        sidebar_layout.setSpacing(12)

        # User Profile Header
        profile_card = QFrame()
        profile_card.setObjectName("UserProfileCard")
        profile_layout = QHBoxLayout(profile_card)

        avatar_text = (self.username[0] if self.username else "U").upper()
        avatar = QLabel(avatar_text)
        avatar.setObjectName("AvatarLabel")
        avatar.setAlignment(Qt.AlignmentFlag.AlignCenter)

        profile_info = QVBoxLayout()
        profile_name = QLabel(self.username)
        profile_name.setStyleSheet("font-weight: bold; font-size: 15px; color: #F4F4F5;")
        node_lbl = QLabel(f"ID: {self.node_id[:16]}...")
        node_lbl.setStyleSheet("font-size: 11px; color: #A1A1AA;")
        profile_info.addWidget(profile_name)
        profile_info.addWidget(node_lbl)

        profile_layout.addWidget(avatar)
        profile_layout.addLayout(profile_info)
        profile_layout.addStretch()

        sidebar_layout.addWidget(profile_card)

        # Search Bar
        self.search_box = QLineEdit()
        self.search_box.setObjectName("SearchBox")
        self.search_box.setPlaceholderText("🔍 Filter nearby peers...")
        self.search_box.textChanged.connect(self._filter_peers)
        sidebar_layout.addWidget(self.search_box)

        # Discovered Peer List Header
        peers_hdr_layout = QHBoxLayout()
        peers_hdr = QLabel("NEARBY NODES")
        peers_hdr.setStyleSheet("font-size: 11px; font-weight: bold; color: #71717A; letter-spacing: 1px;")
        self.peer_count_lbl = QLabel("0 online")
        self.peer_count_lbl.setStyleSheet("font-size: 11px; color: #10B981;")

        peers_hdr_layout.addWidget(peers_hdr)
        peers_hdr_layout.addStretch()
        peers_hdr_layout.addWidget(self.peer_count_lbl)
        sidebar_layout.addLayout(peers_hdr_layout)

        # Peer List Widget
        self.peer_list_widget = QListWidget()
        self.peer_list_widget.itemSelectionChanged.connect(self._on_peer_selected)
        sidebar_layout.addWidget(self.peer_list_widget)

        splitter.addWidget(sidebar)

        # ---------------- Right Chat Main ----------------
        chat_main = QWidget()
        chat_main.setObjectName("ChatMainWidget")
        chat_layout = QVBoxLayout(chat_main)
        chat_layout.setContentsMargins(0, 0, 0, 0)
        chat_layout.setSpacing(0)

        # Chat Header
        self.chat_header = QFrame()
        self.chat_header.setObjectName("ChatHeader")
        header_layout = QHBoxLayout(self.chat_header)
        header_layout.setContentsMargins(20, 12, 20, 12)

        header_info = QVBoxLayout()
        self.chat_title = QLabel("Select a nearby node to start chatting")
        self.chat_title.setObjectName("HeaderTitle")
        self.chat_subtitle = QLabel("Air Bridge P2P Mesh Network")
        self.chat_subtitle.setObjectName("HeaderSub")

        header_info.addWidget(self.chat_title)
        header_info.addWidget(self.chat_subtitle)

        self.e2e_badge = QLabel("🔒 E2E Encrypted (RSA-2048 / AES-256-GCM)")
        self.e2e_badge.setObjectName("E2EBadge")
        self.e2e_badge.setVisible(False)

        header_layout.addLayout(header_info)
        header_layout.addStretch()
        header_layout.addWidget(self.e2e_badge)

        chat_layout.addWidget(self.chat_header)

        # Message Scroll Area
        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        
        self.scroll_content = QWidget()
        self.scroll_content.setObjectName("MessageContainer")
        self.messages_layout = QVBoxLayout(self.scroll_content)
        self.messages_layout.setContentsMargins(20, 20, 20, 20)
        self.messages_layout.setSpacing(12)
        self.messages_layout.addStretch()

        self.scroll_area.setWidget(self.scroll_content)
        chat_layout.addWidget(self.scroll_area)

        # Input Area
        input_container = QFrame()
        input_container.setObjectName("InputContainer")
        input_layout = QHBoxLayout(input_container)
        input_layout.setContentsMargins(16, 12, 16, 12)
        input_layout.setSpacing(10)

        self.msg_input = QLineEdit()
        self.msg_input.setObjectName("MessageInput")
        self.msg_input.setPlaceholderText("Type encrypted offline message...")
        self.msg_input.returnPressed.connect(self._on_send_clicked)
        self.msg_input.setEnabled(False)

        self.send_button = QPushButton("Send")
        self.send_button.setObjectName("SendButton")
        self.send_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.send_button.clicked.connect(self._on_send_clicked)
        self.send_button.setEnabled(False)

        input_layout.addWidget(self.msg_input)
        input_layout.addWidget(self.send_button)

        chat_layout.addWidget(input_container)

        splitter.addWidget(chat_main)
        splitter.setSizes([320, 680])

        main_layout.addWidget(splitter)

    # ---------------- Peer Event Handlers ----------------
    def _on_peer_discovered_ui(self, peer: PeerInfo):
        self.peer_map[peer.node_id] = peer
        self._refresh_peer_list()

    def _on_peer_lost_ui(self, node_id: str):
        self.peer_map.pop(node_id, None)
        self._refresh_peer_list()
        if self.active_peer_id == node_id:
            self.chat_title.setText("Node Offline")
            self.chat_subtitle.setText("Peer disconnected from mesh")
            self.msg_input.setEnabled(False)
            self.send_button.setEnabled(False)

    def _refresh_peer_list(self):
        self.peer_list_widget.clear()
        query = self.search_box.text().strip().lower()

        online_count = len(self.peer_map)
        self.peer_count_lbl.setText(f"{online_count} online")

        for node_id, peer in self.peer_map.items():
            if query and query not in peer.username.lower() and query not in node_id.lower():
                continue

            item = QListWidgetItem(self.peer_list_widget)
            item.setData(Qt.ItemDataRole.UserRole, node_id)
            widget = PeerListItemWidget(peer)
            item.setSizeHint(widget.sizeHint())
            self.peer_list_widget.addItem(item)
            self.peer_list_widget.setItemWidget(item, widget)

            if self.active_peer_id == node_id:
                item.setSelected(True)

    def _filter_peers(self):
        self._refresh_peer_list()

    def _on_peer_selected(self):
        selected_items = self.peer_list_widget.selectedItems()
        if not selected_items:
            return

        node_id = selected_items[0].getData(Qt.ItemDataRole.UserRole)
        peer = self.peer_map.get(node_id)
        if not peer:
            return

        self.active_peer_id = node_id
        self.chat_title.setText(peer.username)

        hop_text = "Direct Bluetooth Link" if peer.is_direct else f"Routed via Mesh ({peer.hop_count} hops)"
        self.chat_subtitle.setText(f"Node ID: {peer.node_id[:16]}... | {hop_text}")
        self.e2e_badge.setVisible(True)

        self.msg_input.setEnabled(True)
        self.send_button.setEnabled(True)
        self.msg_input.setFocus()

        self._render_chat_history(node_id)

    # ---------------- Chat Rendering & Message Flow ----------------
    def _render_chat_history(self, node_id: str):
        # Clear existing messages from scroll layout
        while self.messages_layout.count() > 1:
            item = self.messages_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        history = self.chat_histories.get(node_id, [])
        for msg in history:
            self._append_message_widget(
                sender=msg["sender"],
                text=msg["text"],
                timestamp=msg["timestamp"],
                is_outgoing=msg["is_outgoing"],
                relayed=msg.get("relayed", False),
            )

        self._scroll_to_bottom()

    def _append_message_widget(
        self,
        sender: str,
        text: str,
        timestamp: float,
        is_outgoing: bool,
        relayed: bool = False,
    ):
        wrapper = QHBoxLayout()
        bubble = QFrame()

        bubble_layout = QVBoxLayout(bubble)
        bubble_layout.setContentsMargins(12, 8, 12, 8)
        bubble_layout.setSpacing(4)

        if not is_outgoing:
            sender_lbl = QLabel(sender)
            sender_lbl.setStyleSheet("font-size: 11px; font-weight: bold; color: #A1A1AA;")
            bubble_layout.addWidget(sender_lbl)

        txt_lbl = QLabel(text)
        txt_lbl.setWordWrap(True)
        txt_lbl.setStyleSheet("font-size: 14px;")
        txt_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        bubble_layout.addWidget(txt_lbl)

        meta_layout = QHBoxLayout()
        time_str = time.strftime("%H:%M", time.localtime(timestamp))
        time_lbl = QLabel(time_str)
        time_lbl.setProperty("class", "MessageMeta")
        meta_layout.addWidget(time_lbl)

        if relayed:
            relay_badge = QLabel("⚡ Mesh Relayed")
            relay_badge.setProperty("class", "RelayBadge")
            meta_layout.addWidget(relay_badge)

        if is_outgoing:
            lock_lbl = QLabel("🔒 Sent E2E")
            lock_lbl.setStyleSheet("font-size: 10px; color: #E0E7FF;")
            meta_layout.addWidget(lock_lbl)

        meta_layout.addStretch()
        bubble_layout.addLayout(meta_layout)

        if is_outgoing:
            bubble.setProperty("class", "OutgoingBubble")
            wrapper.addStretch()
            wrapper.addWidget(bubble)
        else:
            bubble.setProperty("class", "IncomingBubble")
            wrapper.addWidget(bubble)
            wrapper.addStretch()

        self.messages_layout.insertLayout(self.messages_layout.count() - 1, wrapper)
        self._scroll_to_bottom()

    def _scroll_to_bottom(self):
        # Force scrollbar update
        QApplication = QWidget.find(0)
        asyncio.get_event_loop().call_soon(
            lambda: self.scroll_area.verticalScrollBar().setValue(
                self.scroll_area.verticalScrollBar().maximum()
            )
        )

    def _on_send_clicked(self):
        if not self.active_peer_id:
            return

        text = self.msg_input.text().strip()
        if not text:
            return

        peer = self.peer_map.get(self.active_peer_id)
        if not peer:
            return

        self.msg_input.clear()

        # 1. Encrypt message with peer's RSA public key using AES-256-GCM hybrid encryption
        encrypted_payload = encrypt_hybrid(text, peer.public_key_pem)

        # 2. Package into MeshPacket
        packet = self.mesh_router.create_packet(
            packet_type="CHAT",
            recipient_id=peer.node_id,
            encrypted_payload=encrypted_payload,
        )

        # 3. Save to local history
        now = time.time()
        msg_entry = {
            "sender": self.username,
            "text": text,
            "timestamp": now,
            "is_outgoing": True,
            "relayed": False,
        }
        self.chat_histories.setdefault(peer.node_id, []).append(msg_entry)
        self._append_message_widget(self.username, text, now, is_outgoing=True)

        # 4. Broadcast via Mesh engine
        asyncio.create_task(self.mesh_router.send_direct_or_relay(packet))

    def _on_message_received_ui(self, packet: MeshPacket):
        if not packet.encrypted_payload:
            return

        # 1. Decrypt hybrid message using local RSA private key
        try:
            decrypted_text = decrypt_hybrid(packet.encrypted_payload, self.private_key)
        except Exception as e:
            logger.error(f"Failed to decrypt incoming packet {packet.msg_id}: {e}")
            return

        sender_id = packet.sender_id
        relayed = (len(packet.relay_path) > 1)

        msg_entry = {
            "sender": packet.sender_name,
            "text": decrypted_text,
            "timestamp": packet.timestamp,
            "is_outgoing": False,
            "relayed": relayed,
        }
        self.chat_histories.setdefault(sender_id, []).append(msg_entry)

        if self.active_peer_id == sender_id:
            self._append_message_widget(
                sender=packet.sender_name,
                text=decrypted_text,
                timestamp=packet.timestamp,
                is_outgoing=False,
                relayed=relayed,
            )
