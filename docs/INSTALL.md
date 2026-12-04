# Install AirBridge on a Mac

This takes about 5 minutes. Run every command in **Terminal** (press ⌘Space, type `Terminal`, press Enter). Paste one block at a time.

AirBridge has been tested on macOS 26 on Apple Silicon Macs (M1 and M5). Older macOS versions and Intel Macs haven't been tested.

## 1. Check the requirements

Run each check. If it fails, run the install command under it, then check again.

**Apple Silicon.** This should print `arm64`:

```bash
uname -m
```

**macOS version.** This prints a number such as `26.6`:

```bash
sw_vers -productVersion
```

**Xcode Command Line Tools** (these provide `git` and `make`). This should print a folder path:

```bash
xcode-select -p
```

If it prints an error instead, install the tools. A window opens; click **Install** and wait for it to finish (a few minutes):

```bash
xcode-select --install
```

**git.** This should print something like `git version 2.54.0`:

```bash
git --version
```

**uv** (installs Python and every package at the exact pinned versions). This should print something like `uv 0.13.12`:

```bash
uv --version
```

If it prints `command not found`, install it:

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

Then **quit Terminal (⌘Q) and open it again**, so it finds `uv`.

You don't need to install Python. `make setup` downloads the exact version the project uses (3.12.16) and keeps it separate from any other Python on your Mac.

**gh** (GitHub's command-line tool) is **optional**. You only need it to look up the repository address (step 2). Check with:

```bash
gh --version
```

To install it, you need [Homebrew](https://brew.sh). Then run `brew install gh` and sign in with `gh auth login`.

## 2. Download the code

The repository address is:

```
https://github.com/geeksmart06/air_bridge.git
```

`geeksmart06` is the GitHub account that owns the project. If you forked it, use your own GitHub username instead. To list the repositories of the account you're signed in to with `gh`:

```bash
gh repo list
```

Pick **one** of the two options.

**Option A: into a new folder** (recommended). This creates `~/air_bridge` and moves into it:

```bash
git clone https://github.com/geeksmart06/air_bridge.git ~/air_bridge && cd ~/air_bridge
```

**Option B: into a folder you already made**, for example `~/Desktop/air_bridge`. The folder must be completely empty. First go into it:

```bash
cd ~/Desktop/air_bridge
```

Check that it's empty. This must print nothing. Finder sometimes adds a hidden `.DS_Store` file; delete it if you see one.

```bash
ls -A
```

Clone into the current folder. Note the `.` at the end:

```bash
git clone https://github.com/geeksmart06/air_bridge.git .
```

**You should see** `Cloning into …` and no errors. `ls` should now list `Makefile`, `README.md`, `src` and more.

## 3. Set up

```bash
make setup
```

This installs Python 3.12.16 and the exact package versions in `uv.lock` into a `.venv` folder inside the project. It takes under a minute.

**You should see** something like:

```
uv python install
Installed Python 3.12.16 …
uv sync --locked
Using CPython 3.12.16
Creating virtual environment at: .venv
Resolved 48 packages …
Installed 44 packages …
```

If Python was already installed, the second line says `Python 3.12.16 is already installed` instead. If it fails with a message about the lockfile, see [Troubleshooting](TROUBLESHOOTING.md#setup-and-python).

## 4. Run the tests

```bash
make test
```

**You should see** a row of dots, ending with:

```
101 passed in 35.12s
```

The time varies. Anything other than `passed` means something is wrong; see [Troubleshooting](TROUBLESHOOTING.md).

## 5. Give Terminal Bluetooth permission

When you start AirBridge from Terminal, macOS checks **Terminal's** Bluetooth permission, not AirBridge's.

1. Open **System Settings**.
2. Go to **Privacy & Security** → **Bluetooth**.
3. Turn on **Terminal** (or iTerm, or whichever terminal app you use).
4. Quit Terminal (⌘Q) and open it again.

If Terminal isn't in the list, run step 6 once, quit AirBridge, then check again. If it still isn't listed, use the packaged app instead. It asks for Bluetooth permission itself:

```bash
make build && open dist/AirBridge.app
```

**If you skip this step,** AirBridge still starts and works over the local network (Wi-Fi or Ethernet). Over Bluetooth it can't see anyone. The top-right corner shows `ble ○`, and diagnostics (⌘⇧D) explain why in words.

## 6. Start AirBridge

```bash
make run
```

**You should see** a dark window asking for **your callsign**. Type a name and press Enter. Next comes the radar screen.

- The top-right corner shows the links: `ble ●` and `lan ●` mean Bluetooth and the local network are working. `○` means that link isn't working.
- macOS may ask to let Terminal find devices on your local network. Click **Allow**.
- To stop AirBridge, close the window, or press Ctrl+C in Terminal.

AirBridge is installed. To add a second Mac and start chatting, see [Second device](SECOND_DEVICE.md).
