// chat-status.js
// ==============
// Custom statuses: a short line such as "🌴 Out until Monday" that others see
// beside your name, optionally clearing itself at a chosen time.
//
// The server keeps one status per account (POST/DELETE /status) and pushes
// everyone's on the SSE stream as `user_statuses`, re-sent as they expire.
// Shown as the emoji beside a sender's name on their messages, beside DM
// partners in the sidebar, and in full on the hover card and in Account.

let userStatuses = {};

const STATUS_DEFAULT_EMOJI = "💬";
const STATUS_TEXT_MAX = 100;

// Ready-made statuses, each with a sensible "clear after".
const STATUS_PRESETS = [
  { emoji: "📅", text: "In a meeting", expiry: "1h" },
  { emoji: "🚌", text: "Commuting", expiry: "30m" },
  { emoji: "🍽️", text: "Out for lunch", expiry: "1h" },
  { emoji: "🤒", text: "Out sick", expiry: "today" },
  { emoji: "🌴", text: "On vacation", expiry: "never" },
  { emoji: "🏠", text: "Working remotely", expiry: "today" },
  { emoji: "🎧", text: "Focusing", expiry: "4h" },
];

function _statusEmoji(st) {
  return st.emoji || STATUS_DEFAULT_EMOJI;
}

// "until 3:30 PM", "until Tomorrow 9:00 AM", "until Fri, Dec 26" — how long a
// status lasts, in the viewer's own time zone.
function statusExpiryText(expiresAt, now = Date.now()) {
  if (!expiresAt) return "";
  const at = new Date(expiresAt * 1000);
  const today = new Date(now);
  const sameDay = (a, b) => a.toDateString() === b.toDateString();
  const tomorrow = new Date(now);
  tomorrow.setDate(tomorrow.getDate() + 1);
  const time = at.toLocaleTimeString([], {
    hour: "numeric",
    minute: "2-digit",
  });
  if (sameDay(at, today)) return `until ${time}`;
  if (sameDay(at, tomorrow)) return `until tomorrow ${time}`;
  const withinWeek = at - today < 6 * 24 * 3600 * 1000;
  const date = at.toLocaleDateString(
    [],
    withinWeek
      ? { weekday: "long" }
      : { weekday: "short", month: "short", day: "numeric" },
  );
  return `until ${date} ${time}`;
}

// The status as one line of text, for titles and hover cards.
function statusSummary(st) {
  const words = st.text || "";
  const until = statusExpiryText(st.expires_at);
  return [words, until].filter(Boolean).join(" · ");
}

// Markup for the emoji badge beside a name. Present even with no status (as
// an empty span) so applyUserStatuses can fill it later without re-rendering
// the message.
function statusBadgeHtml(username) {
  const st = userStatuses[username];
  const user = escapeHtml(username);
  if (!st)
    return `<span class="user-status" data-status-user="${user}"></span>`;
  const summary = statusSummary(st);
  const title = escapeHtml(summary || "Status");
  const label = escapeHtml(summary ? `Status: ${summary}` : "Status");
  return `<span class="user-status" data-status-user="${user}" title="${title}" aria-label="${label}">${escapeHtml(_statusEmoji(st))}</span>`;
}

function _paintBadge(el, username) {
  const st = userStatuses[username];
  if (!st) {
    el.textContent = "";
    el.removeAttribute("title");
    el.removeAttribute("aria-label");
    return;
  }
  const summary = statusSummary(st);
  el.textContent = _statusEmoji(st);
  el.title = summary || "Status";
  el.setAttribute("aria-label", summary ? `Status: ${summary}` : "Status");
}

function _paintHoverCardStatus() {
  const card = document.getElementById("dm-hover-card");
  const el = document.getElementById("dm-hover-custom-status");
  if (!card || !el) return;
  const name = document.getElementById("dm-hover-name")?.textContent;
  const st = name ? userStatuses[name] : null;
  el.textContent = st ? `${_statusEmoji(st)} ${statusSummary(st)}`.trim() : "";
  el.style.display = st ? "" : "none";
}

function _paintAccountStatus() {
  const st = userStatuses[CURRENT_USER];
  const emoji = document.getElementById("account-status-emoji");
  const text = document.getElementById("account-status-text");
  const expiry = document.getElementById("account-status-expiry");
  const clear = document.getElementById("account-status-clear");
  if (!emoji || !text) return;
  emoji.textContent = st ? _statusEmoji(st) : STATUS_DEFAULT_EMOJI;
  text.textContent = st ? st.text || "Status set" : "Set a status";
  text.classList.toggle("placeholder", !st);
  if (expiry) {
    const until = st ? statusExpiryText(st.expires_at) : "";
    expiry.textContent = until;
    expiry.hidden = !until;
  }
  if (clear) clear.hidden = !st;
}

// SSE handler (and the initial fetch): everyone's current statuses.
function applyUserStatuses(map) {
  userStatuses = map && typeof map === "object" ? map : {};
  document.querySelectorAll(".user-status[data-status-user]").forEach((el) => {
    _paintBadge(el, el.dataset.statusUser);
  });
  _paintHoverCardStatus();
  _paintAccountStatus();
}

function refreshUserStatuses() {
  return fetch("/statuses")
    .then((r) => (r.ok ? r.json() : null))
    .then((map) => {
      if (map) applyUserStatuses(map);
    })
    .catch(() => {});
}

// ── Editor ──────────────────────────────────────────────────────────────────

// When a "clear after" choice runs out, as a Unix time — worked out here, in
// the user's own time zone, so "Today" means the end of *their* day.
function statusExpiryFor(choice, customValue, now = new Date()) {
  const plus = (ms) => (now.getTime() + ms) / 1000;
  switch (choice) {
    case "30m":
      return plus(30 * 60 * 1000);
    case "1h":
      return plus(60 * 60 * 1000);
    case "4h":
      return plus(4 * 60 * 60 * 1000);
    case "today": {
      const end = new Date(now);
      end.setHours(23, 59, 59, 0);
      return end.getTime() / 1000;
    }
    case "week": {
      // The end of Sunday: the working week and the weekend after it.
      const end = new Date(now);
      end.setDate(end.getDate() + ((7 - end.getDay()) % 7));
      end.setHours(23, 59, 59, 0);
      return end.getTime() / 1000;
    }
    case "custom": {
      if (!customValue) return Number.NaN;
      const at = new Date(customValue);
      return at.getTime() / 1000;
    }
    default:
      return null;
  }
}

const statusModal = document.getElementById("status-modal");

function _statusError(message) {
  const el = document.getElementById("status-error");
  if (el) el.textContent = message || "";
}

function _updateStatusCount() {
  const input = document.getElementById("status-text-input");
  const count = document.getElementById("status-text-count");
  if (input && count)
    count.textContent = `${input.value.length}/${STATUS_TEXT_MAX}`;
}

function _syncCustomExpiry() {
  const select = document.getElementById("status-expiry-select");
  const custom = document.getElementById("status-expiry-custom");
  if (!select || !custom) return;
  custom.hidden = select.value !== "custom";
  if (!custom.hidden && !custom.value) {
    // Default to an hour from now, rounded to the quarter hour.
    const d = new Date(Date.now() + 60 * 60 * 1000);
    d.setMinutes(Math.ceil(d.getMinutes() / 15) * 15, 0, 0);
    custom.value = _toLocalInputValue(d);
  }
  if (!custom.hidden) custom.min = _toLocalInputValue(new Date());
}

// <input type="datetime-local"> wants "YYYY-MM-DDTHH:MM" in local time.
function _toLocalInputValue(d) {
  const pad = (n) => String(n).padStart(2, "0");
  return (
    `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}` +
    `T${pad(d.getHours())}:${pad(d.getMinutes())}`
  );
}

function _buildStatusPresets() {
  const box = document.getElementById("status-presets");
  if (!box || box.childElementCount) return;
  for (const preset of STATUS_PRESETS) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "status-preset";
    b.textContent = `${preset.emoji} ${preset.text}`;
    b.addEventListener("click", () => {
      document.getElementById("status-emoji-input").value = preset.emoji;
      document.getElementById("status-text-input").value = preset.text;
      document.getElementById("status-expiry-select").value = preset.expiry;
      _syncCustomExpiry();
      _updateStatusCount();
      _statusError("");
    });
    box.appendChild(b);
  }
}

function openStatusEditor() {
  _buildStatusPresets();
  const st = userStatuses[CURRENT_USER];
  document.getElementById("status-emoji-input").value = st?.emoji || "";
  document.getElementById("status-text-input").value = st?.text || "";
  const select = document.getElementById("status-expiry-select");
  const custom = document.getElementById("status-expiry-custom");
  if (st?.expires_at) {
    // Re-opening a status with an expiry shows that exact time.
    select.value = "custom";
    custom.value = _toLocalInputValue(new Date(st.expires_at * 1000));
  } else {
    select.value = "never";
    custom.value = "";
  }
  _syncCustomExpiry();
  _updateStatusCount();
  _statusError("");
  openModal(statusModal, {
    display: "flex",
    focus: document.getElementById("status-text-input"),
  });
}

function closeStatusEditor() {
  if (typeof closeEmojiPicker === "function") closeEmojiPicker();
  closeModal(statusModal);
}

// The ▾ beside the emoji field: the app's emoji picker as a dropdown that
// fills the field (see openEmojiPicker in chat-reactions.js).
function openStatusEmojiPicker(event) {
  openEmojiPicker(event, document.getElementById("status-emoji-input"));
}

async function _postStatus(body) {
  const res = await fetch("/status", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const data = await res.json().catch(() => null);
  if (!res.ok) throw new Error(data?.error || "Couldn't save your status.");
  return data;
}

function _applyOwnStatus(st) {
  const next = { ...userStatuses };
  if (st) next[CURRENT_USER] = st;
  else delete next[CURRENT_USER];
  applyUserStatuses(next);
}

async function saveMyStatus() {
  const emoji = document.getElementById("status-emoji-input").value.trim();
  const text = document.getElementById("status-text-input").value.trim();
  const choice = document.getElementById("status-expiry-select").value;
  const custom = document.getElementById("status-expiry-custom").value;
  let expiresAt = null;
  if (text || emoji) {
    expiresAt = statusExpiryFor(choice, custom);
    if (Number.isNaN(expiresAt)) {
      _statusError("Pick a date and time for the status to clear.");
      return;
    }
    if (expiresAt !== null && expiresAt * 1000 <= Date.now()) {
      _statusError("That time has already passed.");
      return;
    }
  }
  try {
    const saved = await _postStatus({ emoji, text, expires_at: expiresAt });
    _applyOwnStatus(saved);
    closeStatusEditor();
  } catch (err) {
    _statusError(err.message);
  }
}

async function clearMyStatus() {
  try {
    const res = await fetch("/status", { method: "DELETE" });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    _applyOwnStatus(null);
  } catch {
    showToast("Couldn't clear your status.");
  }
}

document
  .getElementById("status-text-input")
  ?.addEventListener("input", _updateStatusCount);
document
  .getElementById("status-expiry-select")
  ?.addEventListener("change", _syncCustomExpiry);
// Enter in either field saves, like every other single-line dialog here.
["status-text-input", "status-emoji-input"].forEach((id) => {
  document.getElementById(id)?.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.isComposing) {
      e.preventDefault();
      void saveMyStatus();
    }
  });
});
statusModal?.addEventListener("click", (e) => {
  if (e.target === statusModal) closeStatusEditor();
});

// The hover card is filled by chat.html; add the status line whenever it is
// shown, without that code having to know about statuses.
const _hoverCard = document.getElementById("dm-hover-card");
if (_hoverCard && typeof MutationObserver === "function") {
  new MutationObserver(_paintHoverCardStatus).observe(_hoverCard, {
    attributes: true,
    attributeFilter: ["class"],
  });
}

globalThis.applyUserStatuses = applyUserStatuses;
globalThis.statusBadgeHtml = statusBadgeHtml;
globalThis.paintStatusBadge = _paintBadge;
globalThis.openStatusEditor = openStatusEditor;
globalThis.openStatusEmojiPicker = openStatusEmojiPicker;
globalThis.closeStatusEditor = closeStatusEditor;
globalThis.saveMyStatus = saveMyStatus;
globalThis.clearMyStatus = clearMyStatus;

void refreshUserStatuses();
