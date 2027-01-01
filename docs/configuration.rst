Configuration
=============

MiniMost is designed to work out-of-the-box with zero configuration. All
settings have sensible defaults and only need to be changed to customize the
application for your environment.

settings.json
-------------

**Location:** ``settings.json`` in the data folder (see :ref:`data-folder`);
MiniMost prints its path at startup. The first time MiniMost runs it copies the
defaults shipped inside the package there, and upgrades never touch that copy.
In a git checkout the file is ``src/minimost/settings.json``, the one tracked in
git. The RPM's is ``/var/lib/minimost/settings.json``.

The main configuration file for MiniMost. It is a JSON object. All keys are
optional — missing keys fall back to built-in defaults.

Example (showing all available keys with their defaults)::

    {
        "channels": ["general", "software", "firmware", "systems", "off-topic"],
        "image_retention_days": 30,
        "file_retention_days": 30,
        "message_retention_days": 770,
        "max_message_db_size_mb": 1024,
        "max_upload_dir_size_mb": 2048,
        "voice_rooms": ["Lounge", "Pairing"],
        "auto_links": [],
        "max_upload_size_mb": 25,
        "max_avatar_size_mb": 5,
        "max_emoji_size_kb": 512,
        "stun_port": 3478,
        "meetings_enabled": true,
        "meeting_max_participants": 10,
        "max_login_attempts": 5,
        "lockout_duration_minutes": 15,
        "password_min_length": 15,
        "password_history_count": 5,
        "password_min_age_hours": 0,
        "password_max_age_days": 0,
        "session_idle_minutes": 20160,
        "rate_limit_enabled": true,
        "max_event_streams_per_user": 12,
        "rate_limits": {
            "login": [60, 60],
            "signup": [20, 3600],
            "password_reset": [30, 3600],
            "send": [240, 60],
            "avatar": [60, 3600],
            "emoji": [60, 3600],
            "create_channel": [60, 3600],
            "create_meeting": [60, 3600]
        }
    }

MiniMost limits how much disk it uses in two complementary ways. **Age-based**
retention (``*_retention_days``) deletes content once it gets old enough.
**Size-based** caps (``max_*_size_mb`` on the message database and the uploads
directory) delete the oldest content once a store grows past a limit. Both run
in the same background cleanup pass; whichever condition is hit first removes the
content. The two are independent, so you can cap by age, by size, or both.

``channels``
    List of public channel names visible to all users. Channels are displayed
    in the sidebar in the order listed. Changes take effect on the **next server
    restart**. If this key is absent or the file cannot be read, MiniMost falls
    back to a single ``"general"`` channel. Channel names should be short,
    lowercase, and contain no spaces.

``image_retention_days``
    How many days to keep image attachments in ``uploads/`` before the
    background cleanup thread removes them. A file counts as an image by its
    extension — ``.jpg``, ``.jpeg``, ``.png``, ``.gif`` (animated GIFs
    included) or ``.webp``, in any letter case. Defaults to ``30``. Changes take
    effect at the next scheduled cleanup run — no restart required. See
    :doc:`administration` for details.

``file_retention_days``
    How many days to keep non-image file attachments in ``uploads/`` before
    the background cleanup thread removes them. Defaults to ``30``. Kept
    separate from ``image_retention_days`` so administrators can apply
    different retention policies to images versus documents, archives, etc.
    Changes take effect at the next scheduled cleanup run — no restart required.

``message_retention_days``
    How many days to keep messages in the shared ``users/messages.db`` before
    they are permanently deleted. Unlike the soft-delete used when a user
    deletes a message, this removes the database rows entirely (along with their
    reactions and search-index entries) so the database does not grow without
    bound over time. Defaults to ``770`` (approximately two years). Changes take
    effect at the next scheduled cleanup run — no restart required.

    .. note::

       Messages deleted by this process are gone permanently — they cannot
       be recovered. Set this value to a period that comfortably covers how
       far back your users ever need to scroll.

``max_message_db_size_mb``
    Total **size cap**, in megabytes, for the shared message database
    ``users/messages.db``. When the database exceeds this size, the cleanup
    thread permanently deletes messages — along with their reactions and
    search-index entries — until it fits, then compacts the file so the space is
    returned to disk. Eviction is **fair**: the account currently consuming the
    most space has its oldest messages removed first, so one user flooding the
    channel cannot purge everyone else's history (when a single sender dominates,
    this is equivalent to deleting the oldest messages first). This complements
    ``message_retention_days``: age-based retention bounds *how old* messages
    get, while this bounds *how large* the database grows, regardless of age.
    Defaults to ``1024``. Set to ``0`` (or any non-positive value) to disable
    the size cap. Changes take effect at the next scheduled cleanup run — no
    restart required.

    .. note::

       Size is measured against the database's *live* data (free pages left by
       earlier deletes are excluded), so messages are never deleted merely
       because space has not yet been reclaimed. As with age-based retention,
       deletions are permanent.

``max_upload_dir_size_mb``
    Total **size cap**, in megabytes, for the ``uploads/`` attachment directory.
    When the combined size of all stored attachments exceeds this value, the
    cleanup thread deletes files until the directory fits. Eviction is **fair**:
    orphaned files (whose message was deleted) go first, then the uploader
    consuming the most space has their oldest files removed first, so one user
    flooding the directory cannot delete everyone else's attachments. This
    complements ``image_retention_days`` /
    ``file_retention_days``: age-based retention bounds *how old* attachments
    get, while this bounds the *total* footprint — useful when a burst of large
    uploads would otherwise fill the disk before aging out. Defaults to ``2048``.
    Set to ``0`` (or any non-positive value) to disable the size cap. Changes
    take effect at the next scheduled cleanup run — no restart required.

    .. note::

       This is distinct from ``max_upload_size_mb``, which limits a *single*
       upload. This key limits the *combined* size of everything in ``uploads/``.

``max_upload_size_mb``
    Maximum size in megabytes allowed for a single file attachment uploaded
    via the message input. Applies to all file types. Defaults to ``25``.
    The attachments of one message may not add up to more than this either.
    The server enforces this limit per file and returns ``413`` if it is
    exceeded; the browser also warns the user before attempting the upload.
    Changes require a **server restart** to take effect.

``max_avatar_size_mb``
    Maximum size in megabytes allowed for a profile avatar upload. The browser
    resizes the chosen image to 128×128 pixels before sending, so the upload
    is always small in practice — this limit guards against oversized source
    files being loaded into browser memory. Defaults to ``5``. Changes require
    a **server restart** to take effect.

``max_emoji_size_kb``
    Maximum size in kilobytes of a custom emoji image. Still images larger than
    128 pixels are scaled down in the browser before upload; animated GIF and
    WebP files are sent unchanged, so this is what bounds them. Defaults to
    ``512``. Changes require a **server restart** to take effect.

``stun_port``
    UDP port the bundled STUN server listens on, used by WebRTC calls and
    screen sharing so LAN peers can gather a server-reflexive ICE candidate.
    Must be an integer in the range ``1``–``65535``. Defaults to ``3478`` (the
    IANA-assigned STUN port). Avoid the OS ephemeral range
    (typically ``32768``–``60999`` on Linux) to prevent bind collisions.
    Changes require a **server restart** to take effect.

``meetings_enabled``
    Whether meeting links (:mod:`minimost.meetings`) can be created and used.
    Defaults to ``true``. ``false`` hides the **New meeting** button from pages
    loaded afterwards and makes every existing link answer ``404``; people
    already in a meeting stay in it. Read fresh on each request, so changes take
    effect without a restart.

``voice_rooms``
    Names of the voice rooms in the sidebar, in order, up to 40 characters each.
    Anyone with an account can see who is in a room and join it. An empty list
    removes the section, and private voice rooms with it; without the setting
    there is one room, ``Lounge``. A
    room holds as many people as a meeting (``meeting_max_participants``). Read
    fresh on each request, so changes take effect without a restart.

``auto_links``
    Text to turn into links, as a list of ``{"pattern", "url"}`` objects. Empty by
    default. ``pattern`` is a JavaScript regular expression that must match a
    whole word, and ``$0`` in ``url`` stands for the text it matched. For ticket
    numbers and Git commit hashes:

    .. code-block:: json

        "auto_links": [
            {
                "pattern": "TICKET-\\d+",
                "url": "https://tracker.example.com/browse/$0"
            },
            {
                "pattern": "(?=[0-9a-f]*[a-f])(?=[0-9a-f]*\\d)[0-9a-f]{7,40}",
                "url": "https://git.example.com/project/commit/$0"
            }
        ]

    The commit pattern asks for both a letter and a digit so that plain numbers
    and words are left alone. Entries whose ``url`` is not ``http`` or ``https``
    are ignored. Pages pick up a change when they are next loaded.

``meeting_max_participants``
    The most people who may be in one meeting at once. Must be an integer of at
    least ``2``; anything else falls back to the default of ``10``. Every
    participant holds a direct connection to every other one, and a shared
    screen is sent separately to each viewer at up to 6 Mbps, so sharing to nine
    people can need about 54 Mbps of upload. Raise it only on a network that can
    carry that. Read fresh on each request, so changes take effect without a
    restart.

``max_login_attempts``
    Number of **consecutive failed login attempts** allowed against an existing
    account before it is temporarily locked. Defaults to ``5``. Set to ``0`` (or
    any non-positive value) to **disable** account lockout entirely. The counter
    resets to zero on the next successful login. Read fresh on every login
    attempt, so changes take effect without a restart.

``lockout_duration_minutes``
    How long, in minutes, an account remains locked once
    ``max_login_attempts`` is reached. During the lockout window every login is
    rejected **without checking the password**, and the user is shown how many
    minutes remain. Defaults to ``15``. Read fresh on every login attempt, so
    changes take effect without a restart.

    .. note::

       Lockout is tracked **per account** (in the ``users.failed_attempts`` and
       ``users.lockout_until`` columns of ``auth.db``), not per IP address. A
       lockout message confirms that the account exists, which is a deliberate
       trade-off for clear user feedback; the rest of the login flow keeps
       invalid-username and invalid-password failures indistinguishable.

``password_min_length``
    Minimum number of characters a new password must have, on top of the
    complexity rules (one each of uppercase, lowercase, digit, and special
    character). Defaults to ``15`` (the DoD ASD STIG minimum). The value may be
    **raised** above the default but never lowered below it, so a
    misconfiguration cannot weaken the requirement. Read fresh on every
    signup/change/reset, so changes take effect without a restart.

``password_history_count``
    Number of previous passwords whose **reuse is prohibited**. When a user
    changes their password (or resets it), the new password is rejected if it
    matches any of this many most-recent generations, recorded as salted hashes
    in the ``password_history`` table. Defaults to ``5``. Set to ``0`` (or any
    non-positive value) to **disable** the reuse check. Read fresh on every
    change/reset, so changes take effect without a restart.

``password_min_age_hours``
    Minimum time, in hours, that must pass after a password is set before the
    same user may **change** it again. This stops a user cycling rapidly through
    changes to flush the reuse history. The admin-mediated reset flow
    (``minimost reset-password``) is exempt. Read fresh on every change, so
    changes take effect without a restart.

    The bundled ``settings.json`` ships ``0`` (**disabled**) for usability; the
    built-in fallback used when the key is absent or unreadable is ``24``. To
    meet **APSC-DV-001990**, set it to ``24``.

``password_max_age_days``
    Maximum age, in days, a password may reach before it must be replaced. Once
    a password is older than this, login is refused even when the password is
    correct, and the user is directed to the administrator reset flow; the
    ``users.password_set_ts`` column records when each password was set. Read
    fresh on every login, so changes take effect without a restart.

    The bundled ``settings.json`` ships ``0`` (**disabled**) for usability; the
    built-in fallback used when the key is absent or unreadable is ``60``. To
    meet **APSC-DV-002000**, set it to ``60``. Any value above these bounds (or
    ``0``) should be recorded as a documented risk acceptance, exactly as for
    ``session_idle_minutes``.

``session_idle_minutes``
    How long, in minutes, an authenticated session may sit **idle** before it is
    terminated and the user is redirected to the login page. The signed session
    cookie is bound to the same lifetime, and only genuine user interaction
    resets the timer (background pollers do not). Defaults to ``20160`` (two
    weeks). Set to ``0`` (or any non-positive value) to **disable** the idle
    logout entirely, so a session is never terminated for inactivity. Read fresh
    when the application starts, so a change requires a **server restart**.

    .. note::

       The two-week default is chosen for usability and is intentionally outside
       the DISA ASD STIG inactivity-timeout control (APSC-DV-000070, 15 minutes).
       For a deployment that must satisfy that control, set this to ``15``. If
       this file cannot be read the timeout falls back to the 15-minute baseline.

``audit_log_max_size_mb``
    Rotate the security audit log (``audit.log``) once it reaches this size, in
    megabytes. The active file is renamed to a timestamped archive and a fresh
    log is started. Defaults to ``10``. Set to ``0`` to disable size-based
    rotation. Read fresh when the application starts, so a change requires a
    **server restart**.

``audit_log_max_age_days``
    Rotate the audit log this many days after the previous rotation, regardless
    of size (age is tracked independently of write activity). Defaults to ``30``.
    Set to ``0`` to disable age-based rotation. With both size and age disabled
    the log is never rotated and will grow unbounded. Read fresh when the
    application starts, so a change requires a **server restart**.

``audit_log_backups``
    Number of rotated audit-log archives to retain; older archives are deleted on
    the next rotation. Defaults to ``12``. Set to ``0`` to keep **every** archive
    (which bounds individual file size but not total disk usage).

    .. note::

       Pruning deletes the oldest audit records. A deployment with audit-retention
       requirements (e.g. under the DISA ASD STIG) should off-load records to a
       central aggregator/SIEM before they age out; see the audit-logging section
       of :doc:`security`.

``rate_limit_enabled``
    Master switch for the in-process denial-of-service throttles — the per-route
    request rate limits and the per-user concurrent ``/events`` stream cap.
    Defaults to ``true``. Set to ``false`` to disable them entirely, e.g. when a
    reverse proxy already enforces stricter limits. Read fresh when the
    application starts, so a change requires a **server restart**. See the
    denial-of-service section of :doc:`security`.

``max_event_streams_per_user``
    Maximum number of live update streams (``GET /events``) a single user may
    hold open at once. Each open browser tab uses one stream and each holds a
    worker thread for its lifetime, so this caps how many threads one account can
    occupy. Defaults to ``12`` — comfortably more than the handful of tabs a real
    user keeps open. Beyond the cap, new streams receive ``429 Too Many
    Requests`` until an existing one closes. Read fresh on each connection, so
    changes take effect without a restart.

``rate_limits``
    Per-route request rate limits, as an object mapping an action name to a
    ``[max, window_seconds]`` pair: at most *max* requests are allowed within any
    trailing *window_seconds*, after which the route returns ``429 Too Many
    Requests`` with a ``Retry-After`` header. Only the named actions are
    configurable; any omitted action keeps its built-in default. The defaults are
    deliberately generous so normal use never trips them:

    - ``login`` — ``[60, 60]`` (60/min per client IP)
    - ``signup`` — ``[20, 3600]`` (20/hour per client IP)
    - ``password_reset`` — ``[30, 3600]`` (30/hour per client IP; also covers
      change-password)
    - ``send`` — ``[240, 60]`` (240/min per user — messages and attachments)
    - ``avatar`` — ``[60, 3600]`` (60/hour per user)
    - ``emoji`` — ``[60, 3600]`` (60/hour per user — custom emoji uploads)
    - ``create_channel`` — ``[60, 3600]`` (60/hour per user)
    - ``create_meeting`` — ``[60, 3600]`` (60/hour per user)

    Login, signup, and password-reset are keyed by client IP; send, avatar,
    emoji, create_channel, and create_meeting by the logged-in user. Read fresh on each request (cached by
    file mtime), so changes take effect without a restart.

    .. note::

       These counters are per worker process, so with several Gunicorn workers
       the effective ceiling is *limit × workers*. They stop pathological abuse
       cheaply; for a hard, cross-worker ceiling, also configure rate limiting at
       a reverse proxy (e.g. Nginx ``limit_req`` / ``limit_conn``).

.. warning::

   Removing a channel from ``settings.json`` does not delete its message
   history. The messages remain in the message database but the channel will
   no longer appear in the sidebar. If you re-add the channel name later,
   the history reappears.

secret.key
----------

**Location:** ``<project_root>/secret.key``

A 64-character hexadecimal string used as Flask's ``SECRET_KEY`` for signing
session cookies. MiniMost generates this file automatically on first startup
using :func:`secrets.token_hex`.

.. important::

   Keep this file secret and do not commit it to version control. If the
   secret key changes, all existing browser sessions are invalidated and
   users must log in again.

   Back it up alongside your databases when migrating to a new server.

auth.db
-------

**Location:** ``<project_root>/auth.db``

The shared SQLite database that stores user credentials. Created automatically
on first startup. Contains a single table:

.. code-block:: sql

    CREATE TABLE users (
        username TEXT PRIMARY KEY,
        password_hash TEXT NOT NULL
    );

- ``password_hash`` stores a Werkzeug PBKDF2 hash, never plaintext.
- To reset a forgotten password, update this column directly with a new hash.

**Generating a replacement hash:**

.. code-block:: python

    from werkzeug.security import generate_password_hash
    print(generate_password_hash("NewPassword123!"))

Then update the database::

    sqlite3 auth.db
    UPDATE users SET password_hash = '<output_from_above>' WHERE username = 'alice';
    .quit

presence.db
-----------

**Location:** ``<project_root>/presence.db``

The shared SQLite database for real-time state: presence status, typing
indicators, private-channel membership, and call state. Created automatically on
first startup. (Read receipts and reactions are **not** here — they live in the
shared message database; see ``users/`` below.)

This database can be safely deleted if it becomes corrupted — it will be
recreated on next startup. The only data lost is:

- Presence states (users will appear offline until they next reload).
- Typing indicators (transient — no user-visible impact).
- Private-channel membership (private channels would need to be recreated).
- Active call state (any in-progress calls are dropped).

users/ directory
----------------

**Location:** ``<project_root>/users/``

Contains the single shared message store, ``messages.db``: the ``messages``
table (full history), the trigram full-text search index, the ``reactions``
table, and the per-``(user, channel)`` read-state watermarks.

This file is the primary data store of MiniMost. Back it up regularly. Its size
is bounded by ``"message_retention_days"`` (age) and ``"max_message_db_size_mb"``
(total size) — see the ``settings.json`` keys above and :doc:`administration`.

uploads/ directory
------------------

**Location:** ``<project_root>/uploads/``

Stores all message file attachments. Two naming schemes are used:

- **Images** (``jpg``, ``jpeg``, ``png``, ``gif``, ``webp``) are stored as
  ``<uuid32hex><ext>`` (e.g. ``a3f1b2c4d5e6f7a8b9c0d1e2f3a4b5c6.jpg``).
- **All other files** are stored as ``<uuid32hex>_<original_filename>`` (e.g.
  ``a3f1b2c4d5e6f7a8b9c0d1e2f3a4b5c6_report.pdf``), preserving the original
  name while still preventing collisions and path-traversal attacks.

Files are automatically purged by a background thread that runs every 24 hours,
using both age-based retention and a directory-wide size cap from
``settings.json``:

- ``"image_retention_days"`` controls how long image files are kept (default: 30).
- ``"file_retention_days"`` controls how long non-image files are kept (default: 30).
- ``"max_upload_dir_size_mb"`` caps the total size of the directory; once
  exceeded, the oldest files are deleted until it fits (default: 2048, ``0``
  disables).

See :doc:`administration` for details on manual cleanup.

avatars/ directory
------------------

**Location:** ``<project_root>/avatars/``

Stores user profile avatar images. Each file is named ``<uuid32hex>.jpg`` and
is linked to a user via the ``avatar_file`` column in the ``user_settings``
table in ``auth.db``.

Avatars are uploaded at a maximum resolution of 128×128 pixels (the browser
crops and resizes the source image before sending). The maximum permitted source
file size is controlled by ``"max_avatar_size_mb"`` in ``settings.json``
(default: 5 MB).

When a user uploads a new avatar, the previous file is automatically deleted.
Avatar files are **not** subject to the automatic retention cleanup — they
persist until the user replaces or removes them, or the user account is deleted.

emojis/ directory
-----------------

**Location:** ``<project_root>/emojis/``

Stores custom emoji images, named ``<uuid32hex>.<png|gif|jpg|webp>`` and linked
to their shortcode by the ``custom_emojis`` table in the shared message
database. The file type is taken from the image's contents, never from the
uploaded filename, and only those four raster formats are accepted. A workspace
holds at most 500 custom emoji.

Custom emoji are **not** subject to the automatic retention cleanup — they
persist until the user who uploaded them deletes them.

gunicorn.conf.py
----------------

**Location:** ``<project_root>/gunicorn.conf.py`` (a thin shim) and
``minimost.gunicorn_conf`` (the packaged module shipped inside the wheel).

Configuration file for the Gunicorn WSGI server, used when running in
production. The top-level ``gunicorn.conf.py`` simply adds ``src/`` to the
import path and re-exports the packaged ``minimost.gunicorn_conf`` module, so
the two are interchangeable:

- **Installed package** (wheel or ``pip install -e .``)::

      gunicorn "minimost:create_app()" -c python:minimost.gunicorn_conf

- **Source checkout**::

      gunicorn "minimost:create_app()" --config gunicorn.conf.py

The defaults are:

.. list-table::
   :header-rows: 1
   :widths: 30 20 50

   * - Setting
     - Default
     - Description
   * - ``bind``
     - ``"0.0.0.0:6767"``
     - Address and port to listen on. Change to a Unix socket when using
       Nginx as a reverse proxy.
   * - ``worker_class``
     - ``"gthread"``
     - Threaded workers. **Required**: the ``GET /events`` SSE stream holds one
       connection open per browser tab, and each held stream occupies one thread
       for its lifetime. ``gthread`` ships inside Gunicorn (no extra dependency).
   * - ``workers``
     - ``max(2, cpu_count)``
     - Number of worker processes.
   * - ``threads``
     - ``100``
     - Threads per worker. Concurrent-tab capacity is ``workers × threads``;
       size it to your peak number of simultaneously-open tabs plus headroom for
       the short send/typing/presence requests.
   * - ``timeout``
     - ``120``
     - Seconds before a worker is killed if it does not respond. Kept generous
       so a worker busy holding streams is not reaped; gthread's heartbeat runs
       off the request threads, so long-lived streams do not trip it.
   * - ``preload_app``
     - ``True``
     - Load the application once in the master process before forking.
       Saves memory and startup time.
   * - ``max_requests``
     - ``0``
     - Request-count worker recycling is **disabled**: recycling a worker would
       drop every SSE stream it holds at once. Streams self-recycle roughly every
       five minutes instead (``minimost.events._MAX_STREAM_SECONDS`` plus up to
       ``_MAX_STREAM_JITTER_SECONDS`` of jitter, so reconnects do not synchronize).
   * - ``loglevel``
     - ``"info"``
     - Log verbosity.
   * - ``accesslog``
     - ``"-"`` (stdout)
     - Access log destination. Captured by systemd if running as a service.
   * - ``pythonpath``
     - ``"src"``
     - Added to ``PYTHONPATH`` so Gunicorn can find the ``minimost``
       package in ``src/minimost/``.

**Example: Unix socket bind (for use with Nginx)**

.. code-block:: python

    # gunicorn.conf.py
    bind = "unix:/run/gunicorn/minimost.sock"

**Example: File-based logging**

.. code-block:: python

    # gunicorn.conf.py
    accesslog = "/var/log/minimost/access.log"
    errorlog = "/var/log/minimost/error.log"

Environment Variables
---------------------

MiniMost itself does not read any environment variables. Flask respects the
following standard variables if set:

.. list-table::
   :header-rows: 1
   :widths: 30 70

   * - Variable
     - Effect
   * - ``FLASK_ENV``
     - Set to ``"development"`` to enable the Werkzeug reloader. Not
       recommended for production.
   * - ``PYTHONPATH``
     - Used by Gunicorn's ``pythonpath`` setting to locate the package.
