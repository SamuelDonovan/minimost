"""Tests for voice rooms, automatic links and the welcome checklist."""

import json
import sqlite3
import time

import pytest

import minimost.chat as chat_mod
import minimost.presence as presence_mod
import minimost.ratelimit as ratelimit_mod
from tests.conftest import _ensure_user


@pytest.fixture
def settings(monkeypatch):
    """The settings the server sees, for a test to change."""
    values = {"voice_rooms": ["Lounge", "Pairing"]}
    monkeypatch.setattr(ratelimit_mod, "_load_settings", lambda: values)
    return values


@pytest.fixture
def people(app, settings):
    """Return a function that signs *username* in, with fresh presence."""

    def sign_in(username):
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

    return sign_in


def _join(client, name="Lounge"):
    return client.post("/rooms/join", json={"name": name})


def _present(client):
    return {r["name"]: r["participants"] for r in client.get("/rooms").get_json()}


def test_rooms_need_a_login(client):
    assert client.get("/rooms").status_code == 302
    assert _join(client).status_code == 302


def test_people_come_and_go(people):
    alice, bob = people("alice"), people("bob")
    first = _join(alice).get_json()
    assert first["channel"] == "room:Lounge"
    assert _present(bob) == {"Lounge": ["alice"], "Pairing": []}

    second = _join(bob).get_json()
    assert second["call_id"] == first["call_id"]
    assert _present(alice)["Lounge"] == ["alice", "bob"]

    for client in (alice, bob):
        client.post("/calls/{0}/end".format(first["call_id"]))
    assert _present(alice) == {"Lounge": [], "Pairing": []}


def test_joining_rings_nobody(people):
    alice, bob = people("alice"), people("bob")
    _join(alice)
    assert not bob.get("/calls/incoming").get_json()


@pytest.mark.parametrize("body", [{"name": "Attic"}, {}, None])
def test_unknown_rooms_are_not_found(people, body):
    assert people("alice").post("/rooms/join", json=body).status_code == 404


def test_a_body_that_is_not_an_object_is_a_bad_request(people):
    assert people("alice").post("/rooms/join", json=[]).status_code == 400


def test_a_full_room_admits_nobody_else(people, settings):
    settings["meeting_max_participants"] = 2
    for name in ("alice", "bob"):
        assert _join(people(name)).status_code == 200
    assert _join(people("carol")).status_code == 409


@pytest.mark.parametrize(
    "value, expected",
    [
        ([], []),
        ("Lounge", ["Lounge"]),
        ([" A ", "A", "", 3, "x" * 41], ["A"]),
    ],
)
def test_the_setting_is_read_with_care(people, settings, value, expected):
    settings["voice_rooms"] = value
    assert list(_present(people("alice"))) == expected


# ── Private rooms ─────────────────────────────────────────────────────────────


@pytest.fixture
def crit(people, monkeypatch):
    """Alice's private room, with Bob in it.  Returns its URL and channel."""
    monkeypatch.setattr(chat_mod, "all_users", lambda: ["alice", "bob", "carol"])
    body = {"name": " Design  crit ", "members": ["BOB", "nobody", 3]}
    room = people("alice").post("/rooms/private", json=body).get_json()
    assert room["name"] == "Design crit"
    return "/rooms/private/{0}".format(room["id"]), room["channel"]


def _private(client):
    return [r for r in client.get("/rooms").get_json() if "members" in r]


def test_only_members_see_a_private_room(people, crit):
    url, channel = crit
    (room,) = _private(people("bob"))
    assert room["channel"] == channel
    assert room["members"] == ["alice", "bob"]
    people("alice").post(url + "/join")
    assert _private(people("bob"))[0]["participants"] == ["alice"]
    assert _private(people("carol")) == []


def test_outsiders_cannot_touch_a_private_room(people, crit):
    url, channel = crit
    call_id = people("alice").post(url + "/join").get_json()["call_id"]
    carol = people("carol")
    for action in ("join", "rename", "members", "leave"):
        body = {"name": "Mine", "members": ["carol"]}
        assert carol.post(url + "/" + action, json=body).status_code == 404
    assert carol.post("/calls/{0}/accept".format(call_id)).status_code == 403
    assert _join(carol, channel).status_code == 404
    assert _private(people("bob"))[0]["name"] == "Design crit"


def test_a_public_room_name_cannot_reach_a_private_room(people, crit, settings):
    settings["voice_rooms"] = ["private-room:1", "private:1"]
    alice = people("alice")
    joined = _join(alice, "private-room:1").get_json()
    assert joined["channel"] == "room:private-room:1"
    assert _private(alice)[0]["participants"] == []


def test_an_invitation_is_good_for_one_visit(people, crit, monkeypatch):
    url, _ = crit
    alice, carol = people("alice"), people("carol")
    db = sqlite3.connect(chat_mod.auth.AUTH_DB)
    db.execute(
        "INSERT OR IGNORE INTO users (username, password_hash) VALUES ('carol', 'x')"
    )
    db.commit()
    db.close()
    call = "/calls/{0}".format(alice.post(url + "/join").get_json()["call_id"])
    assert alice.post(call + "/invite", json={"username": "carol"}).status_code == 200
    assert carol.get("/calls/incoming").get_json()[0]["title"] == "Design crit"
    assert carol.post(call + "/accept").status_code == 200
    assert _private(carol) == []
    carol.post(call + "/end")
    assert carol.post(call + "/accept").status_code == 404


def test_members_rename_and_add(people, crit):
    url, _ = crit
    bob = people("bob")
    assert bob.post(url + "/rename", json={"name": "Reviews"}).status_code == 200
    assert (
        bob.post(url + "/members", json={"members": ["carol", "alice"]}).status_code
        == 200
    )
    (room,) = _private(people("carol"))
    assert room["name"] == "Reviews"
    assert room["members"] == ["alice", "bob", "carol"]
    for body in ({"members": ["nobody"]}, {"members": "carol"}, {}):
        assert bob.post(url + "/members", json=body).status_code == 400


@pytest.mark.parametrize("name", ["", "  ", "x" * 41, None, 3])
def test_unusable_names_are_refused(people, crit, name):
    alice = people("alice")
    assert alice.post("/rooms/private", json={"name": name}).status_code == 400
    assert alice.post(crit[0] + "/rename", json={"name": name}).status_code == 400


def test_leaving_ends_membership_and_the_call(people, crit):
    url, _ = crit
    alice, bob = people("alice"), people("bob")
    call_id = alice.post(url + "/join").get_json()["call_id"]
    bob.post(url + "/join")
    assert alice.post(url + "/leave").status_code == 200
    assert _private(alice) == []
    assert _private(bob)[0]["participants"] == ["bob"]
    assert alice.post("/calls/{0}/accept".format(call_id)).status_code == 404

    bob.post(url + "/leave")
    db = sqlite3.connect(presence_mod.PRESENCE_DB)
    assert db.execute("SELECT COUNT(*) FROM private_rooms").fetchone()[0] == 0
    db.close()


def test_turning_rooms_off_covers_private_ones(people, crit, settings):
    settings["voice_rooms"] = []
    alice = people("alice")
    assert alice.get("/rooms").get_json() == []
    assert alice.post(crit[0] + "/join").status_code == 404
    assert alice.post("/rooms/private", json={"name": "New"}).status_code == 404


def test_auto_links_keeps_only_usable_entries(settings):
    good = {"pattern": "T-\\d+", "url": "https://t.example/$0"}
    settings["auto_links"] = [
        good,
        "T-1",
        {"pattern": "T"},
        {"pattern": "", "url": "https://t.example/"},
        {"pattern": "T", "url": "javascript:alert(1)"},
        {"pattern": "T", "url": "https://$0/"},
    ]
    assert chat_mod.auto_links() == [good]
    settings["auto_links"] = "nope"
    assert chat_mod.auto_links() == []


def test_a_new_account_starts_with_every_welcome_step(app, alice):
    assert "welcome" not in alice.get("/preferences").get_json()
    with app.app_context():
        chat_mod.start_welcome("alice")
    steps = alice.get("/preferences").get_json()["welcome"]
    assert steps == list(chat_mod.WELCOME_STEPS)

    alice.post("/preferences", json={"welcome": ["jump"]})
    assert alice.get("/preferences").get_json()["welcome"] == ["jump"]
    resp = alice.post("/preferences", json={"welcome": ["dance"]})
    assert resp.status_code == 400
    assert json.loads(resp.data)["error"]
