Keyboard Shortcuts
==================

MiniMost provides Vim-inspired keyboard navigation so you can control the
interface without reaching for the mouse. Shortcuts are active whenever the
message input box is **not** focused, unless noted otherwise.

Messaging
---------

.. list-table::
   :header-rows: 1
   :widths: 30 70

   * - Key
     - Action
   * - ``Enter``
     - Send the composed message.
   * - ``Shift + Enter``
     - Insert a newline (multi-line message).
   * - ``Esc``
     - Unfocus the message input box; close any open modal or cancel
       an in-progress reply or edit. Also closes the ``@``-mention dropdown.
   * - ``@``
     - Open the mention autocomplete dropdown for the channel's members. While
       it is open, ``↑``/``↓`` navigate, ``Enter`` or ``Tab`` accept the
       highlighted name, and ``Esc`` closes it. Type ``@everyone`` or ``@here``
       to mention the whole channel.
   * - ``i``
     - Focus the message input box (works from anywhere).

Navigation
----------

.. list-table::
   :header-rows: 1
   :widths: 30 70

   * - Key
     - Action
   * - ``j``
     - Scroll the chat area down 200 px.
   * - ``k``
     - Scroll the chat area up 200 px.
   * - ``d``
     - Scroll the chat area down 400 px (double-speed).
   * - ``u``
     - Scroll the chat area up 400 px (double-speed).
   * - ``G``
     - Jump to the bottom of the chat (most recent messages).
   * - ``gg``
     - Jump to the top of the chat (oldest messages). Press ``g`` twice
       within 500 ms.
   * - ``Ctrl + K``
     - Open **Jump to…**: type part of a name to go to a person, channel, voice
       room or action, or to search messages for what you typed. With nothing
       typed it lists unread conversations, then recent ones. Works while typing.
   * - ``Alt + ↑`` / ``Alt + ↓``
     - Switch to the previous / next conversation in the sidebar (wraps
       around). Works while typing.
   * - ``Ctrl + J``
     - Switch to the next conversation in the sidebar (wraps around).

Search and DMs
--------------

.. list-table::
   :header-rows: 1
   :widths: 30 70

   * - Key
     - Action
   * - ``/`` or ``f``
     - Open the search modal and focus the search input.
   * - ``o``
     - Open the "New message" dialog.

Text Formatting
---------------

These shortcuts work inside the message input box. They wrap the currently
selected text in the appropriate markers, or toggle the marker at the cursor
position if no text is selected.

.. list-table::
   :header-rows: 1
   :widths: 30 70

   * - Key
     - Action
   * - ``Ctrl + B``
     - **Bold** — wraps selection in ``**...**``
   * - ``Ctrl + I``
     - *Italic* — wraps selection in ``*...*``
   * - ``Ctrl + U``
     - Underline — wraps selection in ``__...__``
   * - ``Ctrl + S``
     - ~~Strikethrough~~ — wraps selection in ``~~...~~``

All formatting uses the same Markdown-style syntax rendered by
``formatText()`` in the client.

Help
----

.. list-table::
   :header-rows: 1
   :widths: 30 70

   * - Key
     - Action
   * - ``?``
     - Open the help overlay. Focus lands in its filter box, so you can type
       a word — "mention", "code block", "screen" — to narrow the reference
       to matching entries; the pills below the box jump to a section.

Visual Mode
-----------

Press ``v`` in normal mode (message input not focused) to enter **visual
mode**. The topbar displays ``-- visual --`` while active. In visual mode,
one message is highlighted and the following keys act on it directly.

.. list-table::
   :header-rows: 1
   :widths: 30 70

   * - Key
     - Action
   * - ``v``
     - Enter visual mode; the most recent message is selected.
   * - ``j`` / ``↓``
     - Move the selection to the next (newer) message.
   * - ``k`` / ``↑``
     - Move the selection to the previous (older) message.
   * - ``d`` ``d``
     - Delete the highlighted message. The first ``d`` arms the delete and
       the second, within four seconds, confirms it. Only your own messages
       can be deleted; on anyone else's the key does nothing but explain why.
   * - ``c``
     - Edit the highlighted message inline. Only your own messages can be
       edited; on anyone else's the key does nothing but explain why. The edit
       box saves with the same key as the composer (Enter, or Ctrl+Enter if
       you set **Enter key** to **New line** in Settings) and ``Esc`` cancels it.
   * - ``o``
     - Reply to the highlighted message.
   * - ``y``
     - Copy the highlighted message to the clipboard, as it was typed —
       formatting markers intact and without the read receipt.
   * - ``l``
     - Copy a link to the highlighted message. It opens the conversation at that
       message, for people who can already read it. The selection stays put
       afterwards.
   * - ``e``
     - Open the emoji reaction picker for the highlighted message.
   * - ``p``
     - Pin the highlighted message to the channel, or unpin it if it is
       already pinned. Pins are visible to everyone in the channel. Unlike
       ``d`` and ``c`` this works on anyone's message, and the selection stays
       put afterwards.
   * - ``b``
     - Bookmark the highlighted message, or remove the bookmark. Bookmarks are
       private: only you can see them. The selection stays put afterwards.
   * - ``m``
     - Mark the channel unread from the highlighted message onwards, as if
       you had not read it yet. Works on anyone's message.
   * - ``Esc``
     - Exit visual mode without taking any action.

Tips
----

- Keyboard shortcuts are disabled when a modal is open or when the message
  input has focus (except ``Esc``, ``Enter``, ``Shift+Enter``, ``Ctrl+K`` and
  ``Alt+↑/↓``).
- ``Alt+↑/↓`` and ``Ctrl+J`` cycle through channels and DM conversations in
  sidebar order.
- The ``gg`` chord has a 500 ms window — type both ``g`` presses quickly.
- Font size can be adjusted with ``Ctrl + mouse scroll`` (desktop) or pinch
  gesture (mobile). The preference is saved to your account, so it follows
  you to other machines.
