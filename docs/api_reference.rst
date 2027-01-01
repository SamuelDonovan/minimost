HTTP API Reference
==================

All API endpoints require an authenticated session unless noted otherwise.
Authentication is performed by the ``/login`` route, which sets a signed
session cookie. Subsequent requests include this cookie automatically.

All JSON responses use ``Content-Type: application/json``.

Authentication
--------------

.. http:get:: /login

   Render the login page.

   :resheader Content-Type: text/html

.. http:post:: /login

   Authenticate a user and establish a session.

   :form username: Account username.
   :form password: Account password.
   :status 302: Redirect to ``/`` on success.
   :status 200: Re-render login page with error message on failure.
   :resheader Set-Cookie: ``session=<signed_value>`` on success.

   .. note::

      Failed login attempts are deliberately delayed by 3 seconds to slow
      brute-force attacks.  Repeated failures additionally trigger **account
      lockout**: after ``max_login_attempts`` consecutive failures an account is
      locked for ``lockout_duration_minutes`` (both configurable in
      ``settings.json``).

.. http:get:: /logout

   Log out the current user, set presence to offline, and clear the session.

   **Requires authentication.**

   :status 302: Redirect to ``/login``.

.. http:post:: /logout-everywhere

   Sign the current user out of every session, on every device and in every
   browser, including this one. Bumps the account's session epoch so every
   session issued earlier is rejected on its next request, sets presence to
   offline, and clears the current session.

   **Requires authentication.**

   :form csrf_token: The session's CSRF token.
   :status 302: Redirect to ``/login?logged_out=everywhere``.
   :status 403: Missing or invalid CSRF token.

.. http:get:: /signup

   Render the registration page.

   :resheader Content-Type: text/html

.. http:post:: /signup

   Register a new account.

   :form username: 1–32 characters; letters, numbers, hyphens, underscores.
       The reserved names ``minimost``, ``everyone``, and ``deleteduser`` are
       rejected (case-insensitively).
   :form password: At least ``password_min_length`` characters (default 15);
       must include an uppercase letter, a lowercase letter, a digit and a
       special character.
   :form confirm_password: Must match ``password``.
   :status 302: Redirect to ``/`` on success.
   :status 200: Re-render signup page with error on validation failure.

Chat Interface
--------------

.. http:get:: /

   Serve the main chat SPA.

   **Requires authentication.**

   :resheader Content-Type: text/html

Event Stream
------------

.. http:get:: /events

   Open the live update stream. A single long-lived `Server-Sent Events
   <https://developer.mozilla.org/en-US/docs/Web/API/Server-sent_events>`_
   connection per tab replaces the former interval pollers: the server holds the
   request open and pushes a named event whenever the relevant shared state
   changes. See :doc:`architecture` for the write-gating and recycle design.

   **Requires authentication.**

   :query channel: The tab's currently-open channel; scopes the ``messages``,
       ``typing``, ``read_receipts``, ``pins`` and ``screenshares`` events. The
       client reconnects with a new value when the user switches channels.
   :query float after: Last-seen message timestamp; the stream sends only newer
       rows. On reconnect the browser's ``Last-Event-ID`` resumes the cursor.
   :resheader Content-Type: ``text/event-stream``

   **Named events emitted** — each carries the same JSON its matching REST
   endpoint returns: ``messages``, ``typing``, ``read_receipts``, ``pins``,
   ``online_users``, ``dms``, ``channel_unreads``, ``private_channels``,
   ``mentions``, ``bookmarks``, ``reminders``, ``scheduled``, ``unread_count``, ``incoming_calls``, and
   ``screenshares``. A ``session_ended`` event (empty JSON object) is sent, and
   the stream closed, once the session is revoked by
   :http:post:`/logout-everywhere` or a password change or reset; the page then
   goes to the login page, unless its browser is still signed in.

Channels
--------

.. http:get:: /channels

   Return the list of public channel names.

   **Requires authentication.**

   :>json array channels: Ordered list of channel name strings.

   **Example response:**

   .. code-block:: json

      ["general", "software", "firmware", "off-topic"]

.. http:get:: /channel_unreads

   Return unread message counts for every public channel.

   **Requires authentication.**

   :>json object: Mapping of channel name to unread count.

   **Example response:**

   .. code-block:: json

      {"general": 3, "software": 0, "off-topic": 1}

Messages
--------

.. http:get:: /messages/(channel)

   Fetch messages for a channel since a given timestamp.

   **Requires authentication.**

   :param channel: Public channel name or DM identifier (e.g. ``dm:alice:bob``).
   :query float after: Only return messages modified after this Unix timestamp.
       Defaults to ``0`` (return all messages). Pass ``NaN`` to also trigger
       a full load.
   :>json array: Array of message objects.

   **Message object fields:**

   .. list-table::
      :header-rows: 1
      :widths: 20 15 65

      * - Field
        - Type
        - Description
      * - ``id``
        - integer
        - Database primary key (shared message store).
      * - ``channel``
        - string
        - Channel or DM identifier.
      * - ``sender``
        - string
        - Username of the author.
      * - ``content``
        - string or null
        - Message text body. ``null`` for image-only messages.
      * - ``filename``
        - string or null
        - UUID-named image filename, served from ``/files/<filename>``.
      * - ``ts``
        - float
        - Unix timestamp (seconds).
      * - ``edited``
        - integer (0/1)
        - Whether the message has been edited.
      * - ``edited_ts``
        - float or null
        - Timestamp of the most recent edit.
      * - ``deleted``
        - integer (0/1)
        - Soft-delete flag.
      * - ``deleted_ts``
        - float or null
        - Timestamp of deletion.
      * - ``reply_to_id``
        - integer or null
        - ID of the parent message (shared message store).
      * - ``scheduled_for``
        - float or null
        - For a scheduled message, when it was due to be sent; ``ts`` is when
          it really was. ``null`` for any other message.
      * - ``reactions``
        - string (JSON) or null
        - JSON-encoded object mapping emoji names to lists of reactor
          usernames, e.g. ``"{\"thumbs_up\": [\"alice\", \"bob\"]}"``
      * - ``reactions_ts``
        - float or null
        - Timestamp of the most recent reaction change.
      * - ``mentions``
        - string (JSON) or null
        - JSON-encoded array of the channel members ``@``-mentioned in the
          message, e.g. ``"[\"alice\"]"``. The sentinel ``"@everyone"`` marks
          a channel-wide mention (``@everyone`` or ``@here``). ``null`` when the message mentions no one.
          The client highlights the message and notifies the viewer when their
          username (or ``@everyone``) appears here.

.. http:post:: /send/(channel)

   Send a message and/or image attachment(s) to a channel.

   **Requires authentication.**

   Any ``@username`` tokens in *text* that resolve to real channel members are
   extracted (case-insensitively) and stored in the message's ``mentions``
   column; ``@everyone`` and its alias ``@here`` are both stored as the
   sentinel ``"@everyone"``. Tokens
   inside emails (``foo@bar``) and URLs are ignored.

   :param channel: Target channel or DM identifier.
   :form text: Message text body (optional if files are provided).
   :form reply_to_id: Integer ID of the parent message (optional).
   :form files: One or more files of any type (multipart). Images (``.jpg``,
       ``.jpeg``, ``.png``, ``.gif``, ``.webp``) are shown inline; all other
       types are served as downloads with the original filename preserved.
   :form client_id: An id the client makes up for this message (optional; 8–64
       letters, digits, ``-`` or ``_``). Sending the same id again returns
       ``"ok"`` without posting a second copy, so a request that got no answer
       can be retried safely.
   :status 200: Returns the string ``"ok"``.
   :status 400: Empty message (no text and no files).
   :status 403: User is not permitted to post to the channel.
   :status 413: A file exceeds ``max_upload_size_mb`` or the message text
       exceeds the maximum length.

.. http:get:: /message/(msg_id)

   Fetch a single message by ID.

   **Requires authentication.**

   :param int msg_id: Message primary key.
   :>json integer id: Message ID.
   :>json string sender: Author's username.
   :>json string content: Message text.
   :>json string filename: Image filename or null.
   :>json integer deleted: Soft-delete flag.
   :status 404: No such message, or the caller may not read it. That includes
       private-channel messages from before they joined.

.. http:get:: /message/(msg_id)/location

   Say where a message is, for a message link clicked inside the app.

   **Requires authentication.**

   :param int msg_id: Message primary key.
   :>json integer id: Message ID.
   :>json string channel: Channel identifier.
   :>json float ts: Unix timestamp.
   :status 404: The message is missing, deleted, or not the caller's to read.
       The answer is the same for all three.

.. http:get:: /m/(msg_id)

   Open the app at one message. This is the address **Copy link** gives. The ID
   grants nothing: access is checked each time. A signed-out visitor is sent to
   ``/login`` and returned here after signing in or signing up, provided that
   takes less than 15 minutes.

   **Requires authentication.**

   :param int msg_id: Message primary key.
   :status 404: As above. The app still opens, and says so.

.. http:post:: /edit/(msg_id)

   Edit the text content of a message.

   **Requires authentication.** Only the original sender can edit.

   :param int msg_id: Message ID.
   :form text: Replacement message text. Mentions are re-extracted from the new
       text and the ``mentions`` column is updated accordingly.
   :status 200: Returns ``"ok"``.
   :status 403: Not the sender, or message not found.

.. http:post:: /delete/(msg_id)

   Soft-delete a message.

   **Requires authentication.** Only the original sender can delete.

   :param int msg_id: Message ID.
   :status 200: Returns ``"ok"``.
   :status 403: Not the sender, or message not found.

.. http:get:: /search_messages

   Search message history for messages containing every word of the query, in
   any order. Each word is a case-insensitive **substring** match served by the trigram full-text index, so it stays fast regardless of
   history size. Results are confined to channels the caller may read (public
   channels, private channels they belong to, and their own DMs). At least one
   filter must be supplied; with none, an empty array is returned.

   **Requires authentication.**

   :query string q: Words to find. ``"Double quotes"`` keep a phrase together.
   :query string from: Restrict to a sender (case-insensitive).
   :query string channel: Restrict to a single channel the caller can access.
   :query float start: Only messages at or after this Unix timestamp.
   :query float end: Only messages before this Unix timestamp.
   :>json array: Up to 50 matching message objects (fields: ``id``,
       ``channel``, ``sender``, ``content``, ``filename``, ``ts``), newest
       first. An attachment is found by its file name.

Reactions
---------

.. http:post:: /react/(msg_id)

   Toggle an emoji reaction on a message.

   **Requires authentication.**

   :param int msg_id: Message ID.
   :form reaction: Emoji name (e.g. ``thumbsup``, ``heart``) from the
       ``VALID_REACTIONS`` set, or a custom emoji written as ``:name:``.
   :>json object: Current reactions map after the toggle, e.g.
       ``{"thumbs_up": ["alice", "bob"], ":party_parrot:": ["carol"]}``
   :status 400: Invalid reaction name, or a custom emoji that does not exist
       (removing an existing reaction is always allowed).
   :status 404: Message not found.

Polls
-----

A poll arrives as a message whose ``content`` is the question, with a ``poll``
key: ``multiple``, ``anonymous``, ``open_options``, ``closes_ts``, ``ended``,
``voters`` (how many people voted) and ``options``. Each option has ``id``,
``label``, ``votes``, ``mine`` and, unless the poll is anonymous, the names in
``voters``. Apart from the first, these routes answer with that object.

.. http:post:: /polls/(channel)

   Post a poll. Shares the ``send`` rate limit.

   :form question: What to ask, up to 300 characters.
   :form option: Repeated, 2 to 20 times, up to 100 characters each.
   :form multiple: ``1`` lets people pick more than one.
   :form anonymous: ``1`` hides who voted for what.
   :form open_options: ``1`` lets anybody add an option.
   :form duration: Seconds until it ends, up to 31 days. Optional.
   :form client_id: As for ``POST /send``. Optional.
   :status 400: Something is wrong with the question or the options.
   :status 403: Not a conversation the caller can post to.

.. http:post:: /polls/(int:msg_id)/vote

   Replace the caller's votes. An empty list takes them back.

   :<json array options: Option ids.
   :status 400: Not options of this poll, or several where one is allowed.
   :status 404: No such poll, or not one the caller can read.
   :status 409: The poll has ended.

.. http:post:: /polls/(int:msg_id)/options

   Add an option. The author always may.

   :<json string label: The new option.
   :status 400: Empty, too long, a repeat, or one too many.
   :status 403: Only the author can add options to this poll.
   :status 404: No such poll, or not one the caller can read.
   :status 409: The poll has ended.

.. http:post:: /polls/(int:msg_id)/close

   End the caller's own poll. It cannot be reopened.

   :status 403: Somebody else's poll.
   :status 404: No such poll, or not one the caller can read.
   :status 409: The poll has ended already.

Custom Emoji
------------

Custom emoji are shared by the whole workspace. Anyone may add one; only the
user who added it may delete it. Message text refers to one as ``:name:`` and
reactions store it under the key ``:name:``. The list is also pushed on the SSE
stream as the ``custom_emojis`` event, and embedded in the chat page for the
first render.

.. http:get:: /emojis

   List every custom emoji, sorted by name.

   **Requires authentication.**

   :>jsonarr string name: Shortcode, without colons.
   :>jsonarr string url: Image URL (``/emoji_files/<file>``).
   :>jsonarr string creator: Username of the uploader.

.. http:post:: /emojis

   Add a custom emoji. Rate-limited by the ``emoji`` entry in ``rate_limits``.

   **Requires authentication.**

   :form name: 2–32 characters: lower-case letters and digits, joined by
       single ``_`` or ``-``. Surrounding colons are stripped and the name is
       lower-cased. May not be a built-in reaction name.
   :form image: PNG, GIF, JPEG or WebP (``multipart/form-data``). The type is
       read from the file's contents.
   :>json: The new emoji, as in ``GET /emojis``.
   :status 201: Created.
   :status 400: Invalid name, no file, or unsupported image type.
   :status 409: Name already taken, or the 500-emoji limit is reached.
   :status 413: File exceeds ``max_emoji_size_kb``.

.. http:delete:: /emojis/(name)

   Delete a custom emoji. Reactions that used it are removed too.

   **Requires authentication.**

   :status 200: Returns ``"ok"``.
   :status 403: The caller did not upload this emoji.
   :status 404: No such emoji.

.. http:get:: /emoji_files/(filename)

   Serve a custom emoji image. Filenames are never reused, so responses are
   cacheable for a week.

   **Requires authentication.**

Pinned Messages
---------------

A pin belongs to the channel rather than to the user who set it: every member
sees the same list, any member may pin any message (not only their own), and
any member may unpin. Changes are also pushed on the SSE stream as the ``pins``
event, so clients call ``GET /pins`` only for their first paint.

.. http:post:: /pin/(msg_id)

   Pin or unpin a message in its channel. The pin is toggled.

   **Requires authentication.**

   :param int msg_id: Message ID.
   :>json array: The channel's pins after the toggle, in the same shape
       ``GET /pins/(channel)`` returns.
   :status 404: Message not found, deleted, or in a channel the caller may
       not access.
   :status 409: The channel already holds ``MAX_PINS_PER_CHANNEL`` (50) pins.
       Unpinning still works at the cap.

.. http:get:: /pins/(channel)

   Return the messages pinned in a channel, most recently pinned first.
   Message ``content`` is truncated to ``PIN_PREVIEW_CHARS`` (300); the client
   renders one line of it and jumps to the message for the rest. A pinned
   message that is later deleted stops appearing here.

   **Requires authentication.**

   :param channel: Channel or DM identifier.
   :>json array: Objects with ``id``, ``channel``, ``sender``, ``content``,
       ``filename``, ``ts``, ``pinned_by`` and ``pinned_ts``.
   :status 403: Caller may not access the channel.

   **Example response:**

   .. code-block:: json

      [
          {
              "id": 412,
              "channel": "general",
              "sender": "bob",
              "content": "Release checklist is in the wiki",
              "filename": null,
              "ts": 1716000000.123,
              "pinned_by": "alice",
              "pinned_ts": 1716000042.5
          }
      ]

Bookmarks
---------

A bookmark is the **private** counterpart to a pin. It belongs to the user who
set it and is never shown to anyone else, including the message's author, and
one list spans every channel the user can read. Changes are also pushed on the
user's own SSE streams as the ``bookmarks`` event, which keeps their other tabs
in step.

.. http:post:: /bookmark/(msg_id)

   Bookmark or un-bookmark a message for the current user. The bookmark is
   toggled.

   **Requires authentication.**

   :param int msg_id: Message ID.
   :>json array: The caller's bookmarks after the toggle, in the same shape
       ``GET /bookmarks`` returns.
   :status 404: Message not found, deleted, or in a channel the caller may
       not access.
   :status 409: The caller already holds ``MAX_BOOKMARKS_PER_USER`` (200)
       bookmarks. Removing one still works at the cap.

.. http:get:: /bookmarks

   Return the current user's bookmarks, most recently bookmarked first.
   ``content`` is truncated to ``PIN_PREVIEW_CHARS`` (300). Deleted messages,
   and messages in channels the user can no longer read (for example a private
   channel they have left), are left out.

   **Requires authentication.**

   :>json array: Objects with ``id``, ``channel``, ``sender``, ``content``,
       ``filename``, ``ts`` and ``bookmarked_ts``.

Reminders
---------

"Remind me about this message later." A reminder is **private**, like a
bookmark: only the user who set it is ever told about it. A message has at most
one pending reminder per user; setting it again moves the time. The list is
pushed on the user's own SSE streams as the ``reminders`` event, re-checked
every 5 seconds so a reminder is delivered soon after its time even though
nothing is written then. Each entry carries ``due`` once its time has passed;
the client then claims it with ``POST /reminders/<id>/fire``, which deletes it,
so the reminder goes off once however many tabs are open.

.. http:get:: /reminders

   Return the current user's pending reminders, soonest first. Deleted messages,
   and messages in channels the user can no longer read, are left out.

   **Requires authentication.**

   :>json array: Objects with the message's ``id``, ``channel``, ``sender``,
       ``content`` (truncated to 300 characters), ``filename`` and ``ts``, plus
       ``reminder_id``, ``remind_at`` (Unix seconds) and ``due`` (bool).

.. http:post:: /reminders

   Set or move a reminder for the current user.

   **Requires authentication.**

   :<json int message_id: The message to be reminded about.
   :<json float remind_at: When, as a Unix timestamp in seconds. Must be in the
       future and at most ``MAX_REMINDER_DAYS`` (366) days ahead.
   :>json array: The caller's pending reminders, as ``GET /reminders`` returns.
   :status 400: Missing or invalid ``message_id`` or ``remind_at``.
   :status 404: The message does not exist, is deleted, or the caller may not
       read its channel.
   :status 409: The caller already holds ``MAX_REMINDERS_PER_USER`` (100)
       reminders. Moving an existing one still works at the cap.

.. http:delete:: /reminders/(int:reminder_id)

   Cancel one of the current user's reminders.

   **Requires authentication.**

   :>json array: The caller's pending reminders after the change.
   :status 404: No such reminder belongs to the caller.

.. http:post:: /reminders/(int:reminder_id)/fire

   Claim a due reminder. The row is deleted atomically, so only the first of the
   user's tabs to ask gets ``{"fired": true}`` and shows the notification; the
   rest get ``{"fired": false}``. A reminder that is not yet due, or belongs to
   someone else, is left alone and also returns ``{"fired": false}``.

   **Requires authentication.**

   :>json bool fired: Whether this request claimed the reminder.

Scheduled messages
------------------

Messages written now and sent by the server at a chosen time (see
:mod:`minimost.scheduled`). Until then only the sender can see them. The list is
pushed on the sender's own SSE streams as the ``scheduled`` event. Once sent, a
message is an ordinary one whose ``scheduled_for`` field is set.

.. http:get:: /scheduled

   Return the current user's messages that have not been sent, soonest first.

   **Requires authentication.**

   :>json array: Objects with ``id``, ``channel``, ``content``, ``filenames``
       (array), ``reply_to_id``, ``send_at`` (Unix seconds) and ``error``:
       ``null``, or why the message could not be sent when its time came.

.. http:post:: /schedule/(channel)

   Schedule a message.

   **Requires authentication.**

   :form text: As for ``POST /send/(channel)``, like ``reply_to_id`` and
       ``files``.
   :form send_at: When to send it, as a Unix timestamp in seconds. Must be in
       the future and at most ``MAX_SCHEDULE_DAYS`` (366) days ahead.
   :>json array: The caller's scheduled messages, as ``GET /scheduled`` returns.
   :status 400: Invalid ``send_at``, an empty message, or a DM with someone who
       has no account.
   :status 403: The caller may not post to the channel.
   :status 409: The caller already holds ``MAX_SCHEDULED_PER_USER`` (100)
       scheduled messages.
   :status 413: The text or an attachment is too large.
   :status 429: Too many messages; shares its limit with ``/send``.

.. http:post:: /scheduled/(int:scheduled_id)

   Change when a message is sent. One that could not be sent is pending again.

   **Requires authentication.**

   :<json float send_at: The new time, with the same limits as above.
   :>json array: The caller's scheduled messages after the change.
   :status 400: Invalid ``send_at``.
   :status 404: Already sent or cancelled, or not the caller's.

.. http:delete:: /scheduled/(int:scheduled_id)

   Cancel a message and delete its attachments.

   **Requires authentication.**

   :>json array: The caller's scheduled messages after the change.
   :status 404: Already sent or cancelled, or not the caller's.

Users and Presence
------------------

.. http:get:: /users

   Return all registered users except the current user.

   **Requires authentication.**

   :>json array: List of username strings.

.. http:get:: /channel_members/(channel)

   Return the members of a channel that the current user may ``@``-mention,
   excluding the current user. For public channels this is every other
   registered user; for private channels the other members; for DMs the other
   participants. Used to populate the ``@``-mention autocomplete dropdown.

   **Requires authentication.**

   :param channel: Channel name, DM identifier, or ``private:<id>``.
   :>json array: List of mentionable username strings.
   :status 403: User is not permitted to access the channel.

.. http:get:: /user_colors

   Return the display name colour for every user that has set one.

   **Requires authentication.**

   :>json object: Mapping of username to CSS hex colour string.

   **Example response:**

   .. code-block:: json

      {"alice": "#e06c75", "bob": "#61afef"}

.. http:get:: /user_avatars

   Return the set of usernames that have a custom avatar.

   **Requires authentication.**

   :>json array: List of username strings that have uploaded an avatar.

.. http:get:: /online_users

   Return presence states for recently active users: those who have reported
   presence within the last 180 seconds (``PRESENCE_TIMEOUT``). Clients
   heartbeat every 30 seconds, so a user drops off within a few minutes of
   their browser closing, crashing or going to sleep.

   **Requires authentication.**

   :>json object: Mapping of username to presence state string
       (``"active"``, ``"idle"``, ``"hidden"``, ``"offline"``).

   **Example response:**

   .. code-block:: json

      {"alice": "active", "bob": "idle", "charlie": "offline"}

.. http:post:: /presence

   Update the current user's presence state.

   **Requires authentication.**

   :<json string state: One of ``"active"``, ``"idle"``, ``"hidden"``,
       ``"offline"``.
   :<json boolean heartbeat: Optional. ``true`` on the client's 30-second
       re-send of its current state. A heartbeat cannot demote a user from
       active while another of their tabs reported ``"active"`` in the last
       75 seconds (``ACTIVE_HOLD``), so a background tab does not make them
       flicker between active and away. A heartbeat that changes nothing
       does not wake the SSE streams.
   :status 204: State updated.

.. http:get:: /presence_status/(username)

   How long a user has been active, away or offline, for the
   "Away 30 minutes" line on the user hover card. ``idle`` and ``hidden``
   both count as away, and moving between them does not restart the clock.

   **Requires authentication.**

   :>json string status: ``"active"``, ``"away"`` or ``"offline"``.
   :>json for_seconds: Seconds in that status, or ``null`` when unknown
       (never signed in) or withheld: under a manual presence override such
       as "appear offline", the time would give the user away.

   **Example response:**

   .. code-block:: json

      {"status": "away", "for_seconds": 1800}

.. http:get:: /typing/(channel)

   Return users currently typing in a channel.

   **Requires authentication.**

   :param channel: Channel or DM identifier.
   :>json array: List of username strings. Excludes the current user.

.. http:post:: /typing/(channel)

   Report that the current user is typing.

   Session is checked silently (not ``@login_required``).

   :param channel: Channel or DM identifier.
   :status 204: Recorded.

Direct Messages
---------------

.. http:get:: /dms

   Return a summary of all visible DM conversations.

   **Requires authentication.**

   Hidden conversations (closed by the user) are excluded unless a new
   message has arrived after the conversation was hidden.

   :>json array: List of conversation objects, sorted by most recent
       activity. Each object has:

       - ``channel`` (string): DM channel identifier.
       - ``users`` (array): Other participant usernames.
       - ``unread`` (integer): Unread message count.

.. http:post:: /dms/close

   Hide a DM conversation from the sidebar.

   **Requires authentication.**

   The conversation is not deleted. It reappears automatically when a new
   message is received after the hidden timestamp.

   :<json string channel: DM channel identifier to hide.
   :status 200: Returns ``"ok"``; conversation hidden.
   :status 400: Missing or invalid channel.
   :status 403: Caller is not a participant in the DM.

.. http:get:: /unread_count

   Return the total number of unread DMs.

   **Requires authentication.**

   :>json integer count: Total unread DM message count.

Read Receipts
-------------

.. http:post:: /mark_read/(channel)

   Mark a channel as read by advancing the caller's read watermark to its
   newest message.

   **Requires authentication.**

   :param channel: Channel or DM identifier.
   :status 204: Watermark advanced.

.. http:post:: /mark_unread/(msg_id)

   Mark a message and everything after it in its channel as unread, by moving
   the caller's read watermark back to just before it. The watermark otherwise
   only ever advances; the next ``POST /mark_read`` reads the channel again.

   **Requires authentication.**

   :param msg_id: Integer message ID.
   :>json string channel: The message's channel.
   :>json number last_read_ts: The new watermark (epoch seconds).
   :status 404: Message not found, deleted, or not the caller's to read.

.. http:get:: /read_receipts/(channel)

   Return each member's read watermark for a channel. A user has read a message
   iff their watermark is ``>=`` that message's ``ts``; the client derives the
   per-message ``✓`` indicators from the message timestamps it already holds.
   This keeps the payload proportional to the number of members, not the
   channel's history length.

   **Requires authentication.**

   :param channel: Channel or DM identifier.
   :>json object: Mapping of each reader's username to their read watermark
       (epoch seconds).

   **Example response:**

   .. code-block:: json

      {
          "alice": 1716000001.456,
          "bob": 1716000000.123
      }

User Settings
-------------

.. http:get:: /settings

   Return the current user's settings.

   **Requires authentication.**

   :>json string name_color: CSS hex colour string, or ``null`` if not set.
   :>json string bio: Profile bio text, or ``null`` if not set.

.. http:post:: /settings

   Update the current user's settings.

   **Requires authentication.** Accepts a JSON body.

   :<json string name_color: CSS hex colour in ``#rrggbb`` format (optional).
       Pass ``null`` to reset to the default hash-derived colour.
   :<json string bio: Profile bio text (optional); trimmed to 160 characters.
   :status 200: Returns ``"ok"``.
   :status 400: Invalid colour format.

Preferences
-----------

Client preferences saved per account so they follow the user between
machines. Changes are also pushed on the SSE stream as the ``preferences``
event, to the user's own streams only.

.. http:get:: /preferences

   Return the current user's saved preferences. Only keys the user has set
   are present; a missing key means the client uses its default.

   **Requires authentication.**

   :>json number chatFontSize: Message font size in px, 11–22.
   :>json boolean enterToSend: ``true`` if Enter sends (Shift+Enter for a
       newline); ``false`` if Ctrl+Enter sends.
   :>json boolean notifMuted: Mute the new-message sound.
   :>json string notifSound: Sound id from ``static/notifications/sounds.json``.
   :>json boolean nativeNotifEnabled: Show OS notifications. The browser
       must still grant notification permission on each machine.
   :>json boolean notifyWhenActive: Alert even while MiniMost has focus.
   :>json string theme: Colour theme: ``system`` (follow the OS), ``dark``,
       ``light`` or ``contrast`` (high contrast). The page renders it on
       ``<html data-theme>``, so it applies before the first paint.
   :>json object channelNotify: Per-channel notification level, keyed by
       channel identifier: ``mentions`` (only alert for @-mentions) or
       ``none`` (never alert). A channel left out uses ``all``; saving
       ``all`` removes the entry.
   :>json array mutedChannels: Channel identifiers the user has muted. A
       muted channel never alerts, is dimmed in the sidebar and counts towards
       the unread total only for mentions of the user.

.. http:post:: /preferences

   Merge changes into the current user's preferences.

   **Requires authentication.**

   :<json object: Keys from ``GET /preferences`` with their new values. Keys
       left out are unchanged; ``null`` removes a key. ``chatFontSize`` is
       clamped to 11–22.
   :>json object: The full saved preferences after the merge.
   :status 400: Body is not a JSON object, or has an unknown key or a value
       of the wrong type. Nothing is saved.

Custom Status
-------------

A short message and emoji shown beside a user's name, with an optional time
at which it clears itself. Changes are pushed on the SSE stream as the
``user_statuses`` event, which also fires when a status expires.

Name colours, photos and bios are pushed the same way as the ``profiles`` event.

.. http:get:: /statuses

   Return every user's current, unexpired status.

   **Requires authentication.**

   :>json object: Mapping of username to ``{"text", "emoji", "expires_at"}``,
       where ``expires_at`` is epoch seconds or ``null`` for no expiry. Users
       without a status are left out.

.. http:post:: /status

   Set the current user's status. Sending empty ``text`` and ``emoji``
   clears it.

   **Requires authentication.**

   :<json string text: Up to 100 characters. Control characters are removed.
   :<json string emoji: Up to 32 characters.
   :<json number expires_at: Optional epoch seconds, in the future and no
       more than a year away. ``null`` or absent means it never clears.
   :>json object: The saved status, or ``null`` if it was cleared.
   :status 400: Body is not a JSON object, or a field is too long, the wrong
       type, or ``expires_at`` is out of range. Nothing is saved.

.. http:delete:: /status

   Clear the current user's status.

   **Requires authentication.**

   :status 204: Status cleared.

Avatars
-------

.. http:get:: /avatar/(username)

   Serve a user's profile avatar image.

   **Requires authentication.**

   :param username: Account username.
   :resheader Content-Type: ``image/jpeg``
   :status 404: User has no avatar.

.. http:post:: /avatar

   Upload or replace the current user's avatar.

   **Requires authentication.**

   The image should be pre-resized to 128 × 128 px by the client before
   upload (the frontend uses the Canvas API for this). The server stores the
   file as-is.

   :form avatar: Image file (``multipart/form-data``). Stored as-is as a
       ``.jpg`` (the client pre-resizes to 128 × 128 px).
   :status 200: Returns ``"ok"``; avatar saved.
   :status 400: No file provided, or it is not a picture.
   :status 413: File exceeds ``max_avatar_size_mb``.

.. http:delete:: /avatar

   Delete the current user's avatar. The default initials avatar is shown
   to other users after removal.

   **Requires authentication.**

   :status 200: Returns ``"ok"``; avatar removed.

Private Channels
----------------

.. http:post:: /private_channels/(channel_id)/leave

   Leave a private channel.

   **Requires authentication.**

   A system message is posted to the channel notifying remaining members.
   If the leaving user is the last member, the channel is not automatically
   deleted — it becomes an empty room.

   :param int channel_id: Numeric private-channel id (the ``<id>`` in the
       ``private:<id>`` channel identifier).
   :status 200: Returns ``"ok"``; user removed from channel.
   :status 403: User is not a member of the channel.

Voice rooms
-----------

An always-open call named in the ``voice_rooms`` setting. The call held there is
an ordinary one whose channel is ``room:<name>``, so leaving is
``POST /calls/<id>/end``.

.. http:get:: /rooms

   List the rooms and who is in each. Also pushed on the SSE stream as the
   ``rooms`` event.

   **Requires authentication.**

   :>json array: ``{"name", "channel", "participants"}`` objects: the setting's
       rooms in its order, then the caller's private rooms, which also have
       ``id`` and ``members``.

.. http:post:: /rooms/join

   Join a room, starting its call if nobody is there. Nobody is rung.

   **Requires authentication.**

   :<json string name: The room's name.
   :>json string call_id: The call.
   :>json string channel: ``room:<name>``.
   :>json array participants: Usernames already in the room.
   :>json int last_signal_id: Where to start reading signals.
   :status 404: No such room.
   :status 409: The room is full.

Private voice rooms work like private channels: only members see them, and any
member may rename one or add people. The call's channel is ``private-room:<id>``.
Somebody invited from inside the call can join it once without becoming a
member. The routes with a ``room_id`` answer ``404`` to anybody who is not a
member, exactly as for a room that does not exist.

.. http:post:: /rooms/private

   Create a private room. Shares the ``create_channel`` rate limit.

   **Requires authentication.**

   :<json string name: Up to 40 characters.
   :<json array members: Usernames. The creator is always a member.
   :>json int id: Room ID.
   :>json string name: The name, with runs of whitespace collapsed.
   :>json string channel: ``private-room:<id>``.
   :status 400: Missing or overlong ``name``.
   :status 404: Voice rooms are turned off.
   :status 429: Too many rooms and channels created.

.. http:post:: /rooms/private/(int:room_id)/join

   Join a private room. Answers as ``POST /rooms/join`` does.

   **Requires authentication.**

   :status 404: Not a member, or no such room.
   :status 409: The room is full.

.. http:post:: /rooms/private/(int:room_id)/rename

   Rename a private room.

   **Requires authentication.**

   :<json string name: Up to 40 characters.
   :status 400: Missing or overlong ``name``.
   :status 404: Not a member, or no such room.

.. http:post:: /rooms/private/(int:room_id)/members

   Add people to a private room.

   **Requires authentication.**

   :<json array members: Usernames. Existing members are left alone.
   :status 400: None of them has an account.
   :status 404: Not a member, or no such room.

.. http:post:: /rooms/private/(int:room_id)/leave

   Give up membership, and leave the room's call if on it. The room is deleted
   with its last member.

   **Requires authentication.**

   :status 404: Not a member, or no such room.

Meetings
--------

A meeting is a link that anyone with an account can join by. The link lasts
until it expires or is revoked; the call held there is an ordinary call whose
channel is ``meeting:<id>``. Unknown, expired and revoked tokens all return the
same ``404``, as does every link while ``meetings_enabled`` is ``false``.

.. http:post:: /meetings

   Create a meeting. Rate limited per user (``create_meeting``).

   **Requires authentication.**

   :<json string title: Up to 80 characters.
   :<json int expires_in_hours: ``1``, ``24`` (the default) or ``168``.
   :>json int id: Meeting ID.
   :>json string token: The link is ``<origin>/meet/<token>``.
   :>json string title: The title, with runs of whitespace collapsed.
   :>json float created_ts: Unix timestamp.
   :>json float expires_ts: Unix timestamp.
   :status 400: Missing or invalid ``title`` or ``expires_in_hours``.
   :status 404: Meetings are turned off.
   :status 429: Too many meetings created.

.. http:get:: /meetings

   List the caller's own meetings that can still be joined, newest first.

   **Requires authentication.**

   :>json array: Meetings, as ``POST /meetings`` returns them.

.. http:post:: /meetings/(int:meeting_id)/revoke

   Stop the link from admitting anybody else. People already in the call stay.

   **Requires authentication.**

   :status 403: The caller did not create the meeting.
   :status 404: No such meeting.

.. http:get:: /meet/(token)

   Open the app with a prompt to join. Changes nothing. A signed-out visitor is
   sent to ``/login`` and returned here after signing in or signing up, provided
   that takes less than 15 minutes.

   :status 404: The link is not valid.

.. http:post:: /meet/(token)/join

   Join the meeting's call, starting one if nobody is there. Nothing rings.

   **Requires authentication.**

   :>json string call_id: UUID of the call.
   :>json string channel: ``meeting:<id>``.
   :>json string title: The meeting's title.
   :>json array participants: Usernames now on the call.
   :>json int last_signal_id: Where to start polling for signals.
   :status 404: The link is not valid.
   :status 409: The meeting is full (``meeting_max_participants``).

Files
-----

.. http:get:: /files/(filename)

   Serve an uploaded file. Images are served inline; all other file types are
   served as attachments (download) with the original filename restored.

   **Requires authentication.**

   :param filename: UUID-based stored filename (as stored in the database).
   :resheader Content-Type: Inferred from the file extension.
   :status 404: File not found.

Link Previews
-------------

.. http:get:: /preview_image/(token)

   The picture of a link preview card, fetched by the server. ``/link_preview``
   returns this address in ``image``; *token* is the original address, signed,
   so the endpoint cannot be used to fetch anything else. PNG, JPEG, GIF and
   WebP images up to 4 MB are served.

   **Requires authentication.**

   :status 200: The image.
   :status 404: The token is not genuine, or the image could not be fetched.

.. http:get:: /link_preview

   Fetch a link preview card for a URL.

   **Requires authentication.**

   :query string url: Fully-qualified URL to preview.
   :>json object: Preview data. Shape depends on the type:

   **Code preview (Bitbucket):**

   .. code-block:: json

      {
          "type": "code",
          "filename": "chat.py",
          "filepath": "src/minimost/chat.py",
          "language": "py",
          "first_line_num": 1,
          "highlight_start": 50,
          "highlight_end": 60,
          "code": "...",
          "total_lines": 616,
          "url": "https://bitbucket.org/..."
      }

   **OpenGraph preview:**

   .. code-block:: json

      {
          "type": "og",
          "title": "Page Title",
          "description": "Page description...",
          "image": "https://example.com/image.png",
          "domain": "example.com",
          "url": "https://example.com/page"
      }

   **No preview available:**

   .. code-block:: json

      {}
