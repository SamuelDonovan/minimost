"""Tests for quiet notices, profile changes, ringing again and the lockout."""

import io
import sqlite3
import time

import pytest

import minimost.auth as auth_mod
import minimost.chat as chat_mod
import minimost.presence as presence_mod


@pytest.fixture
def bob(app, alice_and_bob):
    client = app.test_client()
    with client.session_transaction() as sess:
        sess["user"] = "bob"
    return client


def _private(client, *members):
    return client.post(
        "/private_channels/create", json={"name": "team", "members": list(members)}
    ).get_json()


# ── Notices ───────────────────────────────────────────────────────────────────


def test_a_rename_does_not_count_as_unread(alice_and_bob, bob):
    made = _private(alice_and_bob, "bob")
    alice_and_bob.post(f"/private_channels/{made['id']}/rename", json={"name": "new"})
    (listed,) = bob.get("/private_channels").get_json()
    assert (listed["name"], listed["unread"]) == ("new", 0)


def test_being_added_shows_until_the_channel_is_opened(alice_and_bob, bob):
    made = _private(alice_and_bob)
    alice_and_bob.post(
        f"/private_channels/{made['id']}/add_member", json={"username": "bob"}
    )
    assert bob.get("/private_channels").get_json()[0]["unread"] == 1
    bob.post(f"/mark_read/{made['channel']}")
    assert bob.get("/private_channels").get_json()[0]["unread"] == 0


@pytest.mark.parametrize("quiet, unread", [(True, 0), (False, 1)])
def test_only_a_notice_that_is_not_quiet_is_unread(alice_and_bob, bob, quiet, unread):
    chat_mod.post_notice("dm:alice:bob", "something", quiet=quiet)
    chat_mod.post_notice("general", "something", quiet=quiet)
    assert bob.get("/unread_count").get_json()["count"] == unread
    assert bob.get("/dms").get_json()[0]["unread"] == unread
    assert bob.get("/channel_unreads").get_json()["general"] == unread


# ── Profiles ──────────────────────────────────────────────────────────────────


def test_profiles_change_with_colour_photo_and_bio(app, alice):
    def current():
        with app.test_request_context():
            return chat_mod.profiles().get("alice")

    alice.post("/settings", json={"name_color": "#112233", "bio": "one"})
    first = current()
    assert first["color"] == "#112233"
    assert first["avatar"] is None

    alice.post("/settings", json={"name_color": "#112233", "bio": "two"})
    assert current()["bio"] != first["bio"]

    alice.post("/avatar", data={"avatar": (io.BytesIO(b"\xff\xd8\xff one"), "a.jpg")})
    photo = current()["avatar"]
    alice.post("/avatar", data={"avatar": (io.BytesIO(b"\xff\xd8\xff two"), "a.jpg")})
    assert photo
    assert current()["avatar"] not in (None, photo)


# ── Ringing again ─────────────────────────────────────────────────────────────


def test_somebody_who_missed_an_invitation_can_be_rung_again(alice_and_bob, bob):
    from tests.conftest import _ensure_user

    _ensure_user("carol")
    call = alice_and_bob.post(
        "/calls/initiate", json={"channel": "dm:alice:bob"}
    ).get_json()["call_id"]
    bob.post(f"/calls/{call}/accept")
    invite = f"/calls/{call}/invite"
    alice_and_bob.post(invite, json={"username": "carol"})

    def invited():
        db = sqlite3.connect(presence_mod.PRESENCE_DB)
        ts = db.execute(
            "SELECT invited_ts FROM call_participants WHERE username = 'carol'"
        ).fetchone()[0]
        db.close()
        return ts

    def ringing():
        people = alice_and_bob.get(f"/calls/{call}/state").get_json()["participants"]
        return next(p["ringing"] for p in people if p["username"] == "carol")

    first = invited()
    alice_and_bob.post(invite, json={"username": "carol"})
    assert invited() == first  # still ringing, so nothing to do
    assert ringing()

    db = sqlite3.connect(presence_mod.PRESENCE_DB)
    db.execute(
        "UPDATE call_participants SET invited_ts = invited_ts - 60"
        " WHERE username = 'carol'"
    )
    db.commit()
    db.close()
    assert not ringing()
    alice_and_bob.post(invite, json={"username": "carol"})
    assert time.time() - invited() < 10
    assert ringing()


# ── Search ────────────────────────────────────────────────────────────────────


def test_attachments_are_found_by_name(alice_and_bob, bob):
    made = _private(alice_and_bob)
    alice_and_bob.post(
        f"/send/{made['channel']}",
        data={"text": "", "files": (io.BytesIO(b"x"), "Quarterly_report.txt")},
        content_type="multipart/form-data",
    )
    (found,) = alice_and_bob.get("/search_messages?q=report+quarterly").get_json()
    assert found["filename"].endswith("_Quarterly_report.txt")
    assert bob.get("/search_messages?q=report").get_json() == []


@pytest.mark.parametrize("query", ["%25", "_", "%22"])
def test_wildcards_and_a_lone_quote_match_nothing(alice, query):
    alice.post("/send/general", data={"text": "plain words"})
    assert alice.get(f"/search_messages?q={query}").get_json() == []


# ── Lockout ───────────────────────────────────────────────────────────────────


def test_every_attempt_is_counted_before_its_password_is_checked(alice, isolated_dbs):
    db = sqlite3.connect(auth_mod.AUTH_DB)
    now = time.time()
    # Five at once: none has been answered yet, and the sixth is refused.
    counted = [auth_mod._count_attempt(db, "alice", 5, 60, now) for _ in range(6)]
    assert counted == [True] * 5 + [False]
    later = auth_mod._count_attempt(db, "alice", 5, 60, now + 61)
    left = db.execute("SELECT failed_attempts, lockout_until FROM users").fetchone()
    db.close()
    assert later
    assert left == (1, None)
