"""Tests for custom statuses: POST/DELETE /status, GET /statuses, /profile."""

import time

import pytest

import minimost.chat as chat_mod


def _client_for(app, user):
    c = app.test_client()
    with c.session_transaction() as sess:
        sess["user"] = user
    return c


def test_requires_login(client):
    assert client.get("/statuses").status_code == 302
    assert client.post("/status", json={"text": "hi"}).status_code == 302
    assert client.delete("/status").status_code == 302


def test_no_statuses_by_default(alice):
    assert alice.get("/statuses").get_json() == {}


def test_set_status_without_expiry(alice):
    resp = alice.post("/status", json={"text": "In a meeting", "emoji": "📅"})
    assert resp.status_code == 200
    assert resp.get_json() == {
        "text": "In a meeting",
        "emoji": "📅",
        "expires_at": None,
    }
    assert alice.get("/statuses").get_json() == {
        "alice": {"text": "In a meeting", "emoji": "📅", "expires_at": None}
    }


def test_status_is_visible_to_others_and_on_profile(app, alice_and_bob):
    alice_and_bob.post("/status", json={"text": "Out sick", "emoji": "🤒"})
    bob = _client_for(app, "bob")
    assert bob.get("/statuses").get_json()["alice"]["text"] == "Out sick"
    profile = bob.get("/profile/alice").get_json()
    assert profile["status"]["emoji"] == "🤒"
    assert bob.get("/profile/bob").get_json()["status"] is None


def test_text_and_emoji_are_trimmed_and_control_chars_dropped(alice):
    resp = alice.post("/status", json={"text": "  hi\x00 there\n ", "emoji": " 🎧 "})
    assert resp.get_json()["text"] == "hi there"
    assert resp.get_json()["emoji"] == "🎧"


def test_emoji_only_status_is_allowed(alice):
    resp = alice.post("/status", json={"emoji": "🌴"})
    assert resp.status_code == 200
    assert alice.get("/statuses").get_json()["alice"]["text"] == ""


def test_expiry_in_the_future_is_kept(alice):
    at = time.time() + 3600
    resp = alice.post("/status", json={"text": "Lunch", "expires_at": at})
    assert resp.status_code == 200
    assert resp.get_json()["expires_at"] == pytest.approx(at)


def test_expired_status_is_hidden(alice, monkeypatch):
    now = time.time()
    alice.post("/status", json={"text": "Lunch", "expires_at": now + 60})
    monkeypatch.setattr(chat_mod, "time", lambda: now + 61)
    assert alice.get("/statuses").get_json() == {}
    assert chat_mod.load_status("alice") is None


@pytest.mark.parametrize(
    "body",
    [
        {"text": "x" * (chat_mod.STATUS_TEXT_MAX + 1)},
        {"text": "hi", "emoji": "x" * (chat_mod.STATUS_EMOJI_MAX + 1)},
        {"text": 5},
        {"text": "hi", "expires_at": "soon"},
        {"text": "hi", "expires_at": True},
        {"text": "hi", "expires_at": 1},
        {"text": "hi", "expires_at": time.time() + chat_mod.STATUS_MAX_DURATION + 3600},
    ],
)
def test_invalid_bodies_are_rejected(alice, body):
    resp = alice.post("/status", json=body)
    assert resp.status_code == 400
    assert "error" in resp.get_json()
    assert alice.get("/statuses").get_json() == {}


def test_non_object_body_is_rejected(alice):
    assert alice.post("/status", json=["hi"]).status_code == 400


def test_empty_status_clears(alice):
    alice.post("/status", json={"text": "Busy"})
    resp = alice.post("/status", json={"text": "", "emoji": ""})
    assert resp.status_code == 200
    assert resp.get_json() is None
    assert alice.get("/statuses").get_json() == {}


def test_delete_clears(alice):
    alice.post("/status", json={"text": "Busy", "expires_at": time.time() + 60})
    assert alice.delete("/status").status_code == 204
    assert alice.get("/statuses").get_json() == {}


def test_statuses_ride_the_event_stream():
    import minimost.events as events_mod

    names = {c[0]: c for c in events_mod._GLOBAL_COLLECTORS}
    assert names["user_statuses"][2] is True  # time-driven, so expiry is pushed
    assert "users" in names
