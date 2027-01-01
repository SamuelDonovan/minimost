// Reminders: "remind me about this message later".
//
// A reminder is private, like a bookmark: only the user who set it is ever told
// about it. The "Remind me…" item in a message's More (⋯) menu opens a small menu of preset
// times plus a date-and-time picker. When the time comes, the user gets a
// notification (in-app, plus an OS notification and the alert sound if those
// are switched on), and clicking it jumps to the message.
//
// The server holds the list. It arrives as the `reminders` SSE event, which is
// re-checked every few seconds so a reminder falls due even though nothing is
// written at that moment; each entry carries `due` once its time has passed.
// Every open tab sees that, so each asks POST /reminders/<id>/fire, and only
// the first gets {fired: true}: the reminder goes off once, not once per tab.

let pendingReminders = [];
// message id -> reminder, for the per-message repaint and the menu.
let remindersByMsg = new Map();
// Reminders this tab has already asked the server to fire.
const _firingReminders = new Set();
// Message id the menu is open for, or null.
let _reminderMenuMsgId = null;

const REMINDER_MARKER_SVG =
  '<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10" fill="currentColor" viewBox="0 0 16 16" aria-hidden="true">' +
  '<path d="M8 3.5a.5.5 0 0 0-1 0V9a.5.5 0 0 0 .252.434l3.5 2a.5.5 0 0 0 .496-.868L8 8.71z"/>' +
  '<path d="M8 16A8 8 0 1 0 8 0a8 8 0 0 0 0 16m7-8A7 7 0 1 1 1 8a7 7 0 0 1 14 0"/>' +
  "</svg>";

const reminderMenu = document.getElementById("reminder-menu");

// ── Times ────────────────────────────────────────────────────────────────────

// The preset choices offered in the menu, relative to *now*. "Tomorrow" and
// "Next week" land at 9:00 in the morning, local time.
function reminderPresets(now = new Date()) {
  const at = (ms) => new Date(now.getTime() + ms);
  const tomorrow = new Date(now);
  tomorrow.setDate(now.getDate() + 1);
  tomorrow.setHours(9, 0, 0, 0);
  // The coming Monday; a week on if today is Monday.
  const nextWeek = new Date(now);
  nextWeek.setDate(now.getDate() + ((8 - now.getDay()) % 7 || 7));
  nextWeek.setHours(9, 0, 0, 0);
  return [
    { label: "In 20 minutes", when: at(20 * 60 * 1000) },
    { label: "In 1 hour", when: at(60 * 60 * 1000) },
    { label: "In 3 hours", when: at(3 * 60 * 60 * 1000) },
    { label: "Tomorrow", when: tomorrow },
    { label: "Next week", when: nextWeek },
  ];
}

function _sameDay(a, b) {
  return (
    a.getFullYear() === b.getFullYear() &&
    a.getMonth() === b.getMonth() &&
    a.getDate() === b.getDate()
  );
}

// "today at 3:00 PM", "tomorrow at 9:00 AM" or "Mon, Dec 29 at 9:00 AM".
function formatReminderTime(when, now = new Date()) {
  const d = when instanceof Date ? when : new Date(when * 1000);
  const time = d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  const tomorrow = new Date(now);
  tomorrow.setDate(now.getDate() + 1);
  if (_sameDay(d, now)) return `today at ${time}`;
  if (_sameDay(d, tomorrow)) return `tomorrow at ${time}`;
  const opts = { weekday: "short", month: "short", day: "numeric" };
  if (d.getFullYear() !== now.getFullYear()) opts.year = "numeric";
  return `${d.toLocaleDateString([], opts)} at ${time}`;
}

// The value a datetime-local input takes for *date*, in local time.
function toDateTimeLocalValue(date) {
  const pad = (n) => String(n).padStart(2, "0");
  return (
    `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}` +
    `T${pad(date.getHours())}:${pad(date.getMinutes())}`
  );
}

// ── Time menus ───────────────────────────────────────────────────────────────
// Shared by the reminder menu below and the schedule menu (chat-scheduled.js).

// Fill *container* with one button per preset time, each calling onPick(date).
function renderTimePresets(container, onPick) {
  container.textContent = "";
  for (const p of reminderPresets()) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "reminder-preset";
    btn.setAttribute("role", "menuitem");
    const label = document.createElement("span");
    label.textContent = p.label;
    const when = document.createElement("span");
    when.className = "reminder-preset-when";
    when.textContent = formatReminderTime(p.when);
    btn.append(label, when);
    btn.onclick = () => onPick(p.when);
    container.appendChild(btn);
  }
}

// Set a datetime-local input to *ts* (Unix seconds), or to an hour from now.
function primeTimeInput(input, ts = null) {
  const now = Date.now();
  input.min = toDateTimeLocalValue(new Date(now + 60 * 1000));
  input.value = toDateTimeLocalValue(
    new Date(ts === null ? now + 60 * 60 * 1000 : ts * 1000),
  );
}

// The future time in a datetime-local input: { when } or { error }.
function readTimeInput(input) {
  const value = input?.value || "";
  // datetime-local values carry no zone, so new Date() reads them as local.
  const when = value ? new Date(value) : null;
  if (!when || Number.isNaN(when.getTime())) {
    return { error: "Pick a date and time." };
  }
  if (when.getTime() <= Date.now()) {
    return { error: "Pick a time in the future." };
  }
  return { when };
}

// Show *menu* next to *btn*, inside the window, and focus its first preset.
function showMenuAt(menu, btn) {
  menu.style.display = "block";
  if (btn?.getBoundingClientRect) {
    const rect = btn.getBoundingClientRect();
    const mw = menu.offsetWidth || 260;
    const mh = menu.offsetHeight || 320;
    let left = rect.right - mw;
    if (left < 8) left = 8;
    if (left + mw > globalThis.innerWidth - 8)
      left = globalThis.innerWidth - mw - 8;
    // Below the button, or above it when there is no room underneath.
    let top = rect.bottom + 4;
    if (top + mh > globalThis.innerHeight - 8)
      top = Math.max(8, rect.top - mh - 4);
    menu.style.left = `${left}px`;
    menu.style.top = `${top}px`;
  }
  btn?.setAttribute?.("aria-expanded", "true");
  menu.querySelector(".reminder-preset")?.focus();
}

// ── Markers ──────────────────────────────────────────────────────────────────

// Reflect pending reminders on loaded messages. Pass *nodes* to paint only a
// freshly rendered batch; with no argument every loaded message is re-checked.
function paintReminderMarkers(nodes = null) {
  const els = nodes || document.querySelectorAll("#chat .msg:not(.system-msg)");
  els.forEach((el) => {
    if (!el.classList?.contains("msg")) return;
    const r = remindersByMsg.get(Number(el.id.replace("msg-", "")));
    setMsgCaption(
      el,
      "reminder-marker",
      REMINDER_MARKER_SVG,
      r ? `Reminder ${formatReminderTime(r.remind_at)} · only you` : null,
      r ? "Reminders are private — nobody else is told" : "",
    );
  });
}

// ── Server state ─────────────────────────────────────────────────────────────

// Entry point for the SSE `reminders` event and every route's response.
function applyReminders(data) {
  pendingReminders = Array.isArray(data) ? data : [];
  remindersByMsg = new Map(pendingReminders.map((r) => [r.id, r]));
  paintReminderMarkers();
  if (_reminderMenuMsgId !== null) _renderReminderMenu();
  for (const r of pendingReminders) {
    if (r.due && !_firingReminders.has(r.reminder_id)) {
      void _fireReminder(r);
    }
  }
}

// One tab claims a reminder and makes the noise, but every tab shows it: the one
// that won may not be the one being looked at. Dismissing it in one tab
// dismisses it in all.
const _reminderTabs =
  typeof BroadcastChannel === "undefined"
    ? null
    : new BroadcastChannel(`minimost-reminders-${CURRENT_USER}`);
const _shownReminders = new Map(); // id → function that takes the toast away

_reminderTabs?.addEventListener("message", ({ data }) => {
  if (data.show) _showReminder(data.show);
  if (data.dismiss) _dismissReminder(data.dismiss);
});

function _dismissReminder(id) {
  _shownReminders.get(id)?.();
  _shownReminders.delete(id);
}

// Ask the server to claim a due reminder; announce it only if this tab won.
async function _fireReminder(r) {
  _firingReminders.add(r.reminder_id);
  try {
    const res = await fetch(`/reminders/${r.reminder_id}/fire`, {
      method: "POST",
    });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const body = await res.json();
    if (!body.fired) return;
    announceReminder(r);
    _reminderTabs?.postMessage({ show: r });
  } catch {
    // Try again on the next push.
    _firingReminders.delete(r.reminder_id);
  }
}

function _reminderChannelLabel(ch) {
  return globalThis._searchChannelLabel?.(ch) || ch;
}

function _jumpToReminder(r) {
  void revealMessage(r.channel, r.id, r.ts);
}

function _reminderText(r) {
  return r.content?.trim()
    ? messagePreviewText(r.content, 100)
    : "[attachment]";
}

// The toast stays until it is dealt with: somebody away from the screen would
// miss one that goes by itself, and the reminder is gone from the server.
function _showReminder(r) {
  const where = _reminderChannelLabel(r.channel);
  const dismiss = showToast(
    `Reminder: ${r.sender} in ${where} — ${_reminderText(r)}`,
    "info",
    0,
    () => _jumpToReminder(r),
    () => {
      _shownReminders.delete(r.reminder_id);
      _reminderTabs?.postMessage({ dismiss: r.reminder_id });
    },
  );
  _shownReminders.set(r.reminder_id, dismiss);
}

// Tell the user a reminder has gone off. The in-app toast always shows; the
// sound and the OS notification follow the user's notification settings. Like
// a mention, it is shown even while the page is in front, since the user asked
// for it.
function announceReminder(r) {
  const where = _reminderChannelLabel(r.channel);
  _showReminder(r);
  if (typeof playNotifSound === "function") playNotifSound();
  if (
    !nativeNotifEnabled ||
    !("Notification" in globalThis) ||
    Notification.permission !== "granted"
  ) {
    return;
  }
  const n = new Notification(`Reminder: ${r.sender} in ${where}`, {
    body: _reminderText(r),
    icon: "/static/web-app-manifest-192x192.png",
    tag: `minimost-reminder-${r.reminder_id}`,
  });
  n.onclick = () => {
    globalThis.focus();
    _jumpToReminder(r);
    n.close();
  };
}

async function _reminderRequest(url, options, failMessage) {
  try {
    const res = await fetch(url, options);
    if (!res.ok) {
      const text = (await res.text()).trim();
      _setReminderError(text || failMessage);
      return false;
    }
    applyReminders(await res.json());
    return true;
  } catch {
    _setReminderError(failMessage);
    return false;
  }
}

async function setReminder(msgId, when) {
  const ok = await _reminderRequest(
    "/reminders",
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        message_id: Number(msgId),
        remind_at: when.getTime() / 1000,
      }),
    },
    "Couldn't set that reminder.",
  );
  if (ok) {
    closeReminderMenu();
    showToast(
      `I'll remind you ${formatReminderTime(when)} — only you will be told`,
      "success",
    );
  }
  return ok;
}

async function cancelReminder(msgId) {
  const r = remindersByMsg.get(Number(msgId));
  if (!r) return false;
  const ok = await _reminderRequest(
    `/reminders/${r.reminder_id}`,
    { method: "DELETE" },
    "Couldn't cancel that reminder.",
  );
  if (ok) {
    closeReminderMenu();
    showToast("Reminder cancelled", "success");
  }
  return ok;
}

// ── Menu ─────────────────────────────────────────────────────────────────────

function _setReminderError(msg) {
  const el = document.getElementById("reminder-error");
  if (el) el.textContent = msg || "";
}

function _renderReminderMenu() {
  if (!reminderMenu || _reminderMenuMsgId === null) return;
  const msgId = _reminderMenuMsgId;
  const current = remindersByMsg.get(msgId);

  const currentEl = document.getElementById("reminder-current");
  if (currentEl) {
    currentEl.textContent = "";
    currentEl.hidden = !current;
    if (current) {
      const text = document.createElement("span");
      text.textContent = `Set for ${formatReminderTime(current.remind_at)}`;
      const cancel = document.createElement("button");
      cancel.type = "button";
      cancel.className = "reminder-cancel";
      cancel.textContent = "Cancel reminder";
      cancel.onclick = () => void cancelReminder(msgId);
      currentEl.append(text, cancel);
    }
  }

  const presetsEl = document.getElementById("reminder-presets");
  if (presetsEl) {
    renderTimePresets(presetsEl, (when) => void setReminder(msgId, when));
  }
}

function openReminderMenu(msgId, event) {
  event?.stopPropagation();
  if (!reminderMenu) return;
  closePopups();
  _reminderMenuMsgId = Number(msgId);
  _setReminderError("");
  const input = document.getElementById("reminder-custom-input");
  if (input) {
    const existing = remindersByMsg.get(_reminderMenuMsgId);
    primeTimeInput(input, existing ? existing.remind_at : null);
  }
  _renderReminderMenu();
  showMenuAt(reminderMenu, event?.currentTarget);
}

function closeReminderMenu() {
  if (!reminderMenu || _reminderMenuMsgId === null) return;
  document
    .querySelector(`#msg-${_reminderMenuMsgId} .more-btn`)
    ?.setAttribute("aria-expanded", "false");
  _reminderMenuMsgId = null;
  reminderMenu.style.display = "none";
}

// The "Set" button beside the date-and-time picker.
function submitCustomReminder() {
  if (_reminderMenuMsgId === null) return;
  const { when, error } = readTimeInput(
    document.getElementById("reminder-custom-input"),
  );
  if (error) {
    _setReminderError(error);
    return;
  }
  void setReminder(_reminderMenuMsgId, when);
}

(function initReminders() {
  document.addEventListener("click", (e) => {
    if (_reminderMenuMsgId === null) return;
    if (!reminderMenu?.contains(e.target)) closeReminderMenu();
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") closeReminderMenu();
  });
  document
    .getElementById("reminder-custom-input")
    ?.addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        submitCustomReminder();
      }
    });
})();

// Referenced from inline onclick handlers in chat.html, the message render
// paths and the SSE binding in chat-events.js.
globalThis.openReminderMenu = openReminderMenu;
globalThis.closeReminderMenu = closeReminderMenu;
globalThis.submitCustomReminder = submitCustomReminder;
globalThis.applyReminders = applyReminders;
globalThis.paintReminderMarkers = paintReminderMarkers;
