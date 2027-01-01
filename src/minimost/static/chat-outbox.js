// Messages that could not reach the server, sent when it is back.
//
// send() in chat.html hands a message over when its request never got an
// answer. It is shown at the bottom of its conversation, marked as not sent,
// and posted again when the connection returns.
//
// "No answer" does not mean "not received": the link may have dropped after the
// server stored the message. So every message carries an id made up here, and
// the server ignores an id it has already posted (chat.send).
//
// Text is kept in localStorage and survives a reload. Attachments cannot be,
// so the browser asks before leaving while one is waiting.
//
// Loaded after chat-drafts.js (storage) and chat-scheduled.js (row styling).

const _OUTBOX_RETRY_MS = 5000;
// After a reload, a message older than this waits for the user's say-so:
// something written yesterday may no longer be worth sending.
const _OUTBOX_STALE_MS = 60 * 60 * 1000;
// Answers that mean "not now" rather than "no".
const _OUTBOX_RETRY_STATUS = new Set([429, 502, 503, 504]);

let outbox = [];
let _outboxFlushing = false;
let _outboxTimer = null;

// crypto.randomUUID() only exists on HTTPS pages; getRandomValues() always does.
function newClientMsgId() {
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
}

// The queue is shared by every open tab. Each writes only its own changes into
// it, *gone* being the id of a message just sent or cancelled.
function _storeOutbox(gone = null) {
  const mine = outbox
    .filter((m) => !m.files.length)
    .map(({ id, channel: ch, text, replyId, queuedAt, error }) => ({
      id,
      channel: ch,
      text,
      replyId,
      queuedAt,
      error,
    }));
  const ids = new Set([gone, ...mine.map((m) => m.id)]);
  const others = readStored(_OUTBOX_KEY, []).filter((m) => !ids.has(m.id));
  writeStored(
    _OUTBOX_KEY,
    [...others, ...mine].sort((a, b) => a.queuedAt - b.queuedAt),
  );
}

// Another tab changed the queue: take its additions, and drop what it sent or
// cancelled. Two tabs sending the same message is harmless, since the server
// posts an id only once.
function _syncOutbox() {
  const known = new Map(outbox.map((m) => [m.id, m]));
  const stored = readStored(_OUTBOX_KEY, []).map((m) => {
    const mine = known.get(m.id);
    return mine ? Object.assign(mine, { error: m.error }) : { ...m, files: [] };
  });
  outbox = [...stored, ...outbox.filter((m) => m.files.length)].sort(
    (a, b) => a.queuedAt - b.queuedAt,
  );
  renderOutbox();
  _scheduleFlush();
}

function messageForm({ id, text, replyId, files }) {
  const form = new FormData();
  form.append("text", text);
  form.append("client_id", id);
  if (replyId !== null) form.append("reply_to_id", replyId);
  files.forEach((f) => form.append("files", f));
  return form;
}

// True while *ch* has messages waiting, so later ones queue up behind them
// instead of overtaking.
function outboxHolds(ch) {
  return outbox.some((m) => m.channel === ch && !m.error);
}

function queueUnsent(message) {
  outbox.push({ ...message, queuedAt: Date.now(), error: null });
  _outboxChanged();
  _scheduleFlush();
}

function _outboxChanged(gone = null) {
  _storeOutbox(gone);
  renderOutbox();
}

function _scheduleFlush() {
  clearTimeout(_outboxTimer);
  _outboxTimer = outbox.some((m) => !m.error)
    ? setTimeout(() => void flushOutbox(), _OUTBOX_RETRY_MS)
    : null;
}

// A file that was changed after it was attached can no longer be read, which
// looks just like being offline but would never get better.
async function _filesReadable(files) {
  try {
    await Promise.all(files.map((f) => f.slice(0, 1).arrayBuffer()));
    return true;
  } catch {
    return false;
  }
}

// Post one waiting message. Returns false if the rest should wait too.
async function _sendQueued(message) {
  let res;
  try {
    res = await fetch(`/send/${message.channel}`, {
      method: "POST",
      body: messageForm(message),
    });
  } catch {
    if (await _filesReadable(message.files)) return false;
    message.error = "a file changed or is gone. Attach it again";
    _outboxChanged();
    return true;
  }
  // Signed out meanwhile. The text is stored, and is sent after signing in.
  if (res.redirected || _OUTBOX_RETRY_STATUS.has(res.status)) return false;
  if (res.ok) {
    outbox = outbox.filter((m) => m !== message);
    if (message.channel === channel) void fetchMessages();
  } else {
    message.error = (await res.text()).trim() || "the server refused it";
  }
  _outboxChanged(res.ok ? message.id : null);
  return true;
}

// Send everything waiting, oldest first.
async function flushOutbox() {
  if (_outboxFlushing) return;
  _outboxFlushing = true;
  try {
    let next = outbox.find((m) => !m.error);
    while (next && (await _sendQueued(next))) {
      next = outbox.find((m) => !m.error);
    }
  } finally {
    _outboxFlushing = false;
    _scheduleFlush();
  }
}

function retryUnsent(id) {
  const message = outbox.find((m) => m.id === id);
  if (!message) return;
  message.error = null;
  _outboxChanged();
  void flushOutbox();
}

// Take a message out of the queue, handing its text back if the box is free.
function discardUnsent(id) {
  const message = outbox.find((m) => m.id === id);
  if (!message) return;
  outbox = outbox.filter((m) => m !== message);
  _outboxChanged(id);
  if (message.text && message.channel === channel && !msgBox.value) {
    msgBox.value = message.text;
    updateSendState();
    msgBox.focus();
  }
}

function _outboxRow(m) {
  const row = document.createElement("div");
  row.className = m.error
    ? "scheduled-msg outbox-msg failed"
    : "scheduled-msg outbox-msg";
  const status = document.createElement("div");
  status.className = "scheduled-status";
  const label = document.createElement("span");
  label.textContent = m.error
    ? `Not sent: ${m.error}`
    : "Not sent yet · will send when the connection is back";
  status.append(
    label,
    _scheduledAction(m.error ? "Send now" : "Try now", () => retryUnsent(m.id)),
    _scheduledAction("Cancel", () => discardUnsent(m.id)),
  );
  const body = document.createElement("div");
  body.className = "msg-body";
  if (m.text) body.innerHTML = `<div class="text">${formatText(m.text)}</div>`;
  for (const f of m.files) {
    const name = document.createElement("div");
    name.textContent = f.name;
    body.appendChild(name);
  }
  row.append(status, body);
  return row;
}

function renderOutbox() {
  document.getElementById("outbox-list")?.remove();
  const here = outbox.filter((m) => m.channel === channel);
  if (!here.length) return;
  const chat = document.getElementById("chat");
  const list = document.createElement("section");
  list.id = "outbox-list";
  list.setAttribute("aria-label", "Messages not sent yet");
  list.append(...here.map(_outboxRow));
  chat.appendChild(list);
  if (chatFollowsBottom) chat.scrollTop = chat.scrollHeight;
}

// Keep the list last in the conversation; see placeScheduled().
function placeOutbox() {
  const list = document.getElementById("outbox-list");
  if (!list) renderOutbox();
  else if (list.nextElementSibling) list.parentNode.appendChild(list);
}

(function initOutbox() {
  outbox = readStored(_OUTBOX_KEY, []).map((m) => ({
    ...m,
    files: [],
    error:
      m.error ||
      (Date.now() - m.queuedAt > _OUTBOX_STALE_MS
        ? "the connection was lost"
        : null),
  }));
  if (outbox.length) void flushOutbox();
  addEventListener("online", () => void flushOutbox());
  addEventListener("storage", (e) => {
    if (e.key === _OUTBOX_KEY) _syncOutbox();
  });
  addEventListener("beforeunload", (e) => {
    if (outbox.some((m) => m.files.length)) e.preventDefault();
  });
})();

globalThis.newClientMsgId = newClientMsgId;
globalThis.messageForm = messageForm;
globalThis.outboxHolds = outboxHolds;
globalThis.queueUnsent = queueUnsent;
globalThis.flushOutbox = flushOutbox;
globalThis.placeOutbox = placeOutbox;
