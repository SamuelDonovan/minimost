// The "Jump to" box (Ctrl+K): people, channels, voice rooms and actions, found
// by typing a few letters of their name, plus a search of the messages.
//
// With nothing typed it lists unread conversations and then recent ones, so
// Ctrl+K, Enter goes to whatever is waiting, or back to where you just were.

const paletteModal = document.getElementById("palette-modal");
const paletteInput = document.getElementById("palette-input");
const paletteList = document.getElementById("palette-list");

const PALETTE_MAX_ROWS = 50;
const PALETTE_RECENT_ROWS = 7;

// name → [what to call it, what it does]. The wrappers look each function up
// when it is used, as in CLICK_ACTIONS.
const PALETTE_ACTIONS = [
  ["New message", () => openDmModal()],
  ["New poll", () => openPollDialog()],
  ["New private channel", () => openCreatePrivateChannel()],
  [
    "New private voice room",
    () => openCreatePrivateRoom(),
    "new-private-room-btn",
  ],
  ["New meeting", () => openMeetingsModal(), "new-meeting-btn"],
  ["Set your status", () => openStatusEditor()],
  ["Change your photo", () => openAccount()],
  ["Bookmarks", () => toggleBookmarksPanel()],
  ["Pinned messages", () => togglePinsPanel()],
  ["Settings: theme, notifications", () => openSettings()],
  ["Your account", () => openAccount()],
  ["Help and keyboard shortcuts", () => openHelp()],
];

let _paletteRows = [];
let _paletteIndex = 0;

function _conversationKind(ch) {
  if (ch.startsWith("dm:"))
    return ch.split(":").length > 3 ? "Group" : "Person";
  return ch.startsWith("private:") ? "Private channel" : "Channel";
}

// Every conversation in the sidebar, in its order.
function _paletteConversations() {
  return Array.from(
    document.querySelectorAll("#sidebar-dynamic .sidebar-item[data-channel]"),
    (el) => {
      const ch = el.dataset.channel;
      const label = el.querySelector(".label")?.textContent || ch;
      return {
        label: label.replace(/^[#@] /, ""),
        kind: _conversationKind(ch),
        channel: ch,
        unread: Number(el.querySelector(".unread-badge")?.textContent) || 0,
        run: () => _openConversation(ch),
      };
    },
  );
}

function _openConversation(ch) {
  switchChannel(ch);
  if (ch !== MENTIONS_CHANNEL) focusMessageInput();
}

// People without a conversation in the sidebar yet.
function _palettePeople(conversations) {
  const listed = new Set(
    conversations.filter((c) => c.kind === "Person").map((c) => c.label),
  );
  return (globalThis.allUsers || [])
    .filter((u) => u !== CURRENT_USER && !listed.has(u))
    .map((u) => ({
      label: u,
      kind: "Person",
      run: () => openDirectMessage([u]),
    }));
}

function _paletteItems() {
  const conversations = _paletteConversations();
  const rooms = (globalThis.voiceRooms || []).map((room) => ({
    label: room.name,
    kind: room.members ? "Private voice room" : "Voice room",
    run: () => void joinRoom(room),
  }));
  const actions = PALETTE_ACTIONS.filter(
    ([, , needs]) => !needs || document.getElementById(needs),
  ).map(([label, run]) => ({ label, kind: "Action", run }));
  return [
    ...conversations,
    ..._palettePeople(conversations),
    ...rooms,
    ...actions,
  ];
}

// What to show before anything is typed.
function _paletteDefault(items) {
  const others = items.filter((i) => i.channel && i.channel !== channel);
  const unread = others.filter((i) => i.unread);
  const order = globalThis.recentChannels?.() || [];
  const recent = others
    .filter((i) => !i.unread && order.includes(i.channel))
    .sort((a, b) => order.indexOf(a.channel) - order.indexOf(b.channel))
    .slice(0, PALETTE_RECENT_ROWS);
  // Topped up from the sidebar, as a new account has been nowhere yet.
  const shown = new Set([...unread, ...recent, ...others]);
  const count = Math.max(unread.length + recent.length, PALETTE_RECENT_ROWS);
  return [...shown].slice(0, count).map((i) => ({ ...i, indices: [] }));
}

function paletteMatches(query) {
  const items = _paletteItems();
  const q = query.trim().replace(/^[#@]/, "");
  if (!q) return _paletteDefault(items);
  const lower = q.toLowerCase();
  // A name that starts with what was typed beats one that merely contains it.
  const rank = (i) => Number(i.label.toLowerCase().startsWith(lower));
  const matches = items
    .map((i) => ({ ...i, result: fuzzySearch(q, i.label) }))
    .filter((i) => i.result)
    .sort((a, b) => rank(b) - rank(a) || b.result.score - a.result.score)
    .slice(0, PALETTE_MAX_ROWS)
    .map((i) => ({ ...i, indices: i.result.indices }));
  matches.push({
    label: `Search messages for “${query.trim()}”`,
    kind: "Search",
    indices: [],
    run: () => _searchMessagesFor(query.trim()),
  });
  return matches;
}

function _searchMessagesFor(query) {
  startSearch();
  searchInput.value = query;
  searchInput.dispatchEvent(new Event("input", { bubbles: true }));
}

function _paletteRow(item, idx) {
  const row = document.createElement("div");
  row.className = "palette-row";
  row.id = `palette-row-${idx}`;
  row.setAttribute("role", "option");
  const label = document.createElement("span");
  label.className = "palette-label";
  label.innerHTML = highlightFuzzyMatch(item.label, item.indices);
  const kind = document.createElement("span");
  kind.className = "palette-kind";
  kind.textContent = item.unread ? `${item.unread} unread` : item.kind;
  row.append(label, kind);
  row.addEventListener("mousemove", () => _highlightPalette(idx));
  row.addEventListener("click", (e) => {
    // The page closes open panels on any click, including the one this opens.
    e.stopPropagation();
    _runPalette(idx);
  });
  return row;
}

function _highlightPalette(idx) {
  _paletteIndex = idx;
  Array.from(paletteList.children).forEach((row, i) => {
    row.classList.toggle("active", i === idx);
    row.setAttribute("aria-selected", String(i === idx));
  });
  paletteInput.setAttribute("aria-activedescendant", `palette-row-${idx}`);
}

function renderPalette() {
  _paletteRows = paletteMatches(paletteInput.value);
  // Set here and not in the template, where Sonar asks for a <select> (S6819).
  // One cannot show highlighted matches or be driven from the search box.
  paletteList.setAttribute("role", "listbox");
  paletteList.replaceChildren(
    ..._paletteRows.map((item, idx) => _paletteRow(item, idx)),
  );
  _highlightPalette(0);
}

function _runPalette(idx) {
  const item = _paletteRows[idx];
  if (!item) return;
  closePalette();
  item.run();
}

function openPalette() {
  if (paletteModal.style.display === "block") {
    closePalette();
    return;
  }
  closePopups();
  globalThis.moveCallAside?.();
  // Another dialog would be left open behind wherever this leads.
  if (openModalStack.length) closeAllModalsAndFocusChat();
  paletteInput.value = "";
  openModal(paletteModal, { focus: paletteInput });
  renderPalette();
  void ensureSearchUsersLoaded().then(() => {
    // Only if they add something: redrawing would undo a move down the list.
    if (paletteInput.value.trim() || !_paletteRows.length) renderPalette();
  });
  globalThis.welcomeStepDone?.("jump");
}

function closePalette() {
  closeModal(paletteModal);
}

function _movePalette(step) {
  const count = _paletteRows.length;
  if (!count) return;
  _highlightPalette((_paletteIndex + step + count) % count);
  paletteList.children[_paletteIndex].scrollIntoView?.({ block: "nearest" });
}

const _PALETTE_KEYS = {
  ArrowDown: () => _movePalette(1),
  ArrowUp: () => _movePalette(-1),
  Enter: () => _runPalette(_paletteIndex),
  Escape: closePalette,
};

paletteInput?.addEventListener("input", renderPalette);
paletteInput?.addEventListener("keydown", (e) => {
  // Enter that accepts an input method's suggestion is not ours.
  if (e.isComposing || !Object.hasOwn(_PALETTE_KEYS, e.key)) return;
  e.preventDefault();
  e.stopPropagation();
  _PALETTE_KEYS[e.key]();
});
paletteModal?.addEventListener("click", (e) => {
  if (e.target === paletteModal) closePalette();
});

// Open the conversation *step* places down the sidebar, wrapping around.
function switchConversationBy(step) {
  const all = _paletteConversations().map((c) => c.channel);
  if (!all.length) return;
  const at = Math.max(all.indexOf(channel), 0);
  switchChannel(all[(at + step + all.length) % all.length]);
}

// In the capture phase, so these work while typing and before the message box
// gives the arrow keys a meaning of its own.
document.addEventListener(
  "keydown",
  (e) => {
    const plain = !e.shiftKey && !e.isComposing;
    if (plain && (e.ctrlKey || e.metaKey) && !e.altKey && e.key === "k") {
      e.preventDefault();
      e.stopPropagation();
      openPalette();
      return;
    }
    const step = { ArrowUp: -1, ArrowDown: 1 }[e.key];
    if (!plain || !step || !e.altKey || e.ctrlKey || e.metaKey) return;
    if (openModalStack.length) return;
    e.preventDefault();
    e.stopPropagation();
    switchConversationBy(step);
  },
  true,
);
