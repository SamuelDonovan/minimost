Administration
==============

This page covers tasks a server administrator may need to perform to keep
MiniMost running smoothly.

Automatic Cleanup
-----------------

MiniMost runs a background cleanup thread that starts 5 minutes after startup
and repeats every 24 hours. No cron job or external scheduler is required. Each
run applies two kinds of limit — **age** and **size** — to two stores:

1. **File cleanup** — removes attachments from ``uploads/`` once they pass an
   age threshold, then deletes the oldest files if the directory exceeds a total
   size cap.
2. **Message cleanup** — permanently deletes rows from ``users/messages.db``
   (along with their reactions and search-index entries) once they pass an age
   threshold, then deletes the oldest messages if the database exceeds a total
   size cap.

All retention periods and size caps are read from ``settings.json`` on each run,
so changes take effect at the next scheduled run without restarting the server.
See :doc:`configuration` for the full list of keys and defaults.

File Cleanup
~~~~~~~~~~~~

Separate retention periods apply to different file types (both default: 30 days):

- ``"image_retention_days"`` — images (jpg, jpeg, png, gif, webp), told apart
  by file extension, so animated GIFs are cleaned up with the other images
- ``"file_retention_days"`` — all other file types (pdf, zip, docx, etc.)

**Running a cleanup pass manually** — files and messages, using the same data
folder and ``settings.json`` as the server (set ``MINIMOST_DATA_DIR`` the same
way the server does):

.. code-block:: bash

    python3 -m minimost.clean

**Dry run (preview without deleting):**

.. code-block:: python

    from minimost.clean import delete_files_older_than
    delete_files_older_than("uploads", image_days=30, file_days=30, dry_run=True)

**Custom retention:**

.. code-block:: python

    from minimost.clean import delete_files_older_than
    # Keep images for 90 days, delete other files after 7 days
    delete_files_older_than("uploads", image_days=90, file_days=7)

.. note::

   File cleanup operates on filesystem ``mtime`` values. Deleted files leave
   behind orphan database rows — messages referencing deleted files show a
   "File deleted" indicator rather than being removed from chat history.

**Size cap (delete oldest files until the directory fits):**

Independently of age, ``"max_upload_dir_size_mb"`` (default: 2048) bounds the
total size of ``uploads/``. When exceeded, the oldest files are deleted until
the directory is back under the cap:

.. code-block:: python

    from minimost.clean import delete_files_over_size
    # Keep uploads/ under 2 GiB; preview first with dry_run=True
    delete_files_over_size("uploads", max_size_mb=2048, dry_run=True)
    delete_files_over_size("uploads", max_size_mb=2048)

Message Cleanup
~~~~~~~~~~~~~~~

Old messages are permanently deleted from ``users/messages.db`` to prevent the
database from growing without bound. The retention period is set by
``"message_retention_days"`` in ``settings.json`` (default: 770 days).

**Running message cleanup manually:**

.. code-block:: python

    from minimost.clean import delete_messages_older_than
    delete_messages_older_than("users", days=770)

**Dry run (preview without deleting):**

.. code-block:: python

    from minimost.clean import delete_messages_older_than
    delete_messages_older_than("users", days=770, dry_run=True)

.. warning::

   Message cleanup is a **permanent hard delete** — rows are removed from the
   database entirely and cannot be recovered. Ensure your ``message_retention_days``
   value is set to a period that comfortably covers how far back your users
   ever need to scroll before lowering it.

**Size cap (delete oldest messages until the database fits):**

Independently of age, ``"max_message_db_size_mb"`` (default: 1024) bounds the
size of ``users/messages.db``. When exceeded, the oldest messages are deleted
(and the file compacted) until it is back under the cap:

.. code-block:: python

    from minimost.clean import delete_messages_over_size
    # Keep messages.db under 1 GiB; preview first with dry_run=True
    delete_messages_over_size("users/messages.db", max_size_mb=1024, dry_run=True)
    delete_messages_over_size("users/messages.db", max_size_mb=1024)

User Management
---------------

MiniMost has no admin UI. User management is done directly via SQLite.

**List all users:**

.. code-block:: bash

    sqlite3 auth.db "SELECT username FROM users;"   # in the data folder

**Reset a forgotten password:**

Use the built-in CLI command to generate a one-time, time-limited reset URL:

.. code-block:: bash

    minimost reset-password alice

This stores a secure token in ``auth.db``, sends the user a system DM notifying
them that a reset was requested, and prints a URL to stdout. Share that URL with
the user through a side-channel (email, phone, etc.). When they open it they can
set a new password; the link is invalidated immediately after use.

By default the link expires in 60 minutes. Adjust with ``--expires``:

.. code-block:: bash

    minimost reset-password alice --expires 30

If the server is not on ``https://127.0.0.1:5000``, provide the address users
reach it on so the printed link is correct:

.. code-block:: bash

    minimost reset-password alice --base-url https://chat.example.com

Run ``minimost reset-password --help`` for the full list of options.

Run the command as the account MiniMost runs as (or as root), with the same
``MINIMOST_DATA_DIR`` as the server, so it opens the same ``auth.db``; for the
RPM that is ``sudo MINIMOST_DATA_DIR=/var/lib/minimost minimost reset-password
alice --base-url https://<server>:6767``.

.. note::

   Reset tokens are single-use and stored in the ``password_reset_tokens`` table
   in ``auth.db``. Expired tokens are never automatically purged, but they are
   harmless — they are rejected at validation time. To clean them up manually:

   .. code-block:: bash

       sqlite3 auth.db "DELETE FROM password_reset_tokens WHERE used = 1 OR expires_ts < unixepoch();"

Account Deletion
~~~~~~~~~~~~~~~~

Users can delete their own account from **Account → Danger zone**. Two modes
are available, both requiring the user to enter their current password before
anything is changed.

**Soft delete**

Removes the user's login credentials, settings, and avatar. Every message they
sent is re-attributed to ``Deleted User`` in the shared message store. Chat
history remains intact and visible to other users. The account cannot be
recovered, and its username is retired (see the note below).

**Hard delete**

Removes the user's login credentials, settings, and avatar, and additionally
deletes every message they ever sent (and its reactions) from the shared message
store, along with the files attached to them. Private channels the user created are left intact (other members'
messages are unaffected); only the deleted user's own messages are removed.

.. note::

   After either deletion every session the user has, in any browser, is
   immediately invalidated and they are redirected to the login page. Private channel memberships and
   presence records are cleaned up automatically in both cases.

.. note::

   **Deleted usernames are never reused.** Both modes record the username in
   the ``deleted_usernames`` table of ``auth.db``, and registration rejects any
   name found there (case-insensitively). DM channel ids embed participants'
   usernames (``dm:alice:bob``) and the other participant's messages survive
   either kind of deletion, so a re-registered name would otherwise inherit the
   old account's direct messages.

   Servers upgraded from a version without tombstones retire such names
   automatically at startup: any DM participant with no matching account is
   tombstoned, and the count is logged. A name that was already re-registered
   before the upgrade cannot be told apart from its original owner and is left
   as it is.

**Manual deletion (admin override)**

If an account must be removed by an administrator without the user's
co-operation, replicate the hard delete steps directly against the databases.
The self-service flow above is the recommended path whenever possible.

.. code-block:: bash

    # 1. Retire the username, then remove credentials and settings
    sqlite3 auth.db "INSERT OR IGNORE INTO deleted_usernames (username, deleted_ts) VALUES ('alice', strftime('%s','now'));"
    sqlite3 auth.db "DELETE FROM users WHERE username = 'alice';"
    sqlite3 auth.db "DELETE FROM user_settings WHERE username = 'alice';"
    sqlite3 auth.db "DELETE FROM password_reset_tokens WHERE username = 'alice';"

    # 2. Remove the user's messages, reactions and read state from the shared store
    sqlite3 users/messages.db "DELETE FROM messages WHERE sender = 'alice';"
    sqlite3 users/messages.db "DELETE FROM reactions WHERE reactor = 'alice';"
    sqlite3 users/messages.db "DELETE FROM read_state WHERE user = 'alice';"
    sqlite3 users/messages.db "DELETE FROM dm_hidden WHERE user = 'alice';"

    # 3. Delete the user's avatar
    # avatar filename is stored in user_settings.avatar_file — check before deleting
    rm -f avatars/<avatar_filename>

    # 4. Remove presence records
    sqlite3 presence.db "DELETE FROM presence WHERE user = 'alice';"
    sqlite3 presence.db "DELETE FROM typing WHERE user = 'alice';"
    sqlite3 presence.db "DELETE FROM private_channel_members WHERE username = 'alice';"
    sqlite3 presence.db "DELETE FROM private_room_members WHERE username = 'alice';"
    sqlite3 presence.db "DELETE FROM call_participants WHERE username = 'alice';"

**Add a channel:**

Edit the ``"channels"`` list in ``settings.json`` and restart the server::

    # settings.json (before)
    {"channels": ["general", "software"], "image_retention_days": 30, "file_retention_days": 30, "message_retention_days": 770}

    # settings.json (after)
    {"channels": ["general", "software", "design"], "image_retention_days": 30, "file_retention_days": 30, "message_retention_days": 770}

**Remove a channel:**

Edit the ``"channels"`` list in ``settings.json``, removing the unwanted channel
name, and restart the server. Existing messages for that channel remain in all
user databases but will no longer be accessible through the UI.

Tokens
------

MiniMost can hold tokens for services that need a login — Jira, Confluence,
Jenkins, Nexus, a private Bitbucket repository — and sends the matching one
whenever it makes a request to that service.

Today that means **link previews**: they are fetched by the server, so without
a token a link to such a site unfurls into its sign-in page. Add a token for
the site and its links preview properly:

.. code-block:: bash

    minimost tokens add jira.example.com:7990

The token is prompted for without echoing (or read from standard input when
piped), never passed as an argument, so it stays out of shell history and the
process list. The running server picks up the change by itself — no restart —
and drops link previews it cached with the old tokens.

**Which URLs get the token.** The match is ``[scheme://]host[:port][/path]``.
A URL gets the token when its host is that host, and — when given — its port,
path (whole segments: ``/jenkins`` does not cover ``/jenkins-old``) and scheme
match too. ``*.example.com`` covers every subdomain. When several tokens match,
the most specific is used.

It is deliberately *not* "anywhere in the URL": anyone in the chat can post a
link, so a substring rule would hand the token to
``https://attacker.example/?jira.example.com:7990``. For the same reason a
redirect only ever carries the token of the host it lands on.

Without a scheme the token is also sent over plain ``http://``; write
``https://jira.example.com`` to rule that out.

**Kinds of token:**

.. list-table::
   :header-rows: 1

   * - Option
     - Sent as
     - Typical use
   * - *(default)*
     - ``Authorization: Bearer <token>``
     - Jira, Confluence and Bitbucket Data Center personal access tokens
   * - ``--basic``
     - HTTP Basic auth from ``user:token``
     - Jenkins API tokens, Nexus user tokens, Atlassian Cloud
       (``email:api_token``)
   * - ``--header NAME``
     - ``NAME: <token>``
     - Services with their own header, e.g. ``PRIVATE-TOKEN`` (GitLab)

**Other commands:**

.. code-block:: bash

    minimost tokens list                 # matches, kinds, masked tokens
    minimost tokens remove jira.example.com:7990
    minimost tokens test https://jira.example.com:7990/browse/ABC-1

``test`` shows which token a URL would use and fetches its link preview, which
is the quickest way to check that a token works.

.. warning::

   A link preview is visible to everyone who can see the message, so anything
   the token can read, anyone in the chat can see a preview of. Use a dedicated,
   read-only service account with access to no more than is fine to share.

Tokens are stored in ``tokens.json`` in the data directory, readable by
the server's account only. Run the command as that account, or as root, with
the same ``MINIMOST_DATA_DIR`` as the server; run as root, it hands the file to
the owner of the data directory.

Previews are still subject to the SSRF checks (see :doc:`security`): a site
that resolves to a private or loopback address is not fetched, token or not.

Database Maintenance
--------------------

**Check WAL file sizes:**

If the message database has a large ``.wal`` file, it means the WAL has not
been checkpointed. Force a checkpoint:

.. code-block:: bash

    sqlite3 users/messages.db "PRAGMA wal_checkpoint(FULL);"

**Compact a database:**

After many soft-deletes, a database may grow larger than necessary. Run
``VACUUM`` to reclaim space:

.. code-block:: bash

    sqlite3 users/messages.db "VACUUM;"

Note: ``VACUUM`` rewrites the entire database file and can take a while on
large databases.

**Check for corruption:**

.. code-block:: bash

    sqlite3 auth.db "PRAGMA integrity_check;"
    sqlite3 presence.db "PRAGMA integrity_check;"
    sqlite3 users/messages.db "PRAGMA integrity_check;"

Backup and Restore
------------------

Everything MiniMost stores is in its data folder (see :ref:`data-folder`),
which it prints at startup: ``/var/lib/minimost`` for the RPM, otherwise usually
``~/.local/share/minimost`` for the account that runs it. The examples below
assume you are in that folder.

**Backup** (with the server stopped):

.. code-block:: bash

    cd /var/lib/minimost
    tar -czf ~/minimost-backup-$(date +%Y%m%d).tar.gz .

That captures the databases, ``users/``, ``uploads/``, ``avatars/``,
``emojis/``, ``settings.json``, ``tokens.json``, ``secret.key`` and the TLS
files. Keep ``ca.pem`` and ``ca-key.pem`` with it: restoring them means clients
that already trust the CA keep trusting the server. The backup contains private
keys and every message, so store it as carefully as the server itself.

**Restore** into an empty data folder, with the server stopped:

.. code-block:: bash

    tar -xzf ~/minimost-backup-20240101.tar.gz -C /var/lib/minimost/

For the RPM's ``DynamicUser``, nothing else is needed: systemd fixes the
folder's ownership on the next start. Otherwise make sure the account that runs
MiniMost owns the restored files.

**Hot backup** (without stopping the server):

SQLite WAL mode allows safe online backups using the ``.backup`` command. Copy
the other files and folders as they are:

.. code-block:: bash

    sqlite3 auth.db ".backup /backup/auth.db"
    sqlite3 presence.db ".backup /backup/presence.db"
    sqlite3 users/messages.db ".backup /backup/users/messages.db"
    cp -a secret.key settings.json *.pem uploads avatars emojis /backup/

Monitoring
----------

**Check server status (systemd):**

.. code-block:: bash

    systemctl status minimost
    journalctl -u minimost -f

**Check disk usage** (from the data folder):

.. code-block:: bash

    du -sh users/ uploads/ avatars/ emojis/ auth.db presence.db

**Count messages per user:**

.. code-block:: bash

    sqlite3 users/messages.db \
        "SELECT sender, COUNT(*) FROM messages WHERE deleted=0 GROUP BY sender ORDER BY 2 DESC;"

Migrating to a New Server
--------------------------

1. Install MiniMost on the new server.
2. Stop the old server.
3. Copy the whole data folder to the new server's data folder::

    rsync -avz /var/lib/minimost/ newserver:/var/lib/minimost/

4. Start the new server. If its address differs, delete ``cert.pem`` and
   ``key.pem`` before starting it: MiniMost issues a new server certificate
   for the new address from the same CA, so clients need nothing new.
5. Verify that existing sessions work (they will, because ``secret.key`` was
   preserved).

If you do **not** copy ``secret.key``, a new key will be generated and all
existing browser sessions will be invalidated — users will have to log in
again.
