# AirBridge

Offline, end-to-end encrypted chat and small file transfer between nearby computers.
No internet, no accounts, no servers. Bluetooth LE first; the local network (Wi-Fi or
Ethernet, no internet needed) takes over automatically when both computers share one.

It's a native desktop app: the UI is bundled inside it and talks only to its own
backend on `127.0.0.1`.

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

## Get started

### Run the app (macOS)

```bash
make build        # -> dist/AirBridge.app
open dist/AirBridge.app
```

On first launch macOS asks for Bluetooth and Local Network access; allow both. Pick a
callsign, wait for the other computer to show up on the radar, click it, and check that
the six digits match on both screens.

### From source

You need [uv](https://docs.astral.sh/uv/) (`brew install uv`). It installs Python 3.12 by itself.

```bash
make setup        # pinned Python + locked dependencies
make run          # the app, in its own window
make run2         # a second copy on the same Mac (Wi-Fi/LAN only: a Mac can't BLE-link to itself)
make test         # 100 tests
make lint
make bench        # 1000 messages over loopback
```

> Running from source on macOS: Bluetooth works only if the app you launched it from
> (Terminal, iTerm…) has Bluetooth permission. If it doesn't, macOS would kill the
> process outright. AirBridge checks for this in a throwaway process first, says so in plain words, and carries on over Wi-Fi.
> The packaged `.app` asks for permission itself.

### Run on a second Mac

Every version is pinned: Python in `.python-version`, every package in `uv.lock`.
Both Macs get exactly the same environment.

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh   # once, if `uv` is missing
git clone https://github.com/geeksmart06/air_bridge.git
cd air_bridge
make setup        # installs the pinned Python and the exact locked packages
make run
```

Update later (on both Macs):

```bash
git pull && make setup
```

`make setup` fails instead of drifting if `uv.lock` doesn't match `pyproject.toml`.
`make doctor` prints the commit, Python and package versions, macOS, chip and
Bluetooth state; run it on both Macs and compare. If two peers run different
commits, the app warns about the version mismatch when they connect, and both
versions are in diagnostics (⌘⇧D).

**Bluetooth from Terminal.** When you run from source, macOS checks Terminal's
permission, not AirBridge's. Open System Settings → Privacy & Security → Bluetooth
and turn on Terminal (or iTerm). If it isn't listed, run `make run` once, then
look again. Quit and reopen Terminal afterwards.

Each Mac creates its own identity key on first run and keeps it in its keychain.
Messages and contacts live in `~/Library/Application Support/AirBridge/` and logs
in `~/Library/Logs/AirBridge/`. None of it is in git, and none of it should be
copied between Macs.

`make run` also works headless: `uv run airbridge run --headless` gives you a text console.

## Architecture

```mermaid
flowchart TB
  subgraph Window["native window (pywebview)"]
    UI["index.html · app.js · radar.js · wave.js<br/>vanilla JS, bundled fonts"]
  end
  UI <-- "ws://127.0.0.1 · random port · 256-bit token" --> BR["ui/bridge.py<br/>static files + JSON commands/events"]
  BR <--> APP["app.py<br/>commands, notifications"]
  APP <--> N["core/node.py — Node<br/>sessions · outbox · ordering · files"]
  N <--> DB[("SQLite<br/>contacts · messages · outbox · seen ids")]
  N --> PS["core/peer.py — PeerSession<br/>handshake → auth → pairing → ready"]
  PS --> CR["core/crypto.py<br/>Ed25519 · X25519 · HKDF · AES-256-GCM · replay window"]
  PS --> RL["core/reliability.py — Channel<br/>chunking · selective ACK · retries · dedupe"]
  RL --> TM["transport/manager.py<br/>discovery merge · best link per peer"]
  TM --> BLE["BleTransport<br/>bleak + bless"]
  TM --> LAN["LanTransport<br/>zeroconf + TCP"]
  TM --> LO["LoopbackTransport<br/>in-memory, lossy (tests, bench)"]
```

Each layer only knows the one below it. The core has no UI code, and a transport moves opaque frames without knowing about crypto. Two framing layers:

| layer | bytes | notes |
|---|---|---|
| chunk frame | `ver · kind · msg_id(8) · index(2) · total(2)` + payload | 14-byte header; sized to the link MTU (BLE ATT MTU − 4, LAN 16 KiB) |
| envelope | `ver · type · msg_id · seq · ctr · sent_at` + AES-GCM ciphertext | header is the AEAD's associated data; one per message or file |

Messages are encrypted once and then chunked. A retransmit resends identical
ciphertext, and a single tampered chunk fails the whole message, which is then resent.

**Reliability.** The receiver sends a selective ACK: "everything below N", plus a
64-chunk bitmap that follows the newest chunk. The sender resends only what's
missing, waiting 250 ms × 2ⁿ between attempts (at most 4 s, with ±20% jitter). Only
rounds where nothing got through count toward giving up (8). When it gives up, the
message stays in the outbox and is retried when the peer comes back, possibly over a
different transport. Each message has a stable ID, so retries across sessions show once.
Messages are shown in the sender's counter order, and a gap is held for up to 10 s.

Full design notes, frame layouts and per-OS BLE limits are in [PLAN.md](PLAN.md).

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

## Measured performance

All numbers come from actual `airbridge bench --n 1000` runs (in `bench-results/`) on an
Apple Silicon Mac with Python 3.12. The mix is 60% short (10–80 B), 30% medium
(200–1500 B) and 10% large (4–32 KB) messages, 2.15 MB in total. Latency means first
transmission to the *delivered* ACK (decrypted, verified and stored on the other side).

| run | delivered | time | latency avg · p50 · p95 · p99 | retries | chunks resent |
|---|---|---|---|---|---|
| loopback, 0% loss, MTU 185, 1–5 ms | 1000/1000 (100%) | 0.51 s | 7.1 · 6.9 · 10.7 · 12.8 ms | 0 | 0 |
| loopback, **10% loss**, MTU 185, 1–5 ms | 1000/1000 (100%) | 10.56 s | 149.0 · 8.3 · 565.8 · 851.5 ms | 504 (0.50/msg) | 2585 |
| LAN, both peers on this Mac (real mDNS + TCP) | 1000/1000 (100%) | 0.11 s | 0.9 · 0.9 · 1.1 · 1.3 ms | 0 | 0 |

**Not measured yet: LAN between two machines, and BLE.** Both need a second computer:

```bash
# on computer B
airbridge bench --serve --transport ble          # prints its fingerprint
# on computer A
airbridge bench --transport ble --peer <fingerprint prefix>
```

`--serve` accepts any pairing while it runs, so only run it while benchmarking.

## Platform notes

| | central (scan/connect) | peripheral (be seen) | status |
|---|---|---|---|
| macOS | ✅ CoreBluetooth | ✅ | primary target; `.app` build works |
| Linux | ✅ BlueZ | ⚠️ BlueZ ≥ 5.50, may need the `bluetooth` group | should work from source, not tested yet |
| Windows | ✅ WinRT | ⚠️ only adapters that support the peripheral role | **blocked:** `bless` 0.3.0 pins `winrt` 2.0.0b1, while current `bleak` needs ≥ 3.1, so the lock file covers macOS and Linux only |

- **Scan-only computers:** if a computer can scan but not be seen, AirBridge runs in scan-only mode and explains why.
- **Both sides scan-only:** the two can't link over BLE, and LAN takes over if they share a network.
- **One BLE link at a time:** the BLE peripheral library can't tell connected centrals apart, so a computer is the visible end of only one BLE link at a time. Two-person chat is unaffected; groups should share a network.

## Project layout

```
src/airbridge/
  core/        protocol · chunker · reliability · crypto · identity · storage · files · node · peer · metrics
  transport/   base · manager · loopback · lan · ble · ble_caps
  ui/          bridge · notify · web/ (html, css, js, fonts)
  app.py  bench.py  config.py  __main__.py
tests/         unit/ (framing, crypto, outbox, reliability, ble, bridge) · integration/ (two nodes, lan, files, bench)
packaging/     airbridge.spec · launch.py · make_icon.py · icons
bench-results/ raw JSON from the runs above
legacy/v1/     the previous version, untouched
```

## Credits

Fonts are bundled under the SIL Open Font License: [Instrument Serif](https://github.com/Instrument/instrument-serif)
and [Departure Mono](https://github.com/rektdeckard/departure-mono). Their licences are in
`src/airbridge/ui/web/fonts/`.
