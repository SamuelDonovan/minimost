"""
minimost.scheduled
==================

Scheduled messages: written now, sent to the channel at a chosen time.

A pending message lives in the ``scheduled_messages`` table of the shared
``messages.db``, never in ``messages``, so nothing that reads messages (the
transcript, search, unread counts, mentions) can show it early. Only its sender
can list, move or cancel it.

A background thread (:func:`start_dispatcher`) checks once a second for messages
whose time has come. Everything it needs is on disk and it asks for "due at or
before now", so a message whose time passed while the server was down is sent on
the first check after the next start.

Each delivery removes the pending row and inserts the real message in one
transaction. However many threads or workers are looking, and even if the server
dies half-way, a message is sent exactly once.

The delivered message is an ordinary row whose ``scheduled_for`` column holds
the time it was scheduled for, which is how clients label it. Its ``ts`` is the
moment it was really sent.

Module-level attributes
-----------------------
scheduled_bp : flask.Blueprint
    The Flask Blueprint for the scheduled-message routes.  Registered in
    :func:`minimost.create_app`.
"""

import json
import logging
import os
import threading
import time

from flask import Blueprint, jsonify, request, session

from . import auth, chat, presence, ratelimit

scheduled_bp = Blueprint("scheduled", __name__)

# Pending messages one user may hold at once. The list is pushed in full on the
# user's own streams whenever it changes, so it stays bounded like reminders.
MAX_SCHEDULED_PER_USER = 100
# How far ahead a message may be scheduled.
MAX_SCHEDULE_DAYS = 366

# How often the dispatcher looks for due messages, and so how late one can be.
_POLL_SECONDS = 1.0

_ERR_GONE = "that message has already been sent or cancelled"

_log = logging.getLogger(__name__)

# Held for the length of every dispatcher pass and across every fork. Gunicorn
# runs create_app() in its master process (``preload_app``) and forks workers
# from it; a fork landing in the middle of a pass would copy SQLite's internal
# locks to the worker in their locked state, with no thread there to release
# them. (Python 3.6 has no register_at_fork and simply goes without.)
_pass_lock = threading.Lock()
if hasattr(os, "register_at_fork"):
    os.register_at_fork(  # novermin
        before=_pass_lock.acquire,
        after_in_parent=_pass_lock.release,
        after_in_child=_pass_lock.release,
    )


# ── Delivery ──────────────────────────────────────────────────────────────────


def _refusal(channel, sender):
    """Return why *sender* can no longer post to *channel*, or ``None``.

    The same checks ``/send`` makes, repeated because the answer may have
    changed since the message was scheduled.
    """
    if not chat.is_valid_channel(channel, sender):
        return "you can no longer post here"
    missing = chat.unknown_dm_participants(channel)
    if missing:
        return "no account named {0}".format(", ".join(missing))
    return None


def _deliver(db, scheduled_id, now) -> bool:
    """Send one due message. Returns ``False`` if it was no longer there to send."""
    # Take the write lock before looking: from here on nobody else can send,
    # move or cancel this message.
    db.execute("BEGIN IMMEDIATE")
    row = db.execute(
        "SELECT * FROM scheduled_messages "
        "WHERE id = ? AND error IS NULL AND send_at <= ?",
        (scheduled_id, now),
    ).fetchone()
    if row is None:
        db.rollback()
        return False

    channel, sender = row["channel"], row["sender"]
    account_exists = sender in chat.all_users()
    refusal = _refusal(channel, sender) if account_exists else None
    if refusal:
        # Kept rather than dropped, so the sender sees that it did not go out
        # and still has the text.
        db.execute(
            "UPDATE scheduled_messages SET error = ? WHERE id = ?",
            (refusal, scheduled_id),
        )
        db.commit()
        return True

    db.execute("DELETE FROM scheduled_messages WHERE id = ?", (scheduled_id,))
    filenames = json.loads(row["filenames"] or "[]")
    if account_exists:
        # Mentions are resolved now, against the channel's current members. The
        # sender's read watermark is left alone, unlike in /send: they may be
        # away, and must not have other people's messages marked read for them.
        chat._insert_message(
            db,
            channel,
            sender,
            row["content"],
            time.time(),
            row["reply_to_id"],
            filenames,
            chat._mentions_json(row["content"], channel),
            scheduled_for=row["send_at"],
        )
    db.commit()

    # Upload retention goes by file age: count it from when the file was sent.
    for name in filenames:
        try:
            os.utime(str(chat.UPLOAD_DIR / name))
        except OSError:
            pass
    return True


def deliver_due(now=None) -> int:
    """Send every scheduled message whose time has come, oldest first.

    One message failing does not hold up the rest: it stays pending, to be
    tried again on the next pass, and its error is raised once the others have
    been handled.

    :param now: Treat messages due at or before this Unix time as due.
        Defaults to the current time.
    :returns: How many pending messages were dealt with.
    :rtype: int
    """
    now = time.time() if now is None else now
    failure = None
    handled = 0
    db = chat.get_db()
    try:
        due = db.execute(
            "SELECT id FROM scheduled_messages "
            "WHERE error IS NULL AND send_at <= ? ORDER BY send_at, id",
            (now,),
        ).fetchall()
        for row in due:
            try:
                handled += _deliver(db, row["id"], now)
            except Exception as exc:  # noqa: BLE001 — re-raised below
                db.rollback()
                failure = exc
    finally:
        db.close()
    if handled:
        # No request is involved, so nothing else wakes the push streams.
        presence.bump_event_signal()
    if failure is not None:
        raise failure
    return handled


def _dispatch_loop() -> None:
    failing = False
    while True:
        try:
            with _pass_lock:
                deliver_due()
            failing = False
        except Exception:  # noqa: BLE001 — the thread must outlive any failure
            # Once per outage, not once a second for as long as it lasts.
            if not failing:
                _log.exception("Could not send scheduled messages; will keep trying")
            failing = True
        time.sleep(_POLL_SECONDS)


def start_dispatcher() -> None:
    """Start the daemon thread that sends scheduled messages.

    The first pass runs straight away, which is what sends the messages that
    fell due while the server was down.

    Set ``MINIMOST_SKIP_SCHEDULER=1`` to not start it. The test suite does, for
    the reason it skips the cleanup thread: a leaked thread would write to
    whichever test's database is current.
    """
    if os.environ.get("MINIMOST_SKIP_SCHEDULER"):
        return
    threading.Thread(
        target=_dispatch_loop, daemon=True, name="minimost-scheduler"
    ).start()


# ── Routes ────────────────────────────────────────────────────────────────────


def _pending_for_user(db, user):
    rows = db.execute(
        "SELECT * FROM scheduled_messages WHERE sender = ? ORDER BY send_at, id",
        (user,),
    ).fetchall()
    return [
        {
            "id": r["id"],
            "channel": r["channel"],
            "content": r["content"],
            "filenames": json.loads(r["filenames"] or "[]"),
            "reply_to_id": r["reply_to_id"],
            "send_at": r["send_at"],
            "error": r["error"],
        }
        for r in rows
    ]


def _send_at_error(send_at):
    return chat.future_time_error(send_at, MAX_SCHEDULE_DAYS, "messages")


@scheduled_bp.route("/scheduled", methods=["GET"])
@auth.login_required
def scheduled():
    """Return the current user's scheduled messages that have not been sent.

    Route: ``GET /scheduled``

    Private to the sender. Also pushed on the SSE stream as the ``scheduled``
    event.

    :returns: JSON array of ``{id, channel, content, filenames, reply_to_id,
        send_at, error}`` objects, soonest first. ``error`` is ``null``, or why
        the message could not be sent when its time came.
    :rtype: flask.Response (application/json)
    """
    db = chat.get_db()
    result = _pending_for_user(db, session["user"])
    db.close()
    return jsonify(result)


@scheduled_bp.route("/schedule/<channel>", methods=["POST"])
@auth.login_required
@ratelimit.rate_limit("send", by="user")
def schedule(channel):
    """Schedule a message to be sent to a channel later.

    Route: ``POST /schedule/<channel>``

    Takes the form fields of ``POST /send/<channel>`` plus ``send_at``, a Unix
    timestamp in seconds that is in the future and at most
    :data:`MAX_SCHEDULE_DAYS` days ahead.

    :returns: The caller's scheduled messages, as :func:`scheduled` returns them.
    :raises: ``400`` — invalid ``send_at``, or a message ``/send`` would refuse.
    :raises: ``403`` — the caller may not post to the channel.
    :raises: ``409`` — the caller already holds :data:`MAX_SCHEDULED_PER_USER`
        scheduled messages.
    :raises: ``413`` — the text or an attachment is too large.
    """
    sender = session["user"]
    send_at = chat.opt_float(request.form.get("send_at"))
    error = _send_at_error(send_at)
    if error:
        return error, 400

    db = chat.get_db()
    try:
        # Before read_outgoing, which writes the attachments to disk.
        count = db.execute(
            "SELECT COUNT(*) FROM scheduled_messages WHERE sender = ?", (sender,)
        ).fetchone()[0]
        if count >= MAX_SCHEDULED_PER_USER:
            return f"too many scheduled messages (max {MAX_SCHEDULED_PER_USER})", 409
        message, refusal = chat.read_outgoing(channel, sender)
        if refusal:
            return refusal
        filenames = message["filenames"]
        db.execute(
            "INSERT INTO scheduled_messages"
            " (channel, sender, content, filenames, reply_to_id, send_at, created_ts)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                channel,
                sender,
                message["text"],
                json.dumps(filenames) if filenames else None,
                message["reply_to_id"],
                send_at,
                time.time(),
            ),
        )
        db.commit()
        result = _pending_for_user(db, sender)
    finally:
        db.close()
    presence.clear_typing(sender, channel)
    return jsonify(result)


@scheduled_bp.route("/scheduled/<int:scheduled_id>", methods=["POST"])
@auth.login_required
def reschedule(scheduled_id):
    """Change when one of the current user's scheduled messages is sent.

    Route: ``POST /scheduled/<scheduled_id>``

    JSON body: ``{"send_at": float}``, with the same limits as
    :func:`schedule`. A message that could not be sent is pending again.

    :returns: The caller's scheduled messages after the change.
    :raises: ``400`` — invalid ``send_at``.
    :raises: ``404`` — it was already sent or cancelled, or is not the caller's.
    """
    user = session["user"]
    send_at = (request.get_json(silent=True) or {}).get("send_at")
    error = _send_at_error(send_at)
    if error:
        return error, 400
    db = chat.get_db()
    try:
        moved = db.execute(
            "UPDATE scheduled_messages SET send_at = ?, error = NULL"
            " WHERE id = ? AND sender = ?",
            (send_at, scheduled_id, user),
        ).rowcount
        if not moved:
            return _ERR_GONE, 404
        db.commit()
        result = _pending_for_user(db, user)
    finally:
        db.close()
    return jsonify(result)


@scheduled_bp.route("/scheduled/<int:scheduled_id>", methods=["DELETE"])
@auth.login_required
def cancel(scheduled_id):
    """Cancel one of the current user's scheduled messages.

    Route: ``DELETE /scheduled/<scheduled_id>``

    Its attachments are deleted with it.

    :returns: The caller's scheduled messages after the change.
    :raises: ``404`` — it was already sent or cancelled, or is not the caller's.
    """
    user = session["user"]
    if not chat.discard_scheduled(user, scheduled_id=scheduled_id):
        return _ERR_GONE, 404
    return scheduled()
