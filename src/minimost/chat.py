"""
minimost.chat
=============

Core messaging routes: sending, receiving, editing, deleting, reacting, and
serving uploaded files.

This is the largest module in MiniMost and contains all business logic for
the chat interface, including:

* **Channel management helpers** — resolving participants, validating access
  for public channels, DMs, and private channels.
* **Message CRUD** — sending, fetching (with polling support), editing, and
  soft-deleting messages across every recipient's database simultaneously.
* **Reactions** — toggle emoji reactions stored atomically in the shared
  ``presence.db``.
* **Read receipts** — mark messages as read and query who has read them.
* **File serving** — authenticated delivery of image attachments.
* **Search** — full-text ``LIKE`` search across a user's message history.
* **Link previews** — delegate to :mod:`minimost.preview`.
* **Private channels** — create invite-only channels, manage membership, and
  rename channels.  Private channel state (membership, channel metadata) is
  stored in the shared ``presence.db`` so every member sees the same view.
  Private channels are identified throughout the app as ``"private:<id>"``
  where ``<id>`` is the auto-increment primary key from the
  ``private_channels`` table.

Module-level attributes
-----------------------
chat_bp : flask.Blueprint
    The Flask Blueprint that groups all chat-related routes.  Registered in
    :func:`minimost.create_app`.

ALLOWED_EXTENSIONS : set
    File extensions accepted for image uploads:
    ``{".jpg", ".jpeg", ".png", ".gif", ".webp"}``.

UPLOAD_DIR : pathlib.Path
    Absolute path to the ``uploads/`` directory where image attachments are
    stored.  Created at import time if it does not exist.

CHANNELS : list of str
    Public channel names loaded from ``channels.json`` at startup.  Defaults
    to ``["general"]`` if the file is absent or malformed.

VALID_REACTIONS : set of str
    Set of valid built-in reaction emoji names.  The ``/react/<msg_id>``
    endpoint accepts these plus existing custom emoji written as ``:name:``.

EMOJI_DIR : pathlib.Path
    Absolute path to the ``emojis/`` directory holding custom emoji images.

NOTIFICATION_SOUNDS : list of dict
    The new-message sounds a user can pick in Settings, as ``{"id", "name"}``
    entries loaded from ``static/notifications/sounds.json`` (written by
    ``tools/gen_sounds.py``).  The first entry is the default.
"""

# From the python standard library
from time import time
import sqlite3
import os
import re
import uuid
import zlib
import base64
import hashlib
import hmac
import html
import json
import math
from pathlib import Path
from urllib.parse import quote
from typing import List, Optional

# From Flask
from flask import (
    abort,
    current_app,
    request,
    jsonify,
    render_template,
    send_from_directory,
    session,
    url_for,
    Blueprint,
    Response,
)
from werkzeug.security import check_password_hash

# Local Imports
from . import audit
from . import common
from . import presence
from . import auth
from . import preview as preview_mod
from . import ratelimit
from .calls import leave_channel_calls
from .paths import data_dir, settings_file

chat_bp = Blueprint("chat", __name__)

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".gif", ".webp"}


def _max_upload_size_bytes() -> int:
    """Return the configured max upload size in bytes (default 25 MiB)."""
    try:
        data = json.loads(_SETTINGS_FILE.read_text())
        value = data.get("max_upload_size_mb")
        if isinstance(value, (int, float)) and value > 0:
            return int(value * 1024 * 1024)
    except (OSError, json.JSONDecodeError):
        pass
    return 25 * 1024 * 1024


def _check_upload_sizes(files, max_bytes: int):
    """Return an error tuple if any file exceeds *max_bytes*, else ``None``."""
    for f in files:
        if not hasattr(f, "filename") or not f.filename:
            continue
        f.stream.seek(0, 2)
        size = f.stream.tell()
        f.stream.seek(0)
        if size > max_bytes:
            mb = max_bytes // (1024 * 1024)
            return f"file too large (max {mb} MB)", 413
    return None


def _max_avatar_size_bytes() -> int:
    """Return the configured max avatar size in bytes (default 5 MiB)."""
    try:
        data = json.loads(_SETTINGS_FILE.read_text())
        value = data.get("max_avatar_size_mb")
        if isinstance(value, (int, float)) and value > 0:
            return int(value * 1024 * 1024)
    except (OSError, json.JSONDecodeError):
        pass
    return 5 * 1024 * 1024


def _max_emoji_size_bytes() -> int:
    """Return the configured max custom emoji size in bytes (default 512 KiB)."""
    try:
        data = json.loads(_SETTINGS_FILE.read_text())
        value = data.get("max_emoji_size_kb")
        if isinstance(value, (int, float)) and value > 0:
            return int(value * 1024)
    except (OSError, json.JSONDecodeError):
        pass
    return 512 * 1024


_WAL = "PRAGMA journal_mode=WAL"
_SQL_AVATAR = "SELECT avatar_file FROM user_settings WHERE username = ?"
_SQL_ENSURE_SETTINGS = "INSERT OR IGNORE INTO user_settings (username) VALUES (?)"
# Largest integer SQLite can store; binding a bigger one raises OverflowError.
_MAX_ROWID = 2**63 - 1
# Identifier prefix for private channels (``"private:<id>"``); see module docstring.
PRIVATE_CHANNEL_PREFIX = "private:"

# A private voice room goes when its last member does (see minimost.rooms).
_DELETE_EMPTY_ROOMS_SQL = (
    "DELETE FROM private_rooms"
    " WHERE id NOT IN (SELECT room_id FROM private_room_members)"
)
# Reused JSON error body for missing-message responses.
_NOT_FOUND = "not found"
# Ceiling on how many messages one channel may have pinned at once. The pin list
# is pushed in full to every open stream on the channel (see
# minimost.events._CHANNEL_COLLECTORS), so an unbounded list would grow the
# payload of every push without limit. It is also a usability floor: a hundred
# pins is the same as none.
MAX_PINS_PER_CHANNEL = 50
# How much of a pinned message's text the panel needs. The full body can be
# thousands of characters, and the list only ever renders one truncated line of
# it, so the rest is pure weight in a payload that is re-pushed on every change.
PIN_PREVIEW_CHARS = 300
# Ceiling on one user's bookmarks. Higher than the per-channel pin cap because a
# bookmark list spans every channel, but still bounded: the list is pushed in
# full on the user's own streams whenever it changes.
MAX_BOOKMARKS_PER_USER = 200
# Pending reminders one user may hold at once. Pushed in full on the user's own
# streams whenever the list changes, so it stays bounded like bookmarks.
MAX_REMINDERS_PER_USER = 100
# How far ahead a reminder may be set.
MAX_REMINDER_DAYS = 366
_INSERT_MSG_SQL = (
    "INSERT INTO messages (channel, sender, content, content_type, ts)"
    " VALUES (?, ?, ?, ?, ?)"
)


UPLOAD_DIR = data_dir() / "uploads"
UPLOAD_DIR.mkdir(exist_ok=True)

AVATAR_DIR = data_dir() / "avatars"
AVATAR_DIR.mkdir(exist_ok=True)

# Workspace-wide custom emoji images. Kept apart from uploads/ so the retention
# sweeps in minimost.clean never age them out.
EMOJI_DIR = data_dir() / "emojis"
EMOJI_DIR.mkdir(exist_ok=True)

# settings.json in the data root (the bundled one in a source checkout); see
# minimost.paths.settings_file.
_SETTINGS_FILE = settings_file()


def _load_channels() -> List[str]:
    """Load the list of public channels from ``settings.json``.

    Reads ``settings.json`` (see :func:`minimost.paths.settings_file`) and
    returns the value of the ``"channels"`` key.  Falls back to a single
    ``"general"`` channel if the file is absent, malformed, or missing the key.

    :returns: Ordered list of public channel name strings.
    :rtype: list of str
    """
    try:
        data = json.loads(_SETTINGS_FILE.read_text())
        channels = data.get("channels")
        if isinstance(channels, list) and channels:
            return channels
    except (OSError, json.JSONDecodeError):
        pass
    return ["general"]


CHANNELS = _load_channels()
MAX_CHANNEL_NAME_LEN = 80
# Upper bound on a single message body. Bounds per-message storage so a user
# can't post a multi-megabyte body (up to MAX_CONTENT_LENGTH) that bloats the
# shared message DB — and, where a size cap is configured, evicts other users'
# history. Generous enough for long pastes/code blocks.
MAX_MESSAGE_LEN = 10000

# Matches an ``@username`` mention.  The negative lookbehind for word
# characters, ``@`` and ``/`` prevents matching inside email addresses
# (``foo@bar``) and URLs (``.../@handle``).  Username charset mirrors the
# ``[A-Za-z0-9_-]`` rule enforced at signup (see auth._USERNAME_RE).
_MENTION_RE = re.compile(r"(?<![\w@/])@([A-Za-z0-9_-]+)")

# Code, fenced or inline. An ``@name`` in it is a decorator or an address.
_CODE_RE = re.compile(r"```.*?```|`[^`\n]+`", re.DOTALL)

# Reserved keyword: ``@everyone`` mentions the whole channel.  Stored as a
# sentinel in the ``mentions`` column instead of expanding to the (possibly
# large, possibly stale) member list.  Usernames can never collide with it
# because ``@`` is not a legal username character.
MENTION_EVERYONE = "@everyone"
# Keywords that mention the whole channel. ``@here`` is an alias of
# ``@everyone``: it behaves identically and is stored as the same sentinel.
# Both are reserved usernames (see auth._RESERVED_USERNAMES).
CHANNEL_MENTION_KEYWORDS = frozenset({"everyone", "here"})


def extract_mentions(text: str, channel: str) -> List[str]:
    """Return the channel members that are ``@``-mentioned in *text*.

    Parses every ``@name`` token out of *text* and keeps only those that
    resolve (case-insensitively) to an actual member of *channel*, leaving out
    any inside code.  The
    returned usernames use their canonical (stored) casing, in channel
    membership order.  Returns ``[]`` when *text* is empty or contains no
    valid mentions.

    The reserved keywords ``@everyone`` and ``@here`` mention the whole channel;
    when either is present the single-element list ``[MENTION_EVERYONE]`` is
    returned regardless of any other tokens, since it already covers every
    member.

    :param text: The raw message body.
    :type text: str
    :param channel: The channel the message is being posted to.
    :type channel: str
    :returns: Canonical usernames of mentioned channel members, or
        ``[MENTION_EVERYONE]`` for a channel-wide mention.
    :rtype: list of str
    """
    if not text:
        return []
    found = {name.lower() for name in _MENTION_RE.findall(_CODE_RE.sub(" ", text))}
    if not found:
        return []
    if found & CHANNEL_MENTION_KEYWORDS:
        return [MENTION_EVERYONE]
    return [u for u in channel_users(channel) if u.lower() in found]


def _mentions_json(text: str, channel: str):
    """Return a JSON-encoded mention list for *text*, or ``None`` if empty."""
    mentions = extract_mentions(text, channel)
    return json.dumps(mentions) if mentions else None


def _dedupe(names: List[str]) -> List[str]:
    """Return *names* with duplicates removed, preserving first-seen order."""
    seen = set()
    result = []
    for name in names:
        if name not in seen:
            seen.add(name)
            result.append(name)
    return result


def _canonical_username(name: str) -> Optional[str]:
    """Return the stored casing of *name*, or ``None`` if no such account exists.

    Account names are unique case-insensitively (signup rejects a name that
    collides with an existing one under ``COLLATE NOCASE``), but every
    membership and authorisation check compares them exactly. Anything that
    accepts a username from a client therefore has to resolve it back to the
    casing the account actually has, or it stores a member nobody can match.
    """
    lowered = (name or "").lower()
    for existing in all_users():
        if existing.lower() == lowered:
            return existing
    return None


def existing_users(names) -> List[str]:
    """Return those of *names* that are accounts, in the accounts' own casing.

    :param names: Usernames from a client; anything else in the list is skipped.
    """
    canonical = {u.lower(): u for u in all_users()}
    wanted = [n.strip().lower() for n in names if isinstance(n, str)]
    return _dedupe([canonical[n] for n in wanted if n in canonical])


def opt_float(value):
    """Parse *value* as a float, returning ``None`` for empty/invalid input.

    Used to coerce optional numeric query-string parameters (timestamp
    cursors, search date bounds) without raising on absent or malformed
    values. ``float()`` happily parses ``"nan"`` (any case, signed, padded),
    and NaN compares false against every timestamp, so it is rejected here
    rather than at each call site.

    :param value: The raw query-string value, or ``None``.
    :returns: The parsed float, or ``None`` if *value* is missing, invalid or
        NaN.
    :rtype: float or None
    """
    if not value:
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(parsed) else parsed


def _get_private_db():
    """Return an open WAL connection to the shared ``presence.db``.

    Configures the connection with WAL journal mode and ``sqlite3.Row``
    row factory so columns are accessible by name.  The caller is
    responsible for closing the returned connection.

    :returns: An open SQLite connection to ``presence.db``.
    :rtype: sqlite3.Connection
    """
    pdb = common.connect(presence.PRESENCE_DB)
    pdb.execute(_WAL)
    pdb.row_factory = sqlite3.Row
    return pdb


def get_private_channel_members(channel_id: int) -> List[str]:
    """Return the list of usernames that are members of a private channel.

    Queries the ``private_channel_members`` table in ``presence.db`` for
    all rows matching *channel_id* and returns the corresponding usernames.
    Returns an empty list if the channel does not exist or has no members.

    :param channel_id: The integer primary key of the private channel.
    :type channel_id: int
    :returns: Usernames of all current members, in insertion order.
    :rtype: list of str
    """
    pdb = _get_private_db()
    rows = pdb.execute(
        "SELECT username FROM private_channel_members WHERE channel_id = ?",
        (channel_id,),
    ).fetchall()
    pdb.close()
    return [r[0] for r in rows]


def get_db(username: Optional[str] = None):
    """Open and return a connection to the shared message database.

    The connection is configured with:

    * **WAL journal mode** — readers (the 500 ms pollers) never block the single
      writer, so many users can read concurrently while one message is written.
    * **``row_factory = sqlite3.Row``** — rows can be accessed by column name
      (e.g. ``row["sender"]``) in addition to integer index.

    The caller is responsible for closing the returned connection.

    :param username: Ignored. Retained so existing call sites that passed a
        username (from the former per-user-database model) keep working.
    :returns: An open SQLite database connection to the shared database.
    :rtype: sqlite3.Connection

    Example::

        db = get_db()
        rows = db.execute("SELECT * FROM messages WHERE channel = ?", ("general",)).fetchall()
        db.close()
    """
    db = common.connect(common.shared_db_path())
    db.execute(_WAL)
    db.row_factory = sqlite3.Row
    return db


def begin_write(db) -> float:
    """Take the write lock on *db* and return the time to record the change at.

    Open pages follow a channel with a cursor: "what changed after this time".
    That only works if changes are committed in the order of their times, so
    the time has to be read once nobody else can write. Read any earlier, and a
    change held up by another one appears behind cursors that have already
    passed it, and those pages never show it.
    """
    db.execute("BEGIN IMMEDIATE")
    return time()


def post_notice(channel: str, content: str, quiet: bool = True) -> None:
    """Post a message from MiniMost itself, such as "X renamed the channel".

    A *quiet* one is there to be read but is not counted as unread, so it does
    not ring or light up a badge. A missed call is not quiet.
    """
    kind = "notice" if quiet else "system"
    db = get_db()
    try:
        ts = begin_write(db)
        db.execute(_INSERT_MSG_SQL, (channel, "system", content, kind, ts))
        db.commit()
    finally:
        db.close()


def _advance_read(db, user: str, channel: str, ts: float) -> None:
    """Move *user*'s read watermark for *channel* forward to at least *ts*.

    The watermark only ever advances — a stale concurrent write can't rewind it
    — so unread counts and read receipts stay monotonic.
    """
    db.execute(
        "INSERT INTO read_state (user, channel, last_read_ts) VALUES (?, ?, ?) "
        "ON CONFLICT(user, channel) DO UPDATE SET "
        "last_read_ts = MAX(last_read_ts, excluded.last_read_ts)",
        (user, channel, ts),
    )


def _history_start(channel: str, user: str):
    """Return the timestamp before which *user* may not see *channel*'s history.

    Private-channel members added after creation get a ``history_start_ts`` so
    they don't see the backlog. Returns ``None`` when there is no cutoff (public
    channels, DMs, founding members).
    """
    if not channel.startswith(PRIVATE_CHANNEL_PREFIX):
        return None
    try:
        channel_id = int(channel.split(":")[1])
    except (ValueError, IndexError):
        return None
    pdb = _get_private_db()
    row = pdb.execute(
        "SELECT history_start_ts FROM private_channel_members "
        "WHERE channel_id = ? AND username = ?",
        (channel_id, user),
    ).fetchone()
    pdb.close()
    return row["history_start_ts"] if row else None


def _can_read_since(channel: str, ts: float, user: str) -> bool:
    """Return ``True`` if *user* may read a message sent to *channel* at *ts*.

    Combines the two halves of read access: being allowed into the channel, and
    the message not predating a late joiner's :func:`_history_start`.
    """
    if not is_valid_channel(channel, user):
        return False
    start = _history_start(channel, user)
    return start is None or ts >= start


def _readable_message(db, msg_id: int, user: str, include_deleted: bool = False):
    """Return message *msg_id* if *user* may read it, else ``None``.

    Every route that takes a message ID from the client must look it up here.
    IDs are sequential and so easy to guess, and all messages share one table,
    so nothing else stands between an ID and a conversation the caller is not
    in.  Callers answer ``None`` with one 404 whatever the reason, so that
    guessing IDs reveals nothing about which messages exist.

    :param db: Open connection to the message database.
    :param msg_id: The message's primary key, unchecked.
    :param user: The requesting username.
    :param include_deleted: Also return a soft-deleted message.
    :returns: The row, or ``None`` if the message is missing, deleted, or not
        the caller's to read.
    :rtype: sqlite3.Row or None
    """
    if not 0 < msg_id <= _MAX_ROWID:
        return None
    row = db.execute(
        "SELECT id, channel, sender, content, filename, ts, deleted"
        " FROM messages WHERE id = ?",
        (msg_id,),
    ).fetchone()
    if not row or (row["deleted"] and not include_deleted):
        return None
    return row if _can_read_since(row["channel"], row["ts"], user) else None


# SQL ``LIKE`` treats ``_`` as a single-character wildcard and ``%`` as a
# multi-character one.  Usernames may contain ``_`` (see auth._USERNAME_RE), so
# interpolating one straight into a DM-channel ``LIKE`` pattern lets a user
# named ``a_ice`` match ``dm:alice:...`` and read conversations they are not a
# party to.  Every pattern built from a username must be escaped with this and
# paired with an ``ESCAPE '\'`` clause.
_LIKE_ESCAPE = "\\"


def _like_literal(value: str) -> str:
    """Escape ``LIKE`` metacharacters so *value* only matches itself.

    The backslash is escaped first so it can serve as the escape character for
    the wildcards that follow.

    :param value: Raw text to embed in a ``LIKE`` pattern (e.g. a username).
    :returns: The same text with ``\\``, ``%`` and ``_`` backslash-escaped.
    :rtype: str
    """
    return (
        value.replace(_LIKE_ESCAPE, _LIKE_ESCAPE * 2)
        .replace("%", _LIKE_ESCAPE + "%")
        .replace("_", _LIKE_ESCAPE + "_")
    )


def _search_access(user):
    """Build the channel-access filter for a shared-database search.

    Returns ``(clause, params, history_starts)`` where *clause* restricts a
    ``messages m`` query to channels *user* may read — public channels, the
    private channels they belong to, and their own DMs — and *history_starts*
    maps a private channel to the timestamp before which the user must not see
    its backlog (so late joiners can't search history from before they joined).
    """
    allowed = list(CHANNELS)
    history_starts = {}
    pdb = _get_private_db()
    rows = pdb.execute(
        "SELECT channel_id, history_start_ts FROM private_channel_members "
        "WHERE username = ?",
        (user,),
    ).fetchall()
    pdb.close()
    for r in rows:
        ch = f"{PRIVATE_CHANNEL_PREFIX}{r['channel_id']}"
        allowed.append(ch)
        if r["history_start_ts"] is not None:
            history_starts[ch] = r["history_start_ts"]

    placeholders = ",".join("?" * len(allowed)) if allowed else "NULL"
    clause = (
        f"(m.channel IN ({placeholders})"
        " OR m.channel LIKE 'dm:' || ? || ':%' ESCAPE '\\'"
        " OR m.channel LIKE 'dm:%:' || ? ESCAPE '\\'"
        " OR m.channel LIKE 'dm:%:' || ? || ':%' ESCAPE '\\')"
    )
    like_user = _like_literal(user)
    return clause, [*allowed, like_user, like_user, like_user], history_starts


def all_users() -> List[str]:
    """Return a list of every registered username.

    Queries the shared ``auth.db`` database and returns every username in
    the ``users`` table.  The order is undefined (SQLite row insertion order).

    This is used to determine the recipient list when sending a message to a
    public channel — every registered user receives a copy of every public
    channel message.

    :returns: List of usernames for all registered accounts.
    :rtype: list of str
    """
    db = common.connect(auth.AUTH_DB)
    db.execute(_WAL)
    rows = db.execute("SELECT username FROM users").fetchall()
    db.close()
    return [r[0] for r in rows]


def normalize_dm(users: List[str]) -> str:
    """Return the canonical DM channel identifier for a set of participants.

    DM channels are identified by the string ``"dm:"`` followed by the
    sorted, colon-separated participant usernames.  Sorting ensures that
    ``normalize_dm(["bob", "alice"])`` and ``normalize_dm(["alice", "bob"])``
    both return the same string, preventing duplicate conversations from
    being created with different orderings.

    :param users: List of usernames that are participants in the DM.
        Duplicates are removed before sorting.
    :type users: list of str
    :returns: Canonical DM channel string, e.g. ``"dm:alice:bob"``.
    :rtype: str

    Example::

        normalize_dm(["charlie", "alice"])
        # returns "dm:alice:charlie"
    """
    users = sorted(set(users))
    return "dm:" + ":".join(users)


def channel_users(channel: str) -> List[str]:
    """Return the list of users who should receive messages on a channel.

    * For **DM channels** (``"dm:user1:user2:..."``): the participants are
      parsed directly from the channel string.
    * For **private channels** (``"private:<id>"``): the member list is
      fetched from the ``private_channel_members`` table in ``presence.db``
      via :func:`get_private_channel_members`.  Returns ``[]`` if the
      channel ID is invalid.
    * For **public channels**: every registered user is a recipient, so
      :func:`all_users` is called.

    This list is used by the send, edit, delete, and react routes to
    determine which per-user databases must be updated.

    :param channel: The channel name, DM identifier, or private channel
        identifier (``"private:<id>"``).
    :type channel: str
    :returns: List of usernames that are members of *channel*.
    :rtype: list of str

    Example::

        channel_users("dm:alice:bob")     # ["alice", "bob"]
        channel_users("private:3")        # members of private channel 3
        channel_users("general")          # all registered users
    """
    if channel.startswith("dm:"):
        return channel.split(":")[1:]
    if channel.startswith(PRIVATE_CHANNEL_PREFIX):
        try:
            return get_private_channel_members(int(channel.split(":")[1]))
        except (ValueError, IndexError):
            return []
    return all_users()


def unknown_dm_participants(channel: str) -> List[str]:
    """Return the participants of DM *channel* that have no account.

    A DM channel is addressed by name, not created through any endpoint, so
    ``is_valid_channel`` only asks whether the caller is one of the participants
    — which is true of ``dm:ghost:alice`` just as much as ``dm:bob:alice``. A
    name that was mistyped, or merely mis-cased ("Bob" for the account "bob"),
    therefore opened a conversation that looked completely normal and that
    nobody was on the other end of: every message posted to it went nowhere,
    with no error and no way to tell.

    Checked when posting rather than inside :func:`is_valid_channel`, which runs
    on every read of every channel and would gain an ``auth.db`` lookup for it.

    :param channel: A ``dm:`` channel identifier.
    :returns: The participant names with no matching account, in channel order.
    :rtype: list of str
    """
    if not channel.startswith("dm:"):
        return []
    registered = set(all_users())
    return [u for u in channel.split(":")[1:] if u not in registered]


def is_valid_channel(channel: str, user: str) -> bool:
    """Return ``True`` only if *user* is permitted to access *channel*.

    Three access rules apply:

    * **DM channels** — the channel string must have at least two
      participants (``len(parts) >= 3``) and *user* must be one of them.
    * **Private channels** — *user* must appear in the
      ``private_channel_members`` table for the given channel ID (looked up
      via :func:`get_private_channel_members`).  Returns ``False`` if the
      ID is malformed or the channel does not exist.
    * **Public channels** — *channel* must appear in the :data:`CHANNELS`
      list loaded from ``channels.json``.

    This function is called by the :func:`send` route before writing any
    data, and is the primary authorization check for channel access.

    :param channel: The channel name, DM identifier, or private channel
        identifier (``"private:<id>"``).
    :type channel: str
    :param user: The username attempting to access the channel.
    :type user: str
    :returns: ``True`` if access is permitted, ``False`` otherwise.
    :rtype: bool

    Example::

        is_valid_channel("dm:alice:bob", "alice")    # True
        is_valid_channel("dm:alice:bob", "charlie")  # False
        is_valid_channel("private:3", "alice")       # True if alice is a member
        is_valid_channel("general", "alice")         # True (if "general" in CHANNELS)
        is_valid_channel("secret", "alice")          # False (not in CHANNELS)
    """
    if channel.startswith("dm:"):
        parts = channel.split(":")
        # One conversation has one name: "dm:b:a" would be a second, separate one.
        canonical = channel == normalize_dm(parts[1:])
        return len(parts) >= 3 and user in parts[1:] and canonical
    if channel.startswith(PRIVATE_CHANNEL_PREFIX):
        try:
            if channel != f"{PRIVATE_CHANNEL_PREFIX}{int(channel.split(':')[1])}":
                return False
            return user in get_private_channel_members(int(channel.split(":")[1]))
        except (ValueError, IndexError):
            return False
    return channel in CHANNELS


@chat_bp.route("/channels", methods=["GET"])
@auth.login_required
def channels():
    """Return the list of public channel names.

    Route: ``GET /channels``

    Requires authentication.  Returns the :data:`CHANNELS` list that was
    loaded from ``channels.json`` at application startup.  The client uses
    this list to build the channel sidebar.

    :returns: JSON array of channel name strings,
        e.g. ``["general", "software", "off-topic"]``.
    :rtype: flask.Response (application/json)
    """
    return jsonify(CHANNELS)


@chat_bp.route("/channel_unreads", methods=["GET"])
@auth.login_required
def channel_unreads():
    """Return unread message counts for every public channel.

    Route: ``GET /channel_unreads``

    Requires authentication.  For each public channel, counts messages not
    sent by the user (``sender != user``) and not deleted (``deleted = 0``)
    whose ``ts`` is newer than the user's per-channel read watermark
    (``read_state.last_read_ts``).

    All channels in :data:`CHANNELS` are included in the response — those
    with no unread messages are returned with a count of ``0``.

    :returns: JSON object mapping each public channel name to its unread
        count, e.g. ``{"general": 3, "software": 0, "off-topic": 1}``.
    :rtype: flask.Response (application/json)
    """
    user = session["user"]
    db = get_db()
    # One statement per channel, with the read watermark as a scalar subquery
    # rather than a joined column.
    #
    # The previous form was a single LEFT JOIN ... GROUP BY over every channel
    # at once, which reads better but cannot use idx_messages_channel_ts beyond
    # its leading column: `ts > r.last_read_ts` compares against a value the
    # join produces, so SQLite has to visit every message row in each channel
    # and filter afterwards. Feeding the watermark in as a subquery makes it a
    # constant at plan time, so the index bounds `ts` too and each channel
    # becomes a range scan over just its unread tail — the thing being counted.
    # On a channel with 40k messages that is ~40ms versus ~0.15ms, and this runs
    # from the /events collector for every connected client.
    sql = (
        "SELECT COUNT(*) FROM messages "
        "WHERE channel = ? "
        "  AND ts > COALESCE("
        "        (SELECT last_read_ts FROM read_state WHERE user = ? AND channel = ?), 0) "
        "  AND sender != ? AND deleted = 0 AND content_type IS NOT 'notice'"
    )
    result = {}
    for ch in CHANNELS:
        result[ch] = db.execute(sql, (ch, user, ch, user)).fetchone()[0]
    db.close()
    return jsonify(result)


@chat_bp.route("/mentions", methods=["GET"])
@auth.login_required
def mentions():
    """Return every unread message that ``@``-mentions the current user.

    Route: ``GET /mentions``

    Requires authentication.  Aggregates, across every channel the user may
    read, the messages that mention them and that they have not yet read.  A
    message counts as a mention if its ``mentions`` column (a JSON array set at
    send time by :func:`extract_mentions`) contains the user's canonical
    username, or the :data:`MENTION_EVERYONE` sentinel.  "Unread" is derived
    from the per-``(user, channel)`` ``read_state`` watermark, so a mention
    disappears from this list as soon as the user reads its channel — viewing
    this list itself does not mark anything read.

    The channel-access scope reuses :func:`_search_access`, and private-channel
    late-joiners are bounded by ``history_start_ts`` exactly as
    :func:`search_messages` does, so a user never sees mentions in channels they
    cannot access or from before they joined.

    :returns: JSON array of ``{id, channel, sender, content, filename, ts}``
        objects, newest first.
    :rtype: flask.Response (application/json)
    """
    user = session["user"]
    access_clause, access_params, history_starts = _search_access(user)

    db = get_db()
    rows = db.execute(
        "SELECT m.id, m.channel, m.sender, m.content, m.filename, m.ts, m.mentions "
        "FROM messages m "
        "LEFT JOIN read_state r ON r.user = ? AND r.channel = m.channel "
        "WHERE m.mentions IS NOT NULL "
        "AND m.deleted = 0 "
        "AND m.sender != ? "
        "AND m.ts > COALESCE(r.last_read_ts, 0) "
        f"AND {access_clause} "  # nosec B608 — access_clause is a constant template
        "ORDER BY m.ts DESC",
        (user, user, *access_params),
    ).fetchall()
    db.close()

    result = []
    for r in rows:
        try:
            mention_list = json.loads(r["mentions"])
        except (TypeError, ValueError):
            continue
        if user not in mention_list and MENTION_EVERYONE not in mention_list:
            continue
        hs = history_starts.get(r["channel"])
        if hs is not None and r["ts"] < hs:
            continue
        result.append(
            {
                "id": r["id"],
                "channel": r["channel"],
                "sender": r["sender"],
                "content": r["content"],
                "filename": r["filename"],
                "ts": r["ts"],
            }
        )

    return jsonify(result)


@chat_bp.route("/unread_count", methods=["GET"])
@auth.login_required
def unread_count():
    """Return the total number of unread direct messages for the current user.

    Route: ``GET /unread_count``

    Requires authentication.  Counts all unread (``read = 0``) messages in DM
    channels (``channel LIKE 'dm:%'``) where the current user is a participant
    and the message was sent by someone else.

    The three ``LIKE`` patterns handle the three positions a username can
    occupy in a DM channel string:

    * ``dm:<user>:<others>`` — user is the first participant.
    * ``dm:<others>:<user>`` — user is the last participant.
    * ``dm:<others>:<user>:<more>`` — user is a middle participant (group DM).

    This count is displayed as a badge on the "DMs" section of the sidebar and
    drives the browser tab title badge.

    :returns: JSON object ``{"count": N}`` where *N* is the total unread DM
        message count.
    :rtype: flask.Response (application/json)
    """
    user = session["user"]
    db = get_db()

    # A conversation the user closed is left out until something newer arrives,
    # the same test dms() lists them by: a count nobody can open is no use.
    #
    # The DM prefix is matched as a range rather than ``channel LIKE 'dm:%'``.
    # SQLite's LIKE is case-insensitive for ASCII by default, so it cannot use
    # the BINARY-collated idx_messages_channel_ts and the planner falls back to
    # scanning every message row — on a busy server this query runs from the
    # /events collector for every connected client. ``>= 'dm:' AND < 'dm;'``
    # (';' is the byte after ':') is an index range SEARCH instead, and matches
    # exactly the channels dm_channel_name() can build, since every other DM
    # check in this codebase is a case-sensitive startswith("dm:").
    row = db.execute(
        """
        SELECT COUNT(*) AS unread
        FROM messages m
        LEFT JOIN read_state r ON r.user = ? AND r.channel = m.channel
        WHERE m.channel >= 'dm:' AND m.channel < 'dm;'
          AND m.sender != ?
          AND m.deleted = 0 AND m.content_type IS NOT 'notice'
          AND m.ts > COALESCE(r.last_read_ts, 0)
          AND (
                m.channel LIKE 'dm:' || ? || ':%' ESCAPE '\\'
             OR m.channel LIKE 'dm:%:' || ? ESCAPE '\\'
             OR m.channel LIKE 'dm:%:' || ? || ':%' ESCAPE '\\'
          )
          AND NOT EXISTS (
                SELECT 1 FROM dm_hidden dh
                WHERE dh.user = ? AND dh.channel = m.channel
                  AND dh.hidden_ts >= (
                        SELECT MAX(ts) FROM messages WHERE channel = m.channel
                  )
          )
    """,
        (user, user, *([_like_literal(user)] * 3), user),
    ).fetchone()

    count = row["unread"]
    db.close()
    return {"count": count}


@chat_bp.route("/dms", methods=["GET"])
@auth.login_required
def dms():
    """Return a summary of all DM conversations involving the current user.

    Route: ``GET /dms``

    Requires authentication.  Queries the current user's database for all DM
    channels, returning them sorted by most-recent message timestamp
    (``last_ts DESC``) so the sidebar list reflects activity order.

    For each conversation, the response includes:

    * ``channel`` — the canonical DM channel identifier (e.g.
      ``"dm:alice:bob"``).
    * ``users`` — list of the *other* participants (the current user is
      excluded so the client can display their names).
    * ``unread`` — count of unread messages from other users in this
      conversation.

    :returns: JSON array of conversation objects, each with keys ``channel``,
        ``users`` (list of str), and ``unread`` (int), ordered by most
        recent activity descending.
    :rtype: flask.Response (application/json)
    """
    user = session["user"]
    db = get_db()

    # Range rather than LIKE on the dm: prefix — see unread_count() for why.
    rows = db.execute(
        """
        SELECT
            m.channel,
            MAX(m.ts) AS last_ts,
            COALESCE(SUM(
                CASE
                    WHEN m.sender != ? AND m.deleted = 0
                         AND m.content_type IS NOT 'notice'
                         AND m.ts > COALESCE(rs.last_read_ts, 0)
                    THEN 1 ELSE 0
                END
            ), 0) AS unread
        FROM messages m
        LEFT JOIN dm_hidden dh ON dh.user = ? AND dh.channel = m.channel
        LEFT JOIN read_state rs ON rs.user = ? AND rs.channel = m.channel
        WHERE m.channel >= 'dm:' AND m.channel < 'dm;'
          AND (
                m.channel LIKE 'dm:' || ? || ':%' ESCAPE '\\'
             OR m.channel LIKE 'dm:%:' || ? ESCAPE '\\'
             OR m.channel LIKE 'dm:%:' || ? || ':%' ESCAPE '\\'
          )
        GROUP BY m.channel
        HAVING dh.hidden_ts IS NULL OR MAX(m.ts) > dh.hidden_ts
        ORDER BY last_ts DESC
    """,
        (user, user, user, *([_like_literal(user)] * 3)),
    ).fetchall()

    db.close()

    result = []
    for r in rows:
        users = r["channel"].split(":")[1:]
        others = [u for u in users if u != user]
        result.append(
            {
                "channel": r["channel"],
                "users": others,
                "unread": int(r["unread"]),
            }
        )

    return jsonify(result)


@chat_bp.route("/dms/close", methods=["POST"])
@auth.login_required
def close_dm():
    """Hide a DM conversation from the current user's sidebar.

    Route: ``POST /dms/close``

    JSON body: ``{"channel": str}``.  Records a ``hidden_ts`` timestamp for the
    channel; the ``/dms`` endpoint will exclude this conversation until a new
    message arrives after that timestamp.

    :returns: ``"ok"`` on success.
    :rtype: flask.Response
    """
    user = session["user"]
    data = request.get_json(silent=True) or {}
    dm_channel = (data.get("channel") or "").strip()
    if not dm_channel.startswith("dm:"):
        return "invalid channel", 400
    if user not in dm_channel.split(":")[1:]:
        return "forbidden", 403

    db = get_db()
    db.execute(
        "INSERT OR REPLACE INTO dm_hidden (user, channel, hidden_ts) VALUES (?, ?, ?)",
        (user, dm_channel, time()),
    )
    db.commit()
    db.close()
    return "ok"


_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


@chat_bp.route("/user_colors", methods=["GET"])
@auth.login_required
def user_colors():
    """Return custom name colors for all users who have set one.

    Route: ``GET /user_colors``

    :returns: JSON object mapping username to hex color string.
    :rtype: flask.Response (application/json)
    """
    db = common.connect(auth.AUTH_DB)
    db.execute(_WAL)
    rows = db.execute(
        "SELECT username, name_color FROM user_settings WHERE name_color IS NOT NULL"
    ).fetchall()
    db.close()
    return jsonify({r[0]: r[1] for r in rows})


def profiles():
    """What others see of each user's profile, for the ``profiles`` event.

    Maps username to ``color``, ``avatar`` and ``bio``. The last two only say
    which version is current: a page that sees one change fetches it again.
    """
    db = common.connect(auth.AUTH_DB)
    db.execute(_WAL)
    rows = db.execute(
        "SELECT username, name_color, avatar_file, bio FROM user_settings"
    ).fetchall()
    db.close()
    return {
        name: {
            "color": color,
            "avatar": avatar and zlib.crc32(avatar.encode()),
            "bio": zlib.crc32((bio or "").encode()),
        }
        for name, color, avatar, bio in rows
        if color or avatar or bio
    }


@chat_bp.route("/settings", methods=["GET"])
@auth.login_required
def get_settings():
    """Return the current user's settings.

    Route: ``GET /settings``

    :returns: JSON object with user settings keys.
    :rtype: flask.Response (application/json)
    """
    user = session["user"]
    db = common.connect(auth.AUTH_DB)
    db.execute(_WAL)
    db.row_factory = sqlite3.Row
    row = db.execute(
        "SELECT name_color, bio FROM user_settings WHERE username = ?", (user,)
    ).fetchone()
    db.close()
    return jsonify(
        {
            "name_color": row["name_color"] if row else None,
            "bio": row["bio"] if row else None,
        }
    )


@chat_bp.route("/settings", methods=["POST"])
@auth.login_required
def save_settings():
    """Save the current user's settings.

    Route: ``POST /settings``

    JSON body: ``{"name_color": str | null}``.  Pass ``null`` to reset to the
    default hash-derived color.

    :returns: ``"ok"`` on success.
    :rtype: flask.Response
    """
    user = session["user"]
    data = request.get_json(silent=True) or {}

    name_color = data.get("name_color")
    if name_color is not None:
        name_color = name_color.strip()
        if not _COLOR_RE.match(name_color):
            return "invalid color", 400

    bio = data.get("bio")
    if bio is not None:
        bio = bio.strip()[:160]

    db = common.connect(auth.AUTH_DB)
    db.execute(_WAL)
    # Upsert without ON CONFLICT (SQLite >= 3.24) so this works on the older
    # SQLite that ships with some Python 3.6 systems.  INSERT OR IGNORE creates
    # the row if absent; the UPDATE then sets only these columns, preserving any
    # others (e.g. avatar_file).
    db.execute(_SQL_ENSURE_SETTINGS, (user,))
    db.execute(
        "UPDATE user_settings SET name_color = ?, bio = ? WHERE username = ?",
        (name_color, bio, user),
    )
    db.commit()
    db.close()
    return "ok"


# ── Preferences ───────────────────────────────────────────────────────────────
# Client-side preferences stored per account, so they follow the user from
# machine to machine. Stored as one JSON object in user_settings.preferences.
# A key that is absent means "use the client's default".

# Must match CHAT_FONT_MIN / CHAT_FONT_MAX in static/chat-search.js.
CHAT_FONT_MIN = 11
CHAT_FONT_MAX = 22


def _pref_bool(value):
    if not isinstance(value, bool):
        return None, "must be true or false"
    return value, None


def _pref_font_size(value):
    # bool is an int subclass; reject it explicitly.
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None, "must be a number"
    if math.isnan(value) or math.isinf(value):
        return None, "must be a number"
    # Pinch and ctrl+wheel produce fractional sizes; clamp rather than reject
    # so a value saved before the range changed still loads.
    return round(min(CHAT_FONT_MAX, max(CHAT_FONT_MIN, float(value))), 2), None


def _pref_notif_sound(value):
    if not isinstance(value, str) or value not in {
        s["id"] for s in NOTIFICATION_SOUNDS
    }:
        return None, "unknown sound"
    return value, None


# Must match the options of #settings-theme in templates/chat.html. The value
# is written into <html data-theme>, so only these exact strings are stored.
THEMES = ("system", "dark", "light", "contrast")


def _pref_theme(value):
    if value not in THEMES:
        return None, "must be one of: " + ", ".join(THEMES)
    return value, None


# Must match EMOJI_USAGE_MAX in static/chat-reactions.js.
EMOJI_USAGE_MAX = 48
_EMOJI_USAGE_NAME_MAX = 64
_EMOJI_USAGE_COUNT_MAX = 1_000_000_000


def _pref_emoji_usage(value):
    """How often the user has picked each emoji, for the pickers' "Frequently
    used" rows: a list of ``[name, count]`` pairs, most used first (ties most
    recent first). A list rather than an object because the order carries the
    tie-break and objects are stored with sorted keys."""
    if not isinstance(value, list) or len(value) > EMOJI_USAGE_MAX:
        return None, "must be a list of at most {0} entries".format(EMOJI_USAGE_MAX)
    clean = []
    seen = set()
    for entry in value:
        if not (isinstance(entry, list) and len(entry) == 2):
            return None, "entries must be [name, count] pairs"
        name, count = entry
        if (
            not isinstance(name, str)
            or not 0 < len(name) <= _EMOJI_USAGE_NAME_MAX
            or name in seen
        ):
            return None, "has an invalid or repeated name"
        if (
            isinstance(count, bool)
            or not isinstance(count, int)
            or not 0 < count <= _EMOJI_USAGE_COUNT_MAX
        ):
            return None, "counts must be positive integers"
        seen.add(name)
        clean.append([name, count])
    return clean, None


# Per-channel notification choices. A channel missing from channelNotify uses
# the default, "all" (every new message alerts). "mentions" alerts only when
# the user is @-mentioned; "none" never alerts. mutedChannels goes further:
# besides staying silent, a muted channel is dimmed in the sidebar and left out
# of the unread total in the tab title and app badge. Keys are channel ids as
# the client uses them ("general", "private:3", "dm:alice:bob"); they are not
# checked against the user's memberships, since a stale entry for a channel
# they have left is inert.
CHANNEL_NOTIFY_LEVELS = ("all", "mentions", "none")
_CHANNEL_PREF_MAX = 500
_CHANNEL_ID_MAX = 300


def _valid_channel_key(key):
    return isinstance(key, str) and 0 < len(key) <= _CHANNEL_ID_MAX


def _pref_channel_notify(value):
    if not isinstance(value, dict) or len(value) > _CHANNEL_PREF_MAX:
        return None, "must be an object of at most {0} channels".format(
            _CHANNEL_PREF_MAX
        )
    clean = {}
    for key, level in value.items():
        if not _valid_channel_key(key):
            return None, "has an invalid channel"
        if level not in CHANNEL_NOTIFY_LEVELS:
            return None, "levels must be one of: " + ", ".join(CHANNEL_NOTIFY_LEVELS)
        # "all" is the default; storing it would only grow the object.
        if level != "all":
            clean[key] = level
    return clean, None


def _pref_muted_channels(value):
    if not isinstance(value, list) or len(value) > _CHANNEL_PREF_MAX:
        return None, "must be a list of at most {0} channels".format(_CHANNEL_PREF_MAX)
    if not all(_valid_channel_key(key) for key in value):
        return None, "has an invalid channel"
    # De-duplicate, keeping order.
    return list(dict.fromkeys(value)), None


# The checklist a new account starts with (chat-welcome.js). Stored as the steps
# still to do, so an account without the key, as all older ones are, never sees
# it. Must match WELCOME_STEPS there.
WELCOME_STEPS = ("photo", "notifications", "hello", "jump")


def _pref_welcome(value):
    if not isinstance(value, list) or not all(v in WELCOME_STEPS for v in value):
        return None, "must be a list of: " + ", ".join(WELCOME_STEPS)
    return list(dict.fromkeys(value)), None


def start_welcome(user: str) -> None:
    """Give the new account *user* the full welcome checklist."""
    db = common.connect(auth.AUTH_DB)
    db.execute(_WAL)
    db.execute(_SQL_ENSURE_SETTINGS, (user,))
    db.execute(
        "UPDATE user_settings SET preferences = ? WHERE username = ?",
        (json.dumps({"welcome": list(WELCOME_STEPS)}), user),
    )
    db.commit()
    db.close()


# Every preference the server will store, mapped to a function that returns
# ``(normalised value, None)``, or ``(None, error)`` for an invalid value. The
# error is returned rather than raised because it is shown to the client, and
# exception text must never be.
PREFERENCE_VALIDATORS = {
    "chatFontSize": _pref_font_size,
    "enterToSend": _pref_bool,
    "notifMuted": _pref_bool,
    "notifSound": _pref_notif_sound,
    "nativeNotifEnabled": _pref_bool,
    "notifyWhenActive": _pref_bool,
    "emojiUsage": _pref_emoji_usage,
    "theme": _pref_theme,
    "channelNotify": _pref_channel_notify,
    "mutedChannels": _pref_muted_channels,
    "welcome": _pref_welcome,
}


def _clean_preferences(raw) -> dict:
    """Return the valid, known entries of a stored preferences object."""
    if not isinstance(raw, dict):
        return {}
    clean = {}
    for key, value in raw.items():
        validator = PREFERENCE_VALIDATORS.get(key)
        if validator is None:
            continue
        value, error = validator(value)
        if error is None:
            clean[key] = value
    return clean


def load_preferences(user: str) -> dict:
    """Return *user*'s saved preferences (only the keys they have set)."""
    db = common.connect(auth.AUTH_DB)
    db.execute(_WAL)
    row = db.execute(
        "SELECT preferences FROM user_settings WHERE username = ?", (user,)
    ).fetchone()
    db.close()
    if not row or not row[0]:
        return {}
    try:
        return _clean_preferences(json.loads(row[0]))
    except ValueError:
        return {}


@chat_bp.route("/preferences", methods=["GET"])
@auth.login_required
def get_preferences():
    """Return the current user's saved client preferences.

    Route: ``GET /preferences``

    Also pushed on the SSE stream as the ``preferences`` event, so a change
    made on one device reaches the user's other open tabs.

    :returns: JSON object holding only the keys the user has set; see
        :data:`PREFERENCE_VALIDATORS`.
    :rtype: flask.Response (application/json)
    """
    return jsonify(load_preferences(session["user"]))


@chat_bp.route("/preferences", methods=["POST"])
@auth.login_required
def save_preferences():
    """Merge changes into the current user's client preferences.

    Route: ``POST /preferences``

    JSON body: an object of preference keys to new values. Keys not in the
    body are left as they are; a ``null`` value removes the key, restoring
    the client default.

    :returns: The full saved preferences object after the merge.
    :rtype: flask.Response (application/json)
    :raises: ``400`` — body is not an object, or holds an unknown key or an
        invalid value. Nothing is saved in that case.
    """
    user = session["user"]
    changes = request.get_json(silent=True)
    if not isinstance(changes, dict):
        return jsonify({"error": "expected a JSON object"}), 400

    updates = {}
    removals = []
    for key, value in changes.items():
        validator = PREFERENCE_VALIDATORS.get(key)
        if validator is None:
            return jsonify({"error": "unknown preference: {0}".format(key)}), 400
        if value is None:
            removals.append(key)
            continue
        updates[key], error = validator(value)
        if error is not None:
            return jsonify({"error": "{0} {1}".format(key, error)}), 400

    db = common.connect(auth.AUTH_DB, isolation_level=None)
    db.execute(_WAL)
    try:
        # Read-modify-write under a write lock, so two tabs saving different
        # keys at once cannot drop each other's change.
        db.execute("BEGIN IMMEDIATE")
        db.execute(_SQL_ENSURE_SETTINGS, (user,))
        row = db.execute(
            "SELECT preferences FROM user_settings WHERE username = ?", (user,)
        ).fetchone()
        try:
            prefs = _clean_preferences(json.loads(row[0])) if row[0] else {}
        except ValueError:
            prefs = {}
        prefs.update(updates)
        for key in removals:
            prefs.pop(key, None)
        db.execute(
            "UPDATE user_settings SET preferences = ? WHERE username = ?",
            (json.dumps(prefs, sort_keys=True), user),
        )
        db.execute("COMMIT")
    except Exception:
        db.execute("ROLLBACK")
        raise
    finally:
        db.close()
    return jsonify(prefs)


@chat_bp.route("/profile/<username>", methods=["GET"])
@auth.login_required
def get_profile(username):
    db = common.connect(auth.AUTH_DB)
    db.execute(_WAL)
    db.row_factory = sqlite3.Row
    row = db.execute(
        "SELECT name_color, bio FROM user_settings WHERE username = ?", (username,)
    ).fetchone()
    db.close()
    return jsonify(
        {
            "username": username,
            "name_color": row["name_color"] if row else None,
            "bio": row["bio"] if row else None,
            "status": load_status(username),
        }
    )


# ── Custom status ─────────────────────────────────────────────────────────────
# A short line of text (and optional emoji) other users see beside your name,
# e.g. "🌴 Out until Monday", with an optional time at which it clears itself.

STATUS_TEXT_MAX = 100
# An emoji is one grapheme, but a ZWJ sequence such as a family or a flag with
# modifiers runs to a dozen or more code points; this bounds it without trying
# to parse Unicode segmentation on the server.
STATUS_EMOJI_MAX = 32
# A status may be set to clear itself at most this far ahead.
STATUS_MAX_DURATION = 366 * 24 * 3600

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")


def _status_from_row(row, now):
    """The public form of a user_settings row's status, or None if unset/expired."""
    text = row["status_text"] or ""
    emoji = row["status_emoji"] or ""
    expires = row["status_expires"]
    if not text and not emoji:
        return None
    if expires is not None and expires <= now:
        return None
    return {"text": text, "emoji": emoji, "expires_at": expires}


def load_status(username: str) -> Optional[dict]:
    """Return *username*'s current status, or ``None``."""
    db = common.connect(auth.AUTH_DB)
    db.execute(_WAL)
    db.row_factory = sqlite3.Row
    row = db.execute(
        "SELECT status_text, status_emoji, status_expires FROM user_settings "
        "WHERE username = ?",
        (username,),
    ).fetchone()
    db.close()
    return _status_from_row(row, time()) if row else None


@chat_bp.route("/statuses", methods=["GET"])
@auth.login_required
def statuses():
    """Return every user's current custom status.

    Route: ``GET /statuses``

    Expired statuses are left out (they are not deleted until their owner
    sets a new one, so expiry needs no background job). Also pushed on the
    SSE stream as the ``user_statuses`` event; that collector re-runs on a
    timer as well as on writes, so a status vanishes from everyone's screen
    shortly after it expires.

    :returns: JSON object mapping username to
        ``{"text": str, "emoji": str, "expires_at": float | null}``.
    :rtype: flask.Response (application/json)
    """
    now = time()
    db = common.connect(auth.AUTH_DB)
    db.execute(_WAL)
    db.row_factory = sqlite3.Row
    rows = db.execute(
        "SELECT username, status_text, status_emoji, status_expires "
        "FROM user_settings "
        "WHERE (COALESCE(status_text, '') != '' OR COALESCE(status_emoji, '') != '') "
        "AND (status_expires IS NULL OR status_expires > ?)",
        (now,),
    ).fetchall()
    db.close()
    result = {}
    for r in rows:
        st = _status_from_row(r, now)
        if st:
            result[r["username"]] = st
    return jsonify(result)


def _clean_status_text(value, limit, label):
    """Return ``(cleaned text, None)``, or ``(None, error)`` if it is invalid."""
    if value is None:
        return "", None
    if not isinstance(value, str):
        return None, "{0} must be a string".format(label)
    value = _CONTROL_CHARS_RE.sub("", value).strip()
    if len(value) > limit:
        return None, "{0} is too long (max {1} characters)".format(label, limit)
    return value, None


@chat_bp.route("/status", methods=["POST"])
@auth.login_required
def set_status():
    """Set (or clear) the current user's custom status.

    Route: ``POST /status``

    JSON body: ``{"text": str, "emoji": str, "expires_at": float | null}``.
    ``expires_at`` is an absolute Unix time; the client works out "in an
    hour" or "end of today" in the user's own timezone and sends the result.
    Omitted or ``null`` means the status stays until changed. Empty text and
    emoji together clear the status.

    :returns: The saved status object, or ``null`` once cleared.
    :rtype: flask.Response (application/json)
    :raises: ``400`` — malformed body, over-long text, or an expiry that is
        in the past or more than a year ahead.
    """
    user = session["user"]
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "expected a JSON object"}), 400
    text, error = _clean_status_text(data.get("text"), STATUS_TEXT_MAX, "status")
    if error is None:
        emoji, error = _clean_status_text(data.get("emoji"), STATUS_EMOJI_MAX, "emoji")
    if error is not None:
        return jsonify({"error": error}), 400

    expires = data.get("expires_at")
    now = time()
    if expires is not None:
        if isinstance(expires, bool) or not isinstance(expires, (int, float)):
            return jsonify({"error": "expires_at must be a number or null"}), 400
        if math.isnan(expires) or expires <= now:
            return jsonify({"error": "expires_at must be in the future"}), 400
        if expires > now + STATUS_MAX_DURATION:
            return jsonify({"error": "expires_at must be within a year"}), 400
        expires = float(expires)

    if not text and not emoji:
        text = emoji = None
        expires = None

    db = common.connect(auth.AUTH_DB)
    db.execute(_WAL)
    db.execute(_SQL_ENSURE_SETTINGS, (user,))
    db.execute(
        "UPDATE user_settings SET status_text = ?, status_emoji = ?, "
        "status_expires = ? WHERE username = ?",
        (text, emoji, expires, user),
    )
    db.commit()
    db.close()
    if text is None:
        return jsonify(None)
    return jsonify({"text": text, "emoji": emoji, "expires_at": expires})


@chat_bp.route("/status", methods=["DELETE"])
@auth.login_required
def clear_status():
    """Clear the current user's custom status.

    Route: ``DELETE /status``

    :returns: Empty body with HTTP 204 No Content.
    """
    db = common.connect(auth.AUTH_DB)
    db.execute(_WAL)
    db.execute(
        "UPDATE user_settings SET status_text = NULL, status_emoji = NULL, "
        "status_expires = NULL WHERE username = ?",
        (session["user"],),
    )
    db.commit()
    db.close()
    return "", 204


@chat_bp.route("/user_avatars", methods=["GET"])
@auth.login_required
def user_avatars():
    """Return usernames of all users who have a custom avatar.

    Route: ``GET /user_avatars``

    :returns: JSON array of usernames.
    :rtype: flask.Response (application/json)
    """
    db = common.connect(auth.AUTH_DB)
    db.execute(_WAL)
    rows = db.execute(
        "SELECT username FROM user_settings WHERE avatar_file IS NOT NULL"
    ).fetchall()
    db.close()
    return jsonify([r[0] for r in rows])


@chat_bp.route("/avatar/<username>", methods=["GET"])
@auth.login_required
def get_avatar(username):
    """Serve a user's avatar image.

    Route: ``GET /avatar/<username>``

    Returns 404 if the user has no custom avatar.

    :returns: Image file response or 404.
    :rtype: flask.Response
    """
    db = common.connect(auth.AUTH_DB)
    db.execute(_WAL)
    row = db.execute(_SQL_AVATAR, (username,)).fetchone()
    db.close()
    if not row or not row[0]:
        return "", 404
    return send_from_directory(AVATAR_DIR, row[0])


@chat_bp.route("/avatar", methods=["POST"])
@auth.login_required
@ratelimit.rate_limit("avatar", by="user")
def upload_avatar():
    """Upload and store the current user's avatar.

    Route: ``POST /avatar``

    Expects a multipart file named ``avatar`` (pre-resized client-side).
    Deletes the previous avatar file if one existed.

    :returns: ``"ok"`` on success.
    :rtype: flask.Response
    """
    user = session["user"]
    f = request.files.get("avatar")
    if not f or not f.filename:
        return "no file", 400

    f.stream.seek(0, 2)
    size = f.stream.tell()
    f.stream.seek(0)
    max_bytes = _max_avatar_size_bytes()
    if size > max_bytes:
        mb = max_bytes // (1024 * 1024)
        return f"file too large (max {mb} MB)", 413

    if not preview_mod._image_mimetype(f.stream.read(16)):
        return "that file is not a picture", 400
    f.stream.seek(0)

    filename = f"{uuid.uuid4().hex}.jpg"
    f.save(AVATAR_DIR / filename)

    db = common.connect(auth.AUTH_DB)
    db.execute(_WAL)
    row = db.execute(_SQL_AVATAR, (user,)).fetchone()
    if row and row[0]:
        try:
            (AVATAR_DIR / row[0]).unlink()
        except FileNotFoundError:
            pass
    db.execute(_SQL_ENSURE_SETTINGS, (user,))
    db.execute(
        "UPDATE user_settings SET avatar_file = ? WHERE username = ?",
        (filename, user),
    )
    db.commit()
    db.close()
    return "ok"


@chat_bp.route("/avatar", methods=["DELETE"])
@auth.login_required
def delete_avatar():
    """Remove the current user's custom avatar.

    Route: ``DELETE /avatar``

    :returns: ``"ok"`` on success.
    :rtype: flask.Response
    """
    user = session["user"]
    db = common.connect(auth.AUTH_DB)
    db.execute(_WAL)
    row = db.execute(_SQL_AVATAR, (user,)).fetchone()
    if row and row[0]:
        try:
            (AVATAR_DIR / row[0]).unlink()
        except FileNotFoundError:
            pass
    db.execute(_SQL_ENSURE_SETTINGS, (user,))
    db.execute(
        "UPDATE user_settings SET avatar_file = NULL WHERE username = ?",
        (user,),
    )
    db.commit()
    db.close()
    return "ok"


def discard_scheduled(sender, channel=None, scheduled_id=None) -> int:
    """Delete *sender*'s scheduled messages, with their attachments, unsent.

    :param channel: Only those waiting to be sent to this channel.
    :param scheduled_id: Only the one with this id.
    :returns: How many were deleted.
    :rtype: int
    """
    where = (
        " FROM scheduled_messages WHERE sender = ?"
        " AND (? IS NULL OR channel = ?) AND (? IS NULL OR id = ?)"
    )
    params = (sender, channel, channel, scheduled_id, scheduled_id)
    db = get_db()
    try:
        # Locked before reading, so a message being sent at this moment cannot
        # lose the attachments it is being sent with.
        db.execute("BEGIN IMMEDIATE")
        rows = db.execute(
            "SELECT filenames" + where, params  # nosec B608 — constant SQL
        ).fetchall()
        db.execute("DELETE" + where, params)  # nosec B608 — constant SQL
        db.commit()
    finally:
        db.close()
    for row in rows:
        for name in json.loads(row["filenames"] or "[]"):
            _unlink_quietly(UPLOAD_DIR / name)
    return len(rows)


# What a deleted user is called among a poll's voters. The part after the "#" is
# random, so that two of them still count as two people; it is not sent out.
_DELETED_VOTER = "Deleted User#{0}"


def _apply_delete_to_messages(user, delete_type):
    """Anonymise (soft) or remove (hard) a departing user's messages.

    Acts on the single shared ``messages`` table. The FTS index follows
    automatically via its triggers (rename re-indexes; delete removes).
    """
    db = get_db()
    files = []
    if delete_type == "soft":
        db.execute(
            # client_msg_id is unique per sender, and senders merge here.
            "UPDATE messages SET sender = 'Deleted User', client_msg_id = NULL"
            " WHERE sender = ?",
            (user,),
        )
        db.execute(
            "UPDATE OR IGNORE reactions SET reactor = 'Deleted User'"
            " WHERE reactor = ?",
            (user,),
        )
    else:
        files = db.execute(
            "SELECT DISTINCT filename FROM messages"
            " WHERE sender = ? AND filename IS NOT NULL",
            (user,),
        ).fetchall()
        db.execute("DELETE FROM messages WHERE sender = ?", (user,))
    # Two deleted users' same reaction is one; this takes out the one left over.
    db.execute("DELETE FROM reactions WHERE reactor = ?", (user,))
    if delete_type == "soft":
        # The results of a poll stay as they were.
        db.execute(
            "UPDATE poll_votes SET voter = ? WHERE voter = ?",
            (_DELETED_VOTER.format(uuid.uuid4().hex), user),
        )
    db.execute("DELETE FROM poll_votes WHERE voter = ?", (user,))
    db.execute(
        "UPDATE pins SET pinned_by = 'Deleted User' WHERE pinned_by = ?", (user,)
    )
    db.execute("DELETE FROM read_state WHERE user = ?", (user,))
    db.execute("DELETE FROM dm_hidden WHERE user = ?", (user,))
    # Bookmarks and reminders are private to their owner, so they go with the
    # account on either delete type — nobody else could ever see them.
    db.execute("DELETE FROM bookmarks WHERE user = ?", (user,))
    db.execute("DELETE FROM reminders WHERE user = ?", (user,))
    db.commit()
    db.close()
    for row in files:
        _unlink_quietly(UPLOAD_DIR / row["filename"])


@chat_bp.route("/delete_account", methods=["POST"])
@auth.login_required
def delete_account():
    """Soft or hard delete the current user's account.

    Route: ``POST /delete_account``

    JSON body: ``{"type": "soft"|"hard", "password": "<current password>"}``

    **Soft delete** — removes the user's credentials and settings from
    ``auth.db``, renames their messages to ``"Deleted User"`` in every
    recipient's database, and deletes their avatar file.  Message history
    remains visible.

    **Hard delete** — performs the soft delete steps and additionally removes
    every message they sent from all recipient databases, deletes their own
    database file, and purges their records from ``presence.db``.

    In both cases the session is cleared and the client should redirect to
    the login page.

    :returns: JSON ``{"status": "ok"}`` on success, or an error response.
    :rtype: flask.Response (application/json)
    """
    user = session["user"]
    data = request.get_json(silent=True) or {}
    delete_type = data.get("type")
    password = data.get("password", "")

    if delete_type not in ("soft", "hard"):
        return jsonify({"error": "Invalid delete type."}), 400

    # Verify password before doing anything destructive
    adb = common.connect(auth.AUTH_DB)
    adb.execute(_WAL)
    row = adb.execute(
        "SELECT password_hash FROM users WHERE username = ?", (user,)
    ).fetchone()
    adb.close()

    if not row or not check_password_hash(row[0], password):
        return jsonify({"error": "Incorrect password."}), 403

    adb = common.connect(auth.AUTH_DB)
    adb.execute(_WAL)
    avatar_row = adb.execute(
        "SELECT avatar_file FROM user_settings WHERE username = ?", (user,)
    ).fetchone()
    adb.close()

    # Anonymise or remove the user's messages in the shared database, and drop
    # their read/hidden state.
    _apply_delete_to_messages(user, delete_type)
    discard_scheduled(user)

    # Clean presence.db for both delete types — removes the user from private
    # channel membership so they are no longer treated as a member.
    pdb = common.connect(presence.PRESENCE_DB)
    pdb.execute(_WAL)
    pdb.execute("DELETE FROM presence WHERE user = ?", (user,))
    pdb.execute("DELETE FROM typing WHERE user = ?", (user,))
    pdb.execute("DELETE FROM private_channel_members WHERE username = ?", (user,))
    pdb.execute("DELETE FROM private_room_members WHERE username = ?", (user,))
    pdb.execute(_DELETE_EMPTY_ROOMS_SQL)
    pdb.execute("DELETE FROM call_participants WHERE username = ?", (user,))
    pdb.execute("DELETE FROM meetings WHERE created_by = ?", (user,))
    pdb.commit()
    pdb.close()

    # Delete avatar file
    if avatar_row and avatar_row[0]:
        try:
            (AVATAR_DIR / avatar_row[0]).unlink()
        except FileNotFoundError:
            pass

    # Remove from auth.db, retiring the username in the same transaction so it is
    # never observable as free (see auth.tombstone_username).
    adb = common.connect(auth.AUTH_DB)
    adb.execute(_WAL)
    auth.tombstone_username(adb, user)
    adb.execute("DELETE FROM users WHERE username = ?", (user,))
    adb.execute("DELETE FROM user_settings WHERE username = ?", (user,))
    adb.execute("DELETE FROM password_reset_tokens WHERE username = ?", (user,))
    adb.execute("DELETE FROM password_history WHERE username = ?", (user,))
    adb.commit()
    adb.close()

    session.clear()
    audit.account_deleted(user, delete_type)
    return jsonify({"status": "ok"})


@chat_bp.route("/online_users", methods=["GET"])
@auth.login_required
def online_users():
    """Return presence states for all recently active users.

    Route: ``GET /online_users``

    Requires authentication.  Queries ``presence.db`` for any user whose
    ``last_seen`` timestamp is within :data:`minimost.presence.PRESENCE_TIMEOUT`.
    Users who have not reported any presence update in that window are
    considered offline and excluded from the response.

    Possible state values returned: ``"active"``, ``"idle"``, ``"hidden"``,
    ``"offline"``.  States are lowercased before being returned.

    The client polls this endpoint once per second to refresh the colored
    presence indicator (dot) displayed next to each username in the sidebar.

    :returns: JSON object mapping username strings to their current presence
        state, e.g. ``{"alice": "active", "bob": "idle"}``.
    :rtype: flask.Response (application/json)
    """
    cutoff = int(time()) - presence.PRESENCE_TIMEOUT
    db = common.connect(presence.PRESENCE_DB)
    db.execute(_WAL)
    db.row_factory = sqlite3.Row

    rows = db.execute(
        "SELECT user, state, override FROM presence WHERE last_seen >= ?",
        (cutoff,),
    ).fetchall()

    db.close()

    # A manual override (set in the account modal) wins over the live,
    # activity-derived state; otherwise fall back to the real state.
    return jsonify(
        {row["user"]: (row["override"] or row["state"]).lower() for row in rows}
    )


@chat_bp.route("/presence_status/<username>", methods=["GET"])
@auth.login_required
def presence_status(username):
    """Return how long a user has been active, away or offline.

    Route: ``GET /presence_status/<username>``

    Drives the "Away 30 minutes" line on the user hover card.

    :returns: ``{"status": "active" | "away" | "offline", "for_seconds": int
        or null}``; see :func:`minimost.presence.presence_status`.
    :rtype: flask.Response (application/json)
    """
    return jsonify(presence.presence_status(username))


def _without_deleted_content(message: dict) -> dict:
    """Blank what *message* said if it is deleted, and return it.

    The row is kept for administrators. Everyone else is told that it was
    deleted, not what it was.
    """
    if message["deleted"]:
        message.update(content="", filename=None)
        if "mentions" in message:
            message["mentions"] = None
    return message


def messages_since(channel, user, after):
    """Return the message rows for *channel* that changed since *after*.

    This is the cursor-based core shared by the ``/messages`` polling route and
    the SSE push stream (:mod:`minimost.events`).  It applies the same
    late-joiner history clamp and reaction enrichment the route has always done,
    and returns plain Python dicts (not a Flask response) so the streaming
    handler can serialise them itself and advance its own cursor.

    :param channel: The channel name or DM identifier (already access-checked
        by the caller).
    :param user: The requesting username (for the late-joiner history clamp).
    :param after: Unix timestamp; only rows modified after this point return.
    :returns: List of message dicts, oldest first, each with a ``reactions``
        key (JSON string or ``None``).
    :rtype: list[dict]
    """
    # Members added to a private channel after creation don't see the backlog.
    hist_start = _history_start(channel, user)
    after = max(after, hist_start) if hist_start is not None else after

    db = get_db()
    rows = db.execute(
        """
        SELECT
            id,
            channel,
            sender,
            content,
            content_type,
            filename,
            ts,
            edited,
            edited_ts,
            deleted,
            deleted_ts,
            reply_to_id,
            reactions_ts,
            mentions,
            scheduled_for
        FROM messages
        WHERE channel = ?
          AND (
                (deleted = 0 AND (ts > ? OR (edited_ts IS NOT NULL AND edited_ts > ?) OR reactions_ts > ?))
                OR (deleted = 1 AND deleted_ts > ?)
              )
        ORDER BY ts, id
    """,
        (channel, after, after, after, after),
    ).fetchall()

    result = [_without_deleted_content(dict(r)) for r in rows]
    _attach_reactions(db, result)
    _attach_polls(db, result, user)
    db.close()
    return result


# Columns every message-returning query selects, kept in one place so the
# cursor query and the paged history query can't drift apart.
#
# ``content_type`` is what marks a row as a system notice ("X renamed the
# channel", the welcome greeting) rather than something a person typed. Leaving
# it out of the payload made every such notice render as an ordinary message,
# repliable and reactable, with none of its styling.
_MESSAGE_COLUMNS = """
    id, channel, sender, content, content_type, filename, ts, edited, edited_ts,
    deleted, deleted_ts, reply_to_id, reactions_ts, mentions, scheduled_for
"""

# How many messages a single history request returns. Channels are loaded a
# page at a time rather than whole: a long-lived channel would otherwise ship
# its entire backlog on every open, and put every message of it in the DOM.
HISTORY_PAGE_SIZE = 100


def _attach_reactions(db, result):
    """Merge current reactions into *result* rows in place, as JSON strings."""
    if not result:
        return
    ids = [r["id"] for r in result]
    placeholders = ",".join("?" * len(ids))
    rx_rows = db.execute(
        f"SELECT message_id, emoji, reactor FROM reactions WHERE message_id IN ({placeholders})",  # nosec B608
        ids,
    ).fetchall()

    rx_map: dict = {}
    for message_id, emoji, reactor in rx_rows:
        rx_map.setdefault(message_id, {}).setdefault(emoji, []).append(reactor)

    for msg in result:
        reactions_dict = rx_map.get(msg["id"])
        msg["reactions"] = json.dumps(reactions_dict) if reactions_dict else None


def poll_ended(poll, now: float) -> bool:
    """Whether *poll*, a row of ``polls``, is over at the time *now*."""
    return poll["closes_ts"] is not None and poll["closes_ts"] <= now


def polls_for(db, ids: list, user: str) -> dict:
    """Return the polls among the messages *ids*, as *user* may see them.

    :returns: Message id to a dict with ``multiple``, ``anonymous``,
        ``open_options``, ``closes_ts``, ``ended``, ``voters`` (how many people
        voted) and ``options``.  Each option has ``id``, ``label``, ``votes``
        and ``mine``, and the names in ``voters`` unless the poll is anonymous.
    """
    marks = ",".join("?" * len(ids))
    now = time()
    polls: dict = {}
    for row in db.execute(
        f"SELECT * FROM polls WHERE message_id IN ({marks})",  # nosec B608
        ids,
    ):
        polls[row["message_id"]] = {
            "multiple": bool(row["multiple"]),
            "anonymous": bool(row["anonymous"]),
            "open_options": bool(row["open_options"]),
            "closes_ts": row["closes_ts"],
            "ended": poll_ended(row, now),
            "options": [],
        }
    if not polls:
        return polls

    marks = ",".join("?" * len(polls))
    votes: dict = {}
    people: dict = {}
    for row in db.execute(
        "SELECT message_id, option_id, voter FROM poll_votes"
        f" WHERE message_id IN ({marks}) ORDER BY rowid",  # nosec B608
        list(polls),
    ):
        votes.setdefault(row["option_id"], []).append(row["voter"])
        people.setdefault(row["message_id"], set()).add(row["voter"])
    for row in db.execute(
        "SELECT id, message_id, label FROM poll_options"
        f" WHERE message_id IN ({marks}) ORDER BY id",  # nosec B608
        list(polls),
    ):
        poll = polls[row["message_id"]]
        voters = votes.get(row["id"], [])
        option = {
            "id": row["id"],
            "label": row["label"],
            "votes": len(voters),
            "mine": user in voters,
        }
        if not poll["anonymous"]:
            # See _DELETED_VOTER for what comes after a "#".
            option["voters"] = [name.split("#")[0] for name in voters]
        poll["options"].append(option)
    for msg_id, poll in polls.items():
        poll["voters"] = len(people.get(msg_id, ()))
    return polls


def _attach_polls(db, result: list, user: str) -> None:
    """Add a ``poll`` key to those of the messages in *result* that are polls."""
    ids = [m["id"] for m in result if m["content_type"] == "poll" and not m["deleted"]]
    polls = polls_for(db, ids, user) if ids else {}
    for msg in result:
        if msg["id"] in polls:
            msg["poll"] = polls[msg["id"]]


def messages_page(channel, user, before=None, limit=HISTORY_PAGE_SIZE):
    """Return one page of a channel's history, newest page first.

    Where :func:`messages_since` answers "what changed after this cursor", this
    answers "give me the *n* messages ending here" — the query a client needs to
    open a channel without downloading its entire past, and to walk backwards as
    the user scrolls up.

    Deleted rows are omitted rather than returned as tombstones: a client
    paging through history has never seen them, so there is nothing to remove,
    and letting them consume slots would return short pages.

    :param channel: The channel name or DM identifier (already access-checked).
    :param user: The requesting username (for the late-joiner history clamp).
    :param before: Return only messages strictly older than this timestamp.
        ``None`` starts from the newest message.
    :param limit: Maximum rows to return.
    :returns: List of message dicts, **oldest first**, each with a ``reactions``
        key. Fewer than *limit* rows means the start of the channel was reached.
        There can be more: text and files sent together share one timestamp,
        which is what the next page is asked for by, so they are never split.
    :rtype: list[dict]
    """
    hist_start = _history_start(channel, user)

    clauses = ["channel = ?", "deleted = 0"]
    params: list = [channel]
    if before is not None:
        clauses.append("ts < ?")
        params.append(before)
    if hist_start is not None:
        clauses.append("ts >= ?")
        params.append(hist_start)
    params.append(limit)

    db = get_db()
    # Newest-first with a LIMIT to select the window, then flipped so callers
    # always receive rows in the chronological order the renderer expects.
    rows = db.execute(
        f"SELECT {_MESSAGE_COLUMNS} FROM messages "  # nosec B608
        f"WHERE {' AND '.join(clauses)} ORDER BY ts DESC, id DESC LIMIT ?",
        params,
    ).fetchall()
    if len(rows) == limit:
        rows += db.execute(
            f"SELECT {_MESSAGE_COLUMNS} FROM messages "  # nosec B608
            "WHERE channel = ? AND deleted = 0 AND ts = ? AND id < ?"
            " ORDER BY id DESC",
            (channel, rows[-1]["ts"], rows[-1]["id"]),
        ).fetchall()

    result = [dict(r) for r in reversed(rows)]
    _attach_reactions(db, result)
    _attach_polls(db, result, user)
    db.close()
    return result


@chat_bp.route("/messages/<channel>", methods=["GET"])
@auth.login_required
def messages(channel):
    """Fetch messages for a channel since a given timestamp.

    Route: ``GET /messages/<channel>?after=<timestamp>``

    Requires authentication.  The client delivers messages through the SSE
    push stream (:mod:`minimost.events`), which shares the same cursor-based
    core (:func:`messages_since`); this route exposes that core over plain
    HTTP, passing the timestamp of the last message seen as the ``after``
    query parameter so only rows changed since that point are returned.

    **What is returned:**

    A message row is included in the response if **any** of the following
    conditions are true since *after*:

    * It is a new, non-deleted message (``ts > after``).
    * It has been edited since *after* (``edited_ts > after``).
    * Its reactions have been updated since *after* (``reactions_ts > after``).
    * It was deleted after *after* (``deleted = 1 AND deleted_ts > after``).
      Deleted tombstones are returned so the client can remove the message
      from view.

    **Reactions enrichment:**

    After selecting the changed message rows, the current reactions for all of
    them are fetched from the ``reactions`` table (keyed by message ``id``) and
    merged into each row as a JSON string under the ``reactions`` key.

    **``after`` parameter handling:**

    * The string ``"NaN"`` (case-insensitive) is treated as ``0.0`` to guard
      against clients passing ``NaN`` on first load.
    * Non-numeric values are silently converted to ``0.0``.

    :param channel: The channel name or DM identifier.
    :type channel: str

    Query parameters:
        **after** (float, optional): Unix timestamp.  Only messages modified
        after this point are returned.  Defaults to ``0`` (return all
        messages).

    :returns: JSON array of message objects.  Each object has keys:
        ``id``, ``channel``, ``sender``, ``content``, ``filename``, ``ts``,
        ``edited``, ``edited_ts``, ``deleted``, ``deleted_ts``,
        ``reply_to_id``, ``reactions`` (JSON string or null),
        ``reactions_ts``.
    :rtype: flask.Response (application/json)
    """
    user = session["user"]

    # All messages now live in one shared database, so the channel-access check
    # that per-user databases gave us implicitly must be made explicit here.
    if not is_valid_channel(channel, user):
        return "forbidden", 403

    after = opt_float(request.args.get("after")) or 0.0

    # A first load (after=0) asks for a page, not the whole channel. Deltas
    # (after>0) stay uncapped — they are bounded by how much changed since the
    # cursor, and dropping any of them would desynchronise the client.
    #
    # Omitting ``limit`` at after=0 deliberately still returns the whole channel
    # including deleted tombstones: that is the full-sync form of this endpoint
    # (see test_messages_deleted_tombstone and the paging tests that use it as
    # their reference). The app's own callers always page — the browser client
    # sends HISTORY_PAGE_SIZE, and the /events stream resolves a zero cursor to
    # a page in _safe_messages — so nothing on the hot path takes this branch.
    if after == 0 and request.args.get("limit"):
        try:
            limit = max(1, min(int(request.args["limit"]), 200))
        except (ValueError, TypeError):
            limit = HISTORY_PAGE_SIZE
        return jsonify(messages_page(channel, user, limit=limit))

    return jsonify(messages_since(channel, user, after))


@chat_bp.route("/messages_before/<channel>", methods=["GET"])
@auth.login_required
def messages_before(channel):
    """Return the page of history immediately older than a timestamp.

    Route: ``GET /messages_before/<channel>?before=<ts>&limit=<n>``

    Backfill for scrolling up. ``/messages`` walks *forward* from a cursor, so
    it can't express "the messages before this one"; this walks backward.

    :param channel: The channel name or DM identifier.

    Query parameters:
        **before** (float, required): Return messages strictly older than this.
        **limit** (int, optional): Page size, capped at 200.

    :returns: JSON array of message objects, oldest first. Fewer than *limit*
        rows means the start of the channel was reached.
    :rtype: flask.Response (application/json)
    """
    user = session["user"]
    if not is_valid_channel(channel, user):
        return "forbidden", 403

    before = opt_float(request.args.get("before"))
    if before is None:
        return "invalid before", 400

    try:
        limit = max(1, min(int(request.args.get("limit", HISTORY_PAGE_SIZE)), 200))
    except (ValueError, TypeError):
        limit = HISTORY_PAGE_SIZE

    return jsonify(messages_page(channel, user, before=before, limit=limit))


def _insert_message(
    db,
    channel,
    sender,
    text,
    ts,
    reply_to_id,
    filenames,
    mentions=None,
    scheduled_for=None,
    client_msg_id=None,
):
    """Insert a message (and/or its file attachments) as canonical rows.

    One row per text body and one per uploaded file, all in the single shared
    database. Does not commit or close — the caller owns the transaction.
    *scheduled_for* is set only for a scheduled message: the time it was due.
    *client_msg_id* goes on the first row only, as it is unique per sender.

    :raises sqlite3.IntegrityError: If *client_msg_id* was already used.
    """
    if text:
        db.execute(
            "INSERT INTO messages (channel, sender, content, filename, ts,"
            " reply_to_id, mentions, scheduled_for, client_msg_id)"
            " VALUES (?, ?, ?, NULL, ?, ?, ?, ?, ?)",
            (
                channel,
                sender,
                text,
                ts,
                reply_to_id,
                mentions,
                scheduled_for,
                client_msg_id,
            ),
        )
        client_msg_id = None
    for filename in filenames:
        db.execute(
            "INSERT INTO messages (channel, sender, content, filename, ts,"
            " reply_to_id, scheduled_for, client_msg_id)"
            " VALUES (?, ?, '', ?, ?, ?, ?, ?)",
            (
                channel,
                sender,
                filename,
                ts,
                reply_to_id,
                scheduled_for,
                client_msg_id,
            ),
        )
        client_msg_id = None


def seed_read_state(user: str, ts: Optional[float] = None) -> None:
    """Start *user* caught up on every public channel as of *ts*.

    Messages live in one shared database, so a new account can see the whole
    public backlog the instant it exists — and, with no read watermark, every
    message of it counted as unread. A first login therefore opened on hundreds
    of unread badges, a flashing favicon and an unread count in the tab title,
    none of which the user had any way to have read. Seeding the watermark
    leaves the history there to scroll back through while starting the account
    at zero unread; anything posted after this point is genuinely new.

    :param user: The new account's canonical username.
    :param ts: Watermark to set, defaulting to now.
    :returns: None
    """
    if not CHANNELS:
        return
    when = time() if ts is None else ts
    db = get_db()
    try:
        for channel in CHANNELS:
            _advance_read(db, user, channel, when)
        db.commit()
    finally:
        db.close()


def post_welcome_message(new_user: str) -> None:
    """Post a system welcome message greeting a new user.

    Called from the signup flow when a new account is created.  Inserts a
    ``content_type = "system"`` message — rendered under the "MiniMost"
    identity, like other system notices — into the first public channel for
    every recipient (including the newcomer), so the whole community sees
    the new arrival being greeted.

    No-op if no public channels are configured.

    :param new_user: The username of the newly registered account.
    :type new_user: str
    :returns: None
    """
    if not CHANNELS:
        return
    channel = CHANNELS[0]
    content = f"Welcome to MiniMost, {new_user}! \U0001f44b Say hello \U0001f44b"
    post_notice(channel, content)


def _unix_newlines(text: str) -> str:
    """Return *text* with every line break as a single ``\\n``.

    Browsers submit a form's line breaks as two characters, which counted
    against the length limit and refused long messages the composer had allowed.
    """
    return text.replace("\r\n", "\n").replace("\r", "\n")


def read_outgoing(channel, sender):
    """Validate the composer form in the current request and save its files.

    Shared by :func:`send` and :func:`minimost.scheduled.schedule`, so a
    message is accepted or refused the same way whenever it is to be sent.

    :returns: ``(message, None)``, where *message* has the keys ``text``,
        ``reply_to_id`` and ``filenames``, or ``(None, error)``, where *error*
        is the response to refuse the request with.
    :rtype: tuple
    """
    if not is_valid_channel(channel, sender):
        return None, ("forbidden", 403)

    # Refuse to post into a conversation with nobody on the other end, rather
    # than accepting the message and dropping it (see unknown_dm_participants).
    missing = unknown_dm_participants(channel)
    if missing:
        # The names come from the URL and the response is HTML, so escape them.
        names = html.escape(", ".join(missing))
        return None, ("no account named {0}".format(names), 400)

    text = _unix_newlines(request.form.get("text") or "").rstrip()
    if len(text) > MAX_MESSAGE_LEN:
        return None, (f"message too long (max {MAX_MESSAGE_LEN} characters)", 413)
    reply_to_id_raw = request.form.get("reply_to_id")
    try:
        reply_to_id = int(reply_to_id_raw) if reply_to_id_raw else None
    except (ValueError, TypeError):
        reply_to_id = None

    files = request.files.getlist("files")
    size_err = _check_upload_sizes(files, _max_upload_size_bytes())
    if size_err:
        return None, size_err

    filenames = _save_uploaded_files(files)

    if not text and not filenames:
        return None, ("empty", 400)
    return {"text": text, "reply_to_id": reply_to_id, "filenames": filenames}, None


def _client_msg_id():
    """The ``client_id`` of the send request, or ``None`` if absent or malformed."""
    value = request.form.get("client_id") or ""
    return value if re.fullmatch(r"[A-Za-z0-9_-]{8,64}", value) else None


def _already_sent(sender, client_msg_id):
    """Return True if *sender* has already posted a message with this id."""
    if client_msg_id is None:
        return False
    db = get_db()
    try:
        row = db.execute(
            "SELECT 1 FROM messages WHERE sender = ? AND client_msg_id = ?",
            (sender, client_msg_id),
        ).fetchone()
    finally:
        db.close()
    return row is not None


@chat_bp.route("/send/<channel>", methods=["POST"])
@auth.login_required
@ratelimit.rate_limit("send", by="user")
def send(channel):
    """Send a message (and/or image attachments) to a channel.

    Route: ``POST /send/<channel>``

    Requires authentication.  Validates the channel, processes any uploaded
    images, then inserts the message into the shared message database.

    **Form fields:**

    * ``text`` (str, optional) — The message body.  Trailing whitespace is
      stripped.
    * ``reply_to_id`` (int, optional) — The ``id`` of the message being
      replied to.  Stored as a foreign key in the ``reply_to_id`` column.
    * ``files`` (multipart file list, optional) — One or more image files.
      Only files with extensions in :data:`ALLOWED_EXTENSIONS` are saved;
      others are silently skipped.
    * ``client_id`` (str, optional) — An id the client makes up for this
      message (8–64 letters, digits, ``-`` or ``_``). Sending the same id again
      returns ``"ok"`` without posting a second copy, so a client that lost the
      connection before the answer arrived can safely retry.

    At least one of *text* or *files* must be non-empty; a request with
    neither returns ``400 empty``.

    **Message storage:**

    Each message is one canonical row in the shared ``messages`` table:

    * A text body becomes one row; each uploaded image becomes an additional
      row (``content = ''`` with ``filename`` set to the UUID-based filename).
      Each send is always its own canonical row — consecutive short messages
      from the same sender are kept separate in the backend and only grouped
      visually in the frontend.
    * The sender's read watermark for the channel is advanced to this message,
      so their own message never counts as unread.

    **File naming:**

    Uploaded images are saved as ``<uuid4hex><original_ext>`` in
    :data:`UPLOAD_DIR` to prevent collisions and avoid directory traversal
    via crafted filenames.

    :param channel: Target channel name or DM identifier.
    :type channel: str
    :returns: The string ``"ok"`` on success.
    :rtype: flask.Response

    :raises: ``403 forbidden`` — if the user is not permitted to post to the
        channel.
    :raises: ``400 empty`` — if neither text nor valid files were provided.
    """
    sender = session["user"]
    client_msg_id = _client_msg_id()
    if _already_sent(sender, client_msg_id):
        return "ok"
    message, refusal = read_outgoing(channel, sender)
    if refusal:
        return refusal
    text = message["text"]

    mentions = _mentions_json(text, channel)
    db = get_db()
    try:
        ts = begin_write(db)
        _insert_message(
            db,
            channel,
            sender,
            text,
            ts,
            message["reply_to_id"],
            message["filenames"],
            mentions,
            client_msg_id=client_msg_id,
        )
        # The sender has implicitly read up to their own message.
        _advance_read(db, sender, channel, ts)
        db.commit()
    except sqlite3.IntegrityError:
        if client_msg_id is None:
            raise
        db.rollback()
        if not _already_sent(sender, client_msg_id):
            raise
        # The same message arrived twice at once and the other copy won. Drop
        # the files this one saved; nothing refers to them.
        for filename in message["filenames"]:
            (UPLOAD_DIR / filename).unlink()
        return "ok"
    finally:
        db.close()
    presence.clear_typing(sender, channel)

    return "ok"


@chat_bp.route("/message/<int:msg_id>", methods=["GET"])
@auth.login_required
def get_message(msg_id):
    """Fetch a single message by its database ID.

    Route: ``GET /message/<msg_id>``

    Requires authentication.  Used by the client to load the quoted parent
    message when rendering a reply thread, since the ``reply_to_id`` column
    stores only the ID rather than the full message content.

    A 404 is returned both when the message does not exist and when the caller
    may not read it (see :func:`_readable_message`).

    :param msg_id: The integer primary key of the message to retrieve.
    :type msg_id: int
    :returns: JSON object with keys ``id``, ``sender``, ``content``,
        ``filename``, and ``deleted``. A deleted message has no content.
    :rtype: flask.Response (application/json)

    :raises: ``404 not found`` — if no message with *msg_id* exists, or the
        caller may not read it.
    """
    user = session["user"]
    db = get_db()
    # Deleted ones are included: a reply quotes its parent as "[deleted message]".
    row = _readable_message(db, msg_id, user, include_deleted=True)
    db.close()
    if not row:
        return _NOT_FOUND, 404
    fields = ("id", "sender", "content", "filename", "deleted")
    return jsonify(_without_deleted_content({field: row[field] for field in fields}))


def _message_location(msg_id: int, user: str):
    """Return where message *msg_id* is, for a client about to jump to it.

    :returns: The message's ``id``, ``channel`` and ``ts``, or ``None`` if it is
        missing, deleted, or not *user*'s to read.
    :rtype: dict or None
    """
    db = get_db()
    row = _readable_message(db, msg_id, user)
    db.close()
    return row and {"id": row["id"], "channel": row["channel"], "ts": row["ts"]}


@chat_bp.route("/message/<int:msg_id>/location", methods=["GET"])
@auth.login_required
def message_location(msg_id):
    """Say where a message is, for a message link clicked inside the app.

    Route: ``GET /message/<msg_id>/location``

    :param msg_id: The message's ID, from the link.
    :type msg_id: int
    :returns: JSON object with keys ``id``, ``channel`` and ``ts``.
    :rtype: flask.Response (application/json)

    :raises: ``404`` with an ``error``, the same one whether the message is
        missing, deleted, or not the caller's to read.
    """
    location = _message_location(msg_id, session["user"])
    if not location:
        return jsonify({"error": _ERR_MESSAGE_LINK}), 404
    return jsonify(location)


@chat_bp.route("/m/<int:msg_id>", methods=["GET"])
@auth.login_required
def open_message(msg_id):
    """Open the app at one message.

    Route: ``GET /m/<msg_id>``

    The link grants nothing by itself: IDs are easy to guess, so access is
    checked on every open.  A message that cannot be opened still gets the app,
    which explains, with status 404 (a 403 would also fill the audit log with
    routine misses).

    :param msg_id: The message's ID.
    :type msg_id: int
    :returns: The chat page.
    :rtype: flask.Response (text/html)
    """
    location = _message_location(msg_id, session["user"])
    if not location:
        return render_app(message={"error": _ERR_MESSAGE_LINK}), 404
    return render_app(message=location)


def _can_access_file(filename: str, user: str) -> bool:
    """Return ``True`` if *user* can see any message carrying *filename*.

    Uploads live in one flat directory and are addressed by name alone, so
    without this the only thing standing between an attachment and any logged-in
    account is the 32-char UUID in its name — an attachment posted to a private
    channel or DM stayed readable by anyone who came across the URL (browser
    history, a pasted link, a proxy log).  Attachments inherit the visibility of
    the messages that carry them, exactly as ``/message/<id>`` does, including
    the cutoff for late joiners to a private channel, and go when they are deleted.

    :param filename: The stored upload name, as it appears in ``messages``.
    :param user: The requesting username.
    :rtype: bool
    """
    db = get_db()
    rows = db.execute(
        "SELECT channel, MAX(ts) AS ts FROM messages"
        " WHERE filename = ? AND deleted = 0 GROUP BY channel",
        (filename,),
    ).fetchall()
    # A scheduled message is not in `messages` yet; its attachments are visible
    # to its sender alone.
    pending = db.execute(
        "SELECT filenames FROM scheduled_messages"
        " WHERE sender = ? AND filenames IS NOT NULL",
        (user,),
    ).fetchall()
    db.close()
    if any(_can_read_since(r["channel"], r["ts"], user) for r in rows):
        return True
    return any(filename in json.loads(r["filenames"]) for r in pending)


@chat_bp.route("/files/<path:filename>", methods=["GET"])
@auth.login_required
def files(filename):
    """Serve an uploaded file.

    Route: ``GET /files/<filename>``

    Images are served inline; all other file types are served as attachments
    so the browser downloads rather than attempts to render them.

    Only served if the caller can see a message carrying the file.  Returns 404
    (not 403) so the endpoint doesn't confirm that an unreadable file exists.
    """
    if not _can_access_file(filename, session["user"]):
        return _NOT_FOUND, 404

    ext = Path(filename).suffix.lower()
    as_attachment = ext not in IMAGE_EXTENSIONS
    if as_attachment:
        # Strip the 32-char UUID prefix + underscore separator to recover the original name
        download_name = (
            filename[33:] if len(filename) > 33 and filename[32] == "_" else filename
        )
        return common.send_attachment(
            send_from_directory,
            UPLOAD_DIR,
            filename,
            as_attachment=True,
            name=download_name,
        )
    resp = send_from_directory(UPLOAD_DIR, filename)
    if len(filename) > 33 and filename[32] == "_":
        # What "Save image as" suggests: the name it was sent under.
        quoted = quote(filename[33:])
        resp.headers["Content-Disposition"] = f"inline; filename*=UTF-8''{quoted}"
    return resp


# How much of an uploaded file /file_preview reads, and how much of that it
# inspects to decide whether a file of unknown type is text.
_FILE_PREVIEW_MAX_BYTES = 512 * 1024
_FILE_PREVIEW_SNIFF_BYTES = 8 * 1024


@chat_bp.route("/file_preview/<path:filename>", methods=["GET"])
@auth.login_required
def file_preview(filename):
    """Return a code preview for an uploaded text file.

    Route: ``GET /file_preview/<filename>``

    Reads up to :data:`_FILE_PREVIEW_MAX_BYTES` of the file from
    :data:`UPLOAD_DIR` and returns the same code-preview dict shape used by the
    Bitbucket preview routes. A file previews if its name is in the known
    text-file set or, failing that, if its content looks like text (see
    :func:`minimost.preview.looks_like_text`). Returns ``{}`` for binary or
    unreadable files.
    """
    # Same visibility rule as /files — the preview returns the file's contents.
    if not _can_access_file(filename, session["user"]):
        abort(404)
    path = UPLOAD_DIR / Path(filename).name

    # Strip the 32-char UUID prefix to recover the original filename — needed
    # both for the header and for matching special names (Makefile, Jenkinsfile)
    # whose stored form is prefixed and so never matches on its own.
    display_name = (
        filename[33:] if len(filename) > 33 and filename[32] == "_" else filename
    )

    # The card shows at most 1000 lines, so don't read a large log whole.
    try:
        with path.open("rb") as f:
            data = f.read(_FILE_PREVIEW_MAX_BYTES)
    except OSError:
        return jsonify({})

    # Known source/text names always preview; anything else (.log, .patch,
    # README…) previews when its leading bytes look like text. The client
    # highlights by extension and shows other files as plain text.
    if not (
        preview_mod.is_text_filename(display_name)
        or preview_mod.looks_like_text(data[:_FILE_PREVIEW_SNIFF_BYTES])
    ):
        return jsonify({})
    raw = data.decode("utf-8", errors="replace")

    result = preview_mod._build_code_result(
        raw, display_name, None, None, f"/files/{filename}"
    )
    return jsonify(result)


# Bounds how much SQL one request can build; no real search has this many words.
_MAX_SEARCH_TERMS = 20


def _search_terms(query):
    """Split a search query into the pieces a message must all contain.

    Words are matched separately, in any order. Text in double quotes is kept
    together, so ``"red on main" libusb`` needs that exact phrase and the word.
    ``searchTerms()`` in ``chat-search.js`` splits the same way for highlighting.

    :param query: The query as typed.
    :returns: The non-empty terms.
    :rtype: list[str]
    """
    terms = []
    for phrase, word in re.findall(r'"([^"]+)"|(\S+)', query):
        # A lone quote is one still being typed, not part of the text.
        term = phrase.strip() or re.sub(r'^"', "", re.sub(r'"$', "", word))
        if term:
            terms.append(term)
    return terms[:_MAX_SEARCH_TERMS]


def _compose_search_sql(query, clauses, params):
    """Build the SQL statement and bound parameters for :func:`search_messages`.

    Picks the trigram FTS5 path for keyword queries long enough for the index
    and falls back to a plain ``LIKE`` scan otherwise (or when there is no
    keyword at all). Only constant clause strings are concatenated; every user
    value is passed as a ``?`` placeholder, so this is not an injection vector.

    :param query: The (already stripped) keyword, possibly empty.
    :param clauses: The ``WHERE`` clause fragments accumulated so far.
    :param params: The bound parameters matching *clauses*.
    :returns: A ``(sql, params)`` tuple ready for execution.
    :rtype: tuple[str, list]
    """
    terms = _search_terms(query)
    indexed = [t for t in terms if len(t) >= common.SEARCH_MIN_TOKEN]
    # Words too short for the trigram index (< 3 chars) are matched by scanning.
    for term in terms:
        if len(term) < common.SEARCH_MIN_TOKEN:
            clauses.append("m.content LIKE '%' || ? || '%' ESCAPE '\\'")
            params.append(_like_literal(term))
    where = " AND ".join(clauses)

    if indexed:
        # Trigram-indexed substring match: the MATCH is served from messages_fts
        # in sub-millisecond time however large the history is. Wrapping each term
        # in a quoted FTS5 phrase (doubling any embedded quote) makes it a literal
        # substring with no special-character handling, matching LIKE semantics.
        # `id` is AUTOINCREMENT and so monotonic with `ts`, so ordering by the FTS
        # rowid descending is newest-first and lets FTS5 stop after 50 rows
        # instead of sorting the full match set.
        match = " AND ".join('"' + t.replace('"', '""') + '"' for t in indexed)
        sql = (
            "SELECT m.id, m.channel, m.sender, m.content, m.filename, m.ts "  # nosec B608
            "FROM messages_fts f JOIN messages m ON m.id = f.rowid "
            "WHERE f.content MATCH ? AND " + where + " "
            "ORDER BY f.rowid DESC LIMIT 50"
        )
        return sql, [match, *params]

    # No keyword, or only short ones: a plain scan.
    sql = (
        "SELECT m.id, m.channel, m.sender, m.content, m.filename, m.ts "  # nosec B608
        "FROM messages m "
        "WHERE " + where + " ORDER BY m.ts DESC LIMIT 50"
    )
    return sql, params


def _search_attachments(db, terms, clauses, params):
    """Find attachments whose file name contains every one of *terms*.

    The name starts after the id it is stored under (:func:`_save_uploaded_files`).
    """
    named = " AND ".join(
        ["substr(m.filename, 34) LIKE '%' || ? || '%' ESCAPE '\\'"] * len(terms)
    )
    return db.execute(
        "SELECT m.id, m.channel, m.sender, m.content, m.filename, m.ts "  # nosec B608
        "FROM messages m WHERE m.filename IS NOT NULL AND "
        + " AND ".join([named, *clauses])
        + " ORDER BY m.ts DESC LIMIT 50",
        [*map(_like_literal, terms), *params],
    ).fetchall()


@chat_bp.route("/search_messages", methods=["GET"])
@auth.login_required
def search_messages():
    """Search the current user's message history by keyword.

    Route: ``GET /search_messages?q=<query>``

    Requires authentication.  Performs a case-insensitive substring search,
    for messages containing every word of the query (see
    :func:`_search_terms`), across the ``content`` column of the current user's ``messages`` table,
    excluding deleted messages.  The keyword match is served by the trigram
    FTS5 index (:func:`~minimost.common._ensure_search_index`) so it stays
    sub-millisecond regardless of history size; queries shorter than
    :data:`~minimost.common.SEARCH_MIN_TOKEN` characters, which the trigram
    index cannot serve, fall back to a plain ``LIKE`` scan.

    Results are returned in descending timestamp order (newest first) and
    limited to 50 rows to keep responses fast.  The search runs over the single
    shared database but is constrained by an explicit access clause (see
    :func:`_search_access`) to only the channels the caller may read — public
    channels, the private channels they belong to, and their own DMs — with
    private-channel backlog hidden from late joiners.

    Query parameters (all optional, combined with ``AND``):
        **q** (str): Words to look for, each matched as a case-insensitive
        substring of the message content. Quote a phrase to keep it together.

        **from** (str): Restrict to messages from this sender (matched
        case-insensitively).

        **channel** (str): Restrict to a single channel identifier.

        **start** / **end** (float): Inclusive lower / exclusive upper bound
        on the message timestamp, as epoch seconds.  The client computes
        these from the picked dates using the viewer's local timezone.

    At least one filter must be supplied; a request with no filters returns
    ``[]`` without hitting the database, so an empty search box never dumps
    the whole history.

    :returns: JSON array of matching message objects, each with keys
        ``id``, ``channel``, ``sender``, ``content``, ``filename`` and ``ts``.
        An attachment is found by its file name.
    :rtype: flask.Response (application/json)
    """
    user = session["user"]

    query = request.args.get("q", "").strip()
    sender = request.args.get("from", "").strip()
    channel = request.args.get("channel", "").strip()
    start_ts = opt_float(request.args.get("start"))
    end_ts = opt_float(request.args.get("end"))

    # An empty search box must never dump the whole history.
    if not (query or sender or channel or start_ts is not None or end_ts is not None):
        return jsonify([])

    # Filters on the base table. The `m.` alias matches both query shapes below.
    clauses = ["m.deleted = 0"]
    params = []
    if sender:
        clauses.append("m.sender = ? COLLATE NOCASE")
        params.append(sender)

    # Channel access control. With one shared database the search must be
    # confined to channels the user may read — a single explicit channel they
    # can access, or otherwise the full set of channels visible to them.
    history_starts = {}
    if channel:
        if not is_valid_channel(channel, user):
            return jsonify([])
        clauses.append("m.channel = ?")
        params.append(channel)
        hs = _history_start(channel, user)
        if hs is not None:
            history_starts[channel] = hs
    else:
        access_clause, access_params, history_starts = _search_access(user)
        clauses.append(access_clause)
        params.extend(access_params)

    if start_ts is not None:
        clauses.append("m.ts >= ?")
        params.append(start_ts)
    if end_ts is not None:
        clauses.append("m.ts < ?")
        params.append(end_ts)

    # Hide private-channel backlog from members who joined later. Done in the
    # query, before its LIMIT: dropped afterwards, hidden matches used up the
    # fifty places and left older ones the user may see out of the results.
    for name, start in history_starts.items():
        clauses.append("NOT (m.channel = ? AND m.ts < ?)")
        params.extend((name, start))

    terms = _search_terms(query)
    if query and not terms:
        return jsonify([])  # a lone quote, with the phrase still to come
    shared = (list(clauses), list(params))
    sql, params = _compose_search_sql(query, clauses, params)

    db = get_db()
    # The SQL text is built only from constant clause fragments in
    # _compose_search_sql / _search_access; every user value is a bound `?`
    # parameter, so this is not an injection sink despite the dynamic assembly.
    cur = db.execute(sql, params)  # codeql[py/sql-injection]
    found = cur.fetchall()
    if terms:
        found += _search_attachments(db, terms, *shared)
        found = sorted(found, key=lambda r: r["ts"], reverse=True)[:50]
    db.close()

    return jsonify([dict(r) for r in found])


@chat_bp.route("/edit/<int:msg_id>", methods=["POST"])
@auth.login_required
def edit(msg_id):
    """Edit the text content of the current user's message.

    Route: ``POST /edit/<msg_id>``

    Requires authentication.  Only the original sender may edit a message;
    any other user's attempt returns ``403 forbidden``.

    Only text messages can be edited — rows with a non-null ``filename``
    (image attachments) are excluded from the ``UPDATE`` by the
    ``AND filename IS NULL`` clause.

    **Propagation:**

    The message is a single canonical row in the shared database, so the edit
    is one ``UPDATE`` by ``id``.  The ``edited`` flag is set to ``1`` and
    ``edited_ts`` records when the edit occurred so the change query
    (:func:`messages_since`) picks it up for every viewer.

    Form fields:
        **text** (str): The new message content.  Stripped of leading/trailing
        whitespace.

    :param msg_id: The integer ``id`` of the message to edit.
    :type msg_id: int
    :returns: The string ``"ok"`` on success.
    :rtype: flask.Response

    :raises: ``403 forbidden`` — if the message does not belong to the
        current user or does not exist.
    """
    editor = session["user"]
    new_text = _unix_newlines(request.form.get("text", "")).strip()
    if not new_text:
        return "empty", 400
    if len(new_text) > MAX_MESSAGE_LEN:
        return f"message too long (max {MAX_MESSAGE_LEN} characters)", 413

    db = get_db()
    # Having written it is not enough: somebody who has left a private channel
    # must not be able to put new words in front of the people still in it.
    row = _readable_message(db, msg_id, editor, include_deleted=True)

    if not row or row["sender"] != editor:
        db.close()
        return "forbidden", 403

    # Votes were cast on the question as it was asked.
    if db.execute("SELECT 1 FROM polls WHERE message_id = ?", (msg_id,)).fetchone():
        db.close()
        return "a poll can't be edited", 409

    # An attachment row has no text body to edit and a deleted one is gone. The
    # UPDATE's own `filename IS NULL` guard silently matched nothing in the first
    # case and still answered "ok", so the client showed the edit as applied and
    # only a reload revealed it had never happened.
    if row["filename"] is not None or row["deleted"]:
        db.close()
        return "not editable", 409

    mentions = _mentions_json(new_text, row["channel"])
    now = begin_write(db)
    db.execute(
        """
        UPDATE messages
        SET content = ?, edited = 1, edited_ts = ?, mentions = ?
        WHERE id = ? AND filename IS NULL
        """,
        (new_text, now, mentions, msg_id),
    )
    db.commit()
    db.close()

    return "ok"


@chat_bp.route("/delete/<int:msg_id>", methods=["POST"])
@auth.login_required
def delete_message(msg_id):
    """Soft-delete the current user's message.

    Route: ``POST /delete/<msg_id>``

    Requires authentication.  Only the original sender may delete a message;
    other users receive ``403 forbidden``.

    **Soft delete, not hard delete:**

    The message row is *not* removed from the database.  Instead, ``deleted``
    is set to ``1`` and ``deleted_ts`` records when the deletion occurred.
    This allows the change query (:func:`messages_since`) to return a
    tombstone to any client that has already cached the message, so they can
    remove it from their view.  The actual row is preserved for audit/admin
    purposes.

    **Propagation:**

    Like edits, the soft-delete is a single ``UPDATE`` by ``id`` on the
    canonical row in the shared database, so every viewer sees it.

    :param msg_id: The integer ``id`` of the message to delete.
    :type msg_id: int
    :returns: The string ``"ok"`` on success.
    :rtype: flask.Response

    :raises: ``403 forbidden`` — if the message was not sent by the current
        user or does not exist.
    """
    deleter = session["user"]

    db = get_db()
    row = _readable_message(db, msg_id, deleter, include_deleted=True)

    if not row or row["sender"] != deleter:
        db.close()
        return "forbidden", 403

    now = begin_write(db)
    db.execute(
        "UPDATE messages SET deleted = 1, deleted_ts = ? WHERE id = ?",
        (now, msg_id),
    )
    db.commit()
    db.close()

    return "ok"


VALID_REACTIONS = {
    # Original set
    "airplane",
    "alien",
    "angry",
    "anguished",
    "apple",
    "archery",
    "astonished",
    "atom",
    "avocado",
    "axolotl",
    "balloon",
    "banana",
    "bandage",
    "basketball",
    "bat",
    "bear",
    "bee",
    "beer",
    "bell",
    "bento",
    "bicycle",
    "bomb",
    "book",
    "boxing",
    "brain",
    "bread",
    "broken_heart",
    "bug",
    "bulb",
    "burger",
    "butterfly",
    "cactus",
    "cake",
    "call_me",
    "camera",
    "candle",
    "canoe",
    "car",
    "cat",
    "champagne",
    "chart",
    "check",
    "chess",
    "chocolate",
    "clapper_board",
    "clap",
    "cloud",
    "clown",
    "cocktail",
    "coffee",
    "cold_face",
    "comet",
    "compass",
    "confounded",
    "cowboy",
    "crab",
    "cross_fingers",
    "crown",
    "crying",
    "crystal_ball",
    "curry",
    "dart",
    "desert",
    "devil",
    "die",
    "dinosaur",
    "dizzy",
    "dna",
    "dog",
    "donut",
    "dragon",
    "drum",
    "duck",
    "dumpling",
    "earth",
    "eyes",
    "fire",
    "fireworks",
    "fist",
    "flag",
    "flamingo",
    "flower",
    "flushed",
    "football",
    "four_leaf",
    "fox",
    "fries",
    "frog",
    "gaming",
    "gear",
    "gem",
    "ghost",
    "gift",
    "golf",
    "grapes",
    "grimace",
    "grinning",
    "guitar",
    "gun",
    "hammer",
    "handshake",
    "headphones",
    "hear_no_evil",
    "heart",
    "heart_black",
    "heart_blue",
    "heart_box",
    "heart_brown",
    "heart_eyes",
    "heart_green",
    "heart_grow",
    "heart_orange",
    "heart_pink",
    "heart_purple",
    "heart_white",
    "heart_yellow",
    "hedgehog",
    "helicopter",
    "hot_dog",
    "hot_face",
    "hourglass",
    "hugging",
    "ice_cream",
    "innocent",
    "island",
    "jellyfish",
    "joystick",
    "juice",
    "key",
    "laptop",
    "laugh",
    "lightning",
    "lion",
    "lock",
    "love_you",
    "magnet",
    "magnify",
    "mammoth",
    "map",
    "mask",
    "medal",
    "melting",
    "microphone",
    "microscope",
    "milk",
    "milky_way",
    "mind_blown",
    "money_mouth",
    "money",
    "monkey",
    "monocle",
    "moon",
    "mountain",
    "muscle",
    "mushroom",
    "music",
    "nauseated",
    "nerd",
    "neutral",
    "newspaper",
    "no",
    "octopus",
    "ok",
    "open_hands",
    "owl",
    "package",
    "palette",
    "palm_tree",
    "pancakes",
    "panda",
    "parrot",
    "partying",
    "party",
    "peace",
    "pencil",
    "penguin",
    "pensive",
    "persevere",
    "phone",
    "piano",
    "pig",
    "pill",
    "pinch",
    "pin",
    "pizza",
    "pleading",
    "point_down",
    "point_left",
    "point_right",
    "point_up",
    "poop",
    "popcorn",
    "pray",
    "rage",
    "rainbow",
    "raised_eyebrow",
    "raised_hands",
    "ramen",
    "recycle",
    "relieved",
    "revolving_hearts",
    "robot",
    "rocket",
    "rofl",
    "sad",
    "salute",
    "saturn",
    "scissors",
    "scream",
    "seal",
    "see_no_evil",
    "shark",
    "shield",
    "ship",
    "shrimp",
    "shushing",
    "ski",
    "skull",
    "sleeping",
    "slightly_smile",
    "sloth",
    "smile",
    "smirk",
    "snake",
    "sneezing",
    "snowflake",
    "soccer",
    "spaghetti",
    "sparkle",
    "sparkling_heart",
    "speak_no_evil",
    "star_struck",
    "star",
    "stethoscope",
    "strawberry",
    "sunflower",
    "sunglasses",
    "sun",
    "surf",
    "sushi",
    "sweat_smile",
    "swim",
    "taco",
    "tada",
    "target",
    "tea",
    "telescope",
    "tennis",
    "test_flask",
    "test_tube",
    "thinking",
    "thread",
    "thumbsdown",
    "thumbsup",
    "tongue",
    "toolbox",
    "tornado",
    "train",
    "trash",
    "triumph",
    "trophy",
    "trumpet",
    "turtle",
    "two_hearts",
    "ufo",
    "unicorn",
    "upside_down",
    "vampire",
    "violin",
    "volcano",
    "vulcan",
    "waffle",
    "warning",
    "watermelon",
    "wave",
    "whale",
    "wink",
    "wolf",
    "woozy",
    "worried",
    "wow",
    "wrench",
    "writing",
    "yarn",
    "yawn",
    "yoga",
    "zap",
    "zipper",
    "zombie",
    # More faces
    "expressionless",
    "no_mouth",
    "rolling_eyes",
    "hushed",
    "sleepy",
    "drooling",
    "lying",
    "exhaling",
    "holding_back_tears",
    "peeking",
    "hand_over_mouth",
    "dotted_face",
    "shaking_face",
    "diagonal_mouth",
    "heart_on_fire",
    "mending_heart",
    # More gestures
    "middle_finger",
    "backhand_up",
    "raised_back",
    "heart_hands",
    "left_fist",
    "right_fist",
    "splayed_hand",
    "palm_up",
    "palm_down",
    "point_at_you",
    # More animals
    "horse",
    "cow",
    "sheep",
    "goat",
    "rabbit",
    "hamster",
    "mouse",
    "chipmunk",
    "otter",
    "raccoon",
    "skunk",
    "gorilla",
    "elephant",
    "hippo",
    "giraffe",
    "camel",
    "zebra",
    "kangaroo",
    "koala",
    "deer",
    "llama",
    "peacock",
    "swan",
    "eagle",
    "dove",
    "rooster",
    "fish",
    "tropical_fish",
    "dolphin",
    "lobster",
    "squid",
    "snail",
    "worm",
    "oyster",
    "rhino",
    "crocodile",
    "microbe",
    # More food & drink
    "bagel",
    "croissant",
    "pretzel",
    "cheese",
    "egg",
    "bacon",
    "sandwich",
    "wrap",
    "salad",
    "soup",
    "salt",
    "honey",
    "lollipop",
    "candy",
    "bubble_tea",
    "ice",
    "mate",
    "fortune_cookie",
    "tamale",
    "flatbread",
    "beans",
    "blueberries",
    "mango",
    "kiwi",
    "pear",
    "peach",
    "cherry",
    "lemon",
    "tangerine",
    "pineapple",
    "melon",
    "tomato",
    "garlic",
    "onion",
    "carrot",
    "broccoli",
    "corn",
    "hot_pepper",
    # More sports & activities
    "baseball",
    "softball",
    "badminton",
    "rugby",
    "ping_pong",
    "flying_disc",
    "sled",
    "parachute",
    "martial_arts",
    "climbing",
    "weightlifting",
    "skateboard",
    "lacrosse",
    "ice_skate",
    "fishing",
    "diving",
    "cards",
    # More music
    "saxophone",
    "banjo",
    "accordion",
    "notes",
    "long_drum",
    # More vehicles
    "motorcycle",
    "race_car",
    "speedboat",
    "sailboat",
    "bus",
    "truck",
    "fire_truck",
    "ambulance",
    "tractor",
    "motor_scooter",
    # More nature & plants
    "seedling",
    "evergreen",
    "deciduous",
    "chestnut",
    "cherry_blossom",
    "rose",
    "tulip",
    "lotus",
    "bouquet",
    "wilted_flower",
    "herb",
    "maple_leaf",
    "leaves",
    "water_wave",
    "droplet",
    "fog",
    "cyclone",
    "umbrella",
    "snowman",
    "rainbow_flag",
    # More symbols & objects
    "hundred",
    "speech_bubble",
    "thought_bubble",
    "zzz",
    "anger",
    "red_circle",
    "blue_circle",
    "green_circle",
    "infinity",
    "syringe",
    "fire_extinguisher",
    "safety_pin",
    "broom",
    "soap",
    "nazar",
    "teddy_bear",
    "magic_wand",
    "kite",
    "yo_yo",
    "boomerang",
    "axe",
    "ladder",
    "mirror",
    "chair",
    "battery",
    "floppy",
    "cd",
    "globe",
    "satellite",
    # Celebrations & holidays
    "jack_o_lantern",
    "christmas_tree",
    "sparkler",
    "firecracker",
    "ribbon",
    "ticket",
}


# The disk allows 255 bytes, and the id in front of the name takes 33.
MAX_STORED_NAME_LEN = 200


def _shorten_name(name: str, ext: str) -> str:
    """Cut *name* to :data:`MAX_STORED_NAME_LEN` bytes, keeping its extension."""
    if len(name.encode()) <= MAX_STORED_NAME_LEN:
        return name
    keep = ext if len(ext.encode()) <= 20 else ""
    room = MAX_STORED_NAME_LEN - len(keep.encode())
    return name.encode()[:room].decode(errors="ignore") + keep


def _storable(name: str) -> bool:
    """Whether the file system can take *name* (not if its encoding is ASCII)."""
    try:
        os.fsencode(name)
    except UnicodeEncodeError:
        return False
    return True


def _save_uploaded_files(files) -> List[str]:
    """Save uploaded files of any type, returning their stored filenames.

    Every file is stored as ``<uuid32hex>_<sanitized_original_name>`` so the
    original name can be recovered by slicing off the first 33 chars; the
    client shows it under an image and on a file's download card. (Images were
    once stored as a bare ``<uuid32hex><ext>``; those still load, with no name
    to show.)
    """
    filenames = []
    for f in files:
        if not hasattr(f, "filename") or not f.filename:
            continue
        ext = os.path.splitext(f.filename)[1].lower()
        uid = uuid.uuid4().hex
        # Sanitising can strip a name down to nothing, or to just its extension
        # ("фото.png" comes back as "png"). Either way the stored name must
        # still end in the real extension, which is how an image is told apart.
        fallback = "image" if ext in IMAGE_EXTENSIONS else "file"
        safe = common.safe_filename(f.filename)
        if not safe or os.path.splitext(safe)[1].lower() != ext or not _storable(safe):
            safe = f"{fallback}{ext}"
        safe = _shorten_name(safe, ext)
        filename = f"{uid}_{safe}"
        f.save(UPLOAD_DIR / filename)
        filenames.append(filename)
    return filenames


@chat_bp.route("/react/<int:msg_id>", methods=["POST"])
@auth.login_required
def react(msg_id):
    """Toggle an emoji reaction on a message.

    Route: ``POST /react/<msg_id>``

    Requires authentication.  The reaction is **toggled**: if the current
    user has already reacted with this emoji, the reaction is removed;
    otherwise it is added.

    **Storage:**

    Reactions live in the ``reactions`` table of the shared message database,
    keyed by the real message ``id``.  Toggling is a single atomic insert or
    delete on one ``(message_id, emoji, reactor)`` row — no per-user fan-out
    and no read-modify-write race.

    **Propagation:**

    After toggling, the function bumps the ``reactions_ts`` column on the
    message row.  This causes the change query (:func:`messages_since`) to
    return the row again to every viewer, and the client re-fetches the
    current reactions from the response.

    Form fields:
        **reaction** (str): The emoji name to toggle.  Either a member of
        :data:`VALID_REACTIONS`, or a custom emoji written as ``:name:``
        (see :func:`upload_custom_emoji`).

    :param msg_id: The integer ``id`` of the message to react to.
    :type msg_id: int
    :returns: JSON object mapping emoji names to lists of reactors, e.g.
        ``{"thumbs_up": ["alice", "bob"], "heart": ["charlie"]}``.
    :rtype: flask.Response (application/json)

    :raises: ``400 invalid reaction`` — if *reaction* is neither in
        :data:`VALID_REACTIONS` nor an existing custom emoji (removing a
        reaction whose custom emoji has since been deleted is still allowed).
    :raises: ``404 not found`` — if *msg_id* does not exist, or the caller may
        not access its channel.
    """
    user = session["user"]
    reaction = request.form.get("reaction", "").strip()

    custom_name = _custom_reaction_name(reaction)
    if reaction not in VALID_REACTIONS and custom_name is None:
        return "invalid reaction", 400

    db = get_db()
    # A deleted message is a 404 too: the row survives as a tombstone, but from
    # every caller's point of view the message is gone, and a reaction on one
    # would only ever be visible to whoever raced the delete.
    if not _readable_message(db, msg_id, user):
        db.close()
        return _NOT_FOUND, 404

    # Locked before looking, so the same reaction sent twice at once is a toggle
    # on and a toggle off, rather than two inserts of which the second fails.
    now = begin_write(db)
    existing = db.execute(
        "SELECT 1 FROM reactions WHERE message_id=? AND emoji=? AND reactor=?",
        (msg_id, reaction, user),
    ).fetchone()

    if existing:
        db.execute(
            "DELETE FROM reactions WHERE message_id=? AND emoji=? AND reactor=?",
            (msg_id, reaction, user),
        )
    elif custom_name is not None and not _custom_emoji_exists(db, custom_name):
        # Removing a reaction is always allowed (above), but a new one may only
        # use a custom emoji that still exists.
        db.close()
        return "invalid reaction", 400
    else:
        db.execute(
            "INSERT INTO reactions (message_id, emoji, reactor) VALUES (?, ?, ?)",
            (msg_id, reaction, user),
        )

    # Bump reactions_ts so the polling query re-sends this row to every viewer.
    db.execute("UPDATE messages SET reactions_ts=? WHERE id=?", (now, msg_id))

    rx_rows = db.execute(
        "SELECT emoji, reactor FROM reactions WHERE message_id=?", (msg_id,)
    ).fetchall()
    db.commit()
    db.close()

    reactions = {}
    for emoji, reactor in rx_rows:
        reactions.setdefault(emoji, []).append(reactor)

    return jsonify(reactions)


# ── Custom emoji ──────────────────────────────────────────────────────────────
# Workspace-wide images anyone can upload. Messages refer to one as ``:name:``
# and reactions store it under that same ``:name:`` key, which keeps custom
# reactions in a namespace of their own: a built-in reaction name never has
# colons, so the two can never collide.

# Lower-case words joined by single ``_`` or ``-``. Forbidding leading,
# trailing and doubled separators means a shortcode can never contain ``__``,
# which the client's markdown would otherwise read as underline.
CUSTOM_EMOJI_NAME_RE = re.compile(r"[a-z0-9]+(?:[_-][a-z0-9]+)*")
CUSTOM_EMOJI_NAME_MIN_LEN = 2
CUSTOM_EMOJI_NAME_MAX_LEN = 32
# Every emoji is pushed to every open tab, so the list must stay bounded.
MAX_CUSTOM_EMOJIS = 500

# The stored type is decided by the file's leading bytes, never by the name the
# browser sent, so nothing but these raster formats is ever served from
# EMOJI_DIR (an SVG could carry script).
_EMOJI_SIGNATURES = (
    (b"\x89PNG\r\n\x1a\n", ".png"),
    (b"GIF87a", ".gif"),
    (b"GIF89a", ".gif"),
    (b"\xff\xd8\xff", ".jpg"),
)


def _sniff_emoji_ext(head: bytes) -> Optional[str]:
    """Return the file extension for an emoji image's leading bytes, or ``None``."""
    for signature, ext in _EMOJI_SIGNATURES:
        if head.startswith(signature):
            return ext
    if len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return ".webp"
    return None


def _unlink_quietly(path: Path) -> None:
    """Delete *path*, ignoring a file that is already gone.

    ``Path.unlink(missing_ok=True)`` would do, but needs Python 3.8.
    """
    try:
        path.unlink()
    except FileNotFoundError:
        pass


def _custom_reaction_name(reaction: str) -> Optional[str]:
    """Return the emoji name in a ``:name:`` reaction key, or ``None``."""
    if len(reaction) < 3 or reaction[0] != ":" or reaction[-1] != ":":
        return None
    name = reaction[1:-1]
    if not CUSTOM_EMOJI_NAME_RE.fullmatch(name):
        return None
    return name


def _custom_emoji_exists(db, name: str) -> bool:
    """Return whether a custom emoji called *name* exists."""
    row = db.execute("SELECT 1 FROM custom_emojis WHERE name = ?", (name,)).fetchone()
    return row is not None


def custom_emoji_list() -> List[dict]:
    """Return every custom emoji as ``{"name", "url", "creator"}``, by name."""
    db = get_db()
    rows = db.execute(
        "SELECT name, filename, creator FROM custom_emojis ORDER BY name"
    ).fetchall()
    db.close()
    return [
        {
            "name": r["name"],
            "url": f"/emoji_files/{r['filename']}",
            "creator": r["creator"],
        }
        for r in rows
    ]


def _validate_custom_emoji_name(name: str) -> Optional[str]:
    """Return an error message if *name* is not a usable new shortcode."""
    if not (CUSTOM_EMOJI_NAME_MIN_LEN <= len(name) <= CUSTOM_EMOJI_NAME_MAX_LEN):
        return (
            f"name must be {CUSTOM_EMOJI_NAME_MIN_LEN}-"
            f"{CUSTOM_EMOJI_NAME_MAX_LEN} characters"
        )
    if not CUSTOM_EMOJI_NAME_RE.fullmatch(name):
        return "name may use lower-case letters, digits, and single _ or - between them"
    if name in VALID_REACTIONS:
        return "that name is already a built-in emoji"
    return None


@chat_bp.route("/emojis", methods=["GET"])
@auth.login_required
def list_custom_emojis():
    """List the workspace's custom emoji.

    Route: ``GET /emojis``

    Also pushed to every open tab as the ``custom_emojis`` SSE event, so a new
    or deleted emoji shows up everywhere without a refresh.

    :returns: JSON array of ``{"name", "url", "creator"}``, sorted by name.
    :rtype: flask.Response (application/json)
    """
    return jsonify(custom_emoji_list())


@chat_bp.route("/emojis", methods=["POST"])
@auth.login_required
@ratelimit.rate_limit("emoji", by="user")
def upload_custom_emoji():
    """Add a custom emoji for the whole workspace.

    Route: ``POST /emojis``

    Form fields:
        **name** (str): The shortcode, without colons (see
        :data:`CUSTOM_EMOJI_NAME_RE`). Stored lower-cased.
        **image** (file): A PNG, GIF, JPEG or WebP image no larger than the
        ``max_emoji_size_kb`` setting (default 512 KiB). The type is read
        from the file's contents, not its name.

    :returns: The new emoji as ``{"name", "url", "creator"}`` (``201``).
    :rtype: flask.Response (application/json)

    :raises: ``400`` — bad name, missing file, or not a supported image.
    :raises: ``409`` — the name is taken, or the workspace is at
        :data:`MAX_CUSTOM_EMOJIS`.
    :raises: ``413`` — the image is too large.
    """
    user = session["user"]
    name = request.form.get("name", "").strip().strip(":").lower()
    error = _validate_custom_emoji_name(name)
    if error:
        return jsonify({"error": error}), 400

    f = request.files.get("image")
    if not f or not f.filename:
        return jsonify({"error": "no image"}), 400

    f.stream.seek(0, 2)
    size = f.stream.tell()
    f.stream.seek(0)
    max_bytes = _max_emoji_size_bytes()
    if size > max_bytes:
        return jsonify({"error": f"image too large (max {max_bytes // 1024} KB)"}), 413

    ext = _sniff_emoji_ext(f.stream.read(16))
    f.stream.seek(0)
    if ext is None:
        return jsonify({"error": "image must be PNG, GIF, JPEG or WebP"}), 400

    filename = f"{uuid.uuid4().hex}{ext}"
    db = get_db()
    try:
        if _custom_emoji_exists(db, name):
            return jsonify({"error": f":{name}: already exists"}), 409
        count = db.execute("SELECT COUNT(*) FROM custom_emojis").fetchone()[0]
        if count >= MAX_CUSTOM_EMOJIS:
            return jsonify({"error": "custom emoji limit reached"}), 409
        f.save(EMOJI_DIR / filename)
        try:
            db.execute(
                "INSERT INTO custom_emojis (name, filename, creator, created_ts)"
                " VALUES (?, ?, ?, ?)",
                (name, filename, user, time()),
            )
            db.commit()
        except sqlite3.IntegrityError:
            # Lost a race with another upload of the same name.
            _unlink_quietly(EMOJI_DIR / filename)
            return jsonify({"error": f":{name}: already exists"}), 409
    finally:
        db.close()

    return (
        jsonify({"name": name, "url": f"/emoji_files/{filename}", "creator": user}),
        201,
    )


@chat_bp.route("/emojis/<name>", methods=["DELETE"])
@auth.login_required
def delete_custom_emoji(name):
    """Delete a custom emoji. Only the user who uploaded it may do so.

    Route: ``DELETE /emojis/<name>``

    Reactions that used the emoji are removed too, and the affected messages
    have ``reactions_ts`` bumped so every viewer re-renders their chips.
    Messages that mention ``:name:`` in their text simply show the shortcode.

    :returns: ``"ok"``.
    :raises: ``403`` — the caller did not upload it.
    :raises: ``404`` — no such emoji.
    """
    user = session["user"]
    db = get_db()
    try:
        row = db.execute(
            "SELECT filename, creator FROM custom_emojis WHERE name = ?", (name,)
        ).fetchone()
        if not row:
            return _NOT_FOUND, 404
        # Anybody may tidy up after an account that is gone.
        if row["creator"] != user and row["creator"] in all_users():
            return "only the uploader can delete this emoji", 403
        key = f":{name}:"
        db.execute(
            "UPDATE messages SET reactions_ts = ? WHERE id IN "
            "(SELECT message_id FROM reactions WHERE emoji = ?)",
            (time(), key),
        )
        db.execute("DELETE FROM reactions WHERE emoji = ?", (key,))
        db.execute("DELETE FROM custom_emojis WHERE name = ?", (name,))
        db.commit()
    finally:
        db.close()
    _unlink_quietly(EMOJI_DIR / row["filename"])
    return "ok"


@chat_bp.route("/emoji_files/<filename>", methods=["GET"])
@auth.login_required
def custom_emoji_file(filename):
    """Serve a custom emoji image.

    Route: ``GET /emoji_files/<filename>``

    Filenames are random and never reused (a replaced emoji gets a new file),
    so the response may be cached for a long time.
    """
    return send_from_directory(EMOJI_DIR, filename, max_age=7 * 24 * 3600)


def _pins_for_channel(db, channel, user):
    """Return the pinned messages of *channel* that *user* may read.

    Most recently pinned first.  Somebody who joined a private channel late does
    not see pins on messages from before then, just as they do not see those
    messages in its history.

    Shared by the :func:`channel_pins` route and the :func:`pin` toggle (which
    answers with the resulting list so the caller need not re-fetch). Takes an
    open connection because the toggle already holds one mid-transaction.

    A soft-deleted message is excluded rather than merely hidden: its pin row is
    left in place so that :func:`delete_message` stays a single ``UPDATE``, and
    the join here is what makes the pin disappear from every viewer's list at
    the same moment the message does.
    """
    rows = db.execute(
        "SELECT m.id, m.channel, m.sender, m.content, m.filename, m.ts, "
        "p.pinned_by, p.pinned_ts "
        "FROM pins p JOIN messages m ON m.id = p.message_id "
        "WHERE p.channel = ? AND m.deleted = 0 AND m.ts >= ? "
        "ORDER BY p.pinned_ts DESC "
        "LIMIT ?",
        (channel, _history_start(channel, user) or 0, MAX_PINS_PER_CHANNEL),
    ).fetchall()
    return [
        {
            **_saved_message_preview(r),
            "pinned_by": r["pinned_by"],
            "pinned_ts": r["pinned_ts"],
        }
        for r in rows
    ]


def _saved_message_preview(r):
    """Shape a message row for the pin and bookmark lists.

    Both lists render one truncated line per message and jump to the real one
    for the rest, so ``content`` is cut to :data:`PIN_PREVIEW_CHARS`.
    """
    return {
        "id": r["id"],
        "channel": r["channel"],
        "sender": r["sender"],
        "content": (r["content"] or "")[:PIN_PREVIEW_CHARS],
        "filename": r["filename"],
        "ts": r["ts"],
    }


@chat_bp.route("/pins/<channel>", methods=["GET"])
@auth.login_required
def channel_pins(channel):
    """Return the messages pinned in a channel.

    Route: ``GET /pins/<channel>``

    Requires authentication and that the caller may read the channel.  Pins
    belong to the channel rather than to a user, so every member sees the same
    list, except that late joiners to a private channel do not see pins on
    messages from before they joined.  Also pushed on the SSE stream as the ``pins`` event, so the client
    only calls this directly for its first paint.

    Message ``content`` is truncated to :data:`PIN_PREVIEW_CHARS`; the panel
    renders one line of it and jumps to the real message for the rest.

    :param channel: The channel name or DM identifier.
    :type channel: str
    :returns: JSON array of ``{id, channel, sender, content, filename, ts,
        pinned_by, pinned_ts}`` objects, most recently pinned first.
    :rtype: flask.Response (application/json)

    :raises: ``403 forbidden`` — if the caller may not access *channel*.
    """
    user = session["user"]
    if not is_valid_channel(channel, user):
        return "forbidden", 403
    db = get_db()
    pins = _pins_for_channel(db, channel, user)
    db.close()
    return jsonify(pins)


@chat_bp.route("/pin/<int:msg_id>", methods=["POST"])
@auth.login_required
def pin(msg_id):
    """Pin or unpin a message in its channel.

    Route: ``POST /pin/<msg_id>``

    Requires authentication.  The pin is **toggled**, and it is channel-wide
    rather than personal: pinning surfaces the message for everyone in the
    channel, and any member may unpin — the same permission the channel already
    grants for adding members or renaming it.  Unlike edit and delete, this is
    deliberately *not* restricted to the message's author, since the point is to
    let a channel mark someone else's message as the one that matters.

    **Storage:** one row per pinned message in the ``pins`` table, keyed by the
    real message ``id``, so the toggle is a single atomic insert or delete with
    no read-modify-write race (see :func:`react`, which has the same shape).

    **Propagation:** the ``after_request`` signal hook wakes every held-open SSE
    stream, whose ``pins`` collector re-reads the channel's list — so no
    ``reactions_ts``-style bump on the message row is needed here.

    :param msg_id: The integer ``id`` of the message to pin or unpin.
    :type msg_id: int
    :returns: JSON array of the channel's pins after the toggle, in the same
        shape :func:`channel_pins` returns.
    :rtype: flask.Response (application/json)

    :raises: ``404 not found`` — if *msg_id* does not exist, is deleted, or the
        caller may not access its channel.
    :raises: ``409 too many pins`` — if the channel already holds
        :data:`MAX_PINS_PER_CHANNEL` pins.  Unpinning still works at the cap.
    """
    user = session["user"]

    db = get_db()
    row = _readable_message(db, msg_id, user)
    if not row:
        db.close()
        return _NOT_FOUND, 404
    channel = row["channel"]

    now = begin_write(db)
    existing = db.execute(
        "SELECT 1 FROM pins WHERE message_id = ?", (msg_id,)
    ).fetchone()

    if existing:
        db.execute("DELETE FROM pins WHERE message_id = ?", (msg_id,))
    else:
        # Count before inserting. Checked only on the pin path so that a channel
        # sitting at the cap can still be unpinned back down to size.
        count = db.execute(
            "SELECT COUNT(*) FROM pins p JOIN messages m ON m.id = p.message_id "
            "WHERE p.channel = ? AND m.deleted = 0",
            (channel,),
        ).fetchone()[0]
        if count >= MAX_PINS_PER_CHANNEL:
            db.close()
            return f"too many pins (max {MAX_PINS_PER_CHANNEL})", 409
        db.execute(
            "INSERT INTO pins (message_id, channel, pinned_by, pinned_ts)"
            " VALUES (?, ?, ?, ?)",
            (msg_id, channel, user, now),
        )

    pins = _pins_for_channel(db, channel, user)
    db.commit()
    db.close()

    return jsonify(pins)


def _bookmarks_for_user(db, user):
    """Return *user*'s bookmarked messages, most recently bookmarked first.

    Shared by the :func:`bookmarks` route and the :func:`bookmark` toggle.

    Scoped to the channels *user* can read **now**, through the same filter
    search and mentions use (:func:`_search_access`): a bookmark in a private
    channel they have since left drops out of the list rather than continuing to
    show its text. The row itself is kept, so it comes back if they rejoin. A
    soft-deleted message is excluded the same way :func:`_pins_for_channel`
    excludes it.
    """
    access_clause, access_params, history_starts = _search_access(user)
    rows = db.execute(
        "SELECT m.id, m.channel, m.sender, m.content, m.filename, m.ts, "
        "b.bookmarked_ts "
        "FROM bookmarks b JOIN messages m ON m.id = b.message_id "
        "WHERE b.user = ? AND m.deleted = 0 "
        f"AND {access_clause} "  # nosec B608 — access_clause is a constant template
        "ORDER BY b.bookmarked_ts DESC "
        "LIMIT ?",
        (user, *access_params, MAX_BOOKMARKS_PER_USER),
    ).fetchall()
    result = []
    for r in rows:
        # A late joiner to a private channel cannot read its backlog, so a
        # bookmark from before they (re)joined stays hidden too.
        hs = history_starts.get(r["channel"])
        if hs is not None and r["ts"] < hs:
            continue
        result.append(
            {**_saved_message_preview(r), "bookmarked_ts": r["bookmarked_ts"]}
        )
    return result


@chat_bp.route("/bookmarks", methods=["GET"])
@auth.login_required
def bookmarks():
    """Return the current user's bookmarked messages.

    Route: ``GET /bookmarks``

    Requires authentication.  Bookmarks are **private**: unlike pins, which
    belong to a channel and are shown to every member, a bookmark is only ever
    returned to the user who set it, and the list spans every channel they can
    read.  Also pushed on the SSE stream as the ``bookmarks`` event, so the
    client only calls this directly for its first paint.

    :returns: JSON array of ``{id, channel, sender, content, filename, ts,
        bookmarked_ts}`` objects, most recently bookmarked first.  ``content``
        is truncated to :data:`PIN_PREVIEW_CHARS`.
    :rtype: flask.Response (application/json)
    """
    user = session["user"]
    db = get_db()
    result = _bookmarks_for_user(db, user)
    db.close()
    return jsonify(result)


@chat_bp.route("/bookmark/<int:msg_id>", methods=["POST"])
@auth.login_required
def bookmark(msg_id):
    """Bookmark or un-bookmark a message for the current user only.

    Route: ``POST /bookmark/<msg_id>``

    Requires authentication.  The bookmark is **toggled**, and it is private:
    nobody else sees that it exists, including the message's author.  Any
    message the caller can read may be bookmarked.

    **Storage:** one row per ``(user, message)`` in the ``bookmarks`` table, so
    the toggle is a single atomic insert or delete (the same shape as
    :func:`pin`).

    :param msg_id: The integer ``id`` of the message.
    :type msg_id: int
    :returns: JSON array of the caller's bookmarks after the toggle, in the same
        shape :func:`bookmarks` returns.
    :rtype: flask.Response (application/json)

    :raises: ``404 not found`` — if *msg_id* does not exist, is deleted, or the
        caller may not access its channel.
    :raises: ``409 too many bookmarks`` — if the caller already holds
        :data:`MAX_BOOKMARKS_PER_USER`.  Removing one still works at the cap.
    """
    user = session["user"]

    db = get_db()
    if not _readable_message(db, msg_id, user):
        db.close()
        return _NOT_FOUND, 404

    now = begin_write(db)
    removed = db.execute(
        "DELETE FROM bookmarks WHERE user = ? AND message_id = ?", (user, msg_id)
    ).rowcount
    if not removed:
        # Counted only when adding, so a user at the cap can still remove one.
        count = db.execute(
            "SELECT COUNT(*) FROM bookmarks WHERE user = ?", (user,)
        ).fetchone()[0]
        if count >= MAX_BOOKMARKS_PER_USER:
            db.close()
            return f"too many bookmarks (max {MAX_BOOKMARKS_PER_USER})", 409
        db.execute(
            "INSERT INTO bookmarks (user, message_id, bookmarked_ts)"
            " VALUES (?, ?, ?)",
            (user, msg_id, now),
        )

    result = _bookmarks_for_user(db, user)
    db.commit()
    db.close()
    return jsonify(result)


def _reminders_for_user(db, user, now=None):
    """Return *user*'s pending reminders, soonest first.

    Scoped exactly like :func:`_bookmarks_for_user`: a reminder on a message the
    user can no longer read (a private channel they left, a deleted message)
    is left out, so it never goes off with text they should not see. Each entry
    carries ``due`` — whether its time has passed — which is what tells the
    client to raise the notification.
    """
    now = time() if now is None else now
    access_clause, access_params, history_starts = _search_access(user)
    rows = db.execute(
        "SELECT r.id AS reminder_id, r.remind_at, "
        "m.id, m.channel, m.sender, m.content, m.filename, m.ts "
        "FROM reminders r JOIN messages m ON m.id = r.message_id "
        "WHERE r.user = ? AND m.deleted = 0 "
        f"AND {access_clause} "  # nosec B608 — access_clause is a constant template
        "ORDER BY r.remind_at, r.id",
        (user, *access_params),
    ).fetchall()
    result = []
    for r in rows:
        hs = history_starts.get(r["channel"])
        if hs is not None and r["ts"] < hs:
            continue
        result.append(
            {
                **_saved_message_preview(r),
                "reminder_id": r["reminder_id"],
                "remind_at": r["remind_at"],
                "due": r["remind_at"] <= now,
            }
        )
    return result


@chat_bp.route("/reminders", methods=["GET"])
@auth.login_required
def reminders():
    """Return the current user's pending reminders.

    Route: ``GET /reminders``

    Reminders are **private**: only the user who set one is ever told about it.
    Also pushed on the SSE stream as the ``reminders`` event, re-checked every
    few seconds so a reminder is delivered soon after its time even though
    nothing is written then.

    :returns: JSON array of ``{id, channel, sender, content, filename, ts,
        reminder_id, remind_at, due}`` objects, soonest first. ``id`` is the
        message's id; ``due`` is true once ``remind_at`` has passed.
    :rtype: flask.Response (application/json)
    """
    user = session["user"]
    db = get_db()
    result = _reminders_for_user(db, user)
    db.close()
    return jsonify(result)


def future_time_error(when, max_days: int, what: str) -> Optional[str]:
    """Return why *when* is not an acceptable future time, or ``None`` if it is.

    :param when: A client-supplied Unix timestamp in seconds, of any type.
    :param max_days: How many days ahead it may be.
    :param what: What is being timed, for the message ("reminders").
    """
    if not isinstance(when, (int, float)) or isinstance(when, bool):
        return "the time must be a timestamp"
    now = time()
    if not math.isfinite(when) or when <= now:
        return "pick a time in the future"
    if when > now + max_days * 86400:
        return f"{what} can be set at most {max_days} days ahead"
    return None


@chat_bp.route("/reminders", methods=["POST"])
@auth.login_required
def set_reminder():
    """Set (or move) a reminder on a message for the current user only.

    Route: ``POST /reminders``

    JSON body: ``{"message_id": int, "remind_at": float}``, where ``remind_at``
    is a Unix timestamp in seconds, in the future and at most
    :data:`MAX_REMINDER_DAYS` days ahead. A message has at most one pending
    reminder per user, so setting one again replaces its time.

    :returns: The caller's pending reminders after the change, as
        :func:`reminders` returns them.
    :raises: ``400`` — missing or invalid ``message_id`` / ``remind_at``.
    :raises: ``404`` — the message does not exist, is deleted, or the caller may
        not read its channel.
    :raises: ``409`` — the caller already holds :data:`MAX_REMINDERS_PER_USER`
        reminders (moving an existing one still works).
    """
    user = session["user"]
    data = request.get_json(silent=True) or {}
    msg_id = data.get("message_id")
    remind_at = data.get("remind_at")
    if not isinstance(msg_id, int) or isinstance(msg_id, bool):
        return "message_id must be an integer", 400
    error = future_time_error(remind_at, MAX_REMINDER_DAYS, "reminders")
    if error:
        return error, 400
    now = time()

    db = get_db()
    try:
        if not _readable_message(db, msg_id, user):
            return _NOT_FOUND, 404
        moved = db.execute(
            "UPDATE reminders SET remind_at = ?, created_ts = ?"
            " WHERE user = ? AND message_id = ?",
            (remind_at, now, user, msg_id),
        ).rowcount
        if not moved:
            count = db.execute(
                "SELECT COUNT(*) FROM reminders r JOIN messages m"
                " ON m.id = r.message_id WHERE r.user = ? AND m.deleted = 0",
                (user,),
            ).fetchone()[0]
            if count >= MAX_REMINDERS_PER_USER:
                return f"too many reminders (max {MAX_REMINDERS_PER_USER})", 409
            db.execute(
                "INSERT INTO reminders (user, message_id, remind_at, created_ts)"
                " VALUES (?, ?, ?, ?)",
                (user, msg_id, remind_at, now),
            )
        db.commit()
        result = _reminders_for_user(db, user, now)
    finally:
        db.close()
    return jsonify(result)


@chat_bp.route("/reminders/<int:reminder_id>", methods=["DELETE"])
@auth.login_required
def cancel_reminder(reminder_id):
    """Cancel one of the current user's reminders.

    Route: ``DELETE /reminders/<reminder_id>``

    :returns: The caller's pending reminders after the change.
    :raises: ``404`` — no such reminder belongs to the caller.
    """
    user = session["user"]
    db = get_db()
    try:
        gone = db.execute(
            "DELETE FROM reminders WHERE id = ? AND user = ?", (reminder_id, user)
        ).rowcount
        if not gone:
            return _NOT_FOUND, 404
        db.commit()
        result = _reminders_for_user(db, user)
    finally:
        db.close()
    return jsonify(result)


@chat_bp.route("/reminders/<int:reminder_id>/fire", methods=["POST"])
@auth.login_required
def fire_reminder(reminder_id):
    """Claim a due reminder so exactly one of the user's tabs announces it.

    Route: ``POST /reminders/<reminder_id>/fire``

    Every open tab sees the reminder fall due on its own stream. Each asks to
    fire it; the reminder row is deleted atomically, so only the first request
    gets ``{"fired": true}`` and raises the notification, and the rest get
    ``{"fired": false}``. A reminder that is not yet due is left alone.

    :returns: ``{"fired": bool}``.
    """
    user = session["user"]
    db = get_db()
    try:
        fired = db.execute(
            "DELETE FROM reminders WHERE id = ? AND user = ? AND remind_at <= ?",
            (reminder_id, user, time()),
        ).rowcount
        db.commit()
    finally:
        db.close()
    return jsonify({"fired": bool(fired)})


@chat_bp.route("/last_read/<channel>", methods=["GET"])
@auth.login_required
def last_read(channel):
    """Return the current user's read watermark for a channel.

    Route: ``GET /last_read/<channel>``

    Requires authentication.  This is the same ``read_state.last_read_ts`` row
    that :func:`mark_read` advances, exposed on its own so the client can learn
    where the user left off *before* opening the channel moves the watermark
    forward.  That boundary is what the "New messages" divider is drawn at.

    :param channel: The channel name or DM identifier.
    :type channel: str
    :returns: JSON ``{"last_read_ts": <float>}``, or ``null`` for a channel the
        user has never opened.
    :rtype: flask.Response (application/json)
    """
    user = session["user"]
    if not is_valid_channel(channel, user):
        return "forbidden", 403

    db = get_db()
    row = db.execute(
        "SELECT last_read_ts FROM read_state WHERE user = ? AND channel = ?",
        (user, channel),
    ).fetchone()
    db.close()

    return jsonify({"last_read_ts": row["last_read_ts"] if row else None})


@chat_bp.route("/mark_read/<channel>", methods=["POST"])
@auth.login_required
def mark_read(channel):
    """Mark all messages in a channel as read for the current user.

    Route: ``POST /mark_read/<channel>``

    Requires authentication.  Called by the client whenever the user switches
    to a channel or scrolls to the bottom of the message list.

    **How it works:**

    The user's per-``(user, channel)`` read watermark
    (``read_state.last_read_ts``) is advanced to the timestamp of the newest
    message in the channel.  Unread counts and read receipts are both derived
    from this single row, so there is no per-message write.  The watermark only
    ever moves forward (see :func:`_advance_read`).

    **Read receipts:**

    Other clients read these watermarks via :func:`read_receipts` and derive
    the per-message ``✓`` checkmarks themselves: a user has read a message iff
    their watermark is ``>=`` that message's ``ts``.

    :param channel: The channel name or DM identifier.
    :type channel: str
    :returns: Empty body with HTTP 204 No Content.
    :rtype: flask.Response
    """
    user = session["user"]
    if not is_valid_channel(channel, user):
        return "forbidden", 403
    db = get_db()

    # Advance the read watermark to the newest message in the channel. Unread
    # counts and read receipts are both derived from this single per-(user,
    # channel) row, so there is no per-message write.
    row = db.execute(
        "SELECT MAX(ts) AS max_ts FROM messages WHERE channel = ?", (channel,)
    ).fetchone()
    if row and row["max_ts"] is not None:
        _advance_read(db, user, channel, row["max_ts"])
        db.commit()
    db.close()

    return "", 204


@chat_bp.route("/mark_unread/<int:msg_id>", methods=["POST"])
@auth.login_required
def mark_unread(msg_id):
    """Mark a message, and everything after it, unread for the current user.

    Route: ``POST /mark_unread/<int:msg_id>``

    The one deliberate exception to the read watermark only ever moving forward
    (see :func:`_advance_read`): it is set back to the newest message *before*
    this one, so this message and all later ones count as unread again — the
    "come back to this" marker other chat clients offer. Unread counts, the
    sidebar badge, the "New messages" divider and the user's read receipts all
    follow from that one row, exactly as for a message that arrived unseen.

    The client stops marking the channel read while the user stays in it (or
    opening it would undo this at once); leaving and returning reads it as usual.

    :param msg_id: The message to mark unread from.
    :returns: JSON ``{"channel": str, "last_read_ts": float}``.
    :raises: ``404`` — no such message, it was deleted, or the user cannot read
        it.
    """
    user = session["user"]
    db = get_db()
    try:
        row = _readable_message(db, msg_id, user)
        if not row:
            return _NOT_FOUND, 404
        prev = db.execute(
            "SELECT MAX(ts) FROM messages WHERE channel = ? AND ts < ?",
            (row["channel"], row["ts"]),
        ).fetchone()[0]
        # Nothing earlier: rewind to just before this message, not to 0, so a
        # late joiner's watermark never falls behind their history start.
        watermark = prev if prev is not None else row["ts"] - 1e-6
        db.execute(
            "INSERT INTO read_state (user, channel, last_read_ts) VALUES (?, ?, ?) "
            "ON CONFLICT(user, channel) DO UPDATE SET "
            "last_read_ts = excluded.last_read_ts",
            (user, row["channel"], watermark),
        )
        db.commit()
    finally:
        db.close()
    return jsonify({"channel": row["channel"], "last_read_ts": watermark})


@chat_bp.route("/read_receipts/<channel>", methods=["GET"])
@auth.login_required
def read_receipts(channel):
    """Return each member's read watermark for a channel.

    Route: ``GET /read_receipts/<channel>``

    Requires authentication.  Returns the ``read_state`` watermarks for the
    channel: one ``last_read_ts`` per user. A user has read a given message iff
    their watermark is ``>=`` that message's ``ts``, so the client derives the
    per-message ``✓`` receipts itself from the message timestamps it already
    holds.

    This keeps the 3-second poll's payload and work proportional to the number
    of members (O(users)) rather than the channel's full history
    (O(messages × users)), which is what returning a per-message map would cost.

    :param channel: The channel name or DM identifier.
    :type channel: str
    :returns: JSON object mapping each reader's username to their read watermark
        (epoch seconds), e.g. ``{"alice": 1716000001.4, "bob": 1716000000.1}``.
    :rtype: flask.Response (application/json)
    """
    user = session["user"]
    if not is_valid_channel(channel, user):
        return "forbidden", 403
    db = get_db()
    states = db.execute(
        "SELECT user, last_read_ts FROM read_state WHERE channel = ?", (channel,)
    ).fetchall()
    db.close()
    return jsonify({s["user"]: s["last_read_ts"] for s in states})


@chat_bp.route("/users", methods=["GET"])
@auth.login_required
def users():
    """Return a list of all registered users except the current user.

    Route: ``GET /users``

    Requires authentication.  Used by the client to populate the "New DM"
    autocomplete modal — the list shows all other accounts the user can
    start a conversation with.

    :returns: JSON array of username strings, excluding the currently
        logged-in user.
    :rtype: flask.Response (application/json)
    """
    me = session["user"]
    return jsonify([u for u in all_users() if u != me])


@chat_bp.route("/channel_members/<channel>", methods=["GET"])
@auth.login_required
def channel_members(channel):
    """Return the mentionable members of a channel (excluding the caller).

    Route: ``GET /channel_members/<channel>``

    Requires authentication and that the caller is permitted to access the
    channel.  Used by the client to populate the ``@``-mention autocomplete
    dropdown: for public channels this is every other registered user, for
    private channels the other members, and for DMs the other participants.

    :param channel: The channel name, DM identifier, or ``"private:<id>"``.
    :type channel: str
    :returns: JSON array of usernames the caller may mention, excluding
        themselves.
    :rtype: flask.Response (application/json)

    :raises: ``403 forbidden`` — if the caller may not access the channel.
    """
    user = session["user"]
    if not is_valid_channel(channel, user):
        return "forbidden", 403
    return jsonify([m for m in channel_users(channel) if m != user])


@chat_bp.route("/link_preview", methods=["GET"])
@auth.login_required
def link_preview():
    """Fetch a link preview card for a URL.

    Route: ``GET /link_preview?url=<url>``

    Requires authentication.  Delegates to
    :func:`minimost.preview.fetch_preview`, which supports Bitbucket Cloud
    and Server files and pull requests, and generic OpenGraph previews.

    An empty JSON object ``{}`` is returned if:

    * The ``url`` query parameter is missing or blank.
    * The URL is a private/internal IP address (SSRF protection).
    * The URL scheme is not ``http`` or ``https``.
    * The request fails or times out.
    * No usable preview data can be extracted.

    Query parameters:
        **url** (str): The fully-qualified URL to preview.

    :returns: A JSON object describing the preview.  Shape depends on the
        preview type:

        * **Code preview** (Bitbucket): ``{"type": "code", "filename": ...,
          "filepath": ..., "language": ..., "first_line_num": ...,
          "highlight_start": ..., "highlight_end": ..., "code": ...,
          "total_lines": ..., "url": ...}``
        * **Pull request** (Bitbucket): ``{"type": "pr", "title": ...,
          "state": ..., "repo": ..., "number": ..., ...}`` — see
          :func:`minimost.preview._pr_result`.
        * **OpenGraph preview**: ``{"type": "og", "title": ...,
          "description": ..., "image": ..., "domain": ..., "url": ...}``
        * **No preview**: ``{}``
    :rtype: flask.Response (application/json)
    """
    url = request.args.get("url", "").strip()
    if not url:
        return jsonify({})
    result = preview_mod.fetch_preview(url)
    if result.get("image"):
        # A copy: the original is shared through the preview cache.
        token = _preview_image_token(result["image"])
        result = dict(result, image=url_for("chat.preview_image", token=token))
    return jsonify(result)


def _preview_image_token(url):
    """Return *url* encoded for a path, after a signature showing it is ours."""
    encoded = base64.urlsafe_b64encode(url.encode())
    # The prefix keeps these apart from anything else signed with the same key.
    signature = hmac.new(
        current_app.secret_key.encode(), b"preview-image:" + encoded, hashlib.sha256
    )
    return signature.hexdigest() + "." + encoded.decode()


def _preview_image_url(token):
    """Return the URL in *token*, or ``None`` if this server did not sign it."""
    try:
        url = base64.urlsafe_b64decode(token.partition(".")[2].encode()).decode()
    except ValueError:
        return None
    genuine = _preview_image_token(url).encode()
    return url if hmac.compare_digest(genuine, token.encode()) else None


@chat_bp.route("/preview_image/<token>", methods=["GET"])
@auth.login_required
def preview_image(token):
    """Serve the picture of a link preview card from this server.

    Route: ``GET /preview_image/<token>``

    Requires authentication. *token* is the image's URL signed by
    :func:`link_preview`, so this only fetches pictures MiniMost itself found
    in a preview and cannot be used to fetch arbitrary addresses. See
    :func:`minimost.preview.fetch_image` for the limits on what is fetched.

    :returns: The image, or ``404`` if the token is not genuine or the image
        could not be fetched.
    :rtype: flask.Response
    """
    url = _preview_image_url(token)
    image = preview_mod.fetch_image(url) if url else None
    if image is None:
        return "not found", 404
    data, mimetype = image
    response = Response(data, mimetype=mimetype)
    response.headers["Cache-Control"] = "private, max-age=86400"
    return response


@chat_bp.route("/private_channels/create", methods=["POST"])
@auth.login_required
@ratelimit.rate_limit("create_channel", by="user")
def create_private_channel():
    """Create a new private channel.

    Route: ``POST /private_channels/create``

    JSON body: ``{"name": str, "members": [str]}``.  The creator is always
    included as a member regardless of the list provided.

    :returns: JSON ``{"id": int, "channel": str, "name": str}`` on success.
    :rtype: flask.Response (application/json)
    """
    user = session["user"]
    data = request.get_json(silent=True) or {}
    name = common.clean_name(data.get("name"))

    if not name:
        return "name required", 400

    if len(name) > MAX_CHANNEL_NAME_LEN:
        return f"channel name must be {MAX_CHANNEL_NAME_LEN} characters or fewer", 400

    # Only admit usernames that correspond to real accounts, and store them in
    # the account's own casing. Membership is checked with an exact match
    # (is_valid_channel), so keeping the submitted casing would enrol a "member"
    # who can never open the channel: "ALICE" is admitted as real because the
    # lookup is case-insensitive, then never matches the account "alice".
    members = existing_users(data.get("members") or [])

    if user not in members:
        members.append(user)

    now = time()
    pdb = _get_private_db()
    cur = pdb.execute(
        "INSERT INTO private_channels (name, created_by, created_ts) VALUES (?, ?, ?)",
        (name, user, now),
    )
    channel_id = cur.lastrowid
    pdb.executemany(
        "INSERT INTO private_channel_members (channel_id, username, joined_ts, history_start_ts) VALUES (?, ?, ?, NULL)",
        [(channel_id, m, now) for m in members],
    )
    pdb.commit()
    pdb.close()

    return jsonify(
        {
            "id": channel_id,
            "channel": f"{PRIVATE_CHANNEL_PREFIX}{channel_id}",
            "name": name,
        }
    )


@chat_bp.route("/private_channels", methods=["GET"])
@auth.login_required
def list_private_channels():
    """List private channels the current user is a member of.

    Route: ``GET /private_channels``

    :returns: JSON array of ``{"id", "channel", "name", "unread"}`` objects.
    :rtype: flask.Response (application/json)
    """
    user = session["user"]

    pdb = _get_private_db()
    rows = pdb.execute(
        """
        SELECT pc.id, pc.name, pcm.history_start_ts
        FROM private_channels pc
        JOIN private_channel_members pcm ON pc.id = pcm.channel_id
        WHERE pcm.username = ?
        ORDER BY pc.id
        """,
        (user,),
    ).fetchall()

    if not rows:
        pdb.close()
        return jsonify([])

    channel_ids = [row["id"] for row in rows]

    # Fetch every channel's membership in a single query (ordered by channel and
    # insertion rowid to preserve per-channel member order) instead of one
    # round-trip per channel.
    placeholders = ",".join("?" * len(channel_ids))
    member_rows = pdb.execute(
        f"SELECT channel_id, username FROM private_channel_members "  # nosec B608
        f"WHERE channel_id IN ({placeholders}) ORDER BY channel_id, rowid",
        channel_ids,
    ).fetchall()
    pdb.close()
    members_by_channel: dict = {}
    for m in member_rows:
        members_by_channel.setdefault(m["channel_id"], []).append(m["username"])

    # Counted from when the user joined: what came before is not theirs to read,
    # so it must not show up as unread either.
    db = get_db()
    unread_by_channel = {}
    for row in rows:
        name = f"{PRIVATE_CHANNEL_PREFIX}{row['id']}"
        unread_by_channel[name] = db.execute(
            "SELECT COUNT(*) FROM messages "
            "WHERE channel = ? AND ts >= ? "
            "  AND ts > COALESCE("
            "        (SELECT last_read_ts FROM read_state"
            "          WHERE user = ? AND channel = ?), 0) "
            "  AND sender != ? AND deleted = 0 AND content_type IS NOT 'notice'",
            (name, row["history_start_ts"] or 0, user, name, user),
        ).fetchone()[0]
        # Being added is quiet for everybody else, but not for who was added.
        if not unread_by_channel[name] and row["history_start_ts"]:
            opened = db.execute(
                "SELECT 1 FROM read_state WHERE user = ? AND channel = ?"
                " AND last_read_ts >= ?",
                (user, name, row["history_start_ts"]),
            ).fetchone()
            unread_by_channel[name] = 0 if opened else 1
    db.close()

    result = [
        {
            "id": row["id"],
            "channel": f"{PRIVATE_CHANNEL_PREFIX}{row['id']}",
            "name": row["name"],
            "unread": unread_by_channel.get(f"{PRIVATE_CHANNEL_PREFIX}{row['id']}", 0),
            "members": members_by_channel.get(row["id"], []),
        }
        for row in rows
    ]

    return jsonify(result)


@chat_bp.route("/private_channels/<int:channel_id>/rename", methods=["POST"])
@auth.login_required
def rename_private_channel(channel_id):
    """Rename a private channel. Any member may rename.

    Route: ``POST /private_channels/<channel_id>/rename``

    JSON body: ``{"name": str}``.

    :returns: ``"ok"`` on success.
    :rtype: flask.Response
    """
    user = session["user"]
    if user not in get_private_channel_members(channel_id):
        return "forbidden", 403

    data = request.get_json(silent=True) or {}
    name = common.clean_name(data.get("name"))
    if not name:
        return "name required", 400

    if len(name) > MAX_CHANNEL_NAME_LEN:
        return f"channel name must be {MAX_CHANNEL_NAME_LEN} characters or fewer", 400

    pdb = _get_private_db()
    pdb.execute("UPDATE private_channels SET name = ? WHERE id = ?", (name, channel_id))
    pdb.commit()
    pdb.close()

    ch = f"{PRIVATE_CHANNEL_PREFIX}{channel_id}"
    sys_content = f'{user} has renamed the channel to "{name}"'
    post_notice(ch, sys_content)

    return "ok"


@chat_bp.route("/private_channels/<int:channel_id>/add_member", methods=["POST"])
@auth.login_required
def add_private_channel_member(channel_id):
    """Add a user to a private channel. Any existing member may add.

    Route: ``POST /private_channels/<channel_id>/add_member``

    JSON body: ``{"username": str}``.  The new member starts fresh — no
    prior message history is shared.  A system message is inserted into
    every member's database announcing the addition.

    :returns: ``"ok"`` on success.
    :rtype: flask.Response
    """
    user = session["user"]
    members = get_private_channel_members(channel_id)
    if user not in members:
        return "forbidden", 403

    data = request.get_json(silent=True) or {}
    username = (data.get("username") or "").strip()

    if not username:
        return "username required", 400
    # Resolve to the account's own casing before storing: membership is matched
    # exactly, so enrolling "Alice" for the account "alice" would add a member
    # who can never open the channel (see _canonical_username).
    username = _canonical_username(username)
    if not username:
        return "user not found", 404
    if username in members:
        return "already a member", 409

    now = time()
    ch = f"{PRIVATE_CHANNEL_PREFIX}{channel_id}"

    pdb = _get_private_db()
    pdb.execute(
        "INSERT OR IGNORE INTO private_channel_members (channel_id, username, joined_ts, history_start_ts) VALUES (?, ?, ?, ?)",
        (channel_id, username, now, now),
    )
    pdb.commit()
    pdb.close()

    sys_content = f"{user} added {username} to this channel"
    post_notice(ch, sys_content)

    return "ok"


@chat_bp.route("/private_channels/<int:channel_id>/leave", methods=["POST"])
@auth.login_required
def leave_private_channel(channel_id):
    """Remove the current user from a private channel.

    Route: ``POST /private_channels/<channel_id>/leave``

    A system message announcing the departure is inserted into every
    remaining member's database.

    :returns: ``"ok"`` on success.
    :rtype: flask.Response
    """
    user = session["user"]
    members = get_private_channel_members(channel_id)
    if user not in members:
        return "forbidden", 403

    pdb = _get_private_db()
    pdb.execute(
        "DELETE FROM private_channel_members WHERE channel_id = ? AND username = ?",
        (channel_id, user),
    )
    pdb.commit()
    pdb.close()

    leave_channel_calls(f"{PRIVATE_CHANNEL_PREFIX}{channel_id}", user)

    # Nothing the user had scheduled for this channel may be sent any more.
    discard_scheduled(user, channel=f"{PRIVATE_CHANNEL_PREFIX}{channel_id}")

    remaining = [m for m in members if m != user]
    if remaining:
        ch = f"{PRIVATE_CHANNEL_PREFIX}{channel_id}"
        sys_content = f"{user} has left the channel"
        post_notice(ch, sys_content)

    return "ok"


@chat_bp.route("/private_channels/<int:channel_id>/members", methods=["GET"])
@auth.login_required
def private_channel_members_route(channel_id):
    """List members of a private channel.

    Route: ``GET /private_channels/<channel_id>/members``

    :returns: JSON array of ``{"username": str}`` objects.
    :rtype: flask.Response (application/json)
    """
    user = session["user"]
    members = get_private_channel_members(channel_id)
    if user not in members:
        return "forbidden", 403
    return jsonify([{"username": m} for m in members])


_DEFAULT_NOTIFICATION_SOUNDS = [{"id": "marimba", "name": "Marimba"}]
NOTIFICATION_SOUND_INDEX = (
    Path(__file__).resolve().parent / "static" / "notifications" / "sounds.json"
)


def _load_notification_sounds(path: Path = NOTIFICATION_SOUND_INDEX) -> List[dict]:
    """Read the notification-sound index that ``tools/gen_sounds.py`` writes.

    Falls back to the default sound alone if the index is missing or
    malformed, so a broken install loses the choice, not the alert.  Entries
    whose id is not a plain file stem are dropped: the id becomes part of a
    static URL on the client.
    """
    try:
        entries = json.loads(path.read_text(encoding="utf-8"))
        sounds = [
            {"id": str(e["id"]), "name": str(e["name"])}
            for e in entries
            if re.fullmatch(r"[a-z0-9_]+", str(e["id"]))
        ]
    except (OSError, ValueError, TypeError, KeyError):
        return list(_DEFAULT_NOTIFICATION_SOUNDS)
    return sounds or list(_DEFAULT_NOTIFICATION_SOUNDS)


NOTIFICATION_SOUNDS = _load_notification_sounds()


# The one answer to a message link that cannot be opened, whatever the reason.
_ERR_MESSAGE_LINK = "That message was deleted, or you don't have access to it."


def auto_links() -> List[dict]:
    """Return the usable entries of the ``auto_links`` setting.

    Each turns text matching a pattern into a link, such as ``TICKET-1423`` into
    the ticket's page.  The browser does the matching, so ``pattern`` is a
    JavaScript regular expression; ``url`` holds ``$0`` for the matched text.

    :returns: ``{"pattern", "url"}`` dicts.  Entries of any other shape, or whose
        address is not ``http`` or ``https``, are left out.
    """
    entries = ratelimit._load_settings().get("auto_links")
    if not isinstance(entries, list):
        return []
    return [
        {"pattern": e["pattern"], "url": e["url"]}
        for e in entries
        if isinstance(e, dict)
        and isinstance(e.get("pattern"), str)
        and e["pattern"]
        and isinstance(e.get("url"), str)
        and re.match(r"https?://[^/\s$]", e["url"])
    ]


def render_app(meeting=None, message=None):
    """Render ``chat.html``, the single-page app, for the current user.

    :param meeting: The ``token`` and ``title`` of a meeting to open the page
        with a prompt to join, from ``GET /meet/<token>``.
    :type meeting: dict or None
    :param message: What to open the page on, from ``GET /m/<id>``: a message's
        location (:func:`_message_location`), or ``{"error": text}``.
    :type message: dict or None
    :returns: The rendered page.
    :rtype: str
    """
    from .meetings import meetings_enabled

    return render_template(
        "chat.html",
        notif_sounds=NOTIFICATION_SOUNDS,
        custom_emojis=custom_emoji_list(),
        preferences=load_preferences(session["user"]),
        meeting=meeting,
        message=message,
        public_channels=CHANNELS,
        auto_links=auto_links(),
        meetings_enabled=meetings_enabled(),
    )


@chat_bp.route("/", methods=["GET"])
@auth.login_required
def index():
    """Serve the main chat single-page application.

    Route: ``GET /``

    Requires authentication (redirects to ``/login`` otherwise).  Renders
    the ``chat.html`` Jinja2 template, which contains the full client-side
    chat interface.  All subsequent data is loaded by the JavaScript
    polling loop via the JSON API endpoints in this module.

    :returns: A rendered HTML response.
    :rtype: flask.Response (text/html)
    """
    return render_app()
