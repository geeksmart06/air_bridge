"""SQLite storage: contacts, messages, outbox, dedupe ids, settings."""

from __future__ import annotations

import json
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS contacts(
  id_pub BLOB PRIMARY KEY, fingerprint TEXT UNIQUE NOT NULL, callsign TEXT NOT NULL,
  paired_at INTEGER NOT NULL, last_seen INTEGER, last_transport TEXT,
  send_ctr INTEGER NOT NULL DEFAULT 0, recv_ctr INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS messages(
  msg_id BLOB PRIMARY KEY, contact TEXT NOT NULL, direction TEXT NOT NULL,
  kind TEXT NOT NULL, body TEXT, file_id TEXT, ctr INTEGER NOT NULL,
  created_at INTEGER NOT NULL, sort_key REAL NOT NULL, status TEXT NOT NULL,
  delivered_at INTEGER, read INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS messages_by_contact ON messages(contact, sort_key);
CREATE TABLE IF NOT EXISTS outbox(
  msg_id BLOB PRIMARY KEY, contact TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
  next_try INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS files(
  file_id TEXT PRIMARY KEY, msg_id BLOB, name TEXT, size INTEGER, sha256 BLOB,
  path TEXT, done INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS seen_ids(
  contact TEXT NOT NULL, msg_id BLOB NOT NULL, at INTEGER NOT NULL,
  PRIMARY KEY(contact, msg_id));
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
"""

SEEN_KEEP = 4096


def now_ms() -> int:
    return int(time.time() * 1000)


@dataclass(frozen=True, slots=True)
class Contact:
    id_pub: bytes
    fingerprint: str
    callsign: str
    paired_at: int
    last_seen: int | None
    last_transport: str | None


@dataclass(frozen=True, slots=True)
class Message:
    msg_id: bytes
    contact: str  # fingerprint
    direction: str  # "out" | "in"
    kind: str
    body: str | None
    ctr: int
    created_at: int
    status: str  # queued | sent | delivered | failed
    delivered_at: int | None
    read: bool

    def to_json(self) -> dict[str, Any]:
        return {
            "id": self.msg_id.hex(),
            "contact": self.contact,
            "dir": self.direction,
            "kind": self.kind,
            "body": self.body,
            "ctr": self.ctr,
            "at": self.created_at,
            "status": self.status,
            "read": self.read,
        }


_MSG_COLS = "msg_id, contact, direction, kind, body, ctr, created_at, status, delivered_at, read"


def _msg(row: sqlite3.Row) -> Message:
    return Message(*row[:9], bool(row[9]))


class Storage:
    def __init__(self, path: Path | str) -> None:
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path), isolation_level=None, check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=NORMAL")
        self.db.executescript(SCHEMA)

    def close(self) -> None:
        self.db.close()

    # settings
    def get_setting(self, key: str, default: str | None = None) -> str | None:
        row = self.db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return row[0] if row else default

    def set_setting(self, key: str, value: str) -> None:
        self.db.execute("INSERT OR REPLACE INTO settings(key, value) VALUES(?, ?)", (key, value))

    # contacts
    def add_contact(self, id_pub: bytes, fp: str, callsign: str) -> Contact:
        self.db.execute(
            "INSERT INTO contacts(id_pub, fingerprint, callsign, paired_at) VALUES(?,?,?,?) "
            "ON CONFLICT(id_pub) DO UPDATE SET callsign=excluded.callsign",
            (id_pub, fp, callsign, now_ms()),
        )
        c = self.contact(fp)
        assert c
        return c

    def contact(self, fp: str) -> Contact | None:
        row = self.db.execute(
            "SELECT id_pub, fingerprint, callsign, paired_at, last_seen, last_transport "
            "FROM contacts WHERE fingerprint=?",
            (fp,),
        ).fetchone()
        return Contact(*row) if row else None

    def contacts(self) -> list[Contact]:
        rows = self.db.execute(
            "SELECT id_pub, fingerprint, callsign, paired_at, last_seen, last_transport "
            "FROM contacts ORDER BY last_seen DESC"
        ).fetchall()
        return [Contact(*r) for r in rows]

    def touch_contact(self, fp: str, transport: str, callsign: str | None = None) -> None:
        self.db.execute(
            "UPDATE contacts SET last_seen=?, last_transport=?, callsign=COALESCE(?, callsign) "
            "WHERE fingerprint=?",
            (now_ms(), transport, callsign, fp),
        )

    def forget_contact(self, fp: str) -> None:
        with self.db:
            self.db.execute("BEGIN")
            for table in ("outbox", "messages", "seen_ids"):
                self.db.execute(f"DELETE FROM {table} WHERE contact=?", (fp,))
            self.db.execute("DELETE FROM contacts WHERE fingerprint=?", (fp,))

    def next_send_ctr(self, fp: str) -> int:
        self.db.execute("UPDATE contacts SET send_ctr=send_ctr+1 WHERE fingerprint=?", (fp,))
        row = self.db.execute("SELECT send_ctr FROM contacts WHERE fingerprint=?", (fp,)).fetchone()
        return int(row[0]) if row else 1

    def recv_ctr(self, fp: str) -> int:
        row = self.db.execute("SELECT recv_ctr FROM contacts WHERE fingerprint=?", (fp,)).fetchone()
        return int(row[0]) if row else 0

    def set_recv_ctr(self, fp: str, ctr: int) -> None:
        self.db.execute("UPDATE contacts SET recv_ctr=? WHERE fingerprint=?", (ctr, fp))

    # messages
    def add_message(
        self,
        msg_id: bytes,
        fp: str,
        direction: str,
        kind: str,
        body: str | None,
        ctr: int,
        status: str,
        created_at: int | None = None,
    ) -> Message:
        at = created_at or now_ms()
        self.db.execute(
            "INSERT OR IGNORE INTO messages(msg_id, contact, direction, kind, body, ctr, "
            "created_at, sort_key, status, read) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (
                msg_id,
                fp,
                direction,
                kind,
                body,
                ctr,
                at,
                time.time(),
                status,
                1 if direction == "out" else 0,
            ),
        )
        m = self.message(msg_id)
        assert m
        return m

    def message(self, msg_id: bytes) -> Message | None:
        row = self.db.execute(
            f"SELECT {_MSG_COLS} FROM messages WHERE msg_id=?", (msg_id,)
        ).fetchone()
        return _msg(row) if row else None

    def messages(self, fp: str, limit: int = 500) -> list[Message]:
        rows = self.db.execute(
            f"SELECT {_MSG_COLS} FROM (SELECT * FROM messages WHERE contact=? "
            "ORDER BY sort_key DESC LIMIT ?) ORDER BY sort_key",
            (fp, limit),
        ).fetchall()
        return [_msg(r) for r in rows]

    def set_status(self, msg_id: bytes, status: str) -> None:
        delivered = now_ms() if status == "delivered" else None
        self.db.execute(
            "UPDATE messages SET status=?, delivered_at=COALESCE(?, delivered_at) WHERE msg_id=? "
            "AND status != 'delivered'",
            (status, delivered, msg_id),
        )

    def bump_sort_key(self, msg_id: bytes) -> None:
        self.db.execute("UPDATE messages SET sort_key=? WHERE msg_id=?", (time.time(), msg_id))

    def mark_read(self, fp: str) -> None:
        self.db.execute("UPDATE messages SET read=1 WHERE contact=? AND read=0", (fp,))

    def unread(self) -> dict[str, int]:
        rows = self.db.execute(
            "SELECT contact, COUNT(*) FROM messages WHERE read=0 GROUP BY contact"
        ).fetchall()
        return {r[0]: r[1] for r in rows}

    def export_history(self) -> str:
        out = {
            c.fingerprint: {
                "callsign": c.callsign,
                "messages": [m.to_json() for m in self.messages(c.fingerprint, 10**9)],
            }
            for c in self.contacts()
        }
        return json.dumps(out, indent=2)

    def clear_history(self) -> None:
        self.db.execute("DELETE FROM messages")
        self.db.execute("DELETE FROM outbox")

    # outbox
    def enqueue(self, msg_id: bytes, fp: str) -> None:
        self.db.execute("INSERT OR IGNORE INTO outbox(msg_id, contact) VALUES(?, ?)", (msg_id, fp))

    def outbox(self, fp: str) -> list[Message]:
        rows = self.db.execute(
            f"SELECT {', '.join('m.' + c.strip() for c in _MSG_COLS.split(','))} "
            "FROM outbox o JOIN messages m ON m.msg_id=o.msg_id "
            "WHERE o.contact=? ORDER BY m.ctr",
            (fp,),
        ).fetchall()
        return [_msg(r) for r in rows]

    def outbox_size(self, fp: str | None = None) -> int:
        q, args = ("SELECT COUNT(*) FROM outbox", ())
        if fp:
            q, args = q + " WHERE contact=?", (fp,)
        return int(self.db.execute(q, args).fetchone()[0])

    def bump_attempt(self, msg_id: bytes) -> None:
        self.db.execute("UPDATE outbox SET attempts=attempts+1 WHERE msg_id=?", (msg_id,))

    def dequeue(self, msg_id: bytes) -> None:
        self.db.execute("DELETE FROM outbox WHERE msg_id=?", (msg_id,))

    # dedupe
    def seen(self, fp: str, msg_id: bytes) -> bool:
        return (
            self.db.execute(
                "SELECT 1 FROM seen_ids WHERE contact=? AND msg_id=?", (fp, msg_id)
            ).fetchone()
            is not None
        )

    def mark_seen(self, fp: str, msg_id: bytes) -> None:
        self.db.execute(
            "INSERT OR IGNORE INTO seen_ids(contact, msg_id, at) VALUES(?,?,?)",
            (fp, msg_id, now_ms()),
        )

    def prune_seen(self) -> None:
        for (fp,) in self.db.execute("SELECT DISTINCT contact FROM seen_ids").fetchall():
            self.db.execute(
                "DELETE FROM seen_ids WHERE contact=? AND rowid NOT IN (SELECT rowid FROM "
                "seen_ids WHERE contact=? ORDER BY at DESC, rowid DESC LIMIT ?)",
                (fp, fp, SEEN_KEEP),
            )
