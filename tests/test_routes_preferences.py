"""Tests for per-account client preferences (GET/POST /preferences)."""

import sqlite3

import pytest

import minimost.auth as auth_mod


def _post(client, body):
    return client.post("/preferences", json=body)


def _stored(user="alice"):
    db = sqlite3.connect(auth_mod.AUTH_DB)
    row = db.execute(
        "SELECT preferences FROM user_settings WHERE username = ?", (user,)
    ).fetchone()
    db.close()
    return row[0] if row else None


def test_requires_login(client):
    assert client.get("/preferences").status_code == 302
    assert _post(client, {"notifMuted": True}).status_code == 302


def test_empty_by_default(alice):
    assert alice.get("/preferences").get_json() == {}


def test_save_and_read_back(alice):
    body = {
        "chatFontSize": 16,
        "enterToSend": False,
        "notifMuted": True,
        "notifSound": "marimba",
        "nativeNotifEnabled": False,
        "notifyWhenActive": True,
    }
    resp = _post(alice, body)
    assert resp.status_code == 200
    assert resp.get_json() == body
    assert alice.get("/preferences").get_json() == body


def test_save_merges_with_existing(alice):
    _post(alice, {"notifMuted": True})
    resp = _post(alice, {"enterToSend": False})
    assert resp.get_json() == {"notifMuted": True, "enterToSend": False}


def test_null_removes_a_key(alice):
    _post(alice, {"notifMuted": True, "enterToSend": False})
    resp = _post(alice, {"notifMuted": None})
    assert resp.get_json() == {"enterToSend": False}


def test_preferences_are_per_user(app, alice_and_bob):
    _post(alice_and_bob, {"notifMuted": True})
    bob = app.test_client()
    with bob.session_transaction() as sess:
        sess["user"] = "bob"
    assert bob.get("/preferences").get_json() == {}


def test_font_size_is_clamped_and_rounded(alice):
    assert _post(alice, {"chatFontSize": 99}).get_json()["chatFontSize"] == 22
    assert _post(alice, {"chatFontSize": 2}).get_json()["chatFontSize"] == 11
    assert _post(alice, {"chatFontSize": 15.4567}).get_json()["chatFontSize"] == 15.46


@pytest.mark.parametrize(
    "body",
    [
        {"chatFontSize": "big"},
        {"chatFontSize": True},
        {"enterToSend": "false"},
        {"notifMuted": 1},
        {"notifSound": "no_such_sound"},
        {"notifSound": 5},
        {"somethingElse": True},
    ],
)
def test_rejects_invalid_values(alice, body):
    _post(alice, {"notifMuted": True})
    resp = _post(alice, body)
    assert resp.status_code == 400
    # Nothing from a rejected request is saved.
    assert alice.get("/preferences").get_json() == {"notifMuted": True}


@pytest.mark.parametrize("body", [[1, 2], "text", None])
def test_rejects_non_object_body(alice, body):
    resp = alice.post("/preferences", json=body)
    assert resp.status_code == 400


def test_save_keeps_other_settings_columns(alice):
    alice.post("/settings", json={"name_color": "#112233", "bio": "hi"})
    _post(alice, {"notifMuted": True})
    settings = alice.get("/settings").get_json()
    assert settings["name_color"] == "#112233"
    assert settings["bio"] == "hi"


def test_corrupt_stored_value_reads_as_empty(alice):
    _post(alice, {"notifMuted": True})
    db = sqlite3.connect(auth_mod.AUTH_DB)
    db.execute("UPDATE user_settings SET preferences = '{not json'")
    db.commit()
    db.close()
    assert alice.get("/preferences").get_json() == {}
    # …and a save starts over cleanly instead of failing.
    assert _post(alice, {"enterToSend": False}).get_json() == {"enterToSend": False}


def test_stale_stored_keys_are_dropped(alice):
    db = sqlite3.connect(auth_mod.AUTH_DB)
    db.execute("INSERT OR IGNORE INTO user_settings (username) VALUES ('alice')")
    db.execute(
        "UPDATE user_settings SET preferences = ? WHERE username = 'alice'",
        ('{"oldKey": 1, "notifMuted": "yes", "enterToSend": false}',),
    )
    db.commit()
    db.close()
    assert alice.get("/preferences").get_json() == {"enterToSend": False}


def test_index_embeds_preferences(alice):
    _post(alice, {"chatFontSize": 18})
    html = alice.get("/").get_data(as_text=True)
    assert 'const SERVER_PREFERENCES = {"chatFontSize": 18.0};' in html


def test_stored_as_json(alice):
    _post(alice, {"notifMuted": True})
    assert _stored() == '{"notifMuted": true}'


# ── emojiUsage ────────────────────────────────────────────────────────────────


def test_emoji_usage_round_trips_in_order(alice):
    usage = [["thumbsup", 5], [":party_parrot:", 2], ["fire", 2]]
    resp = _post(alice, {"emojiUsage": usage})
    assert resp.status_code == 200
    # Order is the tie-break, so it must survive storage (objects don't).
    assert alice.get("/preferences").get_json()["emojiUsage"] == usage


@pytest.mark.parametrize(
    "usage",
    [
        {"thumbsup": 1},
        [["thumbsup"]],
        [["thumbsup", 0]],
        [["thumbsup", -1]],
        [["thumbsup", 1.5]],
        [["thumbsup", True]],
        [["", 1]],
        [["x" * 65, 1]],
        [["thumbsup", 1], ["thumbsup", 2]],
        [[f"e{i}", 1] for i in range(49)],
    ],
)
def test_emoji_usage_rejects_bad_values(alice, usage):
    assert _post(alice, {"emojiUsage": usage}).status_code == 400


# ── theme ─────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("theme", ["system", "dark", "light", "contrast"])
def test_theme_round_trips(alice, theme):
    assert _post(alice, {"theme": theme}).get_json() == {"theme": theme}


@pytest.mark.parametrize("theme", ["", "Light", "solarized", 1, True, '" onload="x'])
def test_theme_rejects_unknown_values(alice, theme):
    assert _post(alice, {"theme": theme}).status_code == 400


def test_index_renders_theme_on_html_element(alice):
    html = alice.get("/").get_data(as_text=True)
    # No choice saved: follow the OS.
    assert '<html lang="en" data-theme="system">' in html
    _post(alice, {"theme": "light"})
    html = alice.get("/").get_data(as_text=True)
    assert '<html lang="en" data-theme="light">' in html
    # Resolved before the stylesheet, so the first paint is already right.
    assert html.index("window.applyTheme") < html.index("styles.css")


def test_auth_pages_follow_the_os(client):
    for path in ("/login", "/signup"):
        html = client.get(path).get_data(as_text=True)
        assert '<html lang="en" data-theme="system">' in html
        assert "window.applyTheme" in html


# ── Per-channel notification settings ────────────────────────────────────────


def test_channel_notify_levels_are_saved(alice):
    resp = _post(
        alice,
        {"channelNotify": {"general": "mentions", "dm:alice:bob": "none"}},
    )
    assert resp.status_code == 200
    assert resp.get_json()["channelNotify"] == {
        "general": "mentions",
        "dm:alice:bob": "none",
    }


def test_channel_notify_drops_the_default_level(alice):
    resp = _post(alice, {"channelNotify": {"general": "all", "software": "none"}})
    assert resp.get_json()["channelNotify"] == {"software": "none"}


def test_muted_channels_are_saved_without_duplicates(alice):
    resp = _post(alice, {"mutedChannels": ["general", "private:3", "general"]})
    assert resp.status_code == 200
    assert resp.get_json()["mutedChannels"] == ["general", "private:3"]


@pytest.mark.parametrize(
    "body",
    [
        {"channelNotify": {"general": "loud"}},
        {"channelNotify": ["general"]},
        {"channelNotify": {"": "none"}},
        {"channelNotify": {"x" * 301: "none"}},
        {"mutedChannels": "general"},
        {"mutedChannels": [3]},
        {"mutedChannels": ["c{0}".format(i) for i in range(501)]},
    ],
)
def test_channel_settings_are_validated(alice, body):
    assert _post(alice, body).status_code == 400
