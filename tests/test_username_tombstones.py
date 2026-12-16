"""Deleted usernames are retired so they can never be registered again.

DM channel ids embed participants' usernames (``dm:alice:bob``) and access to a
DM is granted by appearing in its id. The other participant's messages survive
either kind of account deletion, so before tombstones existed a stranger who
registered a freed name inherited the deleted account's conversations.
"""

import logging
import sqlite3
import time

import pytest

import minimost.audit as audit_mod
import minimost.auth as auth_mod
import minimost.common as common_mod
from tests.conftest import _add_user

_PW = "Password1!longer"


def _signup(client, username):
    return client.post(
        "/signup",
        data={"username": username, "password": _PW, "confirm_password": _PW},
        follow_redirects=False,
    )


def _login(app, username, password="Password1!"):
    c = app.test_client()
    with c.session_transaction() as sess:
        sess["user"] = username
    return c


def _user_exists(username):
    db = sqlite3.connect(auth_mod.AUTH_DB)
    try:
        return (
            db.execute(
                "SELECT 1 FROM users WHERE username = ? COLLATE NOCASE", (username,)
            ).fetchone()
            is not None
        )
    finally:
        db.close()


def _tombstones():
    db = sqlite3.connect(auth_mod.AUTH_DB)
    try:
        return {row[0] for row in db.execute("SELECT username FROM deleted_usernames")}
    finally:
        db.close()


def _seed_message(channel, sender="bob", content="hi"):
    common_mod.init_messages_db()
    db = sqlite3.connect(str(common_mod.shared_db_path()))
    db.execute(
        "INSERT INTO messages (channel, sender, content, ts) VALUES (?, ?, ?, ?)",
        (channel, sender, content, time.time()),
    )
    db.commit()
    db.close()


# ── Deletion retires the name ─────────────────────────────────────────────────


@pytest.mark.parametrize("delete_type", ["soft", "hard"])
def test_deletion_tombstones_the_username(alice, delete_type):
    resp = alice.post(
        "/delete_account", json={"type": delete_type, "password": "Password1!"}
    )
    assert resp.status_code == 200
    assert not _user_exists("alice")
    assert _tombstones() == {"alice"}


@pytest.mark.parametrize("delete_type", ["soft", "hard"])
def test_deleted_username_cannot_be_registered_again(app, alice, delete_type):
    alice.post("/delete_account", json={"type": delete_type, "password": "Password1!"})

    resp = _signup(app.test_client(), "alice")

    assert resp.status_code == 200  # re-rendered form, not a redirect
    assert b"deleted account" in resp.data
    assert not _user_exists("alice")


@pytest.mark.parametrize("variant", ["ALICE", "Alice", "aLiCe"])
def test_tombstone_is_case_insensitive(app, alice, variant):
    alice.post("/delete_account", json={"type": "soft", "password": "Password1!"})

    resp = _signup(app.test_client(), variant)

    assert resp.status_code == 200
    assert not _user_exists(variant)


def test_failed_login_does_not_tombstone(app, alice):
    resp = alice.post("/delete_account", json={"type": "soft", "password": "wrong"})
    assert resp.status_code == 403
    assert _user_exists("alice")
    assert _tombstones() == set()


def test_other_names_still_register(app, alice):
    alice.post("/delete_account", json={"type": "soft", "password": "Password1!"})

    resp = _signup(app.test_client(), "alicia")

    assert resp.status_code == 302
    assert _user_exists("alicia")


def test_rejected_registration_is_audited(app, alice):
    alice.post("/delete_account", json={"type": "soft", "password": "Password1!"})
    _signup(app.test_client(), "alice")

    with open(audit_mod.AUDIT_LOG, encoding="utf-8") as fh:
        log = fh.read()
    assert "account_create" in log
    assert "username_retired" in log


# ── The regression this fixes ─────────────────────────────────────────────────


@pytest.mark.parametrize("delete_type", ["soft", "hard"])
def test_stranger_cannot_inherit_a_deleted_accounts_dms(
    app, alice_and_bob, delete_type
):
    """End to end: bob's DM to alice must not reach whoever claims 'alice' next."""
    bob = _login(app, "bob")
    assert (
        bob.post(
            "/send/dm:alice:bob", data={"text": "the door code is 4417"}
        ).status_code
        == 200
    )
    alice_and_bob.post(
        "/delete_account", json={"type": delete_type, "password": "Password1!"}
    )

    stranger = app.test_client()
    assert _signup(stranger, "alice").status_code == 200  # refused
    assert not _user_exists("alice")
    # Never authenticated, so the DM stays out of reach.
    resp = stranger.get("/messages/dm:alice:bob")
    assert resp.status_code in (302, 401)
    assert b"4417" not in resp.data


# ── Backfill for servers upgraded from a version without tombstones ───────────


def test_backfill_retires_orphaned_dm_participants(isolated_dbs):
    _add_user(auth_mod.AUTH_DB, "bob")
    _seed_message(
        "dm:alice:bob"
    )  # alice deleted under the old code: no row, no tombstone
    _seed_message("dm:bob:carol:dave")  # group DM with two departed members

    assert auth_mod.backfill_username_tombstones() == 3
    assert _tombstones() == {"alice", "carol", "dave"}


def test_backfill_leaves_live_accounts_alone(isolated_dbs):
    _add_user(auth_mod.AUTH_DB, "alice")
    _add_user(auth_mod.AUTH_DB, "bob")
    _seed_message("dm:alice:bob")
    # Older versions accepted a mis-cased DM participant; "BOB" is the live bob.
    _seed_message("dm:BOB:alice")

    assert auth_mod.backfill_username_tombstones() == 0
    assert _tombstones() == set()


def test_backfill_ignores_public_and_private_channels(isolated_dbs):
    _seed_message("general", sender="ghost")
    _seed_message("private:7", sender="ghost")

    assert auth_mod.backfill_username_tombstones() == 0


def test_backfill_skips_reserved_and_malformed_names(isolated_dbs):
    _add_user(auth_mod.AUTH_DB, "bob")
    _seed_message("dm:bob:everyone")
    _seed_message("dm:bob:bad name")

    assert auth_mod.backfill_username_tombstones() == 0


def test_backfill_is_idempotent(isolated_dbs):
    _add_user(auth_mod.AUTH_DB, "bob")
    _seed_message("dm:alice:bob")

    assert auth_mod.backfill_username_tombstones() == 1
    assert auth_mod.backfill_username_tombstones() == 0
    assert _tombstones() == {"alice"}


def test_backfill_without_a_message_store_is_a_no_op(isolated_dbs):
    assert not common_mod.shared_db_path().exists()
    assert auth_mod.backfill_username_tombstones() == 0


def test_startup_backfill_blocks_reclaiming_an_old_name(isolated_dbs, caplog):
    _add_user(auth_mod.AUTH_DB, "bob")
    _seed_message("dm:alice:bob", content="the door code is 4417")

    from minimost import create_app

    with caplog.at_level(logging.WARNING):
        app = create_app()
    app.config.update(TESTING=True, CSRF_ENABLED=False, RATELIMIT_ENABLED=False)

    assert "Retired 1 username" in caplog.text
    assert _signup(app.test_client(), "alice").status_code == 200
    assert not _user_exists("alice")


def test_startup_backfill_failure_is_logged_not_fatal(
    isolated_dbs, monkeypatch, caplog
):
    def boom():
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(auth_mod, "backfill_username_tombstones", boom)

    from minimost import create_app

    with caplog.at_level(logging.ERROR):
        app = create_app()

    assert app is not None
    assert "Could not backfill deleted-username tombstones" in caplog.text
