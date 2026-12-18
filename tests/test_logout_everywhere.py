"""Tests for revoking sessions: "sign out everywhere", and the sign-out of other
sessions on a password change or reset."""

import os
import secrets
import sqlite3
import time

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


# ── Password change and reset ─────────────────────────────────────────────────


def _backdate_password(username):
    # Clear the minimum-age control so the change is allowed straight away.
    db = sqlite3.connect(auth_mod.AUTH_DB)
    db.execute(
        "UPDATE users SET password_set_ts = ? WHERE username = ?",
        (time.time() - 2 * 86400, username),
    )
    db.commit()
    db.close()


def _change_password(client):
    return client.post(
        "/change-password",
        data={
            "current_password": _PASSWORD,
            "new_password": "Password2!longer",
            "confirm_password": "Password2!longer",
        },
    )


def test_password_change_signs_out_other_sessions_only(app):
    laptop, phone = app.test_client(), app.test_client()
    _signup(laptop, "gina")
    _login(phone, "gina")
    _backdate_password("gina")

    assert _change_password(laptop).status_code == 200
    # The session that changed the password stays in...
    assert laptop.get("/channels").status_code == 200
    with laptop.session_transaction() as s:
        assert s["_epoch"] == _epoch("gina") == 1
    # ...every other one is out.
    resp = phone.get("/channels")
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/login")


def test_failed_password_change_signs_out_nobody(app):
    laptop, phone = app.test_client(), app.test_client()
    _signup(laptop, "hank")
    _login(phone, "hank")
    _backdate_password("hank")
    resp = laptop.post(
        "/change-password",
        data={
            "current_password": "wrong",
            "new_password": "Password2!longer",
            "confirm_password": "Password2!longer",
        },
    )
    assert resp.status_code == 400
    assert _epoch("hank") == 0
    assert phone.get("/channels").status_code == 200


def _insert_reset_token(username):
    token = secrets.token_urlsafe(32)
    db = sqlite3.connect(auth_mod.AUTH_DB)
    db.execute(
        "INSERT INTO password_reset_tokens (token, username, expires_ts, used)"
        " VALUES (?, ?, ?, 0)",
        (token, username, time.time() + 3600),
    )
    db.commit()
    db.close()
    return token


def test_password_reset_signs_out_every_session(app):
    laptop, phone = app.test_client(), app.test_client()
    _signup(laptop, "ivy")
    _login(phone, "ivy")
    token = _insert_reset_token("ivy")

    resp = app.test_client().post(
        "/reset-password/" + token,
        data={"password": "Password2!longer", "confirm_password": "Password2!longer"},
    )
    assert resp.status_code == 200
    assert _epoch("ivy") == 1
    for client in (laptop, phone):
        assert client.get("/channels").status_code == 302


def test_failed_password_reset_signs_out_nobody(app):
    laptop = app.test_client()
    _signup(laptop, "jack")
    token = _insert_reset_token("jack")
    app.test_client().post(
        "/reset-password/" + token,
        data={"password": "Password2!longer", "confirm_password": "mismatch"},
    )
    assert _epoch("jack") == 0
    assert laptop.get("/channels").status_code == 200


def test_login_page_explains_a_revoked_session(client):
    body = client.get("/login?logged_out=revoked").get_data(as_text=True)
    assert "your password was changed" in body
