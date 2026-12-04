# Troubleshooting

Start here:

- **The top-right corner** of the radar shows each link: `ble ●` means it works, `ble ○` means it doesn't.
- **Diagnostics** (press ⌘⇧D) say in words what's wrong with each link, and show both sides' versions.
- **The log**, `~/Library/Logs/AirBridge/default.log`, records each Bluetooth step. To see its last lines:

```bash
tail -50 ~/Library/Logs/AirBridge/default.log
```

## Finding each other

| symptom | likely cause | fix |
|---|---|---|
| `ble ○`, diagnostics say `bluetooth is off` | Bluetooth is off | Turn it on: Control Centre → Bluetooth. `make doctor` should then show `bluetooth on`. |
| `ble ○`, diagnostics say `macos won't let airbridge use bluetooth when it's started from here` | Terminal has no Bluetooth permission | System Settings → Privacy & Security → Bluetooth → turn on Terminal, then quit and reopen Terminal. See [Install, step 5](INSTALL.md#5-give-terminal-bluetooth-permission). |
| `ble ○`, diagnostics say `waiting for bluetooth` | macOS is waiting for you to answer a permission prompt | Look for the prompt and click **Allow**. |
| `ble ●` on both Macs, but no dot on the radar | Macs too far apart, or the other Mac can't be seen over Bluetooth | Move them within a few metres. On one Mac, quit AirBridge, then run `make scan` while the other Mac has AirBridge open. It lists what this Mac hears and flags AirBridge devices. |
| Only `lan ●` on both, still no dot | The Macs aren't on the same network, or the network blocks device discovery | Connect both to the same Wi-Fi (not a guest network: those often keep devices apart). Hotel, school and office networks often block discovery; use Bluetooth or a phone hotspot instead. |
| `lan ○` | macOS blocked local network access | System Settings → Privacy & Security → Local Network → turn on Terminal. |
| The dot appears, but messages stay at `·` | The link fails after discovery | Check the log (above). Make sure both Macs run the same commit (`make doctor`). |

## Versions

| symptom | cause | fix |
|---|---|---|
| `version mismatch with <callsign>: A vs B` | The two Macs run different commits of AirBridge | Run `git pull && make setup` on both Macs, restart AirBridge, then compare `make doctor` on both. See [Updating](UPDATING.md). |
| Diagnostics show the other Mac as `older build` | The other Mac runs a version from before the version check existed | Update it the same way. |
| `git commit` in `make doctor` ends with `-dirty` | Files in the project were edited on that Mac | `git status` shows which files. `git stash` puts the edits aside. |

## Setup and Python

| symptom | cause | fix |
|---|---|---|
| `make setup` fails: ``error: The lockfile at `uv.lock` needs to be updated, but `--locked` was provided.`` | `pyproject.toml` was changed without updating `uv.lock`. `make setup` uses `uv sync --locked`, which stops instead of installing different versions. (`uv sync --frozen` would skip that check, which is why the project doesn't use it.) | If you didn't mean to change anything: `git checkout pyproject.toml uv.lock`, then `make setup`. If you changed dependencies on purpose: `uv lock`, commit both files, push, then `git pull && make setup` on the other Mac. |
| `make: uv: No such file or directory`, or `uv missing` | uv isn't installed, or Terminal hasn't picked it up | `curl -LsSf https://astral.sh/uv/install.sh \| sh`, then quit and reopen Terminal. |
| `make: command not found`, or `xcrun: error` | Xcode Command Line Tools are missing | `xcode-select --install` |
| `ModuleNotFoundError: No module named 'airbridge'` from a `uv run airbridge …` command | macOS or iCloud (for a project on the Desktop or in Documents) marked one of uv's install files as hidden, and Python skips hidden ones | Use the `make` commands (`make run`, `make scan`, …), which don't depend on that file, or put `PYTHONPATH=src` in front of the `uv run` command. `make setup` also un-hides the file. Keeping the project outside iCloud-synced folders (for example `~/air_bridge`) avoids it. |
| Wrong Python: `make doctor` doesn't say `python 3.12.16 (…/.venv/bin/python)` | Another environment is active (conda, pyenv, an activated venv), or setup didn't finish | Run `conda deactivate` or `deactivate` if either applies, then `make setup`. Always start AirBridge with `make run` (or `uv run …`), not with a bare `python`. The project only uses uv's own Python, never the system one. |

## The window

| symptom | cause | fix |
|---|---|---|
| The window opens but stays blank | The page failed to load inside the window | Quit, then run `PYTHONPATH=src uv run --locked airbridge run --no-window`. It prints `open http://127.0.0.1:…`; open that exact address in Safari. If the page works there, the problem is the window component: send the log (above). Use `127.0.0.1` as printed, not `localhost`: AirBridge only accepts `127.0.0.1`. |
| The callsign screen comes back every time | Each profile has its own data; you may be starting a different profile | Use plain `make run`. `make run2` uses a separate profile, `b`. |
| A copied `AirBridge.app` says it's **damaged** | It was built on another Mac and isn't signed by a registered developer | Move it to `/Applications`, then run `xattr -cr /Applications/AirBridge.app` and `codesign --force --deep --sign - /Applications/AirBridge.app`. If `codesign` says `resource fork … not allowed`, copy it with `ditto --norsrc --noextattr` first. |
| A keychain prompt: `AirBridge wants to access key "airbridge.default"` | The app's signature changed, for example after re-signing or rebuilding | Enter your Mac login password and click **Always Allow**. Don't click Deny. |

## Deleted the project folder

Your messages, contacts and identity are **not** in the project folder, so they're safe. Clone again and set up:

```bash
git clone https://github.com/geeksmart06/air_bridge.git ~/air_bridge && cd ~/air_bridge && make setup
```

Then `make run`. AirBridge finds your existing identity in the keychain and your data in `~/Library/Application Support/AirBridge/`, and carries on as the same device.

## Reset a device's identity

> **Warning.** This permanently deletes this Mac's identity key, **all its messages, contacts and received files**, and there is no undo. Every Mac it was paired with will have to forget it and pair again. Only do this if you really want this Mac to start over as a new device.

1. Quit AirBridge.
2. Optional: keep a copy of your messages first. In AirBridge, open Settings (⌘,) → history → **[export]**.
3. Delete the messages, contacts and received files:

```bash
PYTHONPATH=src uv run airbridge reset --profile default
```

**You should see** `profile 'default' cleared`.

4. Delete the identity key from the keychain:

```bash
security delete-generic-password -s airbridge.default -a identity
```

**You should see** a few lines about the keychain item, including `password has been deleted.`

5. Start AirBridge with `make run`. It creates a new identity and asks for a callsign again.
6. On every other Mac: Settings (⌘,) → paired → forget the old entry for this Mac, then pair again ([Second device, step 3](SECOND_DEVICE.md#3-pair-the-two-macs)).
