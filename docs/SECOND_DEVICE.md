# Set up a second Mac and pair

## 1. Install on the second Mac

Follow [Install](INSTALL.md) on the second Mac, steps 1 to 5. Then come back here.

## 2. Put both Macs on the same version

Run this on **both** Macs, inside the project folder:

```bash
git pull && make setup
```

Then run this on **both** Macs:

```bash
make doctor
```

**You should see** something like:

```
airbridge     2.0.0a1
git commit    309b3d9
git branch    main
python        3.12.16 (/Users/you/air_bridge/.venv/bin/python)
bleak         3.1.0
bless         0.3.0
pyobjc-core   13.1
cryptography  51.0.1
zeroconf      0.154.0
websockets    17.4
pywebview     6.2.1
keyring       25.7.0
pyinstaller   6.22.3
macos         26.6 (25G72)
chip          Apple M5
bluetooth     on (Apple N1)
uv.lock sha   a18af949b0d0
```

Compare the two outputs line by line.

| line | must match? |
|---|---|
| `airbridge`, `git commit`, `python`, every package line, `uv.lock sha` | **yes** |
| `macos`, `chip` | no, these can differ |
| `bluetooth` | no, but it must say `on` on both |

If `git commit` ends in `-dirty`, that Mac has local changes to the code. If the commits differ, run `git pull && make setup` again on the Mac that's behind. See [Updating](UPDATING.md).

## 3. Pair the two Macs

You only do this once. After that, the Macs reconnect by themselves.

1. Run `make run` on both Macs, and pick a callsign on each.
2. Keep the Macs within a few metres, with Bluetooth on. Being on the same Wi-Fi also helps (see the note below).
3. Wait up to 30 seconds. Each Mac's radar shows a dot with the other's callsign.
4. On **one** Mac, click the other Mac's dot.
5. Both screens now show a large **six-digit code** and `match?`.
6. Check that the two codes are **exactly the same**. If they are, click **[yes]** on **both** Macs. If they're different, click **[no]**: someone else may be in the middle.
7. The chat opens. Type a message and press Enter.

**You should see** each message's mark change from `·` (waiting) to `○` (sent) to `●` (delivered). The label at the right end of the waveform line shows which link carries the chat: `ble` or `lan` (`no link` while the other Mac is away).

**Bluetooth or Wi-Fi?** AirBridge uses both. If the two Macs are on the same network, the network carries the data because it's faster. If not, Bluetooth carries it. Neither needs internet access.

## 4. Each Mac has its own identity

When AirBridge starts for the first time, each Mac creates its own secret identity key. This is how the other Mac knows it's really you.

| what | where |
|---|---|
| identity key | your **macOS keychain**, as `airbridge.default` (open the Keychain Access app and search for `airbridge`) |
| messages, contacts, received files | `~/Library/Application Support/AirBridge/default/` |
| log file | `~/Library/Logs/AirBridge/default.log` |

None of these are in git (`.gitignore` excludes them), and pulling or re-cloning the code never touches them.

**Never copy them from one Mac to the other.** Two Macs with the same key would look like one device, and pairing would break. Each Mac must have its own.
