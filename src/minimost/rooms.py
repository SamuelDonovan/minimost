"""
minimost.rooms
==============

Voice rooms: always-open calls that people drop in and out of.

A room is a name in the ``voice_rooms`` list of ``settings.json``.  Whoever is
in it is on an ordinary call whose channel is ``room:<name>``, so signalling,
screen sharing and the in-call heartbeat work as they do for any call (see
:mod:`minimost.calls`).  The call starts when the first person joins, without
ringing anybody, and ends when the last one leaves.

Those rooms are open to everybody with an account, like public channels.  So is
the list of who is in them, which is what makes dropping in worthwhile.

People can also make private rooms, which work like private channels: only
members see the room or who is in it, any member may rename it or add people,
and it goes when the last member leaves.  Its call's channel is
``private-room:<id>``.  Someone invited from inside the call may join that once
without becoming a member.  An empty ``voice_rooms`` list turns off both kinds.

Module-level attributes
-----------------------
rooms_bp : flask.Blueprint
    The Flask Blueprint for all room routes.  Registered in
    :func:`minimost.create_app`.
"""

import time
from functools import wraps

from flask import Blueprint, jsonify, request, session

from . import auth, calls, chat, meetings, ratelimit

rooms_bp = Blueprint("rooms", __name__)

# Used when settings.json predates rooms. An empty list there turns them off.
DEFAULT_ROOMS = ["Lounge"]
MAX_ROOM_NAME_LEN = 40

_ERR_NOT_FOUND = "There is no voice room of that name."
_ERR_NOT_MEMBER = "This room doesn't exist, or you are not a member of it."
_ERR_FULL = "This room is full."

_SQL_IS_MEMBER = "SELECT 1 FROM private_room_members WHERE room_id = ? AND username = ?"
_SQL_ADD_MEMBER = (
    "INSERT OR IGNORE INTO private_room_members (room_id, username, joined_ts)"
    " VALUES (?, ?, ?)"
)


def room_names() -> list:
    """Return the names in the ``voice_rooms`` setting, in order.

    Entries that are not short strings are skipped, and repeats dropped.
    """
    value = ratelimit._load_settings().get("voice_rooms", DEFAULT_ROOMS)
    if not isinstance(value, list):
        return list(DEFAULT_ROOMS)
    names = [n.strip() for n in value if isinstance(n, str)]
    return list(dict.fromkeys(n for n in names if 0 < len(n) <= MAX_ROOM_NAME_LEN))


def _is_member(db, room_id, user: str) -> bool:
    return db.execute(_SQL_IS_MEMBER, (room_id, user)).fetchone() is not None


def admission_refusal(db, channel: str, call_id: str, user: str, now: float):
    """Say why *user* may not enter a room's call, if they may not.

    The room's counterpart of :func:`minimost.meetings.admission_refusal`.

    :returns: ``None`` to admit, or an ``(error, status)`` pair.
    """
    if channel.startswith(calls.PRIVATE_ROOM_PREFIX):
        room_id = channel[len(calls.PRIVATE_ROOM_PREFIX) :]
        # 'pending' is an invitation from someone inside, good for one visit.
        row = db.execute(calls._SQL_PARTICIPANT, (call_id, user)).fetchone()
        invited = row is not None and row["state"] in ("pending", "accepted")
        if not room_names() or not (invited or _is_member(db, room_id, user)):
            return _ERR_NOT_MEMBER, 404
    elif channel[len(calls.ROOM_PREFIX) :] not in room_names():
        return _ERR_NOT_FOUND, 404
    if meetings._is_full(db, call_id, user, now):
        return _ERR_FULL, 409
    return None


def _private_rooms(db, user: str) -> list:
    """Return the private rooms *user* belongs to, oldest first, with members."""
    rooms = {}
    for row in db.execute(
        "SELECT r.id, r.name, m.username FROM private_rooms r"
        " JOIN private_room_members mine ON mine.room_id = r.id AND mine.username = ?"
        " JOIN private_room_members m ON m.room_id = r.id"
        " ORDER BY r.id, m.joined_ts, m.rowid",
        (user,),
    ):
        room = rooms.setdefault(
            row["id"],
            {
                "id": row["id"],
                "name": row["name"],
                "channel": "{0}{1}".format(calls.PRIVATE_ROOM_PREFIX, row["id"]),
                "members": [],
            },
        )
        room["members"].append(row["username"])
    return list(rooms.values())


@rooms_bp.route("/rooms", methods=["GET"])
@auth.login_required
def list_rooms():
    """List the voice rooms the user can join and who is in each.

    Route: ``GET /rooms``

    Also pushed on the SSE stream as the ``rooms`` event.

    :returns: JSON array of ``{"name", "channel", "participants"}``: the rooms
        of the setting in its order, then the user's private rooms, which also
        have an ``id`` and ``members``.  Participants are in the order they
        joined.
    :rtype: flask.Response (application/json)
    """
    names = room_names()
    if not names:
        return jsonify([])
    rooms = [{"name": n, "channel": calls.ROOM_PREFIX + n} for n in names]
    db = calls._db()
    try:
        rooms += _private_rooms(db, session["user"])
        rows = db.execute(
            "SELECT c.channel, p.username FROM calls c"  # nosec B608
            " JOIN call_participants p ON p.call_id = c.call_id"
            " WHERE c.state = 'active' AND"
            + calls._SQL_LIVE_ACCEPTED  # a constant fragment; its value is bound
            + " ORDER BY p.joined_ts",
            (time.time() - calls._CALL_HEARTBEAT_STALE,),
        ).fetchall()
    finally:
        db.close()
    present = {}
    for row in rows:
        present.setdefault(row["channel"], []).append(row["username"])
    return jsonify(
        [dict(room, participants=present.get(room["channel"], [])) for room in rooms]
    )


def _json_body() -> dict:
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def _enter(db, channel: str):
    """Put the user on a room's call, and answer with what they need to connect.

    :param db: A connection holding the write lock; see meetings.join_meeting().
    """
    admitted = meetings.enter_open_call(db, channel, session["user"], time.time())
    if admitted is None:
        return jsonify({"error": _ERR_FULL}), 409
    db.commit()
    return jsonify(admitted)


@rooms_bp.route("/rooms/join", methods=["POST"])
@auth.login_required
def join_room():
    """Join a voice room.

    Route: ``POST /rooms/join``

    Request body (JSON):
        **name** (str): The room's name.

    :returns: JSON with ``call_id``, ``channel``, and the ``participants`` and
        ``last_signal_id`` that ``POST /calls/<id>/accept`` returns.
    :rtype: flask.Response (application/json)
    :raises: ``404`` — no such room.  ``409`` — it is full.
    """
    name = _json_body().get("name")
    if name not in room_names():
        return jsonify({"error": _ERR_NOT_FOUND}), 404

    db = calls._db()
    try:
        db.execute("BEGIN IMMEDIATE")
        return _enter(db, calls.ROOM_PREFIX + name)
    finally:
        db.close()


# ── Private rooms ─────────────────────────────────────────────────────────────


def _clean_name(value):
    """Return ``(name, None)``, or ``(None, error)`` if it cannot be a name."""
    name = " ".join(value.split()) if isinstance(value, str) else ""
    if not name:
        return None, "Give the room a name."
    if len(name) > MAX_ROOM_NAME_LEN:
        return None, "Room names can be up to {0} characters.".format(MAX_ROOM_NAME_LEN)
    return name, None


def _people(value) -> list:
    """Return the accounts named in a list from the client."""
    return chat.existing_users(value) if isinstance(value, list) else []


def _members_only(view):
    """Decorate a private room's route: open the database and check membership.

    The view is called with a connection that holds the write lock, and commits
    itself.  Outsiders get the same ``404`` as for a room that does not exist.
    """

    @wraps(view)
    def wrapper(room_id):
        db = calls._db()
        try:
            db.execute("BEGIN IMMEDIATE")
            if not room_names() or not _is_member(db, room_id, session["user"]):
                return jsonify({"error": _ERR_NOT_MEMBER}), 404
            return view(db, room_id)
        finally:
            db.close()

    return wrapper


@rooms_bp.route("/rooms/private", methods=["POST"])
@auth.login_required
@ratelimit.rate_limit(
    "create_channel",
    by="user",
    on_limit=lambda retry: (
        jsonify({"error": ratelimit.rate_limit_message(retry)}),
        429,
        {"Retry-After": str(retry)},
    ),
)
def create_private_room():
    """Create a private voice room.

    Route: ``POST /rooms/private``

    Request body (JSON):
        **name** (str): What to call it, up to 40 characters.
        **members** (list of str): Who may use it.  The creator always may.

    :returns: JSON with ``id``, ``name`` and ``channel``.
    :rtype: flask.Response (application/json)
    :raises: ``400`` — unusable name.  ``404`` — voice rooms are turned off.
    """
    if not room_names():
        return jsonify({"error": "Voice rooms are turned off."}), 404
    data = _json_body()
    name, error = _clean_name(data.get("name"))
    if error:
        return jsonify({"error": error}), 400

    user, now = session["user"], time.time()
    members = [user] + [m for m in _people(data.get("members")) if m != user]
    db = calls._db()
    try:
        room_id = db.execute(
            "INSERT INTO private_rooms (name, created_by, created_ts) VALUES (?, ?, ?)",
            (name, user, now),
        ).lastrowid
        db.executemany(_SQL_ADD_MEMBER, [(room_id, m, now) for m in members])
        db.commit()
    finally:
        db.close()
    channel = "{0}{1}".format(calls.PRIVATE_ROOM_PREFIX, room_id)
    return jsonify({"id": room_id, "name": name, "channel": channel})


@rooms_bp.route("/rooms/private/<int:room_id>/join", methods=["POST"])
@auth.login_required
@_members_only
def join_private_room(db, room_id):
    """Join a private room.  Answers as :func:`join_room` does.

    Route: ``POST /rooms/private/<room_id>/join``
    """
    return _enter(db, "{0}{1}".format(calls.PRIVATE_ROOM_PREFIX, room_id))


@rooms_bp.route("/rooms/private/<int:room_id>/rename", methods=["POST"])
@auth.login_required
@_members_only
def rename_private_room(db, room_id):
    """Rename a private room.  Any member may.

    Route: ``POST /rooms/private/<room_id>/rename``

    Request body (JSON):
        **name** (str): The new name, up to 40 characters.
    """
    name, error = _clean_name(_json_body().get("name"))
    if error:
        return jsonify({"error": error}), 400
    db.execute("UPDATE private_rooms SET name = ? WHERE id = ?", (name, room_id))
    db.commit()
    return jsonify({"name": name})


@rooms_bp.route("/rooms/private/<int:room_id>/members", methods=["POST"])
@auth.login_required
@_members_only
def add_private_room_members(db, room_id):
    """Add people to a private room.  Any member may.

    Route: ``POST /rooms/private/<room_id>/members``

    Request body (JSON):
        **members** (list of str): Who to add.  Existing members are left alone.

    :raises: ``400`` — none of them has an account.
    """
    people = _people(_json_body().get("members"))
    if not people:
        return jsonify({"error": "Choose somebody to add."}), 400
    now = time.time()
    db.executemany(_SQL_ADD_MEMBER, [(room_id, m, now) for m in people])
    db.commit()
    return jsonify({"status": "ok"})


@rooms_bp.route("/rooms/private/<int:room_id>/leave", methods=["POST"])
@auth.login_required
@_members_only
def leave_private_room(db, room_id):
    """Give up membership of a private room, and leave its call if on it.

    Route: ``POST /rooms/private/<room_id>/leave``

    The room is deleted with its last member.
    """
    user = session["user"]
    channel = "{0}{1}".format(calls.PRIVATE_ROOM_PREFIX, room_id)
    call = db.execute(
        "SELECT c.call_id FROM calls c"
        " JOIN call_participants p ON p.call_id = c.call_id"
        " WHERE c.channel = ? AND c.state = 'active' AND p.username = ?",
        (channel, user),
    ).fetchone()
    if call:
        calls.leave_call(db, call["call_id"], channel, user, time.time())
    db.execute(
        "DELETE FROM private_room_members WHERE room_id = ? AND username = ?",
        (room_id, user),
    )
    db.execute(chat._DELETE_EMPTY_ROOMS_SQL)
    db.commit()
    return jsonify({"status": "ok"})
