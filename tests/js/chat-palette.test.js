/**
 * Tests for chat-palette.js: the Jump to box.
 */

const { loadScript } = require("./loadScript");

const $ = (id) => document.getElementById(id);
const labels = () =>
  [...document.querySelectorAll(".palette-label")].map((e) => e.textContent);
const press = (target, key, extra = {}) =>
  target.dispatchEvent(
    new KeyboardEvent("keydown", {
      key,
      bubbles: true,
      cancelable: true,
      ...extra,
    }),
  );
const type = (text) => {
  $("palette-input").value = text;
  $("palette-input").dispatchEvent(new Event("input"));
};
const item = (ch, label, unread) =>
  `<div class="sidebar-item" data-channel="${ch}"><span class="label">${label}</span>${
    unread ? `<span class="unread-badge">${unread}</span>` : ""
  }</div>`;

beforeAll(() => {
  document.body.innerHTML = `
    <div id="sidebar-dynamic">
      ${item("general", "# general")}${item("software", "# software")}
      ${item("firmware", "# firmware", 3)}${item("dm:alice:bob", "@ bob")}
    </div>
    <div id="palette-modal"><input id="palette-input"><div id="palette-list"></div></div>
    <textarea id="msg"></textarea>`;
  Object.assign(global, {
    MENTIONS_CHANNEL: "__mentions__",
    openModalStack: [],
    closePopups: jest.fn(),
    allUsers: ["alice", "bob", "carol"],
    voiceRooms: [{ name: "Lounge", channel: "room:Lounge", participants: [] }],
    recentChannels: () => ["general", "dm:alice:bob"],
    switchChannel: jest.fn(),
    openDirectMessage: jest.fn(),
    joinRoom: jest.fn(),
    openSettings: jest.fn(),
    focusMessageInput: jest.fn(),
    ensureSearchUsersLoaded: () => Promise.resolve(),
    openModal: (el) => (el.style.display = "block"),
    closeModal: (el) => (el.style.display = "none"),
    fuzzySearch: (q, name) =>
      name.toLowerCase().includes(q.toLowerCase())
        ? { score: 1, indices: [] }
        : null,
    highlightFuzzyMatch: (name) => name,
  });
  loadScript("chat-palette.js");
});

beforeEach(() => {
  jest.clearAllMocks();
  global.channel = "general";
  $("palette-modal").style.display = "none";
  press($("msg"), "k", { ctrlKey: true });
});

test("Ctrl+K opens it while typing, unread first, without the open channel", () => {
  expect($("palette-modal").style.display).toBe("block");
  expect(labels()).toEqual(["firmware", "bob", "software"]);
});

test("Enter goes to the highlighted conversation", () => {
  press($("palette-input"), "ArrowDown");
  press($("palette-input"), "Enter");
  expect(switchChannel).toHaveBeenCalledWith("dm:alice:bob");
  expect($("palette-modal").style.display).toBe("none");
});

test("finds people with no conversation yet, each only once", () => {
  type("carol");
  press($("palette-input"), "Enter");
  expect(openDirectMessage).toHaveBeenCalledWith(["carol"]);
  press($("msg"), "k", { ctrlKey: true });
  type("bob");
  expect(labels()).toEqual(["bob", "Search messages for “bob”"]);
});

test("finds rooms and actions", () => {
  type("lounge");
  press($("palette-input"), "Enter");
  expect(joinRoom).toHaveBeenCalledWith(voiceRooms[0]);
  press($("msg"), "k", { ctrlKey: true });
  type("theme");
  press($("palette-input"), "Enter");
  expect(openSettings).toHaveBeenCalled();
});

test("Escape closes it and goes nowhere else", () => {
  const outer = jest.fn();
  document.addEventListener("keydown", outer);
  press($("palette-input"), "Escape");
  document.removeEventListener("keydown", outer);
  expect($("palette-modal").style.display).toBe("none");
  expect(outer).not.toHaveBeenCalled();
});

test("Alt+arrows step through the sidebar and wrap around", () => {
  press($("msg"), "ArrowUp", { altKey: true });
  expect(switchChannel).toHaveBeenLastCalledWith("dm:alice:bob");
  press($("msg"), "ArrowDown", { altKey: true });
  expect(switchChannel).toHaveBeenLastCalledWith("software");
});
