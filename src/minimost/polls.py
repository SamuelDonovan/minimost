"""
minimost.polls
==============

Polls: a question with options that people in a conversation vote on.

A poll is an ordinary message whose text is the question, plus a row in
``polls`` and its options and votes in two more tables.  So it is searched,
pinned, quoted, counted as unread and deleted as any message is, and a vote
reaches open pages the way a reaction does: by bumping ``reactions_ts``.  What a
client is told about a poll is built by :func:`minimost.chat.polls_for`.

Votes can be changed or taken back until the poll ends.  It ends when its time
comes or when its author ends it.  Nothing runs at that time: every request
compares it with the clock.

Module-level attributes
-----------------------
polls_bp : flask.Blueprint
    The Flask Blueprint for all poll routes.  Registered in
    :func:`minimost.create_app`.
"""

import sqlite3
from functools import wraps

from flask import Blueprint, jsonify, request, session

from . import auth, chat, presence, ratelimit

polls_bp = Blueprint("polls", __name__)

MAX_QUESTION_LEN = 300
MAX_OPTION_LEN = 100
MIN_OPTIONS = 2
MAX_OPTIONS = 20
# A poll without an end stays open until its author ends it.
MAX_DURATION = 31 * 24 * 3600

_ERR_ENDED = "This poll has ended."
_SQL_ADD_OPTION = "INSERT INTO poll_options (message_id, label) VALUES (?, ?)"


def _error(message: str, status: int):
    return jsonify({"error": message}), status


def _rate_limited(retry):
    message, status = _error(ratelimit.rate_limit_message(retry), 429)
    return message, status, {"Retry-After": str(retry)}


def _one_line(text) -> str:
    """Return *text* with every run of whitespace as one space."""
    return " ".join(text.split()) if isinstance(text, str) else ""


def _option_error(labels: list):
    """Return what is wrong with *labels* as a poll's options, or ``None``."""
    if len(labels) > MAX_OPTIONS:
        return "A poll can have up to {0} options.".format(MAX_OPTIONS)
    if any(len(label) > MAX_OPTION_LEN for label in labels):
        return "An option can be up to {0} characters.".format(MAX_OPTION_LEN)
    if len({label.casefold() for label in labels}) < len(labels):
        return "Two options are the same."
    return None


def _read_new_poll():
    """Validate the form of a new poll.

    :returns: ``(question, labels, seconds, None)``, where *seconds* is how long
        it is open or ``None`` for no limit, or ``(None, None, None, error)``.
    """
    question = _one_line(request.form.get("question"))
    labels = [o for o in map(_one_line, request.form.getlist("option")) if o]
    seconds = chat.opt_float(request.form.get("duration"))
    error = _option_error(labels)
    if not question:
        error = "Ask a question first."
    elif len(question) > MAX_QUESTION_LEN:
        error = "A question can be up to {0} characters.".format(MAX_QUESTION_LEN)
    elif len(labels) < MIN_OPTIONS:
        error = "Give people at least {0} options.".format(MIN_OPTIONS)
    elif seconds is not None and not 0 < seconds <= MAX_DURATION:
        error = "A poll can be open for up to a month."
    if error:
        return None, None, None, error
    return question, labels, seconds, None


def _flag(name: str) -> int:
    return int(request.form.get(name) == "1")


@polls_bp.route("/polls/<channel>", methods=["POST"])
@auth.login_required
@ratelimit.rate_limit("send", by="user", on_limit=_rate_limited)
def create_poll(channel):
    """Post a poll to a conversation.

    Route: ``POST /polls/<channel>``

    Form fields:
        **question** (str): What to ask, up to 300 characters.
        **option** (str, repeated): 2 to 20 answers, up to 100 characters each.
        **multiple** (``1``): People may pick more than one.
        **anonymous** (``1``): Nobody is shown who voted for what.
        **open_options** (``1``): Anybody may add an option.
        **duration** (float): Seconds until it ends.  Without it, it is open
        until its author ends it.
        **client_id** (str): As for sending a message; a repeat posts nothing.

    :returns: JSON ``{"status": "ok"}``.  The poll itself arrives as a message.
    :raises: ``400`` — something is wrong with the question or the options.
        ``403`` — the user may not post here.
    """
    user = session["user"]
    if not chat.is_valid_channel(channel, user):
        return _error("You can't post here.", 403)
    missing = chat.unknown_dm_participants(channel)
    if missing:
        return _error("No account is named {0}.".format(", ".join(missing)), 400)
    question, labels, seconds, error = _read_new_poll()
    if error:
        return _error(error, 400)

    db = chat.get_db()
    try:
        now = chat.begin_write(db)
        msg_id = db.execute(
            "INSERT INTO messages"
            " (channel, sender, content, content_type, ts, mentions, client_msg_id)"
            " VALUES (?, ?, ?, 'poll', ?, ?, ?)",
            (
                channel,
                user,
                question,
                now,
                chat._mentions_json(question, channel),
                chat._client_msg_id(),
            ),
        ).lastrowid
        db.execute(
            "INSERT INTO polls"
            " (message_id, multiple, anonymous, open_options, closes_ts)"
            " VALUES (?, ?, ?, ?, ?)",
            (
                msg_id,
                _flag("multiple"),
                _flag("anonymous"),
                _flag("open_options"),
                None if seconds is None else now + seconds,
            ),
        )
        db.executemany(_SQL_ADD_OPTION, [(msg_id, label) for label in labels])
        chat._advance_read(db, user, channel, now)
        db.commit()
    except sqlite3.IntegrityError:
        # The same poll again: the answer to the first request was lost.
        db.rollback()
        if not chat._already_sent(user, chat._client_msg_id()):
            raise
    finally:
        db.close()
    presence.clear_typing(user, channel)
    return jsonify({"status": "ok"})


def _open_poll(view):
    """Pass *view* a write-locked connection, the time and the open poll.

    A poll the user cannot read is answered like one that does not exist.
    """

    @wraps(view)
    def wrapper(msg_id):
        db = chat.get_db()
        try:
            now = chat.begin_write(db)
            message = chat._readable_message(db, msg_id, session["user"])
            poll = (
                message
                and db.execute(
                    "SELECT * FROM polls WHERE message_id = ?", (msg_id,)
                ).fetchone()
            )
            if not poll:
                return _error("This poll no longer exists.", 404)
            if chat.poll_ended(poll, now):
                return _error(_ERR_ENDED, 409)
            refusal = view(db, now, poll, message["sender"])
            if refusal:
                db.rollback()
                return refusal
            db.execute(
                "UPDATE messages SET reactions_ts = ? WHERE id = ?", (now, msg_id)
            )
            db.commit()
            return jsonify(chat.polls_for(db, [msg_id], session["user"])[msg_id])
        finally:
            db.close()

    return wrapper


def _json(key: str):
    data = request.get_json(silent=True)
    return data.get(key) if isinstance(data, dict) else None


@polls_bp.route("/polls/<int:msg_id>/vote", methods=["POST"])
@auth.login_required
@_open_poll
def vote(db, _now, poll, _author):
    """Set what the user votes for, in place of any earlier vote.

    Route: ``POST /polls/<msg_id>/vote``

    Request body (JSON):
        **options** (list of int): The ids of the chosen options.  An empty list
        takes the vote back.

    :returns: The poll, as in a message's ``poll`` key.
    :raises: ``400`` — not options of this poll, or too many.  ``404`` — no such
        poll.  ``409`` — it has ended.
    """
    chosen, msg_id = _json("options"), poll["message_id"]
    known = {
        row[0]
        for row in db.execute(
            "SELECT id FROM poll_options WHERE message_id = ?", (msg_id,)
        )
    }
    if not isinstance(chosen, list) or not all(
        type(option) is int and option in known for option in chosen
    ):
        return _error("That is not one of the options.", 400)
    chosen = set(chosen)
    if len(chosen) > 1 and not poll["multiple"]:
        return _error("Pick one option.", 400)
    user = session["user"]
    db.execute(
        "DELETE FROM poll_votes WHERE message_id = ? AND voter = ?", (msg_id, user)
    )
    db.executemany(
        "INSERT INTO poll_votes (message_id, option_id, voter) VALUES (?, ?, ?)",
        [(msg_id, option, user) for option in chosen],
    )
    return None


@polls_bp.route("/polls/<int:msg_id>/options", methods=["POST"])
@auth.login_required
@ratelimit.rate_limit("send", by="user", on_limit=_rate_limited)
@_open_poll
def add_option(db, _now, poll, author):
    """Add an option: the author always may, others if the poll allows it.

    Route: ``POST /polls/<msg_id>/options``

    Request body (JSON):
        **label** (str): The new option, up to 100 characters.

    :returns: The poll, as in a message's ``poll`` key.
    :raises: ``400`` — unusable option.  ``403`` — not allowed.  ``404`` — no
        such poll.  ``409`` — it has ended.
    """
    if not poll["open_options"] and session["user"] != author:
        return _error("Only the person who asked can add options.", 403)
    label, msg_id = _one_line(_json("label")), poll["message_id"]
    if not label:
        return _error("Type an option first.", 400)
    labels = [
        row[0]
        for row in db.execute(
            "SELECT label FROM poll_options WHERE message_id = ?", (msg_id,)
        )
    ]
    if label.casefold() in {known.casefold() for known in labels}:
        return _error("That option is already there.", 400)
    error = _option_error(labels + [label])
    if error:
        return _error(error, 400)
    db.execute(_SQL_ADD_OPTION, (msg_id, label))
    return None


@polls_bp.route("/polls/<int:msg_id>/close", methods=["POST"])
@auth.login_required
@_open_poll
def close_poll(db, now, poll, author):
    """End a poll now.  Only its author may, and it cannot be reopened.

    Route: ``POST /polls/<msg_id>/close``

    :returns: The poll, as in a message's ``poll`` key.
    :raises: ``403`` — somebody else's poll.  ``404`` — no such poll.  ``409`` —
        it has ended already.
    """
    if session["user"] != author:
        return _error("Only the person who asked can end the poll.", 403)
    db.execute(
        "UPDATE polls SET closes_ts = ? WHERE message_id = ?",
        (now, poll["message_id"]),
    )
    return None
