// ── Private Channels ──────────────────────────────────────────────────────────

const createPrivateChModal = document.getElementById("create-private-ch-modal");
const renamePrivateChModal = document.getElementById("rename-private-ch-modal");

const privateChNameInput = document.getElementById("private-ch-name");
const privateChMembersInput = document.getElementById(
  "private-ch-members-input",
);
const privateChSuggestions = document.getElementById("private-ch-suggestions");
const addMemberInput = document.getElementById("add-member-input");
const addMemberSuggestions = document.getElementById("add-member-suggestions");

const privateChChips = document.getElementById("private-ch-chips");
const privateChMembersError = document.getElementById(
  "private-ch-members-error",
);

let pcSelected = []; // usernames picked so far, in the order picked
let pcSuggestionIndex = -1; // highlighted row (-1 = none)
let pcCurrentSuggestions = [];
let addMemberSuggIndex = -1;
let addMemberCurrentSuggestions = [];

// `globalThis.allUsers` / `globalThis.usersLoaded` are declared globally in chat-dm.js (loaded first)
// and shared across the member-picker suggestions here.

const MAX_CHANNEL_NAME_LEN = 80;

// What the dialog is open for. New voice rooms, and adding people to one, use it
// as well (chat-rooms.js):
//   title, button — its wording
//   noun, maxName, example — for the name field, which noun: null hides
//   taken — people who cannot be picked
//   submit(name, members) — does the work, and closes the dialog if it worked
const NEW_CHANNEL_DIALOG = {
  title: "New private channel",
  button: "Create",
  noun: "Channel",
  maxName: MAX_CHANNEL_NAME_LEN,
  example: "e.g. minimost-enjoyers",
  taken: [],
  submit: _createPrivateChannel,
};
let pcDialog = NEW_CHANNEL_DIALOG;

function openCreatePrivateChannel() {
  openPeopleDialog(NEW_CHANNEL_DIALOG);
}

function openPeopleDialog(dialog) {
  pcDialog = dialog;
  document.getElementById("create-private-ch-title").textContent = dialog.title;
  document.getElementById("private-ch-create-btn").textContent = dialog.button;
  document.getElementById("private-ch-name-field").hidden = !dialog.noun;
  if (dialog.noun) {
    document.getElementById("private-ch-name-label").textContent =
      `${dialog.noun} name`;
    privateChNameInput.maxLength = dialog.maxName;
    privateChNameInput.placeholder = dialog.example;
  }
  openModal(createPrivateChModal, {
    label: dialog.title,
    focus: dialog.noun ? privateChNameInput : privateChMembersInput,
  });
  privateChNameInput.value = "";
  privateChMembersInput.value = "";
  pcSelected = [];
  document.getElementById("private-ch-name-error").textContent = "";
  renderPCChips();
  updatePCSuggestions();
  if (!globalThis.usersLoaded) {
    void fetch("/users")
      .then((r) => r.json())
      .then((u) => {
        globalThis.allUsers = u;
        globalThis.usersLoaded = true;
        updatePCSuggestions();
      })
      .catch(() => {
        privateChMembersError.textContent = "Couldn't load the list of people.";
      });
  }
}

function closeCreatePrivateChannel() {
  closeModal(createPrivateChModal);
}

document.getElementById("private-ch-create-cancel").onclick =
  closeCreatePrivateChannel;

// Clicking the backdrop dismisses, matching every other modal in the app.
createPrivateChModal.addEventListener("click", (e) => {
  if (e.target === createPrivateChModal) closeCreatePrivateChannel();
});

// The name typed, or null after pointing out what is wrong with it.
function _checkedPCName() {
  const name = privateChNameInput.value.trim();
  const { noun, maxName } = pcDialog;
  const tooLong = name.length > maxName;
  document.getElementById("private-ch-name-error").textContent = tooLong
    ? `${noun} name must be ${maxName} characters or fewer (${name.length}/${maxName}).`
    : "";
  if (name && !tooLong) return name;
  privateChNameInput.focus();
  return null;
}

// A name typed out in full but not picked still counts. Anything else left in
// the box is a mistake worth pointing out, not something to drop quietly.
function _pickTypedMember() {
  const typed = privateChMembersInput.value.trim();
  if (!typed) return true;
  const user = globalThis.allUsers.find(
    (u) => u.toLowerCase() === typed.toLowerCase(),
  );
  if (user) {
    pickPCMember(user);
    return true;
  }
  privateChMembersError.textContent = `There is no one called "${typed}".`;
  privateChMembersInput.focus();
  return false;
}

const privateChCreateBtn = document.getElementById("private-ch-create-btn");
privateChCreateBtn.onclick = async () => {
  const name = pcDialog.noun ? _checkedPCName() : "";
  if (name === null || !_pickTypedMember()) return;
  if (!pcDialog.noun && !pcSelected.length) {
    privateChMembersError.textContent = "Choose somebody to add.";
    privateChMembersInput.focus();
    return;
  }
  // A double click would otherwise create two.
  privateChCreateBtn.disabled = true;
  try {
    await pcDialog.submit(name, pcSelected);
  } finally {
    privateChCreateBtn.disabled = false;
  }
};

async function _createPrivateChannel(name, members) {
  const resp = await fetch("/private_channels/create", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name, members }),
  });

  if (!resp.ok) {
    const text = await resp.text();
    if (resp.status === 429) {
      showToast(
        text || "You're creating channels too quickly. Please slow down.",
      );
    } else {
      showToast("Failed to create channel: " + text);
    }
    return;
  }

  const data = await resp.json();
  closeCreatePrivateChannel();
  privateChannelMap[data.channel] = data.name;
  void loadSidebar();
  switchChannel(data.channel);
  focusMessageInput();
}

// ── Picking members ──────────────────────────────────────────────────────────
// The same picker as the New message dialog, whose helpers it uses (chat-dm.js).

function renderPCChips() {
  privateChChips.innerHTML = "";
  privateChChips.append(
    ...pcSelected.map((user) => personChip(user, removePCMember)),
  );
  privateChMembersInput.placeholder = pcSelected.length
    ? "Add someone else…"
    : "Search for people";
}

function updatePCSuggestions() {
  privateChMembersError.textContent = "";
  if (!globalThis.usersLoaded) {
    privateChSuggestions.style.display = "none";
    return;
  }
  const q = privateChMembersInput.value.trim().toLowerCase();
  const matches = rankPeople(
    q,
    new Set([...pcSelected, ...pcDialog.taken, CURRENT_USER]),
  );
  pcCurrentSuggestions = matches.map((m) => m.user);
  renderPeopleList(privateChSuggestions, matches, q, (idx) =>
    pickPCMember(pcCurrentSuggestions[idx]),
  );
  // Highlight the best match while searching, so Enter picks it.
  highlightPCSuggestion(q && matches.length ? 0 : -1);
}

function highlightPCSuggestion(idx) {
  pcSuggestionIndex = idx;
  Array.from(privateChSuggestions.children).forEach((el, i) => {
    el.classList.toggle("active", i === idx);
    if (i === idx) el.scrollIntoView?.({ block: "nearest" });
  });
}

function pickPCMember(user) {
  if (!user) return;
  const taken = [...pcSelected, ...pcDialog.taken, CURRENT_USER];
  if (!taken.includes(user)) pcSelected.push(user);
  privateChMembersInput.value = "";
  renderPCChips();
  updatePCSuggestions();
  privateChMembersInput.focus();
}

function removePCMember(user) {
  pcSelected = pcSelected.filter((u) => u !== user);
  renderPCChips();
  updatePCSuggestions();
  privateChMembersInput.focus();
}

privateChMembersInput.addEventListener("input", updatePCSuggestions);

// Pick the highlighted match for the name being typed; with the box empty,
// submit the dialog.
function _submitPCSearch() {
  const wanted = privateChMembersInput.value.trim() || pcSuggestionIndex >= 0;
  if (wanted && pcCurrentSuggestions.length) {
    pickPCMember(pcCurrentSuggestions[Math.max(pcSuggestionIndex, 0)]);
  } else {
    document.getElementById("private-ch-create-btn").click();
  }
}

function _movePCSuggestion(step) {
  const count = pcCurrentSuggestions.length;
  if (!count) return;
  const from = pcSuggestionIndex < 0 && step < 0 ? 0 : pcSuggestionIndex;
  highlightPCSuggestion((from + step + count) % count);
}

// What each key does; returns false to leave it to the browser.
const _PC_KEYS = {
  Enter: _submitPCSearch,
  Tab: () => {
    if (!privateChMembersInput.value.trim()) return false;
    if (!pcCurrentSuggestions.length) return false;
    return _submitPCSearch();
  },
  ArrowDown: () => _movePCSuggestion(1),
  ArrowUp: () => _movePCSuggestion(-1),
  Backspace: () => {
    if (privateChMembersInput.value || !pcSelected.length) return false;
    return removePCMember(pcSelected.at(-1));
  },
  // First Escape clears the search; the next one closes the dialog.
  Escape: () => {
    if (!privateChMembersInput.value) return false;
    privateChMembersInput.value = "";
    return updatePCSuggestions();
  },
};

privateChMembersInput.addEventListener("keydown", (e) => {
  const run = _PC_KEYS[e.key];
  if (!run || run() === false) return;
  e.preventDefault();
  if (e.key === "Escape") e.stopPropagation();
});

// Rename channel
function openRenameChannel() {
  if (!channel.startsWith("private:")) return;
  const renameInput = document.getElementById("rename-ch-input");
  openModal(renamePrivateChModal, {
    label: "Rename channel",
    focus: renameInput,
  });
  document.getElementById("rename-ch-name-error").textContent = "";
  renameInput.value = privateChannelMap[channel] || "";
  renameInput.select();
}

function closeRenameChannel() {
  closeModal(renamePrivateChModal);
}

document.getElementById("rename-ch-cancel-btn").onclick = closeRenameChannel;

renamePrivateChModal.addEventListener("click", (e) => {
  if (e.target === renamePrivateChModal) closeRenameChannel();
});

document.getElementById("rename-ch-submit-btn").onclick = async () => {
  if (!channel.startsWith("private:")) return;
  const channelId = channel.split(":")[1];
  const name = document.getElementById("rename-ch-input").value.trim();
  const renameError = document.getElementById("rename-ch-name-error");
  renameError.textContent = "";
  if (!name) return;
  if (name.length > MAX_CHANNEL_NAME_LEN) {
    renameError.textContent = `Channel name must be ${MAX_CHANNEL_NAME_LEN} characters or fewer (${name.length}/${MAX_CHANNEL_NAME_LEN}).`;
    document.getElementById("rename-ch-input").focus();
    return;
  }

  const resp = await fetch(`/private_channels/${channelId}/rename`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name }),
  });

  if (!resp.ok) {
    showToast("Failed to rename channel: " + (await resp.text()));
    return;
  }

  // Keyed by the channel the rename was for, not whatever is open now: the
  // user may have switched away while the request was in flight.
  const renamed = `private:${channelId}`;
  privateChannelMap[renamed] = name;
  if (channel === renamed) document.getElementById("chan").innerText = name;
  closeRenameChannel();
  refreshPrivateChannels();
};

document.getElementById("rename-ch-input").addEventListener("keydown", (e) => {
  if (e.key === "Enter")
    document.getElementById("rename-ch-submit-btn").click();
  if (e.key === "Escape") closeRenameChannel();
});

// Leaving is irreversible for an invite-only channel — without a member to
// re-add you, there is no way back in. It gets a confirmation step, but an
// in-place one: the native confirm() this replaced blocked the whole page and
// looked nothing like the account-deletion confirm sitting a few lines above it
// in the same dialog.
function askLeaveChannel() {
  if (!channel.startsWith("private:")) return;
  const name = privateChannelMap[channel] || channel;
  document.getElementById("leave-channel-prompt").textContent =
    `Leave "${name}"? You'll need an invite from a member to rejoin.`;
  document.getElementById("leave-channel-btn").style.display = "none";
  document.getElementById("leave-channel-confirm").style.display = "block";
  document.getElementById("leave-channel-cancel-btn").focus();
}

function cancelLeaveChannel() {
  const confirmEl = document.getElementById("leave-channel-confirm");
  if (confirmEl) confirmEl.style.display = "none";
  const btn = document.getElementById("leave-channel-btn");
  if (btn) btn.style.display = "";
}

async function leaveChannel() {
  if (!channel.startsWith("private:")) return;
  const channelId = channel.split(":")[1];

  const resp = await fetch(`/private_channels/${channelId}/leave`, {
    method: "POST",
  });
  if (!resp.ok) {
    showToast("Failed to leave channel: " + (await resp.text()));
    return;
  }

  closeUsersModal();
  delete privateChannelMap[channel];
  delete privateChannelMembers[channel];
  switchChannel("general");
  refreshPrivateChannels();
}

addMemberInput.addEventListener("input", () => {
  if (!globalThis.usersLoaded) return;
  const q = addMemberInput.value.trim().toLowerCase();
  addMemberSuggIndex = -1;
  if (!q) {
    addMemberSuggestions.style.display = "none";
    return;
  }
  const matches = globalThis.allUsers
    .map((u) => ({ user: u, result: fuzzySearch(q, u) }))
    .filter(({ result }) => result !== null)
    .sort((a, b) => b.result.score - a.result.score);
  addMemberCurrentSuggestions = matches.map((m) => m.user);
  if (!addMemberCurrentSuggestions.length) {
    addMemberSuggestions.style.display = "none";
    return;
  }
  addMemberSuggestions.innerHTML = "";
  matches.forEach(({ user, result }, idx) => {
    const div = document.createElement("div");
    div.className = "autocomplete-suggestion";
    div.style.display = "flex";
    div.style.alignItems = "center";
    div.style.gap = "6px";
    const dot = document.createElement("span");
    dot.className = "presence-inline";
    setPresence(dot, presenceMapCache[user] || "offline");
    const label = document.createElement("span");
    label.innerHTML = highlightFuzzyMatch(user, result.indices);
    div.appendChild(dot);
    div.appendChild(label);
    div.onclick = () => selectAddMemberSuggestion(idx);
    addMemberSuggestions.appendChild(div);
  });
  addMemberSuggestions.style.display = "block";
});

function selectAddMemberSuggestion(idx) {
  addMemberInput.value = addMemberCurrentSuggestions[idx];
  addMemberSuggestions.style.display = "none";
  addMemberSuggIndex = -1;
  addMemberInput.focus();
}

addMemberInput.addEventListener("keydown", (e) => {
  const items = addMemberSuggestions.children;
  const visible = addMemberSuggestions.style.display === "block";
  if (e.key === "Tab" && visible && items.length) {
    e.preventDefault();
    selectAddMemberSuggestion(Math.max(addMemberSuggIndex, 0));
    return;
  }
  if (e.key === "Enter") {
    e.preventDefault();
    if (visible && items.length) {
      selectAddMemberSuggestion(Math.max(addMemberSuggIndex, 0));
      return;
    }
    document.getElementById("add-member-submit-btn").click();
    return;
  }
  if (!visible) return;
  if (e.key === "ArrowDown") {
    e.preventDefault();
    addMemberSuggIndex = (addMemberSuggIndex + 1) % items.length;
    Array.from(items).forEach((el, i) =>
      el.classList.toggle("active", i === addMemberSuggIndex),
    );
  } else if (e.key === "ArrowUp") {
    e.preventDefault();
    addMemberSuggIndex = (addMemberSuggIndex - 1 + items.length) % items.length;
    Array.from(items).forEach((el, i) =>
      el.classList.toggle("active", i === addMemberSuggIndex),
    );
  } else if (e.key === "Escape") {
    addMemberSuggestions.style.display = "none";
    addMemberSuggIndex = -1;
  }
});

document.addEventListener("click", (e) => {
  if (
    !addMemberInput.contains(e.target) &&
    !addMemberSuggestions.contains(e.target)
  ) {
    addMemberSuggestions.style.display = "none";
  }
});

document.getElementById("add-member-submit-btn").onclick = async () => {
  if (!channel.startsWith("private:")) return;
  const channelId = channel.split(":")[1];
  const username = addMemberInput.value.trim();
  if (!username) {
    addMemberInput.focus();
    return;
  }

  const resp = await fetch(`/private_channels/${channelId}/add_member`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ username }),
  });

  if (!resp.ok) {
    const msg = await resp.text();
    showToast("Failed to add member: " + msg);
    return;
  }

  addMemberInput.value = "";
  void renderMembersList();
  void updateMembersCount();
};
