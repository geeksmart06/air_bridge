# macOS (and iCloud-synced folders like Desktop) can flag the editable-install .pth as
# hidden, which Python then skips. PYTHONPATH makes every make target immune to that.
export PYTHONPATH := src

.PHONY: setup run run2 test doctor scan lint fmt bench build clean

setup:          ## pinned Python (.python-version) + exact deps from uv.lock; fails if the lock is stale
	@command -v uv >/dev/null || { echo "uv missing: curl -LsSf https://astral.sh/uv/install.sh | sh"; exit 1; }
	uv python install
	uv sync --locked
	@chflags nohidden .venv/lib/python3*/site-packages/*.pth 2>/dev/null || true

run:            ## start airbridge (profile "default")
	uv run --locked airbridge run

run2:           ## a second instance on the same machine
	uv run airbridge run --profile b --transport lan  # one Mac can't BLE-link to itself

test:
	uv run --locked pytest -q

doctor:         ## versions, OS, chip, bluetooth, commit: compare two machines
	@uv run --locked python scripts/doctor.py

scan:           ## list nearby bluetooth devices and flag airbridge ones (20 s)
	uv run --locked airbridge ble-scan --seconds 20

lint:
	uv run ruff check src tests
	uv run ruff format --check src tests

fmt:
	uv run ruff format src tests
	uv run ruff check --fix src tests

bench:
	uv run airbridge bench --transport loopback --n 1000

icon:           ## redraw the app icon (needs the dev group: pillow)
	uv run python packaging/make_icon.py

build:          ## dist/AirBridge.app on macOS
	uv run --locked python -c 'from airbridge.buildinfo import commit; print(commit())' > src/airbridge/_commit.txt
	uv run --locked pyinstaller packaging/airbridge.spec --noconfirm --distpath dist --workpath build

clean:
	rm -rf build dist .pytest_cache .ruff_cache src/airbridge/_commit.txt
