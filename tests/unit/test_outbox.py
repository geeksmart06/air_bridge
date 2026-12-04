import pytest

from airbridge.core.storage import SEEN_KEEP, Storage


@pytest.fixture
def db():
    s = Storage(":memory:")
    s.add_contact(b"k" * 32, "aa", "alice")
    yield s
    s.close()


def queue(db, n):
    ids = []
    for _ in range(n):
        ctr = db.next_send_ctr("aa")
        mid = ctr.to_bytes(8, "big")
        db.add_message(mid, "aa", "out", "text", f"m{ctr}", ctr, "queued")
        db.enqueue(mid, "aa")
        ids.append(mid)
    return ids


def test_counter_increments(db):
    assert [db.next_send_ctr("aa") for _ in range(3)] == [1, 2, 3]


def test_outbox_in_counter_order_and_dequeue(db):
    ids = queue(db, 5)
    assert [m.ctr for m in db.outbox("aa")] == [1, 2, 3, 4, 5]
    db.dequeue(ids[1])
    db.set_status(ids[1], "delivered")
    assert [m.ctr for m in db.outbox("aa")] == [1, 3, 4, 5]
    assert db.outbox_size("aa") == 4
    assert db.message(ids[1]).status == "delivered"


def test_outbox_survives_reopen(tmp_path):
    p = tmp_path / "x.db"
    s = Storage(p)
    s.add_contact(b"k" * 32, "aa", "alice")
    queue(s, 3)
    s.close()
    s2 = Storage(p)
    assert len(s2.outbox("aa")) == 3
    s2.close()


def test_enqueue_is_idempotent(db):
    ids = queue(db, 1)
    db.enqueue(ids[0], "aa")
    assert db.outbox_size() == 1


def test_delivered_never_regresses(db):
    (mid,) = queue(db, 1)
    db.set_status(mid, "delivered")
    db.set_status(mid, "sent")
    assert db.message(mid).status == "delivered"


def test_forget_clears_everything(db):
    queue(db, 2)
    db.mark_seen("aa", b"x" * 8)
    db.forget_contact("aa")
    assert db.contact("aa") is None
    assert db.outbox_size() == 0 and db.messages("aa") == [] and not db.seen("aa", b"x" * 8)


def test_seen_and_prune(db):
    for i in range(SEEN_KEEP + 10):
        db.mark_seen("aa", i.to_bytes(8, "big"))
    db.prune_seen()
    assert db.db.execute("SELECT COUNT(*) FROM seen_ids").fetchone()[0] == SEEN_KEEP
    assert db.seen("aa", (SEEN_KEEP + 9).to_bytes(8, "big"))


def test_unread_and_mark_read(db):
    db.add_message(b"i" * 8, "aa", "in", "text", "hey", 1, "delivered")
    assert db.unread() == {"aa": 1}
    db.mark_read("aa")
    assert db.unread() == {}


def test_settings(db):
    assert db.get_setting("callsign") is None
    db.set_setting("callsign", "kilo")
    assert db.get_setting("callsign") == "kilo"
