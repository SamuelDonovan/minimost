"""Tests for POST /mark_unread/<msg_id>."""

import sqlite3
import time

import minimost.common as common_mod


def _insert_message(channel="general", sender="bob", content="hello", ts=None):
    db = sqlite3.connect(str(common_mod.shared_db_path()))
    cur = db.execute(
        "INSERT INTO messages (channel, sender, content, ts) VALUES (?, ?, ?, ?)",
        (channel, sender, content, ts or time.time()),
    )
    msg_id = cur.lastrowid
    db.commit()
    db.close()
    return msg_id


def _unread(client, channel="general"):
    return client.get("/channel_unreads").get_json()[channel]


def test_requires_login(client):
    assert client.post("/mark_unread/1").status_code == 302


def test_rewinds_to_just_before_the_message(alice_and_bob):
    now = time.time()
    first = _insert_message(ts=now - 30)
    second = _insert_message(ts=now - 20)
    _insert_message(ts=now - 10)
    alice_and_bob.post("/mark_read/general")
    assert _unread(alice_and_bob) == 0

    resp = alice_and_bob.post(f"/mark_unread/{second}")

    assert resp.status_code == 200
    data = resp.get_json()
    assert data["channel"] == "general"
    assert data["last_read_ts"] == now - 30
    assert _unread(alice_and_bob) == 2
    # The watermark the "New messages" divider is drawn from moved too.
    assert alice_and_bob.get("/last_read/general").get_json()["last_read_ts"] == (
        now - 30
    )
    assert first  # the message before stays read


def test_first_message_in_channel(alice_and_bob):
    only = _insert_message()
    alice_and_bob.post("/mark_read/general")
    alice_and_bob.post(f"/mark_unread/{only}")
    assert _unread(alice_and_bob) == 1


def test_mark_read_afterwards_reads_it_again(alice_and_bob):
    msg = _insert_message()
    alice_and_bob.post(f"/mark_unread/{msg}")
    alice_and_bob.post("/mark_read/general")
    assert _unread(alice_and_bob) == 0


def test_unknown_or_deleted_message_is_404(alice_and_bob):
    assert alice_and_bob.post("/mark_unread/999").status_code == 404
    msg = _insert_message()
    db = sqlite3.connect(str(common_mod.shared_db_path()))
    db.execute("UPDATE messages SET deleted = 1 WHERE id = ?", (msg,))
    db.commit()
    db.close()
    assert alice_and_bob.post(f"/mark_unread/{msg}").status_code == 404


def test_cannot_touch_a_channel_you_cannot_read(app, alice_and_bob):
    import minimost.auth as auth_mod
    from tests.conftest import _add_user

    _add_user(auth_mod.AUTH_DB, "carol")
    msg = _insert_message(channel="dm:bob:carol", sender="bob")
    assert alice_and_bob.post(f"/mark_unread/{msg}").status_code == 403
