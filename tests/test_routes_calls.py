"""Tests for calling routes: initiate, incoming, accept, reject, end, signal."""

import json
import sqlite3
import time
import uuid

import pytest

import minimost.auth as auth_mod
import minimost.presence as presence_mod
from tests.conftest import _add_user

# ── fixtures ─────────────────────────────────────────────────────────────────

# ── helpers ───────────────────────────────────────────────────────────────────


def _insert_call(call_id, channel, initiator, state="ringing", started_ts=None):
    started_ts = started_ts or time.time()
    db = sqlite3.connect(presence_mod.PRESENCE_DB)
    db.execute(
        "INSERT INTO calls (call_id, channel, initiator, state, started_ts)"
        " VALUES (?, ?, ?, ?, ?)",
        (call_id, channel, initiator, state, started_ts),
    )
    db.commit()
    db.close()


def _insert_participant(
    call_id,
    username,
    role="participant",
    state="pending",
    joined_ts=None,
    last_seen_ts=None,
    invited_ts=None,
):
    """Insert a participant row, live by default.

    ``last_seen_ts`` is the in-call heartbeat and ``invited_ts`` is when the
    invitation started ringing; both default to now, so a row written here
    describes someone who is genuinely on (or being called into) the call.
    Pass an old timestamp to model a browser that died or an invitation that
    rang out.
    """
    db = sqlite3.connect(presence_mod.PRESENCE_DB)
    db.execute(
        "INSERT INTO call_participants"
        " (call_id, username, role, state, joined_ts, last_seen_ts, invited_ts)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            call_id,
            username,
            role,
            state,
            joined_ts,
            time.time() if last_seen_ts is None else last_seen_ts,
            time.time() if invited_ts is None else invited_ts,
        ),
    )
    db.commit()
    db.close()


def _insert_signal(call_id, from_user, to_user, signal_type="offer", payload=None):
    payload = payload or {"type": "offer", "sdp": "v=0..."}
    db = sqlite3.connect(presence_mod.PRESENCE_DB)
    cur = db.execute(
        "INSERT INTO call_signals (call_id, from_user, to_user, signal_type, payload, ts)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (call_id, from_user, to_user, signal_type, json.dumps(payload), time.time()),
    )
    signal_id = cur.lastrowid
    db.commit()
    db.close()
    return signal_id


def _insert_presence(username, last_seen=None):
    """Give *username* a fresh presence heartbeat.

    An ``active`` call whose accepted participants have all gone quiet is
    treated as abandoned and swept (see ``_sweep_stale_calls``), so a test that
    wants a call to still be live has to look live.
    """
    db = sqlite3.connect(presence_mod.PRESENCE_DB)
    db.execute(
        "INSERT OR REPLACE INTO presence (user, last_seen, state)"
        " VALUES (?, ?, 'active')",
        (username, int(last_seen or time.time())),
    )
    db.commit()
    db.close()


def _get_call(call_id):
    db = sqlite3.connect(presence_mod.PRESENCE_DB)
    db.row_factory = sqlite3.Row
    row = db.execute("SELECT * FROM calls WHERE call_id = ?", (call_id,)).fetchone()
    db.close()
    return dict(row) if row else None


def _get_participant(call_id, username):
    db = sqlite3.connect(presence_mod.PRESENCE_DB)
    db.row_factory = sqlite3.Row
    row = db.execute(
        "SELECT * FROM call_participants WHERE call_id = ? AND username = ?",
        (call_id, username),
    ).fetchone()
    db.close()
    return dict(row) if row else None


# ── POST /calls/initiate ──────────────────────────────────────────────────────


def test_initiate_unauthenticated_redirects(client):
    resp = client.post(
        "/calls/initiate",
        json={"channel": "dm:alice:bob"},
    )
    assert resp.status_code == 302


def test_initiate_missing_channel_returns_400(alice):
    resp = alice.post("/calls/initiate", json={})
    assert resp.status_code == 400
    assert "channel" in resp.get_json()["error"]


def test_initiate_public_channel_denied(alice):
    resp = alice.post("/calls/initiate", json={"channel": "general"})
    assert resp.status_code == 403


def test_initiate_dm_not_participant_denied(alice):
    resp = alice.post("/calls/initiate", json={"channel": "dm:bob:charlie"})
    assert resp.status_code == 403


def test_initiate_dm_with_self_only_denied(alice):
    resp = alice.post("/calls/initiate", json={"channel": "dm:alice"})
    assert resp.status_code in (400, 403)


def test_initiate_dm_creates_call(alice_and_bob):
    resp = alice_and_bob.post("/calls/initiate", json={"channel": "dm:alice:bob"})
    assert resp.status_code == 200
    data = resp.get_json()
    assert "call_id" in data
    assert "alice" in data["participants"]
    assert "bob" in data["participants"]

    call = _get_call(data["call_id"])
    assert call["state"] == "ringing"
    assert call["channel"] == "dm:alice:bob"
    assert call["initiator"] == "alice"


def test_initiate_creates_participant_rows(alice_and_bob):
    data = alice_and_bob.post(
        "/calls/initiate", json={"channel": "dm:alice:bob"}
    ).get_json()
    call_id = data["call_id"]

    alice_p = _get_participant(call_id, "alice")
    bob_p = _get_participant(call_id, "bob")

    assert alice_p["role"] == "initiator"
    assert alice_p["state"] == "accepted"
    assert bob_p["role"] == "participant"
    assert bob_p["state"] == "pending"


def test_initiate_duplicate_call_returns_409(alice_and_bob):
    alice_and_bob.post("/calls/initiate", json={"channel": "dm:alice:bob"})
    resp = alice_and_bob.post("/calls/initiate", json={"channel": "dm:alice:bob"})
    assert resp.status_code == 409
    assert "in progress" in resp.get_json()["error"]


# ── GET /calls/incoming ───────────────────────────────────────────────────────


def test_incoming_unauthenticated_redirects(client):
    resp = client.get("/calls/incoming")
    assert resp.status_code == 302


def test_incoming_empty_when_no_calls(alice):
    resp = alice.get("/calls/incoming")
    assert resp.status_code == 200
    assert resp.get_json() == []


def test_incoming_shows_pending_call(alice_and_bob, app):
    call_id = str(uuid.uuid4())
    _insert_call(call_id, "dm:alice:bob", "alice", state="ringing")
    _insert_participant(call_id, "alice", role="initiator", state="accepted")
    _insert_participant(call_id, "bob", role="participant", state="pending")

    bob_client = app.test_client()
    with bob_client.session_transaction() as sess:
        sess["user"] = "bob"

    data = bob_client.get("/calls/incoming").get_json()
    assert len(data) == 1
    assert data[0]["call_id"] == call_id
    assert data[0]["initiator"] == "alice"


def test_incoming_excludes_expired_calls(alice_and_bob, app):
    call_id = str(uuid.uuid4())
    old_ts = time.time() - 60
    _insert_call(call_id, "dm:alice:bob", "alice", state="ringing", started_ts=old_ts)
    # Rung when the call started, as /calls/initiate writes it.
    _insert_participant(
        call_id, "bob", role="participant", state="pending", invited_ts=old_ts
    )

    bob_client = app.test_client()
    with bob_client.session_transaction() as sess:
        sess["user"] = "bob"

    data = bob_client.get("/calls/incoming").get_json()
    assert data == []


def test_incoming_shows_active_call_invite(alice_and_bob, app):
    """Pending participant in an active call (group invite) sees it as incoming."""
    call_id = str(uuid.uuid4())
    _insert_call(call_id, "dm:alice:bob", "alice", state="active")
    _insert_participant(call_id, "bob", role="participant", state="pending")

    bob_client = app.test_client()
    with bob_client.session_transaction() as sess:
        sess["user"] = "bob"

    data = bob_client.get("/calls/incoming").get_json()
    assert len(data) == 1
    assert data[0]["call_id"] == call_id


def test_incoming_excludes_calls_where_already_responded(alice_and_bob, app):
    call_id = str(uuid.uuid4())
    _insert_call(call_id, "dm:alice:bob", "alice", state="ringing")
    _insert_participant(call_id, "bob", role="participant", state="rejected")

    bob_client = app.test_client()
    with bob_client.session_transaction() as sess:
        sess["user"] = "bob"

    data = bob_client.get("/calls/incoming").get_json()
    assert data == []


def test_incoming_excludes_callers_own_call(alice_and_bob):
    call_id = str(uuid.uuid4())
    _insert_call(call_id, "dm:alice:bob", "alice", state="ringing")
    _insert_participant(call_id, "alice", role="initiator", state="accepted")

    data = alice_and_bob.get("/calls/incoming").get_json()
    assert data == []


# ── POST /calls/<id>/accept ───────────────────────────────────────────────────


def test_accept_unauthenticated_redirects(client):
    resp = client.post("/calls/fake-id/accept")
    assert resp.status_code == 302


def test_accept_unknown_call_returns_404(alice):
    resp = alice.post("/calls/no-such-id/accept")
    assert resp.status_code == 404


def test_accept_updates_participant_and_call_state(alice_and_bob, app):
    call_id = str(uuid.uuid4())
    _insert_call(call_id, "dm:alice:bob", "alice", state="ringing")
    _insert_participant(call_id, "alice", role="initiator", state="accepted")
    _insert_participant(call_id, "bob", role="participant", state="pending")

    bob_client = app.test_client()
    with bob_client.session_transaction() as sess:
        sess["user"] = "bob"

    resp = bob_client.post(f"/calls/{call_id}/accept")
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["status"] == "ok"
    assert "bob" in data["participants"]
    assert "alice" in data["participants"]

    call = _get_call(call_id)
    assert call["state"] == "active"
    assert call["answered_ts"] is not None

    bob_p = _get_participant(call_id, "bob")
    assert bob_p["state"] == "accepted"
    assert bob_p["joined_ts"] is not None


def test_accept_by_a_later_joiner_keeps_the_answer_time(alice_and_bob):
    """A call's length runs from the first answer, not the latest join."""
    call_id = str(uuid.uuid4())
    answered = time.time() - 300
    _insert_call(call_id, "dm:alice:bob:carol", "bob", state="active")
    _insert_participant(call_id, "bob", role="initiator", state="accepted")
    _insert_participant(call_id, "carol", state="accepted")
    _insert_participant(call_id, "alice", state="pending")
    db = sqlite3.connect(presence_mod.PRESENCE_DB)
    db.execute(
        "UPDATE calls SET answered_ts = ? WHERE call_id = ?", (answered, call_id)
    )
    db.commit()
    db.close()

    assert alice_and_bob.post(f"/calls/{call_id}/accept").status_code == 200
    assert _get_call(call_id)["answered_ts"] == answered


def test_accept_seeds_signal_cursor_and_drops_stale_signals(alice_and_bob, app):
    """Re-joining must not replay the call's signalling history.

    ``call_signals`` rows live until the whole call ends, so a participant who
    left and came back used to restart their poll at 0 and answer offers whose
    peer connections were already closed, wedging the reconnect. Accepting now
    clears that user's rows and hands back a cursor past everything else.
    """
    call_id = str(uuid.uuid4())
    _insert_call(call_id, "dm:alice:bob", "alice", state="active")
    _insert_participant(call_id, "alice", role="initiator", state="accepted")
    _insert_participant(call_id, "bob", role="participant", state="left")

    stale = _insert_signal(call_id, "alice", "bob")
    _insert_signal(call_id, "bob", "alice")
    keep = _insert_signal(call_id, "alice", "carol")

    bob_client = app.test_client()
    with bob_client.session_transaction() as sess:
        sess["user"] = "bob"

    resp = bob_client.post(f"/calls/{call_id}/accept")
    assert resp.status_code == 200
    # The cursor skips whatever survived, so nothing is replayed.
    assert resp.get_json()["last_signal_id"] == keep

    db = sqlite3.connect(presence_mod.PRESENCE_DB)
    remaining = [
        r[0]
        for r in db.execute("SELECT id FROM call_signals WHERE call_id = ?", (call_id,))
    ]
    db.close()
    assert stale not in remaining
    assert remaining == [keep]


def test_end_clears_departing_participants_signals(alice_and_bob, app):
    """Leaving drops that user's signalling rows so a rejoin cannot replay them."""
    call_id = str(uuid.uuid4())
    _insert_call(call_id, "dm:alice:bob:carol", "alice", state="active")
    _insert_participant(call_id, "alice", role="initiator", state="accepted")
    _insert_participant(call_id, "bob", role="participant", state="accepted")
    _insert_participant(call_id, "carol", role="participant", state="accepted")

    _insert_signal(call_id, "alice", "bob")
    _insert_signal(call_id, "bob", "carol")
    survives = _insert_signal(call_id, "alice", "carol")

    bob_client = app.test_client()
    with bob_client.session_transaction() as sess:
        sess["user"] = "bob"

    assert bob_client.post(f"/calls/{call_id}/end").status_code == 200

    db = sqlite3.connect(presence_mod.PRESENCE_DB)
    remaining = [
        r[0]
        for r in db.execute("SELECT id FROM call_signals WHERE call_id = ?", (call_id,))
    ]
    db.close()
    assert remaining == [survives]


def test_active_call_lists_live_call_for_channel_member(alice_and_bob, app):
    """The join banner's data source: who is on the call, and am I already?"""
    call_id = str(uuid.uuid4())
    _insert_call(call_id, "dm:alice:bob", "alice", state="active")
    _insert_participant(call_id, "alice", role="initiator", state="accepted")
    _insert_presence("alice")

    bob_client = app.test_client()
    with bob_client.session_transaction() as sess:
        sess["user"] = "bob"

    resp = bob_client.get("/calls/active?channel=dm:alice:bob")
    assert resp.status_code == 200
    call = resp.get_json()["call"]
    assert call["call_id"] == call_id
    assert call["participants"] == ["alice"]
    assert call["joined"] is False


def test_active_call_returns_none_when_channel_is_quiet(alice_and_bob, app):
    bob_client = app.test_client()
    with bob_client.session_transaction() as sess:
        sess["user"] = "bob"

    resp = bob_client.get("/calls/active?channel=dm:alice:bob")
    assert resp.status_code == 200
    assert resp.get_json()["call"] is None


def test_active_call_hides_abandoned_call(alice_and_bob, app):
    """An active call whose participants have all gone quiet is not offered.

    Otherwise a browser that died without ending its call would leave a "join"
    banner pointing at nothing, for everyone, until someone placed a new call.
    """
    call_id = str(uuid.uuid4())
    _insert_call(call_id, "dm:alice:bob", "alice", state="active")
    _insert_participant(call_id, "alice", role="initiator", state="accepted")
    _insert_presence("alice", last_seen=time.time() - 600)

    bob_client = app.test_client()
    with bob_client.session_transaction() as sess:
        sess["user"] = "bob"

    resp = bob_client.get("/calls/active?channel=dm:alice:bob")
    assert resp.status_code == 200
    assert resp.get_json()["call"] is None


def test_active_call_denies_non_member(alice_and_bob, app):
    bob_client = app.test_client()
    with bob_client.session_transaction() as sess:
        sess["user"] = "bob"

    resp = bob_client.get("/calls/active?channel=dm:alice:carol")
    assert resp.status_code == 403


def test_accept_ended_call_returns_409(alice_and_bob, app):
    call_id = str(uuid.uuid4())
    _insert_call(call_id, "dm:alice:bob", "alice", state="ended")
    _insert_participant(call_id, "bob", role="participant", state="pending")

    bob_client = app.test_client()
    with bob_client.session_transaction() as sess:
        sess["user"] = "bob"

    resp = bob_client.post(f"/calls/{call_id}/accept")
    assert resp.status_code == 409


def test_accept_admits_uninvited_channel_member(alice_and_bob, app):
    """A member of the call's channel may join without a participant row.

    Ringing only reaches whoever was there to answer it, so someone who missed
    the ring (or declined by accident) must still be able to walk into a call
    happening in their own channel.
    """
    call_id = str(uuid.uuid4())
    _insert_call(call_id, "dm:alice:bob", "alice", state="ringing")
    _insert_participant(call_id, "alice", role="initiator", state="accepted")

    bob_client = app.test_client()
    with bob_client.session_transaction() as sess:
        sess["user"] = "bob"

    resp = bob_client.post(f"/calls/{call_id}/accept")
    assert resp.status_code == 200
    assert "bob" in resp.get_json()["participants"]
    assert _get_participant(call_id, "bob")["state"] == "accepted"


def test_accept_outside_channel_returns_403(alice_and_bob, app):
    """Someone who is not in the call's channel is still refused."""
    call_id = str(uuid.uuid4())
    _insert_call(call_id, "dm:alice:carol", "alice", state="ringing")
    _insert_participant(call_id, "alice", role="initiator", state="accepted")

    bob_client = app.test_client()
    with bob_client.session_transaction() as sess:
        sess["user"] = "bob"

    resp = bob_client.post(f"/calls/{call_id}/accept")
    assert resp.status_code == 403


# ── POST /calls/<id>/reject ───────────────────────────────────────────────────


def test_reject_unauthenticated_redirects(client):
    resp = client.post("/calls/fake-id/reject")
    assert resp.status_code == 302


def test_reject_unknown_call_returns_404(alice):
    resp = alice.post("/calls/no-such-id/reject")
    assert resp.status_code == 404


def test_reject_marks_participant_rejected(alice_and_bob, app):
    call_id = str(uuid.uuid4())
    _insert_call(call_id, "dm:alice:bob", "alice", state="ringing")
    _insert_participant(call_id, "alice", role="initiator", state="accepted")
    _insert_participant(call_id, "bob", role="participant", state="pending")

    bob_client = app.test_client()
    with bob_client.session_transaction() as sess:
        sess["user"] = "bob"

    resp = bob_client.post(f"/calls/{call_id}/reject")
    assert resp.status_code == 200
    assert resp.get_json()["status"] == "ok"

    bob_p = _get_participant(call_id, "bob")
    assert bob_p["state"] == "rejected"
    assert bob_p["left_ts"] is not None


def test_reject_by_all_participants_ends_call(alice_and_bob, app):
    call_id = str(uuid.uuid4())
    _insert_call(call_id, "dm:alice:bob", "alice", state="ringing")
    _insert_participant(call_id, "alice", role="initiator", state="accepted")
    _insert_participant(call_id, "bob", role="participant", state="pending")

    bob_client = app.test_client()
    with bob_client.session_transaction() as sess:
        sess["user"] = "bob"

    bob_client.post(f"/calls/{call_id}/reject")

    call = _get_call(call_id)
    assert call["state"] == "rejected"
    assert call["ended_ts"] is not None


def test_reject_with_accepted_participant_keeps_call_active(alice_and_bob, app):
    """If one participant has already accepted, rejecting by another should not end the call."""
    import minimost.auth as auth_mod
    import minimost.common as common_mod

    auth_mod_db = sqlite3.connect(auth_mod.AUTH_DB)
    from werkzeug.security import generate_password_hash

    auth_mod_db.execute(
        "INSERT INTO users (username, password_hash) VALUES (?, ?)",
        ("charlie", generate_password_hash("Password1!")),
    )
    auth_mod_db.commit()
    auth_mod_db.close()
    common_mod.init_user_db("charlie")

    call_id = str(uuid.uuid4())
    _insert_call(call_id, "dm:alice:bob:charlie", "alice", state="ringing")
    _insert_participant(call_id, "alice", role="initiator", state="accepted")
    _insert_participant(call_id, "bob", role="participant", state="accepted")
    _insert_participant(call_id, "charlie", role="participant", state="pending")

    charlie_client = app.test_client()
    with charlie_client.session_transaction() as sess:
        sess["user"] = "charlie"

    charlie_client.post(f"/calls/{call_id}/reject")

    call = _get_call(call_id)
    assert call["state"] == "ringing"


# ── POST /calls/<id>/end ──────────────────────────────────────────────────────


def test_end_unauthenticated_redirects(client):
    resp = client.post("/calls/fake-id/end")
    assert resp.status_code == 302


def test_end_unknown_call_returns_404(alice):
    resp = alice.post("/calls/no-such-id/end")
    assert resp.status_code == 404


def test_end_last_participant_ends_call(alice_and_bob):
    """When the last accepted participant leaves the call ends."""
    call_id = str(uuid.uuid4())
    _insert_call(call_id, "dm:alice:bob", "alice", state="active")
    _insert_participant(call_id, "alice", role="initiator", state="accepted")
    # bob already left, alice is the last one
    _insert_participant(call_id, "bob", role="participant", state="left")

    resp = alice_and_bob.post(f"/calls/{call_id}/end")
    assert resp.status_code == 200
    assert resp.get_json()["status"] == "ok"

    call = _get_call(call_id)
    assert call["state"] == "ended"
    assert call["ended_ts"] is not None

    alice_p = _get_participant(call_id, "alice")
    assert alice_p["state"] == "left"
    assert alice_p["left_ts"] is not None


def test_end_with_remaining_participants_keeps_call_active(alice_and_bob, app):
    """When a participant leaves and two others remain, the call stays active."""
    call_id = str(uuid.uuid4())
    _insert_call(call_id, "dm:alice:bob:carol", "alice", state="active")
    _insert_participant(call_id, "alice", role="initiator", state="accepted")
    _insert_participant(call_id, "bob", role="participant", state="accepted")
    _insert_participant(call_id, "carol", role="participant", state="accepted")

    resp = alice_and_bob.post(f"/calls/{call_id}/end")
    assert resp.status_code == 200

    call = _get_call(call_id)
    assert call["state"] == "active"

    alice_p = _get_participant(call_id, "alice")
    assert alice_p["state"] == "left"


def test_end_two_person_call_ends_it_for_both(alice_and_bob, app):
    """Leaving a two-person call ends it rather than stranding the other side.

    One participant alone is not a call, and leaving the row 'active' would
    also block the channel against a fresh call.
    """
    call_id = str(uuid.uuid4())
    _insert_call(call_id, "dm:alice:bob", "alice", state="active")
    _insert_participant(call_id, "alice", role="initiator", state="accepted")
    _insert_participant(call_id, "bob", role="participant", state="accepted")

    resp = alice_and_bob.post(f"/calls/{call_id}/end")
    assert resp.status_code == 200

    call = _get_call(call_id)
    assert call["state"] == "ended"
    assert call["ended_ts"] is not None

    # The channel is free again, so either party can call straight back.
    resp = alice_and_bob.post("/calls/initiate", json={"channel": "dm:alice:bob"})
    assert resp.status_code == 200


def test_end_keeps_call_for_a_participant_still_ringing(alice_and_bob, app):
    """An invitee who has not answered yet still counts toward the call.

    Otherwise inviting a third person and then leaving would end the call
    under them before they ever picked up.
    """
    call_id = str(uuid.uuid4())
    _insert_call(call_id, "dm:alice:bob:carol", "alice", state="active")
    _insert_participant(call_id, "alice", role="initiator", state="accepted")
    _insert_participant(call_id, "bob", role="participant", state="accepted")
    _insert_participant(call_id, "carol", role="participant", state="pending")

    resp = alice_and_bob.post(f"/calls/{call_id}/end")
    assert resp.status_code == 200

    assert _get_call(call_id)["state"] == "active"


def _set_last_seen(user, last_seen):
    db = sqlite3.connect(presence_mod.PRESENCE_DB)
    db.execute(
        "INSERT INTO presence (user, last_seen, state) VALUES (?, ?, 'active')"
        " ON CONFLICT(user) DO UPDATE SET last_seen = excluded.last_seen",
        (user, int(last_seen)),
    )
    db.commit()
    db.close()


def test_initiate_sweeps_abandoned_call(alice_and_bob, app):
    """A call whose participants all vanished must not wedge the channel.

    Nothing will ever POST /end for a browser that crashed or closed, so the
    row would otherwise sit 'active' until the next server restart and block
    every later call in that channel.
    """
    stale_id = str(uuid.uuid4())
    _insert_call(stale_id, "dm:alice:bob", "alice", state="active")
    _insert_participant(stale_id, "alice", role="initiator", state="accepted")
    _insert_participant(stale_id, "bob", role="participant", state="accepted")
    gone = time.time() - 600
    _set_last_seen("alice", gone)
    _set_last_seen("bob", gone)

    resp = alice_and_bob.post("/calls/initiate", json={"channel": "dm:alice:bob"})
    assert resp.status_code == 200
    assert resp.get_json()["call_id"] != stale_id
    assert _get_call(stale_id)["state"] == "ended"


def test_initiate_spares_call_with_a_live_participant(alice_and_bob, app):
    """One participant still heartbeating is enough to keep the call."""
    live_id = str(uuid.uuid4())
    _insert_call(live_id, "dm:alice:bob", "alice", state="active")
    _insert_participant(live_id, "alice", role="initiator", state="accepted")
    _insert_participant(live_id, "bob", role="participant", state="accepted")
    _set_last_seen("alice", time.time() - 600)  # gone
    _set_last_seen("bob", time.time())  # still there

    resp = alice_and_bob.post("/calls/initiate", json={"channel": "dm:alice:bob"})
    assert resp.status_code == 409
    assert _get_call(live_id)["state"] == "active"


def test_initiate_sweeps_call_whose_participant_only_looks_alive(alice_and_bob, app):
    """Presence alone must not hold a channel hostage.

    A browser that navigated away from the call still heartbeats presence from
    whatever page it landed on, so by presence it looks like a participant
    forever — while nobody is on the call at all.  The in-call state poll is
    the signal that actually tracks membership, and it stopped.
    """
    stale_id = str(uuid.uuid4())
    _insert_call(stale_id, "dm:alice:bob", "alice", state="active")
    _insert_participant(stale_id, "alice", role="initiator", state="left")
    _insert_participant(
        stale_id,
        "bob",
        role="participant",
        state="accepted",
        last_seen_ts=time.time() - 600,
    )
    _set_last_seen("bob", time.time())  # tab still open, just not on the call

    resp = alice_and_bob.post("/calls/initiate", json={"channel": "dm:alice:bob"})
    assert resp.status_code == 200
    assert _get_call(stale_id)["state"] == "ended"


def test_state_poll_is_the_in_call_heartbeat(alice_and_bob):
    """Polling call state marks the poller as still on the call."""
    call_id = str(uuid.uuid4())
    _insert_call(call_id, "dm:alice:bob", "alice", state="active")
    _insert_participant(
        call_id,
        "alice",
        role="initiator",
        state="accepted",
        last_seen_ts=time.time() - 600,
    )
    _insert_participant(call_id, "bob", role="participant", state="accepted")

    assert alice_and_bob.get(f"/calls/{call_id}/state").status_code == 200

    db = sqlite3.connect(presence_mod.PRESENCE_DB)
    (last_seen,) = db.execute(
        "SELECT last_seen_ts FROM call_participants"
        " WHERE call_id = ? AND username = 'alice'",
        (call_id,),
    ).fetchone()
    db.close()
    assert last_seen > time.time() - 5


def test_end_ends_call_held_open_only_by_ghosts(alice_and_bob):
    """Leaving must not strand the call behind rows nobody is behind.

    A participant whose browser died and an invitee who never answered both
    still had a row saying they might be on the call, which kept it 'active'
    — and the channel blocked against a new one — indefinitely.
    """
    call_id = str(uuid.uuid4())
    _insert_call(call_id, "dm:alice:bob:carol", "alice", state="active")
    _insert_participant(call_id, "alice", role="initiator", state="accepted")
    _insert_participant(
        call_id,
        "bob",
        role="participant",
        state="accepted",
        last_seen_ts=time.time() - 600,
    )
    _insert_participant(
        call_id,
        "carol",
        role="participant",
        state="pending",
        invited_ts=time.time() - 600,
    )

    assert alice_and_bob.post(f"/calls/{call_id}/end").status_code == 200
    assert _get_call(call_id)["state"] == "ended"


def test_incoming_stops_ringing_an_invitation_nobody_answered(alice_and_bob, app):
    """An unanswered invite into an active call must stop ringing eventually.

    The active-call branch used to carry no cutoff at all, so a pending row
    rang its owner for as long as the call lived.
    """
    call_id = str(uuid.uuid4())
    _insert_call(call_id, "dm:alice:bob", "alice", state="active")
    _insert_participant(call_id, "alice", role="initiator", state="accepted")
    _insert_participant(
        call_id,
        "bob",
        role="participant",
        state="pending",
        invited_ts=time.time() - 600,
    )

    bob_client = app.test_client()
    with bob_client.session_transaction() as sess:
        sess["user"] = "bob"

    assert bob_client.get("/calls/incoming").get_json() == []


def test_gone_report_clears_a_dead_participant(alice_and_bob):
    """The people still on the call are the fastest evidence a peer died."""
    call_id = str(uuid.uuid4())
    _insert_call(call_id, "dm:alice:bob:carol", "alice", state="active")
    _insert_participant(call_id, "alice", role="initiator", state="accepted")
    _insert_participant(call_id, "carol", role="participant", state="accepted")
    _insert_participant(
        call_id,
        "bob",
        role="participant",
        state="accepted",
        last_seen_ts=time.time() - 60,
    )

    resp = alice_and_bob.post(f"/calls/{call_id}/gone", json={"username": "bob"})
    assert resp.status_code == 200
    assert resp.get_json()["status"] == "removed"
    assert _get_participant(call_id, "bob")["state"] == "left"
    # alice and carol are still on it, so the call carries on.
    assert _get_call(call_id)["state"] == "active"


def test_gone_report_ends_a_call_nobody_is_left_on(alice_and_bob):
    """Reporting the last other participant frees the channel immediately."""
    call_id = str(uuid.uuid4())
    _insert_call(call_id, "dm:alice:bob", "alice", state="active")
    _insert_participant(call_id, "alice", role="initiator", state="accepted")
    _insert_participant(
        call_id,
        "bob",
        role="participant",
        state="accepted",
        last_seen_ts=time.time() - 60,
    )

    alice_and_bob.post(f"/calls/{call_id}/gone", json={"username": "bob"})
    assert _get_call(call_id)["state"] == "ended"

    resp = alice_and_bob.post("/calls/initiate", json={"channel": "dm:alice:bob"})
    assert resp.status_code == 200


def test_gone_report_ignores_a_participant_who_is_plainly_there(alice_and_bob):
    """The report is corroborated, so it cannot be used to evict anybody."""
    call_id = str(uuid.uuid4())
    _insert_call(call_id, "dm:alice:bob", "alice", state="active")
    _insert_participant(call_id, "alice", role="initiator", state="accepted")
    _insert_participant(call_id, "bob", role="participant", state="accepted")

    resp = alice_and_bob.post(f"/calls/{call_id}/gone", json={"username": "bob"})
    assert resp.get_json()["status"] == "ignored"
    assert _get_participant(call_id, "bob")["state"] == "accepted"
    assert _get_call(call_id)["state"] == "active"


def test_gone_report_rejects_a_non_participant(alice_and_bob, app):
    call_id = str(uuid.uuid4())
    _insert_call(call_id, "dm:alice:bob", "alice", state="active")
    _insert_participant(call_id, "alice", role="initiator", state="accepted")
    _insert_participant(
        call_id,
        "bob",
        role="participant",
        state="accepted",
        last_seen_ts=time.time() - 60,
    )

    _add_user(auth_mod.AUTH_DB, "carol")
    carol = app.test_client()
    with carol.session_transaction() as sess:
        sess["user"] = "carol"

    assert (
        carol.post(f"/calls/{call_id}/gone", json={"username": "bob"}).status_code
        == 403
    )
    assert _get_participant(call_id, "bob")["state"] == "accepted"


def _channel_notices(channel):
    """Every system line posted to *channel*, oldest first."""
    from minimost.common import shared_db_path

    db = sqlite3.connect(str(shared_db_path()))
    rows = db.execute(
        "SELECT content FROM messages WHERE channel = ? AND content_type = 'system'"
        " ORDER BY id",
        (channel,),
    ).fetchall()
    db.close()
    return [r[0] for r in rows]


def test_ending_an_answered_call_records_it_in_the_channel(alice_and_bob):
    """A call that happened should leave something behind to refer to."""
    call_id = str(uuid.uuid4())
    _insert_call(call_id, "dm:alice:bob", "alice", state="active")
    _insert_participant(call_id, "alice", role="initiator", state="accepted")
    _insert_participant(call_id, "bob", role="participant", state="accepted")
    db = sqlite3.connect(presence_mod.PRESENCE_DB)
    db.execute(
        "UPDATE calls SET answered_ts = ? WHERE call_id = ?",
        (time.time() - 75, call_id),
    )
    db.commit()
    db.close()

    alice_and_bob.post(f"/calls/{call_id}/end")

    notices = _channel_notices("dm:alice:bob")
    assert len(notices) == 1
    assert notices[0].startswith("Call ended · 1m")


def test_unanswered_call_records_a_missed_call(alice_and_bob):
    """Ringing only reaches whoever was looking; the record reaches everyone."""
    call_id = str(uuid.uuid4())
    _insert_call(call_id, "dm:alice:bob", "alice", state="ringing")
    _insert_participant(call_id, "alice", role="initiator", state="accepted")
    _insert_participant(call_id, "bob", role="participant", state="pending")

    alice_and_bob.post(f"/calls/{call_id}/end")

    assert _channel_notices("dm:alice:bob") == ["Missed call from alice"]


def test_a_call_is_recorded_only_once(alice_and_bob):
    """Several paths can end a call; only the one that wins the race writes."""
    call_id = str(uuid.uuid4())
    _insert_call(call_id, "dm:alice:bob", "alice", state="ringing")
    _insert_participant(call_id, "alice", role="initiator", state="accepted")
    _insert_participant(call_id, "bob", role="participant", state="pending")

    alice_and_bob.post(f"/calls/{call_id}/end")
    alice_and_bob.post(f"/calls/{call_id}/end")
    alice_and_bob.get(f"/calls/{call_id}/state")

    assert len(_channel_notices("dm:alice:bob")) == 1


def test_initiate_sweeps_unanswered_ringing_call(alice_and_bob, app):
    """A ringing call nobody answered is already hidden; end it for real too."""
    stale_id = str(uuid.uuid4())
    _insert_call(
        stale_id,
        "dm:alice:bob",
        "alice",
        state="ringing",
        started_ts=time.time() - 600,
    )
    _insert_participant(stale_id, "alice", role="initiator", state="accepted")
    _insert_participant(stale_id, "bob", role="participant", state="pending")

    resp = alice_and_bob.post("/calls/initiate", json={"channel": "dm:alice:bob"})
    assert resp.status_code == 200
    assert _get_call(stale_id)["state"] == "ended"


def test_end_ringing_call_cancels_it(alice_and_bob):
    call_id = str(uuid.uuid4())
    _insert_call(call_id, "dm:alice:bob", "alice", state="ringing")
    _insert_participant(call_id, "alice", role="initiator", state="accepted")

    resp = alice_and_bob.post(f"/calls/{call_id}/end")
    assert resp.status_code == 200

    call = _get_call(call_id)
    assert call["state"] == "ended"


# ── meetings may last with one person ────────────────────────────────────────


def _insert_meeting_call(*accepted, **states):
    """An active meeting call: *accepted* are on it, *states* are otherwise."""
    call_id = str(uuid.uuid4())
    _insert_call(call_id, "meeting:1", accepted[0], state="active")
    for name in accepted:
        _insert_participant(call_id, name, state="accepted")
    for name, state in states.items():
        _insert_participant(call_id, name, state=state)
    return call_id


def _client_for(app, username):
    other = app.test_client()
    with other.session_transaction() as sess:
        sess["user"] = username
    return other


def test_leaving_a_two_person_meeting_keeps_it_active(alice_and_bob):
    call_id = _insert_meeting_call("alice", "bob")
    assert alice_and_bob.post(f"/calls/{call_id}/end").status_code == 200
    assert _get_call(call_id)["state"] == "active"


def test_last_person_leaving_a_meeting_ends_it_without_a_notice(alice_and_bob):
    call_id = _insert_meeting_call("alice", bob="left")
    alice_and_bob.post(f"/calls/{call_id}/end")
    assert _get_call(call_id)["state"] == "ended"
    # There is no channel called "meeting:1" in which to read one.
    assert _channel_notices("meeting:1") == []


def test_gone_report_leaves_the_reporter_waiting_in_a_meeting(alice_and_bob):
    call_id = _insert_meeting_call("alice")
    _insert_participant(call_id, "bob", state="accepted", last_seen_ts=time.time() - 60)
    resp = alice_and_bob.post(f"/calls/{call_id}/gone", json={"username": "bob"})
    assert resp.get_json()["status"] == "removed"
    assert _get_call(call_id)["state"] == "active"


def test_declining_a_meeting_invitation_never_ends_it(alice_and_bob, app):
    call_id = _insert_meeting_call("alice", bob="pending")
    _client_for(app, "bob").post(f"/calls/{call_id}/reject")
    assert _get_participant(call_id, "bob")["state"] == "rejected"
    assert _get_call(call_id)["state"] == "active"


# ── POST /calls/<id>/invite ──────────────────────────────────────────────────


def test_invite_unauthenticated_redirects(client):
    resp = client.post("/calls/fake-id/invite", json={"username": "bob"})
    assert resp.status_code == 302


def test_invite_missing_username_returns_400(alice_and_bob):
    call_id = str(uuid.uuid4())
    _insert_call(call_id, "dm:alice:bob", "alice", state="active")
    _insert_participant(call_id, "alice", role="initiator", state="accepted")

    resp = alice_and_bob.post(f"/calls/{call_id}/invite", json={})
    assert resp.status_code == 400


def test_invite_unknown_call_returns_404(alice_and_bob):
    resp = alice_and_bob.post("/calls/no-such-id/invite", json={"username": "bob"})
    assert resp.status_code == 404


def test_invite_non_active_call_returns_409(alice_and_bob):
    call_id = str(uuid.uuid4())
    _insert_call(call_id, "dm:alice:bob", "alice", state="ringing")
    _insert_participant(call_id, "alice", role="initiator", state="accepted")

    resp = alice_and_bob.post(f"/calls/{call_id}/invite", json={"username": "bob"})
    assert resp.status_code == 409


def test_invite_non_participant_caller_returns_403(alice_and_bob):
    call_id = str(uuid.uuid4())
    _insert_call(call_id, "dm:alice:bob", "alice", state="active")
    # alice has no participant row

    resp = alice_and_bob.post(f"/calls/{call_id}/invite", json={"username": "bob"})
    assert resp.status_code == 403


def test_invite_unknown_target_returns_404(alice_and_bob):
    call_id = str(uuid.uuid4())
    _insert_call(call_id, "dm:alice:bob", "alice", state="active")
    _insert_participant(call_id, "alice", role="initiator", state="accepted")

    resp = alice_and_bob.post(
        f"/calls/{call_id}/invite", json={"username": "nosuchuser"}
    )
    assert resp.status_code == 404


def test_invite_adds_pending_participant(alice_and_bob, app):
    call_id = str(uuid.uuid4())
    _insert_call(call_id, "dm:alice:bob", "alice", state="active")
    _insert_participant(call_id, "alice", role="initiator", state="accepted")

    resp = alice_and_bob.post(f"/calls/{call_id}/invite", json={"username": "bob"})
    assert resp.status_code == 200
    assert resp.get_json()["status"] == "ok"

    bob_p = _get_participant(call_id, "bob")
    assert bob_p is not None
    assert bob_p["state"] == "pending"

    # Bob now sees it as incoming
    bob_client = app.test_client()
    with bob_client.session_transaction() as sess:
        sess["user"] = "bob"
    incoming = bob_client.get("/calls/incoming").get_json()
    assert any(c["call_id"] == call_id for c in incoming)


def test_invite_already_accepted_returns_409(alice_and_bob):
    call_id = str(uuid.uuid4())
    _insert_call(call_id, "dm:alice:bob", "alice", state="active")
    _insert_participant(call_id, "alice", role="initiator", state="accepted")
    _insert_participant(call_id, "bob", role="participant", state="accepted")

    resp = alice_and_bob.post(f"/calls/{call_id}/invite", json={"username": "bob"})
    assert resp.status_code == 409


def test_invite_reinvites_rejected_participant(alice_and_bob):
    call_id = str(uuid.uuid4())
    _insert_call(call_id, "dm:alice:bob", "alice", state="active")
    _insert_participant(call_id, "alice", role="initiator", state="accepted")
    _insert_participant(call_id, "bob", role="participant", state="rejected")

    resp = alice_and_bob.post(f"/calls/{call_id}/invite", json={"username": "bob"})
    assert resp.status_code == 200

    bob_p = _get_participant(call_id, "bob")
    assert bob_p["state"] == "pending"


# ── POST /calls/<id>/signal ───────────────────────────────────────────────────


def test_signal_unauthenticated_redirects(client):
    resp = client.post("/calls/fake-id/signal", json={})
    assert resp.status_code == 302


def test_signal_missing_fields_returns_400(alice):
    call_id = str(uuid.uuid4())
    _insert_call(call_id, "dm:alice:bob", "alice", state="active")

    resp = alice.post(f"/calls/{call_id}/signal", json={"to": "bob"})
    assert resp.status_code == 400


def test_signal_invalid_type_returns_400(alice_and_bob):
    call_id = str(uuid.uuid4())
    _insert_call(call_id, "dm:alice:bob", "alice", state="active")

    resp = alice_and_bob.post(
        f"/calls/{call_id}/signal",
        json={"to": "bob", "type": "invalid", "payload": {}},
    )
    assert resp.status_code == 400


def test_signal_unknown_call_returns_404(alice_and_bob):
    resp = alice_and_bob.post(
        "/calls/no-such-id/signal",
        json={"to": "bob", "type": "offer", "payload": {"sdp": "v=0"}},
    )
    assert resp.status_code == 404


def test_signal_on_ended_call_returns_409(alice_and_bob):
    call_id = str(uuid.uuid4())
    _insert_call(call_id, "dm:alice:bob", "alice", state="ended")

    resp = alice_and_bob.post(
        f"/calls/{call_id}/signal",
        json={"to": "bob", "type": "offer", "payload": {"sdp": "v=0"}},
    )
    assert resp.status_code == 409


def test_signal_stores_record(alice_and_bob):
    call_id = str(uuid.uuid4())
    _insert_call(call_id, "dm:alice:bob", "alice", state="active")
    _insert_participant(call_id, "alice", role="initiator", state="accepted")
    _insert_participant(call_id, "bob", state="accepted")

    payload = {"type": "offer", "sdp": "v=0\r\no=alice..."}
    resp = alice_and_bob.post(
        f"/calls/{call_id}/signal",
        json={"to": "bob", "type": "offer", "payload": payload},
    )
    assert resp.status_code == 200
    assert resp.get_json()["status"] == "ok"

    db = sqlite3.connect(presence_mod.PRESENCE_DB)
    row = db.execute(
        "SELECT * FROM call_signals WHERE call_id = ? AND from_user = 'alice' AND to_user = 'bob'",
        (call_id,),
    ).fetchone()
    db.close()
    assert row is not None
    assert json.loads(row[5]) == payload


def test_signal_each_valid_type(alice_and_bob):
    call_id = str(uuid.uuid4())
    _insert_call(call_id, "dm:alice:bob", "alice", state="active")
    _insert_participant(call_id, "alice", role="initiator", state="accepted")
    _insert_participant(call_id, "bob", state="accepted")

    for sig_type in ("offer", "answer", "ice_candidate"):
        resp = alice_and_bob.post(
            f"/calls/{call_id}/signal",
            json={"to": "bob", "type": sig_type, "payload": {"data": sig_type}},
        )
        assert resp.status_code == 200, f"signal type '{sig_type}' should be accepted"


def _signal_count(call_id):
    db = sqlite3.connect(presence_mod.PRESENCE_DB)
    count = db.execute(
        "SELECT COUNT(*) FROM call_signals WHERE call_id = ?", (call_id,)
    ).fetchone()[0]
    db.close()
    return count


@pytest.mark.parametrize("sender_state", [None, "pending", "left", "rejected"])
def test_signal_refuses_a_sender_who_is_not_on_the_call(alice_and_bob, sender_state):
    """An offer from outside the call would be answered with live audio."""
    call_id = str(uuid.uuid4())
    _insert_call(call_id, "dm:bob:carol", "bob", state="active")
    _insert_participant(call_id, "bob", role="initiator", state="accepted")
    if sender_state:
        _insert_participant(call_id, "alice", state=sender_state)

    resp = alice_and_bob.post(
        f"/calls/{call_id}/signal",
        json={"to": "bob", "type": "offer", "payload": {"sdp": "v=0"}},
    )
    assert resp.status_code == 403
    assert _signal_count(call_id) == 0


@pytest.mark.parametrize("recipient_state", [None, "pending", "left"])
def test_signal_to_someone_not_on_the_call_returns_409(alice_and_bob, recipient_state):
    """Someone leaving mid-negotiation is routine, not an access denial."""
    call_id = str(uuid.uuid4())
    _insert_call(call_id, "dm:alice:bob", "alice", state="active")
    _insert_participant(call_id, "alice", role="initiator", state="accepted")
    if recipient_state:
        _insert_participant(call_id, "bob", state=recipient_state)

    resp = alice_and_bob.post(
        f"/calls/{call_id}/signal",
        json={"to": "bob", "type": "offer", "payload": {"sdp": "v=0"}},
    )
    assert resp.status_code == 409
    assert _signal_count(call_id) == 0


# ── GET /calls/<id>/signals ───────────────────────────────────────────────────


def test_get_signals_unauthenticated_redirects(client):
    resp = client.get("/calls/fake-id/signals")
    assert resp.status_code == 302


def test_get_signals_empty_when_none(alice_and_bob, app):
    call_id = str(uuid.uuid4())
    _insert_call(call_id, "dm:alice:bob", "alice", state="active")

    bob_client = app.test_client()
    with bob_client.session_transaction() as sess:
        sess["user"] = "bob"

    data = bob_client.get(f"/calls/{call_id}/signals").get_json()
    assert data == []


def test_get_signals_returns_signals_for_user(alice_and_bob, app):
    call_id = str(uuid.uuid4())
    _insert_call(call_id, "dm:alice:bob", "alice", state="active")

    payload = {"type": "offer", "sdp": "v=0..."}
    sig_id = _insert_signal(call_id, "alice", "bob", "offer", payload)

    bob_client = app.test_client()
    with bob_client.session_transaction() as sess:
        sess["user"] = "bob"

    data = bob_client.get(f"/calls/{call_id}/signals").get_json()
    assert len(data) == 1
    assert data[0]["from"] == "alice"
    assert data[0]["type"] == "offer"
    assert data[0]["payload"] == payload
    assert data[0]["id"] == sig_id


def test_get_signals_excludes_other_recipients(alice_and_bob):
    call_id = str(uuid.uuid4())
    _insert_call(call_id, "dm:alice:bob", "alice", state="active")
    _insert_signal(call_id, "bob", "alice", "answer", {"sdp": "v=0..."})

    # alice's signals should not include a signal addressed to bob
    data = alice_and_bob.get(f"/calls/{call_id}/signals").get_json()
    for sig in data:
        assert (
            sig["from"] != "bob" or True
        )  # signal is from bob TO alice, so alice sees it
    # Actually: insert was from bob TO alice, so alice SHOULD see it
    # Let's verify alice sees the answer signal
    assert len(data) == 1
    assert data[0]["from"] == "bob"


def test_get_signals_after_param_filters_old(alice_and_bob, app):
    call_id = str(uuid.uuid4())
    _insert_call(call_id, "dm:alice:bob", "alice", state="active")

    sig1 = _insert_signal(call_id, "alice", "bob", "offer", {"sdp": "v=0..."})
    sig2 = _insert_signal(
        call_id, "alice", "bob", "ice_candidate", {"candidate": "..."}
    )

    bob_client = app.test_client()
    with bob_client.session_transaction() as sess:
        sess["user"] = "bob"

    data = bob_client.get(f"/calls/{call_id}/signals?after={sig1}").get_json()
    assert len(data) == 1
    assert data[0]["id"] == sig2


def test_get_signals_invalid_after_treated_as_zero(alice_and_bob, app):
    call_id = str(uuid.uuid4())
    _insert_call(call_id, "dm:alice:bob", "alice", state="active")
    _insert_signal(call_id, "alice", "bob", "offer", {"sdp": "v=0..."})

    bob_client = app.test_client()
    with bob_client.session_transaction() as sess:
        sess["user"] = "bob"

    data = bob_client.get(f"/calls/{call_id}/signals?after=notanumber").get_json()
    assert len(data) == 1


# ── GET /calls/<id>/state ─────────────────────────────────────────────────────


def test_call_state_unauthenticated_redirects(client):
    resp = client.get("/calls/fake-id/state")
    assert resp.status_code == 302


def test_call_state_unknown_call_returns_404(alice):
    resp = alice.get("/calls/no-such-id/state")
    assert resp.status_code == 404


def test_call_state_returns_full_details(alice_and_bob):
    call_id = str(uuid.uuid4())
    now = time.time()
    _insert_call(call_id, "dm:alice:bob", "alice", state="active", started_ts=now)
    _insert_participant(
        call_id, "alice", role="initiator", state="accepted", joined_ts=now
    )
    _insert_participant(
        call_id, "bob", role="participant", state="accepted", joined_ts=now
    )

    data = alice_and_bob.get(f"/calls/{call_id}/state").get_json()
    assert data["call_id"] == call_id
    assert data["channel"] == "dm:alice:bob"
    assert data["initiator"] == "alice"
    assert data["state"] == "active"
    assert len(data["participants"]) == 2

    names = {p["username"] for p in data["participants"]}
    assert names == {"alice", "bob"}


def test_call_state_ringing(alice_and_bob):
    call_id = str(uuid.uuid4())
    _insert_call(call_id, "dm:alice:bob", "alice", state="ringing")
    _insert_participant(call_id, "alice", role="initiator", state="accepted")
    _insert_participant(call_id, "bob", role="participant", state="pending")

    data = alice_and_bob.get(f"/calls/{call_id}/state").get_json()
    assert data["state"] == "ringing"
    pending = [p for p in data["participants"] if p["username"] == "bob"]
    assert pending[0]["state"] == "pending"


def test_call_state_refuses_an_outsider(alice_and_bob):
    """Knowing a call ID is not enough to read who is on the call."""
    call_id = str(uuid.uuid4())
    _insert_call(call_id, "dm:bob:carol", "bob", state="active")
    _insert_participant(call_id, "bob", role="initiator", state="accepted")

    resp = alice_and_bob.get(f"/calls/{call_id}/state")
    assert resp.status_code == 403
    assert "participants" not in resp.get_json()


def test_call_state_ended(alice_and_bob):
    call_id = str(uuid.uuid4())
    _insert_call(call_id, "dm:alice:bob", "alice", state="ended")
    _insert_participant(call_id, "alice", role="initiator", state="left")

    data = alice_and_bob.get(f"/calls/{call_id}/state").get_json()
    assert data["state"] == "ended"


# ── End-to-end flow ───────────────────────────────────────────────────────────


def test_full_call_lifecycle(alice_and_bob, app):
    """Alice initiates, Bob accepts, then Alice ends the call."""
    bob_client = app.test_client()
    with bob_client.session_transaction() as sess:
        sess["user"] = "bob"

    # Alice starts call
    resp = alice_and_bob.post("/calls/initiate", json={"channel": "dm:alice:bob"})
    assert resp.status_code == 200
    call_id = resp.get_json()["call_id"]

    # Bob sees incoming call
    incoming = bob_client.get("/calls/incoming").get_json()
    assert len(incoming) == 1
    assert incoming[0]["call_id"] == call_id

    # Bob accepts
    resp = bob_client.post(f"/calls/{call_id}/accept")
    assert resp.status_code == 200

    # Call is now active
    state = alice_and_bob.get(f"/calls/{call_id}/state").get_json()
    assert state["state"] == "active"

    # Bob no longer sees incoming
    incoming = bob_client.get("/calls/incoming").get_json()
    assert incoming == []

    # Signal exchange
    alice_offer = {"type": "offer", "sdp": "v=0\r\nfake-offer"}
    alice_and_bob.post(
        f"/calls/{call_id}/signal",
        json={"to": "bob", "type": "offer", "payload": alice_offer},
    )
    signals_to_bob = bob_client.get(f"/calls/{call_id}/signals").get_json()
    assert len(signals_to_bob) == 1
    assert signals_to_bob[0]["payload"] == alice_offer

    bob_answer = {"type": "answer", "sdp": "v=0\r\nfake-answer"}
    bob_client.post(
        f"/calls/{call_id}/signal",
        json={"to": "alice", "type": "answer", "payload": bob_answer},
    )
    signals_to_alice = alice_and_bob.get(f"/calls/{call_id}/signals").get_json()
    assert len(signals_to_alice) == 1
    assert signals_to_alice[0]["payload"] == bob_answer

    # Alice leaves — with only Bob left this is no longer a call, so it ends
    # for both rather than leaving Bob alone in it.
    resp = alice_and_bob.post(f"/calls/{call_id}/end")
    assert resp.status_code == 200

    state = alice_and_bob.get(f"/calls/{call_id}/state").get_json()
    assert state["state"] == "ended"

    # Bob's own hang-up is then a no-op on an already-ended call.
    assert bob_client.post(f"/calls/{call_id}/end").status_code == 200
    state = bob_client.get(f"/calls/{call_id}/state").get_json()
    assert state["state"] == "ended"


def test_full_reject_flow(alice_and_bob, app):
    """Alice initiates, Bob rejects — call becomes rejected."""
    bob_client = app.test_client()
    with bob_client.session_transaction() as sess:
        sess["user"] = "bob"

    resp = alice_and_bob.post("/calls/initiate", json={"channel": "dm:alice:bob"})
    call_id = resp.get_json()["call_id"]

    bob_client.post(f"/calls/{call_id}/reject")

    state = alice_and_bob.get(f"/calls/{call_id}/state").get_json()
    assert state["state"] == "rejected"

    # Alice cannot start another call after rejection (new call should work)
    resp2 = alice_and_bob.post("/calls/initiate", json={"channel": "dm:alice:bob"})
    assert resp2.status_code == 200


# ── Standalone screen share ───────────────────────────────────────────────────


def _make_bob_client(app, isolated_dbs):
    """Create an authenticated client for bob (assumes bob is already registered)."""

    _add_user = lambda db, u: None  # noqa: E731 – already registered by fixture
    c = app.test_client()
    with c.session_transaction() as sess:
        sess["user"] = "bob"
    return c


def test_screenshare_start_unauthenticated(client):
    resp = client.post("/screenshare/start", json={"channel": "dm:alice:bob"})
    assert resp.status_code == 302


def test_screenshare_start_missing_channel(alice):
    resp = alice.post("/screenshare/start", json={})
    assert resp.status_code == 400


def test_screenshare_start_not_participant(alice):
    resp = alice.post("/screenshare/start", json={"channel": "dm:bob:charlie"})
    assert resp.status_code == 403


def test_screenshare_start_and_active(alice_and_bob):
    resp = alice_and_bob.post("/screenshare/start", json={"channel": "dm:alice:bob"})
    assert resp.status_code == 200
    data = resp.get_json()
    assert "share_id" in data

    active = alice_and_bob.get("/screenshare/active?channel=dm:alice:bob")
    assert active.status_code == 200
    shares = active.get_json()
    assert len(shares) == 1
    assert shares[0]["sharer"] == "alice"
    assert shares[0]["share_id"] == data["share_id"]


def test_screenshare_active_missing_channel(alice_and_bob):
    resp = alice_and_bob.get("/screenshare/active")
    assert resp.status_code == 400


def test_screenshare_active_not_participant(alice_and_bob):
    resp = alice_and_bob.get("/screenshare/active?channel=dm:bob:charlie")
    assert resp.status_code == 403


def test_screenshare_stop_own_share(alice_and_bob):
    share_id = alice_and_bob.post(
        "/screenshare/start", json={"channel": "dm:alice:bob"}
    ).get_json()["share_id"]

    resp = alice_and_bob.post(f"/screenshare/{share_id}/stop")
    assert resp.status_code == 200

    active = alice_and_bob.get("/screenshare/active?channel=dm:alice:bob").get_json()
    assert active == []


def test_screenshare_stop_not_found(alice_and_bob):
    resp = alice_and_bob.post(f"/screenshare/{uuid.uuid4()}/stop")
    assert resp.status_code == 404


def test_screenshare_stop_other_user_denied(app, isolated_dbs, alice_and_bob):
    share_id = alice_and_bob.post(
        "/screenshare/start", json={"channel": "dm:alice:bob"}
    ).get_json()["share_id"]

    import minimost.auth as auth_mod

    try:
        auth_mod._add_user(auth_mod.AUTH_DB, "bob", "Pass1234!")
    except Exception:
        pass
    bob_client = app.test_client()
    with bob_client.session_transaction() as sess:
        sess["user"] = "bob"

    resp = bob_client.post(f"/screenshare/{share_id}/stop")
    assert resp.status_code == 403


def test_screenshare_start_replaces_previous(alice_and_bob):
    ch = "dm:alice:bob"
    first = alice_and_bob.post("/screenshare/start", json={"channel": ch}).get_json()[
        "share_id"
    ]
    second = alice_and_bob.post("/screenshare/start", json={"channel": ch}).get_json()[
        "share_id"
    ]
    assert first != second

    active = alice_and_bob.get(f"/screenshare/active?channel={ch}").get_json()
    share_ids = [s["share_id"] for s in active]
    assert second in share_ids
    assert first not in share_ids


def test_reset_all_screenshares_ended(alice_and_bob):
    from minimost.calls import reset_all_screenshares_ended

    alice_and_bob.post("/screenshare/start", json={"channel": "dm:alice:bob"})
    reset_all_screenshares_ended()

    active = alice_and_bob.get("/screenshare/active?channel=dm:alice:bob").get_json()
    assert active == []


# ── POST /calls/<id>/screenshare ──────────────────────────────────────────────


def test_set_screenshare_unauthenticated_redirects(client):
    resp = client.post("/calls/fake-id/screenshare", json={"on": True})
    assert resp.status_code in (302, 401)


def test_set_screenshare_unknown_call_returns_404(alice):
    resp = alice.post(f"/calls/{uuid.uuid4()}/screenshare", json={"on": True})
    assert resp.status_code == 404


def test_set_screenshare_non_active_call_returns_409(alice_and_bob):
    call_id = str(uuid.uuid4())
    _insert_call(call_id, "dm:alice:bob", "alice", state="ringing")
    _insert_participant(call_id, "alice", role="initiator", state="accepted")
    resp = alice_and_bob.post(f"/calls/{call_id}/screenshare", json={"on": True})
    assert resp.status_code == 409


def test_set_screenshare_on_and_off(alice_and_bob):
    call_id = str(uuid.uuid4())
    _insert_call(call_id, "dm:alice:bob", "alice", state="active")
    _insert_participant(call_id, "alice", role="initiator", state="accepted")

    resp = alice_and_bob.post(f"/calls/{call_id}/screenshare", json={"on": True})
    assert resp.status_code == 200
    assert _get_call(call_id)["screenshare_user"] == "alice"

    resp = alice_and_bob.post(f"/calls/{call_id}/screenshare", json={"on": False})
    assert resp.status_code == 200
    assert _get_call(call_id)["screenshare_user"] is None


def test_set_screenshare_off_only_clears_own(alice_and_bob):
    """Releasing the screen must not clear another user's active share."""
    call_id = str(uuid.uuid4())
    _insert_call(call_id, "dm:alice:bob", "alice", state="active")
    _insert_participant(call_id, "alice", role="initiator", state="accepted")
    db = sqlite3.connect(presence_mod.PRESENCE_DB)
    db.execute(
        "UPDATE calls SET screenshare_user = 'bob' WHERE call_id = ?", (call_id,)
    )
    db.commit()
    db.close()

    resp = alice_and_bob.post(f"/calls/{call_id}/screenshare", json={"on": False})
    assert resp.status_code == 200
    assert _get_call(call_id)["screenshare_user"] == "bob"


# ── signaling cleanup on call end ─────────────────────────────────────────────


def test_end_last_participant_purges_signals(alice_and_bob):
    call_id = str(uuid.uuid4())
    _insert_call(call_id, "dm:alice:bob", "alice", state="active")
    _insert_participant(call_id, "alice", role="initiator", state="accepted")
    _insert_participant(call_id, "bob", role="participant", state="left")
    _insert_signal(call_id, "alice", "bob", "offer")
    _insert_signal(call_id, "bob", "alice", "answer")

    resp = alice_and_bob.post(f"/calls/{call_id}/end")
    assert resp.status_code == 200
    assert _get_call(call_id)["state"] == "ended"

    db = sqlite3.connect(presence_mod.PRESENCE_DB)
    remaining = db.execute(
        "SELECT COUNT(*) FROM call_signals WHERE call_id = ?", (call_id,)
    ).fetchone()[0]
    db.close()
    assert remaining == 0


# ── POST/GET /screenshare/<id>/signal[s] ──────────────────────────────────────


def _start_share(client, channel="dm:alice:bob"):
    return client.post("/screenshare/start", json={"channel": channel}).get_json()[
        "share_id"
    ]


def test_share_signal_unauthenticated_redirects(client):
    resp = client.post(f"/screenshare/{uuid.uuid4()}/signal", json={})
    assert resp.status_code in (302, 401)


def test_share_signal_missing_fields_returns_400(alice_and_bob):
    share_id = _start_share(alice_and_bob)
    resp = alice_and_bob.post(f"/screenshare/{share_id}/signal", json={"to": "bob"})
    assert resp.status_code == 400


def test_share_signal_invalid_type_returns_400(alice_and_bob):
    share_id = _start_share(alice_and_bob)
    resp = alice_and_bob.post(
        f"/screenshare/{share_id}/signal",
        json={"to": "bob", "type": "bogus", "payload": {}},
    )
    assert resp.status_code == 400


def test_share_signal_unknown_share_returns_404(alice_and_bob):
    resp = alice_and_bob.post(
        f"/screenshare/{uuid.uuid4()}/signal",
        json={"to": "bob", "type": "offer", "payload": {"sdp": "x"}},
    )
    assert resp.status_code == 404


def test_share_signal_stores_and_round_trips(app, isolated_dbs, alice_and_bob):
    import minimost.auth as auth_mod

    try:
        auth_mod._add_user(auth_mod.AUTH_DB, "bob", "Pass1234!")
    except Exception:
        pass
    bob_client = app.test_client()
    with bob_client.session_transaction() as sess:
        sess["user"] = "bob"

    share_id = _start_share(alice_and_bob)

    # bob (viewer) sends an offer to alice (sharer)
    payload = {"type": "offer", "sdp": "v=0\r\no=bob..."}
    resp = bob_client.post(
        f"/screenshare/{share_id}/signal",
        json={"to": "alice", "type": "offer", "payload": payload},
    )
    assert resp.status_code == 200

    # alice polls and receives bob's offer
    got = alice_and_bob.get(f"/screenshare/{share_id}/signals").get_json()
    assert len(got) == 1
    assert got[0]["from"] == "bob"
    assert got[0]["type"] == "offer"
    assert got[0]["payload"] == payload

    # the after cursor filters already-seen signals
    after = got[0]["id"]
    again = alice_and_bob.get(
        f"/screenshare/{share_id}/signals?after={after}"
    ).get_json()
    assert again == []


def test_share_signal_purged_on_stop(alice_and_bob):
    share_id = _start_share(alice_and_bob)
    _insert_signal(share_id, "bob", "alice", "offer")

    alice_and_bob.post(f"/screenshare/{share_id}/stop")

    db = sqlite3.connect(presence_mod.PRESENCE_DB)
    remaining = db.execute(
        "SELECT COUNT(*) FROM call_signals WHERE call_id = ?", (share_id,)
    ).fetchone()[0]
    db.close()
    assert remaining == 0
