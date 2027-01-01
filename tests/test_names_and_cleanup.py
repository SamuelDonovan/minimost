"""Tests for names, canonical channels, call records and account clean-up."""

import io
import socket
import sqlite3
import uuid
from unittest.mock import patch

import pytest

import minimost.auth as auth_mod
import minimost.chat as chat_mod
import minimost.common as common_mod
import minimost.preview as preview_mod
from tests.conftest import _ensure_user

_PNG = b"\x89PNG\r\n\x1a\n"


@pytest.fixture
def sign_in(app, alice_and_bob):
    def _sign_in(name):
        _ensure_user(name)
        client = app.test_client()
        with client.session_transaction() as sess:
            sess["user"] = name
        return client

    return _sign_in


def _sql(path, query, *params):
    db = sqlite3.connect(str(path))
    rows = db.execute(query, params).fetchall()
    db.commit()
    db.close()
    return rows


def _upload(client, channel, name, data=b"data"):
    client.post(
        f"/send/{channel}",
        data={"text": "", "files": (io.BytesIO(data), name)},
        content_type="multipart/form-data",
    )
    rows = client.get(f"/messages/{channel}?after=0").get_json()
    return rows[-1]["filename"]


# ── Names ─────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "given, kept",
    [
        (
            "\u043e\u0442\u0447\u0451\u0442 2026.pdf",
            "\u043e\u0442\u0447\u0451\u0442_2026.pdf",
        ),
        ("\u4f1a\u8bae.docx", "\u4f1a\u8bae.docx"),
        ("../../etc/passwd", "passwd"),
        ("a'\"<b>#%?&.txt", "a_b_.txt"),
        ("..", ""),
    ],
)
def test_safe_filename(given, kept):
    assert common_mod.safe_filename(given) == kept


@pytest.mark.parametrize(
    "given, kept",
    [
        ("  two  words ", "two words"),
        ("ab\u202ecd", "abcd"),
        ("\U0001f469\u200d\U0001f4bb", "\U0001f469\u200d\U0001f4bb"),
        ("\u200b", ""),
        ("\u2800", ""),
        (5, ""),
    ],
)
def test_clean_name(given, kept):
    assert common_mod.clean_name(given) == kept


def test_a_long_name_is_cut_to_what_a_disk_can_store(sign_in):
    name = _upload(sign_in("alice"), "general", "\u0436" * 200 + ".pdf")
    assert name.endswith(".pdf")
    assert len(name.encode()) <= 255


def test_a_name_in_another_alphabet_can_be_opened(sign_in):
    alice = sign_in("alice")
    picture = _upload(alice, "general", "\u0444\u043e\u0442\u043e.png", _PNG)
    resp = alice.get(f"/files/{picture}")
    assert resp.status_code == 200
    assert "filename*=UTF-8''%D1%84" in resp.headers["Content-Disposition"]
    text = _upload(alice, "general", "\u0444.txt", b"hello")
    assert alice.get(f"/file_preview/{text}").status_code == 200


def test_a_channel_needs_a_name_that_can_be_seen(sign_in):
    alice = sign_in("alice")
    create = "/private_channels/create"
    assert alice.post(create, json={"name": "\u200b"}).status_code == 400
    made = alice.post(create, json={"name": "ok"}).get_json()
    rename = f"/private_channels/{made['id']}/rename"
    assert alice.post(rename, json={"name": "\u202e"}).status_code == 400


# ── One name per conversation ─────────────────────────────────────────────────


@pytest.mark.parametrize(
    "channel", ["dm:bob:alice", "dm:alice:bob:bob", "dm:alice:alice"]
)
def test_other_spellings_of_a_dm_are_refused(sign_in, channel):
    resp = sign_in("alice").post(f"/send/{channel}", data={"text": "hi"})
    assert resp.status_code == 403


def test_other_spellings_of_a_private_channel_are_refused(sign_in):
    alice = sign_in("alice")
    made = alice.post("/private_channels/create", json={"name": "x"}).get_json()
    for channel in (f"private:0{made['id']}", f"private:{made['id']}:x"):
        assert alice.post(f"/send/{channel}", data={"text": "hi"}).status_code == 403


def test_two_accounts_cannot_differ_only_in_case(alice_and_bob):
    with pytest.raises(sqlite3.IntegrityError):
        _sql(
            auth_mod.AUTH_DB,
            "INSERT INTO users (username, password_hash) VALUES ('ALICE', 'x')",
        )


# ── Sign-in pages and photos ──────────────────────────────────────────────────


@pytest.mark.parametrize("page", ["/login", "/signup"])
def test_signed_in_users_are_sent_to_the_app(sign_in, page):
    resp = sign_in("alice").get(page)
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/")


def test_a_photo_has_to_be_a_picture(sign_in):
    photo = {"avatar": (io.BytesIO(b"just text"), "a.jpg")}
    assert sign_in("alice").post("/avatar", data=photo).status_code == 400


# ── Calls ─────────────────────────────────────────────────────────────────────


def test_a_declined_call_is_not_a_missed_one(sign_in):
    alice, bob = sign_in("alice"), sign_in("bob")
    call = alice.post("/calls/initiate", json={"channel": "dm:alice:bob"}).get_json()
    bob.post(f"/calls/{call['call_id']}/reject")
    rows = alice.get("/messages/dm:alice:bob?after=0").get_json()
    assert rows[-1]["content"] == "Call from alice was declined"
    assert rows[-1]["content_type"] == "notice"


def test_an_invitation_names_who_sent_it(sign_in):
    alice, bob, carol = sign_in("alice"), sign_in("bob"), sign_in("carol")
    call = alice.post("/calls/initiate", json={"channel": "dm:alice:bob"}).get_json()
    bob.post(f"/calls/{call['call_id']}/accept")
    bob.post(f"/calls/{call['call_id']}/invite", json={"username": "carol"})
    assert carol.get("/calls/incoming").get_json()[0]["initiator"] == "bob"


# ── After an account is deleted ───────────────────────────────────────────────


@pytest.mark.parametrize("kind", ["soft", "hard"])
def test_nothing_of_a_deleted_account_is_left_behind(sign_in, kind):
    alice, bob = sign_in("alice"), sign_in("bob")
    alice.post("/send/general", data={"text": "pin me"})
    msg = alice.get("/messages/general?after=0").get_json()[-1]["id"]
    bob.post(f"/pin/{msg}")
    bob.post(f"/react/{msg}", data={"reaction": "thumbsup"})
    name = _upload(bob, "general", "bobs.txt")
    shared = common_mod.shared_db_path()
    assert _sql(shared, "SELECT reactor FROM reactions") == [("bob",)]
    _sql(
        auth_mod.AUTH_DB,
        "INSERT INTO password_history VALUES ('bob', ?, 1)",
        uuid.uuid4().hex,
    )

    with patch.object(chat_mod, "check_password_hash", return_value=True):
        bob.post("/delete_account", json={"type": kind, "password": "any"})

    gone = "SELECT COUNT(*) FROM {0} WHERE {1} = 'bob'"
    assert _sql(shared, gone.format("pins", "pinned_by")) == [(0,)]
    assert _sql(shared, gone.format("reactions", "reactor")) == [(0,)]
    assert _sql(auth_mod.AUTH_DB, gone.format("password_history", "username")) == [(0,)]
    assert (chat_mod.UPLOAD_DIR / name).exists() == (kind == "soft")


# ── Link previews ─────────────────────────────────────────────────────────────


@pytest.mark.parametrize("scheme", ["http", "https"])
def test_the_address_connected_to_is_the_one_that_was_checked(scheme):
    answers = iter(["93.184.216.34", "127.0.0.1"])

    def lookup(host, port, *args, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (next(answers), port))]

    with patch("socket.getaddrinfo", side_effect=lookup), patch(
        "socket.create_connection"
    ) as connect:
        with pytest.raises(OSError, match="not a public address"):
            preview_mod._fetch(f"{scheme}://rebind.test/")
    connect.assert_not_called()


@pytest.mark.parametrize(
    "addr, public",
    [
        ("8.8.8.8", True),
        ("100.64.1.1", False),
        ("::ffff:127.0.0.1", False),
        ("224.0.0.1", False),
        ("nonsense", False),
    ],
)
def test_is_public_ip(addr, public):
    assert preview_mod._is_public_ip(addr) is public
