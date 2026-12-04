"""Command line: `airbridge run [--headless]`, `airbridge reset`."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import logging
import os
import shutil
import sys
from pathlib import Path

from . import __version__
from .config import profile
from .core.identity import load_identity
from .core.node import Event, Node
from .core.storage import Storage
from .transport.base import Transport
from .transport.lan import LanTransport

HELP = """commands:
  nearby                 list devices in range
  pair <fp>              start pairing (prefix of the fingerprint is enough)
  yes | no               answer the pairing code
  contacts               list paired devices
  say <fp> <text>        send a message
  log <fp>               show the conversation
  diag                   diagnostics
  quit"""


def build_transports(names: list[str]) -> list[Transport]:
    out: list[Transport] = []
    for n in names:
        if n == "lan":
            out.append(LanTransport())
        elif n == "ble":
            from .transport.ble import BleTransport

            out.append(BleTransport())
        else:
            raise SystemExit(f"unknown transport '{n}' (use ble, lan)")
    return out


def _match(node: Node, prefix: str) -> str | None:
    fps = {d["fp"] for d in node.nearby()} | {c["fp"] for c in node.contacts()}
    hits = [f for f in fps if f.startswith(prefix)]
    return hits[0] if len(hits) == 1 else None


async def headless(args: argparse.Namespace) -> None:
    prof = profile(args.profile)
    store = Storage(prof.db)
    ident, where = load_identity(prof.name, prof.root)
    callsign = args.callsign or store.get_setting("callsign")
    if not callsign:
        callsign = (await asyncio.to_thread(input, "your callsign: ")).strip() or "anon"
    store.set_setting("callsign", callsign)
    node = Node(ident, store, build_transports(args.transport.split(",")), callsign)
    pending: list[str] = []

    def show(ev: Event) -> None:
        d = ev.data
        if ev.type == "pair_request":
            pending.append(d["fp"])
            print(
                f"\n  pairing with {d['callsign']}  —  code {d['code'][:3]} {d['code'][3:]}"
                "\n  match? (yes/no)"
            )
        elif ev.type == "message" and d["message"]["dir"] == "in":
            m = d["message"]
            print(f"\n  [{m['contact'][:6]}] {m['body']}")
        elif ev.type in ("peer_up", "peer_down", "paired", "pair_failed", "transport_status"):
            print(f"\n  {ev.type}: {d}")

    node.subscribe(show)
    await node.start()
    print(f"airbridge {__version__} — {callsign} ({ident.fingerprint}, key in {where})")
    print(HELP)
    try:
        while True:
            line = (await asyncio.to_thread(input, "> ")).strip()
            cmd, _, rest = line.partition(" ")
            if cmd in ("quit", "exit"):
                break
            if cmd == "nearby":
                for d in node.nearby():
                    print(
                        f"  {d['fp']}  {d['callsign']:<20} {','.join(d['transports'])}"
                        f"{'  paired' if d['paired'] else ''}"
                    )
            elif cmd == "contacts":
                for c in node.contacts():
                    print(
                        f"  {c['fp']}  {c['callsign']:<20} "
                        f"{c['transport'] or 'offline'}  unread {c['unread']}"
                    )
            elif cmd == "pair":
                fp = _match(node, rest.strip())
                if fp:
                    await node.pair(fp)
                else:
                    print("  no such device")
            elif cmd in ("yes", "no") and pending:
                node.confirm_pair(pending.pop(), cmd == "yes")
            elif cmd == "say":
                target, _, text = rest.partition(" ")
                fp = _match(node, target)
                if fp and text:
                    await node.send_text(fp, text)
                else:
                    print("  usage: say <fp> <text>")
            elif cmd == "log":
                fp = _match(node, rest.strip())
                for m in node.messages(fp) if fp else []:
                    glyph = {"queued": "·", "sent": "○", "delivered": "●"}.get(m["status"], "?")
                    print(f"  {'→' if m['dir'] == 'out' else '←'} {glyph} {m['body']}")
            elif cmd == "diag":
                for k, v in node.diagnostics().items():
                    print(f"  {k}: {v}")
            elif cmd:
                print(HELP)
    except (EOFError, KeyboardInterrupt):
        pass
    finally:
        await node.stop()
        store.close()


def _log_to_file(profile_name: str, fmt: str) -> None:
    """Keep an INFO log in ~/Library/Logs/AirBridge (or the platform's log dir) for support."""
    from logging.handlers import RotatingFileHandler

    from platformdirs import user_log_dir

    try:
        d = Path(user_log_dir("AirBridge", appauthor=False))
        d.mkdir(parents=True, exist_ok=True)
        h = RotatingFileHandler(d / f"{profile_name}.log", maxBytes=2_000_000, backupCount=2)
    except OSError:
        return
    h.setFormatter(logging.Formatter(fmt))
    h.setLevel(logging.INFO)
    root = logging.getLogger()
    root.addHandler(h)
    root.setLevel(min(root.level, logging.INFO))
    for h0 in root.handlers:
        if h0 is not h and h0.level == logging.NOTSET:
            h0.setLevel(
                logging.INFO if "-v" in sys.argv or "--verbose" in sys.argv else logging.WARNING
            )
    for noisy in ("bleak", "bless", "websockets", "zeroconf", "asyncio"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    logging.getLogger("airbridge").info("airbridge %s starting, pid %s", sys.platform, os.getpid())


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="airbridge")
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="cmd")
    run = sub.add_parser("run", help="start airbridge")
    run.add_argument("--profile", default="default")
    run.add_argument("--callsign")
    run.add_argument("--transport", default="ble,lan", help="comma list: ble,lan")
    run.add_argument("--headless", action="store_true", help="text console instead of a window")
    run.add_argument("--no-window", action="store_true", help=argparse.SUPPRESS)  # dev/testing only
    run.add_argument("--port", type=int, default=0, help="UI port (default: random)")
    run.add_argument("-v", "--verbose", action="store_true")
    from .bench import add_parser as add_bench

    add_bench(sub)
    scan = sub.add_parser("ble-scan", help="list nearby bluetooth devices (troubleshooting)")
    scan.add_argument("--seconds", type=float, default=15)
    reset = sub.add_parser("reset", help="delete a profile's data (not its keychain key)")
    reset.add_argument("--profile", default="default")
    args = p.parse_args(argv)

    if args.cmd == "bench":
        from .bench import main as bench_main

        logging.basicConfig(level=logging.WARNING)
        bench_main(args)
        return
    if args.cmd == "ble-scan":
        from .blescan import main as scan_main

        raise SystemExit(scan_main(args.seconds))
    if args.cmd == "reset":
        shutil.rmtree(profile(args.profile).root)
        print(f"profile '{args.profile}' cleared")
        return
    if args.cmd != "run":
        p.print_help()
        return
    fmt = "%(asctime)s %(name)s %(message)s"
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING, format=fmt)
    _log_to_file(args.profile, fmt)
    if args.headless:
        with contextlib.suppress(KeyboardInterrupt):
            asyncio.run(headless(args))
        return
    from .app import App, run_app

    names = args.transport.split(",")
    app = App(profile(args.profile), lambda: build_transports(names))
    if args.callsign and not app.storage.get_setting("callsign"):
        app.storage.set_setting("callsign", args.callsign)
    run_app(app, window=not args.no_window, port=args.port)


if __name__ == "__main__":
    main()
