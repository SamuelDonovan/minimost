// The "More actions" menu (⋯) on a message.
//
// The hover row keeps only the everyday actions (Edit, Reply, React). The rest
// live here as labelled items, which also gives each one room to say who it
// affects: a pin is seen by everyone, a bookmark and a reminder only by you.
//
// One menu element is shared by every message and rebuilt on each open, so the
// labels always reflect the current state (Pin / Unpin, Bookmark / Remove
// bookmark, Remind me / Change reminder) without repainting every message.

const msgMenu = document.getElementById("msg-menu");
// Message id the menu is open for, and the ⋯ button that opened it.
let _msgMenuId = null;
let _msgMenuBtn = null;

// The DOM decides "is this mine": an .edit-btn is rendered only on the
// viewer's own messages (the same test visual mode uses).
function _isOwnMsg(msgId) {
  return !!document.querySelector(`#msg-${msgId} .edit-btn`);
}

// The items for one message, in display order. Each is { id, label, hint,
// danger, run(event, itemEl) }; *run* returning false keeps the menu open.
function msgMenuItems(msgId) {
  // Top-level `let` maps from chat-pins.js, chat-bookmarks.js and
  // chat-reminders.js. They are shared global bindings, not window properties,
  // so they are read by name rather than through globalThis.
  const pinned = typeof pinsById !== "undefined" && pinsById.has(msgId);
  const bookmarked =
    typeof bookmarksById !== "undefined" && bookmarksById.has(msgId);
  const reminder =
    typeof remindersByMsg !== "undefined" ? remindersByMsg.get(msgId) : null;
  const membersOnly = /^(dm|private):/.test(channel);
  const items = [
    {
      id: "pin",
      label: pinned ? "Unpin from channel" : "Pin to channel",
      hint: pinned ? "removes it for everyone" : "everyone sees it",
      run: () => void togglePin(msgId),
    },
    {
      id: "bookmark",
      label: bookmarked ? "Remove bookmark" : "Bookmark",
      hint: "only you",
      run: () => void toggleBookmark(msgId),
    },
    {
      id: "remind",
      label: reminder ? "Change reminder…" : "Remind me…",
      hint: reminder ? formatReminderTime(reminder.remind_at) : "only you",
      run: () => {
        // Opened against the ⋯ button, which stays put once this menu closes.
        const anchor = _msgMenuBtn;
        closeMsgMenu();
        openReminderMenu(msgId, {
          currentTarget: anchor,
          stopPropagation() {},
        });
      },
    },
    {
      id: "link",
      label: "Copy link",
      // The link grants nothing, so say who it will work for.
      hint: membersOnly ? "members only" : "anyone here",
      run: () => void copyMessageLink(msgId),
    },
    {
      id: "unread",
      label: "Mark unread from here",
      hint: "",
      run: () => void markUnread(msgId),
    },
  ];
  if (_isOwnMsg(msgId)) {
    items.push({
      id: "delete",
      label: "Delete message",
      hint: "",
      danger: true,
      // The first click arms it ("Click again to delete") and keeps the menu
      // open for the second; see requestDeleteMsg in chat.html.
      run: (e, el) => requestDeleteMsg(msgId, e, el),
    });
  }
  return items;
}

function _renderMsgMenu(msgId) {
  msgMenu.textContent = "";
  for (const item of msgMenuItems(msgId)) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `msg-menu-item${item.danger ? " danger" : ""}`;
    btn.dataset.action = item.id;
    btn.setAttribute("role", "menuitem");
    const label = document.createElement("span");
    label.className = "msg-menu-label";
    label.textContent = item.label;
    btn.appendChild(label);
    if (item.hint) {
      const hint = document.createElement("span");
      hint.className = "msg-menu-hint";
      hint.textContent = item.hint;
      btn.appendChild(hint);
    }
    btn.onclick = (e) => {
      // Keep the document-level "click outside closes" handlers (this menu's
      // and the reminder menu's) from seeing this click.
      e.stopPropagation();
      if (item.run(e, btn) !== false) closeMsgMenu();
    };
    msgMenu.appendChild(btn);
  }
}

function openMsgMenu(msgId, event) {
  event?.stopPropagation();
  if (!msgMenu) return;
  const id = Number(msgId);
  const btn = event?.currentTarget || null;
  if (_msgMenuId === id) {
    closeMsgMenu(); // a second click on ⋯ toggles it shut
    return;
  }
  closeMsgMenu();
  globalThis.closeReminderMenu?.();
  globalThis.closeScheduleMenu?.();
  _msgMenuId = id;
  _msgMenuBtn = btn;
  _renderMsgMenu(id);
  msgMenu.style.display = "block";
  // Keep the hover row showing while the menu is open, even once the pointer
  // leaves the message for the menu.
  document.getElementById(`msg-${id}`)?.classList.add("msg-menu-open");
  if (btn?.getBoundingClientRect) {
    const rect = btn.getBoundingClientRect();
    const mw = msgMenu.offsetWidth || 240;
    const mh = msgMenu.offsetHeight || 200;
    // Right-aligned under the button, flipped above it near the bottom.
    let left = Math.max(8, rect.right - mw);
    if (left + mw > globalThis.innerWidth - 8)
      left = globalThis.innerWidth - mw - 8;
    let top = rect.bottom + 4;
    if (top + mh > globalThis.innerHeight - 8)
      top = Math.max(8, rect.top - mh - 4);
    msgMenu.style.left = `${left}px`;
    msgMenu.style.top = `${top}px`;
  }
  btn?.setAttribute?.("aria-expanded", "true");
  msgMenu.querySelector(".msg-menu-item")?.focus();
}

function closeMsgMenu() {
  if (!msgMenu || _msgMenuId === null) return;
  document
    .getElementById(`msg-${_msgMenuId}`)
    ?.classList.remove("msg-menu-open");
  _msgMenuBtn?.setAttribute?.("aria-expanded", "false");
  _msgMenuId = null;
  _msgMenuBtn = null;
  msgMenu.style.display = "none";
  globalThis.disarmDelete?.();
}

// Arrow keys move between items; Home/End jump; Escape closes and returns
// focus to the ⋯ button.
function _onMsgMenuKey(e) {
  const items = [...msgMenu.querySelectorAll(".msg-menu-item")];
  const at = items.indexOf(document.activeElement);
  if (e.key === "ArrowDown" || e.key === "ArrowUp") {
    e.preventDefault();
    const step = e.key === "ArrowDown" ? 1 : -1;
    items[(at + step + items.length) % items.length]?.focus();
  } else if (e.key === "Home" || e.key === "End") {
    e.preventDefault();
    items[e.key === "Home" ? 0 : items.length - 1]?.focus();
  } else if (e.key === "Escape") {
    e.preventDefault();
    e.stopPropagation();
    const btn = _msgMenuBtn;
    closeMsgMenu();
    btn?.focus?.();
  }
}

(function initMsgMenu() {
  if (!msgMenu) return;
  msgMenu.addEventListener("keydown", _onMsgMenuKey);
  document.addEventListener("click", (e) => {
    if (_msgMenuId !== null && !msgMenu.contains(e.target)) closeMsgMenu();
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") closeMsgMenu();
  });
  // The menu is fixed-position; scrolling the list would leave it behind.
  document
    .getElementById("chat")
    ?.addEventListener("scroll", closeMsgMenu, { passive: true });
})();

// Referenced from the inline onclick on each message's ⋯ button.
globalThis.openMsgMenu = openMsgMenu;
globalThis.closeMsgMenu = closeMsgMenu;
