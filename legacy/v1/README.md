# Air Bridge 🌉

> **Fully Offline Peer-to-Peer Bluetooth Mesh Desktop Messenger with Hybrid End-to-End Encryption**

**Lead Developer & Author**: Shaurya Bansal  
**Version**: 0.1.0  
**License**: MIT  

---

## 🌟 Overview

**Air Bridge** is a modern, cross-platform (macOS / Windows / Linux) desktop messaging application designed to operate **100% offline**. It leverages Bluetooth Low Energy (BLE) and local P2P socket mesh networking to establish peer-to-peer communication without relying on the internet, cell towers, or centralized servers.

Messages sent over Air Bridge are secured using **hybrid End-to-End (E2E) encryption** combining asymmetric **RSA-2048** and symmetric **AES-256-GCM**. Intermediate nodes in the mesh network act as **blind relays**, routing encrypted packets hop-by-hop without ever being able to read or tamper with payload contents.

---

## ✨ Core Features

- 🔒 **End-to-End (E2E) Hybrid Encryption**:
  - Ephemeral AES-256-GCM key generated per message.
  - AES key encrypted via recipient's RSA-2048 public key (OAEP padding with SHA-256).
  - Authenticated encryption (AEAD) prevents payload tampering or forgery.
- 🕸️ **Bluetooth & P2P Mesh Network Engine**:
  - Automatic peer discovery via BLE scanning and broadcast packets.
  - Multi-hop blind relaying: packets are routed through neighbor nodes with TTL hop counters.
  - Deduplication engine prevents routing loops.
- 🎨 **Fluid Hardware-Accelerated UI**:
  - Built with **PyQt6** and **qasync** for asynchronous GUI rendering.
  - Sleek modern dark theme (`#121214` palette), neon status indicators, and styled chat bubbles.
  - Setup screen for display name selection and RSA identity fingerprinting.
- 📦 **Cross-Platform Bundling**:
  - Compiled into standalone `.app` (macOS) and `.exe` (Windows) executables via **PyInstaller**.

---

## 🏗️ Architecture & Data Flow

```
+----------------+      Encrypted Packet       +----------------+      Encrypted Packet       +----------------+
|  Node A        |  ========================>  |  Node B        |  ========================>  |  Node C        |
|  (Sender)      |   (RSA-2048 Encrypted Key   |  (Blind Relay) |   (Relays without ability   |  (Recipient)   |
|                |    + AES-256-GCM Payload)   |                |    to decrypt payload)      |  (Decrypts)    |
+----------------+                             +----------------+                             +----------------+
```

### 1. Cryptography (`airbridge/crypto.py`)
- **Key Generation**: 2048-bit RSA key pair generated on initial launch and saved to `~/.airbridge/keys/`.
- **Node ID**: Calculated as `node_<sha256(public_key_pem)[:16]>`.
- **Encryption Flow**:
  1. Sender generates random 32-byte AES key + 12-byte nonce.
  2. Encrypts plaintext message using `AES-256-GCM`.
  3. Encrypts AES key using recipient's RSA public key.
  4. Encapsulates into payload dictionary: `{encrypted_aes_key, nonce, ciphertext}`.
- **Decryption Flow**: Recipient uses their RSA private key to unwrap the AES key, then decrypts the AES-GCM ciphertext payload.

### 2. Mesh Network Engine (`airbridge/mesh.py`)
- Packet Structure:
  ```json
  {
    "msg_id": "uuid4-string",
    "packet_type": "DISCOVERY | HANDSHAKE | CHAT",
    "sender_id": "node_a",
    "sender_name": "Alice",
    "recipient_id": "node_c",
    "encrypted_payload": { ... },
    "ttl": 5,
    "timestamp": 1740000000.0,
    "relay_path": ["node_a", "node_b"]
  }
  ```
- **Blind Relay**: Node B receives packet intended for Node C, decrements `ttl`, appends itself to `relay_path`, and forwards the packet to direct neighbors. Node B **never** attempts to decrypt the payload.

---

## 🛠️ Installation & Setup

### Prerequisites
- Python 3.11+
- macOS 11+ or Windows 10/11

### 1. Clone & Setup Virtual Environment
```bash
cd AirBridge
python3 -m venv .venv
source .venv/bin/activate  # On Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

---

## 🚀 Running Air Bridge

### Launch GUI Application
```bash
.venv/bin/python -m airbridge.main
```

### Run Multiple Local Nodes for Testing
You can simulate multiple P2P mesh nodes on the same host by passing custom ports and display names:

```bash
# Terminal 1 (Node Alice on port 42424)
.venv/bin/python -m airbridge.main --name Alice --port 42424

# Terminal 2 (Node Bob on port 42425)
.venv/bin/python -m airbridge.main --name Bob --port 42425

# Terminal 3 (Node Charlie on port 42426)
.venv/bin/python -m airbridge.main --name Charlie --port 42426
```

---

## 🧪 Testing & Verification

Run the full pytest suite (covering RSA keygen, hybrid encryption/decryption, blind mesh routing, and GUI launch):

```bash
.venv/bin/pytest -v
```

All 11 tests in `tests/test_crypto.py`, `tests/test_mesh.py`, and `tests/test_ui.py` verify end-to-end functionality.

---

## 📦 Building Standalone Executables

To package Air Bridge into a single standalone application bundle (`.app` on macOS or `.exe` on Windows):

```bash
.venv/bin/python build.py
```

The output executable will be created in the `dist/` directory:
- **macOS**: `dist/AirBridge.app`
- **Windows**: `dist/AirBridge.exe`

---

## 👤 Author & Credits

- **Author**: Shaurya Bansal
- **Project**: Air Bridge P2P Offline Desktop Messenger
