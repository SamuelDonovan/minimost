"""Tests for returning to a meeting link after signing in."""

import time

import pytest

from tests.conftest import _add_user

MEET = "/meet/abc_DEF-123"
PASSWORD = "Password1!longer"


@pytest.fixture
def visitor(client):
    """A signed-out client, with an account called alice to sign in to."""
    import minimost.auth as auth_mod

    _add_user(auth_mod.AUTH_DB, "alice", PASSWORD)
    return client


def _login(client, password=PASSWORD):
    return client.post("/login", data={"username": "alice", "password": password})


def _signup(client):
    return client.post(
        "/signup",
        data={
            "username": "newcomer",
            "password": PASSWORD,
            "confirm_password": PASSWORD,
        },
    )


def _open(client, path=MEET):
    resp = client.get(path)
    assert resp.status_code == 302
    # Nothing about the destination travels in the URL.
    assert resp.location == "/login"


def test_login_returns_to_the_meeting_once(visitor):
    _open(visitor)
    assert _login(visitor).location == MEET
    with visitor.session_transaction() as sess:
        assert "_pending_path" not in sess
    visitor.get("/logout")
    assert _login(visitor).location == "/"


def test_signup_returns_to_the_meeting(visitor):
    _open(visitor)
    visitor.get("/login")
    visitor.get("/signup")
    assert _signup(visitor).location == MEET


def test_failed_login_keeps_the_destination(visitor):
    _open(visitor)
    assert _login(visitor, "wrong").status_code == 200
    assert _login(visitor).location == MEET


def test_saved_path_expires(visitor):
    _open(visitor)
    with visitor.session_transaction() as sess:
        sess["_pending_path"] = [MEET, time.time() - 15 * 60 - 1]
    assert _login(visitor).location == "/"


def test_idle_timeout_returns_to_the_meeting(visitor):
    _login(visitor)
    visitor.application.config["SESSION_IDLE_SECONDS"] = 60
    with visitor.session_transaction() as sess:
        sess["_last_active"] = time.time() - 120
    _open(visitor)
    assert _login(visitor).location == MEET


def test_revoked_session_returns_to_the_meeting(visitor):
    _login(visitor)
    with visitor.session_transaction() as sess:
        sess["_epoch"] = 99
    _open(visitor)
    assert _login(visitor).location == MEET


@pytest.mark.parametrize(
    "path", ["/", "/channels", "/meetings", "/meet/a%0d%0ab", "/meet/" + "a" * 200]
)
def test_other_pages_still_land_on_the_app(visitor, path):
    _open(visitor, path)
    assert _login(visitor).location == "/"


def test_only_a_get_is_remembered(visitor):
    visitor.post(MEET + "/join")
    visitor.post("/meetings")
    assert _login(visitor).location == "/"
