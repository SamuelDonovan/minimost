"""Tests for "sign out everywhere": revoking every session an account holds."""

import os
import sqlite3

import minimost.auth as auth_mod

_PASSWORD = "Password1!longer"


def _signup(client, username):
    client.post(
        "/signup",
        data={
            "username": username,
            "password": _PASSWORD,
            "confirm_password": _PASSWORD,
        },
    )


def _login(client, username):
    client.post("/login", data={"username": username, "password": _PASSWORD})


def _epoch(username):
    db = sqlite3.connect(auth_mod.AUTH_DB)
    row = db.execute(
        "SELECT session_epoch FROM users WHERE username = ?", (username,)
    ).fetchone()
    db.close()
    return row[0]


def _audit_text():
    import minimost.audit as audit

    if not os.path.exists(audit.AUDIT_LOG):
        return ""
    with open(audit.AUDIT_LOG, encoding="utf-8") as fh:
        return fh.read()


def test_signs_out_every_session_including_this_one(app):
    laptop, phone = app.test_client(), app.test_client()
    _signup(laptop, "carol")
    _login(phone, "carol")
    assert phone.get("/channels").status_code == 200

    resp = laptop.post("/logout-everywhere")
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/login?logged_out=everywhere")
    with laptop.session_transaction() as s:
        assert "user" not in s

    # The other device's cookie is still validly signed, but revoked.
    resp = phone.get("/channels")
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/login")
    with phone.session_transaction() as s:
        assert "user" not in s
    text = _audit_text()
    assert "event=logout_everywhere" in text
    assert "event=session_revoked" in text


def test_logging_in_again_afterwards_works(app):
    laptop, phone = app.test_client(), app.test_client()
    _signup(laptop, "dave")
    laptop.post("/logout-everywhere")
    _login(laptop, "dave")
    assert laptop.get("/channels").status_code == 200
    _login(phone, "dave")
    assert phone.get("/channels").status_code == 200


def test_only_the_users_own_sessions_are_revoked(app):
    erin, frank = app.test_client(), app.test_client()
    _signup(erin, "erin")
    _signup(frank, "frank")
    erin.post("/logout-everywhere")
    assert _epoch("erin") == 1
    assert _epoch("frank") == 0
    assert frank.get("/channels").status_code == 200


def test_sessions_from_before_the_upgrade_are_kept(alice):
    # The alice fixture's session carries no _epoch, like one issued before this
    # feature shipped; it must not be logged out by the upgrade alone.
    assert alice.get("/channels").status_code == 200


def test_requires_login(client):
    resp = client.post("/logout-everywhere")
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/login")


def test_get_is_not_allowed(alice):
    # A GET would let another site sign a user out with a link or an image.
    assert alice.get("/logout-everywhere").status_code == 405
    assert _epoch("alice") == 0


def test_requires_csrf_token(app, alice):
    app.config["CSRF_ENABLED"] = True
    assert alice.post("/logout-everywhere").status_code == 403
    assert _epoch("alice") == 0


def test_marks_the_user_offline(alice):
    import minimost.presence as presence

    presence.update_presence("alice", "active")
    alice.post("/logout-everywhere")
    db = sqlite3.connect(presence.PRESENCE_DB)
    row = db.execute("SELECT state FROM presence WHERE user = 'alice'").fetchone()
    db.close()
    assert row[0] == "offline"


def test_login_page_says_every_session_ended(client):
    body = client.get("/login?logged_out=everywhere").get_data(as_text=True)
    assert "signed out everywhere" in body


def test_open_event_stream_ends_when_revoked(alice):
    import minimost.events as events

    with alice.session_transaction() as s:
        epoch = s.get("_epoch")
    alice.post("/logout-everywhere")
    frames = list(events._event_stream("alice", epoch, "", False, 0.0, False))
    # It ends on its own at once, rather than running out its lifetime.
    assert frames[-1] == "event: session_ended\ndata: {}\n\n"


def test_account_modal_offers_sign_out_everywhere(alice):
    body = alice.get("/").get_data(as_text=True)
    assert 'action="/logout-everywhere"' in body
