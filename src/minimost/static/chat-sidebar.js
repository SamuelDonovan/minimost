let userColorOverrides = {};
// Shared with chat-settings.js and chat.html (its `.has()` reads live there);
// kept on `window` so the cross-file global is referenced explicitly.
globalThis.usersWithAvatars = new Set();
let presenceMapCache = {};
let hasUnreadChannels = false;
let privateChannelUnreadCount = 0;

// Colours, photos and bios as they change (the "profiles" event). Each entry
// says which version of a photo or bio is current; the first event is where
// this page starts from.
let _profiles = null;

function applyProfiles(now) {
  const before = _profiles ?? {};
  const first = _profiles === null;
  _profiles = now;
  for (const name of new Set([...Object.keys(before), ...Object.keys(now)])) {
    const was = before[name] ?? {};
    const is = now[name] ?? {};
    if (is.bio !== was.bio && !first) delete profileCache[name];
    _applyColor(name, is.color);
    _applyAvatar(name, Boolean(is.avatar), !first && is.avatar !== was.avatar);
  }
  globalThis.checkWelcome?.();
}

function _applyColor(name, chosen) {
  if ((chosen || null) === (userColorOverrides[name] ?? null)) return;
  if (chosen) userColorOverrides[name] = chosen;
  else delete userColorOverrides[name];
  const color = userColor(name);
  document.querySelectorAll(".user, .quoted-sender").forEach((el) => {
    if (el.textContent === name) el.style.setProperty("--name", color);
  });
}

function _applyAvatar(name, has, changed) {
  const avatars = globalThis.usersWithAvatars;
  if (!changed && avatars.has(name) === has) return;
  if (has) avatars.add(name);
  else avatars.delete(name);
  _refreshUserAvatar(name);
}

// Sidebar loading
async function loadSidebar() {
  const sb = document.getElementById("sidebar-dynamic");
  sb.innerHTML = "";

  const [chs, privateChannels, dms, colors, avatars, onlineUsers] =
    await Promise.all([
      fetch("/channels").then((r) => r.json()),
      fetch("/private_channels").then((r) => r.json()),
      fetch("/dms").then((r) => r.json()),
      fetch("/user_colors").then((r) => r.json()),
      fetch("/user_avatars").then((r) => r.json()),
      fetch("/online_users").then((r) => r.json()),
    ]);
  {
    userColorOverrides = colors;
    globalThis.usersWithAvatars = new Set(avatars);
    presenceMapCache = onlineUsers;

    // Public channels
    const chTitle = document.createElement("b");
    chTitle.innerText = "Public Channels";
    sb.appendChild(chTitle);

    chs.forEach((c) => {
      sidebarEntry("# " + c, c);
    });

    globalThis.addRoomsSection?.(sb);

    sb.appendChild(document.createElement("hr"));

    // Private channels
    const privateHeader = document.createElement("div");
    privateHeader.id = "private-ch-sidebar-header";
    privateHeader.className = "sidebar-section-header";
    const privateTitleEl = document.createElement("b");
    privateTitleEl.textContent = "Private Channels";
    const newPCBtn = document.createElement("button");
    newPCBtn.className = "icon-btn sidebar-new-btn";
    newPCBtn.title = "New private channel";
    newPCBtn.textContent = "+";
    newPCBtn.onclick = openCreatePrivateChannel;
    privateHeader.appendChild(privateTitleEl);
    privateHeader.appendChild(newPCBtn);
    sb.appendChild(privateHeader);

    privateChannels.forEach((pc) => {
      privateChannelMap[pc.channel] = pc.name;
      privateChannelMembers[pc.channel] = pc.members || [];
      const el = sidebarEntry(pc.name, pc.channel, pc.unread);
      bindPCTooltip(el);
    });

    sb.appendChild(document.createElement("hr"));

    // DMs
    const dmHeader = document.createElement("div");
    dmHeader.className = "sidebar-section-header";
    const dmTitleEl = document.createElement("b");
    dmTitleEl.textContent = "Direct Messages";
    const newDmBtn = document.createElement("button");
    newDmBtn.className = "icon-btn sidebar-new-btn";
    newDmBtn.title = "New direct message";
    newDmBtn.textContent = "+";
    newDmBtn.onclick = openDmModal;
    dmHeader.appendChild(dmTitleEl);
    dmHeader.appendChild(newDmBtn);
    sb.appendChild(dmHeader);

    refreshChannels();
    dms.forEach((dm) => {
      const label = "@ " + dm.users.join(", ");
      sidebarEntry(label, dm.channel);
    });

    // Re-pin the "Mentions" entry at the top — loadSidebar cleared it above.
    renderMentionsSidebar();

    // ensure highlight is correct after rebuild
    updateSidebarActive();

    // Build the topbar account avatar now that avatars + presence are known.
    renderAccountAvatar();

    // Upgrade any avatars (e.g. messages) that rendered with initials before
    // the /user_avatars fetch above resolved, so they show the real image
    // without waiting for a channel switch.
    refreshAvatarImages();
    globalThis.checkWelcome?.();
  }
}

function refreshChannels() {
  void fetch("/channel_unreads")
    .then((r) => r.json())
    .then(applyChannelUnreads);
}

// Sync one sidebar row's unread badge (and its button's accessible name) to a
// count. Split out of applyChannelUnreads to keep that function's branching
// below the complexity ceiling the CI analyser enforces.
function updateChannelUnreadBadge(el, ch, count) {
  let badge = el.querySelector(".unread-badge");
  if (count > 0) {
    if (!badge) {
      badge = document.createElement("span");
      badge.className = "unread-badge";
      el.appendChild(badge);
    }
    badge.textContent = count;
  } else if (badge) {
    badge.remove();
  }
  // The badge is a sibling of the row's button, so the count has to be folded
  // into that button's accessible name to be announced with the channel.
  const open = el.querySelector(".sidebar-item-open");
  const label = el.querySelector(".label")?.textContent || ch;
  if (open) {
    open.setAttribute(
      "aria-label",
      count > 0 ? `${label}, ${count} unread` : label,
    );
  }
}

// Update channel unread badges + favicon flash from a /channel_unreads payload.
// Shared by the fetcher above and the SSE "channel_unreads" event.
function applyChannelUnreads(counts) {
  hasUnreadChannels = Object.values(counts).some((c) => c > 0);
  channelUnreadCount = Object.values(counts).reduce((a, b) => a + b, 0);
  refreshUnreadIndicators();

  for (const [ch, count] of Object.entries(counts)) {
    unreadByChannel[ch] = count;
    const el = document.querySelector(`[data-channel="${ch}"]`);
    if (el) updateChannelUnreadBadge(el, ch, count);
  }

  maybeNotifyUnread();
}

function refreshPrivateChannels() {
  void fetch("/private_channels")
    .then((r) => r.json())
    .then(applyPrivateChannels);
}

// Rebuild the private-channel sidebar list from a /private_channels payload.
// Shared by the fetcher above and the SSE "private_channels" event.
function applyPrivateChannels(channels) {
  const sb = document.getElementById("sidebar-dynamic");
  const header = document.getElementById("private-ch-sidebar-header");
  if (!header) return;

  const seen = new Set();
  let insertAfter = header;
  const wasMember = [...sb.querySelectorAll(".sidebar-private")].some(
    (el) => el.dataset.channel === channel,
  );

  // Rebuilt from scratch: a channel the user has left must stop counting.
  for (const ch of Object.keys(unreadByChannel)) {
    if (ch.startsWith("private:")) delete unreadByChannel[ch];
  }
  channels.forEach((pc) => {
    privateChannelMap[pc.channel] = pc.name;
    privateChannelMembers[pc.channel] = pc.members || [];
    unreadByChannel[pc.channel] = pc.unread;
    const el = sidebarEntry(pc.name, pc.channel, pc.unread);
    bindPCTooltip(el);
    seen.add(pc.channel);
    sb.insertBefore(el, insertAfter.nextSibling);
    insertAfter = el;
  });

  sb.querySelectorAll(".sidebar-private").forEach((el) => {
    if (!seen.has(el.dataset.channel)) el.remove();
  });

  privateChannelUnreadCount = channels.reduce((s, pc) => s + pc.unread, 0);
  refreshUnreadIndicators();

  if (channel.startsWith("private:") && privateChannelMap[channel]) {
    const updatedName = privateChannelMap[channel];
    document.getElementById("chan").innerText = updatedName;
    // Someone may have joined or left: keep the header's member count true.
    if (typeof updateMembersCount === "function") void updateMembersCount();
  }

  // Left from another tab or device: this one must not stay in the channel.
  if (wasMember && !seen.has(channel)) {
    showToast("You are no longer in this channel");
    switchChannel("general");
  }

  maybeNotifyUnread();
  updateSidebarActive();
}

function refreshDMs() {
  void fetch("/dms")
    .then((r) => r.json())
    .then(applyDMs);
}

// Rebuild the DM sidebar list from a /dms payload. Shared by the fetcher above
// and the SSE "dms" event.
function applyDMs(dms) {
  const sb = document.getElementById("sidebar-dynamic");

  const dmHeader = Array.from(sb.children).find(
    (e) =>
      e.classList?.contains("sidebar-section-header") &&
      e.querySelector("b")?.textContent === "Direct Messages",
  );
  if (!dmHeader) return;

  const seen = new Set();

  let insertAfter = dmHeader;

  for (const ch of Object.keys(unreadByChannel)) {
    if (ch.startsWith("dm:")) delete unreadByChannel[ch];
  }
  dms.forEach((dm) => {
    unreadByChannel[dm.channel] = dm.unread;
    const label = "@ " + dm.users.join(", ");
    const el = sidebarEntry(label, dm.channel, dm.unread);

    seen.add(dm.channel);
    // The server knows about this conversation now, so it no longer needs to be
    // held open client-side.
    dropPendingDm(dm.channel);

    sb.insertBefore(el, insertAfter.nextSibling);
    insertAfter = el;
  });

  // Conversations opened but not yet posted to don't appear in /dms (it reads
  // from the messages table), so render them from the pending set to stop them
  // vanishing out of the sidebar the moment the user navigates away.
  globalThis.pendingDms.forEach((dmChannel) => {
    if (seen.has(dmChannel)) return;
    const others = dmChannel
      .split(":")
      .slice(1)
      .filter((u) => u !== CURRENT_USER);
    const el = sidebarEntry("@ " + others.join(", "), dmChannel, 0);
    seen.add(dmChannel);
    sb.insertBefore(el, insertAfter.nextSibling);
    insertAfter = el;
  });

  // Remove stale DMs only
  sb.querySelectorAll(".sidebar-dm").forEach((el) => {
    if (!seen.has(el.dataset.channel)) {
      el.remove();
    }
  });

  updateSidebarActive();
}

// Presence
let currentPresence = "offline";

// Re-send the current state on this interval even when it has not changed.
// The server counts a user as offline once they have been silent for
// presence.PRESENCE_TIMEOUT (180 s), and calls treat a participant who has
// gone quiet for two minutes as gone, so without a beat a user sitting in one
// focused tab with nothing changing would vanish from everyone's view.
const PRESENCE_HEARTBEAT_MS = 30_000;

// What one tab tells the others: that it is going away, so that the one in use
// can say the user is still here, and whether it is the one in front.
const _tabs =
  typeof BroadcastChannel === "undefined"
    ? null
    : new BroadcastChannel(`minimost-tabs-${CURRENT_USER}`);
let _frontSeen = 0; // when another tab last said it was in front

_tabs?.addEventListener("message", ({ data }) => {
  if (data.front !== undefined) _frontSeen = data.front ? Date.now() : 0;
  if (data.away && currentPresence === "active" && _tabVisible()) {
    // After the other tab's own report, which would otherwise have the last word.
    setTimeout(() => _postPresence(currentPresence), 400);
  }
});

const _tabVisible = () => document.visibilityState === "visible";

// Whether the user is looking at MiniMost in another tab. That tab repeats it
// with its heartbeat, so one that crashed is not believed for long.
function otherTabInFront() {
  return Date.now() - _frontSeen < 2 * PRESENCE_HEARTBEAT_MS;
}

function _reportFront() {
  _tabs?.postMessage({ front: pageActive() });
}
globalThis.addEventListener("focus", _reportFront);
globalThis.addEventListener("blur", _reportFront);

function sendPresence(state) {
  if (state === currentPresence) return;
  currentPresence = state;
  _postPresence(state);
}

// heartbeat: a periodic re-send rather than a change. The server lets a beat
// from a background tab demote the user only once no tab has reported
// "active" for a while, so two open tabs do not make them flicker.
function _postPresence(state, heartbeat = false) {
  fetch("/presence", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(heartbeat ? { state, heartbeat } : { state }),
  }).catch(() => {
    // Fire-and-forget: a presence beat that misses because the link is down is
    // not worth reporting — the connection banner already says so, and the next
    // beat corrects it. Swallowed only so it does not surface as an unhandled
    // rejection in the console every 30s while offline.
  });
}

// The heartbeat. Skipped once the page has reported itself offline (it is
// being closed). Background tabs throttle this to about once a minute, which
// PRESENCE_TIMEOUT allows for.
setInterval(() => {
  if (currentPresence !== "offline") _postPresence(currentPresence, true);
  if (pageActive()) _reportFront();
}, PRESENCE_HEARTBEAT_MS);

// Report in as soon as the page loads, rather than waiting for the first
// mouse move or key press.
sendPresence(_tabVisible() ? "active" : "hidden");
if (_tabVisible()) _reportFront();
else _tabs?.postMessage({ away: true });

document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible") {
    reconcileOnActive();
  } else if (currentPresence !== "hidden") {
    // sendBeacon is more reliable than fetch when the tab is being hidden —
    // browsers (especially on Windows) may cancel in-flight fetch requests
    // the moment the tab becomes invisible.
    currentPresence = "hidden";
    _tabs?.postMessage({ away: true, front: false });
    navigator.sendBeacon(
      "/presence",
      new Blob([JSON.stringify({ state: "hidden" })], {
        type: "application/json",
      }),
    );
  }
});

// Regaining window focus (e.g. alt-tabbing back) doesn't fire visibilitychange,
// so reconcile here too — otherwise an unread badge on the channel the user is
// already looking at would linger.
window.addEventListener("focus", () => {
  if (document.visibilityState === "visible") reconcileOnActive();
});

window.addEventListener("pagehide", () => {
  _tabs?.postMessage({ away: true, front: false });
  navigator.sendBeacon(
    "/presence",
    new Blob([JSON.stringify({ state: "offline" })], {
      type: "application/json",
    }),
  );
});

let lastActivity = Date.now();
let idleSent = false;

function setIdleSent(v) {
  idleSent = v;
}

["mousemove", "keydown", "mousedown", "touchstart"].forEach((evt) =>
  document.addEventListener(evt, () => {
    lastActivity = Date.now();

    sendPresence("active");
    if (idleSent) {
      sendPresence("active");
      idleSent = false;
    }
  }),
);

// Browsers only show OS notifications once permission is granted, and the
// prompt must be triggered by a user gesture. The native-notification setting
// defaults to on, but the only place that ever called requestPermission was the
// settings toggle's "turn on" path — which never runs when it starts on. So ask
// on the first interaction (unless the user has already granted or denied it).
let _notifPermAsked = false;
function ensureNotifPermission() {
  if (_notifPermAsked) return;
  if (!nativeNotifEnabled || !("Notification" in globalThis)) return;
  if (Notification.permission !== "default") return;
  if (globalThis.welcomePending?.("notifications")) return;
  _notifPermAsked = true;
  Notification.requestPermission().catch(() => {});
}
["pointerdown", "keydown"].forEach((evt) =>
  document.addEventListener(evt, ensureNotifPermission),
);

// The three statuses other users see: idle (no input) and hidden (tab in the
// background) both read as away. Mirrors presence._STATE_GROUP on the server.
function presenceGroup(state) {
  if (state === "active") return "active";
  if (state === "idle" || state === "hidden" || state === "away") return "away";
  return "offline";
}

// "30 minutes", "1 hour", "3 days" — the largest whole unit, at least a minute.
function formatPresenceDuration(seconds) {
  const minutes = Math.max(1, Math.floor(seconds / 60));
  if (minutes < 60) return minutes === 1 ? "1 minute" : `${minutes} minutes`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return hours === 1 ? "1 hour" : `${hours} hours`;
  const days = Math.floor(hours / 24);
  return days === 1 ? "1 day" : `${days} days`;
}

// Hover-card line for a status and how long it has lasted (null = unknown or
// withheld, as for a manual "appear offline").
function presenceStatusText(status, forSeconds) {
  if (status === "active") return "Active now";
  const label = status === "away" ? "Away" : "Offline";
  return forSeconds === null || forSeconds === undefined
    ? label
    : `${label} ${formatPresenceDuration(forSeconds)}`;
}

// The dot's colour comes from styles.css ([data-presence]), so it follows the
// theme; idle and hidden both read as "away".
function setPresence(presenceEl, state) {
  presenceEl.textContent = " ●";
  if (state === "active") presenceEl.dataset.presence = "active";
  else if (state === "idle" || state === "hidden")
    presenceEl.dataset.presence = "away";
  else presenceEl.dataset.presence = "offline";
}

function refreshPresence() {
  void fetch("/online_users")
    .then((r) => r.json())
    .then(applyOnlineUsers);
}

// Apply presence dots from an /online_users payload. Shared by the fetcher
// above and the SSE "online_users" event.
function applyOnlineUsers(presenceMap) {
  presenceMapCache = presenceMap;

  document
    .querySelectorAll(".avatar-presence[data-username]")
    .forEach((dot) => {
      applyPresenceDot(dot, presenceMap[dot.dataset.username] || "offline");
    });
}

let baseTitle = document.title;
let lastUnreadCount = 0;
let channelUnreadCount = 0;

// True when the page is genuinely in front of the user — visible *and* the
// window/tab has OS focus. Anything else (another tab, another window, or a
// minimised browser) counts as inactive and should raise alerts.
function pageActive() {
  return document.visibilityState === "visible" && document.hasFocus();
}

// Whether a new-message alert (sound + OS notification) should be held back.
// Alerts exist to surface messages the user would otherwise miss, so the
// default is silence while the page is in front of them; the "notify while
// active" setting opts out of that and alerts on everything.
function alertsSuppressed() {
  return (pageActive() || otherTabInFront()) && !notifyWhenActive;
}

// A message rendered into the channel the user is watching keeps counting as
// unread until POST /mark_read lands, so with "notify while active" on the
// unread watcher below would raise an OS notification for a message already on
// screen. applyMessages stamps the time it rendered one while the page was
// active; the notification is skipped for a moment afterwards, the same way a
// just-fired mention notification suppresses it.
globalThis.lastActiveChannelMsgAt = 0;
function justRenderedInActiveChannel() {
  return Date.now() - globalThis.lastActiveChannelMsgAt < 2000;
}

// The picker's default, and the sound for anyone who never chose one. Must
// match the first entry tools/gen_sounds.py writes to sounds.json.
const NOTIF_SOUND_DEFAULT = "marimba";

// Where a new-message sound is served from, by its id in sounds.json.
function notifSoundUrl(id) {
  return `/static/notifications/${encodeURIComponent(id)}.mp3`;
}

// Play the user's chosen alert sound, debounced so the per-channel poll (fetchMessages) and
// the cross-channel unread watcher (maybeNotifyUnread) can't both fire for the
// same incoming message.
let lastNotifSoundAt = 0;
function playNotifSound() {
  if (notifMuted) return;
  const now = Date.now();
  if (now - lastNotifSoundAt < 1000) return;
  lastNotifSoundAt = now;
  new Audio(notifSoundUrl(notifSound)).play().catch(() => {});
}

function sendDesktopNotification(count) {
  if (!("Notification" in globalThis) || Notification.permission !== "granted")
    return;
  if (!nativeNotifEnabled) return;
  if (alertsSuppressed()) return;
  new Notification("MiniMost", {
    body: `You have ${count} unread message${count === 1 ? "" : "s"}`,
    icon: "/static/web-app-manifest-192x192.png",
    tag: "minimost-unread",
    renotify: true,
  });
}

// Cross-channel new-message watcher. Polling only fetches the active channel,
// so messages in *other* channels surface only as unread-count changes.
// Whenever the grand total (DMs + public + private) rises while the page is
// inactive, fire one debounced sound + native notification. A short settle
// window after load suppresses alerts for messages that were already unread
// before this tab opened (the three counts arrive from separate pollers).
let lastNotifiedTotal = 0;
globalThis.lastMentionNotifAt = 0;
const notifReadyAt = Date.now() + 6000;

// ── Per-channel notification settings ───────────────────────────────────────
// Each channel alerts at one of three levels: "all" (the default), "mentions"
// (only an @-mention of you, or @everyone / @here, alerts) or "none". Muting a channel
// silences it as "none" does and also dims it in the sidebar and drops its
// unread messages from the total in the tab title and app badge — though an
// unread @-mention there still counts, so nobody can quietly lose one. Both
// live in the account preferences (channelNotify, mutedChannels).

// The newest unread count seen for every channel, filled from the three
// unread feeds (public, private, DMs) so the totals can leave some out.
const unreadByChannel = {};

function _channelPref(key) {
  return typeof getPref === "function" ? getPref(key) : undefined;
}

function isChannelMuted(ch) {
  const muted = _channelPref("mutedChannels");
  return Array.isArray(muted) && muted.includes(ch);
}

function channelNotifyLevel(ch) {
  if (isChannelMuted(ch)) return "none";
  return _channelPref("channelNotify")?.[ch] || "all";
}

// Unread @-mentions of the user, counted per channel.
function _mentionCountsByChannel() {
  const counts = {};
  const items = typeof mentionItems === "undefined" ? [] : mentionItems;
  for (const m of items) counts[m.channel] = (counts[m.channel] || 0) + 1;
  return counts;
}

// How far the plain sum of unread counts must move for one purpose:
//   "badge" — what the title, app badge and favicon show: muted channels
//             count only their unread mentions.
//   "alert" — what may ring: channels below "all" count only their mentions,
//             and those set to "none" (or muted) count nothing.
function unreadAdjustment(kind) {
  const mentions = _mentionCountsByChannel();
  let adjust = 0;
  for (const [ch, unread] of Object.entries(unreadByChannel)) {
    if (!unread) continue;
    const mentioned = Math.min(mentions[ch] || 0, unread);
    if (kind === "badge") {
      if (isChannelMuted(ch)) adjust += mentioned - unread;
    } else {
      const level = channelNotifyLevel(ch);
      if (level === "mentions") adjust += mentioned - unread;
      else if (level === "none") adjust -= unread;
    }
  }
  return adjust;
}

function rawTotalUnread() {
  return channelUnreadCount + privateChannelUnreadCount + lastUnreadCount;
}

function grandTotalUnread() {
  return Math.max(0, rawTotalUnread() + unreadAdjustment("badge"));
}

// The unread total that is allowed to raise an alert; see unreadAdjustment.
function alertTotalUnread() {
  return Math.max(0, rawTotalUnread() + unreadAdjustment("alert"));
}

function maybeNotifyUnread() {
  const total = alertTotalUnread();
  if (
    Date.now() >= notifReadyAt &&
    total > lastNotifiedTotal &&
    !alertsSuppressed()
  ) {
    playNotifSound();
    // Skip the generic notification if a specific mention notification just
    // fired for the same message (avoids stacking two notifications), or if
    // the rise is the active channel's own message, still awaiting /mark_read.
    if (
      Date.now() - globalThis.lastMentionNotifAt > 2000 &&
      !justRenderedInActiveChannel()
    )
      sendDesktopNotification(grandTotalUnread());
  }
  lastNotifiedTotal = total;
}

// Mark the active channel read and refresh every unread badge. Called when the
// page becomes active again — background polling deliberately leaves messages
// unread, so this is what reconciles the sidebar once the user returns.
function reconcileOnActive() {
  stopAttention();
  sendPresence("active");
  fetchMessages();
  // A channel the user marked unread stays unread while they are in it.
  const held = typeof markReadHeld === "function" && markReadHeld();
  (held
    ? Promise.resolve()
    : fetch(`/mark_read/${channel}`, { method: "POST" })
  )
    .then(() => {
      refreshChannels();
      refreshPrivateChannels();
      refreshTotalUnreadCount();
    })
    // Reconciling on focus is best-effort: if the link is down there is nothing
    // to refresh from, and the next focus or append retries it.
    .catch(() => {});
}

function updateTitleBadge(count) {
  if (count > 0) {
    document.title = `(${count}) ${baseTitle}`;
  } else {
    document.title = baseTitle;
  }
}

function updateAppBadge(count) {
  if (!("setAppBadge" in navigator)) return;

  if (count > 0) {
    navigator.setAppBadge(count).catch(() => {});
  } else {
    navigator.clearAppBadge().catch(() => {});
  }
}

// Bring every unread signal in line with the grand total (DMs + public +
// private channels): window title, taskbar badge and favicon. All three count
// the same messages, so the taskbar never disagrees with the title.
function refreshUnreadIndicators() {
  const total = grandTotalUnread();
  updateTitleBadge(total);
  if (total > 0) {
    startFaviconFlash();
  } else {
    stopFaviconFlash();
  }
  updateAttention(total);
  // While blinking, the next blink tick redraws the badge with this total.
  if (!attentionInterval) updateAppBadge(total);
}

// "Needs attention", the PWA stand-in for a native app flashing its taskbar
// button (which the web platform cannot do). When new messages arrive while
// the window is in the background, the taskbar badge blinks and, in an
// installed app, the title bar pulses orange (Chrome and Edge colour it from
// <meta name="theme-color">). Both stop as soon as the user comes back to the
// window, leaving the steady badge, or once nothing is unread.
//
// The browser throttles timers in a hidden window to about once a minute after
// a few minutes, so the blink slows down in a long-minimised window; the
// steady badge underneath is unaffected.
const ATTENTION_COLOR = "#e8833a";
const ATTENTION_INTERVAL_MS = 1000;
let attentionInterval = null;
let attentionOn = false;
let lastAttentionTotal = 0;

function updateAttention(total) {
  if (total === 0) {
    stopAttention();
  } else if (
    total > lastAttentionTotal &&
    !pageActive() &&
    Date.now() >= notifReadyAt
  ) {
    startAttention();
  }
  lastAttentionTotal = total;
}

function themeColorMeta() {
  return document.querySelector("meta[name='theme-color']");
}

function setAttentionFrame(on) {
  attentionOn = on;
  const meta = themeColorMeta();
  if (meta) {
    meta.dataset.baseColor ??= meta.content;
    meta.content = on ? ATTENTION_COLOR : meta.dataset.baseColor;
  }
  if (on) {
    updateAppBadge(grandTotalUnread());
  } else if ("clearAppBadge" in navigator) {
    navigator.clearAppBadge().catch(() => {});
  }
}

function startAttention() {
  if (attentionInterval) return;
  setAttentionFrame(true);
  attentionInterval = setInterval(
    () => setAttentionFrame(!attentionOn),
    ATTENTION_INTERVAL_MS,
  );
}

function stopAttention() {
  if (!attentionInterval) return;
  clearInterval(attentionInterval);
  attentionInterval = null;
  setAttentionFrame(false);
  // Back to the steady state: the badge shows the count without blinking.
  updateAppBadge(grandTotalUnread());
}

// Favicon flash for unread notifications
let normalFavicon = null;
let notifFavicon = null;
let faviconFlashInterval = null;
let faviconState = false;

function initFavicon() {
  const link = document.querySelector("link[rel='icon']");
  if (!link) return;
  normalFavicon = link.href;
  // Build notification favicon synchronously via canvas so it's ready immediately
  const sz = 32;
  const canvas = document.createElement("canvas");
  canvas.width = sz;
  canvas.height = sz;
  const ctx = canvas.getContext("2d");
  ctx.beginPath();
  ctx.arc(sz / 2, sz / 2, 12, 0, 2 * Math.PI);
  ctx.fillStyle = "#e74c3c";
  ctx.fill();
  notifFavicon = canvas.toDataURL();
}

function setFaviconHref(href) {
  document.querySelectorAll("link[rel='icon']").forEach((el) => {
    el.href = href;
  });
}

function startFaviconFlash() {
  if (faviconFlashInterval || !notifFavicon) return;
  faviconFlashInterval = setInterval(() => {
    faviconState = !faviconState;
    setFaviconHref(faviconState ? notifFavicon : normalFavicon);
  }, 1000);
}

function stopFaviconFlash() {
  clearInterval(faviconFlashInterval);
  faviconFlashInterval = null;
  faviconState = false;
  if (normalFavicon) setFaviconHref(normalFavicon);
}

function refreshTotalUnreadCount() {
  void fetch("/unread_count")
    .then((r) => r.json())
    .then(applyUnreadCount);
}

// Apply the total DM unread count from an /unread_count payload. Shared by the
// fetcher above and the SSE "unread_count" event.
function applyUnreadCount(data) {
  lastUnreadCount = data.count;
  refreshUnreadIndicators();
  maybeNotifyUnread();
}

const BELL_SLASH_ICON_PATH =
  "M5.164 14H15c-1.5-1-2-5.902-2-7 0-.264-.02-.523-.06-.776L5.164 14zm6.288-10.617A4.988 4.988 0 0 0 8.995 2.1a1 1 0 1 0-1.99 0A5.002 5.002 0 0 0 3 7c0 .898-.335 4.342-1.278 6.113l9.73-9.73zM10 15a2 2 0 1 1-4 0h4zm-9.375.625a.53.53 0 0 0 .75.75l14.75-14.75a.53.53 0 0 0-.75-.75L.625 15.625z";

// A small inline icon for a sidebar label. Decorative, so the label text (and
// the row's aria-label) carries the meaning; *title* is a hover hint.
function sidebarIcon(path, title) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("class", "sidebar-icon");
  svg.setAttribute("width", "11");
  svg.setAttribute("height", "11");
  svg.setAttribute("viewBox", "0 0 16 16");
  svg.setAttribute("fill", "currentColor");
  svg.setAttribute("aria-hidden", "true");
  const p = document.createElementNS(ns, "path");
  p.setAttribute("d", path);
  svg.appendChild(p);
  if (title) {
    const t = document.createElementNS(ns, "title");
    t.textContent = title;
    svg.appendChild(t);
  }
  return svg;
}

// Dim a muted channel's row and mark it with a crossed-out bell.
function paintChannelMuted(row, ch) {
  const muted = isChannelMuted(ch);
  row.classList.toggle("muted", muted);
  row.querySelector(".sidebar-muted-icon")?.remove();
  if (muted) {
    const icon = sidebarIcon(BELL_SLASH_ICON_PATH, "Muted");
    icon.classList.add("sidebar-muted-icon");
    row.querySelector(".sidebar-item-open")?.appendChild(icon);
  }
}

// Repaint every row's muted state and the unread totals after the user's
// channel notification settings change (here or in another tab).
function refreshChannelMuteState() {
  document
    .querySelectorAll("#sidebar-dynamic .sidebar-item[data-channel]")
    .forEach((row) => paintChannelMuted(row, row.dataset.channel));
  refreshUnreadIndicators();
  // Re-baseline, so un-muting a channel full of unread messages does not
  // read as a burst of new ones and ring.
  lastNotifiedTotal = alertTotalUnread();
}

// Build (or refresh) one sidebar row.
//
// The row's opening action is a real <button> rather than a click handler on the
// row div: as a bare div the entire channel and DM list was outside the tab
// order and announced as plain text, so the app could not be navigated at all
// without a mouse. The button carries the avatar and label; the DM close
// control and the unread badge stay outside it, since a control cannot be
// nested inside another control.
function sidebarEntry(label, channelName, unread = 0) {
  const sb = document.getElementById("sidebar-dynamic");

  let d = sb.querySelector(`[data-channel="${channelName}"]`);
  if (!d) {
    d = document.createElement("div");
    d.className = "sidebar-item";
    d.dataset.channel = channelName;
    sb.appendChild(d);
  }

  d.innerHTML = "";

  const open = document.createElement("button");
  open.type = "button";
  open.className = "sidebar-item-open";
  // The badge lives outside the button, so name the unread count here or it is
  // never announced with the channel it belongs to.
  // Say a private channel is private: nothing on screen marks it, beyond the
  // sidebar section it is listed in.
  const spoken = channelName.startsWith("private:")
    ? `${label}, private channel`
    : label;
  open.setAttribute(
    "aria-label",
    unread > 0 ? `${spoken}, ${unread} unread` : spoken,
  );
  open.onclick = () => switchChannel(channelName);

  const labelSpan = document.createElement("span");
  labelSpan.className = "label";
  labelSpan.textContent = label;

  if (channelName.startsWith("dm:")) {
    d.classList.add("sidebar-dm");

    const avatarUser =
      channelName
        .split(":")
        .slice(1)
        .find((u) => u !== CURRENT_USER) || CURRENT_USER;
    const avatarWrap = makeAvatarWrap(avatarUser, 28);
    // Use .on* assignment so repeated calls to sidebarEntry don't stack listeners.
    avatarWrap.onmouseenter = () => _showDmHoverCard(avatarWrap, avatarUser);
    avatarWrap.onmouseleave = _hideDmHoverCard;
    open.appendChild(avatarWrap);
    open.appendChild(labelSpan);
    // A one-to-one DM shows the partner's custom status emoji after the name
    // (chat-status.js fills it in, now and whenever statuses change). A group
    // has no single status to show.
    const partners = channelName
      .split(":")
      .slice(1)
      .filter((u) => u !== CURRENT_USER);
    if (partners.length === 1) {
      const status = document.createElement("span");
      status.className = "user-status";
      status.dataset.statusUser = partners[0];
      globalThis.paintStatusBadge?.(status, partners[0]);
      open.appendChild(status);
    }
    d.appendChild(open);

    const closeBtn = document.createElement("button");
    closeBtn.type = "button";
    closeBtn.className = "dm-close-btn";
    closeBtn.title = "Close conversation";
    closeBtn.setAttribute("aria-label", `Close conversation ${label}`);
    closeBtn.textContent = "×";
    closeBtn.onclick = (e) => {
      e.stopPropagation();
      void closeDm(channelName);
    };
    d.appendChild(closeBtn);
  } else {
    open.appendChild(labelSpan);
    d.appendChild(open);
  }

  if (channelName.startsWith("private:")) {
    d.classList.add("sidebar-private");
  }

  paintChannelMuted(d, channelName);

  if (unread > 0) {
    const badge = document.createElement("span");
    badge.className = "unread-badge";
    badge.textContent = unread;
    d.appendChild(badge);
  }

  return d;
}

// Mobile sidebar drawer
function openSidebar() {
  document.getElementById("sidebar").classList.add("sidebar-open");
  document.getElementById("sidebar-backdrop").classList.add("sidebar-open");
}
function closeSidebar() {
  document.getElementById("sidebar").classList.remove("sidebar-open");
  document.getElementById("sidebar-backdrop").classList.remove("sidebar-open");
}
// The second row of the top bar on a phone. Hidden elsewhere, where the bar has
// room for everything (styles.css).
function _setTopbarMore(open) {
  document.getElementById("topbar")?.classList.toggle("more-open", open);
  document
    .getElementById("topbar-more-btn")
    ?.setAttribute("aria-expanded", String(open));
}

function toggleTopbarMore() {
  const bar = document.getElementById("topbar");
  closePopups();
  _setTopbarMore(!bar.classList.contains("more-open"));
}

globalThis.closeTopbarMore = () => _setTopbarMore(false);

function toggleSidebar() {
  document.getElementById("sidebar").classList.contains("sidebar-open")
    ? closeSidebar()
    : openSidebar();
}
