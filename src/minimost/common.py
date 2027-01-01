"""
minimost.common
===============

Shared path helpers and per-user database initialisation.

This module provides two things:

* **Path resolution** — a single :data:`DB_DIR` constant and
  :func:`user_db_path` so every other module refers to the same on-disk
  location without duplicating the path logic.

* **Schema bootstrap** — :func:`init_user_db` creates (or opens) a user's
  SQLite database and ensures the ``messages`` table exists with the full
  column set.

Module-level attributes
-----------------------
DB_DIR : pathlib.Path
    Absolute path to the ``users/`` directory that stores all per-user
    SQLite database files.  The directory is created lazily by
    :func:`init_user_db` the first time it is called.
"""

from pathlib import Path
from typing import Optional
import re
import sqlite3
import unicodedata
import weakref

from flask import g, has_app_context
from werkzeug.utils import secure_filename

from .paths import data_dir

DB_DIR = data_dir() / "users"


def send_attachment(send_func, *args, name, **kwargs):
    """Serve a download with the right filename kwarg for the installed Flask.

    Flask >= 2.0 spells it ``download_name``; older Flask (e.g. the 0.12 shipped
    in RHEL/EPEL 8's AppStream) spells it ``attachment_filename``. Trying the
    modern keyword first and falling back keeps MiniMost working on both without
    a version probe — ``flask.__version__`` is unreliable (deprecated in 2.2,
    removed in 3.0). *send_func* is :func:`flask.send_file` or
    :func:`flask.send_from_directory`; *name* is the download filename.
    """
    try:
        return send_func(*args, download_name=name, **kwargs)
    except TypeError:
        return send_func(*args, attachment_filename=name, **kwargs)


def clean_name(value) -> str:
    """Return *value* as a name people can read, or ``""`` if it is not one.

    Takes out control and formatting characters, which can turn the text around
    or hide in it, and refuses what would show as nothing at all. The two
    joiners stay: emoji and several scripts are written with them.
    """
    if not isinstance(value, str):
        return ""
    joiners = "\u200c\u200d"
    text = "".join(
        " " if c.isspace() else c
        for c in value
        if c.isspace() or c in joiners or unicodedata.category(c)[0] != "C"
    )
    # Letters and symbols that are drawn as empty space.
    blank = "\u2800\u3164\u115f\u1160\uffa0"
    if not any(unicodedata.category(c)[0] in "LNPS" and c not in blank for c in text):
        return ""
    return " ".join(text.split())


def safe_filename(name: str) -> str:
    """Return *name* with only letters, digits, marks and ``. _ -`` in it.

    Like Werkzeug's ``secure_filename``, but in any alphabet: that one drops
    everything that is not ASCII, and with it most of a Russian or Chinese name.
    """
    name = unicodedata.normalize("NFC", name.replace("\\", "/").split("/")[-1])
    kept = "".join(
        c if c in "._-" or unicodedata.category(c)[0] in "LMN" else "_" for c in name
    )
    return re.sub("_+", "_", kept).strip("._")


def user_db_path(username: str) -> Path:
    """Return the absolute filesystem path for a user's SQLite database.

    The path follows the pattern ``<project_root>/users/<username>.db``.
    This function does **not** create the file or its parent directory — use
    :func:`init_user_db` for that.

    :param username: The account username.  Must be a valid filename component
        (alphanumeric, hyphens, and underscores).
    :type username: str
    :returns: Absolute path to the user's ``.db`` file.
    :rtype: pathlib.Path

    Example::

        path = user_db_path("alice")
        # e.g. PosixPath('/srv/minimost/users/alice.db')
    """
    # Defence in depth: usernames are validated at signup, but sanitise the
    # value here too so an untrusted name can never escape DB_DIR via path
    # traversal.  secure_filename is a no-op for valid usernames
    # ([A-Za-z0-9_-]) and strips any separators or ".." from a crafted one.
    return DB_DIR / f"{secure_filename(username)}.db"


# Length of the substrings indexed by the FTS5 trigram tokenizer. Search queries
# shorter than this can't use the index, so chat.search_messages falls back to a
# plain LIKE scan for them (rare, and cheap on the small result a 1–2 char query
# would over-match anyway).
SEARCH_MIN_TOKEN = 3


def _ensure_search_index(cur) -> None:
    """Create the trigram full-text index over ``messages.content``.

    Message search is a case-insensitive substring match. A plain
    ``content LIKE '%q%'`` cannot use an index (leading wildcard) and so scans
    the whole ``messages`` table on every keystroke — cost grows linearly with
    history. An FTS5 virtual table with the **trigram** tokenizer indexes every
    3-character substring, so the identical substring query is answered from the
    index in well under a millisecond no matter how large the history grows.

    The table is *external-content* (``content='messages'``): it stores only the
    trigram postings, not a second copy of the message text, and is kept in sync
    with ``messages`` by the three triggers created here. ``tokenize='trigram'``
    needs SQLite ≥ 3.34 (2020), which ships with every supported CPython.

    Idempotent — safe to call from every :func:`init_user_db`. The first time it
    runs on a database that already holds messages, it indexes the existing rows
    with a one-off ``'rebuild'``.
    """
    # Exact-name lookup (the FTS5 shadow tables are messages_fts_data, _idx, …).
    already_indexed = cur.execute(
        "SELECT 1 FROM sqlite_master WHERE name = 'messages_fts'"
    ).fetchone()

    # columnsize=0 drops the per-row token-count store that only powers bm25
    # relevance ranking; results are ordered by rowid and re-ranked client-side,
    # so it is unused weight. Trims the index with no behaviour change.
    cur.execute(
        "CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts "
        "USING fts5(content, content='messages', content_rowid='id', "
        "tokenize='trigram', columnsize=0)"
    )

    # Mirror every content change into the index. The UPDATE trigger fires on the
    # content column alone — it is always in the SET clause of an edit, while a
    # soft-delete touches `deleted`, not `content` (deleted rows are excluded at
    # query time instead). The external-content 'delete' command needs the old
    # text to know which trigrams to remove, hence old.content in the args.
    cur.executescript("""
        CREATE TRIGGER IF NOT EXISTS messages_fts_ai
        AFTER INSERT ON messages BEGIN
            INSERT INTO messages_fts(rowid, content)
            VALUES (new.id, new.content);
        END;
        CREATE TRIGGER IF NOT EXISTS messages_fts_ad
        AFTER DELETE ON messages BEGIN
            INSERT INTO messages_fts(messages_fts, rowid, content)
            VALUES ('delete', old.id, old.content);
        END;
        CREATE TRIGGER IF NOT EXISTS messages_fts_au
        AFTER UPDATE OF content ON messages BEGIN
            INSERT INTO messages_fts(messages_fts, rowid, content)
            VALUES ('delete', old.id, old.content);
            INSERT INTO messages_fts(rowid, content)
            VALUES (new.id, new.content);
        END;
        """)

    if not already_indexed:
        # Brand-new index on a possibly-populated table: index existing rows once.
        cur.execute("INSERT INTO messages_fts(messages_fts) VALUES ('rebuild')")


class _Connection(sqlite3.Connection):
    """A connection that can be weakly referenced, which the built-in cannot."""


def connect(path, **kwargs) -> sqlite3.Connection:
    """Open a SQLite connection that cannot outlive the request opening it.

    The caller should still close it. If an exception gets in the way,
    :func:`close_connections` does so when the request ends. Without that, a
    connection that failed halfway through a write kept its lock until Python
    happened to collect it, and nobody could write to that database meanwhile.

    :param path: The database file.
    :param kwargs: Passed on to :func:`sqlite3.connect`.
    """
    db = sqlite3.connect(str(path), factory=_Connection, **kwargs)
    if has_app_context():
        # Weak, so a live-update stream, which is one request lasting minutes,
        # does not collect every connection it has ever opened.
        g.setdefault("open_connections", weakref.WeakSet()).add(db)
    return db


def close_connections(_error=None) -> None:
    """Close what :func:`connect` opened in this request, undoing open writes."""
    for db in list(g.get("open_connections", ())):
        try:
            db.close()
        except sqlite3.ProgrammingError:
            # Opened by another thread, which is the only one that may close it.
            pass


def shared_db_path() -> Path:
    """Return the absolute path of the single shared message database.

    MiniMost stores every message exactly once in a single shared database
    (``users/messages.db``) rather than copying it into a per-user file. The
    path is resolved from the live :data:`DB_DIR` on each call so the test
    suite's monkeypatched directory is honoured.

    :returns: Absolute path to ``messages.db``.
    :rtype: pathlib.Path
    """
    return DB_DIR / "messages.db"


def init_user_db(_username: Optional[str] = None):
    """Backwards-compatible alias for :func:`init_messages_db`.

    Historically each account had its own database, initialised here. The data
    model is now a single shared database, so *_username* is ignored and this
    simply ensures the shared schema exists. Kept as a named entry point because
    the signup and account-recovery flows still call it per account.

    :param _username: Ignored. Retained for call-site compatibility.
    :returns: None
    """
    init_messages_db()


def init_messages_db():
    """Create the shared message database and ensure its schema is current.

    Idempotent — every table uses ``CREATE TABLE IF NOT EXISTS``, so repeated
    calls are safe and cheap. Creates:

    * ``messages`` — one canonical row per message (referenced everywhere by its
      auto-increment ``id``; there are no per-user copies, so edits/deletes/
      reactions act on a single row).
    * ``messages_fts`` — the trigram substring search index (see
      :func:`_ensure_search_index`).
    * ``reactions`` — one row per (message, emoji, reactor), keyed by the real
      ``message_id`` rather than a timestamp.
    * ``polls``, ``poll_options`` and ``poll_votes`` — the polls among the
      messages (see :mod:`minimost.polls`).
    * ``read_state`` — a per-(user, channel) **read watermark** (``last_read_ts``).
      Unread counts and read receipts are both derived from it, so read state
      costs O(users × channels) rows instead of O(messages × users).
    * ``dm_hidden`` — per-(user, channel) hidden-DM markers.
    * ``pins`` — one row per pinned message; a channel's pins are shared by
      every member rather than being a per-user bookmark list.
    * ``bookmarks`` — one row per ``(user, message)``; private to the user who
      saved it, and the per-user counterpart to ``pins``.
    * ``reminders`` — at most one pending reminder per ``(user, message)``;
      private to the user who set it, and deleted once it has gone off.
    * ``scheduled_messages`` — messages waiting for their time to be sent;
      deleted as they are sent (see :mod:`minimost.scheduled`).
    * ``custom_emojis`` — one row per workspace-wide uploaded emoji, keyed by
      its shortcode name.

    WAL keeps readers (the 500 ms pollers) from blocking the single writer;
    ``auto_vacuum = INCREMENTAL`` reclaims space from retention/edits without the
    long global lock that FULL would take on a shared file.

    :returns: None
    """
    DB_DIR.mkdir(exist_ok=True)
    db = sqlite3.connect(str(shared_db_path()))
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA auto_vacuum = INCREMENTAL")
    cur = db.cursor()

    cur.execute("""
    CREATE TABLE IF NOT EXISTS messages (
        id INTEGER PRIMARY KEY AUTOINCREMENT,

        channel TEXT NOT NULL,
        sender TEXT NOT NULL,

        content TEXT,
        content_type TEXT DEFAULT 'text',
        filename TEXT,

        ts REAL NOT NULL,
        edited INTEGER DEFAULT 0,
        edited_ts REAL,

        deleted INTEGER DEFAULT 0,
        deleted_ts REAL,

        reply_to_id INTEGER,

        reactions_ts REAL,
        mentions TEXT,
        metadata TEXT,

        client_msg_id TEXT,
        expires_ts REAL,

        scheduled_for REAL,

        FOREIGN KEY (reply_to_id) REFERENCES messages(id)
    )
    """)
    # Migration: ``scheduled_for`` (when a scheduled message was meant to be
    # sent; NULL on every other message) and ``client_msg_id`` (see its index
    # below) for databases that predate them.
    for column in ("scheduled_for REAL", "client_msg_id TEXT"):
        try:
            cur.execute("ALTER TABLE messages ADD COLUMN " + column)
        except sqlite3.OperationalError:
            pass
    # The hot path (channel poll + unread counts) filters by channel and ts.
    cur.execute(
        "CREATE INDEX IF NOT EXISTS idx_messages_channel_ts ON messages(channel, ts)"
    )
    # Attachments are authorised by looking up the channels a filename appears
    # in (chat._can_access_file), which runs for every image the browser loads
    # and every HEAD the "file deleted?" probe sends. Without this index that is
    # a full scan of `messages` per attachment. Partial, because the column is
    # NULL on every text message and only the non-NULL rows are ever queried.
    cur.execute(
        "CREATE INDEX IF NOT EXISTS idx_messages_filename ON messages(filename) "
        "WHERE filename IS NOT NULL"
    )

    # ``client_msg_id`` is chosen by the browser for each message it sends, and
    # repeated when it retries one after losing the connection. Unique, so a
    # retry of a message that did arrive cannot post it twice (chat.send).
    cur.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_messages_client_msg_id"
        " ON messages(sender, client_msg_id) WHERE client_msg_id IS NOT NULL"
    )

    cur.execute("""
    CREATE TABLE IF NOT EXISTS reactions (
        message_id INTEGER NOT NULL,
        emoji      TEXT NOT NULL,
        reactor    TEXT NOT NULL,
        PRIMARY KEY (message_id, emoji, reactor)
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS read_state (
        user         TEXT NOT NULL,
        channel      TEXT NOT NULL,
        last_read_ts REAL NOT NULL DEFAULT 0,
        PRIMARY KEY (user, channel)
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS dm_hidden (
        user      TEXT NOT NULL,
        channel   TEXT NOT NULL,
        hidden_ts REAL NOT NULL,
        PRIMARY KEY (user, channel)
    )
    """)

    # A pin belongs to the channel, not to the person who set it: everyone in
    # the channel sees the same list, and anyone in it may unpin. `message_id`
    # is therefore the primary key (a message is pinned once, not once per
    # user), which also makes the toggle a single atomic insert/delete with no
    # read-modify-write race — the same shape as `reactions`.
    #
    # `channel` is denormalised from the message row so the per-channel list
    # query is answered from the index below without joining `messages` just to
    # discover which pins are even candidates.
    cur.execute("""
    CREATE TABLE IF NOT EXISTS pins (
        message_id INTEGER PRIMARY KEY,
        channel    TEXT NOT NULL,
        pinned_by  TEXT NOT NULL,
        pinned_ts  REAL NOT NULL,
        FOREIGN KEY (message_id) REFERENCES messages(id)
    )
    """)
    # The only read pattern: "this channel's pins, most recently pinned first",
    # which the SSE collector re-runs for every open stream on every write.
    cur.execute(
        "CREATE INDEX IF NOT EXISTS idx_pins_channel_ts ON pins(channel, pinned_ts)"
    )

    # A bookmark is the private counterpart to a pin: it belongs to the user who
    # set it, nobody else ever sees it, and it spans every channel they can read.
    # Keyed on (user, message_id) so the toggle is again a single atomic
    # insert/delete, and so the primary key's own index answers "this user's
    # bookmarks" — the only read pattern — with no separate index. Most recent
    # first is a sort over at most MAX_BOOKMARKS_PER_USER rows.
    cur.execute("""
    CREATE TABLE IF NOT EXISTS bookmarks (
        user          TEXT NOT NULL,
        message_id    INTEGER NOT NULL,
        bookmarked_ts REAL NOT NULL,
        PRIMARY KEY (user, message_id),
        FOREIGN KEY (message_id) REFERENCES messages(id)
    )
    """)

    # "Remind me about this message later". Like a bookmark it is private to
    # the user who set it; unlike one it has a time, and the row is deleted
    # once the reminder has gone off (see chat.fire_reminder), so the table
    # only ever holds pending reminders. One per (user, message): setting a new
    # time replaces the old one. The primary key serves "this user's
    # reminders", the only read pattern.
    cur.execute("""
    CREATE TABLE IF NOT EXISTS reminders (
        id         INTEGER PRIMARY KEY AUTOINCREMENT,
        user       TEXT NOT NULL,
        message_id INTEGER NOT NULL,
        remind_at  REAL NOT NULL,
        created_ts REAL NOT NULL,
        UNIQUE (user, message_id),
        FOREIGN KEY (message_id) REFERENCES messages(id)
    )
    """)

    # Messages written now to be sent later (see minimost.scheduled). They are
    # kept out of `messages` until they are sent, so no query over messages has
    # to remember to hide them. `filenames` is a JSON list of uploads. `error`
    # is why the message could not be sent when its time came, NULL until then.
    cur.execute("""
    CREATE TABLE IF NOT EXISTS scheduled_messages (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        channel     TEXT NOT NULL,
        sender      TEXT NOT NULL,
        content     TEXT NOT NULL,
        filenames   TEXT,
        reply_to_id INTEGER,
        send_at     REAL NOT NULL,
        created_ts  REAL NOT NULL,
        error       TEXT
    )
    """)
    # The dispatcher asks "anything due?" every second.
    cur.execute(
        "CREATE INDEX IF NOT EXISTS idx_scheduled_send_at"
        " ON scheduled_messages(send_at)"
    )

    # Custom emoji are shared by the whole workspace: one row per shortcode,
    # pointing at an image file in the data dir's ``emojis/`` folder. The name
    # is the primary key because it is what messages (``:name:``) and reactions
    # refer to; ``creator`` decides who may delete it.
    cur.execute("""
    CREATE TABLE IF NOT EXISTS custom_emojis (
        name       TEXT PRIMARY KEY,
        filename   TEXT NOT NULL,
        creator    TEXT NOT NULL,
        created_ts REAL NOT NULL
    )
    """)

    # A poll is a message whose text is the question (see minimost.polls).
    # `closes_ts` is when it ends or ended, NULL for one with no end.
    cur.execute("""
    CREATE TABLE IF NOT EXISTS polls (
        message_id   INTEGER PRIMARY KEY,
        multiple     INTEGER NOT NULL DEFAULT 0,
        anonymous    INTEGER NOT NULL DEFAULT 0,
        open_options INTEGER NOT NULL DEFAULT 0,
        closes_ts    REAL,
        FOREIGN KEY (message_id) REFERENCES messages(id)
    )
    """)
    cur.execute("""
    CREATE TABLE IF NOT EXISTS poll_options (
        id         INTEGER PRIMARY KEY AUTOINCREMENT,
        message_id INTEGER NOT NULL,
        label      TEXT NOT NULL
    )
    """)
    cur.execute("""
    CREATE TABLE IF NOT EXISTS poll_votes (
        message_id INTEGER NOT NULL,
        option_id  INTEGER NOT NULL,
        voter      TEXT NOT NULL,
        PRIMARY KEY (message_id, option_id, voter)
    )
    """)
    cur.execute(
        "CREATE INDEX IF NOT EXISTS idx_poll_options_message"
        " ON poll_options(message_id)"
    )

    _ensure_search_index(cur)

    db.commit()
    db.close()
