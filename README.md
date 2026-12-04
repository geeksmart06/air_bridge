# AirBridge

Offline, end-to-end encrypted chat and file transfer between nearby Macs, over Bluetooth or the local network. No internet, no accounts, no servers.

<!-- Screenshot placeholder: save a screenshot of the radar screen as docs/screenshot.png
     and replace this comment with:  ![AirBridge radar](docs/screenshot.png) -->

## Quick start

On a Mac with [git and uv installed](docs/INSTALL.md#1-check-the-requirements):

```bash
git clone https://github.com/geeksmart06/air_bridge.git ~/air_bridge && cd ~/air_bridge
```
```bash
make setup
```
```bash
make test
```
```bash
make run
```

A window opens and asks for your callsign. For Bluetooth, also [give Terminal Bluetooth permission](docs/INSTALL.md#5-give-terminal-bluetooth-permission).

## Guides

| guide | read it when |
|---|---|
| [Install](docs/INSTALL.md) | setting up AirBridge on a Mac for the first time |
| [Second device](docs/SECOND_DEVICE.md) | adding a second Mac and pairing the two |
| [Updating](docs/UPDATING.md) | getting the latest version, or going back to a release |
| [Troubleshooting](docs/TROUBLESHOOTING.md) | something doesn't work |
| [Architecture](docs/ARCHITECTURE.md) | framing, reliability, benchmarks, platform notes |

## Features

- **Radar discovery.** Nearby computers appear as dots on a slowly sweeping radar, closer to the centre when the signal is stronger.
- **Six-digit pairing.** Both screens show the same code, set very large. Confirm it on both and the devices are paired for good.
- **Chat as a transmission log.** Each line carries a timestamp and callsign, with `·` queued, `○` sent and `●` delivered. Unread counts and desktop notifications are included.
- **Store and forward.** Messages written while the other person is away go out by themselves when they come back. Nothing is lost and nothing shows twice.
- **Files and images up to 8 MB.** Drop a file on the chat or press ⌘O. A thin orange line shows progress, images preview inline, and the receiver checks every file's size and SHA-256 before accepting it.
- **Automatic link choice.** BLE and LAN are both used, and when both reach the same person, LAN carries the data. If a link drops, the conversation moves to the other one without asking you.
- **Diagnostics (⌘⇧D).** Shows the transport, MTU, RSSI, delivery rate, latency, retries, outbox size, and how many duplicates and replays were rejected.
- **`bench`.** Measures delivery rate, latency and retries over loopback, LAN or BLE.
- **Settings (⌘,).** Change your callsign, forget a device, export or clear history, and switch between light and dark.

## How it works

```mermaid
flowchart LR
  UI["window<br/>(bundled HTML/JS)"] <-- "127.0.0.1 only" --> CORE["core<br/>pairing · encryption · retries · outbox"]
  CORE <--> DB[("SQLite<br/>on this Mac")]
  CORE <--> BLE["Bluetooth LE"]
  CORE <--> LAN["local network<br/>(mDNS + TCP)"]
  BLE <-. "nearby Mac" .-> PEER["other Mac"]
  LAN <-. "same Wi-Fi / Ethernet" .-> PEER
```

1. Each Mac announces itself over Bluetooth and on the local network, and listens for others.
2. You pick a device on the radar. Both screens show a six-digit code, and you confirm it matches.
3. Messages are encrypted, split into small pieces and sent. The other side confirms each piece, and anything lost is resent.
4. If both links reach the same Mac, the local network carries the data. If one link drops, the other takes over.
5. Messages for someone who's away wait in an outbox and go out when they come back.

## How security works

1. **Identity.** Each device makes an Ed25519 key pair on first run and keeps it in
   the OS keychain. Its fingerprint is the first 8 bytes of SHA-256(public key).
2. **A new session key for every connection.** The two devices run a three-message
   X25519 handshake. The initiator first sends only a **commitment** (a hash of its
   ephemeral key) and reveals the key after seeing the responder's. HKDF-SHA256 over
   the shared secret and the transcript hash gives one AES-256-GCM key per direction.
   Old traffic stays safe even if a long-term key leaks later (forward secrecy).
3. **The six-digit code.** The code is derived from the same secret and transcript. A
   man in the middle ends up with a different secret on each side, so the two screens
   show different codes. Because of the commitment, an attacker can't try many keys
   until the codes happen to match: they get one guess in a million per attempt.
   Pairing completes only when **both** people press yes.
4. **Proof of identity.** Each side signs the transcript with its Ed25519 key. Paired
   devices reconnect with no code, but only by proving they hold the remembered key.
5. **Every message.** AES-256-GCM with the header as associated data. A 1024-entry
   sliding window rejects replays, and the receiver keeps the last 4096 message IDs
   per contact so a retry or replay is never shown twice.
6. **Local surface.** The UI server listens on `127.0.0.1` only. The WebSocket and file
   URLs need a 256-bit random token, and a strict Content-Security-Policy is applied.
   Received files are saved under sanitized names, and only real image types are
   rendered (never SVG).

**Not covered:**
- **History on disk:** stored in plain SQLite in your user data folder, protected by your disk encryption (FileVault, BitLocker). It isn't encrypted again by AirBridge.
- **Metadata:** callsigns and device fingerprints are visible to anyone listening nearby.
- **Signing:** the `.app` is ad-hoc signed, not notarized.
