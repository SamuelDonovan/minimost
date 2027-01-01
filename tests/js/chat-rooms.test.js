/**
 * Tests for chat-rooms.js: voice rooms in the sidebar.
 */

const { loadScript } = require("./loadScript");

const LOUNGE = { name: "Lounge", channel: "room:Lounge", participants: [] };
const PAIRING = { name: "Pairing", channel: "room:Pairing", participants: [] };
const CRIT = {
  id: 7,
  name: "Crit",
  channel: "private-room:7",
  participants: [],
  members: ["alice", "bob"],
};

const $ = (id) => document.getElementById(id);
const settle = () => new Promise((resolve) => setTimeout(resolve));

const reply = (ok, body) =>
  fetch.mockResolvedValueOnce({ ok, json: () => Promise.resolve(body) });

beforeAll(() => {
  document.body.innerHTML = `<div id="sidebar-dynamic"></div>
    <div id="room-modal"><form id="room-rename-form">
      <input id="room-name-input"></form>
      <p id="room-error"></p><b id="room-members-title"></b>
      <ul id="room-members"></ul><button id="leave-room-btn"></button>
      <div id="leave-room-confirm" hidden><p id="leave-room-prompt"></p>
      <button id="leave-room-cancel-btn"></button></div></div>`;
  Object.assign(global, {
    makeAvatarWrap: () => document.createElement("i"),
    showToast: jest.fn(),
    closeSidebar: jest.fn(),
    endCall: jest.fn(() => Promise.resolve()),
    toggleCallMinimized: jest.fn(),
    _isRoom: (ch) => /^(private-)?room:/.test(ch || ""),
    openModal: jest.fn(),
    closeModal: jest.fn((el) => el.dispatchEvent(new Event("modalclose"))),
    openPeopleDialog: jest.fn(),
    closeCreatePrivateChannel: jest.fn(),
    _requireSecureContext: jest.fn(() => true),
    _enterCall: jest.fn((id, ch) => {
      global.activeCallId = id;
      global.activeCallChannel = ch;
      return Promise.resolve();
    }),
  });
  loadScript("chat-rooms.js");
  addRoomsSection(document.getElementById("sidebar-dynamic"));
});

beforeEach(() => {
  jest.clearAllMocks();
  global.activeCallId = null;
  global.activeCallChannel = null;
});

test("shows each room and who is in it, and nothing without rooms", () => {
  applyRooms([
    { ...LOUNGE, participants: ["bob"] },
    { ...PAIRING, name: "<b>" },
  ]);
  const rows = [...document.querySelectorAll(".room-row")];
  expect(rows.map((r) => r.textContent)).toEqual(["Loungebob", "<b>"]);
  applyRooms([]);
  expect(document.getElementById("voice-rooms").textContent).toBe("");
});

test("joining enters the room's call, minimized", async () => {
  reply(true, { call_id: "c1", channel: "room:Lounge", last_signal_id: 4 });
  await joinRoom(LOUNGE);
  expect(_enterCall).toHaveBeenCalledWith("c1", "room:Lounge", 4, false);
  expect(toggleCallMinimized).toHaveBeenCalledWith(true);
});

test("another room is one click away, and a muted microphone stays so", async () => {
  global.audioMuted = true;
  endCall.mockImplementationOnce(() => {
    global.audioMuted = false; // as hanging up does
    return Promise.resolve();
  });
  global.activeCallId = "c1";
  global.activeCallChannel = "room:Lounge";
  reply(true, { call_id: "c2", channel: "room:Pairing", last_signal_id: 0 });
  await joinRoom(PAIRING);
  expect(endCall).toHaveBeenCalled();
  expect(_enterCall).toHaveBeenCalledWith("c2", "room:Pairing", 0, true);
});

test("the room you are in opens its panel instead", async () => {
  global.activeCallId = "c1";
  global.activeCallChannel = "room:Lounge";
  await joinRoom(LOUNGE);
  expect(toggleCallMinimized).toHaveBeenCalledWith(false);
  expect(fetch).not.toHaveBeenCalled();
});

test("a call is not dropped for a room", async () => {
  global.activeCallId = "c1";
  global.activeCallChannel = "dm:alice:bob";
  await joinRoom(LOUNGE);
  expect(endCall).not.toHaveBeenCalled();
  expect(showToast).toHaveBeenCalled();
});

test("says why when the room cannot be joined", async () => {
  reply(false, { error: "This room is full." });
  await joinRoom(LOUNGE);
  expect(showToast).toHaveBeenCalledWith("This room is full.");
  expect(_enterCall).not.toHaveBeenCalled();
});

describe("private rooms", () => {
  // Answer a change with success, and the refetch after it with *rooms*.
  const change = (rooms) => {
    reply(true, {});
    fetch.mockResolvedValueOnce({ json: () => Promise.resolve(rooms) });
  };

  test("only they have settings", () => {
    applyRooms([LOUNGE, CRIT]);
    const [open, crit] = document.querySelectorAll(".room-row");
    expect(open.querySelector(".room-more")).toBeNull();
    crit.querySelector(".room-more").click();
    expect($("room-name-input").value).toBe("Crit");
    expect($("room-members").textContent).toBe("alicebob");
  });

  test("are joined by ID", async () => {
    reply(true, { call_id: "c1", channel: CRIT.channel, last_signal_id: 0 });
    await joinRoom(CRIT);
    expect(fetch.mock.calls[0][0]).toBe("/rooms/private/7/join");
    expect(_enterCall).toHaveBeenCalledWith("c1", CRIT.channel, 0, false);
  });

  test("are created with a name and members", async () => {
    openCreatePrivateRoom();
    change([LOUNGE, CRIT]);
    await openPeopleDialog.mock.calls[0][0].submit("Crit", ["bob"]);
    const [path, { body }] = fetch.mock.calls[0];
    expect(path).toBe("/rooms/private");
    expect(JSON.parse(body)).toEqual({ name: "Crit", members: ["bob"] });
    expect(closeCreatePrivateChannel).toHaveBeenCalled();
    expect(globalThis.voiceRooms).toHaveLength(2);
  });

  test("keep the dialog open when creating fails", async () => {
    openCreatePrivateRoom();
    reply(false, { error: "Slow down." });
    await openPeopleDialog.mock.calls[0][0].submit("Crit", []);
    expect(showToast).toHaveBeenCalledWith("Slow down.");
    expect(closeCreatePrivateChannel).not.toHaveBeenCalled();
  });

  test("offer to add only people who are not in yet", async () => {
    openRoomModal(CRIT);
    addRoomMembers();
    const dialog = openPeopleDialog.mock.calls[0][0];
    expect(dialog.taken).toEqual(["alice", "bob"]);
    change([{ ...CRIT, members: ["alice", "bob", "carol"] }]);
    await dialog.submit("", ["carol"]);
    expect(fetch.mock.calls[0][0]).toBe("/rooms/private/7/members");
    expect($("room-members-title").textContent).toBe("Members (3)");
  });

  test("can be renamed", async () => {
    openRoomModal(CRIT);
    $("room-name-input").value = "Reviews";
    change([{ ...CRIT, name: "Reviews" }]);
    $("room-rename-form").dispatchEvent(new Event("submit"));
    await settle();
    expect(fetch.mock.calls[0][0]).toBe("/rooms/private/7/rename");
    expect(document.querySelector(".room-row").textContent).toBe("Reviews");
  });

  test("leaving asks first, ends the call and closes the dialog", async () => {
    openRoomModal(CRIT);
    askLeaveRoom();
    expect($("leave-room-confirm").hidden).toBe(false);
    expect(fetch).not.toHaveBeenCalled();
    global.activeCallId = "c1";
    global.activeCallChannel = CRIT.channel;
    change([LOUNGE]);
    await leaveRoom();
    expect(endCall).toHaveBeenCalled();
    expect(fetch.mock.calls[0][0]).toBe("/rooms/private/7/leave");
    expect(closeModal).toHaveBeenCalledWith($("room-modal"));
  });

  test("the last member is told the room will be deleted", () => {
    openRoomModal({ ...CRIT, members: ["alice"] });
    askLeaveRoom();
    expect($("leave-room-prompt").textContent).toContain("deleted");
  });

  test("a change from elsewhere leaves a half-typed name alone", () => {
    openRoomModal(CRIT);
    $("room-name-input").value = "Revi";
    applyRooms([{ ...CRIT, name: "Other" }]);
    expect($("room-name-input").value).toBe("Revi");
  });
});
