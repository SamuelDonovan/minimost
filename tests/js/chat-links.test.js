/**
 * Tests for chat-links.js: jumping to a message, and links to one.
 *
 * The channel loading it drives (switchChannel, loadOlderMessages) lives in
 * chat.html, so a small stand-in for a paged channel takes its place here.
 */

const { loadScript } = require("./loadScript");

const $ = (id) => document.getElementById(id);
const CHANNEL = "software";

// Render message *id*, sent at ts = id.
function render(id) {
  const el = document.createElement("div");
  el.id = `msg-${id}`;
  el.scrollIntoView = jest.fn();
  $("chat").prepend(el);
  return el;
}

// A channel whose newest page reaches back to *newest*, each older page
// *perPage* further, down to message 1.
function pagedChannel({ newest, perPage = 100, missing = [] }) {
  global.switchChannel = jest.fn((ch) => {
    global.channel = ch;
    global.oldestLoadedTs = newest;
    global.hasMoreHistory = newest > 1;
  });
  global.loadOlderMessages = jest.fn(async () => {
    const from = Math.max(1, oldestLoadedTs - perPage);
    for (let id = from; id < oldestLoadedTs; id++)
      if (!missing.includes(id)) render(id);
    global.oldestLoadedTs = from;
    global.hasMoreHistory = from > 1;
  });
}

beforeAll(() => {
  document.body.innerHTML = '<div id="chat"></div>';
  global.showToast = jest.fn();
  global.stopFollowingBottom = jest.fn();
  loadScript("chat-links.js");
  global.JUMP_SETTLE_MS = 0;
  global.JUMP_POLL_MS = 1;
  global.JUMP_RENDER_TIMEOUT_MS = 30;
});

beforeEach(() => {
  jest.clearAllMocks();
  $("chat").replaceChildren();
  global.channel = "general";
  global.oldestLoadedTs = null;
  global.hasMoreHistory = true;
  global.loadingOlderHistory = false;
  global.pendingJumpMsgId = null;
  pagedChannel({ newest: 1000 });
});

describe("revealMessage()", () => {
  test("goes straight to a message that is already loaded", async () => {
    const el = render(1005);
    await revealMessage(CHANNEL, 1005, 1005);
    // Not "smooth", which a history load landing meanwhile would cut short.
    expect(el.scrollIntoView).toHaveBeenCalledWith({
      behavior: "auto",
      block: "center",
    });
    expect(el.classList.contains("jump-target")).toBe(true);
    expect(loadOlderMessages).not.toHaveBeenCalled();
    expect(pendingJumpMsgId).toBeNull();
  });

  test("the flash ends by itself", () => {
    jest.useFakeTimers();
    const el = render(1005);
    scrollToMsg(1005);
    jest.advanceTimersByTime(JUMP_FLASH_MS - 1);
    scrollToMsg(1005); // again: the first flash must not end this one
    jest.advanceTimersByTime(JUMP_FLASH_MS - 1);
    expect(el.classList.contains("jump-target")).toBe(true);
    jest.advanceTimersByTime(1);
    expect(el.classList.contains("jump-target")).toBe(false);
    jest.useRealTimers();
    expect(() => scrollToMsg(31337)).not.toThrow(); // not on screen
  });

  test("loads as much history as it takes", async () => {
    await revealMessage(CHANNEL, 750, 750);
    expect(loadOlderMessages).toHaveBeenCalledTimes(3);
    expect($("msg-750").classList.contains("jump-target")).toBe(true);
    expect(showToast).not.toHaveBeenCalled();
  });

  test("says a message that isn't where it should be may be deleted", async () => {
    pagedChannel({ newest: 1000, missing: [950] });
    await revealMessage(CHANNEL, 950, 950);
    expect(showToast).toHaveBeenCalledWith(JUMP_GONE);
  });

  test("says when a message is past the limit, not that it was deleted", async () => {
    pagedChannel({ newest: 1000, perPage: 10 });
    await revealMessage(CHANNEL, 5, 5);
    expect(loadOlderMessages).toHaveBeenCalledTimes(JUMP_MAX_PAGES);
    expect(showToast).toHaveBeenCalledWith(JUMP_TOO_FAR);
  });

  test("says when history could not be loaded", async () => {
    global.loadOlderMessages = jest.fn(async () => {}); // failed: nothing moved
    await revealMessage(CHANNEL, 750, 750);
    expect(loadOlderMessages).toHaveBeenCalledTimes(1);
    expect(showToast).toHaveBeenCalledWith(JUMP_FAILED);
  });

  test("waits for a load that scrolling already started", async () => {
    const jump = revealMessage(CHANNEL, 950, 950);
    global.loadingOlderHistory = true;
    setTimeout(() => (global.loadingOlderHistory = false), 5);
    await jump;
    expect($("msg-950").classList.contains("jump-target")).toBe(true);
  });

  test("gives up quietly when the reader moves to another channel", async () => {
    global.loadOlderMessages = jest.fn(async () => {
      global.channel = "random";
    });
    await revealMessage(CHANNEL, 750, 750);
    expect(showToast).not.toHaveBeenCalled();
    expect(pendingJumpMsgId).toBeNull();
  });

  test("an unexpected error is reported and releases the jump", async () => {
    global.switchChannel = jest.fn(() => {
      throw new Error("boom");
    });
    await revealMessage(CHANNEL, 750, 750);
    expect(showToast).toHaveBeenCalledWith(JUMP_FAILED);
    expect(pendingJumpMsgId).toBeNull();
  });
});

describe("copyMessageLink()", () => {
  test("copies the address, warning that a localhost one is no use", async () => {
    await copyMessageLink(4812); // jsdom's page is at http://localhost
    expect(navigator.clipboard.writeText).toHaveBeenCalledWith(
      `${location.origin}/m/4812`,
    );
    expect(showToast).toHaveBeenCalledWith(
      "Link copied, but localhost only works on this computer",
    );
  });

  test("just confirms on a shared address", async () => {
    const local = global.isLocalOnlyAddress;
    global.isLocalOnlyAddress = () => false;
    await copyMessageLink(4812);
    global.isLocalOnlyAddress = local;
    expect(showToast).toHaveBeenCalledWith("Link copied", "success");
  });

  test("reports an unavailable clipboard", async () => {
    navigator.clipboard.writeText.mockRejectedValueOnce(new Error("denied"));
    await copyMessageLink(4812);
    expect(showToast).toHaveBeenCalledWith(
      expect.stringContaining("Could not copy"),
    );
  });
});

describe("clicking a message link in a message", () => {
  function click(href, init = {}) {
    const a = document.createElement("a");
    a.href = href;
    a.innerHTML = "<b>link</b>";
    $("chat").append(a);
    const e = new MouseEvent("click", {
      bubbles: true,
      cancelable: true,
      ...init,
    });
    // Keep jsdom from trying to navigate for the clicks left to the browser.
    let handled;
    const stop = (ev) => {
      handled = ev.defaultPrevented;
      ev.preventDefault();
    };
    document.addEventListener("click", stop, { once: true });
    a.firstChild.dispatchEvent(e);
    return handled;
  }

  const settle = () => new Promise((r) => setTimeout(r, 20));

  test("opens it in place", async () => {
    render(1005);
    fetch.mockResolvedValueOnce({
      ok: true,
      json: () => Promise.resolve({ id: 1005, channel: CHANNEL, ts: 1005 }),
    });
    expect(click(`${location.origin}/m/1005`)).toBe(true);
    await settle();
    expect(fetch).toHaveBeenCalledWith("/message/1005/location");
    expect(switchChannel).toHaveBeenCalledWith(CHANNEL);
    expect($("msg-1005").classList.contains("jump-target")).toBe(true);
  });

  test("shows the server's refusal and stays put", async () => {
    fetch.mockResolvedValueOnce({
      ok: false,
      json: () => Promise.resolve({ error: "deleted, or no access" }),
    });
    click(`${location.origin}/m/7`);
    await settle();
    expect(showToast).toHaveBeenCalledWith("deleted, or no access");
    expect(switchChannel).not.toHaveBeenCalled();
  });

  test("reports an unreachable server", async () => {
    fetch.mockRejectedValueOnce(new Error("offline"));
    click(`${location.origin}/m/7`);
    await settle();
    expect(showToast).toHaveBeenCalledWith(JUMP_FAILED);
  });

  test.each([
    ["Ctrl-click", "/m/7", { ctrlKey: true }],
    ["Cmd-click", "/m/7", { metaKey: true }],
    ["Shift-click", "/m/7", { shiftKey: true }],
    ["middle click", "/m/7", { button: 1 }],
    ["another page here", "/m/7/x", {}],
    ["another server", "https://other.example/m/7", {}],
  ])("%s is left to the browser", (_name, path, init) => {
    fetch.mockClear();
    expect(click(new URL(path, location.origin).href, init)).toBe(false);
    expect(fetch).not.toHaveBeenCalled();
  });
});

describe("takePendingMessage()", () => {
  const TARGET = { id: 9, channel: "software", ts: 5 };

  afterEach(() => delete global.PENDING_MESSAGE);

  test("hands over the target and resets the address", () => {
    history.replaceState(null, "", "/m/9");
    global.PENDING_MESSAGE = TARGET;
    expect(takePendingMessage()).toEqual(TARGET);
    expect(location.pathname).toBe("/");
    expect(showToast).not.toHaveBeenCalled();
  });

  test("explains a link that cannot be opened, and starts as usual", () => {
    history.replaceState(null, "", "/m/9");
    global.PENDING_MESSAGE = { error: "no access" };
    expect(takePendingMessage()).toBeNull();
    expect(showToast).toHaveBeenCalledWith("no access");
    expect(location.pathname).toBe("/");
  });

  test("leaves any other address alone", () => {
    history.replaceState(null, "", "/meet/abc");
    global.PENDING_MESSAGE = null;
    expect(takePendingMessage()).toBeNull();
    expect(location.pathname).toBe("/meet/abc");
    history.replaceState(null, "", "/");
  });
});

describe("links to a line of code", () => {
  const code = (n) =>
    `<div class="msg-code-block"><div class="msg-code-body"><span data-line="${n}"></span></div></div>`;
  function message() {
    const el = render(7);
    el.className = "msg";
    el.innerHTML = code(1) + code(3);
    const numbers = [...el.querySelectorAll("[data-line]")];
    numbers.forEach((n) => (n.scrollIntoView = jest.fn()));
    return numbers;
  }

  test("the link names the line, and the block when it is not the first", async () => {
    const writeText = jest.fn(() => Promise.resolve());
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText },
      configurable: true,
    });
    const [first, second] = message();
    await copyLineLink(first);
    await copyLineLink(second);
    expect(writeText.mock.calls.map(([t]) => t.split("/m/")[1])).toEqual([
      "7#L1",
      "7#b2L3",
    ]);
  });

  test("revealLine() marks the line and scrolls to it", () => {
    const [, second] = message();
    revealLine(7, "#b2L3");
    expect(second.scrollIntoView).toHaveBeenCalled();
    expect(document.querySelectorAll(".code-line-mark")).toHaveLength(1);
  });

  test.each(["", "#L99", "#b9L1", "#nonsense"])("%p marks nothing", (hash) => {
    message();
    revealLine(7, hash);
    expect(document.querySelector(".code-line-mark")).toBeNull();
  });
});
