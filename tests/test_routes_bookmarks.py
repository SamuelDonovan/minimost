"""Tests for private bookmarks: GET /bookmarks and POST /bookmark/<msg_id>."""

import sqlite3
import time

import minimost.chat as chat_mod
import minimost.clean as clean_mod
import minimost.common as common_mod


def _insert_message(channel="general", sender="alice", content="hello", ts=None):
    ts = ts or time.time()
    db = sqlite3.connect(str(common_mod.shared_db_path()))
    cur = db.execute(
        "INSERT INTO messages (channel, sender, content, ts) VALUES (?, ?, ?, ?)",
        (channel, sender, content, ts),
    )
    msg_id = cur.lastrowid
    db.commit()
    db.close()
    return msg_id


def _bookmark_rows():
    db = sqlite3.connect(str(common_mod.shared_db_path()))
    rows = db.execute(
        "SELECT user, message_id FROM bookmarks ORDER BY user, message_id"
    ).fetchall()
    db.close()
    return rows


def _client_for(app, user):
    c = app.test_client()
    with c.session_transaction() as sess:
        sess["user"] = user
    return c


# ── POST /bookmark/<msg_id> ───────────────────────────────────────────────────


def test_bookmark_requires_auth(client):
    assert client.post("/bookmark/1").status_code == 302


def test_bookmark_adds_row_and_returns_list(alice):
    msg_id = _insert_message(content="remember this")

    resp = alice.post(f"/bookmark/{msg_id}")

    assert resp.status_code == 200
    data = resp.get_json()
    assert [b["id"] for b in data] == [msg_id]
    assert data[0]["content"] == "remember this"
    assert data[0]["channel"] == "general"
    assert "bookmarked_ts" in data[0]
    assert _bookmark_rows() == [("alice", msg_id)]


def test_bookmark_toggles_off_on_second_call(alice):
    msg_id = _insert_message()

    alice.post(f"/bookmark/{msg_id}")
    resp = alice.post(f"/bookmark/{msg_id}")

    assert resp.status_code == 200
    assert resp.get_json() == []
    assert _bookmark_rows() == []


def test_bookmarks_are_private_to_their_owner(app, alice_and_bob):
    """The defining difference from pins: bob never sees alice's bookmark."""
    msg_id = _insert_message(sender="bob", content="bob's message")
    alice_and_bob.post(f"/bookmark/{msg_id}")

    bob = _client_for(app, "bob")

    assert bob.get("/bookmarks").get_json() == []
    # ...and it leaks nowhere public: not into the channel's pin list either.
    assert bob.get("/pins/general").get_json() == []


def test_two_users_bookmark_the_same_message_independently(app, alice_and_bob):
    msg_id = _insert_message()
    bob = _client_for(app, "bob")

    alice_and_bob.post(f"/bookmark/{msg_id}")
    bob.post(f"/bookmark/{msg_id}")
    # Bob removing his leaves alice's alone.
    bob.post(f"/bookmark/{msg_id}")

    assert _bookmark_rows() == [("alice", msg_id)]
    assert [b["id"] for b in alice_and_bob.get("/bookmarks").get_json()] == [msg_id]


def test_bookmark_unknown_message_is_404(alice):
    assert alice.post("/bookmark/999999").status_code == 404


def test_bookmark_deleted_message_is_404(alice):
    msg_id = _insert_message()
    db = sqlite3.connect(str(common_mod.shared_db_path()))
    db.execute("UPDATE messages SET deleted = 1 WHERE id = ?", (msg_id,))
    db.commit()
    db.close()

    assert alice.post(f"/bookmark/{msg_id}").status_code == 404
    assert _bookmark_rows() == []


def test_bookmark_in_inaccessible_dm_is_404(alice):
    """Bookmarking must not be a way to probe conversations alice can't read."""
    msg_id = _insert_message(channel="dm:bob:carol", sender="bob")

    assert alice.post(f"/bookmark/{msg_id}").status_code == 404
    assert _bookmark_rows() == []


def test_bookmark_in_private_channel_the_user_is_not_in_is_404(alice):
    msg_id = _insert_message(channel="private:1", sender="bob")

    assert alice.post(f"/bookmark/{msg_id}").status_code == 404
    assert _bookmark_rows() == []


def test_bookmark_cap_rejects_further_bookmarks(alice, monkeypatch):
    monkeypatch.setattr(chat_mod, "MAX_BOOKMARKS_PER_USER", 2)

    first = alice.post(f"/bookmark/{_insert_message(content='a')}")
    second = alice.post(f"/bookmark/{_insert_message(content='b')}")
    over = alice.post(f"/bookmark/{_insert_message(content='c')}")

    assert (first.status_code, second.status_code, over.status_code) == (
        200,
        200,
        409,
    )
    assert len(_bookmark_rows()) == 2


def test_unbookmark_still_works_at_the_cap(alice, monkeypatch):
    monkeypatch.setattr(chat_mod, "MAX_BOOKMARKS_PER_USER", 1)
    msg_id = _insert_message()
    alice.post(f"/bookmark/{msg_id}")

    resp = alice.post(f"/bookmark/{msg_id}")

    assert resp.status_code == 200
    assert _bookmark_rows() == []


def test_the_cap_is_per_user(app, alice_and_bob, monkeypatch):
    monkeypatch.setattr(chat_mod, "MAX_BOOKMARKS_PER_USER", 1)
    alice_and_bob.post(f"/bookmark/{_insert_message(content='a')}")

    bob = _client_for(app, "bob")

    assert bob.post(f"/bookmark/{_insert_message(content='b')}").status_code == 200


def test_bookmark_content_is_truncated(alice, monkeypatch):
    monkeypatch.setattr(chat_mod, "PIN_PREVIEW_CHARS", 10)
    msg_id = _insert_message(content="x" * 500)

    data = alice.post(f"/bookmark/{msg_id}").get_json()

    assert data[0]["content"] == "x" * 10


# ── GET /bookmarks ────────────────────────────────────────────────────────────


def test_get_bookmarks_requires_auth(client):
    assert client.get("/bookmarks").status_code == 302


def test_get_bookmarks_empty_by_default(alice):
    resp = alice.get("/bookmarks")
    assert resp.status_code == 200
    assert resp.get_json() == []


def test_get_bookmarks_spans_channels_newest_first(alice_and_bob):
    """One list across every channel, unlike the per-channel pin list."""
    first = _insert_message(channel="general", content="first")
    second = _insert_message(channel="dm:alice:bob", sender="bob", content="second")
    alice_and_bob.post(f"/bookmark/{first}")
    alice_and_bob.post(f"/bookmark/{second}")

    data = alice_and_bob.get("/bookmarks").get_json()

    assert [(b["id"], b["channel"]) for b in data] == [
        (second, "dm:alice:bob"),
        (first, "general"),
    ]


def test_deleting_a_bookmarked_message_drops_it_from_the_list(alice):
    msg_id = _insert_message(sender="alice")
    alice.post(f"/bookmark/{msg_id}")

    assert alice.post(f"/delete/{msg_id}").status_code == 200

    assert alice.get("/bookmarks").get_json() == []


def test_leaving_a_private_channel_hides_its_bookmarks(alice):
    """A bookmark must not keep showing text from a channel the user can no
    longer read; the row survives, so rejoining would bring it back."""
    created = alice.post("/private_channels/create", json={"name": "secret"}).get_json()
    msg_id = _insert_message(channel=created["channel"], content="inside")
    assert alice.post(f"/bookmark/{msg_id}").status_code == 200

    assert alice.post(f"/private_channels/{created['id']}/leave").status_code == 200

    assert alice.get("/bookmarks").get_json() == []
    assert _bookmark_rows() == [("alice", msg_id)]


# ── Cleanup ───────────────────────────────────────────────────────────────────


def test_retention_prunes_orphaned_bookmarks(alice):
    kept = _insert_message(content="kept")
    purged = _insert_message(content="purged")
    alice.post(f"/bookmark/{kept}")
    alice.post(f"/bookmark/{purged}")

    db = sqlite3.connect(str(common_mod.shared_db_path()))
    db.execute("DELETE FROM messages WHERE id = ?", (purged,))
    db.commit()
    clean_mod._prune_orphan_rows(db)
    db.commit()
    db.close()

    assert _bookmark_rows() == [("alice", kept)]


def test_account_deletion_removes_the_users_bookmarks(app, alice_and_bob):
    """Private to their owner, so they go with the account on either delete
    type — and only that user's."""
    msg_id = _insert_message()
    alice_and_bob.post(f"/bookmark/{msg_id}")
    _client_for(app, "bob").post(f"/bookmark/{msg_id}")

    with app.app_context():
        chat_mod._apply_delete_to_messages("alice", "soft")

    assert _bookmark_rows() == [("bob", msg_id)]
