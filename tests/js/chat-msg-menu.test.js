/**
 * Tests for chat-msg-menu.js: the More (⋯) menu on a message.
 */

const { loadScript } = require("./loadScript");

function addMessage(id, { own = false } = {}) {
  const el = document.createElement("div");
  el.className = "msg";
  el.id = `msg-${id}`;
  el.innerHTML =
    '<span class="msg-actions">' +
    (own ? '<button class="edit-btn"></button>' : "") +
    '<button class="more-btn" aria-expanded="false"></button>' +
    "</span>";
  document.getElementById("chat").appendChild(el);
  return el;
}

const menu = () => document.getElementById("msg-menu");
const shown = () => menu().style.display === "block";
const labels = () =>
  [...menu().querySelectorAll(".msg-menu-label")].map((l) => l.textContent);
const item = (action) =>
  menu().querySelector(`.msg-menu-item[data-action="${action}"]`);

function open(id) {
  const btn = document.querySelector(`#msg-${id} .more-btn`);
  openMsgMenu(id, { currentTarget: btn, stopPropagation() {} });
  return btn;
}

beforeAll(() => {
  document.body.innerHTML = `
    <div id="chat"></div>
    <div id="msg-menu" style="display:none"></div>`;
  global.togglePin = jest.fn();
  global.toggleBookmark = jest.fn();
  global.markUnread = jest.fn();
  global.copyMessageLink = jest.fn();
  global.openReminderMenu = jest.fn();
  global.closeReminderMenu = jest.fn();
  global.formatReminderTime = () => "tomorrow 9:00 AM";
  global.requestDeleteMsg = jest.fn(() => false);
  global.disarmDelete = jest.fn();
  loadScript("chat-modals.js"); // for closePopups()
  loadScript("chat-msg-menu.js");
});

beforeEach(() => {
  jest.clearAllMocks();
  closeMsgMenu();
  document.getElementById("chat").innerHTML = "";
  global.pinsById = new Map();
  global.bookmarksById = new Map();
  global.remindersByMsg = new Map();
});

describe("items", () => {
  test("someone else's message has no Delete", () => {
    addMessage(1);
    open(1);
    expect(shown()).toBe(true);
    expect(labels()).toEqual([
      "Pin to channel",
      "Bookmark",
      "Remind me…",
      "Copy link",
      "Mark unread from here",
    ]);
  });

  test("your own message ends with a red Delete", () => {
    addMessage(1, { own: true });
    open(1);
    expect(labels().at(-1)).toBe("Delete message");
    expect(item("delete").classList.contains("danger")).toBe(true);
  });

  test("each item says who it affects", () => {
    addMessage(1);
    open(1);
    expect(item("pin").textContent).toContain("everyone sees it");
    expect(item("bookmark").textContent).toContain("only you");
    expect(item("remind").textContent).toContain("only you");
  });

  test.each([
    ["general", "anyone here"],
    ["private:3", "members only"],
    ["dm:alice:bob", "members only"],
  ])("a link copied from %s says it is for %s", (ch, hint) => {
    addMessage(1);
    global.channel = ch;
    open(1);
    global.channel = "general";
    expect(item("link").textContent).toContain(hint);
  });

  test("labels follow the current state", () => {
    addMessage(1);
    pinsById.set(1, {});
    bookmarksById.set(1, {});
    remindersByMsg.set(1, { remind_at: 123 });
    open(1);
    expect(labels().slice(0, 3)).toEqual([
      "Unpin from channel",
      "Remove bookmark",
      "Change reminder…",
    ]);
    expect(item("remind").textContent).toContain("tomorrow 9:00 AM");
  });
});

describe("actions", () => {
  test.each([
    ["pin", () => togglePin],
    ["bookmark", () => toggleBookmark],
    ["link", () => copyMessageLink],
    ["unread", () => markUnread],
  ])("%s runs and closes the menu", (action, fn) => {
    addMessage(7);
    open(7);
    item(action).click();
    expect(fn()).toHaveBeenCalledWith(7);
    expect(shown()).toBe(false);
  });

  test("Remind me hands over to the reminder menu, anchored on ⋯", () => {
    addMessage(7);
    const btn = open(7);
    item("remind").click();
    expect(shown()).toBe(false);
    expect(openReminderMenu).toHaveBeenCalledWith(
      7,
      expect.objectContaining({ currentTarget: btn }),
    );
  });

  test("the first Delete click arms it and keeps the menu open", () => {
    addMessage(7, { own: true });
    open(7);
    const del = item("delete");
    del.click();
    expect(requestDeleteMsg).toHaveBeenCalledWith(7, expect.anything(), del);
    expect(shown()).toBe(true);
  });

  test("the confirming Delete click closes the menu", () => {
    addMessage(7, { own: true });
    open(7);
    requestDeleteMsg.mockReturnValueOnce(true);
    item("delete").click();
    expect(shown()).toBe(false);
  });
});

describe("opening and closing", () => {
  test("keeps the hover row showing and marks the button expanded", () => {
    const el = addMessage(1);
    const btn = open(1);
    expect(el.classList.contains("msg-menu-open")).toBe(true);
    expect(btn.getAttribute("aria-expanded")).toBe("true");
    closeMsgMenu();
    expect(el.classList.contains("msg-menu-open")).toBe(false);
    expect(btn.getAttribute("aria-expanded")).toBe("false");
  });

  test("a second click on ⋯ closes it", () => {
    addMessage(1);
    open(1);
    open(1);
    expect(shown()).toBe(false);
  });

  test("opening another message's menu moves it there", () => {
    const a = addMessage(1);
    const b = addMessage(2);
    open(1);
    open(2);
    expect(shown()).toBe(true);
    expect(a.classList.contains("msg-menu-open")).toBe(false);
    expect(b.classList.contains("msg-menu-open")).toBe(true);
  });

  test("closing backs out of an armed delete", () => {
    addMessage(1);
    open(1);
    closeMsgMenu();
    expect(disarmDelete).toHaveBeenCalled();
  });

  test("a click outside and Escape both close it", () => {
    addMessage(1);
    open(1);
    document.body.click();
    expect(shown()).toBe(false);
    open(1);
    document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
    expect(shown()).toBe(false);
  });

  test("positions under the button, flipping above near the bottom", () => {
    addMessage(1);
    const btn = document.querySelector("#msg-1 .more-btn");
    btn.getBoundingClientRect = () => ({
      left: 500,
      right: 520,
      top: 100,
      bottom: 120,
    });
    openMsgMenu(1, { currentTarget: btn, stopPropagation() {} });
    expect(menu().style.top).toBe("124px");
    closeMsgMenu();
    btn.getBoundingClientRect = () => ({
      left: 500,
      right: 520,
      top: globalThis.innerHeight - 30,
      bottom: globalThis.innerHeight - 10,
    });
    openMsgMenu(1, { currentTarget: btn, stopPropagation() {} });
    expect(parseInt(menu().style.top, 10)).toBeLessThan(
      globalThis.innerHeight - 30,
    );
  });
});

describe("keyboard", () => {
  test("focuses the first item and moves with the arrow keys", () => {
    addMessage(1, { own: true });
    open(1);
    const items = [...menu().querySelectorAll(".msg-menu-item")];
    expect(document.activeElement).toBe(items[0]);
    const key = (k) =>
      menu().dispatchEvent(
        new KeyboardEvent("keydown", { key: k, bubbles: true }),
      );
    key("ArrowDown");
    expect(document.activeElement).toBe(items[1]);
    key("ArrowUp");
    key("ArrowUp");
    expect(document.activeElement).toBe(items.at(-1));
    key("Home");
    expect(document.activeElement).toBe(items[0]);
    key("End");
    expect(document.activeElement).toBe(items.at(-1));
  });

  test("Escape inside the menu returns focus to ⋯", () => {
    addMessage(1);
    const btn = open(1);
    menu().dispatchEvent(
      new KeyboardEvent("keydown", { key: "Escape", bubbles: true }),
    );
    expect(shown()).toBe(false);
    expect(document.activeElement).toBe(btn);
  });
});

test("opening it closes any other popup, such as the reaction picker", () => {
  global.closeReactionPicker = jest.fn();
  addMessage(1);
  open(1);
  expect(closeReactionPicker).toHaveBeenCalled();
  expect(shown()).toBe(true);
  delete global.closeReactionPicker;
});
