// Direct Messages
const dmModal = document.getElementById("dm-modal");
const dmUsersInput = document.getElementById("dm-users");
// The list of people under the search box. It is always shown while the
// dialog is open: picking from a list beats remembering exact usernames.
const dmSuggestions = document.getElementById("dm-suggestions");
const dmChips = document.getElementById("dm-chips");

// Shared across chat-dm.js, chat-channels.js, and chat-search.js (classic
// scripts on the same page); kept on `window` so every file references the same
// binding explicitly rather than relying on an implicit global.
globalThis.allUsers = [];
globalThis.usersLoaded = false;

let dmSelected = []; // usernames picked so far, in the order picked
let currentSuggestions = []; // usernames shown in the list, in order
let suggestionIndex = -1; // highlighted row (-1 = none)

function resetDmSuggestions() {
  suggestionIndex = -1;
}

dmUsersInput.addEventListener("input", updateSuggestions);

dmUsersInput.addEventListener("keydown", (e) => {
  const items = dmSuggestions.children;
  const listShown = dmSuggestions.style.display === "block" && items.length;

  if (e.key === "Backspace" && !dmUsersInput.value && dmSelected.length) {
    e.preventDefault();
    removeDmPick(dmSelected.at(-1));
    return;
  }

  if (e.key === "Tab" && listShown && dmUsersInput.value.trim()) {
    e.preventDefault();
    selectSuggestion(Math.max(suggestionIndex, 0));
    return;
  }

  if (e.key === "Enter") {
    e.preventDefault();
    // Typing a name picks the highlighted match; with the box empty, Enter
    // starts the conversation with whoever has been picked.
    if (listShown && (dmUsersInput.value.trim() || suggestionIndex >= 0)) {
      selectSuggestion(Math.max(suggestionIndex, 0));
      return;
    }
    document.getElementById("dm-start").click();
    return;
  }

  if (!listShown) return;

  if (e.key === "ArrowDown") {
    e.preventDefault();
    suggestionIndex = (suggestionIndex + 1) % items.length;
    updateActiveSuggestion();
  } else if (e.key === "ArrowUp") {
    e.preventDefault();
    suggestionIndex = (suggestionIndex - 1 + items.length) % items.length;
    updateActiveSuggestion();
  } else if (e.key === "Escape" && dmUsersInput.value) {
    // First Escape clears the search; the next one closes the dialog.
    e.preventDefault();
    e.stopPropagation();
    dmUsersInput.value = "";
    updateSuggestions();
  }
});

function updateActiveSuggestion() {
  Array.from(dmSuggestions.children).forEach((el, i) => {
    el.classList.toggle("active", i === suggestionIndex);
    if (i === suggestionIndex) el.scrollIntoView?.({ block: "nearest" });
  });
}

async function openDmModal() {
  openModal(dmModal, {
    label: "Start a direct message",
    focus: dmUsersInput,
  });

  if (!globalThis.usersLoaded) {
    try {
      const resp = await fetch("/users");
      if (resp.ok) {
        globalThis.allUsers = await resp.json();
        globalThis.usersLoaded = true;
      } else {
        console.error("Failed to fetch users");
      }
    } catch (err) {
      console.error("Error fetching users:", err);
    }
  }
  updateSuggestions();
}

function resetDmModal() {
  dmUsersInput.value = "";
  dmSelected = [];
  renderDmChips();
  dmSuggestions.style.display = "none";
  dmSuggestions.innerHTML = "";
  suggestionIndex = -1;
}

document.getElementById("new-dm-btn").onclick = async () => {
  void openDmModal();
};

// The text after the last comma: typing "bob, car" still searches for "car",
// so pasting a comma-separated list keeps working.
function _dmQuery() {
  const parts = dmUsersInput.value.split(",");
  return parts[parts.length - 1].trim().toLowerCase();
}

// The people matching *query*, best match first; with no query, those who are
// online first, then A–Z. Shared with the private channel dialog.
function rankPeople(query, taken) {
  const online = (u) =>
    typeof presenceMapCache === "object" &&
    presenceMapCache &&
    presenceMapCache[u] &&
    presenceMapCache[u] !== "offline";
  return globalThis.allUsers
    .filter((u) => !taken.has(u))
    .map((u) => ({
      user: u,
      result: query ? fuzzySearch(query, u) : { score: 0, indices: [] },
    }))
    .filter(({ result }) => result !== null)
    .sort(
      (a, b) =>
        b.result.score - a.result.score ||
        Number(online(b.user)) - Number(online(a.user)) ||
        (a.user < b.user ? -1 : 1),
    );
}

// Fill *listEl* with one row per match, or a line saying there are none.
function renderPeopleList(listEl, matches, query, onPick) {
  listEl.innerHTML = "";
  listEl.style.display = "block";
  if (!matches.length) {
    const empty = document.createElement("div");
    empty.className = "dm-people-empty";
    empty.textContent = query
      ? `No one matches "${query}".`
      : "No one else here yet.";
    listEl.appendChild(empty);
    return;
  }
  matches.forEach(({ user, result }, idx) => {
    listEl.appendChild(_dmPersonRow(user, result.indices, () => onPick(idx)));
  });
}

// One picked person, with a button to take them out again.
function personChip(user, onRemove) {
  const chip = document.createElement("span");
  chip.className = "dm-chip";
  if (typeof makeAvatarWrap === "function") {
    chip.appendChild(makeAvatarWrap(user, 18, null, false));
  }
  chip.appendChild(document.createTextNode(user));
  const x = document.createElement("button");
  x.type = "button";
  x.className = "dm-chip-remove";
  x.setAttribute("aria-label", `Remove ${user}`);
  x.textContent = "×";
  x.onclick = () => onRemove(user);
  chip.appendChild(x);
  return chip;
}

// One row of the people list: avatar with presence, name, and status.
function _dmPersonRow(user, indices, onPick) {
  const row = document.createElement("div");
  row.className = "autocomplete-suggestion dm-person";
  row.dataset.username = user;
  if (typeof makeAvatarWrap === "function") {
    row.appendChild(makeAvatarWrap(user, 28));
  }
  const text = document.createElement("span");
  text.className = "dm-person-text";
  const name = document.createElement("span");
  name.className = "dm-person-name";
  name.innerHTML = highlightFuzzyMatch(user, indices);
  text.appendChild(name);
  const st =
    typeof userStatuses === "object" && userStatuses
      ? userStatuses[user]
      : null;
  if (st && typeof statusSummary === "function") {
    const line = document.createElement("span");
    line.className = "dm-person-status";
    const emoji = typeof _statusEmoji === "function" ? _statusEmoji(st) : "";
    line.textContent = `${emoji} ${statusSummary(st)}`.trim();
    text.appendChild(line);
  }
  row.appendChild(text);
  row.onmousedown = (e) => e.preventDefault(); // keep focus in the search box
  row.onclick = onPick;
  return row;
}

function updateSuggestions() {
  if (!globalThis.usersLoaded) return;
  const q = _dmQuery();
  const typedBefore = dmUsersInput.value
    .split(",")
    .slice(0, -1)
    .map((p) => p.trim());
  const taken = new Set([...dmSelected, ...typedBefore, CURRENT_USER]);
  const matches = rankPeople(q, taken);
  currentSuggestions = matches.map((m) => m.user);
  renderPeopleList(dmSuggestions, matches, q, selectSuggestion);
  // Highlight the best match while searching, so Enter picks it.
  suggestionIndex = q && matches.length ? 0 : -1;
  updateActiveSuggestion();
}

function renderDmChips() {
  if (!dmChips) return;
  dmChips.innerHTML = "";
  dmChips.append(...dmSelected.map((user) => personChip(user, removeDmPick)));
  dmUsersInput.placeholder = dmSelected.length
    ? "Add someone else…"
    : "Search for people";
  const start = document.getElementById("dm-start");
  if (start) {
    start.textContent =
      dmSelected.length > 1
        ? `Start group (${dmSelected.length + 1})`
        : "Start";
  }
}

function removeDmPick(user) {
  dmSelected = dmSelected.filter((u) => u !== user);
  renderDmChips();
  updateSuggestions();
  dmUsersInput.focus();
}

function focusMessageInput() {
  const chatContainer = document.getElementById("chat");
  if (chatContainer) {
    chatContainer.scrollTop = chatContainer.scrollHeight;
  }
  setTimeout(() => {
    const msgInput = document.getElementById("msg");
    if (msgInput) {
      msgInput.focus();
      msgInput.setSelectionRange(msgInput.value.length, msgInput.value.length);
    }
  }, 10); // Slight delay ensures DOM updates (e.g., fetchMessages) are complete
}

// Pick the person at *idx* in the list: they become a chip and the search
// clears for the next name.
function selectSuggestion(idx) {
  const user = currentSuggestions[idx];
  if (!user) return;
  const typedBefore = dmUsersInput.value
    .split(",")
    .slice(0, -1)
    .map((p) => p.trim())
    .filter(Boolean);
  for (const u of [...typedBefore, user]) {
    if (!dmSelected.includes(u)) dmSelected.push(u);
  }
  dmUsersInput.value = "";
  renderDmChips();
  updateSuggestions();
  dmUsersInput.focus();
}

function closeDmModal() {
  resetDmModal();
  closeModal(dmModal);
}

document.getElementById("dm-cancel").onclick = closeDmModal;

// DM conversations the user has opened but not yet posted to. /dms derives its
// list from the messages table, so an empty conversation has no row there and
// applyDMs() would prune it from the sidebar the moment the user navigated
// away — losing the DM with no way back except starting it over. Held here
// (and in localStorage, so a reload doesn't lose it either) until the first
// message makes the server aware of it or the user closes it.
const PENDING_DMS_KEY = `pendingDms:${CURRENT_USER}`;

function loadPendingDms() {
  try {
    const raw = localStorage.getItem(PENDING_DMS_KEY);
    return new Set(raw ? JSON.parse(raw) : []);
  } catch {
    return new Set();
  }
}

globalThis.pendingDms = loadPendingDms();

function savePendingDms() {
  try {
    localStorage.setItem(
      PENDING_DMS_KEY,
      JSON.stringify([...globalThis.pendingDms]),
    );
  } catch {
    // Storage full or blocked — the in-memory set still works for this session.
  }
}

function addPendingDm(dmChannel) {
  globalThis.pendingDms.add(dmChannel);
  savePendingDms();
}

function dropPendingDm(dmChannel) {
  if (globalThis.pendingDms.delete(dmChannel)) savePendingDms();
}

document.getElementById("dm-start").onclick = () => {
  // Everyone picked, plus any names still typed in the box (a pasted
  // "bob, carol" works without picking each one).
  const typed = [
    ...dmSelected,
    ...dmUsersInput.value
      .split(",")
      .map((u) => u.trim())
      .filter(Boolean),
  ];

  if (!typed.length) return;

  // A DM channel is addressed by name, so a typo or the wrong capitalisation
  // ("Bob" for the account "bob") used to open a perfectly ordinary-looking
  // conversation that nobody was on the other end of. Resolve every name
  // against the real account list and refuse the ones that don't exist.
  const canonical = new Map(
    [...globalThis.allUsers, CURRENT_USER].map((u) => [u.toLowerCase(), u]),
  );
  // If /users hasn't landed yet there is nothing to check against; let it
  // through and rely on the server's own rejection rather than refusing every
  // name because the list is late.
  const unknown = globalThis.usersLoaded
    ? typed.filter((u) => !canonical.has(u.toLowerCase()))
    : [];
  if (unknown.length) {
    showToast(
      unknown.length === 1
        ? `There's no account named "${unknown[0]}".`
        : `No accounts named: ${unknown.join(", ")}.`,
    );
    return;
  }

  const users = [
    ...new Set(typed.map((u) => canonical.get(u.toLowerCase()) || u)),
  ];

  if (!users.includes(CURRENT_USER)) {
    users.push(CURRENT_USER);
  }

  if (users.length < 2) {
    showToast("Pick someone to message.");
    return;
  }

  resetDmModal();
  closeDmModal();
  openDirectMessage(users);
};

// Open the conversation between the current user and *others*, new or not.
function openDirectMessage(others) {
  const users = [...new Set([...others, CURRENT_USER])];
  // Sort by code unit, NOT localeCompare: the server canonicalises the same
  // channel with Python's sorted() (chat.normalize_dm), which orders by code
  // point — so "Bob" sorts before "alice". A locale-aware collation would put
  // them the other way round and build a channel name the server disagrees
  // with. Usernames are [A-Za-z0-9_-] (auth._USERNAME_RE), so code unit and
  // code point orderings coincide here.
  users.sort((a, b) => {
    if (a === b) return 0;
    return a < b ? -1 : 1;
  });

  const dmChannel = "dm:" + users.join(":");
  addPendingDm(dmChannel);
  refreshDMs();

  switchChannel(dmChannel);

  focusMessageInput();
}

async function closeDm(dmChannel) {
  const resp = await fetch("/dms/close", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ channel: dmChannel }),
  });
  if (!resp.ok) return;
  dropPendingDm(dmChannel);
  if (channel === dmChannel) switchChannel("general");
  document.querySelector(`[data-channel="${dmChannel}"]`)?.remove();
}

// ── Private Channel Tooltip ──────────────────────────────────────────────────

let _pcTooltipHideTimer = null;
let _pcTooltipShowTimer = null;

function _cancelPCTooltipHide() {
  if (_pcTooltipHideTimer) {
    clearTimeout(_pcTooltipHideTimer);
    _pcTooltipHideTimer = null;
  }
}

function _cancelPCTooltipShow() {
  if (_pcTooltipShowTimer) {
    clearTimeout(_pcTooltipShowTimer);
    _pcTooltipShowTimer = null;
  }
}

function _schedulePCTooltipHide() {
  _cancelPCTooltipShow();
  _cancelPCTooltipHide();
  _pcTooltipHideTimer = setTimeout(() => {
    const tooltip = document.getElementById("pc-member-tooltip");
    if (tooltip) tooltip.style.display = "none";
  }, 120);
}

function showPCTooltip(el) {
  _cancelPCTooltipShow();
  _cancelPCTooltipHide();
  const tooltip = document.getElementById("pc-member-tooltip");
  if (!tooltip) return;
  const ch = el.dataset.channel;
  const members = privateChannelMembers[ch] || [];
  if (!members.length) return;

  tooltip.innerHTML = "";
  members.forEach((username) => {
    const row = document.createElement("div");
    row.className = "tooltip-member";
    row.appendChild(makeAvatarWrap(username, 22));
    const name = document.createElement("span");
    name.textContent = username;
    row.appendChild(name);
    tooltip.appendChild(row);
  });

  const rect = el.getBoundingClientRect();
  tooltip.style.top = rect.top + "px";
  tooltip.style.left = rect.right + 6 + "px";
  tooltip.style.display = "block";
}

function bindPCTooltip(el) {
  el.onmouseenter = () => {
    _cancelPCTooltipHide();
    _pcTooltipShowTimer = setTimeout(() => {
      if (el.matches(":hover")) showPCTooltip(el);
    }, 3000);
  };
  el.onmouseleave = _schedulePCTooltipHide;
}

document.addEventListener("DOMContentLoaded", () => {
  const tooltip = document.getElementById("pc-member-tooltip");
  if (tooltip) {
    tooltip.addEventListener("mouseenter", _cancelPCTooltipHide);
    tooltip.addEventListener("mouseleave", _schedulePCTooltipHide);
  }
});
