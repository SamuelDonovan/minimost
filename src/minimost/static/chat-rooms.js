// Voice rooms: always-open calls in the sidebar that show who is inside.
//
// A room is a call whose channel is "room:<name>" (see rooms.py), so once
// joined, everything is handled by chat-calls.js.

globalThis.voiceRooms = [];
let _joiningRoom = false;

const _ROOM_ICON =
  '<svg aria-hidden="true" xmlns="http://www.w3.org/2000/svg" width="14" height="14" fill="currentColor" viewBox="0 0 16 16"><path d="M9 4a.5.5 0 0 0-.812-.39L5.825 5.5H3.500A.5.5 0 0 0 3 6v4a.5.5 0 0 0 .5.5h2.325l2.363 1.89A.5.5 0 0 0 9 12zm3.025 4a4.500 4.500 0 0 1-1.318 3.182L10 10.475A3.500 3.500 0 0 0 11.025 8 3.500 3.500 0 0 0 10 5.525l.707-.707A4.500 4.500 0 0 1 12.025 8"/></svg>';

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
}

function _roomSummary(room) {
  const names = room.participants;
  if (!names.length) return `${room.name}, voice room, empty`;
  return `${room.name}, voice room: ${names.join(", ")}`;
}

function _roomRow(room) {
  const joined = activeCallId && activeCallChannel === `room:${room.name}`;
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
  open.addEventListener("click", () => void joinRoom(room.name));
  row.appendChild(open);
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
  const focused = [...section.querySelectorAll(".room-open")].indexOf(
    document.activeElement,
  );
  const title = document.createElement("b");
  title.textContent = "Voice Rooms";
  section.replaceChildren(
    document.createElement("hr"),
    title,
    ...globalThis.voiceRooms.map(_roomRow),
  );
  section.querySelectorAll(".room-open")[focused]?.focus();
}

async function joinRoom(name) {
  const roomChannel = `room:${name}`;
  if (_joiningRoom) return;
  if (activeCallId && activeCallChannel === roomChannel) {
    toggleCallMinimized(false);
    return;
  }
  // Moving between rooms is one click. A call or meeting is not left so lightly.
  if (activeCallId && !activeCallChannel?.startsWith("room:")) {
    showToast("Leave the call you are on before joining a room");
    return;
  }
  if (!_requireSecureContext()) return;

  _joiningRoom = true;
  try {
    if (activeCallId) await endCall();
    const resp = await fetch("/rooms/join", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name }),
    });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok || !data.call_id) {
      showToast(data.error || "Could not join the room");
      return;
    }
    closeSidebar();
    await _enterCall(data.call_id, data.channel, data.last_signal_id);
    // People sit in a room while they work, so it starts out of the way.
    if (activeCallId) toggleCallMinimized(true);
    renderRooms();
  } catch {
    showToast("Could not join the room");
  } finally {
    _joiningRoom = false;
  }
}
