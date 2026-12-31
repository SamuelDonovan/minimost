/**
 * Tests for chat-rooms.js: voice rooms in the sidebar.
 */

const { loadScript } = require("./loadScript");

const reply = (ok, body) =>
  fetch.mockResolvedValueOnce({ ok, json: () => Promise.resolve(body) });

beforeAll(() => {
  document.body.innerHTML = '<div id="sidebar-dynamic"></div>';
  Object.assign(global, {
    makeAvatarWrap: () => document.createElement("i"),
    showToast: jest.fn(),
    closeSidebar: jest.fn(),
    endCall: jest.fn(() => Promise.resolve()),
    toggleCallMinimized: jest.fn(),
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
    { name: "Lounge", participants: ["bob"] },
    { name: "<b>", participants: [] },
  ]);
  const rows = [...document.querySelectorAll(".room-row")];
  expect(rows.map((r) => r.textContent)).toEqual(["Loungebob", "<b>"]);
  applyRooms([]);
  expect(document.getElementById("voice-rooms").textContent).toBe("");
});

test("joining enters the room's call, minimized", async () => {
  reply(true, { call_id: "c1", channel: "room:Lounge", last_signal_id: 4 });
  await joinRoom("Lounge");
  expect(_enterCall).toHaveBeenCalledWith("c1", "room:Lounge", 4);
  expect(toggleCallMinimized).toHaveBeenCalledWith(true);
});

test("another room is one click away", async () => {
  global.activeCallId = "c1";
  global.activeCallChannel = "room:Lounge";
  reply(true, { call_id: "c2", channel: "room:Pairing", last_signal_id: 0 });
  await joinRoom("Pairing");
  expect(endCall).toHaveBeenCalled();
  expect(_enterCall).toHaveBeenCalled();
});

test("the room you are in opens its panel instead", async () => {
  global.activeCallId = "c1";
  global.activeCallChannel = "room:Lounge";
  await joinRoom("Lounge");
  expect(toggleCallMinimized).toHaveBeenCalledWith(false);
  expect(fetch).not.toHaveBeenCalled();
});

test("a call is not dropped for a room", async () => {
  global.activeCallId = "c1";
  global.activeCallChannel = "dm:alice:bob";
  await joinRoom("Lounge");
  expect(endCall).not.toHaveBeenCalled();
  expect(showToast).toHaveBeenCalled();
});

test("says why when the room cannot be joined", async () => {
  reply(false, { error: "This room is full." });
  await joinRoom("Lounge");
  expect(showToast).toHaveBeenCalledWith("This room is full.");
  expect(_enterCall).not.toHaveBeenCalled();
});
