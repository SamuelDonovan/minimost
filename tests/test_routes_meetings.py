"""Tests for meeting links: create, list, revoke, open and join."""

import re
import sqlite3
import threading
import time
from pathlib import Path

import pytest

import minimost.audit as audit_mod
import minimost.meetings as meetings_mod
import minimost.presence as presence_mod
import minimost.ratelimit as ratelimit_mod
from tests.conftest import _ensure_user

# ── helpers ───────────────────────────────────────────────────────────────────


def _client_for(app, username):
    """A client signed in as *username*, whose presence is fresh.

    Joining sweeps calls whose participants have gone quiet, and presence is
    half of how it decides, so everybody here has to look alive.
    """
    db = sqlite3.connect(presence_mod.PRESENCE_DB)
    db.execute(
        "INSERT OR REPLACE INTO presence (user, last_seen, state)"
        " VALUES (?, ?, 'active')",
        (username, int(time.time())),
    )
    db.commit()
    db.close()
    _ensure_user(username)
    client = app.test_client()
    with client.session_transaction() as sess:
        sess["user"] = username
    return client


def _create(client, title="Standup", **extra):
    resp = client.post("/meetings", json=dict(title=title, **extra))
    assert resp.status_code == 200
    return resp.get_json()


def _join(client, meeting):
    return client.post("/meet/{0}/join".format(meeting["token"]))


def _execute(sql, args=()):
    db = sqlite3.connect(presence_mod.PRESENCE_DB)
    rows = db.execute(sql, args).fetchall()
    db.commit()
    db.close()
    return rows


def _expire(meeting, ago=1):
    _execute(
        "UPDATE meetings SET expires_ts = ? WHERE id = ?",
        (time.time() - ago, meeting["id"]),
    )


def _settings(monkeypatch, **values):
    monkeypatch.setattr(ratelimit_mod, "_load_settings", lambda: values)


@pytest.fixture
def host(app):
    return _client_for(app, "alice")


@pytest.fixture
def guest(app):
    return _client_for(app, "bob")


# ── creating, listing, revoking ───────────────────────────────────────────────


def test_every_route_requires_login(client):
    assert client.post("/meetings", json={"title": "x"}).status_code == 302
    assert client.get("/meetings").status_code == 302
    assert client.post("/meetings/1/revoke").status_code == 302
    assert client.get("/meet/token").status_code == 302
    assert client.post("/meet/token/join").status_code == 302


def test_create_defaults_to_a_day(host):
    meeting = _create(host, "  Weekly \n sync ")
    assert meeting["title"] == "Weekly sync"
    assert len(meeting["token"]) >= 43
    assert meeting["expires_ts"] - meeting["created_ts"] == 24 * 3600


@pytest.mark.parametrize("hours", [1, 24, 168])
def test_create_accepts_each_offered_expiry(host, hours):
    meeting = _create(host, expires_in_hours=hours)
    assert meeting["expires_ts"] - meeting["created_ts"] == hours * 3600


@pytest.mark.parametrize(
    "body",
    [
        None,
        [],
        {},
        {"title": "   "},
        {"title": 7},
        {"title": "x" * 81},
        {"title": "x", "expires_in_hours": 2},
        {"title": "x", "expires_in_hours": True},
        {"title": "x", "expires_in_hours": "24"},
        {"title": "x", "expires_in_hours": None},
    ],
)
def test_create_rejects_bad_input(host, body):
    assert host.post("/meetings", json=body).status_code == 400


def test_create_is_rate_limited(app, host, monkeypatch):
    app.config["RATELIMIT_ENABLED"] = True
    _settings(monkeypatch, rate_limits={"create_meeting": [1, 60]})
    _create(host)
    resp = host.post("/meetings", json={"title": "again"})
    assert resp.status_code == 429
    assert "too quickly" in resp.get_json()["error"]
    assert resp.headers["Retry-After"]


def test_create_removes_only_long_expired_meetings(host):
    recent, old = _create(host), _create(host)
    _expire(recent, ago=3600)
    _expire(old, ago=30 * 24 * 3600)
    _create(host)
    ids = {row[0] for row in _execute("SELECT id FROM meetings")}
    assert recent["id"] in ids
    assert old["id"] not in ids


def test_list_shows_only_your_own_live_meetings(host, guest):
    first, second = _create(host, "first"), _create(host, "second")
    expired, revoked = _create(host, "expired"), _create(host, "revoked")
    _create(guest, "bob's")
    _expire(expired)
    host.post("/meetings/{0}/revoke".format(revoked["id"]))
    assert host.get("/meetings").get_json() == [second, first]


def test_only_the_creator_can_revoke(host, guest):
    meeting = _create(host)
    url = "/meetings/{0}/revoke".format(meeting["id"])
    assert guest.post(url).status_code == 403
    assert _join(guest, meeting).status_code == 200
    assert host.post(url).status_code == 200
    assert host.post(url).status_code == 200  # revoking twice is harmless
    assert host.post("/meetings/999/revoke").status_code == 404


def test_audit_log_names_meetings_by_id_and_never_by_token(host, guest):
    meeting = _create(host)
    host.post("/meetings/{0}/revoke".format(meeting["id"]))
    guest.get("/meet/" + meeting["token"])
    _join(guest, meeting)
    log = Path(audit_mod.AUDIT_LOG).read_text(encoding="utf-8")
    assert "event=meeting_create" in log
    assert "event=meeting_revoke" in log
    assert "meeting={0}".format(meeting["id"]) in log
    assert meeting["token"] not in log


# ── opening the link ──────────────────────────────────────────────────────────


def test_opening_a_link_prompts_and_changes_nothing(host, guest):
    meeting = _create(host, "Launch </script> review")
    resp = guest.get("/meet/" + meeting["token"])
    assert resp.status_code == 200
    page = resp.get_data(as_text=True)
    assert meeting["token"] in page
    assert "Launch </script> review" not in page  # escaped for the inline script
    assert _execute("SELECT * FROM calls") == []


def test_unusable_links_are_indistinguishable(host, guest):
    expired, revoked = _create(host), _create(host)
    _expire(expired)
    host.post("/meetings/{0}/revoke".format(revoked["id"]))
    tokens = ["no-such-token", expired["token"], revoked["token"]]
    pages = [guest.get("/meet/" + t) for t in tokens]
    joins = [guest.post("/meet/" + t + "/join") for t in tokens]
    assert {r.status_code for r in pages + joins} == {404}
    # The CSP nonce differs on every response, so it gives nothing away.
    nonce = re.compile(rb'nonce="[^"]+"')
    assert len({nonce.sub(b"", r.get_data()) for r in pages}) == 1
    assert len({r.get_data() for r in joins}) == 1
    assert _execute("SELECT * FROM calls") == []


# ── joining ───────────────────────────────────────────────────────────────────


def test_first_join_starts_an_active_call_that_rings_nobody(host, guest):
    meeting = _create(host)
    data = _join(host, meeting).get_json()
    assert data["channel"] == "meeting:{0}".format(meeting["id"])
    assert data["title"] == "Standup"
    assert data["participants"] == ["alice"]
    assert data["last_signal_id"] == 0
    assert host.get("/calls/{0}/state".format(data["call_id"])).get_json()["state"] == (
        "active"
    )
    assert guest.get("/calls/incoming").get_json() == []


def test_second_join_enters_the_same_call_and_can_signal(host, guest):
    meeting = _create(host)
    first = _join(host, meeting).get_json()
    second = _join(guest, meeting).get_json()
    assert second["call_id"] == first["call_id"]
    assert sorted(second["participants"]) == ["alice", "bob"]
    resp = guest.post(
        "/calls/{0}/signal".format(first["call_id"]),
        json={"to": "alice", "type": "offer", "payload": {"sdp": "v=0"}},
    )
    assert resp.status_code == 200


def test_link_outlives_the_call(host):
    meeting = _create(host)
    first = _join(host, meeting).get_json()["call_id"]
    host.post("/calls/{0}/end".format(first))
    second = _join(host, meeting)
    assert second.status_code == 200
    assert second.get_json()["call_id"] != first


def test_join_replaces_a_call_everyone_has_vanished_from(host, guest):
    meeting = _create(host)
    first = _join(host, meeting).get_json()["call_id"]
    _execute("UPDATE call_participants SET last_seen_ts = 1")
    assert _join(guest, meeting).get_json()["call_id"] != first


def test_simultaneous_joins_share_one_call(app, host):
    meeting = _create(host)
    clients = [_client_for(app, "user{0}".format(i)) for i in range(6)]
    barrier = threading.Barrier(len(clients))
    results = []

    def join(client):
        barrier.wait()
        results.append(_join(client, meeting))

    threads = [threading.Thread(target=join, args=(c,)) for c in clients]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert [r.status_code for r in results] == [200] * len(clients)
    assert len({r.get_json()["call_id"] for r in results}) == 1


def test_size_limit(app, host, guest, monkeypatch):
    _settings(monkeypatch, meeting_max_participants=2)
    meeting = _create(host)
    call_id = _join(host, meeting).get_json()["call_id"]
    _join(guest, meeting)
    carol = _client_for(app, "carol")
    assert _join(carol, meeting).status_code == 409
    # Somebody already inside does not count against themselves.
    assert _join(guest, meeting).status_code == 200
    # An invitation into the call is not a way round the limit...
    host.post("/calls/{0}/invite".format(call_id), json={"username": "carol"})
    _execute(
        "INSERT OR IGNORE INTO call_participants (call_id, username, state)"
        " VALUES (?, 'carol', 'pending')",
        (call_id,),
    )
    assert carol.post("/calls/{0}/accept".format(call_id)).status_code == 409
    # ...until somebody leaves.
    guest.post("/calls/{0}/end".format(call_id))
    assert carol.post("/calls/{0}/accept".format(call_id)).status_code == 200


@pytest.mark.parametrize("closing", ["revoke", "expire"])
def test_closed_meeting_keeps_its_callers_but_admits_nobody(host, guest, closing):
    meeting = _create(host)
    call_id = _join(host, meeting).get_json()["call_id"]
    _join(guest, meeting)
    if closing == "revoke":
        host.post("/meetings/{0}/revoke".format(meeting["id"]))
    else:
        _expire(meeting)

    state = guest.get("/calls/{0}/state".format(call_id)).get_json()
    assert state["state"] == "active"
    assert {p["state"] for p in state["participants"]} == {"accepted"}

    guest.post("/calls/{0}/end".format(call_id))
    assert _join(guest, meeting).status_code == 404
    # Their old participant row must not be a way back in either.
    assert guest.post("/calls/{0}/accept".format(call_id)).status_code == 404


def test_knowing_the_call_id_is_not_an_invitation(host, guest):
    call_id = _join(host, _create(host)).get_json()["call_id"]
    assert guest.post("/calls/{0}/accept".format(call_id)).status_code == 403


def test_invited_user_is_told_which_meeting_is_ringing(host, guest):
    call_id = _join(host, _create(host)).get_json()["call_id"]
    _execute(
        "INSERT INTO call_participants (call_id, username, state, invited_ts)"
        " VALUES (?, 'bob', 'pending', ?)",
        (call_id, time.time()),
    )
    assert guest.get("/calls/incoming").get_json()[0]["title"] == "Standup"
    assert guest.post("/calls/{0}/accept".format(call_id)).status_code == 200


# ── settings ──────────────────────────────────────────────────────────────────


def test_meetings_can_be_turned_off(host, monkeypatch):
    meeting = _create(host)
    _settings(monkeypatch, meetings_enabled=False)
    assert host.post("/meetings", json={"title": "x"}).status_code == 404
    assert host.get("/meetings").get_json() == []
    assert host.get("/meet/" + meeting["token"]).status_code == 404
    assert _join(host, meeting).status_code == 404
    assert 'id="new-meeting-btn"' not in host.get("/").get_data(as_text=True)


@pytest.mark.parametrize("value", [None, 0, 1, True, "20", 3.5])
def test_invalid_size_limit_falls_back_to_the_default(monkeypatch, value):
    _settings(monkeypatch, meeting_max_participants=value)
    assert meetings_mod.max_participants() == meetings_mod.DEFAULT_MAX_PARTICIPANTS


def test_deleting_an_account_deletes_its_meetings(alice_and_bob):
    _create(alice_and_bob)
    resp = alice_and_bob.post(
        "/delete_account", json={"type": "soft", "password": "Password1!"}
    )
    assert resp.status_code == 200
    assert _execute("SELECT * FROM meetings") == []
