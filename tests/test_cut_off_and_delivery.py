"""Tests for access that has to end at once, and for changes nobody may miss."""

import sqlite3
import threading
import time

import pytest

import minimost.auth as auth_mod
import minimost.chat as chat_mod
import minimost.common as common_mod
import minimost.presence as presence_mod
from tests.conftest import _ensure_user


@pytest.fixture
def bob(app, alice_and_bob):
    client = app.test_client()
    with client.session_transaction() as sess:
        sess["user"] = "bob"
    return client


def _messages(client, channel="general", after=0):
    return client.get(f"/messages/{channel}?after={after}").get_json()


def _team(alice):
    """A private channel of alice and bob: its identifier and the URL to leave it."""
    made = alice.post(
        "/private_channels/create", json={"name": "team", "members": ["bob"]}
    ).get_json()
    return made["channel"], f"/private_channels/{made['id']}/leave"


# ── Deleted accounts ──────────────────────────────────────────────────────────


@pytest.mark.parametrize("kind", ["soft", "hard"])
def test_deleting_an_account_ends_its_other_sessions(app, alice_and_bob, bob, kind):
    elsewhere = app.test_client()
    with elsewhere.session_transaction() as sess:
        sess["user"] = "bob"
    assert elsewhere.get("/channels").status_code == 200

    resp = bob.post("/delete_account", json={"type": kind, "password": "Password1!"})
    assert resp.status_code == 200

    assert elsewhere.get("/messages/dm:alice:bob").status_code == 302
    assert elsewhere.post("/send/general", data={"text": "ghost"}).status_code == 302
    assert "ghost" not in [m["content"] for m in _messages(alice_and_bob)]


def test_a_session_without_an_account_is_not_current(isolated_dbs):
    assert not auth_mod.session_is_current("nobody", 0)
    assert not auth_mod.session_is_current("nobody", None)


# ── Leaving a private channel ─────────────────────────────────────────────────


def test_former_member_cannot_change_their_messages(alice_and_bob, bob):
    channel, leave = _team(alice_and_bob)
    bob.post(f"/send/{channel}", data={"text": "original"})
    msg_id = _messages(alice_and_bob, channel)[-1]["id"]
    assert bob.post(leave).status_code == 200

    assert bob.post(f"/edit/{msg_id}", data={"text": "changed"}).status_code == 403
    assert bob.post(f"/delete/{msg_id}").status_code == 403
    assert "original" in [m["content"] for m in _messages(alice_and_bob, channel)]


def test_open_stream_stops_at_leaving(alice_and_bob, bob, monkeypatch):
    import minimost.events as events

    monkeypatch.setattr(events, "_TICK_SECONDS", 0.01)
    monkeypatch.setattr(events, "_MAX_STREAM_SECONDS", 10)
    channel, leave = _team(alice_and_bob)
    stream = events._event_stream("bob", 0, channel, 0.0, False)

    def frames_until(wanted, seconds):
        seen, end = "", time.time() + seconds
        for frame in stream:
            seen += frame
            if wanted in seen or time.time() > end:
                break
        return seen

    alice_and_bob.post(f"/send/{channel}", data={"text": "while a member"})
    assert "while a member" in frames_until("while a member", 5)

    bob.post(leave)
    alice_and_bob.post(f"/send/{channel}", data={"text": "after leaving"})
    alice_and_bob.post("/send/general", data={"text": "hi"})
    monkeypatch.setattr(events, "_KEEPALIVE_SECONDS", 0.05)
    assert "after leaving" not in frames_until("after leaving", 1.5)


def test_leaving_a_channel_leaves_its_call_for_good(app, alice_and_bob, bob):
    channel, leave = _team(alice_and_bob)
    # A third person, so that the call goes on without bob.
    _ensure_user("carol")
    carol = app.test_client()
    with carol.session_transaction() as sess:
        sess["user"] = "carol"
    add = leave.replace("/leave", "/add_member")
    assert alice_and_bob.post(add, json={"username": "carol"}).status_code == 200
    call = alice_and_bob.post("/calls/initiate", json={"channel": channel}).get_json()
    accept = f"/calls/{call['call_id']}/accept"
    assert bob.post(accept).status_code == 200
    assert carol.post(accept).status_code == 200

    bob.post(leave)
    db = sqlite3.connect(presence_mod.PRESENCE_DB)
    left = db.execute(
        "SELECT username FROM call_participants WHERE call_id = ? ORDER BY username",
        (call["call_id"],),
    ).fetchall()
    db.close()
    assert left == [("alice",), ("carol",)]
    assert bob.post(accept).status_code == 403


# ── Deleted messages ──────────────────────────────────────────────────────────


def test_deleted_message_is_announced_without_its_text(alice_and_bob, bob):
    alice_and_bob.post("/send/general", data={"text": "secret @bob"})
    sent = _messages(bob)[-1]
    alice_and_bob.post(f"/delete/{sent['id']}")

    assert "secret" not in bob.get(f"/message/{sent['id']}").get_data(as_text=True)
    resp = bob.get(f"/messages/general?after={sent['ts']}")
    assert "secret" not in resp.get_data(as_text=True)
    (tombstone,) = resp.get_json()
    assert tombstone["deleted"]
    assert tombstone["id"] == sent["id"]


def test_deleted_attachment_cannot_be_opened(alice_and_bob):
    db = chat_mod.get_db()
    db.execute(
        "INSERT INTO messages (channel, sender, filename, ts)"
        " VALUES ('general', 'alice', 'plan.pdf', 1)"
    )
    db.commit()
    assert chat_mod._can_access_file("plan.pdf", "bob")
    db.execute("UPDATE messages SET deleted = 1 WHERE filename = 'plan.pdf'")
    db.commit()
    db.close()
    assert not chat_mod._can_access_file("plan.pdf", "bob")


# ── Database locks ────────────────────────────────────────────────────────────


def test_connections_end_with_the_request(app, isolated_dbs):
    with app.app_context():
        held = common_mod.connect(common_mod.shared_db_path())
        held.execute("CREATE TABLE IF NOT EXISTS probe (x)")
        held.execute("INSERT INTO probe VALUES (1)")  # takes the write lock
    with pytest.raises(sqlite3.ProgrammingError):
        held.execute("SELECT 1")
    other = sqlite3.connect(str(common_mod.shared_db_path()), timeout=0)
    other.execute("BEGIN IMMEDIATE")
    other.close()


def test_text_that_cannot_be_stored_is_refused(alice_and_bob, bob):
    resp = alice_and_bob.post(
        "/settings", data='{"bio": "\\ud83d"}', content_type="application/json"
    )
    assert resp.status_code == 400
    assert bob.post("/settings", json={"bio": "hi"}).status_code == 200


def test_changes_are_timed_once_nobody_else_can_write(isolated_dbs):
    """Timed any earlier, a change could land behind cursors already past it."""
    common_mod.init_messages_db()
    first = sqlite3.connect(
        str(common_mod.shared_db_path()), check_same_thread=False, isolation_level=None
    )
    first.execute("BEGIN IMMEDIATE")
    released = []

    def release():
        released.append(time.time())
        first.execute("COMMIT")

    timer = threading.Timer(0.3, release)
    timer.start()
    db = chat_mod.get_db()
    ts = chat_mod.begin_write(db)
    db.close()
    timer.join()
    first.close()
    assert ts >= released[0]


# ── Paging ────────────────────────────────────────────────────────────────────


def test_a_page_never_splits_what_was_sent_together(alice):
    db = chat_mod.get_db()
    db.executemany(
        "INSERT INTO messages (channel, sender, content, ts)"
        " VALUES ('general', 'bob', ?, ?)",
        [("first", 1), ("part 1", 2), ("part 2", 2), ("part 3", 2), ("last", 3)],
    )
    db.commit()
    db.close()

    page = alice.get("/messages/general?after=0&limit=2").get_json()
    assert [m["content"] for m in page] == ["part 1", "part 2", "part 3", "last"]
    older = alice.get(f"/messages_before/general?before={page[0]['ts']}&limit=2")
    assert [m["content"] for m in older.get_json()] == ["first"]


# ── Calls and screen shares ───────────────────────────────────────────────────

DM = "dm:alice:bob"


def _call(alice, bob):
    call_id = alice.post("/calls/initiate", json={"channel": DM}).get_json()["call_id"]
    assert bob.post(f"/calls/{call_id}/accept").status_code == 200
    return f"/calls/{call_id}"


def _joined(client, call, username):
    people = client.get(f"{call}/state").get_json()["participants"]
    return next(p["joined_ts"] for p in people if p["username"] == username)


def test_signals_for_a_connection_from_before_a_rejoin_are_refused(alice_and_bob, bob):
    call = _call(alice_and_bob, bob)

    def offer(session):
        body = {"to": "bob", "type": "offer", "payload": {}, "session": session}
        return alice_and_bob.post(f"{call}/signal", json=body).status_code

    before = _joined(alice_and_bob, call, "bob")
    assert offer(before) == 200
    assert bob.post(f"{call}/accept").status_code == 200  # back after a reload
    now = _joined(alice_and_bob, call, "bob")
    assert now > before
    assert offer(before) == 409
    assert offer(now) == 200
    assert offer(None) == 200  # a page from before this was added

    signal, _older_page = bob.get(f"{call}/signals").get_json()
    assert signal["session"] == _joined(bob, call, "alice")


def _shares(client):
    return client.get(f"/screenshare/active?channel={DM}").get_json()


def _last_seen(share_id, seconds_ago=None):
    db = sqlite3.connect(presence_mod.PRESENCE_DB)
    if seconds_ago is not None:
        db.execute(
            "UPDATE screenshares SET last_seen_ts = ?", (time.time() - seconds_ago,)
        )
        db.commit()
    row = db.execute(
        "SELECT last_seen_ts FROM screenshares WHERE share_id = ?", (share_id,)
    ).fetchone()
    db.close()
    return row[0]


def test_share_ends_when_its_sharer_goes_silent(alice_and_bob, bob):
    share = alice_and_bob.post("/screenshare/start", json={"channel": DM}).get_json()
    signals = f"/screenshare/{share['share_id']}/signals"
    assert len(_shares(bob)) == 1

    # A background tab may only get to run once a minute.
    _last_seen(share["share_id"], seconds_ago=70)
    assert len(_shares(bob)) == 1
    _last_seen(share["share_id"], seconds_ago=100)
    assert _shares(bob) == []

    # Only the sharer's own poll counts, and brings the share back.
    bob.get(signals)
    assert _shares(bob) == []
    alice_and_bob.get(signals)
    assert len(_shares(bob)) == 1


def test_signing_out_everywhere_hangs_up_and_stops_sharing(alice_and_bob, bob):
    alice_and_bob.post("/screenshare/start", json={"channel": DM})
    call = _call(alice_and_bob, bob)
    alice_and_bob.post("/logout-everywhere")

    assert _shares(bob) == []
    assert bob.get(f"{call}/state").get_json()["state"] == "ended"


def test_leaving_a_channel_stops_sharing_in_it(alice_and_bob, bob):
    channel, leave = _team(alice_and_bob)
    bob.post("/screenshare/start", json={"channel": channel})
    active = f"/screenshare/active?channel={channel}"
    assert len(alice_and_bob.get(active).get_json()) == 1
    bob.post(leave)
    assert alice_and_bob.get(active).get_json() == []
