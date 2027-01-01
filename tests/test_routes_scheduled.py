"""Tests for scheduled messages: the routes, delivery, and catching up."""

import io
import os
import sqlite3
import time

import pytest

import minimost.chat as chat_mod
import minimost.clean as clean_mod
import minimost.common as common_mod
import minimost.presence as presence_mod
import minimost.scheduled as scheduled_mod

HOUR = 3600


def _client_for(app, user):
    c = app.test_client()
    with c.session_transaction() as sess:
        sess["user"] = user
    return c


def _query(sql, *params):
    db = sqlite3.connect(str(common_mod.shared_db_path()))
    db.row_factory = sqlite3.Row
    rows = db.execute(sql, params).fetchall()
    db.commit()
    db.close()
    return rows


def _schedule(client, text="later", channel="general", seconds=HOUR, **form):
    return client.post(
        f"/schedule/{channel}",
        data={"text": text, "send_at": time.time() + seconds, **form},
    )


def _schedule_with_file(client, name="notes.txt"):
    resp = _schedule(client, files=(io.BytesIO(b"hi"), name))
    return resp.get_json()[0]["filenames"][0]


def _messages(channel="general"):
    return _query("SELECT * FROM messages WHERE channel = ? ORDER BY ts", channel)


def _deliver_after(seconds=2 * HOUR):
    return scheduled_mod.deliver_due(time.time() + seconds)


# ── Scheduling ────────────────────────────────────────────────────────────────


def test_requires_auth(client):
    assert client.post("/schedule/general").status_code == 302
    assert client.get("/scheduled").status_code == 302


def test_escapes_unknown_name_in_error(alice):
    resp = _schedule(alice, channel="dm:%3Cb%3Eghost%3Cb%3E:alice")
    assert resp.status_code == 400
    assert b"&lt;b&gt;ghost" in resp.data
    assert b"<b>" not in resp.data


def test_schedule_is_pending_not_sent(alice):
    resp = _schedule(alice, "later")
    assert resp.status_code == 200
    (entry,) = resp.get_json()
    assert entry["content"] == "later"
    assert entry["channel"] == "general"
    assert entry["error"] is None
    assert alice.get("/scheduled").get_json() == [entry]
    assert _messages() == []


def test_pending_is_private_to_the_sender(app, alice_and_bob):
    _schedule(alice_and_bob)
    assert _client_for(app, "bob").get("/scheduled").get_json() == []


@pytest.mark.parametrize(
    "send_at", ["", "soon", "nan", "inf", "0", str(time.time() + 400 * 86400)]
)
def test_schedule_rejects_bad_times(alice, send_at):
    resp = alice.post("/schedule/general", data={"text": "x", "send_at": send_at})
    assert resp.status_code == 400


def test_schedule_makes_the_same_checks_as_send(alice):
    assert _schedule(alice, channel="nope").status_code == 403
    assert _schedule(alice, channel="dm:alice:ghost").status_code == 400
    assert _schedule(alice, text="").status_code == 400
    too_long = "x" * (chat_mod.MAX_MESSAGE_LEN + 1)
    assert _schedule(alice, text=too_long).status_code == 413


def test_schedule_is_capped(alice, monkeypatch):
    monkeypatch.setattr(scheduled_mod, "MAX_SCHEDULED_PER_USER", 1)
    assert _schedule(alice).status_code == 200
    assert _schedule(alice).status_code == 409


# ── Delivery ──────────────────────────────────────────────────────────────────


def test_not_delivered_before_its_time(alice):
    _schedule(alice)
    assert scheduled_mod.deliver_due() == 0
    assert _messages() == []


def test_delivery_moves_it_to_messages(app, alice_and_bob):
    send_at = _schedule(alice_and_bob, "hi @bob").get_json()[0]["send_at"]
    before = presence_mod.read_event_signal()

    assert _deliver_after() == 1

    assert alice_and_bob.get("/scheduled").get_json() == []
    (msg,) = _client_for(app, "bob").get("/messages/general?after=0").get_json()
    assert msg["content"] == "hi @bob"
    assert msg["sender"] == "alice"
    assert msg["scheduled_for"] == send_at
    assert msg["mentions"] == '["bob"]'
    # Stamped when really sent, so clients' cursors pick it up.
    assert abs(msg["ts"] - time.time()) < 10
    # Open streams are woken although no request was made.
    assert presence_mod.read_event_signal() > before


def test_delivered_only_once(alice):
    _schedule(alice)
    _deliver_after()
    assert _deliver_after() == 0
    assert len(_messages()) == 1


def test_overdue_messages_are_sent_oldest_first(alice):
    """What a restart finds: messages whose time passed while it was down."""
    _schedule(alice, "second", seconds=200)
    _schedule(alice, "first", seconds=100)
    _query("UPDATE scheduled_messages SET send_at = send_at - ?", 5 * HOUR)
    assert scheduled_mod.deliver_due() == 2
    assert [m["content"] for m in _messages()] == ["first", "second"]


def test_ordinary_messages_are_not_marked(alice):
    alice.post("/send/general", data={"text": "now"})
    assert _messages()[0]["scheduled_for"] is None


def test_delivery_does_not_mark_the_channel_read(app, alice_and_bob):
    _client_for(app, "bob").post("/send/general", data={"text": "unread"})
    _schedule(alice_and_bob)
    _deliver_after()
    unreads = alice_and_bob.get("/channel_unreads").get_json()
    assert unreads["general"] == 1


def test_undeliverable_is_kept_with_the_reason(alice_and_bob):
    _schedule(alice_and_bob, channel="dm:alice:bob")
    _query("UPDATE scheduled_messages SET channel = 'dm:alice:ghost'")
    _deliver_after()
    (entry,) = alice_and_bob.get("/scheduled").get_json()
    assert "ghost" in entry["error"]
    assert _messages("dm:alice:ghost") == []
    # Not retried until the sender does something about it.
    assert _deliver_after() == 0


def test_one_failure_does_not_hold_up_the_rest(alice, monkeypatch):
    _schedule(alice, "bad", seconds=100)
    _schedule(alice, "good", seconds=200)
    real = chat_mod._insert_message

    def flaky(db, channel, sender, text, *args, **kwargs):
        if text == "bad":
            raise sqlite3.OperationalError("disk I/O error")
        return real(db, channel, sender, text, *args, **kwargs)

    monkeypatch.setattr(chat_mod, "_insert_message", flaky)
    with pytest.raises(sqlite3.OperationalError):
        _deliver_after()
    assert [m["content"] for m in _messages()] == ["good"]
    # Rolled back whole: still pending, and sent once the trouble is over.
    monkeypatch.setattr(chat_mod, "_insert_message", real)
    assert _deliver_after() == 1
    assert [m["content"] for m in _messages()] == ["good", "bad"]


# ── Changing and cancelling ───────────────────────────────────────────────────


def test_reschedule_moves_it_and_clears_the_error(alice):
    entry = _schedule(alice).get_json()[0]
    _query("UPDATE scheduled_messages SET error = 'x'")
    when = time.time() + 5 * HOUR
    resp = alice.post(f"/scheduled/{entry['id']}", json={"send_at": when})
    (moved,) = resp.get_json()
    assert moved["send_at"] == when
    assert moved["error"] is None
    assert _deliver_after(2 * HOUR) == 0


def test_reschedule_rejects_a_bad_time(alice):
    entry = _schedule(alice).get_json()[0]
    for bad in (None, "soon", True, time.time() - 5):
        resp = alice.post(f"/scheduled/{entry['id']}", json={"send_at": bad})
        assert resp.status_code == 400


def test_cancel_removes_it_and_its_files(alice):
    name = _schedule_with_file(alice)
    entry = alice.get("/scheduled").get_json()[0]
    assert (chat_mod.UPLOAD_DIR / name).exists()
    resp = alice.delete(f"/scheduled/{entry['id']}")
    assert resp.get_json() == []
    assert not (chat_mod.UPLOAD_DIR / name).exists()
    assert _deliver_after() == 0


def test_only_the_sender_can_change_or_cancel(app, alice_and_bob):
    entry = _schedule(alice_and_bob).get_json()[0]
    bob = _client_for(app, "bob")
    url = f"/scheduled/{entry['id']}"
    assert bob.post(url, json={"send_at": time.time() + HOUR}).status_code == 404
    assert bob.delete(url).status_code == 404
    assert len(alice_and_bob.get("/scheduled").get_json()) == 1


def test_leaving_a_private_channel_cancels(app, alice_and_bob):
    channel_id = alice_and_bob.post(
        "/private_channels/create", json={"name": "secret", "members": ["bob"]}
    ).get_json()["id"]
    _schedule(alice_and_bob, "gone", channel=f"private:{channel_id}")
    _schedule(alice_and_bob, "stays")
    alice_and_bob.post(f"/private_channels/{channel_id}/leave")
    pending = alice_and_bob.get("/scheduled").get_json()
    assert [p["content"] for p in pending] == ["stays"]


def test_deleting_the_account_cancels(alice):
    _schedule(alice)
    resp = alice.post(
        "/delete_account", json={"type": "soft", "password": "Password1!"}
    )
    assert resp.status_code == 200
    assert _deliver_after() == 0
    assert _messages() == []


# ── Attachments ───────────────────────────────────────────────────────────────


def test_pending_file_is_visible_to_the_sender_only(app, alice_and_bob):
    name = _schedule_with_file(alice_and_bob)
    bob = _client_for(app, "bob")
    assert alice_and_bob.get(f"/files/{name}").status_code == 200
    assert bob.get(f"/files/{name}").status_code == 404
    _deliver_after()
    assert bob.get(f"/files/{name}").status_code == 200


def test_pending_file_outlives_retention(alice):
    name = _schedule_with_file(alice)
    path = chat_mod.UPLOAD_DIR / name
    long_ago = time.time() - 90 * 86400
    os.utime(str(path), (long_ago, long_ago))

    def clean():
        clean_mod.delete_files_older_than(
            str(chat_mod.UPLOAD_DIR), 30, 30, owner_db=str(common_mod.shared_db_path())
        )

    clean()
    assert path.exists()
    # Sending it starts the retention period afresh.
    _deliver_after()
    clean()
    assert path.exists()


# ── Schema and startup ────────────────────────────────────────────────────────


def test_existing_database_gains_the_columns(isolated_dbs):
    common_mod.init_messages_db()
    db = sqlite3.connect(str(common_mod.shared_db_path()))
    db.executescript(
        "DROP TABLE messages;"
        "CREATE TABLE messages (id INTEGER PRIMARY KEY, channel TEXT, sender TEXT,"
        " content TEXT, filename TEXT, ts REAL);"
    )
    db.close()
    common_mod.init_messages_db()
    columns = [r["name"] for r in _query("PRAGMA table_info(messages)")]
    assert {"scheduled_for", "client_msg_id"} <= set(columns)


def test_dispatcher_can_be_skipped(monkeypatch):
    started = []
    monkeypatch.setattr(
        scheduled_mod.threading, "Thread", lambda **kw: started.append(kw)
    )
    monkeypatch.setenv("MINIMOST_SKIP_SCHEDULER", "1")
    scheduled_mod.start_dispatcher()
    assert started == []
