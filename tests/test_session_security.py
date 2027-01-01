"""Tests for session inactivity timeout and security response headers.

Covers ASD STIG APSC-DV-000070 (15-minute inactivity timeout) and the
defensive HTTP headers added for APSC-DV-002500 (clickjacking, MIME sniffing,
referrer/CSP).
"""

import re
import time
from pathlib import Path

import pytest

import minimost
from minimost import _PASSIVE_ENDPOINTS, _session_idle_seconds, _SESSION_IDLE_SECONDS


def _audit_text():
    import minimost.audit as audit
    import os

    if not os.path.exists(audit.AUDIT_LOG):
        return ""
    with open(audit.AUDIT_LOG, encoding="utf-8") as fh:
        return fh.read()


# --- Security headers -------------------------------------------------------


def test_security_headers_present_on_login(client):
    r = client.get("/login")
    assert r.headers.get("X-Frame-Options") == "DENY"
    assert r.headers.get("X-Content-Type-Options") == "nosniff"
    assert r.headers.get("Referrer-Policy") == "no-referrer"
    csp = r.headers.get("Content-Security-Policy", "")
    assert "frame-ancestors 'none'" in csp
    assert "default-src 'self'" in csp
    assert r.headers.get("Cross-Origin-Opener-Policy") == "same-origin"
    assert r.headers.get("Cross-Origin-Embedder-Policy") == "require-corp"
    assert r.headers.get("Cross-Origin-Resource-Policy") == "same-origin"
    perms = r.headers.get("Permissions-Policy", "")
    # Unused features locked off; the calling feature's devices scoped to self.
    assert "geolocation=()" in perms
    assert "camera=(self)" in perms


_PACKAGE = Path(minimost.__file__).parent
_MARKUP_SOURCES = sorted(
    [*_PACKAGE.glob("templates/*.html"), *_PACKAGE.glob("static/*.js")]
)


@pytest.mark.parametrize("path", ["/login", "/signup", "/about", "/no-such-page"])
def test_csp_allows_inline_code_only_by_nonce(client, path):
    r = client.get(path)
    csp = r.headers["Content-Security-Policy"]
    assert "unsafe-inline" not in csp
    nonces = set(re.findall(r"<(?:script|style) nonce=\"([^\"]+)\"", r.get_data(True)))
    assert len(nonces) == 1
    nonce = nonces.pop()
    assert f"script-src 'self' 'nonce-{nonce}'" in csp
    assert f"style-src 'self' 'nonce-{nonce}'" in csp


def test_csp_nonce_changes_with_every_response(client):
    policies = {
        client.get("/login").headers["Content-Security-Policy"] for _ in range(3)
    }
    assert len(policies) == 3


@pytest.mark.parametrize("source", _MARKUP_SOURCES, ids=lambda p: p.name)
def test_markup_has_nothing_the_csp_would_block(source):
    text = source.read_text(encoding="utf-8")
    assert not re.search(r"<(script|style)>", text), "inline element without a nonce"
    assert not re.search(r"<[^<>]*\son[a-z]+=[\"']", text), "inline event handler"
    assert not re.search(r"<[^<>]*\sstyle=[\"']", text), "inline style attribute"


def test_pages_are_not_cached_but_static_files_are(client):
    assert client.get("/login").headers["Cache-Control"] == "no-store"
    static = client.get("/static/favicon.svg").headers["Cache-Control"]
    assert "no-store" not in static


def test_security_headers_present_on_authenticated_json(alice):
    r = alice.get("/channels")
    assert r.status_code == 200
    assert r.headers.get("X-Frame-Options") == "DENY"
    assert "Content-Security-Policy" in r.headers


def test_hsts_absent_when_tls_skipped(client):
    # conftest sets MINIMOST_SKIP_TLS=1, so HSTS must not be advertised (it would
    # otherwise pin browsers to HTTPS against a plain-HTTP/proxy deployment).
    assert "Strict-Transport-Security" not in client.get("/login").headers


# --- Inactivity timeout -----------------------------------------------------


def test_idle_session_is_terminated_and_audited(alice):
    # Pin a short window so the test is independent of the shipped default.
    alice.application.config["SESSION_IDLE_SECONDS"] = 15 * 60
    with alice.session_transaction() as s:
        s["_last_active"] = time.time() - (15 * 60 + 5)
    r = alice.get("/channels")
    assert r.status_code == 302
    assert r.headers["Location"].endswith("/login")
    with alice.session_transaction() as s:
        assert "user" not in s
    assert "event=session_timeout" in _audit_text()


def test_active_session_within_window_is_not_terminated(alice):
    alice.application.config["SESSION_IDLE_SECONDS"] = 15 * 60
    with alice.session_transaction() as s:
        s["_last_active"] = time.time() - 60  # one minute ago: well inside window
    r = alice.get("/channels")
    assert r.status_code == 200


def test_user_interaction_refreshes_the_timer(alice):
    old = time.time() - 120
    with alice.session_transaction() as s:
        s["_last_active"] = old
    alice.get("/channels")  # an active (non-passive) endpoint
    with alice.session_transaction() as s:
        assert s["_last_active"] > old


def test_shipped_default_idle_window_is_two_weeks(client):
    # The bundled settings.json ships a 2-week default for usability (outside the
    # STIG band by design — set session_idle_minutes to 15 for APSC-DV-000070).
    assert _session_idle_seconds() == 14 * 24 * 60 * 60
    assert client.application.config["SESSION_IDLE_SECONDS"] == 14 * 24 * 60 * 60


def test_fallback_constant_is_the_stig_baseline():
    # If settings.json is ever unreadable the timeout fails closed to 15 minutes.
    assert _SESSION_IDLE_SECONDS == 15 * 60


def test_idle_timeout_respects_configured_window(app, alice):
    # The window is read live from config, so a longer setting keeps an
    # otherwise-stale session alive.
    app.config["SESSION_IDLE_SECONDS"] = 3600  # one hour
    c = app.test_client()
    with c.session_transaction() as s:
        s["user"] = "alice"
        s["_last_active"] = time.time() - (16 * 60)  # 16 min: inside the hour
    assert c.get("/channels").status_code == 200


def test_zero_minutes_disables_idle_timeout_in_reader(tmp_path, monkeypatch):
    import json
    import minimost

    settings = tmp_path / "settings.json"
    settings.write_text(json.dumps({"session_idle_minutes": 0}))
    monkeypatch.setattr(minimost, "_SETTINGS_FILE", settings)
    assert _session_idle_seconds() == 0
    # Any non-positive value disables it, too.
    settings.write_text(json.dumps({"session_idle_minutes": -5}))
    assert _session_idle_seconds() == 0


def test_disabled_idle_timeout_never_logs_out(app, alice):
    # session_idle_minutes=0 -> SESSION_IDLE_SECONDS=0: a session idle for a year
    # must survive and must not emit a session_timeout audit record.
    app.config["SESSION_IDLE_SECONDS"] = 0
    before = _audit_text()
    c = app.test_client()
    with c.session_transaction() as s:
        s["user"] = "alice"
        s["_last_active"] = time.time() - 365 * 24 * 3600
    assert c.get("/channels").status_code == 200
    with c.session_transaction() as s:
        assert s.get("user") == "alice"
    assert _audit_text() == before  # no new audit records


def test_background_poll_does_not_refresh_the_timer(alice):
    # /online_users is a passive poller; hitting it must not extend the session,
    # or an unattended-but-open tab would never time out.
    assert "chat.online_users" in _PASSIVE_ENDPOINTS
    marker = time.time() - 120
    with alice.session_transaction() as s:
        s["_last_active"] = marker
    alice.get("/online_users")
    with alice.session_transaction() as s:
        assert s["_last_active"] == marker


# --- Session ID rotation / fixation (APSC-DV-002250) ------------------------


def _signup(client, username, password="Password1!longer"):
    client.post(
        "/signup",
        data={"username": username, "password": password, "confirm_password": password},
    )


def test_login_regenerates_session_and_drops_fixed_session(client):
    _signup(client, "carol")
    client.get("/logout")
    # An attacker fixes a session value and a known session id in the browser.
    with client.session_transaction() as s:
        s["planted"] = "evil"
        s["_sid"] = "attacker-known-sid"
    client.post("/login", data={"username": "carol", "password": "Password1!longer"})
    with client.session_transaction() as s:
        assert s.get("user") == "carol"
        assert "planted" not in s  # the fixed session was discarded
        assert s.get("_sid") not in (None, "attacker-known-sid")  # regenerated


def test_login_uses_a_fresh_session_id_each_time(client):
    _signup(client, "dave")
    client.get("/logout")
    client.post("/login", data={"username": "dave", "password": "Password1!longer"})
    with client.session_transaction() as s:
        first = s["_sid"]
    client.get("/logout")
    client.post("/login", data={"username": "dave", "password": "Password1!longer"})
    with client.session_transaction() as s:
        assert s["_sid"] != first


def test_password_change_rotates_session_id_but_stays_logged_in(client):
    import sqlite3
    import time as _time

    import minimost.auth as auth_mod

    _signup(client, "erin")  # signup logs the user in
    # Backdate the password so the change is not refused by the minimum-age
    # control (APSC-DV-001990); this test is about session-id rotation, not age.
    db = sqlite3.connect(auth_mod.AUTH_DB)
    db.execute(
        "UPDATE users SET password_set_ts = ? WHERE username = 'erin'",
        (_time.time() - 2 * 86400,),
    )
    db.commit()
    db.close()
    with client.session_transaction() as s:
        before = s["_sid"]
    resp = client.post(
        "/change-password",
        data={
            "current_password": "Password1!longer",
            "new_password": "Password2!longer",
            "confirm_password": "Password2!longer",
        },
    )
    assert resp.status_code == 200
    with client.session_transaction() as s:
        assert s.get("user") == "erin"  # still authenticated
        assert s["_sid"] != before  # identifier rotated
