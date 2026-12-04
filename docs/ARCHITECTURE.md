# Architecture, performance and platform notes

The detail behind the [README](../README.md).

## Layers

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

Full design notes, frame layouts and per-OS BLE limits are in [PLAN.md](../PLAN.md).

## Measured performance

All numbers come from actual `airbridge bench --n 1000` runs (in [`bench-results/`](../bench-results)) on an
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
PYTHONPATH=src uv run airbridge bench --serve --transport ble          # prints its fingerprint
# on computer A
PYTHONPATH=src uv run airbridge bench --transport ble --peer <fingerprint prefix>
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

## Other make targets

| command | what it does |
|---|---|
| `make run2` | a second copy on the same Mac, profile `b`, LAN only (a Mac can't Bluetooth-link to itself) |
| `make lint` / `make fmt` | ruff checks / auto-format |
| `make bench` | 1000 messages over the in-memory loopback radio |
| `make build` | `dist/AirBridge.app` with PyInstaller (ad-hoc signed; another Mac will call it "damaged" until re-signed, see [TROUBLESHOOTING](TROUBLESHOOTING.md)) |
| `make clean` | delete build output and caches |
| `PYTHONPATH=src uv run airbridge run --headless` | text console instead of a window |
| `make scan` | list every Bluetooth device this Mac hears and flag AirBridge ones |
