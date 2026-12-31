"""Tests for voice rooms, automatic links and the welcome checklist."""

import json
import sqlite3
import time

import pytest

import minimost.chat as chat_mod
import minimost.presence as presence_mod
import minimost.ratelimit as ratelimit_mod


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


@pytest.mark.parametrize("body", [{"name": "Attic"}, {}, [], None])
def test_unknown_rooms_are_not_found(people, body):
    assert people("alice").post("/rooms/join", json=body).status_code == 404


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
