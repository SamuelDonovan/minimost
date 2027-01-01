// Voice rooms: always-open calls in the sidebar that show who is inside.
//
// A room is a call whose channel is "room:<name>", or "private-room:<id>" for one
// that people made for themselves (see rooms.py), so once joined, everything is
// handled by chat-calls.js. Private rooms have "members"; the others do not.

globalThis.voiceRooms = [];
let _joiningRoom = false;

const _ROOM_ICON =
  '<svg aria-hidden="true" xmlns="http://www.w3.org/2000/svg" width="14" height="14" fill="currentColor" viewBox="0 0 16 16"><path d="M9 4a.5.5 0 0 0-.812-.39L5.825 5.5H3.500A.5.5 0 0 0 3 6v4a.5.5 0 0 0 .5.5h2.325l2.363 1.89A.5.5 0 0 0 9 12zm3.025 4a4.500 4.500 0 0 1-1.318 3.182L10 10.475A3.500 3.500 0 0 0 11.025 8 3.500 3.500 0 0 0 10 5.525l.707-.707A4.500 4.500 0 0 1 12.025 8"/></svg>';

const _LOCK_ICON =
  '<svg aria-hidden="true" xmlns="http://www.w3.org/2000/svg" width="10" height="10" fill="currentColor" viewBox="0 0 16 16"><path d="M8 1a3 3 0 0 0-3 3v3H4.500A1.500 1.500 0 0 0 3 8.500v5A1.500 1.500 0 0 0 4.500 15h7a1.500 1.500 0 0 0 1.500-1.500v-5A1.500 1.500 0 0 0 11.500 7H11V4a3 3 0 0 0-3-3m2 6H6V4a2 2 0 1 1 4 0z"/></svg>';

const _DOTS_ICON =
  '<svg aria-hidden="true" xmlns="http://www.w3.org/2000/svg" width="14" height="14" fill="currentColor" viewBox="0 0 16 16"><path d="M3 9.500a1.500 1.500 0 1 1 0-3 1.500 1.500 0 0 1 0 3m5 0a1.500 1.500 0 1 1 0-3 1.500 1.500 0 0 1 0 3m5 0a1.500 1.500 0 1 1 0-3 1.500 1.500 0 0 1 0 3"/></svg>';

// The section's place in the sidebar, which loadSidebar() rebuilds.
function addRoomsSection(sidebar) {
  const section = document.createElement("div");
  section.id = "voice-rooms";
  sidebar.appendChild(section);
  renderRooms();
}

// React to the SSE "rooms" event.
function applyRooms(rooms) {
  if (!Array.isArray(rooms)) return;
  globalThis.voiceRooms = rooms;
  renderRooms();
  _refreshRoomModal();
}

function _roomSummary(room) {
  const names = room.participants;
  const kind = room.members ? "private voice room" : "voice room";
  if (!names.length) return `${room.name}, ${kind}, empty`;
  return `${room.name}, ${kind}: ${names.join(", ")}`;
}

function _roomRow(room) {
  const joined = activeCallId && activeCallChannel === room.channel;
  const row = document.createElement("div");
  row.className = joined ? "room-row joined" : "room-row";
  const open = document.createElement("button");
  open.type = "button";
  open.className = "room-open";
  open.title = joined ? "Show the call" : `Join ${room.name}`;
  open.setAttribute("aria-label", _roomSummary(room));
  open.innerHTML = _ROOM_ICON;
  const label = document.createElement("span");
  label.className = "label";
  label.textContent = room.name;
  open.appendChild(label);
  open.addEventListener("click", () => void joinRoom(room));
  row.appendChild(open);
  if (room.members) {
    open.insertAdjacentHTML("beforeend", _LOCK_ICON);
    const more = document.createElement("button");
    more.type = "button";
    more.className = "icon-btn room-more";
    more.title = "Members and settings";
    more.setAttribute("aria-label", `Members and settings of ${room.name}`);
    more.innerHTML = _DOTS_ICON;
    more.addEventListener("click", () => openRoomModal(room));
    row.appendChild(more);
  }
  if (room.participants.length) {
    const people = document.createElement("ul");
    people.className = "room-people";
    for (const user of room.participants) {
      const li = document.createElement("li");
      li.append(makeAvatarWrap(user, 18, null, false), user);
      people.appendChild(li);
    }
    row.appendChild(people);
  }
  return row;
}

function renderRooms() {
  const section = document.getElementById("voice-rooms");
  if (!section) return;
  if (!globalThis.voiceRooms.length) {
    section.replaceChildren();
    return;
  }
  // Rebuilding the rows would drop the keyboard focus from one of them.
  const focused = [...section.querySelectorAll("button")].indexOf(
    document.activeElement,
  );
  const header = document.createElement("div");
  header.className = "sidebar-section-header";
  const title = document.createElement("b");
  title.textContent = "Voice Rooms";
  const add = document.createElement("button");
  add.id = "new-private-room-btn";
  add.type = "button";
  add.className = "icon-btn sidebar-new-btn";
  add.title = "New private voice room";
  add.setAttribute("aria-label", add.title);
  add.textContent = "+";
  add.addEventListener("click", openCreatePrivateRoom);
  header.append(title, add);
  section.replaceChildren(
    document.createElement("hr"),
    header,
    ...globalThis.voiceRooms.map(_roomRow),
  );
  section.querySelectorAll("button")[focused]?.focus();
}

async function _postRoom(path, body) {
  const resp = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const data = await resp.json().catch(() => ({}));
  return { ...data, ok: resp.ok };
}

async function joinRoom(room) {
  if (_joiningRoom) return;
  if (activeCallId && activeCallChannel === room.channel) {
    toggleCallMinimized(false);
    return;
  }
  // Moving between rooms is one click. A call or meeting is not left so lightly.
  if (activeCallId && !_isRoom(activeCallChannel)) {
    showToast("Leave the call you are on before joining a room");
    return;
  }
  if (!_requireSecureContext()) return;

  _joiningRoom = true;
  try {
    // Hanging up forgets the mute, and arriving live would be a surprise.
    const muted = Boolean(activeCallId) && audioMuted;
    if (activeCallId) await endCall();
    const data = room.members
      ? await _postRoom(`/rooms/private/${room.id}/join`, {})
      : await _postRoom("/rooms/join", { name: room.name });
    if (!data.ok || !data.call_id) {
      showToast(data.error || "Could not join the room");
      return;
    }
    closeSidebar();
    await _enterCall(data.call_id, data.channel, data.last_signal_id, muted);
    // People sit in a room while they work, so it starts out of the way.
    if (activeCallId) toggleCallMinimized(true);
    renderRooms();
  } catch {
    showToast("Could not join the room");
  } finally {
    _joiningRoom = false;
  }
}

// ── Private rooms ─────────────────────────────────────────────────────────────

const MAX_ROOM_NAME_LEN = 40;

const roomModal = document.getElementById("room-modal");
const roomNameInput = document.getElementById("room-name-input");
const roomError = document.getElementById("room-error");
let _roomShown = null; // the room the dialog is about, or null while closed

// Change a room and fetch the result, rather than wait for it to be pushed.
// Says what went wrong through *report*, and returns whether it worked.
async function _changeRoom(path, body, report) {
  let data;
  try {
    data = await _postRoom(path, body);
  } catch {
    data = { ok: false };
  }
  if (!data.ok) {
    report(data.error || "That didn't work. Please try again.");
    return false;
  }
  await fetch("/rooms")
    .then((r) => r.json())
    .then(applyRooms)
    .catch(() => {});
  return true;
}

function openCreatePrivateRoom() {
  openPeopleDialog({
    title: "New private voice room",
    button: "Create",
    noun: "Room",
    maxName: MAX_ROOM_NAME_LEN,
    example: "e.g. Design crit",
    taken: [],
    submit: async (name, members) => {
      const body = { name, members };
      if (await _changeRoom("/rooms/private", body, showToast))
        closeCreatePrivateChannel();
    },
  });
}

function openRoomModal(room) {
  _roomShown = room;
  roomNameInput.value = room.name;
  roomError.textContent = "";
  cancelLeaveRoom();
  _renderRoomMembers();
  openModal(roomModal, { label: "Private voice room" });
}

function closeRoomModal() {
  closeModal(roomModal);
}

roomModal?.addEventListener("modalclose", () => {
  _roomShown = null;
});
roomModal?.addEventListener("click", (e) => {
  if (e.target === roomModal) closeRoomModal();
});

// Keep the open dialog in step with changes made by others, or in another tab.
function _refreshRoomModal() {
  if (!_roomShown) return;
  const room = globalThis.voiceRooms.find(
    (r) => r.channel === _roomShown.channel,
  );
  if (!room) {
    closeRoomModal();
    return;
  }
  // Leave a name that is being edited alone.
  if (roomNameInput.value === _roomShown.name) roomNameInput.value = room.name;
  _roomShown = room;
  _renderRoomMembers();
}

function _renderRoomMembers() {
  const { members } = _roomShown;
  document.getElementById("room-members-title").textContent =
    `Members (${members.length})`;
  document.getElementById("room-members").replaceChildren(
    ...members.map((user) => {
      const li = document.createElement("li");
      li.append(makeAvatarWrap(user, 28), user);
      return li;
    }),
  );
}

document
  .getElementById("room-rename-form")
  ?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const name = roomNameInput.value.trim();
    roomError.textContent = name ? "" : "Give the room a name.";
    if (!name || name === _roomShown.name) return;
    const path = `/rooms/private/${_roomShown.id}/rename`;
    const report = (error) => {
      roomError.textContent = error;
    };
    await _changeRoom(path, { name }, report);
  });

function addRoomMembers() {
  const room = _roomShown;
  openPeopleDialog({
    title: `Add people to ${room.name}`,
    button: "Add",
    noun: null,
    taken: room.members,
    submit: async (_name, members) => {
      const path = `/rooms/private/${room.id}/members`;
      if (await _changeRoom(path, { members }, showToast))
        closeCreatePrivateChannel();
    },
  });
}

// Leaving asks first: only another member can let you back in.
function askLeaveRoom() {
  const { name, members } = _roomShown;
  document.getElementById("leave-room-prompt").textContent =
    members.length > 1
      ? `Leave "${name}"? A member will have to add you before you can come back.`
      : `Leave "${name}"? You are its only member, so it will be deleted.`;
  document.getElementById("leave-room-btn").hidden = true;
  document.getElementById("leave-room-confirm").hidden = false;
  document.getElementById("leave-room-cancel-btn").focus();
}

function cancelLeaveRoom() {
  document.getElementById("leave-room-btn").hidden = false;
  document.getElementById("leave-room-confirm").hidden = true;
}

async function leaveRoom() {
  const room = _roomShown;
  if (activeCallId && activeCallChannel === room.channel) await endCall();
  // The room is gone from the new list, which closes the dialog.
  await _changeRoom(`/rooms/private/${room.id}/leave`, {}, showToast);
}
