/**
 * Tests for chat-actions.js
 *
 * The file wires up the markup present when it loads, so that is put in place
 * first, along with stand-ins for the functions the actions call.
 */

const { loadScript } = require("./loadScript");

const $ = (id) => document.getElementById(id);

beforeAll(() => {
  document.body.innerHTML = `
    <button id="open" data-on-click="openEmojiPicker"></button>
    <button id="bold" data-on-click="formatMsg" data-marker="**"></button>
    <button id="unknown" data-on-click="constructor"></button>
    <input id="users-modal-search">
    <div id="panel" data-start-hidden></div>
    <div id="chat"></div>`;
  for (const name of [
    "copyCodeBlock",
    "filterUsersModal",
    "formatMsg",
    "openEmojiPicker",
    "openMsgMenu",
    "toggleReaction",
  ]) {
    globalThis[name] = jest.fn();
  }
  jest.spyOn(console, "error").mockImplementation(() => {});
  loadScript("chat-actions.js");
});

beforeEach(() => {
  jest.clearAllMocks();
  $("chat").innerHTML = "";
});

describe("page buttons", () => {
  test("pass the event on, anchored to the button", () => {
    let anchor;
    openEmojiPicker.mockImplementation((e) => (anchor = e.currentTarget));
    $("open").click();
    expect(anchor).toBe($("open"));
  });

  test("read their argument from the markup", () => {
    $("bold").click();
    expect(formatMsg).toHaveBeenCalledWith("**");
  });

  test("ignore a name that is not in the list", () => {
    expect(() => $("unknown").click()).not.toThrow();
  });

  test("search box filters as you type", () => {
    $("users-modal-search").value = "al";
    $("users-modal-search").dispatchEvent(new Event("input"));
    expect(filterUsersModal).toHaveBeenCalledWith("al");
  });
});

describe("message controls", () => {
  test("work on messages added later, from a click on their icon", () => {
    $("chat").innerHTML =
      '<span data-msg-action="toggle-reaction" data-target-id="7" data-reaction="heart"><b>x</b></span>';
    $("chat").querySelector("b").click();
    expect(toggleReaction).toHaveBeenCalledWith(7, "heart");
  });

  test("anchor a menu to the control and can stop the click", () => {
    const outside = jest.fn();
    document.addEventListener("click", outside);
    openMsgMenu.mockImplementation((id, e) => e.stopPropagation());
    $("chat").innerHTML =
      '<button data-msg-action="menu" data-target-id="3"></button>';
    const btn = $("chat").firstChild;
    btn.click();
    document.removeEventListener("click", outside);
    expect(openMsgMenu.mock.calls[0][0]).toBe(3);
    expect(openMsgMenu.mock.calls[0][1].currentTarget).toBe(btn);
    expect(outside).not.toHaveBeenCalled();
  });

  test("ignore a name that is not in the list", () => {
    $("chat").innerHTML = '<b data-msg-action="constructor"></b>';
    expect(() => $("chat").firstChild.click()).not.toThrow();
  });
});

describe("images that fail to load", () => {
  const settled = () => new Promise((resolve) => setTimeout(resolve, 0));

  test("a file that is still there is damaged, not expired", async () => {
    global.fetch = jest.fn(() => Promise.resolve({ status: 200 }));
    $("chat").innerHTML = '<img src="/files/x.png" data-fallback="retention">';
    $("chat").firstChild.dispatchEvent(new Event("error"));
    await settled();
    expect($("chat").textContent).toMatch(/can't be shown/);
  });

  test("show the retention picture, once", async () => {
    global.fetch = jest.fn(() => Promise.resolve({ status: 404 }));
    $("chat").innerHTML = '<img src="/files/x.png" data-fallback="retention">';
    const img = $("chat").firstChild;
    img.dispatchEvent(new Event("error"));
    await settled();
    expect(img.getAttribute("src")).toBe("/static/retention.png");
    expect(img.dataset.fallback).toBeUndefined();
  });

  test("give way to their alt text", () => {
    $("chat").innerHTML = '<img alt=":wave:" data-fallback="alt">';
    $("chat").firstChild.dispatchEvent(new Event("error"));
    expect($("chat").innerHTML).toBe(":wave:");
  });
});

test("name colours are applied to inserted markup", () => {
  $("chat").innerHTML = '<span data-name-color="#ff0000">bob</span>';
  paintNameColors($("chat"));
  expect($("chat").firstChild.style.getPropertyValue("--name")).toBe("#ff0000");
});

test("start-hidden elements are handed over to style.display", () => {
  expect($("panel").style.display).toBe("none");
  expect($("panel").dataset.startHidden).toBeUndefined();
});
