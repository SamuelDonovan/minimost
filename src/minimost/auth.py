"""
minimost.auth
=============

Authentication routes, password utilities, and access-control decorator.

This module handles everything related to user identity:

* **Registration** (``/signup``) — validates and stores new user credentials,
  creates the user's SQLite database, and seeds it with public channel history
  so a new user is not greeted by an empty chat.

* **Login** (``/login``) — verifies credentials and establishes a Flask session.

* **Logout** (``/logout``) — marks the user as offline and clears the session.

* **Sign out everywhere** (``/logout-everywhere``) — revokes every session the
  user holds, on any device or browser, including the current one.

* **:func:`login_required`** — a decorator applied to every route that requires
  an authenticated session.

Module-level attributes
-----------------------
AUTH_DB : str
    Absolute path to the shared ``auth.db`` SQLite file that holds all user
    credentials.

auth_bp : flask.Blueprint
    The Flask Blueprint for all authentication routes.  Registered in
    :func:`minimost.create_app`.

_USERNAME_RE : re.Pattern
    Compiled regular expression that a username must fully match:
    ``[A-Za-z0-9_\\-]{1,32}``.
"""

# From the python standard library
import json
import re
import secrets
from functools import wraps
import sqlite3
import time
from pathlib import Path
from typing import Optional

# From Flask
from flask import session, redirect, request, render_template, Blueprint
from werkzeug.security import generate_password_hash, check_password_hash

# Local Imports
from . import audit
from . import common
from . import presence
from . import ratelimit

from .paths import data_dir, settings_file

AUTH_DB = str(data_dir() / "auth.db")

_USERNAME_RE = re.compile(r"[A-Za-z0-9_\-]{1,32}")

# Usernames that nobody may register because the app gives them special
# meaning: "minimost" and "system" are the system author, "everyone" and "here" are the
# channel-wide @-mention keywords, and "deleteduser" shadows the "Deleted User"
# author used for soft-deleted accounts.  Compared case-insensitively.
_RESERVED_USERNAMES = {"minimost", "system", "everyone", "here", "deleteduser"}

_WAL = "PRAGMA journal_mode=WAL"
_RESET_PW_TEMPLATE = "reset_password.html"
_SIGNUP_TEMPLATE = "signup.html"
_LOGIN_TEMPLATE = "login.html"
_ABOUT_TEMPLATE = "about.html"

# settings.json in the data root (the bundled one in a source checkout); see
# minimost.paths.settings_file.
_SETTINGS_FILE = settings_file()
_DEFAULT_MAX_LOGIN_ATTEMPTS = 5
_DEFAULT_LOCKOUT_MINUTES = 15

# Password-policy defaults (ASD STIG APSC-DV-001940 family).  These are the
# DoD-compliant values shipped in settings.json; an operator can override any of
# them there.  A value of ``0`` disables the corresponding control (history
# reuse check, minimum age, or maximum age) the same way ``max_login_attempts``
# of ``0`` disables lockout.
_DEFAULT_PASSWORD_MIN_LENGTH = 15  # APSC-DV-001955
_DEFAULT_PASSWORD_HISTORY = 5  # APSC-DV-001980
_DEFAULT_PASSWORD_MIN_AGE_HOURS = 24  # APSC-DV-001990
_DEFAULT_PASSWORD_MAX_AGE_DAYS = 60  # APSC-DV-002000

# Upper bound on password length.  Enforced at signup/reset and guarded at login
# so an attacker cannot force the server to hash a huge string (PBKDF2 cost
# scales with input length).
_MAX_PASSWORD_LEN = 1024

# Where a signed-out visitor to a meeting or message link is sent once they are signed in.
# Only a path of exactly these shapes is ever remembered, so what is stored can
# never lead off the site.
_PENDING_KEY = "_pending_path"
_PENDING_PATH_RE = re.compile(r"/meet/[\w-]{1,128}|/m/\d{1,20}", re.ASCII)
_PENDING_SECONDS = 15 * 60

auth_bp = Blueprint("auth", __name__)


def _lockout_settings() -> tuple:
    """Return ``(max_attempts, lockout_seconds)`` for account lockout.

    Reads ``max_login_attempts`` and ``lockout_duration_minutes`` from
    ``settings.json`` on each call, so changes take effect without a restart.
    A ``max_login_attempts`` of ``0`` (or any non-positive value) **disables**
    lockout entirely.  Missing, malformed, or invalid values fall back to the
    built-in defaults (``5`` attempts, ``15`` minutes).

    :returns: ``(max_attempts, lockout_seconds)`` — the number of consecutive
        failed attempts allowed before locking, and the lockout duration in
        seconds.
    :rtype: tuple[int, int]
    """
    max_attempts = _DEFAULT_MAX_LOGIN_ATTEMPTS
    minutes = _DEFAULT_LOCKOUT_MINUTES
    try:
        data = json.loads(_SETTINGS_FILE.read_text())
        value = data.get("max_login_attempts")
        if isinstance(value, int) and not isinstance(value, bool):
            max_attempts = value
        duration = data.get("lockout_duration_minutes")
        if (
            isinstance(duration, (int, float))
            and not isinstance(duration, bool)
            and duration > 0
        ):
            minutes = duration
    except (OSError, json.JSONDecodeError):
        pass
    return max_attempts, int(minutes * 60)


def _password_policy() -> dict:
    """Return the password-policy knobs, read from ``settings.json`` each call.

    Reading on every call means an operator's edits take effect without a
    restart, matching :func:`_lockout_settings`.  Missing, malformed, or
    out-of-range values fall back to the DoD-compliant defaults
    (see the ``_DEFAULT_PASSWORD_*`` constants).  ``bool`` is rejected
    explicitly because ``True``/``False`` are ``int`` instances in Python.

    A non-positive ``history_count``, ``min_age_seconds``, or ``max_age_seconds``
    **disables** that individual control.  ``min_length`` always keeps at least
    the built-in default — it cannot be configured below the STIG minimum, only
    above it — so a misconfiguration can never weaken the length requirement.

    :returns: ``{"min_length", "history_count", "min_age_seconds",
        "max_age_seconds"}``.
    :rtype: dict
    """
    min_length = _DEFAULT_PASSWORD_MIN_LENGTH
    history = _DEFAULT_PASSWORD_HISTORY
    min_age_hours = _DEFAULT_PASSWORD_MIN_AGE_HOURS
    max_age_days = _DEFAULT_PASSWORD_MAX_AGE_DAYS
    try:
        data = json.loads(_SETTINGS_FILE.read_text())

        def _num(key, default):
            value = data.get(key)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                return value
            return default

        # Length may only be raised above the compliant floor, never lowered.
        configured_len = _num("password_min_length", min_length)
        min_length = max(min_length, int(configured_len))
        history = int(_num("password_history_count", history))
        min_age_hours = _num("password_min_age_hours", min_age_hours)
        max_age_days = _num("password_max_age_days", max_age_days)
    except (OSError, json.JSONDecodeError):
        pass
    return {
        "min_length": min_length,
        "history_count": max(0, history),
        "min_age_seconds": int(max(0, min_age_hours) * 3600),
        "max_age_seconds": int(max(0, max_age_days) * 86400),
    }


def _reuse_message(count: int) -> str:
    """Return the error shown when a new password repeats a recent one."""
    generations = "password" if count == 1 else f"{count} passwords"
    return f"New password must not match any of your last {generations}."


def _min_age_message(seconds_remaining) -> str:
    """Return the error shown when a password is changed before its minimum age.

    :param seconds_remaining: Seconds left before a change is permitted; the
        message rounds up to whole hours (a minimum of ``1`` is always shown).
    """
    hours = max(1, int((seconds_remaining + 3599) // 3600))
    unit = "hour" if hours == 1 else "hours"
    return (
        "Your password was changed too recently. " f"Try again in about {hours} {unit}."
    )


def _lockout_message(minutes) -> str:
    """Return the user-facing error shown while an account is locked out.

    :param minutes: Whole minutes remaining in the lockout (rounded up; a
        minimum of ``1`` is always shown).
    :returns: A human-readable lockout message.
    :rtype: str
    """
    minutes = max(1, int(minutes))
    unit = "minute" if minutes == 1 else "minutes"
    return (
        "Account locked due to too many failed login attempts. "
        f"Try again in {minutes} {unit}."
    )


def hash_password(password: str) -> str:
    """Hash a plaintext password using PBKDF2.

    Delegates to :func:`werkzeug.security.generate_password_hash`, which
    applies a random salt and uses PBKDF2-HMAC-SHA256 by default.  The
    returned string is suitable for storage in ``auth.db`` and can be
    verified with :func:`werkzeug.security.check_password_hash`.

    :param password: The plaintext password to hash.
    :type password: str
    :returns: A Werkzeug-format hash string that encodes the algorithm,
        iterations, salt, and digest.
    :rtype: str

    Example::

        hashed = hash_password("S3cr3t!")
        assert check_password_hash(hashed, "S3cr3t!")
    """
    return generate_password_hash(password)


def _start_authenticated_session(username: str) -> None:
    """Establish a fresh authenticated session for *username*.

    Any pre-existing session is cleared first, so a session an attacker may have
    fixed in the victim's browser is discarded rather than inherited, and a new
    session identifier (``_sid``) is minted. Regenerating the identifier on
    authentication is the session-fixation defence required by ASD STIG
    APSC-DV-002250. The inactivity clock is also seeded here (see
    :func:`minimost._enforce_idle_timeout`), and the account's current session
    epoch recorded (see :func:`session_epoch`).

    :param username: The canonical username that just authenticated.
    """
    session.clear()
    session["user"] = username
    session["_sid"] = secrets.token_hex(32)
    session["_epoch"] = session_epoch(username)
    session.permanent = True
    session["_last_active"] = time.time()


def session_epoch(username: str) -> Optional[int]:
    """Return *username*'s current session epoch.

    Sessions are signed cookies, so the server cannot delete one it has issued.
    Instead every session records the epoch it was issued under
    (``session["_epoch"]``) and :func:`session_is_current` rejects any whose
    epoch is no longer the account's; :func:`logout_everywhere` bumps the epoch
    to revoke them all at once.

    :param username: The canonical username.
    :returns: The epoch, ``0`` if the account has never signed out everywhere,
        or ``None`` if there is no such account.
    :rtype: int or None
    """
    # Runs on every authenticated request, so it skips the WAL pragma the other
    # helpers send: journal mode is persistent, set once by init_auth_db.
    db = common.connect(AUTH_DB)
    try:
        row = db.execute(
            "SELECT session_epoch FROM users WHERE username = ?", (username,)
        ).fetchone()
    finally:
        db.close()
    return row[0] if row else None


def session_is_current(username: str, epoch) -> bool:
    """Whether a session for *username* issued under *epoch* is still valid.

    A deleted account has no epoch to match, so its sessions are never valid.

    :param username: The session's user.
    :param epoch: The session's ``_epoch`` value (``None`` counts as ``0``).
    :rtype: bool
    """
    return (epoch or 0) == session_epoch(username)


def _bump_session_epoch(db, username: str) -> int:
    """Revoke every session *username* holds, in *db*'s open transaction.

    Increments the account's session epoch, so every session issued under the
    old one is rejected on its next request (see :func:`session_is_current`).
    The caller commits — in the same transaction as the change that warrants
    it, so a password is never changed without the old sessions ending — and
    then calls :func:`minimost.presence.bump_event_signal` so open event
    streams notice at once.

    :param db: An open ``auth.db`` connection.
    :param username: The canonical username.
    :returns: The new epoch.
    :rtype: int
    """
    db.execute(
        "UPDATE users SET session_epoch = session_epoch + 1 WHERE username = ?",
        (username,),
    )
    row = db.execute(
        "SELECT session_epoch FROM users WHERE username = ?", (username,)
    ).fetchone()
    return row[0] if row else 0


def _rotate_session_id() -> None:
    """Regenerate the current session's identifier (ASD STIG APSC-DV-002250).

    Called after a credential change so the session is not the same identifier
    that existed before the change. The session is *not* cleared (the user stays
    logged in) and the CSRF token is left in place so a still-open page keeps
    working.
    """
    session["_sid"] = secrets.token_hex(32)


def _seed_channel_history(_new_user: str) -> None:
    """No-op retained for backwards compatibility.

    Messages now live in a single shared database, so a newly registered user
    can already see the full public-channel history the instant their account
    exists — there is nothing to copy. This stub remains only so existing
    callers and imports keep working.

    :param _new_user: Ignored.
    :returns: None
    """


def redirect_to_login():
    """Send a visitor without a valid session to ``/login``.

    When they were opening a meeting or message link, the path is kept in the signed
    session so that :func:`_take_pending_path` can return them to it.  A
    ``next`` query parameter would have to be checked against open redirects
    and would be lost when somebody follows the link from the login page to
    signup; the session has neither problem.

    Callers ending an old session must clear it *before* calling this.

    :returns: A redirect to ``/login``.
    :rtype: flask.Response
    """
    if request.method == "GET" and _PENDING_PATH_RE.fullmatch(request.path):
        session[_PENDING_KEY] = [request.path, time.time()]
    return redirect("/login")


def _take_pending_path() -> str:
    """Return where to go after signing in, and forget it.

    Must run before :func:`_start_authenticated_session`, which clears the
    session.

    :returns: The path saved by :func:`redirect_to_login` within the
        last 15 minutes, or ``"/"``.
    :rtype: str
    """
    path, saved_ts = session.pop(_PENDING_KEY, None) or ("/", 0)
    return path if time.time() - saved_ts <= _PENDING_SECONDS else "/"


def login_required(fn):
    """Decorator that enforces an authenticated Flask session.

    Wraps a Flask view function so that unauthenticated requests are
    redirected to ``/login`` instead of executing the view.  The session
    key ``"user"`` is set by the :func:`login` route upon successful
    authentication.

    This decorator preserves the wrapped function's name and docstring via
    :func:`functools.wraps`, which is required for Flask's endpoint
    registration to work correctly when multiple routes use the decorator.

    :param fn: The Flask view function to protect.
    :type fn: callable
    :returns: A wrapped view function that checks for ``session["user"]``
        before calling *fn*.
    :rtype: callable

    Example::

        @chat_bp.route("/messages/<channel>")
        @login_required
        def messages(channel):
            ...
    """

    @wraps(fn)
    def wrapper(*args, **kwargs):
        if "user" not in session:
            return redirect_to_login()
        return fn(*args, **kwargs)

    return wrapper


@auth_bp.route("/login", methods=["GET"])
def login():
    """Render the login page.

    Routes: ``GET /login``

    When the request carries ``?logged_out=1`` (set by the :func:`logout`
    redirect) the template shows an explicit confirmation that the session was
    terminated — the logoff message required by ASD STIG APSC-DV-000100.
    ``?logged_out=everywhere`` (from :func:`logout_everywhere`) says that every
    session was; ``?logged_out=revoked`` (sent by a tab whose session was
    revoked elsewhere) says it ended by a password change or signing out
    everywhere.

    :returns: A rendered ``login.html`` template.
    :rtype: flask.Response
    """
    if "user" in session:
        return redirect("/")
    return render_template(_LOGIN_TEMPLATE, logged_out=request.args.get("logged_out"))


@auth_bp.route("/about", methods=["GET"])
def about():
    """Render the "What is MiniMost?" marketing page.

    Routes: ``GET /about``

    A public, login-free page that explains what MiniMost is and pitches
    visitors on creating an account.  Linked from the login page.

    :returns: A rendered ``about.html`` template.
    :rtype: flask.Response
    """
    return render_template(_ABOUT_TEMPLATE)


def _count_attempt(db, canonical: str, max_attempts: int, lockout_seconds, now):
    """Count a sign-in as failed before its password is checked.

    The attempt that reaches ``max_attempts`` locks the account for
    ``lockout_seconds``. Counting first, in one statement, is what makes the
    limit hold for guesses sent at the same moment: counted afterwards, all of
    them had their password checked before any was. A correct password clears
    the count, and the lock if this set it.

    :returns: Whether the password may be checked.
    """
    allowed = db.execute(
        "UPDATE users SET"
        " lockout_until = CASE WHEN COALESCE(failed_attempts, 0) + 1 >= :max"
        "   THEN :until END,"
        " failed_attempts = CASE WHEN COALESCE(failed_attempts, 0) + 1 >= :max"
        "   THEN 0 ELSE COALESCE(failed_attempts, 0) + 1 END"
        " WHERE username = :user AND COALESCE(lockout_until, 0) <= :now",
        {
            "max": max_attempts,
            "until": now + lockout_seconds,
            "user": canonical,
            "now": now,
        },
    ).rowcount
    db.commit()
    return bool(allowed)


def _handle_failed_login(
    db,
    row,
    canonical: str,
    username: str,
    locked: bool,
    lockout_seconds: float,
):
    """Record a failed login attempt and render the generic error response.

    :func:`_count_attempt` has already counted it, and *locked* says whether
    that locked the account. Every attempt is written to the audit trail, including
    those against a non-existent account (``row`` is None) so credential-guessing
    stays visible; the username is recorded as typed and no password is logged.
    Closes *db* before returning.

    :returns: A rendered ``login.html`` response.
    :rtype: flask.Response
    """
    if locked:
        db.close()
        audit.login_failure(canonical)
        audit.account_lockout(canonical)
        return render_template(
            _LOGIN_TEMPLATE,
            error=_lockout_message(lockout_seconds // 60),
            username=username,
        )
    db.close()
    audit.login_failure(username if not row else canonical)
    # Brute force is bounded two ways without parking a worker thread on a sleep:
    # per-IP request rate limiting on this route (the ``@rate_limit("login")``
    # decorator) caps how fast an attacker can guess, and per-account lockout
    # (above) disables a targeted account after ``max_login_attempts`` failures.
    return render_template(
        _LOGIN_TEMPLATE, error="Invalid credentials", username=username
    )


@auth_bp.route("/login", methods=["POST"])
@ratelimit.rate_limit(
    "login",
    by="ip",
    # A login POST is a full-page navigation, so surface the limit as the page's
    # normal inline error rather than replacing it with a raw 429 body.
    on_limit=lambda retry: (
        render_template(_LOGIN_TEMPLATE, error=ratelimit.rate_limit_message(retry)),
        429,
        {"Retry-After": str(retry)},
    ),
)
def login_post():
    """Authenticate a user from the login form.

    Reads ``username`` and ``password`` from the form, looks up the stored
    hash in ``auth.db``, and verifies it with
    :func:`werkzeug.security.check_password_hash`.

    On success:

    * Sets ``session["user"]`` to the authenticated username.
    * Calls :func:`minimost.common.init_user_db` to ensure the user's
      database exists (relevant after a manual ``users/`` directory wipe).
    * Redirects to ``/`` (the main chat interface), or to the meeting link
      the visitor was opening (see :func:`redirect_to_login`).

    On failure:

    * Re-renders ``login.html`` with a generic ``"Invalid credentials"``
      error (username and password failures are intentionally
      indistinguishable).

    **Brute-force defence:** this route is rate limited per client IP (see
    :func:`minimost.ratelimit.rate_limit`), which bounds how fast credentials
    can be guessed without parking a worker thread on a delay.

    **Account lockout:** consecutive failed attempts against an existing
    account are counted in ``users.failed_attempts``.  Once they reach
    ``max_login_attempts`` (from ``settings.json``) the account is locked for
    ``lockout_duration_minutes`` by setting ``users.lockout_until``; further
    logins are rejected — without checking the password — until that time
    passes.  A successful login clears the counter.  Setting
    ``max_login_attempts`` to ``0`` disables the feature.  See
    :func:`_lockout_settings`.

    Routes: ``POST /login``

    :returns: A rendered ``login.html`` template on failure, or a redirect
        to ``/`` on success.
    :rtype: flask.Response
    """
    username = request.form["username"].strip()
    password = request.form["password"]

    # No valid password can exceed this (enforced at signup/reset); reject an
    # oversized one cheaply rather than spending CPU hashing it.
    if len(password) > _MAX_PASSWORD_LEN:
        return render_template(
            _LOGIN_TEMPLATE, error="Invalid credentials", username=username
        )

    max_attempts, lockout_seconds = _lockout_settings()
    lockout_enabled = max_attempts > 0
    now = time.time()

    db = common.connect(AUTH_DB)
    db.execute(_WAL)
    # Username matching is case-insensitive; ``canonical`` is the stored spelling
    # used for the session and every follow-up query so per-user DB paths and
    # cross-references stay consistent regardless of the case the user typed.
    row = db.execute(
        "SELECT username, password_hash, failed_attempts, lockout_until,"
        " password_set_ts FROM users WHERE username = ? COLLATE NOCASE",
        (username,),
    ).fetchone()
    canonical = row[0] if row else username

    # Account currently locked — reject without checking the password.
    if (
        row
        and lockout_enabled
        and not _count_attempt(db, canonical, max_attempts, lockout_seconds, now)
    ):
        until = db.execute(
            "SELECT lockout_until FROM users WHERE username = ?", (canonical,)
        ).fetchone()
        db.close()
        left = (until[0] or now) - now if until else 0
        remaining = int(left // 60) + 1
        audit.login_failure(canonical, detail="account locked")
        return render_template(
            _LOGIN_TEMPLATE, error=_lockout_message(remaining), username=username
        )

    if not row or not check_password_hash(row[1], password):
        locked = False
        if row and lockout_enabled:
            until = db.execute(
                "SELECT lockout_until FROM users WHERE username = ?", (canonical,)
            ).fetchone()
            # Only if it was this attempt: others may have been made meanwhile.
            locked = bool(until and until[0] == now + lockout_seconds)
        return _handle_failed_login(
            db, row, canonical, username, locked, lockout_seconds
        )

    # Success — clear any recorded failed-attempt / lockout state.
    if lockout_enabled or row[2] or row[3]:
        db.execute(
            "UPDATE users SET failed_attempts = 0, lockout_until = NULL"
            " WHERE username = ?",
            (canonical,),
        )
        db.commit()
    db.close()

    # Maximum password age (APSC-DV-002000): a correct password that is older
    # than the configured limit may not be used. The credentials verified above,
    # so we refuse the login (no session established) and direct the user to the
    # admin-mediated reset flow — the same recovery path the forgot-password page
    # describes. Accounts predating the feature were backfilled with a fresh
    # timestamp, so this only fires once a password genuinely ages out.
    max_age = _password_policy()["max_age_seconds"]
    password_set_ts = row[4]
    if max_age and password_set_ts and (now - password_set_ts) > max_age:
        audit.password_expired(canonical)
        return render_template(
            _LOGIN_TEMPLATE,
            error=(
                "Your password has expired. Ask an administrator to reset it "
                "(minimost reset-password)."
            ),
            username=username,
        )

    # Establish a fresh session (regenerating the session identifier defeats
    # session fixation) and seed the inactivity clock.
    destination = _take_pending_path()
    _start_authenticated_session(canonical)
    common.init_user_db(canonical)
    presence.update_presence(canonical, "active")
    audit.login_success(canonical)
    return redirect(destination)


@auth_bp.route("/logout", methods=["GET"])
@login_required
def logout():
    """Log the current user out and redirect to the login page.

    Sets the user's presence state to ``"offline"`` in ``presence.db`` via
    :func:`minimost.presence.update_presence` and clears any manual presence
    override, then clears the Flask session and redirects to
    ``/login?logged_out=1`` so the login page can show an explicit logoff
    confirmation (ASD STIG APSC-DV-000100).

    Route: ``GET /logout``

    :returns: A redirect response to ``/login?logged_out=1``.
    :rtype: flask.Response
    """
    user = session["user"]
    presence.update_presence(user, "offline")
    presence.set_override(user, None)
    session.clear()
    audit.logout(user)
    return redirect("/login?logged_out=1")


@auth_bp.route("/logout-everywhere", methods=["POST"])
@login_required
def logout_everywhere():
    """Sign the current user out of every session, on every device.

    Bumps the account's session epoch, which invalidates every session issued
    before now — the next request any of them makes is sent to ``/login`` (see
    :func:`minimost._enforce_session_epoch`), and any open live-update stream
    ends itself (see :mod:`minimost.events`). The current session is cleared
    too, and the user is marked offline.

    A POST (with the CSRF token the auth blueprint requires) rather than a GET
    like :func:`logout`, so another site cannot sign a user out of everything
    with a link or an image.

    Route: ``POST /logout-everywhere``

    :returns: A redirect response to ``/login?logged_out=everywhere``.
    :rtype: flask.Response
    """
    user = session["user"]
    db = common.connect(AUTH_DB)
    db.execute(_WAL)
    _bump_session_epoch(db, user)
    db.commit()
    db.close()
    # Imported here because calls imports this module at load time.
    from .calls import leave_all_calls

    leave_all_calls(user)
    presence.update_presence(user, "offline")
    presence.set_override(user, None)
    session.clear()
    audit.logout_everywhere(user)
    # Wake held-open event streams so the user's other tabs notice now rather
    # than at their next request.
    presence.bump_event_signal()
    return redirect("/login?logged_out=everywhere")


def _validate_password(password: str):
    """Return an error string if *password* fails the strength rules, else ``None``.

    Shared by signup and password reset so the rules stay in one place.  The
    complexity rules implement the ASD STIG APSC-DV-001940 family: a minimum
    length of ``password_min_length`` (default ``15`` — APSC-DV-001955) and at
    least one lowercase (APSC-DV-001960), uppercase, digit, and special
    character.

    :param password: The submitted password.
    :returns: A human-readable error message, or ``None`` if all rules pass.
    :rtype: str or None
    """
    min_length = _password_policy()["min_length"]
    if len(password) < min_length:
        return f"Password must be at least {min_length} characters"
    if len(password) > _MAX_PASSWORD_LEN:
        return f"Password must be at most {_MAX_PASSWORD_LEN} characters"
    if not re.search(r"\d", password):
        return "Password must contain at least one number"
    if not re.search(r"[A-Z]", password):
        return "Password must contain at least one uppercase letter"
    if not re.search(r"[a-z]", password):
        return "Password must contain at least one lowercase letter"
    if not re.search(r"[!@#$%^&*()_+\-=\[\]{};':\"\\|,.<>/?`~]", password):
        return "Password must contain at least one special character"
    return None


def _password_reused(db, username: str, new_password: str, count: int) -> bool:
    """Return ``True`` if *new_password* matches one of the last *count* passwords.

    Implements the password-reuse prohibition (ASD STIG APSC-DV-001980).  The
    ``password_history`` table holds the hash of every password an account has
    used, most recent first; the current password is its newest entry, so
    comparing against the newest *count* hashes covers the current password and
    the ``count - 1`` before it.  A *count* of ``0`` disables the check.

    :param db: An open ``auth.db`` connection.
    :param username: The account whose history to check.
    :param new_password: The candidate plaintext password.
    :param count: How many recent generations to prohibit reuse of.
    :returns: ``True`` if the password was used recently, else ``False``.
    :rtype: bool
    """
    if count <= 0:
        return False
    rows = db.execute(
        "SELECT password_hash FROM password_history WHERE username = ?"
        " ORDER BY set_ts DESC, rowid DESC LIMIT ?",
        (username, count),
    ).fetchall()
    return any(check_password_hash(row[0], new_password) for row in rows)


def _record_password(db, username: str, password_hash: str, set_ts, count: int) -> None:
    """Append *password_hash* to the account's history and prune old entries.

    Keeps only the newest *count* generations per account (always at least one,
    so the current password is retained even when the reuse check is disabled),
    bounding the table's growth.  The caller is responsible for committing.

    :param db: An open ``auth.db`` connection.
    :param username: The account the password belongs to.
    :param password_hash: The Werkzeug hash just stored on the account.
    :param set_ts: Unix timestamp the password was set.
    :param count: How many generations to retain.
    """
    db.execute(
        "INSERT INTO password_history (username, password_hash, set_ts)"
        " VALUES (?, ?, ?)",
        (username, password_hash, set_ts),
    )
    keep = max(1, count)
    db.execute(
        "DELETE FROM password_history WHERE username = ? AND rowid NOT IN ("
        "  SELECT rowid FROM password_history WHERE username = ?"
        "  ORDER BY set_ts DESC, rowid DESC LIMIT ?"
        ")",
        (username, username, keep),
    )


def tombstone_username(db, username: str, ts: float = None) -> None:
    """Record that *username* belonged to a deleted account.

    Must run on the ``auth.db`` connection *db* in the same transaction as the
    ``DELETE FROM users`` so the name can never be observed as free: it is
    either still an account or already a tombstone. The caller commits.

    Usernames outlive their accounts in shared data — DM channel ids such as
    ``dm:alice:bob`` grant access to whoever holds a name in the id — so a
    reused name would inherit the deleted account's conversations.

    :param db: An open connection to ``auth.db``.
    :param username: The account's canonical username.
    :param ts: Deletion time; defaults to now.
    """
    db.execute(
        "INSERT OR IGNORE INTO deleted_usernames (username, deleted_ts) VALUES (?, ?)",
        (username, time.time() if ts is None else ts),
    )


def is_username_tombstoned(db, username: str) -> bool:
    """Return ``True`` if *username* (any case) belonged to a deleted account."""
    return (
        db.execute(
            "SELECT 1 FROM deleted_usernames WHERE username = ? COLLATE NOCASE",
            (username,),
        ).fetchone()
        is not None
    )


def _dm_participants(messages_db_path) -> set:
    """Return every username that appears in a DM channel id in *messages_db_path*.

    The range predicate (``'dm:' <= channel < 'dm;'``) is the prefix match
    ``LIKE 'dm:%'`` written so it can use ``idx_messages_channel_ts``.
    """
    db = common.connect(messages_db_path)
    try:
        db.execute(_WAL)
        rows = db.execute(
            "SELECT DISTINCT channel FROM messages "
            "WHERE channel >= 'dm:' AND channel < 'dm;'"
        ).fetchall()
    finally:
        db.close()
    names = set()
    for (channel,) in rows:
        names.update(channel.split(":")[1:])
    return names


def backfill_username_tombstones() -> int:
    """Tombstone names freed by account deletions made before tombstones existed.

    Earlier versions released a deleted account's username for re-registration.
    Any DM participant with no account must have been such an account (sending
    to an unknown DM participant is rejected, so no live path creates one), and
    its DMs are still reachable by whoever registers that name next — so each
    one is tombstoned. Names that match a current account case-insensitively are
    left alone: if one was already re-registered, that cannot be told apart from
    the original owner here.

    Idempotent and cheap (one index range scan); safe to run on every boot and
    from every worker.

    :returns: The number of tombstones added.
    :rtype: int
    """
    messages_db = common.shared_db_path()
    if not Path(messages_db).exists():
        return 0
    candidates = {
        name
        for name in _dm_participants(messages_db)
        if _USERNAME_RE.fullmatch(name) and name.lower() not in _RESERVED_USERNAMES
    }
    if not candidates:
        return 0
    db = common.connect(AUTH_DB)
    try:
        db.execute(_WAL)
        live = {row[0].lower() for row in db.execute("SELECT username FROM users")}
        before = db.total_changes
        now = time.time()
        for name in sorted(candidates):
            if name.lower() not in live:
                tombstone_username(db, name, now)
        db.commit()
        return db.total_changes - before
    finally:
        db.close()


def _validate_signup(username: str, password: str, confirm: str):
    """Validate signup form fields and return an error string, or ``None`` on success.

    :param username: The submitted username.
    :param password: The submitted password.
    :param confirm: The password confirmation field.
    :returns: A human-readable error message, or ``None`` if all rules pass.
    :rtype: str or None
    """
    if not username or not password:
        return "Missing fields"
    if username.lower() in _RESERVED_USERNAMES:
        return f'"{username}" is a protected username'
    if not _USERNAME_RE.fullmatch(username):
        return "Username may only contain letters, numbers, hyphens, and underscores (1–32 characters)"
    # New-password rules + confirmation match are identical to reset/change.
    return _validate_password_reset(password, confirm)


@auth_bp.route("/forgot-password", methods=["GET"])
def forgot_password():
    """Render the forgot-password information page.

    Route: ``GET /forgot-password``

    :returns: A rendered ``forgot_password.html`` template.
    :rtype: flask.Response
    """
    return render_template("forgot_password.html")


@auth_bp.route("/signup", methods=["GET"])
def signup():
    """Render the registration page.

    Route: ``GET /signup``

    :returns: A rendered ``signup.html`` template.
    :rtype: flask.Response
    """
    if "user" in session:
        return redirect("/")
    return render_template(_SIGNUP_TEMPLATE)


@auth_bp.route("/signup", methods=["POST"])
@ratelimit.rate_limit(
    "signup",
    by="ip",
    on_limit=lambda retry: (
        render_template(_SIGNUP_TEMPLATE, error=ratelimit.rate_limit_message(retry)),
        429,
        {"Retry-After": str(retry)},
    ),
)
def signup_post():
    """Create a new user account from the registration form.

    Validates the submitted ``username``, ``password``, and
    ``confirm_password`` fields, creates the account, and logs the user in.

    **Validation rules (enforced server-side):**

    * ``username`` must fully match ``[A-Za-z0-9_\\-]{1,32}``.
    * ``password`` must be at least ``password_min_length`` characters (default
      ``15``; see :func:`_password_policy`).
    * ``password`` must contain at least one digit (``\\d``).
    * ``password`` must contain at least one uppercase ASCII letter.
    * ``password`` must contain at least one lowercase ASCII letter.
    * ``password`` must contain at least one special character from the
      set ``!@#$%^&*()_+-=[]{};\\':|,./<>?`~``.
    * ``password`` and ``confirm_password`` must match.

    On success:

    1. Inserts ``(username, hashed_password)`` into ``auth.db``.
    2. Calls :func:`minimost.common.init_user_db` to create the user's DB.
    3. Calls :func:`_seed_channel_history` to populate public channel history.
    4. Calls :func:`minimost.chat.post_welcome_message` to greet the new user
       in the first public channel under the MiniMost identity.
    5. Sets ``session["user"]`` and redirects to ``/``, or to the meeting link
       the visitor was opening (see :func:`redirect_to_login`).

    On failure:

    * Returns ``signup.html`` with a descriptive ``error`` variable.
    * If the username is already taken (``IntegrityError``), the error
      message says so.

    Route: ``POST /signup``

    :returns: A rendered ``signup.html`` template on validation failure, or
        a redirect to ``/`` on successful registration.
    :rtype: flask.Response
    """
    username = request.form["username"].strip()
    password = request.form["password"]
    confirm = request.form["confirm_password"]

    error = _validate_signup(username, password, confirm)
    if error:
        return render_template(_SIGNUP_TEMPLATE, error=error, username=username)

    db = common.connect(AUTH_DB)
    db.execute(_WAL)
    # Reject names that collide case-insensitively with an existing account
    # (e.g. "Admin" vs "admin") to prevent look-alike impersonation.
    existing = db.execute(
        "SELECT 1 FROM users WHERE username = ? COLLATE NOCASE", (username,)
    ).fetchone()
    if existing:
        db.close()
        return render_template(
            _SIGNUP_TEMPLATE, error="User already exists", username=username
        )
    # A deleted account's name is retired for good: DM channel ids embed it, so
    # a new owner would inherit the old owner's conversations.
    if is_username_tombstoned(db, username):
        db.close()
        audit.log_event(
            "account_create", "failure", user=username, detail="username_retired"
        )
        return render_template(
            _SIGNUP_TEMPLATE,
            error="That username belonged to a deleted account and can't be reused",
            username=username,
        )
    now = time.time()
    pw_hash = hash_password(password)
    try:
        db.execute(
            "INSERT INTO users (username, password_hash, password_set_ts)"
            " VALUES (?, ?, ?)",
            (username, pw_hash, now),
        )
        # Seed the reuse history so a later change cannot revert to this password
        # within the prohibited window (APSC-DV-001980).
        _record_password(
            db, username, pw_hash, now, _password_policy()["history_count"]
        )
        db.commit()
    except sqlite3.IntegrityError:
        db.close()
        return render_template(
            _SIGNUP_TEMPLATE, error="User already exists", username=username
        )

    db.close()

    # Ensure the shared message schema exists (idempotent). Messages live in one
    # shared database now, so there is no per-account database to reset or seed —
    # the new user can already see all public history.
    common.init_messages_db()

    # Greet the newcomer in the first public channel under the MiniMost
    # identity.  Imported lazily because chat imports auth at module load.
    from . import chat

    # Start them caught up on the existing backlog first, so their first login
    # isn't buried under an unread count for every message ever posted. Done
    # before the greeting so the greeting itself lands as their one unread.
    chat.seed_read_state(username, now)
    chat.start_welcome(username)
    chat.post_welcome_message(username)

    destination = _take_pending_path()
    _start_authenticated_session(username)
    presence.update_presence(username, "active")
    audit.account_created(username)
    audit.login_success(username)
    return redirect(destination)


def _validate_password_reset(password: str, confirm: str):
    """Return an error string if the new password fails validation, else None."""
    password_error = _validate_password(password)
    if password_error:
        return password_error
    if password != confirm:
        return "Passwords do not match"
    return None


@auth_bp.route("/change-password", methods=["POST"])
@login_required
@ratelimit.rate_limit(
    "password_reset",
    by="user",
    # This endpoint is called via fetch and its caller reads {"error": ...} from
    # JSON, so report the limit in that same shape rather than as plain text.
    on_limit=lambda retry: (
        {"error": ratelimit.rate_limit_message(retry)},
        429,
        {"Retry-After": str(retry)},
    ),
)
def change_password_post():
    """Change the logged-in user's password from the account modal.

    Reads ``current_password``, ``new_password``, and ``confirm_password`` from
    the submitted form.  The current password is verified against the stored
    hash before the new password is applied; the new password is held to the
    same strength rules as signup and reset (see :func:`_validate_password`).

    On success every *other* session the user holds is signed out (see
    :func:`_bump_session_epoch`); this one stays signed in.

    Unlike the HTML form routes, this endpoint is called via ``fetch`` from the
    chat UI and responds with JSON so the modal can show inline feedback without
    a page reload.  CSRF is still enforced (auth blueprint) so the request must
    include the ``csrf_token`` form field.

    Route: ``POST /change-password``

    :returns: ``{"ok": True}`` on success, or ``{"error": <message>}`` with a
        ``400`` status when the current password is wrong or the new password
        fails validation.
    :rtype: tuple[dict, int] or dict
    """
    username = session["user"]
    current = request.form.get("current_password", "")
    password = request.form.get("new_password", "")
    confirm = request.form.get("confirm_password", "")

    db = common.connect(AUTH_DB)
    db.execute(_WAL)
    row = db.execute(
        "SELECT password_hash, password_set_ts FROM users WHERE username = ?",
        (username,),
    ).fetchone()

    if not row or not check_password_hash(row[0], current):
        db.close()
        audit.password_changed(username, outcome="failure")
        return {"error": "Current password is incorrect"}, 400

    policy = _password_policy()
    now = time.time()

    # Minimum password age (APSC-DV-001990): a user-initiated change is refused
    # until the password has been in place long enough, which stops cycling
    # through changes to flush the reuse history. The admin-driven reset flow is
    # intentionally exempt (it is a recovery action, not user churn).
    min_age = policy["min_age_seconds"]
    if min_age and row[1] and (now - row[1]) < min_age:
        db.close()
        return {"error": _min_age_message(min_age - (now - row[1]))}, 400

    error = _validate_password_reset(password, confirm)
    if error:
        db.close()
        return {"error": error}, 400

    if _password_reused(db, username, password, policy["history_count"]):
        db.close()
        return {"error": _reuse_message(policy["history_count"])}, 400

    new_hash = hash_password(password)
    db.execute(
        "UPDATE users SET password_hash = ?, password_set_ts = ? WHERE username = ?",
        (new_hash, now, username),
    )
    _record_password(db, username, new_hash, now, policy["history_count"])
    # Whoever knew the old password may still hold a session: end every other
    # one, and move this session onto the new epoch so the user stays in.
    session["_epoch"] = _bump_session_epoch(db, username)
    db.commit()
    db.close()
    # Regenerate the session identifier after a credential change.
    _rotate_session_id()
    presence.bump_event_signal()
    audit.password_changed(username)
    return {"ok": True}


@auth_bp.route("/reset-password/<token>", methods=["GET"])
def reset_password_form(token):
    """Render the password reset form if the token is valid and unexpired.

    Route: ``GET /reset-password/<token>``

    :returns: Rendered ``reset_password.html`` with the form or an error.
    :rtype: flask.Response
    """
    db = common.connect(AUTH_DB)
    db.execute(_WAL)
    row = db.execute(
        "SELECT username, expires_ts, used FROM password_reset_tokens WHERE token = ?",
        (token,),
    ).fetchone()
    db.close()

    if not row or row[2] or time.time() > row[1]:
        return render_template(
            _RESET_PW_TEMPLATE, token=None, error="invalid", username=None
        )
    return render_template(_RESET_PW_TEMPLATE, token=token, error=None, username=row[0])


@auth_bp.route("/reset-password/<token>", methods=["POST"])
@ratelimit.rate_limit("password_reset", by="ip")
def reset_password_post(token):
    """Process a password reset form submission.

    Validates the token is still active, applies password rules, updates the
    stored hash in ``auth.db``, marks the token as used, and signs out every
    session the account holds (see :func:`_bump_session_epoch`).

    Route: ``POST /reset-password/<token>``

    :returns: Rendered ``reset_password.html`` (success or error).
    :rtype: flask.Response
    """
    db = common.connect(AUTH_DB)
    db.execute(_WAL)
    row = db.execute(
        "SELECT username, expires_ts, used FROM password_reset_tokens WHERE token = ?",
        (token,),
    ).fetchone()

    if not row or row[2] or time.time() > row[1]:
        db.close()
        return render_template(
            _RESET_PW_TEMPLATE, token=None, error="invalid", username=None
        )

    username = row[0]
    password = request.form.get("password", "")
    confirm = request.form.get("confirm_password", "")

    error = _validate_password_reset(password, confirm)
    if error:
        db.close()
        return render_template(
            _RESET_PW_TEMPLATE, token=token, error=error, username=username
        )

    # The reuse prohibition (APSC-DV-001980) applies to resets too, so a token
    # cannot be used to set the password straight back to a recent one. The
    # minimum-age check is deliberately *not* applied here — a reset is an
    # admin-mediated recovery action, not the user-driven churn that control
    # guards against.
    policy = _password_policy()
    if _password_reused(db, username, password, policy["history_count"]):
        db.close()
        return render_template(
            _RESET_PW_TEMPLATE,
            token=token,
            error=_reuse_message(policy["history_count"]),
            username=username,
        )

    now = time.time()
    new_hash = hash_password(password)
    db.execute(
        "UPDATE users SET password_hash = ?, password_set_ts = ?,"
        " failed_attempts = 0, lockout_until = NULL WHERE username = ?",
        (new_hash, now, username),
    )
    _record_password(db, username, new_hash, now, policy["history_count"])
    # Every link the account was sent, not just this one: another may be in the
    # hands the account was just recovered from.
    db.execute(
        "UPDATE password_reset_tokens SET used = 1 WHERE username = ?", (username,)
    )
    # A reset is a recovery: the account may be in someone else's hands, so end
    # every session it holds. The user logs in afresh with the new password.
    _bump_session_epoch(db, username)
    db.commit()
    db.close()
    presence.bump_event_signal()
    audit.password_reset(username)
    return render_template(
        _RESET_PW_TEMPLATE, token=None, error=None, success=True, username=username
    )
