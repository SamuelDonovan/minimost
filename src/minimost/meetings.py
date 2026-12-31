"""
minimost.meetings
=================

Meeting links: a lasting address that anyone with an account can join by.

A meeting is a permanent address, and a call is one session held there.  The
``meetings`` table (in ``presence.db``) stores the address: a token, a title and
an expiry.  The session is an ordinary row in ``calls`` whose channel is
``meeting:<id>``, so signalling, screen sharing and the in-call heartbeat all
work exactly as they do for a channel call (see :mod:`minimost.calls`).  A call
can therefore end and start again while the link keeps working.

Holding the link is the permission to join.  Expiring or revoking it stops new
joins, and rejoins, without disconnecting anybody already in the call.

Unknown, expired and revoked tokens are deliberately indistinguishable: each
answers with the same 404.  It is never a 403, because every 403 is written to
the audit log along with the request path, and here the path holds the token.

Module-level attributes
-----------------------
meetings_bp : flask.Blueprint
    The Flask Blueprint for all meeting routes.  Registered in
    :func:`minimost.create_app`.
"""

import secrets
import time
import uuid

from flask import Blueprint, jsonify, render_template, request, session

from . import audit, auth, calls, chat, ratelimit

meetings_bp = Blueprint("meetings", __name__)

MAX_TITLE_LEN = 80

# The lifetimes a link may be given, in hours.
EXPIRY_HOURS = (1, 24, 168)
DEFAULT_EXPIRY_HOURS = 24

# Every participant connects to every other one, so a meeting's cost grows with
# the square of its size.
DEFAULT_MAX_PARTICIPANTS = 10

# How long an expired meeting's row is kept before a later creation removes it.
_PURGE_AFTER = 7 * 24 * 3600

_ERR_NOT_FOUND = "This meeting link is not valid. It may have expired or been revoked."
_ERR_FULL = "This meeting is full."
_ERR_DISABLED = "Meetings are turned off on this server."

_SQL_OPEN = " revoked_ts IS NULL AND expires_ts > ?"


def meetings_enabled() -> bool:
    """Return the ``meetings_enabled`` setting (default ``True``)."""
    value = ratelimit._load_settings().get("meetings_enabled")
    return value if isinstance(value, bool) else True


def max_participants() -> int:
    """Return the ``meeting_max_participants`` setting, or its default.

    A value below two is not a meeting, so it is ignored like any other
    invalid one.
    """
    value = ratelimit._load_settings().get("meeting_max_participants")
    if isinstance(value, int) and not isinstance(value, bool) and value >= 2:
        return value
    return DEFAULT_MAX_PARTICIPANTS


def _open_meeting(db, column: str, value, now: float):
    """Return the meeting whose *column* is *value* if it can still be joined.

    :param column: ``"id"`` or ``"token"`` — always a literal, never input.
    :returns: The row, or ``None`` when the meeting is unknown, expired or
        revoked, or when meetings are turned off.
    """
    if not meetings_enabled():
        return None
    return db.execute(
        "SELECT id, token, title FROM meetings WHERE "  # nosec B608
        + column
        + " = ? AND"
        + _SQL_OPEN,
        (value, now),
    ).fetchone()


def _is_full(db, call_id: str, user: str, now: float) -> bool:
    """Return whether *call_id* has no room for *user*.

    Only people who are really there count, so a row left by a browser that
    died does not hold a place, and somebody rejoining is not counted twice.
    """
    present = db.execute(
        "SELECT COUNT(*) FROM call_participants p"  # nosec B608
        " WHERE p.call_id = ? AND p.username != ? AND" + calls._SQL_LIVE_ACCEPTED,
        (call_id, user, now - calls._CALL_HEARTBEAT_STALE),
    ).fetchone()[0]
    return present >= max_participants()


def admission_refusal(db, channel: str, call_id: str, user: str, now: float):
    """Say why *user* may not enter a meeting's call, if they may not.

    ``/calls/<id>/accept`` lets in anybody who already has a participant row.
    Without this check that would let people walk back into a meeting after its
    link had been revoked.

    :param db: An open ``presence.db`` connection, inside the transaction that
        will admit the user.
    :param channel: The call's channel, ``meeting:<id>``.
    :returns: ``None`` to admit, or an ``(error, status)`` pair.
    """
    meeting_id = channel[len(calls.MEETING_PREFIX) :]
    if not _open_meeting(db, "id", meeting_id, now):
        return _ERR_NOT_FOUND, 404
    if _is_full(db, call_id, user, now):
        return _ERR_FULL, 409
    return None


def enter_open_call(db, channel: str, user: str, now: float):
    """Put *user* on the call in *channel*, starting one if nobody is there.

    Shared by meetings and voice rooms (:mod:`minimost.rooms`).  The call is
    created already ``'active'``, so nothing rings.  Whether the user may enter
    at all is the caller's to decide first.

    :param db: An open ``presence.db`` connection that already holds the write
        lock, so two people joining at once cannot both find no call and each
        create one, or both take the last place.  The caller commits.
    :returns: What :func:`minimost.calls.admit_participant` returns plus
        ``call_id`` and ``channel``, or ``None`` if the call is full.
    """
    calls._sweep_stale_calls(db)
    call = db.execute(
        "SELECT call_id FROM calls"
        " WHERE channel = ? AND state IN ('ringing', 'active')",
        (channel,),
    ).fetchone()
    if call:
        call_id = call["call_id"]
        if _is_full(db, call_id, user, now):
            return None
    else:
        call_id = str(uuid.uuid4())
        db.execute(
            "INSERT INTO calls (call_id, channel, initiator, state, started_ts)"
            " VALUES (?, ?, ?, 'active', ?)",
            (call_id, channel, user, now),
        )
    admitted = calls.admit_participant(db, call_id, user, now)
    return dict(admitted, call_id=call_id, channel=channel)


@meetings_bp.route("/meetings", methods=["POST"])
@auth.login_required
@ratelimit.rate_limit(
    "create_meeting",
    by="user",
    on_limit=lambda retry: (
        jsonify({"error": ratelimit.rate_limit_message(retry)}),
        429,
        {"Retry-After": str(retry)},
    ),
)
def create_meeting():
    """Create a meeting and return the token its link is built from.

    Route: ``POST /meetings``

    The link itself is assembled in the browser from ``location.origin``, so
    the server never has to trust the ``Host`` header.

    Request body (JSON):
        **title** (str): What to call the meeting, up to 80 characters.
        **expires_in_hours** (int): 1, 24 (the default) or 168.

    :returns: JSON with ``id``, ``token``, ``title``, ``created_ts`` and
        ``expires_ts``.
    :rtype: flask.Response (application/json)
    """
    if not meetings_enabled():
        return jsonify({"error": _ERR_DISABLED}), 404

    user = session["user"]
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        data = {}
    title = data.get("title")
    title = " ".join(title.split()) if isinstance(title, str) else ""
    if not title:
        return jsonify({"error": "title required"}), 400
    if len(title) > MAX_TITLE_LEN:
        return (
            jsonify({"error": f"title must be {MAX_TITLE_LEN} characters or fewer"}),
            400,
        )
    hours = data.get("expires_in_hours", DEFAULT_EXPIRY_HOURS)
    if isinstance(hours, bool) or hours not in EXPIRY_HOURS:
        return jsonify({"error": "expires_in_hours must be 1, 24 or 168"}), 400

    now = time.time()
    expires = now + hours * 3600
    token = secrets.token_urlsafe(32)
    db = calls._db()
    try:
        db.execute("DELETE FROM meetings WHERE expires_ts < ?", (now - _PURGE_AFTER,))
        meeting_id = db.execute(
            "INSERT INTO meetings (token, title, created_by, created_ts, expires_ts)"
            " VALUES (?, ?, ?, ?, ?)",
            (token, title, user, now, expires),
        ).lastrowid
        db.commit()
    finally:
        db.close()

    # By ID, never by token: the token is what grants entry.
    audit.log_event(
        "meeting_create", "success", user=user, detail=f"meeting={meeting_id}"
    )
    return jsonify(
        {
            "id": meeting_id,
            "token": token,
            "title": title,
            "created_ts": now,
            "expires_ts": expires,
        }
    )


@meetings_bp.route("/meetings", methods=["GET"])
@auth.login_required
def list_meetings():
    """List the current user's own live meetings, newest first.

    Route: ``GET /meetings``

    :returns: JSON array of meetings, in the shape ``POST /meetings`` returns.
    :rtype: flask.Response (application/json)
    """
    if not meetings_enabled():
        return jsonify([])
    db = calls._db()
    try:
        rows = db.execute(
            "SELECT id, token, title, created_ts, expires_ts FROM meetings"  # nosec B608
            " WHERE created_by = ? AND" + _SQL_OPEN + " ORDER BY id DESC",
            (session["user"], time.time()),
        ).fetchall()
    finally:
        db.close()
    return jsonify([dict(row) for row in rows])


@meetings_bp.route("/meetings/<int:meeting_id>/revoke", methods=["POST"])
@auth.login_required
def revoke_meeting(meeting_id):
    """Stop a meeting's link from admitting anybody else.

    Route: ``POST /meetings/<id>/revoke``

    Creator only.  People already in the call stay in it.

    :param meeting_id: The meeting's numeric ID.
    :type meeting_id: int
    :returns: JSON with ``status``.
    :rtype: flask.Response (application/json)
    """
    user = session["user"]
    db = calls._db()
    try:
        meeting = db.execute(
            "SELECT created_by FROM meetings WHERE id = ?", (meeting_id,)
        ).fetchone()
        if not meeting:
            return jsonify({"error": "meeting not found"}), 404
        if meeting["created_by"] != user:
            return jsonify({"error": "only its creator can revoke a meeting"}), 403
        revoked = db.execute(
            "UPDATE meetings SET revoked_ts = ? WHERE id = ? AND revoked_ts IS NULL",
            (time.time(), meeting_id),
        ).rowcount
        db.commit()
    finally:
        db.close()

    if revoked:
        audit.log_event(
            "meeting_revoke", "success", user=user, detail=f"meeting={meeting_id}"
        )
    return jsonify({"status": "ok"})


@meetings_bp.route("/meet/<token>", methods=["GET"])
@auth.login_required
def open_meeting(token):
    """Open the app with a prompt to join a meeting.

    Route: ``GET /meet/<token>``

    Changes nothing: following a link, or having it fetched ahead of time, must
    not put anybody in a call.  Joining takes the click that sends
    :func:`join_meeting`, which is also what lets the browser play audio.

    :param token: The meeting's token.
    :type token: str
    :returns: The chat page, or an error page with status 404.
    :rtype: flask.Response (text/html)
    """
    db = calls._db()
    try:
        meeting = _open_meeting(db, "token", token, time.time())
    finally:
        db.close()
    if not meeting:
        return (
            render_template("error.html", status=404, message=_ERR_NOT_FOUND),
            404,
        )
    return chat.render_app(
        meeting={"token": meeting["token"], "title": meeting["title"]}
    )


@meetings_bp.route("/meet/<token>/join", methods=["POST"])
@auth.login_required
def join_meeting(token):
    """Join a meeting's call, starting one if nobody is there yet.

    Route: ``POST /meet/<token>/join``

    The call is created already ``'active'``, so nothing rings.

    :param token: The meeting's token.
    :type token: str
    :returns: JSON with ``call_id``, ``channel``, ``title``, and the
        ``participants`` and ``last_signal_id`` that
        ``POST /calls/<id>/accept`` returns.
    :rtype: flask.Response (application/json)
    """
    user = session["user"]
    db = calls._db()
    try:
        # Take the write lock before looking, so two people joining at once
        # cannot both find no call and each create one, or both take the last
        # place.  Returning early closes the connection, which rolls back.
        db.execute("BEGIN IMMEDIATE")
        now = time.time()
        meeting = _open_meeting(db, "token", token, now)
        if not meeting:
            return jsonify({"error": _ERR_NOT_FOUND}), 404

        channel = calls.MEETING_PREFIX + str(meeting["id"])
        admitted = enter_open_call(db, channel, user, now)
        if admitted is None:
            return jsonify({"error": _ERR_FULL}), 409
        db.commit()
    finally:
        db.close()

    return jsonify(dict(admitted, title=meeting["title"]))
