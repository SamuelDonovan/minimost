"""
minimost.presence
=================

Real-time presence tracking, typing indicators, read receipts, message
reactions, and private channel membership — all backed by the shared
``presence.db`` SQLite database.

This module manages all **transient shared state** in MiniMost.  Because
MiniMost stores per-user message history in individual SQLite files, a
separate shared database is needed for data that all users must see
simultaneously: who is typing, who is online, who has read a message,
what reactions a message has received, and which users belong to each
private channel.

**``presence.db`` tables:**

.. list-table::
   :header-rows: 1
   :widths: 25 75

   * - Table
     - Purpose
   * - ``presence``
     - One row per user: ``last_seen`` (epoch) and ``state`` (active/idle/
       hidden/offline).  Updated on every presence heartbeat.
   * - ``typing``
     - One row per (user, channel) pair.  Timestamp is updated on each
       keystroke.  Rows older than 5 s are considered stale.
   * - ``read_receipts``
     - Permanent record of (channel, msg_ts, reader) triples written when a
       user calls ``/mark_read/<channel>``.
   * - ``message_reactions``
     - One row per (channel, msg_ts, emoji, reactor) combination.  Toggled
       atomically by ``/react/<msg_id>``.
   * - ``private_channels``
     - One row per private channel: ``name``, ``created_by``, and
       ``created_ts``.  The auto-increment ``id`` forms the channel
       identifier used throughout the app (``"private:<id>"``).
   * - ``private_channel_members``
     - One row per (channel_id, username) pair.  Records ``joined_ts`` and
       ``history_start_ts`` (the timestamp from which a member can see
       messages; ``NULL`` means from the beginning of the channel).

   * - ``private_rooms`` and ``private_room_members``
     - The voice rooms people made for themselves, and who may use each
       (see :mod:`minimost.rooms`).

The tables are created at module import time by :func:`_init_tables`.

Module-level attributes
-----------------------
presence_bp : flask.Blueprint
    The Flask Blueprint for presence routes.  Registered in
    :func:`minimost.create_app`.

PRESENCE_DB : str
    Absolute path to the shared ``presence.db`` SQLite file.

_VALID_STATES : set of str
    Allowed presence state values: ``{"active", "idle", "hidden", "offline"}``.
"""

# From the python standard library
import time
import sqlite3

# From Flask
from flask import g, session, request, Blueprint

# Local Imports
from . import common
from .paths import data_dir

presence_bp = Blueprint("presence", __name__)

_VALID_STATES = {"active", "idle", "hidden", "offline"}
# Manual presence overrides a user can pick in the account modal.  These map to
# the visible dot states: active -> "Online", idle -> "Away", offline ->
# "Offline".  ``None`` (Automatic) clears the override and falls back to the
# live, activity-derived state.
_VALID_OVERRIDES = {"active", "idle", "offline"}

# How long a user may go without a presence write before they count as
# offline. The client re-sends its state every 30 s (the heartbeat in
# static/chat-sidebar.js), and browsers throttle timers in background tabs to
# about once a minute, so this allows several missed beats. A browser that
# crashes or a laptop that sleeps sends nothing, and drops off after this long.
PRESENCE_TIMEOUT = 180

# With several tabs open, an unused background tab keeps beating "hidden"
# while another is in use. A heartbeat therefore may not demote an "active"
# user while some tab has reported "active" this recently (2.5 beats), or the
# user would flicker between active and away every beat. A real change (going
# idle, hiding the tab) is not a heartbeat and always applies.
ACTIVE_HOLD = 75

# What other users are shown. "idle" (no input for 5 minutes) and "hidden"
# (tab in the background) both read as away, so moving between the two does
# not restart the "away for …" clock.
_STATE_GROUP = {
    "active": "active",
    "idle": "away",
    "hidden": "away",
    "offline": "offline",
}
_WAL = "PRAGMA journal_mode=WAL"

PRESENCE_DB = str(data_dir() / "presence.db")


def _init_tables():
    """Create all required tables in ``presence.db`` if they do not exist.

    Called unconditionally at module import time.  Uses
    ``CREATE TABLE IF NOT EXISTS`` throughout, so repeated calls are safe.

    **Tables created:**

    * ``presence`` — tracks each user's last-seen timestamp and state.
    * ``typing`` — records when a user was last observed typing in a channel.
    * ``read_receipts`` — permanent log of which users have read which
      messages.
    * ``message_reactions`` — stores each (channel, message, emoji, user)
      reaction tuple.
    * ``private_channels`` — one row per private channel with name, creator,
      and creation timestamp.
    * ``private_channel_members`` — one row per (channel_id, username) pair
      recording membership and join timestamp.
    * ``meetings`` — one row per meeting link (see :mod:`minimost.meetings`).
    * ``private_rooms`` — one row per private voice room.
    * ``private_room_members`` — one row per (room_id, username) pair.

    :returns: None
    """
    db = common.connect(PRESENCE_DB)
    db.execute("PRAGMA auto_vacuum = INCREMENTAL")
    db.execute(_WAL)
    db.execute("""
        CREATE TABLE IF NOT EXISTS presence (
            user TEXT PRIMARY KEY,
            last_seen INTEGER NOT NULL,
            state TEXT NOT NULL,
            override TEXT
        )
    """)
    # Migration: add the manual presence override column for databases that
    # predate the account modal's "appear online/away/offline" feature.
    try:
        db.execute("ALTER TABLE presence ADD COLUMN override TEXT")
    except sqlite3.OperationalError:
        pass
    # Migration: when the user last moved between active / away / offline,
    # for the "away 30 minutes" hover text. NULL on older rows, which fall back
    # to last_seen until their next change.
    try:
        db.execute("ALTER TABLE presence ADD COLUMN state_since INTEGER")
    except sqlite3.OperationalError:
        pass
    # Migration: when any tab last reported "active"; see ACTIVE_HOLD.
    try:
        db.execute("ALTER TABLE presence ADD COLUMN active_seen INTEGER")
    except sqlite3.OperationalError:
        pass
    db.execute("""
        CREATE TABLE IF NOT EXISTS typing (
            user    TEXT NOT NULL,
            channel TEXT NOT NULL,
            ts      INTEGER NOT NULL,
            PRIMARY KEY (user, channel)
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS read_receipts (
            channel TEXT NOT NULL,
            msg_ts  REAL NOT NULL,
            reader  TEXT NOT NULL,
            PRIMARY KEY (channel, msg_ts, reader)
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS message_reactions (
            channel TEXT NOT NULL,
            msg_ts  REAL NOT NULL,
            emoji   TEXT NOT NULL,
            reactor TEXT NOT NULL,
            PRIMARY KEY (channel, msg_ts, emoji, reactor)
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS private_channels (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            name       TEXT NOT NULL,
            created_by TEXT NOT NULL,
            created_ts REAL NOT NULL
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS private_channel_members (
            channel_id       INTEGER NOT NULL,
            username         TEXT NOT NULL,
            joined_ts        REAL NOT NULL,
            history_start_ts REAL,
            PRIMARY KEY (channel_id, username),
            FOREIGN KEY (channel_id) REFERENCES private_channels(id)
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS calls (
            call_id        TEXT PRIMARY KEY,
            channel        TEXT NOT NULL,
            initiator      TEXT NOT NULL,
            state          TEXT NOT NULL DEFAULT 'ringing',
            started_ts     REAL NOT NULL,
            answered_ts    REAL,
            ended_ts       REAL,
            screenshare_user TEXT
        )
    """)
    # Migration: add screenshare_user for existing databases that predate group calling
    try:
        db.execute("ALTER TABLE calls ADD COLUMN screenshare_user TEXT")
    except sqlite3.OperationalError:
        pass
    db.execute("""
        CREATE TABLE IF NOT EXISTS call_participants (
            call_id   TEXT NOT NULL,
            username  TEXT NOT NULL,
            role      TEXT NOT NULL DEFAULT 'participant',
            state     TEXT NOT NULL DEFAULT 'pending',
            joined_ts REAL,
            left_ts   REAL,
            sharing   INTEGER NOT NULL DEFAULT 0,
            invited_ts REAL,
            last_seen_ts REAL,
            PRIMARY KEY (call_id, username),
            FOREIGN KEY (call_id) REFERENCES calls(call_id)
        )
    """)
    # Migration: `sharing` records screen sharing per participant.  Several
    # people may share at once, which the single calls.screenshare_user column
    # cannot express; that column is kept as the "most recent sharer" hint.
    try:
        db.execute(
            "ALTER TABLE call_participants"
            " ADD COLUMN sharing INTEGER NOT NULL DEFAULT 0"
        )
    except sqlite3.OperationalError:
        pass
    # Migration: `invited_ts` bounds how long an unanswered invitation rings,
    # and `last_seen_ts` is the in-call heartbeat — the state poll every client
    # already runs while it is on a call.  Between them they tell a participant
    # who is genuinely there from a row left behind by a browser that died.
    for _column in ("invited_ts REAL", "last_seen_ts REAL", "invited_by TEXT"):
        try:
            db.execute(f"ALTER TABLE call_participants ADD COLUMN {_column}")
        except sqlite3.OperationalError:
            pass
    db.execute("""
        CREATE TABLE IF NOT EXISTS call_signals (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            call_id     TEXT NOT NULL,
            from_user   TEXT NOT NULL,
            to_user     TEXT NOT NULL,
            signal_type TEXT NOT NULL,
            payload     TEXT NOT NULL,
            ts          REAL NOT NULL
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS screenshares (
            share_id   TEXT PRIMARY KEY,
            channel    TEXT NOT NULL,
            sharer     TEXT NOT NULL,
            state      TEXT NOT NULL DEFAULT 'active',
            started_ts REAL NOT NULL,
            ended_ts   REAL,
            last_seen_ts REAL
        )
    """)
    # Migration: the sharer's heartbeat, like the one of a call's participants.
    try:
        db.execute("ALTER TABLE screenshares ADD COLUMN last_seen_ts REAL")
    except sqlite3.OperationalError:
        pass
    # Kept beside the call tables so that joining can check the meeting and
    # create its call in one transaction.  AUTOINCREMENT matters: calls refer to
    # a meeting as "meeting:<id>", so an ID must never be used again.
    db.execute("""
        CREATE TABLE IF NOT EXISTS meetings (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            token      TEXT NOT NULL UNIQUE,
            title      TEXT NOT NULL,
            created_by TEXT NOT NULL,
            created_ts REAL NOT NULL,
            expires_ts REAL NOT NULL,
            revoked_ts REAL
        )
    """)
    # AUTOINCREMENT for the same reason: a room's call is "private-room:<id>".
    db.execute("""
        CREATE TABLE IF NOT EXISTS private_rooms (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            name       TEXT NOT NULL,
            created_by TEXT NOT NULL,
            created_ts REAL NOT NULL
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS private_room_members (
            room_id   INTEGER NOT NULL,
            username  TEXT NOT NULL,
            joined_ts REAL NOT NULL,
            PRIMARY KEY (room_id, username),
            FOREIGN KEY (room_id) REFERENCES private_rooms(id)
        )
    """)
    # A single monotonic counter bumped on every state-changing write. The SSE
    # push stream (minimost.events) watches it instead of re-running every
    # collector on a timer: while it is unchanged, no per-user query runs, and
    # a write in any worker is visible to a stream held open in another because
    # the counter lives in this shared, WAL-mode database.
    db.execute("""
        CREATE TABLE IF NOT EXISTS event_signal (
            id  INTEGER PRIMARY KEY CHECK (id = 1),
            gen INTEGER NOT NULL DEFAULT 0
        )
    """)
    db.execute("INSERT OR IGNORE INTO event_signal (id, gen) VALUES (1, 0)")
    db.commit()
    # One-time migration: if auto_vacuum was never enabled, VACUUM to compact
    # the database and permanently store the new auto_vacuum setting.
    if db.execute("PRAGMA auto_vacuum").fetchone()[0] == 0:
        db.execute("VACUUM")
    db.close()


_init_tables()


def bump_event_signal() -> None:
    """Increment the shared change counter to wake held-open SSE streams.

    Called once per state-changing request (see the ``after_request`` hook in
    :func:`minimost.create_app`). The write is a single-row ``UPDATE`` on a
    WAL-mode table, so it is cheap and safe under concurrent workers. Failures
    are swallowed: a bump only makes a push *prompt*, it is not the only thing
    that triggers one. Every collector still re-runs on its own time-driven
    floor without any bump — the time-decaying ones (presence, typing, calls) on
    their short intervals and the message collector on its slower reconcile
    (:data:`minimost.events._MESSAGE_RECONCILE_SECONDS`) — so a dropped bump just
    delays delivery to that next reconcile instead of stranding it, and must
    never break the originating request.
    """
    try:
        db = common.connect(PRESENCE_DB)
        db.execute(_WAL)
        db.execute("UPDATE event_signal SET gen = gen + 1 WHERE id = 1")
        db.commit()
        db.close()
    except Exception:  # noqa: BLE001  # nosec B110 — telemetry, never fatal
        pass


def read_event_signal(conn=None) -> int:
    """Return the current value of the shared change counter.

    The SSE stream reads this on a short tick to decide whether any write has
    happened since it last looked. *conn* lets the caller reuse a long-lived
    connection (the stream opens one for its lifetime) to avoid per-read connect
    overhead on the hot path. Returns ``0`` if the counter cannot be read.
    """
    try:
        owns = conn is None
        if owns:
            conn = common.connect(PRESENCE_DB)
            conn.execute(_WAL)
        row = conn.execute("SELECT gen FROM event_signal WHERE id = 1").fetchone()
        if owns:
            conn.close()
        return int(row[0]) if row else 0
    except Exception:  # noqa: BLE001 — fall back to "no change known"
        return 0


def _can_access_channel(channel: str, user: str) -> bool:
    """Return ``True`` if *user* may use *channel*.

    Defers to :func:`minimost.chat.is_valid_channel` (public channels, private
    channels they belong to, DMs they participate in). Imported lazily because
    ``chat`` imports this module at load time, so a top-level import would be
    circular. If the check itself raises (a wiring bug, never attacker input)
    we fail open so typing indicators keep working — the data at stake is only
    a transient "X is typing…" hint.
    """
    try:
        from .chat import is_valid_channel

        return is_valid_channel(channel, user)
    except Exception:
        return True


@presence_bp.route("/typing/<channel>", methods=["POST"])
def typing_start(channel):
    """Record that the current user is typing in a channel.

    Route: ``POST /typing/<channel>``

    Does **not** require the ``@login_required`` decorator — if the session
    is missing, the request is silently dropped (``204 No Content``) rather
    than redirecting to the login page.  This avoids a redirect loop when the
    client sends typing notifications for a brief period after a session
    expiry.

    The timestamp is written to the ``typing`` table using
    ``INSERT OR REPLACE``, so the row for ``(user, channel)`` is updated in
    place on each call.

    :param channel: The channel name or DM identifier.
    :type channel: str
    :returns: Empty body with HTTP 204 No Content.
    :rtype: flask.Response
    """
    user = session.get("user")
    if user and _can_access_channel(channel, user):
        now = int(time.time())
        db = common.connect(PRESENCE_DB)
        db.execute(_WAL)
        db.execute(
            "INSERT OR REPLACE INTO typing (user, channel, ts) VALUES (?, ?, ?)",
            (user, channel, now),
        )
        db.commit()
        db.close()
    return "", 204


def clear_typing(user: str, channel: str) -> None:
    """Forget that *user* is typing in *channel*.

    Called when they send a message: the message they were typing has arrived,
    so leaving the row to age out would keep "X is typing…" on everyone's
    screen for up to five seconds underneath the very message it announced.
    Best-effort, like the indicator itself.
    """
    try:
        db = common.connect(PRESENCE_DB)
        db.execute(_WAL)
        db.execute("DELETE FROM typing WHERE user = ? AND channel = ?", (user, channel))
        db.commit()
        db.close()
    except sqlite3.Error:
        pass


@presence_bp.route("/typing/<channel>", methods=["GET"])
def typing_get(channel):
    """Return the list of users currently typing in a channel.

    Route: ``GET /typing/<channel>``

    A user is considered to be "currently typing" if their ``ts`` in the
    ``typing`` table is within the last **5 seconds**.  The current user is
    excluded from the result so they never see their own typing indicator.

    The client polls this endpoint every second and displays a
    ``"<user> is typing…"`` banner in the chat area.

    :param channel: The channel name or DM identifier.
    :type channel: str
    :returns: JSON array of usernames who are currently typing,
        e.g. ``["alice", "bob"]``.  Returns ``[]`` if the session is
        missing or no one is typing.
    :rtype: flask.Response (application/json)
    """
    user = session.get("user")
    if not user or not _can_access_channel(channel, user):
        return []
    cutoff = int(time.time()) - 5
    db = common.connect(PRESENCE_DB)
    db.execute(_WAL)
    rows = db.execute(
        "SELECT user FROM typing WHERE channel = ? AND ts >= ? AND user != ?",
        (channel, cutoff, user),
    ).fetchall()
    db.close()
    return [r[0] for r in rows]


@presence_bp.route("/presence", methods=["POST"])
def presence():
    """Update the current user's presence state.

    Route: ``POST /presence``

    Accepts a JSON body with a ``state`` key.  Valid values are defined by
    :data:`_VALID_STATES`: ``"active"``, ``"idle"``, ``"hidden"``,
    ``"offline"``.

    The client sends this request:

    * Immediately when the page's ``visibilitychange`` event fires
      (``"hidden"`` when the tab goes to the background,
      ``"active"`` when it returns).
    * After detecting 5 minutes of keyboard/mouse inactivity (``"idle"``).
    * On a 30-second heartbeat, re-sending the current state, to keep
      ``last_seen`` fresh (see :data:`PRESENCE_TIMEOUT`).

    Silently returns ``204`` if the session is missing or the state is
    invalid.

    Request body (JSON):
        **state** (str): One of ``"active"``, ``"idle"``, ``"hidden"``,
        ``"offline"``.
        **heartbeat** (bool, optional): ``true`` on the periodic re-send;
        see :data:`ACTIVE_HOLD`.

    :returns: Empty body with HTTP 204 No Content.
    :rtype: flask.Response
    """
    user = session.get("user")
    if user:
        data = request.get_json(silent=True) or {}
        state = data.get("state")
        if not update_presence(user, state, heartbeat=data.get("heartbeat") is True):
            # A heartbeat changes nothing anyone sees, so don't wake every
            # open SSE stream for it (see minimost._signal_state_change).
            g.skip_event_signal = True
    return "", 204


@presence_bp.route("/presence/override", methods=["POST"])
def presence_override():
    """Set or clear the current user's manual presence override.

    Route: ``POST /presence/override``

    The account modal lets a user pin how they appear to others regardless of
    their real activity.  Accepts a JSON body with an ``override`` key:

    * ``"active"`` / ``"idle"`` / ``"offline"`` — appear Online / Away /
      Offline.
    * ``null``, ``""`` or ``"auto"`` — clear the override (Automatic), so the
      live activity-derived state is shown again.

    Silently returns ``204`` if the session is missing or the value is invalid.

    :returns: Empty body with HTTP 204 No Content.
    :rtype: flask.Response
    """
    user = session.get("user")
    if user:
        data = request.get_json(silent=True) or {}
        override = data.get("override")
        if override in ("", "auto", None):
            override = None
        set_override(user, override)
    return "", 204


@presence_bp.route("/presence/override", methods=["GET"])
def presence_override_get():
    """Return the current user's manual presence override.

    Route: ``GET /presence/override``

    Lets the account modal pre-select the active choice after a reload, since
    overrides persist server-side in ``presence.db``.

    :returns: JSON object ``{"override": <state-or-null>}`` where the value is
        ``"active"``, ``"idle"``, ``"offline"`` or ``null`` (Automatic).
    :rtype: flask.Response (application/json)
    """
    user = session.get("user")
    if not user:
        return {"override": None}
    db = common.connect(PRESENCE_DB)
    db.execute(_WAL)
    row = db.execute("SELECT override FROM presence WHERE user = ?", (user,)).fetchone()
    db.close()
    return {"override": row[0] if row else None}


def reset_all_offline() -> None:
    """Reset every user's presence to ``"offline"`` and clear manual overrides.

    Called once at application startup so that stale presence records from a
    previous server run (e.g. users who were ``"active"`` or ``"hidden"`` when
    the server was stopped) do not mislead other users.  Any manual presence
    overrides are cleared too, so a stale "appear online" override can't keep a
    logged-out user looking active across a restart.

    :returns: None
    """
    db = common.connect(PRESENCE_DB)
    db.execute(_WAL)
    # Anyone still marked online was last really here at their last beat, not
    # at this restart, so that is when they went offline.
    db.execute("UPDATE presence SET state_since = last_seen WHERE state != 'offline'")
    db.execute("UPDATE presence SET state = 'offline', override = NULL")
    db.commit()
    db.close()


def _next_presence(row, state, heartbeat, now):
    """Decide a user's new presence row from their current one and a report.

    :param row: ``(state, last_seen, state_since, active_seen)`` or ``None``.
    :returns: ``(state, state_since, changed, active_seen)`` to store.
    """
    active_seen = now if state == "active" else None
    if row is None:
        return state, now, True, active_seen
    old_state, last_seen, old_since, old_active_seen = row
    if active_seen is None:
        active_seen = old_active_seen
    stale = last_seen < now - PRESENCE_TIMEOUT
    if (
        heartbeat
        and not stale
        and old_state == "active"
        and state != "active"
        and (old_active_seen or 0) >= now - ACTIVE_HOLD
    ):
        # Another tab is still in use; this one is just idle or hidden.
        state = "active"
    if stale:
        # They dropped off without saying so (crash, sleep), so to everyone
        # else they have been offline since their last beat. Coming back
        # starts a new spell now; still offline keeps it.
        since = last_seen if state == "offline" else now
    elif _STATE_GROUP[old_state] == _STATE_GROUP[state]:
        since = old_since if old_since is not None else last_seen
    else:
        since = now
    return state, since, stale or old_state != state, active_seen


def update_presence(user: str, state, heartbeat: bool = False) -> bool:
    """Write a presence record directly to ``presence.db``.

    This function is the shared implementation used by both the
    ``/presence`` HTTP route and the :func:`minimost.auth.logout` view
    (which sets the user's state to ``"offline"`` before clearing the
    session).

    If *state* is not in :data:`_VALID_STATES` the function returns
    immediately without writing anything.

    :param user: The username whose presence should be updated.
    :type user: str
    :param state: New presence state — one of ``"active"``, ``"idle"``,
        ``"hidden"``, ``"offline"``.
    :type state: str
    :param heartbeat: ``True`` for the client's periodic re-send of its
        current state, which may not demote a user another tab still shows
        as active (see :data:`ACTIVE_HOLD`).
    :returns: ``True`` if what other users see changed (a different state, or
        a user returning after timing out), ``False`` for a plain heartbeat.
    :rtype: bool
    """
    if state not in _VALID_STATES:
        return False
    now = int(time.time())
    db = common.connect(PRESENCE_DB, isolation_level=None)
    db.execute(_WAL)
    try:
        # Read and write under one lock so two tabs reporting at once cannot
        # both decide they changed the state.
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT state, last_seen, state_since, active_seen FROM presence"
            " WHERE user = ?",
            (user,),
        ).fetchone()
        state, since, changed, active_seen = _next_presence(row, state, heartbeat, now)
        db.execute(
            "INSERT INTO presence"
            " (user, last_seen, state, state_since, active_seen)"
            " VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(user) DO UPDATE SET last_seen = excluded.last_seen, "
            "state = excluded.state, state_since = excluded.state_since, "
            "active_seen = excluded.active_seen",
            (user, now, state, since, active_seen),
        )
        db.execute("COMMIT")
    except Exception:
        db.execute("ROLLBACK")
        raise
    finally:
        db.close()
    return changed


def presence_status(user: str) -> dict:
    """Return what other users should see of *user*'s presence.

    :returns: ``{"status": "active" | "away" | "offline", "for_seconds": int
        or None}``. ``for_seconds`` is how long they have been in that status,
        or ``None`` when it is unknown (never signed in) or must not be shown:
        a manual override such as "appear offline" would be given away by a
        "last active" time.
    """
    now = int(time.time())
    db = common.connect(PRESENCE_DB)
    db.execute(_WAL)
    row = db.execute(
        "SELECT state, last_seen, state_since, override FROM presence"
        " WHERE user = ?",
        (user,),
    ).fetchone()
    db.close()
    if row is None:
        return {"status": "offline", "for_seconds": None}
    state, last_seen, since, override = row
    if override:
        return {"status": _STATE_GROUP.get(override, "offline"), "for_seconds": None}
    if last_seen < now - PRESENCE_TIMEOUT:
        # No beat for a while: gone since the last one.
        return {"status": "offline", "for_seconds": max(0, now - last_seen)}
    if since is None:
        since = last_seen
    return {
        "status": _STATE_GROUP.get(state, "offline"),
        "for_seconds": max(0, now - since),
    }


def set_override(user: str, override) -> None:
    """Set or clear a user's manual presence override in ``presence.db``.

    Used by the ``/presence/override`` route and by
    :func:`minimost.auth.logout` (which clears the override on sign-out so a
    logged-out user can't keep an "appear online" override).

    Unlike :func:`update_presence`, this only touches the ``override`` column
    (and ``last_seen``); the live activity-derived ``state`` is left intact so
    that clearing the override falls straight back to the real state.

    If *override* is neither ``None`` nor a member of :data:`_VALID_OVERRIDES`
    the function returns immediately without writing anything.

    :param user: The username whose override should be updated.
    :type user: str
    :param override: ``"active"``, ``"idle"``, ``"offline"`` or ``None`` to
        clear the override (Automatic).
    :returns: None
    """
    if override is not None and override not in _VALID_OVERRIDES:
        return
    now = int(time.time())
    db = common.connect(PRESENCE_DB)
    db.execute(_WAL)
    db.execute(
        "INSERT INTO presence (user, last_seen, state, override) "
        "VALUES (?, ?, 'offline', ?) "
        "ON CONFLICT(user) DO UPDATE SET override = excluded.override, "
        "last_seen = excluded.last_seen",
        (user, now, override),
    )
    db.commit()
    db.close()
