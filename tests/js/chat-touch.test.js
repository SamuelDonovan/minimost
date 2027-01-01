/**
 * Tests for showing a message's buttons by tapping it, which lives in chat.html.
 */

const fs = require("fs");
const path = require("path");

const template = fs.readFileSync(
  path.join(__dirname, "../../src/minimost/templates/chat.html"),
  "utf8",
);
const source = template.slice(
  template.indexOf("function closeMessageActions("),
  template.indexOf("// A tap that misses the message list entirely"),
);

const $ = (id) => document.getElementById(id);

function tap(el, pointerType = "touch") {
  const down = new Event("pointerdown", { bubbles: true });
  down.pointerType = pointerType;
  el.dispatchEvent(down);
  el.dispatchEvent(new Event("pointerup", { bubbles: true }));
  const openAtClick = $("one").classList.contains("actions-open");
  el.dispatchEvent(new Event("click", { bubbles: true }));
  return openAtClick;
}

beforeAll(() => {
  document.body.innerHTML = `<div id="chat">
    <div class="msg" id="one"><p id="text"></p>
      <span class="msg-actions"><button id="edit"></button></span></div>
    <div class="msg" id="two"></div></div>`;
  new Function(source)();
  // As the page does: the buttons' clicks go no further than <body>.
  document.body.addEventListener(
    "click",
    (e) => e.target.id === "edit" && e.stopPropagation(),
    true,
  );
});

beforeEach(() => {
  $("one").classList.remove("actions-open");
  $("two").classList.remove("actions-open");
});

const isOpen = (id) => $(id).classList.contains("actions-open");

test("a tap shows the buttons, and another hides them", () => {
  tap($("text"));
  expect(isOpen("one")).toBe(true);
  tap($("text"));
  expect(isOpen("one")).toBe(false);
});

test("the buttons stay until the tap on one has landed", () => {
  tap($("text"));
  // Hidden by the time of the click, the button would not be what was clicked.
  expect(tap($("edit"))).toBe(true);
  expect(isOpen("one")).toBe(false);
});

test("only one message shows its buttons, and a mouse shows none", () => {
  tap($("text"));
  tap($("two"));
  expect([isOpen("one"), isOpen("two")]).toEqual([false, true]);
  tap($("two"));
  tap($("two"), "mouse");
  expect(isOpen("two")).toBe(false);
});
