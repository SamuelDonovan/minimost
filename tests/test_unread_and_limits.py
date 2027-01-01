"""Tests for unread counts, upload limits and what a request may contain."""

import io
import time

import pytest

import minimost.auth as auth_mod
import minimost.chat as chat_mod
import minimost.common as common_mod
from tests.conftest import _ensure_user


@pytest.fixture
def bob(app, alice_and_bob):
    client = app.test_client()
    with client.session_transaction() as sess:
        sess["user"] = "bob"
    return client


def _messages(client, channel):
    return client.get(f"/messages/{channel}?after=0").get_json()


def _private(client, *members):
    return client.post(
        "/private_channels/create", json={"name": "team", "members": list(members)}
    ).get_json()


# ── Unread counts ─────────────────────────────────────────────────────────────


def test_new_member_has_no_unread_from_before_they_joined(alice_and_bob, bob):
    made = _private(alice_and_bob)
    for i in range(3):
        alice_and_bob.post(f"/send/{made['channel']}", data={"text": f"old {i}"})
    alice_and_bob.post(
        f"/private_channels/{made['id']}/add_member", json={"username": "bob"}
    )
    alice_and_bob.post(f"/send/{made['channel']}", data={"text": "new"})

    readable = [
        m for m in _messages(bob, made["channel"]) if m["content_type"] != "notice"
    ]
    (listed,) = bob.get("/private_channels").get_json()
    assert listed["unread"] == len(readable) == 1
    assert "old 0" not in [m["content"] for m in readable]


def test_closed_dm_is_not_counted_until_something_new_arrives(alice_and_bob, bob):
    dm = "dm:alice:bob"
    alice_and_bob.post(f"/send/{dm}", data={"text": "one"})
    assert bob.get("/unread_count").get_json()["count"] == 1

    bob.post("/dms/close", json={"channel": dm})
    assert bob.get("/unread_count").get_json()["count"] == 0
    assert bob.get("/dms").get_json() == []

    alice_and_bob.post(f"/send/{dm}", data={"text": "two"})
    (row,) = bob.get("/dms").get_json()
    assert bob.get("/unread_count").get_json()["count"] == row["unread"] == 2


def test_search_finds_older_matches_behind_a_hidden_backlog(alice_and_bob, bob):
    bob.post("/send/general", data={"text": "my kumquat"})
    made = _private(alice_and_bob)
    db = chat_mod.get_db()
    db.executemany(
        "INSERT INTO messages (channel, sender, content, ts) VALUES (?, 'alice', ?, ?)",
        [(made["channel"], f"kumquat {i}", time.time()) for i in range(60)],
    )
    db.commit()
    db.close()
    alice_and_bob.post(
        f"/private_channels/{made['id']}/add_member", json={"username": "bob"}
    )
    found = bob.get("/search_messages?q=kumquat").get_json()
    assert [m["content"] for m in found] == ["my kumquat"]


# ── Mentions ──────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "text, mentioned",
    [
        ("hey @bob", ["bob"]),
        ("`@bob`", []),
        ("```\n@everyone\n```", []),
        ("`@everyone` but @bob", ["bob"]),
        ("a lone ` and @bob", ["bob"]),
    ],
)
def test_names_in_code_are_not_mentions(alice_and_bob, text, mentioned):
    assert chat_mod.extract_mentions(text, "dm:alice:bob") == mentioned


# ── Limits ────────────────────────────────────────────────────────────────────


def _upload(client, name, content=b"x"):
    resp = client.post(
        "/send/general",
        data={"text": "", "files": (io.BytesIO(content), name)},
        content_type="multipart/form-data",
    )
    return resp, [m["filename"] for m in _messages(client, "general") if m["filename"]]


@pytest.mark.parametrize("ext", [".txt", "." + "y" * 230])
def test_very_long_file_names_are_shortened(alice, ext):
    resp, names = _upload(alice, "x" * 20 + "x" * (235 - len(ext)) + ext)
    assert resp.status_code == 200
    assert len(names[0]) == 33 + chat_mod.MAX_STORED_NAME_LEN
    assert ext != ".txt" or names[0].endswith("x.txt")


def test_line_breaks_count_once(alice):
    text = "\r\n".join(["x" * 49] * 200)
    assert alice.post("/send/general", data={"text": text}).status_code == 200
    stored = _messages(alice, "general")[-1]["content"]
    assert stored == text.replace("\r\n", "\n")


def test_deleted_pins_do_not_use_up_the_limit(alice, monkeypatch):
    monkeypatch.setattr(chat_mod, "MAX_PINS_PER_CHANNEL", 1)
    for text in ("first", "second"):
        alice.post("/send/general", data={"text": text})
    first, second = [
        m["id"]
        for m in _messages(alice, "general")
        if m["content"] in ("first", "second")
    ]
    assert alice.post(f"/pin/{first}").status_code == 200
    assert alice.post(f"/pin/{second}").status_code == 409
    alice.post(f"/delete/{first}")
    assert alice.post(f"/pin/{second}").status_code == 200


# ── Requests ──────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("path", ["/dms/close", "/presence", "/settings"])
@pytest.mark.parametrize("body", [[1], 5, "text"])
def test_a_json_body_must_be_an_object(alice, path, body):
    assert alice.post(path, json=body).status_code == 400


def test_sharing_needs_a_channel_that_exists(alice):
    missing = "private:999"
    assert (
        alice.post("/screenshare/start", json={"channel": missing}).status_code == 403
    )
    assert alice.get(f"/screenshare/active?channel={missing}").status_code == 403
    assert alice.get("/screenshare/active?channel=general").status_code == 200


def test_a_reset_ends_other_links_and_the_lockout(client, isolated_dbs):
    _ensure_user("carol")
    db = common_mod.connect(auth_mod.AUTH_DB)
    later = time.time() + 600
    db.executemany(
        "INSERT INTO password_reset_tokens (token, username, expires_ts)"
        " VALUES (?, 'carol', ?)",
        [("first", later), ("second", later)],
    )
    db.execute("UPDATE users SET lockout_until = ? WHERE username = 'carol'", (later,))
    db.commit()

    new = "Another-Passw0rd!"
    client.post(
        "/reset-password/first", data={"password": new, "confirm_password": new}
    )
    row = db.execute(
        "SELECT lockout_until FROM users WHERE username = 'carol'"
    ).fetchone()
    used = db.execute("SELECT used FROM password_reset_tokens").fetchall()
    db.close()
    assert row[0] is None
    assert [u[0] for u in used] == [1, 1]
