"""Tests for private reminders: GET/POST /reminders, DELETE and fire."""

import sqlite3
import time

import minimost.chat as chat_mod
import minimost.clean as clean_mod
import minimost.common as common_mod
import minimost.events as events_mod

HOUR = 3600


def _insert_message(channel="general", sender="alice", content="hello", ts=None):
    ts = ts or time.time()
    db = sqlite3.connect(str(common_mod.shared_db_path()))
    cur = db.execute(
        "INSERT INTO messages (channel, sender, content, ts) VALUES (?, ?, ?, ?)",
        (channel, sender, content, ts),
    )
    msg_id = cur.lastrowid
    db.commit()
    db.close()
    return msg_id


def _reminder_rows():
    db = sqlite3.connect(str(common_mod.shared_db_path()))
    rows = db.execute(
        "SELECT user, message_id FROM reminders ORDER BY user, message_id"
    ).fetchall()
    db.close()
    return rows


def _make_due(reminder_id):
    db = sqlite3.connect(str(common_mod.shared_db_path()))
    db.execute(
        "UPDATE reminders SET remind_at = ? WHERE id = ?",
        (time.time() - 1, reminder_id),
    )
    db.commit()
    db.close()


def _client_for(app, user):
    c = app.test_client()
    with c.session_transaction() as sess:
        sess["user"] = user
    return c


def _remind(client, msg_id, seconds=HOUR):
    return client.post(
        "/reminders", json={"message_id": msg_id, "remind_at": time.time() + seconds}
    )


# ── POST /reminders ───────────────────────────────────────────────────────────


def test_set_reminder_requires_auth(client):
    assert client.post("/reminders", json={}).status_code == 302


def test_set_reminder_returns_the_list(alice):
    msg_id = _insert_message(content="follow up on this")
    when = time.time() + HOUR

    resp = alice.post("/reminders", json={"message_id": msg_id, "remind_at": when})

    assert resp.status_code == 200
    data = resp.get_json()
    assert len(data) == 1
    r = data[0]
    assert r["id"] == msg_id
    assert r["content"] == "follow up on this"
    assert r["channel"] == "general"
    assert r["remind_at"] == when
    assert r["due"] is False
    assert isinstance(r["reminder_id"], int)
    assert _reminder_rows() == [("alice", msg_id)]


def test_setting_again_moves_the_reminder(alice):
    msg_id = _insert_message()
    _remind(alice, msg_id, HOUR)
    later = time.time() + 5 * HOUR

    data = alice.post(
        "/reminders", json={"message_id": msg_id, "remind_at": later}
    ).get_json()

    assert len(data) == 1
    assert data[0]["remind_at"] == later
    assert _reminder_rows() == [("alice", msg_id)]


def test_reminders_are_private_to_their_owner(app, alice_and_bob):
    msg_id = _insert_message()
    _remind(alice_and_bob, msg_id)

    bob = _client_for(app, "bob")
    assert bob.get("/reminders").get_json() == []


def test_two_users_remind_on_the_same_message_independently(app, alice_and_bob):
    msg_id = _insert_message()
    _remind(alice_and_bob, msg_id)
    _remind(_client_for(app, "bob"), msg_id)

    assert _reminder_rows() == [("alice", msg_id), ("bob", msg_id)]


def test_reminders_are_listed_soonest_first(alice):
    first = _insert_message(content="first")
    second = _insert_message(content="second")
    _remind(alice, second, 5 * HOUR)
    _remind(alice, first, HOUR)

    data = alice.get("/reminders").get_json()
    assert [r["id"] for r in data] == [first, second]


def test_reminder_in_the_past_is_rejected(alice):
    msg_id = _insert_message()
    resp = _remind(alice, msg_id, -60)
    assert resp.status_code == 400
    assert _reminder_rows() == []


def test_reminder_too_far_ahead_is_rejected(alice):
    msg_id = _insert_message()
    resp = _remind(alice, msg_id, (chat_mod.MAX_REMINDER_DAYS + 1) * 86400)
    assert resp.status_code == 400


def test_bad_bodies_are_rejected(alice):
    msg_id = _insert_message()
    for body in (
        {},
        {"message_id": "1", "remind_at": time.time() + HOUR},
        {"message_id": True, "remind_at": time.time() + HOUR},
        {"message_id": msg_id},
        {"message_id": msg_id, "remind_at": "tomorrow"},
        {"message_id": msg_id, "remind_at": True},
    ):
        assert alice.post("/reminders", json=body).status_code == 400, body
    # A non-finite timestamp. JSON has no Infinity, so send it raw.
    resp = alice.post(
        "/reminders",
        data=f'{{"message_id": {msg_id}, "remind_at": Infinity}}',
        content_type="application/json",
    )
    assert resp.status_code == 400
    assert _reminder_rows() == []


def test_reminder_on_unknown_message_is_404(alice):
    assert _remind(alice, 999999).status_code == 404


def test_reminder_on_deleted_message_is_404(alice):
    msg_id = _insert_message()
    db = sqlite3.connect(str(common_mod.shared_db_path()))
    db.execute("UPDATE messages SET deleted = 1 WHERE id = ?", (msg_id,))
    db.commit()
    db.close()
    assert _remind(alice, msg_id).status_code == 404


def test_reminder_in_inaccessible_dm_is_404(alice):
    """Reminders must not be a way to probe conversations alice can't read."""
    msg_id = _insert_message(channel="dm:bob:carol", sender="bob")
    assert _remind(alice, msg_id).status_code == 404
    assert _reminder_rows() == []


def test_reminder_cap(alice, monkeypatch):
    monkeypatch.setattr(chat_mod, "MAX_REMINDERS_PER_USER", 2)
    ids = [_insert_message(content=str(i)) for i in range(3)]
    assert _remind(alice, ids[0]).status_code == 200
    assert _remind(alice, ids[1]).status_code == 200
    assert _remind(alice, ids[2]).status_code == 409
    # Moving one that already exists still works at the cap.
    assert _remind(alice, ids[0], 2 * HOUR).status_code == 200


# ── GET /reminders ────────────────────────────────────────────────────────────


def test_get_reminders_requires_auth(client):
    assert client.get("/reminders").status_code == 302


def test_due_flag_turns_on_when_the_time_passes(alice):
    msg_id = _insert_message()
    rid = _remind(alice, msg_id).get_json()[0]["reminder_id"]
    _make_due(rid)

    data = alice.get("/reminders").get_json()
    assert data[0]["due"] is True


def test_deleted_message_drops_out_of_reminders(alice):
    msg_id = _insert_message(sender="alice")
    _remind(alice, msg_id)
    assert alice.post(f"/delete/{msg_id}").status_code == 200
    assert alice.get("/reminders").get_json() == []


def test_leaving_a_private_channel_hides_its_reminders(alice):
    created = alice.post("/private_channels/create", json={"name": "secret"}).get_json()
    msg_id = _insert_message(channel=created["channel"], content="inside")
    assert _remind(alice, msg_id).status_code == 200

    assert alice.post(f"/private_channels/{created['id']}/leave").status_code == 200

    assert alice.get("/reminders").get_json() == []


# ── DELETE /reminders/<id> ────────────────────────────────────────────────────


def test_cancel_reminder(alice):
    msg_id = _insert_message()
    rid = _remind(alice, msg_id).get_json()[0]["reminder_id"]

    resp = alice.delete(f"/reminders/{rid}")
    assert resp.status_code == 200
    assert resp.get_json() == []
    assert _reminder_rows() == []


def test_cannot_cancel_someone_elses_reminder(app, alice_and_bob):
    msg_id = _insert_message()
    rid = _remind(alice_and_bob, msg_id).get_json()[0]["reminder_id"]

    assert _client_for(app, "bob").delete(f"/reminders/{rid}").status_code == 404
    assert _reminder_rows() == [("alice", msg_id)]


def test_cancel_unknown_reminder_is_404(alice):
    assert alice.delete("/reminders/999").status_code == 404


# ── POST /reminders/<id>/fire ─────────────────────────────────────────────────


def test_fire_due_reminder_only_once(alice):
    """Each open tab asks to fire; only the first one wins."""
    msg_id = _insert_message()
    rid = _remind(alice, msg_id).get_json()[0]["reminder_id"]
    _make_due(rid)

    assert alice.post(f"/reminders/{rid}/fire").get_json() == {"fired": True}
    assert alice.post(f"/reminders/{rid}/fire").get_json() == {"fired": False}
    assert _reminder_rows() == []


def test_fire_before_due_does_nothing(alice):
    msg_id = _insert_message()
    rid = _remind(alice, msg_id).get_json()[0]["reminder_id"]

    assert alice.post(f"/reminders/{rid}/fire").get_json() == {"fired": False}
    assert _reminder_rows() == [("alice", msg_id)]


def test_cannot_fire_someone_elses_reminder(app, alice_and_bob):
    msg_id = _insert_message()
    rid = _remind(alice_and_bob, msg_id).get_json()[0]["reminder_id"]
    _make_due(rid)

    bob = _client_for(app, "bob")
    assert bob.post(f"/reminders/{rid}/fire").get_json() == {"fired": False}
    assert _reminder_rows() == [("alice", msg_id)]


# ── Cleanup and push ──────────────────────────────────────────────────────────


def test_retention_prunes_orphaned_reminders(alice):
    kept = _insert_message(content="kept")
    purged = _insert_message(content="purged")
    _remind(alice, kept)
    _remind(alice, purged)

    db = sqlite3.connect(str(common_mod.shared_db_path()))
    db.execute("DELETE FROM messages WHERE id = ?", (purged,))
    db.commit()
    clean_mod._prune_orphan_rows(db)
    db.commit()
    db.close()

    assert _reminder_rows() == [("alice", kept)]


def test_account_deletion_removes_the_users_reminders(app, alice_and_bob):
    msg_id = _insert_message()
    _remind(alice_and_bob, msg_id)
    _remind(_client_for(app, "bob"), msg_id)

    with app.app_context():
        chat_mod._apply_delete_to_messages("alice", "soft")

    assert _reminder_rows() == [("bob", msg_id)]


def test_reminders_are_pushed_on_a_time_driven_collector():
    """A reminder falls due with no write, so the collector must run on a timer."""
    entry = next(c for c in events_mod._GLOBAL_COLLECTORS if c[0] == "reminders")
    _name, interval, time_driven, fn = entry
    assert time_driven is True
    assert interval <= 10
    assert fn is chat_mod.reminders
