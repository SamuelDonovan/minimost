// ── Meetings ─────────────────────────────────────────────────────────────────
//
// A meeting is a link that anyone with an account can join by. The link is a
// lasting address; the call held there is an ordinary one (chat-calls.js) whose
// channel is "meeting:<id>". This file owns the two dialogs around it: the list
// of your own meetings, and the prompt a link opens.

const meetingsModal = document.getElementById("meetings-modal");
const meetingJoinModal = document.getElementById("meeting-join-modal");

// The meeting the join prompt is asking about.
let promptedMeeting = null;
let _joiningMeeting = false;

// The browser builds the link, from the address it reached the server by, so
// the server never has to trust the Host header.
function meetingLink(meeting) {
  return `${globalThis.location.origin}/meet/${meeting.token}`;
}

// ── Your meetings ────────────────────────────────────────────────────────────

function openMeetingsModal() {
  if (!meetingsModal) return;
  const title = document.getElementById("meeting-title");
  title.value = `${CURRENT_USER}'s meeting`;
  document.getElementById("meeting-error").textContent = "";
  // On the server's own machine the link would name that machine to itself.
  document.getElementById("meeting-local-warning").hidden = ![
    "localhost",
    "127.0.0.1",
    "[::1]",
  ].includes(globalThis.location.hostname);
  openModal(meetingsModal, { focus: title });
  title.select();
  void loadMeetings();
}

function closeMeetingsModal() {
  closeModal(meetingsModal);
}

function _meetingExpiry(expiresTs) {
  const when = new Date(expiresTs * 1000);
  const time = when.toLocaleTimeString([], {
    hour: "numeric",
    minute: "2-digit",
  });
  if (when.toDateString() === new Date().toDateString())
    return `Expires today at ${time}`;
  const day = when.toLocaleDateString([], {
    weekday: "short",
    month: "short",
    day: "numeric",
  });
  return `Expires ${day} at ${time}`;
}

function _meetingButton(label, onClick) {
  const btn = document.createElement("button");
  btn.type = "button";
  btn.textContent = label;
  btn.addEventListener("click", () => onClick(btn));
  return btn;
}

function _meetingRow(meeting) {
  const row = document.createElement("li");
  row.className = "meeting-row";

  const title = document.createElement("div");
  title.className = "meeting-row-title";
  title.textContent = meeting.title;
  const meta = document.createElement("div");
  meta.className = "meeting-row-meta";
  meta.textContent = _meetingExpiry(meeting.expires_ts);

  // Shown rather than only copied, so there is something to select by hand
  // where the clipboard is unavailable.
  const link = document.createElement("input");
  link.type = "text";
  link.readOnly = true;
  link.value = meetingLink(meeting);
  link.setAttribute("aria-label", `Link to ${meeting.title}`);
  link.addEventListener("focus", () => link.select());

  const actions = document.createElement("div");
  actions.className = "meeting-row-actions";
  actions.append(
    _meetingButton("Copy link", () => _copyMeetingLink(link)),
    _meetingButton("Join", () => {
      closeMeetingsModal();
      openMeetingPrompt(meeting);
    }),
    _meetingButton("Revoke", (btn) => _revokeMeeting(meeting, btn)),
  );
  row.append(title, meta, link, actions);
  return row;
}

async function _copyMeetingLink(input) {
  try {
    await navigator.clipboard.writeText(input.value);
    showToast("Meeting link copied", "success");
  } catch {
    input.focus();
    showToast("Could not copy — select the link and copy it by hand");
  }
}

async function loadMeetings() {
  const list = document.getElementById("meeting-list");
  let meetings;
  try {
    const resp = await fetch("/meetings");
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    meetings = await resp.json();
  } catch {
    showToast("Could not load your meetings");
    return;
  }
  list.replaceChildren(...meetings.map(_meetingRow));
  document.getElementById("meeting-list-head").hidden = !meetings.length;
}

async function createMeeting() {
  const title = document.getElementById("meeting-title");
  const error = document.getElementById("meeting-error");
  const btn = document.getElementById("meeting-create-btn");
  error.textContent = "";
  if (!title.value.trim()) {
    error.textContent = "Give the meeting a title.";
    title.focus();
    return;
  }
  btn.disabled = true;
  try {
    const resp = await fetch("/meetings", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        title: title.value,
        expires_in_hours: Number(
          document.getElementById("meeting-expiry").value,
        ),
      }),
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      error.textContent = data.error || "Could not create the meeting.";
      return;
    }
    await loadMeetings();
    // Newest first, so this is the new meeting's "Copy link".
    document
      .querySelector("#meeting-list .meeting-row-actions button")
      ?.focus();
  } catch {
    error.textContent = "Could not reach the server.";
  } finally {
    btn.disabled = false;
  }
}

// Revoking cannot be undone and breaks a link other people may be holding, so
// the first click only arms the button.
async function _revokeMeeting(meeting, btn) {
  if (!btn.classList.contains("confirming")) {
    btn.classList.add("confirming");
    btn.textContent = "Click again to revoke";
    return;
  }
  try {
    const resp = await fetch(`/meetings/${meeting.id}/revoke`, {
      method: "POST",
    });
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
  } catch {
    showToast("Could not revoke the meeting");
    return;
  }
  await loadMeetings();
}

// ── Joining ──────────────────────────────────────────────────────────────────

// Joining always takes a click here, even straight from a link: nobody should
// be put on a call by following one, and the click is what lets the browser
// play the other participants' audio.
function openMeetingPrompt(meeting) {
  if (!meetingJoinModal) return;
  if (activeCallId) {
    showToast("Leave the call you are on before joining a meeting");
    return;
  }
  promptedMeeting = meeting;
  document.getElementById("meeting-join-title").textContent = meeting.title;
  document.getElementById("meeting-join-user").textContent = CURRENT_USER;
  openModal(meetingJoinModal, {
    focus: document.getElementById("meeting-join-btn"),
  });
}

function closeMeetingPrompt() {
  if (!promptedMeeting) return;
  promptedMeeting = null;
  closeModal(meetingJoinModal);
  if (!activeCallId) leaveMeetingUrl();
}

async function joinMeeting() {
  const meeting = promptedMeeting;
  if (!meeting || _joiningMeeting || activeCallId) return;
  if (!_requireSecureContext()) return;

  const btn = document.getElementById("meeting-join-btn");
  _joiningMeeting = true;
  btn.disabled = true;
  try {
    const resp = await fetch(`/meet/${meeting.token}/join`, { method: "POST" });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok || !data.call_id) {
      showToast(data.error || "Could not join the meeting");
      return;
    }
    meetingTitles[data.channel] = data.title;
    const entering = _enterCall(
      data.call_id,
      data.channel,
      data.last_signal_id,
    );
    // The address stays on the meeting while the call lasts, so refreshing the
    // page offers the way back in.
    history.replaceState(null, "", `/meet/${meeting.token}`);
    closeMeetingPrompt();
    await entering;
  } catch {
    showToast("Could not join the meeting");
  } finally {
    _joiningMeeting = false;
    btn.disabled = false;
  }
}

// ── Wiring ───────────────────────────────────────────────────────────────────

document
  .getElementById("new-meeting-btn")
  ?.addEventListener("click", openMeetingsModal);
document.getElementById("meeting-form")?.addEventListener("submit", (e) => {
  e.preventDefault();
  void createMeeting();
});
document
  .getElementById("meeting-join-btn")
  ?.addEventListener("click", () => void joinMeeting());

// Clicking the backdrop dismisses, matching every other modal in the app.
meetingsModal?.addEventListener("click", (e) => {
  if (e.target === meetingsModal) closeMeetingsModal();
});
meetingJoinModal?.addEventListener("click", (e) => {
  if (e.target === meetingJoinModal) closeMeetingPrompt();
});

// A meeting link in a message opens in this tab (see _linkifyEscaped), which
// reloads the page and would drop a call in progress.
document.addEventListener("click", (e) => {
  if (!activeCallId || e.ctrlKey || e.metaKey || e.shiftKey) return;
  if (!e.target.closest?.("a.meeting-link")) return;
  e.preventDefault();
  showToast("Leave the call you are on before joining a meeting");
});

document.addEventListener("DOMContentLoaded", () => {
  if (typeof PENDING_MEETING !== "undefined" && PENDING_MEETING)
    openMeetingPrompt(PENDING_MEETING);
});
