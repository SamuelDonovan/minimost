"""
minimost.rooms
==============

Voice rooms: always-open calls that people drop in and out of.

A room is a name in the ``voice_rooms`` list of ``settings.json``.  Whoever is
in it is on an ordinary call whose channel is ``room:<name>``, so signalling,
screen sharing and the in-call heartbeat work as they do for any call (see
:mod:`minimost.calls`).  The call starts when the first person joins, without
ringing anybody, and ends when the last one leaves.

Rooms are open to everybody with an account, like public channels.  So is the
list of who is in them, which is what makes dropping in worthwhile.

Module-level attributes
-----------------------
rooms_bp : flask.Blueprint
    The Flask Blueprint for all room routes.  Registered in
    :func:`minimost.create_app`.
"""

import time

from flask import Blueprint, jsonify, request, session

from . import auth, calls, meetings, ratelimit

rooms_bp = Blueprint("rooms", __name__)

# Used when settings.json predates rooms. An empty list there turns them off.
DEFAULT_ROOMS = ["Lounge"]
MAX_ROOM_NAME_LEN = 40

_ERR_NOT_FOUND = "There is no voice room of that name."
_ERR_FULL = "This room is full."


def room_names() -> list:
    """Return the names in the ``voice_rooms`` setting, in order.

    Entries that are not short strings are skipped, and repeats dropped.
    """
    value = ratelimit._load_settings().get("voice_rooms", DEFAULT_ROOMS)
    if not isinstance(value, list):
        return list(DEFAULT_ROOMS)
    names = [n.strip() for n in value if isinstance(n, str)]
    return list(dict.fromkeys(n for n in names if 0 < len(n) <= MAX_ROOM_NAME_LEN))


def admission_refusal(db, channel: str, call_id: str, user: str, now: float):
    """Say why *user* may not enter a room's call, if they may not.

    The room's counterpart of :func:`minimost.meetings.admission_refusal`.

    :returns: ``None`` to admit, or an ``(error, status)`` pair.
    """
    if channel[len(calls.ROOM_PREFIX) :] not in room_names():
        return _ERR_NOT_FOUND, 404
    if meetings._is_full(db, call_id, user, now):
        return _ERR_FULL, 409
    return None


@rooms_bp.route("/rooms", methods=["GET"])
@auth.login_required
def list_rooms():
    """List the voice rooms and who is in each.

    Route: ``GET /rooms``

    Also pushed on the SSE stream as the ``rooms`` event.

    :returns: JSON array of ``{"name", "participants"}``, in the order of the
        setting.  Participants are in the order they joined.
    :rtype: flask.Response (application/json)
    """
    present = {name: [] for name in room_names()}
    db = calls._db()
    try:
        rows = db.execute(
            "SELECT c.channel, p.username FROM calls c"  # nosec B608
            " JOIN call_participants p ON p.call_id = c.call_id"
            " WHERE c.state = 'active' AND c.channel LIKE 'room:%' AND"
            + calls._SQL_LIVE_ACCEPTED  # a constant fragment; its value is bound
            + " ORDER BY p.joined_ts",
            (time.time() - calls._CALL_HEARTBEAT_STALE,),
        ).fetchall()
    finally:
        db.close()
    for row in rows:
        name = row["channel"][len(calls.ROOM_PREFIX) :]
        if name in present:
            present[name].append(row["username"])
    return jsonify([{"name": n, "participants": p} for n, p in present.items()])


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
    data = request.get_json(silent=True)
    name = data.get("name") if isinstance(data, dict) else None
    if name not in room_names():
        return jsonify({"error": _ERR_NOT_FOUND}), 404

    db = calls._db()
    try:
        # Locked before looking; see meetings.join_meeting().
        db.execute("BEGIN IMMEDIATE")
        admitted = meetings.enter_open_call(
            db, calls.ROOM_PREFIX + name, session["user"], time.time()
        )
        if admitted is None:
            return jsonify({"error": _ERR_FULL}), 409
        db.commit()
    finally:
        db.close()
    return jsonify(admitted)
