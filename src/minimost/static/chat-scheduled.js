// Scheduled messages: written now, sent later.
//
// The clock button beside Send opens a menu of times; picking one posts what is
// in the composer to POST /schedule/<channel> instead of /send/<channel>. Until
// it is sent, the message is shown to its sender alone, dashed and labelled
// "not sent yet", at the bottom of the conversation it is going to.
//
// The server holds the list and does the sending, so nothing here has to be
// open when the time comes. The list arrives as the `scheduled` SSE event and
// from every route's response. When a message is sent it leaves the list and
// arrives like any other message, with `scheduled_for` set (scheduledMarkerHtml).
//
// Loaded after chat-reminders.js, whose time menu helpers it shares.

let scheduledMessages = [];
// What the open menu picks a time for: "new" for the composer's contents, the
// id of a scheduled message being moved, or null while the menu is closed.
let _scheduleMenuFor = null;
let _scheduleMenuBtn = null;

// Sent this much after its time, a message is labelled as late. Well above the
// second or so an ordinary delivery takes.
const SCHEDULED_LATE_SEC = 60;

const scheduleMenu = document.getElementById("schedule-menu");

// ── Sent messages ────────────────────────────────────────────────────────────

// The caption on a message that was scheduled, for everyone who can see it;
// "" for any other message. Used by _buildMsgHtml in chat.html.
function scheduledMarkerHtml(m) {
  if (!m.scheduled_for) return "";
  const late = m.ts - m.scheduled_for > SCHEDULED_LATE_SEC;
  const who =
    m.sender === CURRENT_USER ? "Scheduled by you" : "Scheduled message";
  const when = new Date(m.scheduled_for * 1000).toLocaleString([], {
    dateStyle: "full",
    timeStyle: "short",
  });
  const title = late
    ? `Scheduled for ${when}, but sent late because the server was unavailable`
    : `Scheduled for ${when}`;
  return (
    `<div class="scheduled-marker" title="${escapeHtml(title)}">` +
    `${REMINDER_MARKER_SVG}${who}${late ? " · sent late" : ""}</div>`
  );
}

// ── Pending messages ─────────────────────────────────────────────────────────

function _scheduledAction(label, onClick) {
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "scheduled-action";
  btn.textContent = label;
  btn.onclick = onClick;
  return btn;
}

function _scheduledRow(s) {
  const row = document.createElement("div");
  // Deliberately not a .msg: it cannot be replied to, reacted to, selected or
  // grouped, and has no message id.
  row.className = s.error ? "scheduled-msg failed" : "scheduled-msg";
  row.dataset.scheduledId = String(s.id);

  const status = document.createElement("div");
  status.className = "scheduled-status";
  status.innerHTML = REMINDER_MARKER_SVG;
  const label = document.createElement("span");
  label.textContent = s.error
    ? `Not sent: ${s.error}`
    : `Scheduled for ${formatReminderTime(s.send_at)} · not sent yet`;
  status.append(
    label,
    _scheduledAction("Change time", (e) => openScheduleMenu(e, s.id)),
    _scheduledAction("Cancel", () => void cancelScheduled(s.id)),
  );

  const body = document.createElement("div");
  body.className = "msg-body";
  const text = s.content.trim()
    ? `<div class="text">${formatText(s.content)}</div>`
    : "";
  const quoted = s.reply_to_id
    ? `<div class="quoted-msg" id="quoted-scheduled-${s.id}" data-msg-action="jump" data-target-id="${s.reply_to_id}"><em>Loading…</em></div>`
    : "";
  body.innerHTML = quoted + text + s.filenames.map(attachmentHtml).join("");

  row.append(status, body);
  _checkDeletedFiles(row);
  return row;
}

// Draw the open conversation's pending messages, replacing what was there.
function renderScheduled() {
  document.getElementById("scheduled-list")?.remove();
  const here = scheduledMessages.filter((s) => s.channel === channel);
  if (!here.length) return;
  const list = document.createElement("section");
  list.id = "scheduled-list";
  list.setAttribute("aria-label", "Scheduled messages, not sent yet");
  // Inside the #chat live region, but not news: it is the user's own doing, and
  // it is moved every time a message arrives above it.
  list.setAttribute("aria-live", "off");
  list.append(...here.map(_scheduledRow));
  document.getElementById("chat").appendChild(list);
  for (const s of here) {
    if (s.reply_to_id) loadQuotedMsg(`scheduled-${s.id}`, s.reply_to_id);
  }
  globalThis.placeOutbox?.();
}

// Keep the pending messages below everything already sent. The render paths in
// chat.html append to #chat, so they call this once they are done; it also
// draws the list again after a channel switch has emptied #chat.
function placeScheduled() {
  const list = document.getElementById("scheduled-list");
  if (!list) renderScheduled();
  else if (list.nextElementSibling) list.parentNode.appendChild(list);
  globalThis.placeOutbox?.(); // unsent messages go below the scheduled ones
}

// Entry point for the SSE `scheduled` event and every route's response.
function applyScheduled(data) {
  const failed = new Set(
    scheduledMessages.filter((s) => s.error).map((s) => s.id),
  );
  scheduledMessages = Array.isArray(data) ? data : [];
  for (const s of scheduledMessages) {
    if (s.error && !failed.has(s.id) && s.channel !== channel) {
      showToast(
        `A scheduled message was not sent: ${s.error}`,
        "error",
        15000,
        () => switchChannel(s.channel),
      );
    }
  }
  renderScheduled();
}

async function _scheduledRequest(id, options, failMessage) {
  try {
    const res = await fetch(`/scheduled/${id}`, options);
    if (!res.ok) {
      await showResponseToast(res, failMessage);
      return false;
    }
    applyScheduled(await res.json());
    return true;
  } catch {
    showToast(failMessage);
    return false;
  }
}

async function cancelScheduled(id) {
  const s = scheduledMessages.find((m) => m.id === id);
  const ok = await _scheduledRequest(
    id,
    { method: "DELETE" },
    "Couldn't cancel that message.",
  );
  if (!ok) return false;
  // Hand the text back rather than throwing it away, unless that would
  // overwrite something. This is also how to edit a scheduled message.
  const restore =
    s?.content.trim() &&
    s.channel === channel &&
    !msgBox.value &&
    !composerLocked();
  if (restore) {
    msgBox.value = s.content;
    updateSendState();
    msgBox.focus();
  }
  showToast(
    restore
      ? "Scheduled message cancelled. Its text is back in the message box."
      : "Scheduled message cancelled",
    "success",
  );
  return true;
}

async function _moveScheduled(id, when) {
  const ok = await _scheduledRequest(
    id,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ send_at: when.getTime() / 1000 }),
    },
    "Couldn't change the time.",
  );
  if (ok) showToast(`Will be sent ${formatReminderTime(when)}`, "success");
}

// ── Menu ─────────────────────────────────────────────────────────────────────

function _pickScheduleTime(when) {
  const target = _scheduleMenuFor;
  closeScheduleMenu();
  if (target === "new") send(when);
  else if (target !== null) void _moveScheduled(target, when);
}

function openScheduleMenu(event, scheduledId = null) {
  event?.stopPropagation();
  if (!scheduleMenu) return;
  const target = scheduledId ?? "new";
  if (_scheduleMenuFor === target) {
    closeScheduleMenu(); // a second click on the button toggles it shut
    return;
  }
  if (target === "new" && sendBtn.classList.contains("inactive")) {
    showToast("Write a message first, then pick when to send it.", "info");
    msgBox.focus();
    return;
  }
  closePopups();
  _scheduleMenuFor = target;
  _scheduleMenuBtn = event?.currentTarget || null;
  document.getElementById("schedule-error").textContent = "";
  const current = scheduledMessages.find((s) => s.id === scheduledId);
  primeTimeInput(
    document.getElementById("schedule-custom-input"),
    current && !current.error ? current.send_at : null,
  );
  renderTimePresets(
    document.getElementById("schedule-presets"),
    _pickScheduleTime,
  );
  showMenuAt(scheduleMenu, _scheduleMenuBtn);
}

function closeScheduleMenu() {
  if (_scheduleMenuFor === null) return;
  _scheduleMenuBtn?.setAttribute("aria-expanded", "false");
  _scheduleMenuFor = null;
  _scheduleMenuBtn = null;
  scheduleMenu.style.display = "none";
}

function submitCustomSchedule() {
  if (_scheduleMenuFor === null) return;
  const { when, error } = readTimeInput(
    document.getElementById("schedule-custom-input"),
  );
  if (error) document.getElementById("schedule-error").textContent = error;
  else _pickScheduleTime(when);
}

(function initScheduled() {
  document.addEventListener("click", (e) => {
    if (!scheduleMenu?.contains(e.target)) closeScheduleMenu();
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") closeScheduleMenu();
  });
  document
    .getElementById("schedule-custom-input")
    ?.addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        submitCustomSchedule();
      }
    });
})();

// Referenced from inline onclick handlers and the render paths in chat.html,
// and the SSE binding in chat-events.js.
globalThis.openScheduleMenu = openScheduleMenu;
globalThis.closeScheduleMenu = closeScheduleMenu;
globalThis.submitCustomSchedule = submitCustomSchedule;
globalThis.scheduledMarkerHtml = scheduledMarkerHtml;
globalThis.placeScheduled = placeScheduled;
globalThis.applyScheduled = applyScheduled;
