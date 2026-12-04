# macOS may flag the editable-install .pth as hidden, which Python ignores.
export PYTHONPATH := src

.PHONY: run run2 test lint fmt bench build clean

run:            ## start airbridge (profile "default")
	uv run airbridge run

run2:           ## a second instance on the same machine
	uv run airbridge run --profile b --transport lan  # one Mac can't BLE-link to itself

test:
	uv run pytest -q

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
	uv run pyinstaller packaging/airbridge.spec --noconfirm --distpath dist --workpath build

clean:
	rm -rf build dist .pytest_cache .ruff_cache
