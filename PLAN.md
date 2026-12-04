# AirBridge v2 — Plan

Offline, symmetric, end-to-end encrypted chat between nearby computers.
BLE first, LAN (mDNS) as automatic fallback, a radio-console UI in a native window.

---

## 1. Architecture

```mermaid
flowchart TB
  subgraph UI["ui (pywebview window)"]
    W[index.html · radar.js · wave.js · app.js]
  end
  W <-- "ws://127.0.0.1:{port}  (token-gated JSON)" --> B[ui/bridge.py]
  B <--> N[core/node.py — Node: public API + events]
  N --> S[core/storage.py — SQLite: contacts, messages, outbox]
  N --> P[core/peer.py — PeerSession per contact]
  P --> C[core/crypto.py — handshake, SAS, AEAD, replay window]
  P --> R[core/reliability.py — chunk, ack, retry, dedupe, order]
  R --> M[transport/manager.py — TransportManager]
  M --> T1[BleTransport]
  M --> T2[LanTransport]
  M --> T3[LoopbackTransport]
```

Layers, bottom-up. Each layer only knows the one below it; the core has zero UI code.

| layer | job |
|---|---|
| **Transport** | Move opaque byte frames to a `PeerAddr`. Reports `mtu`, `rssi`, up/down events. Knows nothing about crypto or messages. |
| **TransportManager** | Merges discovery from all transports into one `NearbyDevice` list keyed by device fingerprint. Holds every live link per peer, picks the best one, re-routes on failure. |
| **Reliability** | Splits a sealed envelope into MTU-sized chunks, reassembles, selective ACKs, retries with backoff, dedupes by `msg_id`, delivers in order. Transport-agnostic — a message started on BLE can finish on LAN. |
| **Crypto session** | Handshake, 6-digit SAS, directional AES-256-GCM keys, replay rejection. Bound to the *peer*, not the transport. |
| **Node** | The app's API: `start()`, `nearby()`, `pair(id)`, `confirm_pair(ok)`, `send(contact, text)`, `send_file(...)`, `forget(contact)`, `metrics()`. Emits typed events. |
| **Storage** | SQLite (WAL). Outbox drives store-and-forward. |
| **UI bridge** | Translates Node events ↔ JSON over a local WebSocket. |

**Concurrency.** One asyncio loop in a background thread runs everything except the window. pywebview owns the main thread (Cocoa requires it). The WebSocket binds `127.0.0.1` on a random port, and a random 32-byte token is passed to the page in the URL fragment, so other local processes can't drive the app.

**Interface sketch**

```python
class Transport(Protocol):
    name: Literal["ble", "lan", "loopback"]
    async def start(self, me: LocalAdvert) -> None: ...
    async def stop(self) -> None: ...
    async def connect(self, addr: PeerAddr) -> Link: ...
    events: AsyncIterator[Discovered | Lost | Incoming]

class Link(Protocol):
    mtu: int                 # max frame bytes for this link
    rssi: int | None
    async def send(self, frame: bytes) -> None: ...
    async def recv(self) -> bytes: ...
    async def close(self) -> None: ...
```

**Transport choice per peer** (`TransportManager.best_link`): LAN if a LAN link is up and healthy, else BLE. Health = rolling ACK success rate + RTT over the last 20 frames. When a link dies, in-flight messages are re-queued onto the other link; `msg_id` dedupe guarantees each message shows once. The waveform label flips `ble → lan` without anything else changing for the user. *(See open question 1 — you described BLE as primary.)*

**Two instances on one machine.** `airbridge run --profile b` gives a separate keychain entry, DB, and port. BLE can't connect a Mac to itself, so same-machine testing uses LAN (mDNS on loopback works) or `--transport loopback`.

---

## 2. Folder structure

```
AirBridge/
├── PLAN.md  README.md  Makefile  pyproject.toml  requirements.txt
├── legacy/v1/                 # current v1 code moved here, untouched (open question 3)
├── src/airbridge/
│   ├── __main__.py            # CLI: run | bench | reset   (--profile, --transport)
│   ├── app.py                 # wires Node + bridge + webview
│   ├── config.py              # paths via platformdirs, profiles, constants
│   ├── core/
│   │   ├── identity.py        # Ed25519 identity in OS keychain (keyring)
│   │   ├── crypto.py          # handshake, SAS, session keys, AEAD, replay window
│   │   ├── protocol.py        # envelope + chunk frame encode/decode
│   │   ├── chunker.py         # split / reassemble
│   │   ├── reliability.py     # acks, retries, backoff, dedupe, ordering
│   │   ├── peer.py            # PeerSession state machine
│   │   ├── node.py            # public API + event bus
│   │   ├── storage.py         # SQLite schema + queries
│   │   ├── files.py           # file offers, chunks, sha256 verify
│   │   └── metrics.py         # counters + latency histogram (shared by diag + bench)
│   ├── transport/
│   │   ├── base.py  manager.py
│   │   ├── loopback.py        # in-memory, configurable loss/latency/reorder
│   │   ├── lan.py             # zeroconf + TCP, u32 length-prefixed frames
│   │   ├── ble.py             # bleak central + bless peripheral, role tie-break
│   │   └── ble_caps.py        # per-OS capability probe + plain-words reasons
│   ├── ui/
│   │   ├── bridge.py          # websocket server, JSON events/commands
│   │   ├── notify.py          # desktop notifications (desktop-notifier)
│   │   └── web/  index.html style.css app.js radar.js wave.js fonts/
│   └── bench.py
├── tests/
│   ├── unit/   test_protocol.py test_chunker.py test_crypto.py test_outbox.py test_reliability.py
│   └── integration/  test_two_nodes_loopback.py  test_lan_local.py
└── packaging/  airbridge.spec  icon.icns  icon.ico
```

---

## 3. Frame format

Two layers: an **envelope** (one per logical message, encrypted once) and **chunk frames** (what actually goes on the wire). Encrypting before chunking means retransmits resend identical ciphertext, one GCM tag covers the whole message, and a tampered chunk fails the whole message (then it is retried).

### 3a. Chunk frame (on the wire) — 14-byte header, big-endian

| off | size | field |
|---|---|---|
| 0 | 1 | `version` = `0x02` |
| 1 | 1 | `kind` — `0x01 DATA`, `0x02 ACK`, `0x03 HELLO`, `0x04 PING`, `0x05 BYE` |
| 2 | 8 | `msg_id` (random 64-bit) |
| 10 | 2 | `chunk_index` |
| 12 | 2 | `chunk_total` (1..65535) |
| 14 | … | payload (≤ `link.mtu − 14`) |

- BLE: `link.mtu` = negotiated ATT MTU − 3 (typically 182–509 bytes; 20 in the worst case, still works, slowly).
- LAN: 16 KiB chunks inside a `u32` length prefix.
- `ACK` payload: `u16 highest_contiguous` + a 64-bit bitmap of chunks received after that → selective ACK. A final ACK with flag `DELIVERED` means "decrypted, verified, stored".

### 3b. Envelope (reassembled payload of a DATA message)

| off | size | field | in AAD |
|---|---|---|---|
| 0 | 1 | `version` | ✓ |
| 1 | 1 | `type` — `TEXT`, `FILE_OFFER`, `FILE_CHUNK`, `FILE_DONE`, `RECEIPT`, `PAIR_CONFIRM`, `NAME_UPDATE` | ✓ |
| 2 | 8 | `msg_id` (same as chunk frames) | ✓ |
| 10 | 8 | `seq` — per-session, per-direction counter; also the GCM nonce | ✓ |
| 18 | 8 | `ctr` — durable per-contact counter for display order across sessions | ✓ |
| 26 | 8 | `sent_at` (ms) | ✓ |
| 34 | … | AES-256-GCM ciphertext ‖ 16-byte tag | |

Nonce = `0x00000000 ‖ seq(u64)`. Keys are per direction, so `(key, nonce)` never repeats.

### 3c. Reliability rules

- **Sent (○)** = every chunk ACKed by the link. **Delivered (●)** = `DELIVERED` ACK received. **Queued (·)** = in outbox, peer not reachable.
- **Retry**: resend the missing chunks after `min(250ms · 2^n, 4s) ± 20% jitter`. After 8 attempts the message goes back to the outbox and is retried when the peer is seen again.
- **Dedupe**: receiver keeps a set of the last 4096 `msg_id`s per contact (persisted). A duplicate is re-ACKed and not delivered again.
- **Replay**: a sliding 1024-bit `seq` window per session. A seq that is old, outside the window, or already seen → dropped and counted in `metrics.replays_rejected`.
- **Ordering**: messages are shown in `ctr` order. A gap is held for up to 10 s (long enough for ~5 retries), then released (shown with what arrived).
- Partial reassemblies time out after 30 s of no progress.

---

## 4. Crypto and pairing

**Identity.** Each device has a long-term Ed25519 keypair stored in the OS keychain (`keyring`; service `airbridge.<profile>`). Fingerprint = first 8 bytes of SHA-256(pubkey); it is shown as the device id in diagnostics. If no keychain backend exists (some headless Linux), fall back to a 0600 file and say so in diagnostics.

**Handshake (every connection, every transport).** Uses a commitment so a MITM can't grind for a matching 6-digit code (the same idea as Bluetooth Numeric Comparison and ZRTP).

```
A (initiator)                                     B (responder)
  eA = X25519 ephemeral, nA = 16 random bytes
  HELLO1: commit = SHA256(eA_pub ‖ nA) ───────────▶
                                    ◀─────────── HELLO2: eB_pub, nB, idB_pub, name_B
  HELLO3: eA_pub, nA, idA_pub, name_A ───────────▶  B checks the commitment
  ss = X25519(eA, eB)
  th = SHA256(HELLO1 ‖ HELLO2 ‖ HELLO3)
  k_A→B, k_B→A = HKDF-SHA256(ss, salt=th, info="airbridge/v2/session", 64 bytes)
  sas = HKDF(ss, salt=th, info="airbridge/v2/sas", 4 bytes) as u32 mod 10^6 → "048 213"
  Each side then sends PAIR_CONFIRM / AUTH (encrypted): Ed25519 sig over th with its identity key
```

**First pairing (unknown peer).** Both screens show the same 6 digits → "match?" [yes] [no]. Only when **both** users press yes (each side's `PAIR_CONFIRM` arrives) is the contact saved with its pinned `id_pub`. "no" on either side, or a 60 s timeout, wipes the session.

**Known peer.** Same handshake, no code. The `AUTH` signature must verify against the pinned key. If it doesn't, the link is dropped and the UI says, in brick red: "this device's key changed. forget it and pair again if you trust it."

**Properties.** Confidentiality and integrity from AES-256-GCM. Forward secrecy, because ephemeral X25519 keys are new per connection. MITM resistance from SAS + commitment (a 1-in-10⁶ chance per attempt, with no offline grinding). Replay protection from the seq window. History at rest is plain SQLite under the user's profile dir (relies on OS disk encryption). See open question 4.

---

## 5. Storage (SQLite, WAL)

```sql
contacts(id_pub BLOB PK, fingerprint TEXT, callsign TEXT, paired_at INT,
         last_seen INT, last_transport TEXT, send_ctr INT, recv_ctr INT)
messages(msg_id BLOB PK, contact BLOB, direction TEXT, kind TEXT, body TEXT,
         file_id TEXT, ctr INT, created_at INT, status TEXT, delivered_at INT,
         read INT DEFAULT 0)
outbox(msg_id BLOB PK, contact BLOB, attempts INT, next_try INT)
files(file_id TEXT PK, msg_id BLOB, name TEXT, size INT, sha256 BLOB, path TEXT, done INT)
seen_ids(contact BLOB, msg_id BLOB, at INT)       -- dedupe across restarts
settings(key TEXT PK, value TEXT)                 -- callsign, theme
```

The outbox stores plaintext references (the `msg_id` → `messages.body`). It is sealed at send time with the current session keys, so queued messages survive key rotation.

---

## 6. BLE design and per-OS limits

**GATT service** `AirBridge` (custom 128-bit UUID):
- `RX` — write-without-response (central → peripheral)
- `TX` — notify (peripheral → central)
- `INFO` — read: protocol version + 8-byte fingerprint

**Advertising**: service UUID + a short local name (`ab-<fp4>`). Callsign and full identity travel in HELLO, not in the advert (privacy, and the size limits below).

**Symmetric roles**: every device scans (central) **and** advertises (peripheral) when it can. If two devices see each other, the one with the lower fingerprint connects as central. That gives one link per pair and no fixed server or client.

| | central (bleak) | peripheral (bless) | notes |
|---|---|---|---|
| **macOS** | ✅ CoreBluetooth | ✅ CBPeripheralManager | Advert holds only the local name + service UUIDs (≈28 bytes, no manufacturer data). Peer addresses are per-Mac random UUIDs, not MACs. ATT MTU is auto-negotiated (usually 185+). Needs Bluetooth permission: from source, the terminal app asks; the .app uses `NSBluetoothAlwaysUsageDescription`. A Mac can't BLE-connect to itself. |
| **Windows** | ✅ WinRT | ⚠️ WinRT `GattServiceProvider`, Win10 1803+, **only if the adapter/driver supports the peripheral role** (many USB dongles and older Intel drivers don't) | Probe at start. If unsupported: run central-only and say "this computer's bluetooth can only look, not be seen. nearby devices can still find each other if they can be seen, or use the same wi-fi." |
| **Linux** | ✅ BlueZ D-Bus | ⚠️ BlueZ ≥ 5.50, `LEAdvertisingManager1`; may need the user in the `bluetooth` group | Same probe-and-explain fallback. |

If **both** sides are central-only, BLE can't link them. LAN takes over if they share a network; otherwise the radar shows the device in dim with "both of these can only listen. join the same wi-fi to talk."

**Plain-word states** (from `ble_caps.py`): `bluetooth is off. turn it on in settings.` · `airbridge needs bluetooth permission. allow it in system settings → privacy → bluetooth.` · `no bluetooth here. using wi-fi only.`

**RSSI → radar**: smoothed RSSI (EMA, α=0.3) mapped from −40 dBm (near the centre) to −95 dBm (the edge). LAN-only peers sit on a fixed outer ring with a `lan` label.

**LAN**: zeroconf service `_airbridge._tcp.local.`, TXT `v=2 fp=<hex8> ble=0|1`. TCP on an ephemeral port. The same handshake runs over it. No internet is needed; any shared router or hotspot works.

---

## 7. UI plan (Phase 2)

- One `index.html` with four states (`onboard` → `radar` → `pair` → `chat`) and two overlays (`settings`, `diag`). Vanilla JS modules; no framework.
- Palette exactly as specified, as CSS variables. Light mode swaps `--night`/`--paper` to `#EFE9DA`/`#1A1914`.
- Fonts bundled in `web/fonts/` (both are SIL OFL, so redistribution is allowed): Instrument Serif Italic and Departure Mono, as woff2. **I'll need your OK to download these two files from their official repos** (Google Fonts GitHub / Departure Mono's GitHub release).
- Radar: `<canvas>`, a 12 s sweep, phosphor afterglow made by fading the previous frame, dots that "ping" when the sweep crosses them, and a grain/scanline overlay at 3–4% opacity. Easing everywhere is `cubic-bezier(.2,.7,.1,1)` (needle settling).
- Keys: `Enter` send · `Esc` back · `⌘,` settings · `⌘⇧D` diagnostics (Ctrl on Win/Linux).
- `prefers-reduced-motion`: the sweep becomes a static ring plus fading dots, and the waveform becomes a flat line with a level marker.

---

## 8. Metrics, diagnostics, bench

`core/metrics.py` is the single source for: frames sent and received, retries, ACK RTT, end-to-end latency histogram (send → DELIVERED), delivery rate, replays rejected, dupes dropped, and transport switches. The diagnostics overlay and `bench` both read it.

```
airbridge bench --transport loopback|lan|ble --n 1000 [--loss 0.1] [--peer <fp>]
```

Mixed sizes: 60% short (10–80 B), 30% medium (200–1500 B), 10% large (4–32 KB). It prints delivery rate, avg/p50/p95/p99 latency, retries per message, and throughput. With `--transport loopback` it spawns both nodes in-process; for LAN/BLE, run `airbridge bench --serve` on the other machine. Results are printed and saved to `bench-<timestamp>.json`. Numbers go in the README only from real runs.

---

## 9. Tooling

- `pyproject.toml` (src layout) + generated `requirements.txt`. Deps: `bleak bless zeroconf cryptography keyring pywebview websockets platformdirs desktop-notifier`; dev: `pytest pytest-asyncio ruff pyinstaller`.
- `make run` · `make run2` (second profile) · `make test` · `make lint` · `make bench` · `make build`.
- Python: this Mac has **3.14.6** and no `uv`. See open question 2.

---

## 10. Phases and "done" criteria

| phase | delivers | done when |
|---|---|---|
| **1 Core** | skeleton, protocol, chunker, reliability, crypto, identity, storage/outbox, Loopback + LAN, CLI `run --headless` | `make test` green: framing round-trip, chunking at MTU 20/185/16K, tamper → reject, replay → reject, SAS equal on both sides and different under MITM, outbox drains on reconnect, **two nodes over loopback with 10% loss deliver 1000/1000 in order, no dupes**; plus LAN integration on localhost |
| **2 Experience** | full UI, bridge, BLE transport + capability probe + fallback | two instances (`make run` + `make run2`) discover, pair with the code, and chat over LAN; BLE verified between two real machines (or reported honestly if I can't test it here) |
| **3 Ship** | file transfer, notifications, diagnostics, `bench`, PyInstaller .app, README | `make build` produces a working `AirBridge.app`; bench numbers in the README come from actual runs |

I stop after each phase with a summary, test output, and commands to try.

---

## 11. Open questions (defaults in bold, I'll use them unless you say otherwise)

1. **Link preference**: when both BLE and LAN are up to the same peer, **prefer LAN for data** (≈100× throughput, fewer drops) and keep BLE for presence/RSSI. The alternative is BLE always unless it fails.
2. **Python**: install `uv` and pin **3.12** for the project (bless/PyInstaller are most battle-tested there), versus using the system 3.14.
3. **v1 code**: **move it to `legacy/v1/`** (nothing deleted), versus leave it in place and build v2 alongside.
4. **History at rest**: **plain SQLite** (relies on FileVault), versus encrypting message bodies with a key held in the keychain (small cost, simple to add in Phase 3).
