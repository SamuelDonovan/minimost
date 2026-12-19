/**
 * Tests for chat-collapse.js
 *
 * jsdom does no layout, so scrollHeight is stubbed per element and the
 * ResizeObserver is replaced with a recorder the tests can fire by hand.
 */

const { loadScript } = require("./loadScript");

let observed;
let observerCallback;

beforeAll(() => {
  observed = [];
  global.ResizeObserver = class {
    constructor(cb) {
      observerCallback = cb;
    }
    observe(el) {
      observed.push(el);
    }
  };
  loadScript("chat-collapse.js");
});

beforeEach(() => {
  document.body.innerHTML = '<div id="chat"></div>';
  observed.length = 0;
  _expandedMsgTexts.clear();
});

function setHeight(el, px) {
  Object.defineProperty(el, "scrollHeight", {
    configurable: true,
    get: () => px,
  });
}

// Mirrors the .msg structure _buildMsgHtml produces.
function addMessage(id, height) {
  const el = document.createElement("div");
  el.className = "msg";
  el.id = `msg-${id}`;
  el.innerHTML =
    '<div class="msg-content-col"><div class="msg-body">' +
    `<div class="text" id="msg-text-${id}">hello</div>` +
    "</div></div>";
  document.getElementById("chat").appendChild(el);
  setHeight(el.querySelector(".text"), height);
  return el;
}

const textOf = (el) => el.querySelector(".text");
const toggleOf = (el) => el.querySelector(".msg-collapse-toggle");

describe("observeMsgCollapse", () => {
  test("collapses a tall message and adds a Show more toggle", () => {
    const m = addMessage(1, 2000);
    observeMsgCollapse([m]);
    expect(textOf(m).classList.contains("collapsed")).toBe(true);
    const toggle = toggleOf(m);
    expect(toggle.textContent).toBe("Show more");
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    expect(toggle.getAttribute("aria-controls")).toBe("msg-text-1");
    // Sits right after the text, not inside it.
    expect(textOf(m).nextElementSibling).toBe(toggle);
  });

  test("leaves a short message alone", () => {
    const m = addMessage(2, 100);
    observeMsgCollapse([m]);
    expect(textOf(m).classList.contains("collapsed")).toBe(false);
    expect(toggleOf(m)).toBeNull();
  });

  test("does not collapse a message only slightly over the limit", () => {
    const m = addMessage(3, MSG_COLLAPSE_HEIGHT_PX + 20);
    observeMsgCollapse([m]);
    expect(toggleOf(m)).toBeNull();
  });

  test("watches each message text for reflows", () => {
    const a = addMessage(4, 100);
    const b = addMessage(5, 100);
    observeMsgCollapse([a, b]);
    expect(observed).toEqual([textOf(a), textOf(b)]);
  });

  test("ignores rows without text (file-only messages, dividers)", () => {
    const d = document.createElement("div");
    document.getElementById("chat").appendChild(d);
    expect(() => observeMsgCollapse([d, null])).not.toThrow();
    expect(observed).toEqual([]);
  });

  test("collapses when a reflow makes the text tall", () => {
    const m = addMessage(6, 100);
    observeMsgCollapse([m]);
    setHeight(textOf(m), 2000);
    observerCallback([{ target: textOf(m) }]);
    expect(textOf(m).classList.contains("collapsed")).toBe(true);
  });
});

describe("toggleMsgCollapse", () => {
  test("expands and collapses again", () => {
    const m = addMessage(7, 2000);
    observeMsgCollapse([m]);
    toggleOf(m).click();
    expect(textOf(m).classList.contains("collapsed")).toBe(false);
    expect(toggleOf(m).textContent).toBe("Show less");
    expect(toggleOf(m).getAttribute("aria-expanded")).toBe("true");
    toggleOf(m).click();
    expect(textOf(m).classList.contains("collapsed")).toBe(true);
    expect(toggleOf(m).textContent).toBe("Show more");
  });

  test("keeps the toggle in place on screen when collapsing", () => {
    const m = addMessage(8, 2000);
    observeMsgCollapse([m]);
    const chat = document.getElementById("chat");
    chat.scrollTop = 0;
    toggleOf(m).click(); // expand
    chat.scrollTop = 1500;
    let top = 900;
    toggleOf(m).getBoundingClientRect = () => ({ top });
    // Collapsing moves the toggle up by 600px.
    const realPaint = _paintCollapseToggle;
    global._paintCollapseToggle = (...args) => {
      realPaint(...args);
      top = 300;
    };
    try {
      toggleOf(m).click();
    } finally {
      global._paintCollapseToggle = realPaint;
    }
    expect(chat.scrollTop).toBe(900);
  });

  test("expanded state survives the row being re-rendered", () => {
    const m = addMessage(9, 2000);
    observeMsgCollapse([m]);
    toggleOf(m).click();
    // A reaction or remote edit rebuilds the row from scratch.
    m.innerHTML =
      '<div class="msg-content-col"><div class="msg-body">' +
      '<div class="text" id="msg-text-9">hello</div></div></div>';
    setHeight(textOf(m), 2000);
    observeMsgCollapse([m]);
    expect(textOf(m).classList.contains("collapsed")).toBe(false);
    expect(toggleOf(m).textContent).toBe("Show less");
  });
});

describe("updateMsgCollapse", () => {
  test("un-collapses while the message is being edited", () => {
    const m = addMessage(10, 2000);
    observeMsgCollapse([m]);
    textOf(m).dataset.editing = "true";
    updateMsgCollapse(textOf(m));
    expect(textOf(m).classList.contains("collapsed")).toBe(false);
    expect(toggleOf(m)).toBeNull();
  });

  test("drops the toggle when an edit makes the message short", () => {
    const m = addMessage(11, 2000);
    observeMsgCollapse([m]);
    setHeight(textOf(m), 50);
    updateMsgCollapse(textOf(m));
    expect(toggleOf(m)).toBeNull();
    expect(textOf(m).classList.contains("collapsed")).toBe(false);
  });

  test("skips elements no longer in the document", () => {
    const m = addMessage(12, 2000);
    const text = textOf(m);
    m.remove();
    updateMsgCollapse([text]);
    expect(text.classList.contains("collapsed")).toBe(false);
  });
});

describe("following the bottom", () => {
  afterEach(() => {
    delete global.stopFollowingBottom;
  });

  test("expanding stops following the bottom; collapsing does not", () => {
    global.stopFollowingBottom = jest.fn();
    const m = addMessage(13, 2000);
    observeMsgCollapse([m]);
    toggleOf(m).click(); // expand
    expect(global.stopFollowingBottom).toHaveBeenCalledTimes(1);
    toggleOf(m).click(); // collapse
    expect(global.stopFollowingBottom).toHaveBeenCalledTimes(1);
  });
});
