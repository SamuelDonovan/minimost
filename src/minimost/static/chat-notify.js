// chat-notify.js
// ==============
// Per-channel notification settings and "mark as unread".
//
// The bell beside the channel name opens a small menu: notify on all new
// messages, on mentions only, or not at all, plus a mute switch. The settings
// are account preferences (channelNotify, mutedChannels), so they follow the
// user to every device; chat-sidebar.js applies them to the unread totals and
// alerts (see channelNotifyLevel / unreadAdjustment there).

const NOTIFY_LEVEL_LABELS = {
  all: "Notifying on all new messages",
  mentions: "Notifying on mentions only",
  none: "Notifications off",
};

// The stored level for *ch*, ignoring mute ("all" when unset).
function storedNotifyLevel(ch) {
  return getPref("channelNotify")?.[ch] || "all";
}

// Whether the bell applies to *ch*: every real conversation, but not the
// read-only Mentions list.
function _notifiableChannel(ch) {
  return !!ch && ch !== MENTIONS_CHANNEL;
}

function updateNotifyButton() {
  const wrap = document.getElementById("topbar-notify");
  const btn = document.getElementById("notify-btn");
  if (!wrap || !btn) return;
  if (!_notifiableChannel(channel)) {
    wrap.style.display = "none";
    return;
  }
  wrap.style.display = "";
  const muted = isChannelMuted(channel);
  const level = storedNotifyLevel(channel);
  let state = level;
  if (muted || level === "none") state = "off";
  wrap.dataset.state = state;
  wrap.classList.toggle("is-muted", muted);
  const summary = muted ? "Channel muted" : NOTIFY_LEVEL_LABELS[level];
  btn.title = `${summary} — click to change`;
  btn.setAttribute("aria-label", `Notification settings: ${summary}`);

  document
    .querySelectorAll("#notify-menu .notify-option[data-level]")
    .forEach((opt) => {
      opt.setAttribute("aria-checked", String(opt.dataset.level === level));
      // Mute overrides the level, so the choice would do nothing visible.
      opt.disabled = muted;
    });
  const muteBtn = document.getElementById("notify-mute-btn");
  if (muteBtn) {
    muteBtn.setAttribute("aria-checked", String(muted));
    muteBtn.textContent = muted ? "Unmute channel" : "Mute channel";
  }
}

function _notifyMenuOpen() {
  return !!document.getElementById("topbar-notify")?.classList.contains("open");
}

function openNotifyMenu() {
  const wrap = document.getElementById("topbar-notify");
  if (!wrap) return;
  updateNotifyButton();
  wrap.classList.add("open");
  document.getElementById("notify-btn")?.setAttribute("aria-expanded", "true");
  // Land on the current choice, so arrow keys start from where the user is.
  const current =
    wrap.querySelector('.notify-option[aria-checked="true"]:not(:disabled)') ||
    wrap.querySelector(".notify-option:not(:disabled)");
  current?.focus();
}

function closeNotifyMenu() {
  const wrap = document.getElementById("topbar-notify");
  if (!wrap?.classList.contains("open")) return;
  wrap.classList.remove("open");
  document.getElementById("notify-btn")?.setAttribute("aria-expanded", "false");
}

function toggleNotifyMenu() {
  if (_notifyMenuOpen()) closeNotifyMenu();
  else openNotifyMenu();
}

// Save a change to one of the two preferences, repainting at once and putting
// things back if the server refuses it.
function _saveChannelPref(key, value) {
  const previous = getPref(key);
  const saving = savePrefs({ [key]: value });
  refreshChannelMuteState();
  updateNotifyButton();
  return saving.catch(() => {
    savePrefs({ [key]: previous ?? null }).catch(() => {});
    refreshChannelMuteState();
    updateNotifyButton();
  });
}

function setChannelNotifyLevel(ch, level) {
  const map = { ...getPref("channelNotify") };
  if (level === "all") delete map[ch];
  else map[ch] = level;
  return _saveChannelPref("channelNotify", map);
}

function setChannelMuted(ch, muted) {
  const list = (getPref("mutedChannels") || []).filter((c) => c !== ch);
  if (muted) list.push(ch);
  return _saveChannelPref("mutedChannels", list);
}

document.getElementById("notify-menu")?.addEventListener("click", (e) => {
  const opt = e.target.closest(".notify-option");
  if (!opt || opt.disabled || !_notifiableChannel(channel)) return;
  if (opt.id === "notify-mute-btn") {
    void setChannelMuted(channel, !isChannelMuted(channel));
  } else {
    void setChannelNotifyLevel(channel, opt.dataset.level);
  }
  closeNotifyMenu();
  document.getElementById("notify-btn")?.focus();
});

// Arrow keys move through the menu; Escape closes it.
document.getElementById("notify-menu")?.addEventListener("keydown", (e) => {
  if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
  e.preventDefault();
  const items = [
    ...document.querySelectorAll("#notify-menu .notify-option:not(:disabled)"),
  ];
  const i = items.indexOf(document.activeElement);
  const step = e.key === "ArrowDown" ? 1 : -1;
  items[(i + step + items.length) % items.length]?.focus();
});

document.addEventListener("click", (e) => {
  if (!_notifyMenuOpen()) return;
  if (!document.getElementById("topbar-notify").contains(e.target))
    closeNotifyMenu();
});

document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && _notifyMenuOpen()) {
    closeNotifyMenu();
    document.getElementById("notify-btn")?.focus();
  }
});

// ── Mark as unread ───────────────────────────────────────────────────────────
// POST /mark_unread moves the user's read marker back to just before a
// message. Everything that reads the marker — sidebar badges, the Mentions
// list, the "New messages" line — then shows that message and the ones after
// it as unread.
//
// Opening a channel marks it read, and so does every message that arrives
// while it is on screen, which would undo this at once. So once the user
// marks something unread in the open channel, it is held unread until they
// leave it or write in it: switchChannel() clears the hold, and coming back reads it as usual.
let markReadHeldFor = null;

function markReadHeld() {
  return markReadHeldFor !== null && markReadHeldFor === channel;
}

// Leaving the channel ends the hold, and so does writing in it (*ch*): the
// server takes that as having read everything above.
function releaseMarkReadHold(ch = markReadHeldFor) {
  if (ch === markReadHeldFor) markReadHeldFor = null;
}

async function markUnread(msgId) {
  let res;
  try {
    res = await fetch(`/mark_unread/${msgId}`, { method: "POST" });
  } catch {
    res = null;
  }
  if (!res?.ok) {
    showToast("Couldn't mark that message unread");
    return;
  }
  const data = await res.json();
  if (data.channel === channel) {
    markReadHeldFor = channel;
    // Redraw the "New messages" line at the new boundary.
    if (typeof setUnreadBoundary === "function")
      setUnreadBoundary(data.last_read_ts);
  }
  // The push stream catches up on its own; refreshing now saves a beat.
  refreshChannels();
  refreshPrivateChannels();
  refreshDMs();
  refreshTotalUnreadCount();
  showToast("Marked unread from here", "success");
}

globalThis.toggleNotifyMenu = toggleNotifyMenu;
globalThis.closeNotifyMenu = closeNotifyMenu;
globalThis.updateNotifyButton = updateNotifyButton;
globalThis.setChannelNotifyLevel = setChannelNotifyLevel;
globalThis.setChannelMuted = setChannelMuted;
globalThis.markUnread = markUnread;
globalThis.markReadHeld = markReadHeld;
globalThis.releaseMarkReadHold = releaseMarkReadHold;

updateNotifyButton();
