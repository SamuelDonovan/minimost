Frontend Architecture
=====================

MiniMost's chat interface is a **single-page application (SPA)** implemented
in vanilla JavaScript — no framework, no build step, no bundler.

This page documents the client-side architecture for developers who need to
understand or modify the frontend behaviour.

Page Structure
--------------

The rendered HTML has three main regions:

.. code-block:: text

    ┌──────────────────────────────────────────────────────────────┐
    │  Sidebar (220–260px)        │  Main Content (flex: 1)        │
    │  ─────────────────────────  │  ───────────────────────────── │
    │  Public Channels            │  Topbar                        │
    │  ● general          [3]     │                                │
    │  ● software                 │  Chat Area (scrollable)        │
    │  ● off-topic                │  ── Date divider ──            │
    │                             │  alice  12:34                  │
    │  Private Channels           │  Hello, world!                 │
    │  ● minimost-enjoyers [5]    │                                │
    │  ● software                 │  bob  12:35                    │
    │                             │  👋 Hello!                     │
    │  Direct Messages            │                                │
    │  ● bob              [1]     │                                │
    │  ● charlie                  │  Typing indicator              │
    │                             │  ───────────────────────────── │
    │                             │  [  Type a message...      ]   │
    │                             │  [ 📎 ] [ ▶ Send ]             │
    └──────────────────────────────────────────────────────────────┘
   

Client-side State
-----------------

Key JavaScript variables maintained in the module scope:

.. list-table::
   :header-rows: 1
   :widths: 25 75

   * - Variable
     - Purpose
   * - ``channel``
     - The currently active channel or DM identifier string.
   * - ``lastTs``
     - Timestamp of the last message received; used as the ``after``
       parameter for incremental polling.
   * - ``unread``
     - ``Set`` of message IDs considered unread in the current view.
   * - ``seen``
     - ``Set`` of message IDs already rendered (deduplication guard).
   * - ``CURRENT_USER``
     - Injected from the Jinja2 template: ``{{ session.user }}``.
   * - ``notifMuted``
     - Boolean from the account's ``notifMuted`` preference (see
       :ref:`preferences`); follows the user across machines.
   * - ``notifSound``
     - Id of the chosen new-message sound, from the account's
       ``notifSound`` preference. An id the Settings picker no longer
       offers falls back to the first (default) entry.
   * - ``currentPresence``
     - The state most recently sent to ``/presence``.
   * - ``lastActivity``
     - Timestamp of the last observed keyboard/mouse event (for idle detection).
   * - ``idleSent``
     - Boolean flag — prevents sending repeated ``"idle"`` presence updates.
   * - ``ggTimer``
     - Timer handle used to detect the ``gg`` (jump-to-top) double-keypress
       sequence; cleared after the timeout window expires.
   * - ``userColorOverrides``
     - Object mapping username → hex colour string, populated from
       ``GET /user_colors`` on sidebar load.
   * - ``usersWithAvatars``
     - ``Set`` of usernames that have a custom avatar, populated from
       ``GET /user_avatars`` on sidebar load.
   * - ``presenceMapCache``
     - Most recent result of ``GET /online_users``; used to initialise
       presence dots on newly created avatar elements.

Event Stream (chat-events.js)
-----------------------------

Live updates arrive over a single ``EventSource`` connection opened by
``connectEvents()`` (``chat-events.js``) instead of a fleet of ``setInterval``
loops. Each named SSE event carries the same JSON a former poller fetched and is
handed to the same render function, now split out of its old fetcher so both the
one-shot REST load and the push path share it:

.. list-table::
   :header-rows: 1
   :widths: 28 28 44

   * - SSE event
     - Render function
     - Replaces poller
   * - ``messages``
     - ``applyMessages(data, ch)``
     - ``fetchMessages`` (500 ms)
   * - ``typing`` / ``read_receipts``
     - ``applyTyping`` / ``applyReadReceipts``
     - ``fetchTyping`` / ``fetchReadReceipts``
   * - ``online_users`` / ``dms``
     - ``applyOnlineUsers`` / ``applyDMs``
     - ``refreshPresence`` / ``refreshDMs``
   * - ``channel_unreads`` / ``private_channels``
     - ``applyChannelUnreads`` / ``applyPrivateChannels``
     - ``refreshChannels`` / ``refreshPrivateChannels``
   * - ``mentions`` / ``unread_count``
     - ``applyMentions`` / ``applyUnreadCount``
     - ``fetchMentions`` / ``refreshTotalUnreadCount``
   * - ``incoming_calls`` / ``screenshares``
     - ``applyIncomingCalls`` / ``applyScreenShares``
     - ``pollIncomingCalls`` / ``refreshScreenShares``

Most of the fetchers (``fetchMessages``, ``refreshDMs``, …) still exist for
one-shot loads — initial sidebar build and the instant backlog paint on a
channel switch — but are no longer driven on an interval. ``fetchTyping``,
``pollIncomingCalls`` and ``refreshScreenShares`` had no one-shot use and have
been removed: typing, ringing calls and screen shares arrive only over the
stream. ``switchChannel`` reconnects the
stream (``fetchMessages().then(connectEvents)``) so the message cursor and
channel scope follow the user.

Loops that remain on ``setInterval`` (all unrelated to the SSE stream):

.. list-table::
   :header-rows: 1
   :widths: 30 15 55

   * - Function
     - Interval
     - Description
   * - ``_pollCallState()``
     - 3 s
     - During an active call only: diffs the participant list
       (opening/closing ``RTCPeerConnection`` s), tracks who is still ringing,
       detects call end, and reconciles the ``screensharers`` list against the
       video tracks actually being received. Started by ``startCall()`` /
       ``acceptCall()``; stopped by ``_cleanupCall()``.
   * - WebRTC signalling poll (``_pollCallSignals``)
     - 600 ms
     - During an active call only: drains ``/calls/<id>/signals`` and
       dispatches each offer/answer/ICE candidate to the matching peer
       connection (perfect negotiation). Standalone screen shares poll
       ``/screenshare/<id>/signals`` the same way. Call and screen **media**
       travels peer-to-peer and is never polled.
   * - Presence heartbeat
     - 30 s
     - Re-sends the current presence state (flagged ``heartbeat``) to keep
       ``last_seen`` fresh; see ``POST /presence``. The server counts a user
       silent for 180 s as offline.
   * - Idle check
     - 5 s
     - Compares ``Date.now() - lastActivity`` to 5 minutes; sends
       ``"idle"`` if exceeded.

Message Rendering
-----------------

``fetchMessages()`` is the heart of the client. On each call it:

1. Calls ``GET /messages/<channel>?after=<lastTs>``.
2. For each returned message:

   - **New message** (``!seen.has(id)``): creates a DOM element and
     appends it to the chat area. Inserts date-divider banners when the
     date changes between messages.
   - **Updated message** (``seen.has(id)``, ``edited`` or ``reactions``
     changed): finds the existing DOM element and patches the content.
   - **Deleted message**: replaces the message content with a
     ``[message deleted]`` tombstone and hides action buttons.

3. Updates ``lastTs`` to the highest ``ts`` value seen.
4. Scrolls to the bottom if the user was already at the bottom before the
   update.
5. Triggers desktop and sound notifications for new messages when the tab
   is hidden, and for ``@mentions`` of the current user even when the tab is
   focused (see :ref:`mentions`).

Message DOM Structure
~~~~~~~~~~~~~~~~~~~~~

Each message is rendered as:

.. code-block:: html

    <div class="msg" data-id="42" data-ts="1716000000.123" data-sender="alice">
      <div class="msg-header">
        <span class="user">alice</span>
        <span class="time">12:34</span>
        <div class="msg-actions">
          <!-- Reply, Edit, Delete buttons (conditionally shown) -->
        </div>
      </div>
      <div class="text">Hello, world!</div>
      <!-- OR for images: -->
      <img class="chat-image" src="/files/uuid.jpg" loading="lazy">
      <!-- Optional: -->
      <div class="reply-quote">...</div>
      <div class="reactions">...</div>
      <div class="link-preview">...</div>
      <div class="read-receipt">✓ Read by alice, bob</div>
    </div>

Long Messages (chat-collapse.js)
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~

A message whose ``.text`` is taller than 400 px (with 100 px of slack, so a
message just over the limit is left alone) is clipped to 400 px with a fade
and gets a **Show more** / **Show less** button directly after the ``.text``
div. Only the text is clipped; attachments, previews and reactions stay
visible.

* ``observeMsgCollapse(rows)`` measures the rows just inserted or re-rendered
  (called from ``applyMessages`` and ``prependMessages``) synchronously, so a
  row never paints at full height and moves the scroll position. A
  ``ResizeObserver`` then re-measures when the width changes or the content
  reflows.
* ``updateMsgCollapse(textDiv)`` re-measures after an edit starts, is
  cancelled or is saved. The edit box itself is never clipped.
* Which messages the reader has expanded is kept by element id, so a
  re-render caused by a reaction or a remote edit does not close the message
  again.
* Collapsing a message adjusts ``#chat``'s ``scrollTop`` so the toggle stays
  at the same place on screen.

Text Formatting
---------------

``formatText(text)`` converts a subset of Markdown to HTML. A marker counts only where
it hugs the words it is around, so ``2 * 3 * 4`` and ``/usr/*/lib`` stay as they
are, and nothing inside code or an address is changed:

.. list-table::
   :header-rows: 1
   :widths: 30 20 50

   * - Input
     - Output
     - Notes
   * - ``**text**``
     - ``<strong>text</strong>``
     - Bold
   * - ``*text*``
     - ``<em>text</em>``
     - Italic
   * - ``__text__``
     - ``<u>text</u>``
     - Underline (non-standard Markdown extension)
   * - ``~~text~~``
     - ``<s>text</s>``
     - Strikethrough
   * - ``https://...``
     - ``<a href="...">...</a>``
     - Auto-linked URLs (``http`` and ``https`` only)
   * - ``[text](https://...)``
     - ``<a href="..." title="...">text</a>``
     - ``http`` and ``https`` only. Left as typed if *text* is itself an
       address, since it could claim to lead somewhere else.
   * - ``# text``
     - ``<div class="msg-heading msg-heading-1">``
     - Heading, one to three ``#``. The space is required, so ``#general``
       stays text.
   * - ``| a | b |`` over ``|---|--:|``
     - ``<table class="msg-table">``
     - Table with a header row; colons in the second row set the alignment and
       ``\|`` is a literal bar.
   * - ``@username``
     - ``<span class="mention">@username</span>``
     - Mention pill, rendered only for known users, ``@everyone`` and ``@here`` (see
       :ref:`mentions`). Applied after link auto-linking so URLs containing
       ``@`` are left untouched.

All text is HTML-escaped before formatting is applied to prevent XSS.

Keyboard Shortcuts
------------------

See :doc:`keyboard_shortcuts` for the complete reference.

Global keyboard events are handled by ``userInput(e)``. Notable
implementation details:

- ``Ctrl+B/I/U/S`` — format shortcuts wrap the selected text or toggle
  prefix/suffix markers at the cursor position.
- Navigation shortcuts (``j/k/d/u``) scroll the ``.messages`` container by a
  fixed number of pixels; ``G`` jumps to the bottom.
- ``gg`` is a real chord: the first ``g`` arms a 500 ms timer and the second
  jumps to the top. Any other key in between abandons it, so a stray ``g``
  while reading scrollback no longer throws you to the oldest message.
- ``Ctrl+J`` — go to the next channel by finding the current one's index in the
  sidebar.  ``Ctrl+K`` and ``Alt+↑/↓`` are handled in ``chat-palette.js``, in the
  capture phase so that they also work while typing.

Jump to…
--------

``chat-palette.js`` is the ``Ctrl+K`` box.  It has no index of its own: each time
the query changes, ``paletteMatches()`` collects the conversations in the sidebar,
the people in ``allUsers``, ``voiceRooms`` and ``PALETTE_ACTIONS``, and ranks them
with ``fuzzySearch()``, names that start with the query first.  The last row
always searches messages for it.  With no query it lists unread conversations and
then ``recentChannels()``, which ``chat-drafts.js`` keeps in ``localStorage`` and
clears on sign-out.

Automatic Links
---------------

``_autoLink()`` runs last in ``_formatInline()``, on the text outside tags, links
and inline code.  ``#name`` links to a public channel of that name, and the
patterns of the ``auto_links`` setting link to its addresses.  A pattern the
browser cannot compile is logged to the console and skipped.  These links get no
preview, since a ticket number is usually behind a login.

Pasted Code
-----------

``chat-paste.js`` lets a paste go in unchanged, and when ``looksLikeCode()`` says
so offers to wrap it in a code block, with the language from
``guessCodeLanguage()``.  Both look at no more than the first 200 lines.  The
offer goes away once the pasted text has been sent, deleted or edited.

Code blocks of five lines or more have line numbers.  Clicking one copies a link
to that line, ``/m/<id>#L12``, or ``#b2L12`` in a message's second block.
``revealLine()`` in ``chat-links.js`` finds the line once the message is shown.

Reactions
---------

The emoji reaction system uses 477 reactions defined in the ``REACTIONS``
array inside ``chat.html``. Each entry carries a ``name``, ``label``, and
``emoji`` (Unicode character). The ``REACTION_EMOJI`` lookup map (built
from the array) provides O(1) name-to-character access. The workflow:

1. User clicks the ``😊`` button on a message (or hovers to reveal it).
2. ``openReactionPicker(msgId)`` renders a modal grid of all available emoji.
3. User clicks an emoji in the picker; ``pickerReact(name)`` is called.
4. ``toggleReaction(msgId, name)`` POSTs to ``/react/<msgId>``.
5. The server response contains the updated reactions map.
6. ``buildReactionsHtml(msgId, reactions)`` re-renders the reaction chips
   below the message.

Each reaction chip shows the emoji character and a count. Hovering reveals a
tooltip with the list of reactor usernames.

Polls
-----

``pollHtml()`` in ``chat-polls.js`` draws the card under a poll's question. When
the message is rendered again, ``keepPollCard()`` keeps the card's element, so
that an option being typed survives somebody else's vote. The bars are
``<progress>`` elements, as the security policy forbids a width in a ``style``
attribute.

A vote shows at once. Until it is saved, ``withMyVotes()`` lays it over what the
server sends, and votes on one poll are saved one request at a time so that quick
clicks arrive in order. If saving fails the card goes back to what it was.

A message starting with ``/poll`` opens the dialog instead of being sent.
``parsePollCommand()`` reads ``/poll "Question" "A" "B"``, and a question with one
option to a line.

Custom Emoji
------------

Custom emoji live in ``chat-emojis.js``, loaded after ``chat-reactions.js``.
The list starts from ``INITIAL_CUSTOM_EMOJIS`` (embedded in the page so the
first render already shows images) and is kept current by the SSE
``custom_emojis`` event through ``applyCustomEmojis()``, which rebuilds the
custom items at the end of both the reaction and composer emoji pickers.

* **In messages** a custom emoji is the text ``:name:``. ``formatText()`` turns
  known shortcodes into ``<img class="custom-emoji">`` as its last step,
  skipping ``<code>`` and ``<a>`` contents and codes inside a word or number
  (``root:x:0:0``, ``10:49:45``), and ``isEmojiOnly()`` counts them
  so a message of only custom emoji is shown large.
* **As reactions** the key is ``:name:``, which never collides with a built-in
  reaction name. ``reactionGlyphHtml()`` draws the image on the chip.
* **Managing** happens in the Custom emoji dialog, opened from "+ Add custom
  emoji" under either picker. Still images are scaled to 128 px in a canvas
  before upload; GIF and WebP are sent as-is to keep animation. Only the
  uploader sees a Delete button.

Message Actions
---------------

Hovering a message (or tapping it on a touch screen) shows its action row.
Only the everyday actions sit in the row itself: **Edit** (on your own
messages), **Reply**, **React** and **More** (``⋯``). The More button calls
``openMsgMenu(msgId, event)`` in ``chat-msg-menu.js``, which opens one shared
menu of labelled items, each saying who it affects:

- **Pin to channel** (everyone sees it) / **Unpin from channel**
- **Bookmark** (only you) / **Remove bookmark**
- **Remind me…** / **Change reminder…**, which opens the reminder menu
- **Copy link**, saying who can open it: "anyone here" for a public channel,
  "members only" for a private channel or DM
- **Mark unread from here**
- **Delete message**, on your own messages only, last and in red

The menu is rebuilt on every open from ``pinsById``, ``bookmarksById`` and
``remindersByMsg``, so its labels always reflect the current state. Arrow keys,
Home and End move between items, and Escape closes it and returns focus to
``⋯``.

Delete keeps its two steps: ``requestDeleteMsg(msgId, event, confirmEl)``
arms the delete for four seconds and turns the menu item into "Click again to
delete"; a second request for the same message deletes it, and Shift+click
deletes straight away. Visual mode's ``d d`` uses the same function with no
item, and a toast instead.

Links to a Message
------------------

``chat-links.js`` holds ``revealMessage(channel, id, ts)``, the jump that search
results, pins, bookmarks, mentions and reminders share, and the message links
built on it. A link is ``<origin>/m/<id>``; the server turns the ID into the
channel and timestamp the jump needs.

- **From outside**, ``GET /m/<id>`` serves the normal page with
  ``PENDING_MESSAGE`` set. ``startConversation()`` then opens that conversation
  *instead of* ``general``, so that two channels are never loading at once, and
  the address bar goes back to ``/``.
- **From inside**, one click handler on ``#chat`` catches plain clicks on
  same-origin ``/m/<number>`` links, asks ``GET /message/<id>/location``, and
  jumps in place. Modified clicks and links to other servers are left alone.

A jump loads at most 20 pages of 100 messages beyond the first, about 2,100
messages back. Past that it says the message is too far back to open, which is
kept apart from its having been deleted and from a request that failed. Message
links are not previewed.

Pinned Messages
---------------

Pinning lives in ``chat-pins.js``. A pin belongs to the **channel**, not to the
user who set it, so the server is the only source of truth here and the module
never mutates its list locally. Every path — pinning, unpinning, or someone else
doing either — ends with the whole list arriving from the server and
``applyPins()`` repainting from it:

1. **Pin to channel** in a message's More menu (or ``p`` in visual mode) calls
   ``togglePin(msgId)``, which POSTs to ``/pin/<msgId>``.
2. The response is the channel's full post-toggle list. Every other viewer gets
   the same payload as the ``pins`` SSE event, so nobody has to poll.
3. ``applyPins(data, forChannel)`` stores it as ``pinnedMessages`` plus a
   ``pinsById`` Map, and drops any payload whose channel is no longer the open
   one — the guard that keeps an in-flight response from a channel the user has
   left off the screen.

Three surfaces render from that one payload:

- **The topbar button** (``#pins-btn``) carries a count and is hidden entirely
  at zero, since a control that can only report emptiness is noise.
- **The dropdown panel** (``#pins-panel``) lists each pin, newest-pinned first;
  clicking a row calls the shared ``revealMessage()`` — the same jump search
  results and mentions use — and each row carries an ``×`` to unpin without
  hunting for the message first.
- **The transcript itself**, via ``paintPinMarkers()``, which toggles the
  ``pinned`` class and inserts a ``Pinned by <user>`` caption into
  ``.msg-content-col``. The caption goes there rather than in the message header
  because a grouped message's header is positioned out to the top-right corner,
  and it is a caption rather than a left border because that slot is already
  taken by ``mentioned`` and ``visual-selected`` — a message can be any
  combination of the three.

``_buildMsgHtml()`` has no view of the pin list, so it emits every message
without a pin caption; the render passes (``applyMessages`` on append,
``prependMessages`` on a history page) hand their new nodes to
``paintPinMarkers()`` afterwards. They pass only the nodes they touched — a full
repaint on every incoming message would walk the whole loaded window to compute a
result that cannot have changed for rows nothing rewrote.

``refreshPins()`` does the first paint on each channel switch and clears the
outgoing channel's pins immediately, so a stale count never lingers while the
request is in flight. The server caps a channel at ``MAX_PINS_PER_CHANNEL`` (50)
and truncates each preview to ``PIN_PREVIEW_CHARS`` (300), which bounds a payload
that is re-pushed to every open stream on the channel whenever it changes.

Bookmarks
---------

Bookmarks live in ``chat-bookmarks.js`` and are the **private** counterpart to
pins: a bookmark belongs to the user who set it, nobody else sees it, and one
list spans every channel. The module follows the same shape as pins — the server
is the source of truth, and ``toggleBookmark()``'s response or the ``bookmarks``
SSE event hands back the whole list for ``applyBookmarks()`` to repaint from —
with these differences:

- The list is not channel-scoped, so ``applyBookmarks()`` takes no channel and
  ``refreshBookmarks()`` runs once at startup rather than on every switch.
- The topbar button (``#bookmarks-btn``) is hidden at zero, like the pins
  button, but stays shown across channel switches while anything is saved.
- Each row names the channel the message is in, using the sidebar's label.

Row previews and the caption above a message's body come from helpers shared
with ``chat-pins.js`` (``savedItemPreviewHtml()``, ``savedItemWhen()`` and
``setMsgCaption()``), and opening either panel closes the other.

**Keeping public and private apart.** The two features look alike, so every
surface says who can see it. Pins use amber and the word *everyone* (panel
header "Shared — everyone in this channel sees these", caption "Pinned by X ·
visible to everyone", toasts "Pinned for everyone in this channel"). Bookmarks
use blue, a lock and the words *only you* (panel header "Private — only you can
see these", caption "Bookmarked · only you can see this", toast "Bookmarked —
only you can see this").

Reminders
---------

Reminders live in ``chat-reminders.js``. **Remind me…** in a message's More
menu calls ``openReminderMenu(msgId, event)``, which shows a menu of
presets from ``reminderPresets()`` (in 20 minutes, in 1 hour, in 3 hours,
tomorrow at 9:00 AM, next Monday at 9:00 AM) and a ``datetime-local`` picker for
any other time. If the message already has a reminder, the menu shows its time
and a "Cancel reminder" button.

Like bookmarks, the server is the source of truth: every route's response and
the ``reminders`` SSE event hand the whole list to ``applyReminders()``, which
repaints the "Reminder … · only you" caption (``paintReminderMarkers()``, in
the bookmark colour).

**Going off.** When an entry arrives with ``due: true``, the tab asks
``POST /reminders/<id>/fire``. Only one tab wins that claim, and it calls
``announceReminder()``: a clickable toast that stays until it is dismissed (``showToast``'s ``onClick``
argument) that jumps to the message, the alert sound unless sounds are muted,
and an OS notification if desktop notifications are on and allowed. Like a
mention, it is shown even while the page is in front, because the user asked for
it. A reminder whose time passed while MiniMost was closed goes off when the
user next opens it.

The tab that won may not be the one in front, so it passes the reminder to the
others over a ``BroadcastChannel``. They show it without the noise, and
dismissing it in one dismisses it in all.

Scheduled messages
------------------

``chat-scheduled.js``. The clock button beside Send calls
``openScheduleMenu(event)``, which offers the same times as the reminder menu
(they share ``renderTimePresets()``, ``readTimeInput()`` and ``showMenuAt()``)
and passes the choice to ``send(when)``.

``applyScheduled()`` takes the list from the ``scheduled`` SSE event and from
every route's response. ``renderScheduled()`` draws the open channel's entries
in ``#scheduled-list`` at the end of ``#chat``: dashed boxes labelled "not sent
yet", with **Change time** and **Cancel**. They are not ``.msg`` elements, so
nothing that acts on messages touches them. The render paths append to
``#chat``, so they call ``placeScheduled()`` to move the list back to the end.

Once sent, a message carries ``scheduled_for`` and ``scheduledMarkerHtml()``
captions it for everyone: "Scheduled message", or "Scheduled by you" to its
sender.

.. _mentions:

Mentions
--------

The ``@``-mention system lives in ``chat-mentions.js`` and has three parts.

**Autocomplete dropdown.** Typing ``@`` in the composer opens a fuzzy-search
dropdown of the current channel's members:

1. ``activeMentionToken()`` inspects the text before the caret and returns the
   ``@token`` being typed (start offset and partial query), or ``null``.
2. ``ensureMentionMembers()`` lazily fetches ``GET /channel_members/<channel>``
   and caches the result per channel. The reserved keyword ``everyone`` is
   always offered alongside the real members.
3. ``refreshMentions()`` ranks candidates with the shared ``fuzzySearch`` and
   renders them (avatar + name, or an ``@`` badge and hint for ``everyone`` and ``here``).
   A capture-phase ``keydown`` handler runs before the send-on-Enter handler so
   ``↑``/``↓`` navigate, ``Enter``/``Tab`` accept, and ``Esc`` closes.
4. ``acceptMention()`` replaces the ``@token`` with ``@username`` (or
   ``@everyone`` / ``@here``) plus a trailing space.

**Pill rendering.** ``applyMentionPills(html)`` (called from ``formatText``)
wraps ``@username`` tokens for known users in ``<span class="mention">`` pills,
using a brighter ``mention-me`` variant for the current user and for
``@everyone`` / ``@here``.
Known users come from a ``GET /users`` fetch at load plus every channel-members
fetch. Tokens preceded by a word character, ``@`` or ``/`` are skipped, so
emails and URLs never become pills.

**Highlighting and notifications.** Mentions are extracted and validated
server-side and returned in each message's ``mentions`` field (a JSON array, or
the ``"@everyone"`` sentinel, stored for both ``@everyone`` and ``@here``).
``isMentioned(m)`` is true when the current user
appears there — or for the ``@everyone`` sentinel on any copy except the
sender's own.
``fetchMessages()`` then:

- toggles the ``mentioned`` CSS class (a highlighted, left-barred message), and
- plays the new-message sound (honoring ``notifMuted``) and fires
  ``notifyMention()`` — a native ``Notification`` honoring ``nativeNotifEnabled``
  and browser permission — **even when the tab is focused**.

A ``mentionNotifyArmed`` flag, reset on page load and channel switch and armed
after the first poll response, suppresses these alerts for the historical
mentions in a channel's initial backlog.

Search
------

The search modal uses two matching strategies:

1. **Server-side search** — ``GET /search_messages?q=<query>`` finds messages
   containing every word of the query, in any order (``"quoted phrases"`` are
   kept whole), case-insensitively, and returns up to 50 results (restricted to
   channels the caller can read). The match is served by a trigram FTS5 index
   over the full message history, so it stays fast as history grows; words
   shorter than three characters are matched with ``LIKE``.

2. **Client-side presentation** — results that contain the words exactly as
   typed come first, then the rest, newest first. ``searchTerms(query)`` splits
   the query the way the server does, and ``findTermIndices(terms, text)``
   gives the positions that ``highlightFuzzyMatch(text, indices)`` wraps in
   ``<mark>`` tags.

``fuzzySearch(query, text)`` is not used for messages; it ranks names in the
people pickers and autocomplete lists.

The search input is debounced (250 ms) to avoid sending a request on every
keypress.

Presence System
---------------

The client tracks three signals to determine presence state:

1. **Visibility** — ``document.addEventListener("visibilitychange", ...)``
   sends ``"hidden"`` when the tab moves to the background and ``"active"``
   when it returns.

2. **Activity** — mousemove and keydown events reset ``lastActivity``. The
   idle-check interval (5 s) compares ``Date.now() - lastActivity`` to
   5 minutes (300,000 ms); if exceeded, ``"idle"`` is sent and ``idleSent``
   is set to prevent repeated idle notifications.

3. **Heartbeat** — every 30 seconds, the current ``currentPresence`` is
   re-sent to keep ``last_seen`` from expiring in ``presence.db``.

Notifications
-------------

Two notification channels are supported:

- **Desktop notifications** — ``sendDesktopNotification(count)`` requests
  permission on first use (browsers require a user gesture for this) and
  sends a ``Notification`` when ``document.hidden`` is true and there are
  unread messages.

- **Sound notifications** — the user's chosen new-message sound is played
  through an ``Audio`` element when a new message arrives and the user has
  not muted notifications. Settings → *Message sound* offers thirty sounds,
  each auditioned as it is selected; the choice and the mute state are saved
  to the account as the ``notifSound`` and ``notifMuted`` preferences (see
  :ref:`preferences`). See :ref:`sound-design` for the full set.

``refreshUnreadIndicators()`` keeps every unread signal on the same grand
total (DMs + public + private channels):

- The window title shows the count, ``(3) MiniMost``, via
  ``updateTitleBadge(count)``.
- The installed app's taskbar icon carries the same count as a badge, via
  ``navigator.setAppBadge`` (Chrome and Edge).
- ``startFaviconFlash()`` alternates the favicon between the normal icon and
  a red dot every second while anything is unread.

**Attention** stands in for the taskbar flash of native apps such as Outlook,
which the web platform cannot trigger. When the unread total rises while the
window is unfocused, ``startAttention()`` blinks the taskbar badge and, in an
installed app, pulses the title bar orange by switching
``<meta name="theme-color">``. Focusing the window again (or reading
everything) calls ``stopAttention()``, which leaves a steady badge. The taskbar
icon itself cannot be recoloured, and after a few minutes minimised the
browser throttles the blink to about once a minute.

.. _sound-design:

Sound Design
------------

MiniMost ships five call sounds in ``src/minimost/static/`` and thirty
new-message sounds in ``src/minimost/static/notifications/``:

.. list-table::
   :header-rows: 1
   :widths: 22 12 66

   * - File
     - Length
     - Played when
   * - ``notifications/<id>.mp3``
     - 0.35–1.80 s
     - A new message arrives (``chat-sidebar.js``) — whichever sound the user
       picked. The default, ``marimba``, is a two-note marimba ding rising a
       perfect fifth, E6 → B6; see the list below for the rest.
   * - ``receiving_call.mp3``
     - 4.20 s
     - Someone is calling you — **loops** until answered or timed out. A warm
       bell arpeggio (A major) played twice per loop.
   * - ``calling.mp3``
     - 4.00 s
     - Your outgoing call is ringing — **loops**. A soft double ringback pulse
       on A4, then a long gap.
   * - ``call_accepted.mp3``
     - 1.20 s
     - Someone answered. A rising perfect fifth, D5 → A5.
   * - ``hang_up.mp3``
     - 1.20 s
     - The call ended. The answer tone inverted: A5 → D5, falling.
   * - ``left_call.mp3``
     - 0.75 s
     - Another participant left a call still in progress. A quiet descending
       blip.

The new-message sounds, in picker order (the default first, then
alphabetical). ``static/notifications/sounds.json`` lists each id and display
name; the server renders the Settings picker from it, so adding a sound needs
no template or JavaScript change.

.. list-table::
   :header-rows: 1
   :widths: 18 82

   * - Name
     - Sound
   * - Marimba
     - The default: a quick two-note marimba ding, up a perfect fifth.
   * - Arpeggio
     - A fast rising C major arpeggio on marimba.
   * - Bloom
     - A soft C major chord that swells in and fades away.
   * - Bongos
     - Two hand-drum hits, high then low, each dipping slightly in pitch.
   * - Bubbles
     - Three rising bloops, each a little higher than the last.
   * - Cascade
     - Four glass notes tumbling down an A major chord.
   * - Chime
     - A small bell rising a major third, C6 → E6.
   * - Chirp
     - Two quick rising bird chirps.
   * - Cuckoo
     - A two-note cuckoo call, falling a major third: E6 → C6.
   * - Doorbell
     - A slow ding-dong, falling a major third: E5 → C5.
   * - Droplet
     - A single water-drop bloop: a quick upward pitch sweep.
   * - Echo
     - One bell note answered by two fading echoes.
   * - Glass
     - One struck wine glass, A6, with a faint E7 above it.
   * - Harp
     - A quick upward harp glissando across a C major pentatonic scale.
   * - Kalimba
     - Three plinked kalimba tines up a G major triad.
   * - Knock
     - Three low knocks on a wooden door.
   * - Music Box
     - A tiny wind-up music box phrase: G6 C7 E7 D7.
   * - Ping
     - One soft, pure high ping on A6.
   * - Pluck
     - A plucked string jumping up an octave, A5 → A6.
   * - Pop
     - A short, round pop: a fast downward pitch drop.
   * - Retro
     - Two square-wave beeps up a fifth, like an old handheld console.
   * - Rise
     - A smooth upward sweep across an octave and a half.
   * - Sonar
     - A single sonar ping that rings out into a long, hollow tail.
   * - Steel Drum
     - Two steel-pan notes up a fifth, D6 → A6.
   * - Tingsha
     - Two small cymbals a hair out of tune, so the ring shimmers as it fades.
   * - Trill
     - A rapid marimba trill between D6 and E6.
   * - Twinkle
     - Three tiny, very high bell notes: C7, G7, E7.
   * - Vibes
     - A rolled Fmaj7 chord on vibraphone, with its tremolo pulse.
   * - Woodblock
     - A knock-knock on a hollow wood block.
   * - Xylophone
     - Two bright xylophone strikes falling a fourth: C7 → G6.

Provenance and licensing
~~~~~~~~~~~~~~~~~~~~~~~~

**The sounds are not sampled from anywhere.** They are synthesised from
scratch by ``tools/gen_sounds.py``, which is committed alongside them. They
are original work created for this project, carry no third-party licence, and
require no attribution — MiniMost can be redistributed and used commercially
without tracking terms for a handful of UI blips. Nothing was downloaded from
a sound library, so there is no external source to credit.

To change a sound, edit its recipe in ``tools/gen_sounds.py`` and re-run it;
do not hand-edit the MP3s, or the script and the shipped audio will disagree::

    pip install numpy      # not a runtime dependency — only needed to regenerate
    python3 tools/gen_sounds.py

``ffmpeg`` must be on ``PATH`` for the WAV → MP3 encode. The script overwrites
every file — and ``notifications/sounds.json`` — in place and prints each
one's length and size. A sound's id is its file stem and the value saved in
users' browsers: renaming one sends anyone who picked it back to the default,
whereas its display name can change freely.

How they are built
~~~~~~~~~~~~~~~~~~

Each note is additive synthesis: a few sine partials, each with its own
amplitude and its own decay rate. Partials that fade faster than the
fundamental are what make the ear hear a struck object instead of a beep, and
their frequency ratios are what separate "wooden" from "metallic" — the
``MARIMBA`` timbre puts overtones near 4x and 10x the fundamental, the ``BELL``
timbre uses a nearly-harmonic stack with an inharmonic 2.76x partial. A short
synthetic reverb sits behind each sound.

Two details matter for correctness rather than taste:

- **Loop seams.** Every MP3 carries roughly 26 ms of encoder padding that
  ``<audio loop>`` does not splice out. The two looping ring sounds therefore
  start and end in silence, with the phrase faded to zero well before the
  seam, so the gap falls in silence and cannot be heard.

- **Clicks.** Notes are faded in over a few milliseconds and every file is
  faded out at its tail. Switching a waveform on or cutting it off mid-decay
  is a step change, and a step change is heard as a click.

Loudness is set **only** in the generator — each recipe normalises to the peak
it should actually play at, and the client never adjusts ``volume``. Splitting
level between the audio files and the JavaScript is how a set of sounds drifts
out of balance. The relative levels are deliberate: the incoming ring is the
loudest (it has to carry across a room), a new message is noticeable, and the
in-call cues are quiet enough not to startle someone mid-sentence.

The new-message sounds are the exception that proves the rule: they are
alternatives for one alert, so they should all play at *one* level. Peak level
is a poor guide to that — a pop is nearly all transient, a bell nearly all
sustain — so every choice after the default is scaled to match the default's
momentary loudness (the RMS of its loudest 400 ms), capped so nothing peaks
above 0.95.

File Upload
-----------

Three input methods are supported for image attachments:

1. **File picker** — clicking the ``📎`` button opens a file input.
2. **Drag and drop** — files dragged onto the message input area are
   captured by ``dragover`` and ``drop`` event listeners.
3. **Clipboard paste** — ``paste`` events on the input box check
   ``event.clipboardData.items`` for image data.

Files are accumulated in the ``pendingFiles`` array. ``addFiles(files)``
renders thumbnail previews above the input. On send, files are submitted
as a ``multipart/form-data`` body using ``FormData``. Whether a file is
shown as an image is decided by its extension (``IMAGE_FILE_RE``), the same
rule the server uses.

While a send is on its way, ``sendInFlight`` holds its channel and
``applySendingState()`` shows a spinner and "Sending…" on the Send button.
A message of only text leaves the box at once, so the next one can be typed
meanwhile; pressing Enter on it sends it as soon as the first is through. If the
server refuses the first, ``putBack()`` returns it to the box, ahead of anything
typed since. With attachments, further clicks on Send or presses of Enter are
ignored until the server answers, so a slow upload (a large GIF, say) cannot be
posted twice. The conversation's text box, attach button and previews are locked
meanwhile, so what was sent is exactly what gets cleared on success. If the user switches
to another conversation mid-send, that one stays editable, and the sent
message is dropped from the old conversation's saved draft once the server
confirms it.

Editing Text by Script
----------------------

``replaceText()`` in ``chat-text.js`` is how formatting, mentions, emoji and code
blocks change a text box. It goes through ``execCommand("insertText")``, so that
``Ctrl+Z`` undoes them; assigning to ``.value`` would clear the undo history.

Top Bar on Phones
-----------------

Below 600 px the bar keeps the menu, name, bell, call, search and account. The
**More** button (``toggleTopbarMore()``) opens a second row with the members,
pins, bookmarks, screen sharing and renaming. Switching conversation closes it.

Drafts
------

``channelDrafts`` holds what is unsent in each conversation: text, attachments
and reply target. ``chat-drafts.js`` copies the text and reply target to
``localStorage`` when typing pauses and when the page closes, so they survive a
reload. Attachments cannot be stored there and are lost. The open conversation
is remembered too, and ``openStartupChannel()`` returns to it if it still
exists.

The keys include the username, and ``forgetDrafts()`` removes them on sign-out,
when the session is revoked and when the account is deleted, so the next person
at a shared computer does not find them.

``localStorage`` is shared by every open tab. ``syncStoredDraft()`` takes over what
another tab stored when a conversation is opened, and a tab stores its box only
after the text in it has changed, so an idle tab does not erase a draft.

An edit that is open when its conversation is left is kept in ``keptEdits`` and
opens again with the message. It does not survive a reload.

Unsent Messages
---------------

When a send gets no answer, ``chat-outbox.js`` takes the message over. It is
shown at the bottom of its conversation as not sent, with **Try now** and
**Cancel**, and is posted again when the connection returns, in the order
written.

* Each message has an id made up by the browser (``client_id``). The server
  ignores an id it has already posted, so a message that did arrive, but whose
  answer was lost, is not posted twice.
* Text is kept in ``localStorage`` and survives a reload. Attachments do not,
  so the browser asks before leaving the page while one is waiting.
* A message found after a reload that is over an hour old waits for the user to
  press **Send now**.
* If the server refuses a message, the reason is shown and nothing is retried.
* Scheduled messages are not queued: their time may pass before the connection
  is back.
* A conversation that cannot be loaded says so and still lists what is waiting
  in it (``showLoadFailed()``).
* All tabs share the queue and follow each other's changes through the
  ``storage`` event, so a message cancelled in one is not sent by another.

New Messages Line
-----------------

``unreadBoundaryTs`` places the "New messages" line. On opening a conversation
it is the user's read watermark, and ``settleUnreadBoundary()`` drops it if
nothing turned out to be unread. After that the line appears only for messages
that arrive while the page is hidden or not focused
(``noteArrivedWhileAway()``), and sending a message removes it.

Emoji Font
----------

``static/fonts/TwemojiMozilla.woff2`` is the last font in ``--font-ui``
and ``--font-mono``. Browsers fetch it, from the MiniMost server, only when a
page has an emoji that no installed font can draw. ``chat-emojis.js`` then has
the page draw its text again, as Chrome would leave the emoji already on screen
as empty boxes. The font predates Unicode 15, so three emoji in the picker (jellyfish,
shaking face and pink heart) are missing from it.

Link Previews
-------------

After rendering a message containing a URL, ``attachPreview(msgEl)`` is
called asynchronously:

1. Extracts the first URL from the message text.
2. Calls ``GET /link_preview?url=<url>``.
3. If ``type === "og"``, ``_previewOgEl(data)`` renders an OpenGraph card. Its
   picture comes from ``GET /preview_image/<token>``, not the other site.
4. If ``type === "code"``, ``_previewCodeEl(data)`` renders a code block
   with ``_syntaxHighlight(text, ext)`` applied.

``_syntaxHighlight`` uses regex-based rules for these languages:
``python``, ``js``, ``c``, ``sh``, ``make``, ``cmake``, ``vhdl``,
``verilog``, ``java``, ``go``, ``rust``, ``diff``.

Avatar System
-------------

Every user has a circular avatar shown in three places: the DM sidebar entry,
the private channel hover tooltip, and the channel member list modal.

``makeAvatarWrap(username, size, channelKey)`` creates the DOM structure:

.. code-block:: text

    div.avatar-wrap  (position: relative; width/height set inline)
    ├── div.avatar   (border-radius: 50%; overflow: hidden)
    │   ├── img.avatar-img     (if the user has a custom avatar)
    │   └── div.avatar-initials (fallback — first two letters of username)
    └── span.avatar-presence   (presence dot, position: absolute, bottom-right)

The presence dot carries a ``data-username`` attribute. ``refreshPresence()``
queries ``document.querySelectorAll(".avatar-presence[data-username]")`` once
and updates every dot from the cached presence map in a single pass.

When a user uploads a custom avatar the image is resized **client-side** using
the Canvas API before the upload request is sent:

1. The selected file is drawn into a ``<canvas>`` element.
2. The canvas is centre-cropped to a square and scaled to 128 × 128 px.
3. ``canvas.toBlob("image/jpeg", 0.88)`` produces the compressed image.
4. The blob is sent to ``POST /avatar`` as ``multipart/form-data``.

This means no server-side image library is required — the server stores
whatever JPEG the client sends.

Click handlers and hidden elements (chat-actions.js)
----------------------------------------------------

The Content-Security-Policy forbids inline event handlers and ``style``
attributes, so markup states what it wants in data attributes and
``chat-actions.js`` acts on them:

- ``data-on-click="name"`` on a button in ``chat.html`` calls the entry of that
  name in ``CLICK_ACTIONS``.
- ``data-msg-action="name"`` with ``data-target-id`` does the same for controls
  inside messages, through ``MSG_ACTIONS`` and a single listener.
- ``data-fallback`` on an image says what replaces it if it fails to load.
- ``data-name-color`` holds a username's colour; ``paintNameColors(root)``
  applies it and must be called after inserting such markup.
- ``data-start-hidden`` hides an element until a script shows it through
  ``style.display``.

Setting ``element.style`` from a script is still allowed. An inline
``<script>`` or ``<style>`` element needs ``nonce="{{ csp_nonce() }}"``.

Overlays (chat-modals.js)
-------------------------

Every overlay in the app — Account, Settings, Members, New message, create/rename
private channel, and Help — is shown and hidden through one pair of functions
in ``chat-modals.js``:

.. code-block:: javascript

   openModal(el, { display, label, focus });
   closeModal(el);

``openModal`` sets ``role="dialog"`` and ``aria-modal="true"``, applies the
overlay's display value, records the element that had focus, and moves focus
inside. Where a dialog opens onto a field the caller passes it as ``focus``;
otherwise focus lands on the dialog's ``.modal-close-x`` button rather than
whatever comes first in the markup — in Account that would be **Sign out**.

``closeModal`` hides the element and hands focus back to whatever opened it,
but only if focus is still inside the dialog: if the user clicked elsewhere
first, pulling focus back would be the surprise. When the opener is gone, or
nothing held focus to begin with, focus falls to the message list.

Open dialogs are tracked on a stack, and one document-level ``keydown``
listener keeps ``Tab`` cycling inside the top-most one. Containment stands
down while an autocomplete list is open inside the dialog, since those fields
use ``Tab`` to accept the highlighted suggestion.

Help Dialog
~~~~~~~~~~~

The help overlay is a scrolling reference of thirteen sections, so it carries
a filter box and a jump list. ``filterHelp(query)`` hides every ``<li>`` that
does not match and then any section left empty; a section whose *heading*
matches keeps all its entries, so filtering for "calls" yields the whole Calls
section rather than one stray line. The jump list is built once from the
section headings themselves (``_buildHelpToc``), so adding a ``.help-sect`` to
the template is all it takes for a new pill to appear.

Settings Modal
--------------

The settings cog button (top-right, next to Logout) opens a modal with two
sections:

**Name colour** — a row of colour swatches plus a hex preview chip. Clicking a
swatch immediately updates ``userColorOverrides[CURRENT_USER]`` in memory and
re-renders the current user's name in the sidebar so the change is visible
before saving. The chosen colour is written to ``POST /settings`` on save.

**Avatar** — shows a 64 × 64 preview of the current avatar (initials or
uploaded image). The user can pick a new image file; ``_resizeImage()`` runs
the Canvas resize pipeline and stores the resulting blob in
``_pendingAvatarBlob``. A "Remove" button sets the ``_removeAvatar`` flag.
On save, the pending upload/delete is executed before the colour setting is
saved.

DM Sidebar Close Button
-----------------------

Each DM entry in the sidebar has a ``×`` close button that appears on hover.
Clicking it calls ``closeDm(channelName)``, which posts to ``POST /dms/close``
and removes the entry from the DOM. The conversation is not deleted — it
reappears as soon as a new message arrives in that thread.

Private Channel Leave
---------------------

The private channel controls bar (shown when a private channel is active)
includes a **Leave** button. Clicking it calls ``leaveChannel()``, which posts
to ``POST /private_channels/<id>/leave``. On success the channel is removed
from the sidebar and the client switches to the first available channel. A
system message is written to the channel informing remaining members that the
user has left.

DM Modal
--------

The "New message" dialog (``chat-dm.js``) is a people picker:

1. It opens on a list of everyone (loaded from ``/users``), each with their
   avatar, presence dot and status; people who are online come first.
2. Typing filters the list with ``fuzzySearch``; arrow keys move, and Enter or
   Tab picks the highlighted person.
3. Each pick becomes a chip in the search field; Backspace in an empty field
   removes the last one. Several picks make a group DM. A comma-separated list
   of names typed or pasted into the field also works.
4. With the field empty, Enter (or the Start button) opens the conversation:
   the channel name of :func:`minimost.chat.normalize_dm` is computed
   client-side and the user is switched to it.

Calling
-------

Voice calls (audio only) are initiated from a phone icon displayed in the
topbar when the active channel is a DM or private channel.  Calls support
any number of participants; any member of an active call can invite additional
registered users.  Media travels **peer-to-peer over WebRTC**
(``RTCPeerConnection``); the server only relays signalling and runs a bundled
STUN server for LAN ICE (see :doc:`architecture`).

**ICE configuration:**

``RTC_CONFIG`` points ICE at the app's own STUN server using the page's
hostname (``stun:<location.hostname>:<STUN_PORT>``, injected into the template
as ``STUN_PORT``).  No public STUN/TURN servers are used, so calls work on an
air-gapped LAN.  ``_logPeerState()`` logs the ICE connection state to the
console and, on failure, hints at the likely cause (e.g. unreachable STUN UDP
port or peers on different subnets).

**Caller flow:**

1. The microphone is acquired via ``getUserMedia`` *before* the call is
   created on the server.  This ensures the call is never created and then
   immediately abandoned due to a permission denial or browser timeout.
2. ``startCall()`` posts ``{ channel }`` to ``POST /calls/initiate`` and
   receives a ``call_id``.
3. A call panel appears; ``callingAudio`` (``calling.mp3``) loops while
   waiting for the first participant to answer.
4. A 30-second ``setTimeout`` (``ringTimeoutId``) is armed; if nobody
   answers in time, ``_handleRingTimeout()`` posts ``POST /calls/<id>/end``
   and shows "No answer" before cleaning up.
5. ``_startCallStatePolling()`` polls ``GET /calls/<id>/state`` every 3
   seconds.  When ``state === "active"`` the ring timeout is cleared and
   ``call_accepted.mp3`` plays.
6. ``_startCallSignaling()`` begins a 600 ms poll of
   ``GET /calls/<id>/signals``.  As participants are seen as ``accepted`` (via
   the state poll) or a signal arrives from them, a ``RTCPeerConnection`` is
   created, the local microphone track is added, and offers/answers/ICE
   candidates are exchanged through ``POST /calls/<id>/signal``.

**Callee / invite flow:**

1. The SSE ``incoming_calls`` event delivers the ``GET /calls/incoming``
   payload to ``applyIncomingCalls()`` whenever it changes.  The payload holds
   both fresh ringing calls *and* active-call invitations (a pending
   participant row on an active call).
2. When a call is returned, ``openIncomingCallUI(callData)`` shows an overlay
   with the caller's name and Accept / Decline buttons; ``receiving_call.mp3``
   loops.  The client-side ring timeout is always the full ``RING_TIMEOUT_MS``
   (30 seconds) regardless of how long the call has been ringing on the server,
   so invited users always get the full window.
3. Accepting posts to ``POST /calls/<id>/accept``; declining posts to
   ``POST /calls/<id>/reject``.

**Group call — state polling and participant diffing:**

``_pollCallState()`` is the engine that keeps the call panel in sync with
server state.  On every tick it:

1. Checks the overall call state.  ``"ended"`` or ``"rejected"`` triggers
   ``_cleanupCall()`` and plays ``hang_up.mp3``.
2. Diffs the accepted participant list against ``remoteParticipants`` (a
   ``Map<username, state>``).  New accepted participants get a tile added via
   ``_addRemoteParticipant()``; departed participants are removed via
   ``_removeRemoteParticipant()``, which also plays ``left_call.mp3`` while
   the call is still active.
3. Reads ``screenshare_user`` from the response and triggers screen-receive
   transitions (see below).

**Peer connections, remote audio, and voice activity detection:**

Each remote participant has one ``RTCPeerConnection`` (stored on its
``remoteParticipants`` entry) negotiated with the perfect-negotiation pattern
(``polite = CURRENT_USER < username`` to break offer glare):

- The remote audio track arrives via the connection's ``ontrack`` event and is
  attached to a hidden ``<audio>`` element for playback.
- An ``AnalyserNode`` tapped off that remote stream drives a 100 ms VAD
  interval that toggles the ``speaking`` CSS class on the participant's tile
  ring.

**Local microphone meter:**

``_startMicLevelMeter()`` taps the local ``getUserMedia`` track through its own
``AudioContext`` + ``AnalyserNode`` and updates the ``#call-mic-level`` fill on
the mute button every 50 ms, giving the user immediate "my mic works" feedback
(independent of the WebRTC connection).  It resumes a suspended ``AudioContext``
(and retries on the next gesture) and logs the chosen input device's
``label``/``muted``/``readyState`` to aid debugging silent-microphone issues.

**Tiles, spotlight and grid:**

``_renderCall()`` is the single render pass for the call surface.  It derives
the tiles that should exist right now — one per participant (including
yourself), one per invitee still ringing, and one per active screen share —
creates the missing ones with ``_createTile()``, refreshes the rest with
``_updateTile()``, and drops the ones whose subject has gone.

Each tile is then placed either on the **spotlight** (``#call-stage``) or in
the **grid** (``#call-participants-grid``), which becomes a filmstrip beside
the spotlight when ``#call-panel`` carries ``has-stage``.  Tiles are cached in
``callTiles`` and moved with ``appendChild`` rather than rebuilt, so a
``<video>`` never loses its stream to a re-render.

``_stageKey()`` picks the spotlight: an explicit pin wins, then the newest
screen share, then nothing.  ``cycleCallLayout()`` steps ``callLayout``
through ``auto`` → ``grid`` → ``stage``, and ``togglePinTile()`` pins the tile
the user clicked, so a share starting later cannot yank the view away.

The grid itself is ``repeat(auto-fit, minmax(230px, 1fr))``, so it reflows
from one large tile to a dense grid as people join without any JS.

``toggleCallMinimized()`` docks the whole panel into a corner card
(``.minimized``) — same DOM, different box — so the channel stays usable
during a call.

**Inviting participants during a call:**

The "Add person" button in the call controls bar opens a panel with a fuzzy-
search input (backed by ``fuzzySearch`` / ``highlightFuzzyMatch``) that lists
all registered users not already in the call.  Clicking a name posts to
``POST /calls/<id>/invite``, which adds a ``call_participants`` row with
``state = 'pending'``.  The invited user sees the standard incoming-call
notification; the call is already active so they join immediately on accept.
Somebody who does not answer within 30 seconds is listed again and can be invited
once more.

**One tab at a time:**

Joining a call again, from another tab or device, moves it there. The page that
was on it notices through a ``BroadcastChannel``, or through its own ``joined_ts``
having changed in ``/calls/<id>/state``, and closes the call without hanging up
(``_yieldCall()``).

**Leave vs. end:**

Clicking the hang-up button calls ``endCall()``, which posts to
``POST /calls/<id>/end``.  The server marks the participant as ``'left'`` and
only transitions the overall call to ``'ended'`` if no other accepted
participants remain.  Participants still in the call detect the departure on
their next ``_pollCallState`` tick (the departed user's entry changes to
``state: "left"``), remove their tile, and play ``left_call.mp3``.

**In-call screen sharing flow:**

Screen sharing is available during an active call.  Only one participant may
share at a time; the server tracks the current sharer in the ``screenshare_user``
column of the ``calls`` table.

1. ``toggleScreenShare()`` is invoked directly by the button's click
   handler.  ``navigator.mediaDevices.getDisplayMedia()`` is called
   immediately — without any intermediate async calls — so the browser's
   user-gesture activation token is preserved.
2. The display video track is added to every existing ``RTCPeerConnection``
   via ``addTrack()``, which triggers renegotiation (perfect negotiation).
   ``POST /calls/<id>/screenshare`` records the sharer in
   ``call_participants.sharing``.  Sharing is per participant, so any number
   of people can share at the same time.
3. On the receiver side the new video track arrives via ``ontrack`` and
   becomes that peer's screen tile, which takes the spotlight unless the user
   has pinned something else.  ``_pollCallState()`` reconciles the server's
   ``screensharers`` list against the tracks actually being received, as a
   backup for a share that stops without its track events arriving.
4. Stopping (button, native "stop sharing", or leaving) removes the track
   (renegotiating) and clears the ``sharing`` flag; the receiver drops the
   tile on the track's ``ended``/``mute`` event.

**Standalone screen sharing (outside a call):**

The topbar share button (``toggleStandaloneScreenShare()``) starts a share in
any DM/private channel via ``POST /screenshare/start``.  This is
**viewer-initiated**: other members see a banner (the SSE ``screenshares``
event delivers the ``GET /screenshare/active`` payload to
``applyScreenShares()``) and click *View* to open
``openShareViewer()``, which creates a recvonly ``RTCPeerConnection``, sends an
offer to the sharer, and renders the answered track.  The sharer polls
``GET /screenshare/<id>/signals`` and, for each viewer offer, attaches its
screen track (via ``replaceTrack`` on the offered transceiver) and answers —
fanning out one sharer to many viewers.  ICE candidates are buffered until the
remote description is set so none are dropped to a signalling race.

**Sound effects:**

All call audio respects the notification mute toggle.

.. list-table::
   :header-rows: 1
   :widths: 30 70

   * - File
     - When played
   * - ``receiving_call.mp3``
     - Loops on the callee side while the incoming-call overlay is visible.
   * - ``calling.mp3``
     - Loops on the caller side while waiting for the first answer.
   * - ``call_accepted.mp3``
     - Played once on the caller side when ``state`` transitions to
       ``"active"``.
   * - ``hang_up.mp3``
     - Played when the local user hangs up, when the call ends for all
       participants (detected via ``_pollCallState``), or when a ring times
       out with no answer.
   * - ``left_call.mp3``
     - Played when a remote participant leaves while the call is still active.

**Key variables:**

.. list-table::
   :header-rows: 1
   :widths: 35 65

   * - Variable
     - Purpose
   * - ``activeCallId``
     - UUID of the call currently in progress; ``null`` when idle.
   * - ``remoteParticipants``
     - ``Map<username, state>`` holding per-participant WebRTC state: the
       ``RTCPeerConnection``, perfect-negotiation flags, buffered ICE
       candidates, remote ``<audio>`` element, VAD analyser, and tile element.
   * - ``RTC_CONFIG``
     - ICE configuration — a single ``stun:<hostname>:<STUN_PORT>`` server
       (the bundled STUN server); no public STUN/TURN.
   * - ``lastCallSignalId``
     - Cursor (``?after=``) for the WebRTC signalling poll so each
       offer/answer/ICE message is processed once.
   * - ``sharedAudioCtx`` / ``micMeterCtx``
     - ``AudioContext`` s for remote-participant VAD analysers and the local
       microphone level meter, respectively.
   * - ``callTiles`` / ``pinnedTileKey`` / ``callLayout``
     - The rendered tiles keyed ``user:<name>`` / ``screen:<name>``, the tile
       the user pinned to the spotlight, and the layout mode
       (``auto`` / ``grid`` / ``stage``).
   * - ``ringTimeoutId``
     - Handle for the caller-side 30-second ring timeout.
   * - ``incomingRingTimeout``
     - Handle for the callee-side ring timeout (always ``RING_TIMEOUT_MS``).
   * - ``RING_TIMEOUT_MS``
     - Ring timeout in milliseconds (30 000); matches the backend
       ``_RINGING_TIMEOUT`` of 30 s.
   * - ``incomingCallData``
     - The call object currently shown in the incoming-call overlay.
   * - ``localStream``
     - The ``MediaStream`` from ``getUserMedia``; stopped on hang-up.
   * - ``screenStream``
     - The ``MediaStream`` from ``getDisplayMedia`` for an in-call share;
       ``null`` when not sharing.
   * - ``screenEnabled``
     - ``true`` while the local user is screensharing in a call.
   * - ``standaloneShareId`` / ``standaloneViewerPeers``
     - The active standalone share id and the map of viewer username →
       ``RTCPeerConnection`` the sharer answers.
   * - ``shareViewers`` / ``viewerFocusShareId``
     - One entry per standalone share being watched (peer connection, tile and
       signalling cursor), and which of them is on the viewer's stage.  Empty
       when not viewing.
   * - ``meetingTitles``
     - Titles of the meetings this page has met, by ``meeting:<id>`` channel, for
       the call header and the incoming-call card.

Meetings
--------

``chat-meetings.js`` owns the two dialogs around a meeting link.  **New meeting**
in the sidebar opens the list of your live meetings, with a form to create one.
The link is built from ``location.origin``, and the dialog warns when that is
``localhost``, since such a link works for nobody else.

``GET /meet/<token>`` serves the normal page with ``PENDING_MEETING`` set, and
the join prompt opens on load.  Joining always takes a click, so following a link
never puts anyone on a call, and the click lets the browser play audio.
``joinMeeting()`` then hands over to ``_enterCall()`` in ``chat-calls.js``, which
answering a call and joining a channel's call also use.  The address bar stays on
the link for as long as the call lasts, so a refresh offers the way back in.

A link to this server's own ``/meet/`` in a message opens in the current tab, as
a second tab would only move the call there; while a call is running
the click is refused instead of dropping it.  Meeting links are not previewed.

Voice Rooms
-----------

``chat-rooms.js`` draws the rooms and who is in them from the SSE ``rooms`` event.
Joining asks ``POST /rooms/join`` for the room's call and hands over to
``_enterCall()``.  The call starts minimized, above the message box.  Clicking
another room moves you there; from a call or a meeting the click is refused.

Rooms with ``members`` are private ones.  They get a lock and a button for the
dialog that lists members, renames the room, adds people and leaves.  Creating
one and adding people both use the private channel dialog, which
``openPeopleDialog()`` words for the occasion.

Welcome Checklist
-----------------

A new account starts with every step of ``WELCOME_STEPS`` in its ``welcome``
preference, set at sign-up.  ``chat-welcome.js`` shows them above the message box
and saves the list again as each is done.  Dismissing it saves an empty list.
Accounts from before this have no such preference and see nothing.  While the
notifications step is waiting, the page does not ask for that permission itself.

Mobile Support
--------------

The sidebar is hidden by default on narrow screens and revealed by a
hamburger menu button. The ``touch-action: manipulation`` CSS property
disables double-tap zoom on buttons for a more app-like feel. Pinch-to-zoom
adjusts the message font size, and this is saved to the account as the
``chatFontSize`` preference (see :ref:`preferences`).

.. _preferences:

Preferences
-----------

Display and notification choices are stored on the server per account, not
in the browser, so they follow the user to any machine. ``chat-settings.js``
owns them:

* ``getPref(key)`` reads one; an absent key means "use the default".
  ``savePrefs(changes)`` merges changes locally and ``POST``\ s them to
  ``/preferences``. ``saveChatFontSizeSoon()`` debounces the burst of saves a
  pinch or ``Ctrl``\ +scroll produces into one request.
* The page embeds the saved set as ``SERVER_PREFERENCES`` so the first render
  is already right, and the SSE ``preferences`` event (``applyPreferences``)
  brings other tabs and devices in step. A frame that arrives while a local
  save is pending or in flight is ignored, as it may predate that save.
* ``theme`` is covered under Themes below.
* **Migration.** These used to live in ``localStorage`` under the same names
  (``chatFontSize``, ``enterToSend``, ``notifMuted``, ``notifSound``,
  ``nativeNotifEnabled``, ``notifyWhenActive``). On load,
  ``_migrateLocalPreferences()`` uploads any of them the account does not
  have yet; the account wins for keys it already has. The local copies are
  removed only once the server has confirmed the save, so a failed upload is
  simply retried on the next load.

Themes
------

The app has four themes, chosen under **Settings → Appearance → Theme**:
**Match system** (the default), **Dark**, **Light** and **High contrast**.
The choice is the ``theme`` preference, so it follows the account between
machines like any other.

**Resolving it.** ``chat.html`` renders the saved choice onto
``<html data-theme>``. ``theme_script()`` (``_assets.html``) runs inline in
``<head>``, before the stylesheet, and sets ``data-resolved-theme`` to
``dark``, ``light`` or ``contrast``. For ``system`` it uses the OS: more
contrast wins, otherwise the colour scheme decides. It re-resolves live when
either OS setting changes. Because this happens before the first paint, there
is no flash of the wrong theme. The auth pages (login, signup, password
reset, about, error) have no account, so they are always ``system``.

**Tokens.** Every themed colour in ``styles.css`` and ``auth.css`` reads a
CSS variable: ``--bg-*`` surfaces, ``--fg-*`` text, ``--line-*`` borders,
plus ``--accent``/``--on-accent``, ``--link``, the status colours and the
``--syn-*`` syntax colours. The dark values sit on ``:root`` and are the
default. ``:root[data-resolved-theme="light"]`` and ``…="contrast"`` override
them. Translucent overlays use ``rgba(var(--tint), a)``, where ``--tint`` is
white in the dark themes and black in light. ``--on-accent`` is the text
colour on an accent background: black in high contrast, where the accent is
bright.

When adding a colour, use an existing token or add one to all three blocks.
Colours that read the same on any background, like white text on a red or
blue button or the PR status colours, can stay literal.

**Always dark.** The call panel, incoming-call card, share banners, share
viewer and image viewer are video surfaces and stay dark in every theme. The
token block lists them next to ``:root``, which re-declares the dark values
on those elements.

**Usernames.** A username's colour is set inline as ``--name`` on a
``.name-color`` element, not as ``color``. Dark uses it as is. Light caps its
OKLCH lightness at 0.5 and high contrast raises it to at least 0.85, using
relative colour syntax, so every hue stays readable, custom picks included.
Avatar initials sit on the user's colour rather than the page, so they stay
white.

**Settings.** Every control in the Settings dialog applies and saves the
moment it changes (``saveSettingsNow()`` in ``chat-settings.js``); there is no
Save or Cancel, just Done. Picking a theme applies it at once through
``window.applyTheme()`` and saves it. A theme change arriving from another
device over SSE applies at once, unless Settings is open.
