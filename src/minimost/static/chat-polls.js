// Polls: the card under a poll's question, voting, and the dialog that makes one.
//
// A poll is a message whose text is the question; what belongs to the poll comes
// in its `poll` key (chat.polls_for on the server). A vote shows at once and is
// saved behind it. Until it is saved it is laid over whatever the server sends,
// so a change by someone else meanwhile does not undo it on screen.

const MAX_POLL_OPTIONS = 20;
const POLL_TICK_MS = 10000;

const pollsById = new Map(); // message id → the poll, as last sent
const _pollVotes = new Map(); // message id → option ids not yet saved
const _pollNamesShown = new Set(); // message ids whose voters are listed

function _isPollOver(poll) {
  return (
    poll.ended || (!!poll.closes_ts && poll.closes_ts * 1000 <= Date.now())
  );
}

const _myPollVotes = (poll) =>
  poll.options.filter((o) => o.mine).map((o) => o.id);

// *poll* as it is once the viewer's votes are *ids*.
function withMyVotes(poll, ids) {
  const had = _myPollVotes(poll).length > 0;
  const options = poll.options.map((option) => {
    const mine = ids.includes(option.id);
    if (mine === option.mine) return option;
    const changed = {
      ...option,
      mine,
      votes: option.votes + (mine ? 1 : -1),
    };
    if (option.voters) {
      const others = option.voters.filter((name) => name !== CURRENT_USER);
      changed.voters = mine ? [...others, CURRENT_USER] : others;
    }
    return changed;
  });
  const voters = poll.voters + Number(ids.length > 0) - Number(had);
  return { ...poll, options, voters };
}

function _shownPoll(id) {
  const poll = pollsById.get(id);
  const unsaved = _pollVotes.get(id);
  return poll && unsaved ? withMyVotes(poll, unsaved) : poll;
}

// ── The card ─────────────────────────────────────────────────────────────────

function _pollTimeLeft(poll) {
  if (_isPollOver(poll)) return "Ended";
  if (!poll.closes_ts) return "";
  const minutes = Math.ceil((poll.closes_ts * 1000 - Date.now()) / 60000);
  if (minutes < 60) return `Ends in ${minutes} min`;
  const hours = Math.round(minutes / 60);
  if (hours < 48) return `Ends in ${_plural(hours, "hour")}`;
  return `Ends in ${Math.round(hours / 24)} days`;
}

function _pollOptionHtml(id, poll, option, { over, most, names }) {
  const won = over && option.votes > 0 && option.votes === most;
  const classes = ["poll-option"];
  if (option.mine) classes.push("mine");
  if (won) classes.push("won");
  const count = _plural(option.votes, "vote");
  const label = escapeHtml(option.label);
  // Out of everyone who voted, so that with several picks a bar still says how
  // many of them wanted it.
  const bar = `<progress max="${Math.max(poll.voters, 1)}" value="${option.votes}" aria-hidden="true"></progress>`;
  const who =
    names && option.voters?.length
      ? `<div class="poll-names">${escapeHtml(option.voters.join(", "))}</div>`
      : "";
  return (
    `<button type="button" class="${classes.join(" ")}" data-msg-action="poll-vote" data-target-id="${id}" data-option="${option.id}"` +
    ` aria-pressed="${option.mine}" aria-label="${label}, ${count}"${over ? " disabled" : ""}>${bar}` +
    `<span class="poll-mark${poll.multiple ? " square" : ""}" aria-hidden="true"></span>` +
    `<span class="poll-label">${label}</span><span class="poll-count">${option.votes}</span></button>${who}`
  );
}

function _pollButton(id, action, text) {
  return `<button type="button" class="poll-link" data-msg-action="${action}" data-target-id="${id}">${text}</button>`;
}

function _pollFootHtml(id, poll, own) {
  const over = _isPollOver(poll);
  const people = poll.voters === 1 ? "person" : "people";
  const facts = [
    poll.voters ? `${poll.voters} ${people} voted` : "No votes yet",
  ];
  if (poll.multiple && !over) facts.push("Pick any number");
  if (poll.anonymous) facts.push("Anonymous");
  const left = _pollTimeLeft(poll);
  if (left) facts.push(`<span class="poll-time">${left}</span>`);

  let buttons = "";
  if (!poll.anonymous && poll.voters) {
    const shown = _pollNamesShown.has(id);
    buttons += _pollButton(
      id,
      "poll-names",
      shown ? "Hide names" : "Who voted",
    );
  }
  if (!over && own) buttons += _pollButton(id, "poll-end", "End poll");
  return `<span>${facts.join(" · ")}</span>${buttons}`;
}

function _pollBodyHtml(id, own) {
  const poll = _shownPoll(id);
  const over = _isPollOver(poll);
  const view = {
    over,
    most: Math.max(...poll.options.map((o) => o.votes)),
    names: _pollNamesShown.has(id),
  };
  const options = poll.options
    .map((option) => _pollOptionHtml(id, poll, option, view))
    .join("");
  return `${options}<div class="poll-foot">${_pollFootHtml(id, poll, own)}</div>`;
}

function _canAddPollOption(own, poll) {
  return (
    (poll.open_options || own) &&
    !_isPollOver(poll) &&
    poll.options.length < MAX_POLL_OPTIONS
  );
}

// The card for message *m*, or "" when it is not a poll.
function pollHtml(m) {
  if (!m.poll) return "";
  pollsById.set(m.id, m.poll);
  const own = m.sender === CURRENT_USER;
  return (
    `<div class="poll${own ? " poll-mine" : ""}" id="poll-${m.id}" data-poll="${m.id}" role="group" aria-label="Poll">` +
    `<div class="poll-body">${_pollBodyHtml(m.id, own)}</div>` +
    `<form class="poll-add" autocomplete="off"${_canAddPollOption(own, m.poll) ? "" : " hidden"}><input type="text" maxlength="100" placeholder="Add an option…" aria-label="Add an option"><button type="submit">Add</button></form></div>`
  );
}

// Draw the card again in place, keeping the keyboard where it was and letting
// the bars grow from where they were.
function repaintPoll(id, card = document.getElementById(`poll-${id}`)) {
  const poll = _shownPoll(id);
  if (!card || !poll) return;
  const focused = card.contains(document.activeElement)
    ? document.activeElement.dataset
    : null;
  const before = new Map(
    Array.from(card.querySelectorAll(".poll-option"), (el) => {
      const { max, value } = el.querySelector("progress");
      return [el.dataset.option, value / max];
    }),
  );
  const own = card.classList.contains("poll-mine");
  const body = card.querySelector(".poll-body");
  body.innerHTML = _pollBodyHtml(id, own);
  card.querySelector(".poll-add").hidden = !_canAddPollOption(own, poll);

  const grow = [];
  body.querySelectorAll(".poll-option").forEach((el) => {
    const bar = el.querySelector("progress");
    const { value } = bar;
    bar.value = (before.get(el.dataset.option) || 0) * bar.max;
    grow.push(() => {
      bar.value = value;
    });
    if (focused?.option === el.dataset.option) el.focus();
  });
  // Two frames: the starting width has to be drawn for there to be a change.
  requestAnimationFrame(() =>
    requestAnimationFrame(() => grow.forEach((run) => run())),
  );
  if (focused?.msgAction && !focused.option) {
    body.querySelector(`[data-msg-action="${focused.msgAction}"]`)?.focus();
  }
}

// Run *render*, which replaces the contents of message *row*, without losing the
// poll card in it: somebody may be typing an option while others vote.
function keepPollCard(row, render) {
  const card = row.querySelector(".poll");
  const focused = card?.contains(document.activeElement)
    ? document.activeElement
    : null;
  render();
  const fresh = row.querySelector(".poll");
  if (!fresh) return;
  const id = Number(fresh.dataset.poll);
  if (card) {
    fresh.replaceWith(card);
    focused?.focus({ preventScroll: true });
  }
  repaintPoll(id, card || fresh);
}

// ── Voting ───────────────────────────────────────────────────────────────────

async function _pollRequest(path, body) {
  const res = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  }).catch(() => null);
  if (!res) return { error: "No connection. Try again in a moment." };
  const data = await res.json().catch(() => null);
  if (res.ok && data) return { data };
  return { error: data?.error || "That didn't work. Try again." };
}

// Save the votes of one poll, one request at a time: two quick clicks could
// otherwise arrive in the wrong order.
async function _savePollVotes(id) {
  for (;;) {
    const ids = _pollVotes.get(id);
    const { error } = await _pollRequest(`/polls/${id}/vote`, { options: ids });
    if (!error && _pollVotes.get(id) !== ids) continue;
    _pollVotes.delete(id);
    if (error) showToast(error);
    else pollsById.set(id, withMyVotes(pollsById.get(id), ids));
    repaintPoll(id);
    return;
  }
}

function votePoll(id, optionId) {
  const poll = _shownPoll(id);
  if (!poll || _isPollOver(poll)) return;
  const mine = _myPollVotes(poll);
  let ids = poll.multiple ? [...mine, optionId] : [optionId];
  if (mine.includes(optionId)) ids = mine.filter((o) => o !== optionId);
  const saving = _pollVotes.has(id);
  _pollVotes.set(id, ids);
  repaintPoll(id);
  if (!saving) void _savePollVotes(id);
}

function togglePollNames(id) {
  if (!_pollNamesShown.delete(id)) _pollNamesShown.add(id);
  repaintPoll(id);
}

// It cannot be undone, so the first click only arms the button.
async function endPoll(id, button) {
  if (!button.dataset.armed) {
    button.dataset.armed = "1";
    button.textContent = "Click again to end";
    return;
  }
  const { data, error } = await _pollRequest(`/polls/${id}/close`, {});
  if (error) showToast(error);
  else pollsById.set(id, data);
  repaintPoll(id);
}

async function _addPollOption(form) {
  const id = Number(form.closest(".poll").dataset.poll);
  const input = form.querySelector("input");
  const label = input.value.trim();
  if (!label || form.dataset.busy) return;
  form.dataset.busy = "1";
  const { data, error } = await _pollRequest(`/polls/${id}/options`, { label });
  delete form.dataset.busy;
  if (error) {
    showToast(error);
    return;
  }
  input.value = "";
  pollsById.set(id, data);
  repaintPoll(id);
}

document.addEventListener("submit", (e) => {
  if (!e.target.matches?.(".poll-add")) return;
  e.preventDefault();
  void _addPollOption(e.target);
});

// Count down, and end a poll on screen when its time comes.
setInterval(() => {
  document.querySelectorAll(".poll").forEach((card) => {
    const id = Number(card.dataset.poll);
    const poll = pollsById.get(id);
    const shown = card.querySelector(".poll-time");
    if (poll && shown && shown.textContent !== _pollTimeLeft(poll)) {
      repaintPoll(id, card);
    }
  });
}, POLL_TICK_MS);

// ── The dialog ───────────────────────────────────────────────────────────────

const pollModal = document.getElementById("poll-modal");
const pollForm = document.getElementById("poll-form");
const pollQuestion = document.getElementById("poll-question");
const pollOptionList = document.getElementById("poll-option-list");
const pollError = document.getElementById("poll-error");

let _pollChannel = null; // where the open dialog will post
let _pollFromBox = false; // the message box holds the /poll it came from
let _pollClientId = null; // the same for every try at posting this poll

const _pollOptionInputs = () => [...pollOptionList.querySelectorAll("input")];

function _addPollRow(value = "") {
  const input = document.createElement("input");
  input.type = "text";
  input.maxLength = 100;
  input.value = value;
  pollOptionList.appendChild(input);
}

// There is always one empty row to type the next option in.
function _updatePollRows() {
  const inputs = _pollOptionInputs();
  if (inputs.length < MAX_POLL_OPTIONS && inputs.every((i) => i.value.trim())) {
    _addPollRow();
  }
  _pollOptionInputs().forEach((input, i) => {
    input.placeholder = i < 2 ? `Option ${i + 1}` : "Another option";
    input.setAttribute("aria-label", `Option ${i + 1}`);
  });
}

function _fillPollDialog(question, options) {
  pollForm.reset();
  pollOptionList.textContent = "";
  pollQuestion.value = question;
  options.forEach((option) => _addPollRow(option));
  while (_pollOptionInputs().length < 2) _addPollRow();
  _updatePollRows();
  _pollClientId = newClientMsgId();
}

// A poll that was not posted is still there the next time.
function openPollDialog() {
  if (channel === MENTIONS_CHANNEL) {
    showToast("Open a conversation first, then make a poll in it.", "info");
    return;
  }
  closePopups();
  if (!_pollOptionInputs().length) _fillPollDialog("", []);
  _pollChannel = channel;
  _pollFromBox = false;
  pollError.textContent = "";
  const name = document.getElementById("chan").textContent;
  document.getElementById("poll-where").textContent =
    `In ${/^(dm|private):/.test(channel) ? "" : "#"}${name}`;
  openModal(pollModal, { focus: pollQuestion });
}

function closePollDialog() {
  closeModal(pollModal);
}

// What a typed "/poll …" asks for: a question and options in quotes, as in Slack
// and Mattermost, or one to a line, as in Zulip. null when *text* is not that.
function parsePollCommand(text) {
  const match = /^\/poll(?:\s|$)/.exec(text);
  if (!match) return null;
  const rest = text.slice(match[0].length).trim();
  const quoted = /^["“]/.test(rest)
    ? Array.from(rest.matchAll(/["“]([^"“”]*)["”]/g), (m) => m[1])
    : rest.split("\n");
  const [question = "", ...options] = quoted
    .map((part) => part.trim())
    .filter(Boolean);
  return { question, options: options.slice(0, MAX_POLL_OPTIONS) };
}

// Called with what is about to be sent. True when it opened the dialog instead.
function openPollFromText(text) {
  const asked = parsePollCommand(text);
  if (!asked) return false;
  _fillPollDialog(asked.question, asked.options);
  openPollDialog();
  _pollFromBox = true;
  if (asked.question) _pollOptionInputs().at(-1).focus();
  return true;
}

function _pollFormData() {
  const form = new FormData(pollForm);
  form.append("client_id", _pollClientId);
  _pollOptionInputs().forEach((i) => form.append("option", i.value));
  return form;
}

async function submitPoll() {
  const button = document.getElementById("poll-post-btn");
  if (button.disabled) return;
  button.disabled = true;
  const res = await fetch(`/polls/${_pollChannel}`, {
    method: "POST",
    body: _pollFormData(),
  }).catch(() => null);
  const data = await res?.json().catch(() => null);
  button.disabled = false;
  if (!res?.ok || !data) {
    pollError.textContent =
      data?.error || "Couldn't post the poll. Check your connection.";
    return;
  }
  if (_pollFromBox) clearSentDraft(_pollChannel);
  pollOptionList.textContent = ""; // the next one starts empty
  showNextPost();
  closePollDialog();
  focusMessageInput();
}

pollForm.addEventListener("submit", (e) => {
  e.preventDefault();
  void submitPoll();
});
pollForm.addEventListener("input", () => {
  pollError.textContent = "";
  _updatePollRows();
});
// Enter goes to the next field, and posts from the last one.
pollForm.addEventListener("keydown", (e) => {
  if (e.key !== "Enter" || e.isComposing || !e.target.matches("[type=text]"))
    return;
  const fields = [pollQuestion, ..._pollOptionInputs()];
  const next = fields[fields.indexOf(e.target) + 1];
  if (!next || !e.target.value.trim()) return;
  e.preventDefault();
  next.focus();
});
pollModal.addEventListener("click", (e) => {
  if (e.target === pollModal) closePollDialog();
});
