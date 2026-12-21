/**
 * Tests for chat-bookmarks.js
 *
 * chat-bookmarks.js reuses the row and caption helpers from chat-pins.js, so
 * that file is loaded first, with the topbar markup and globals both expect.
 */

const { loadScript } = require("./loadScript");

function addMessage(id) {
  const el = document.createElement("div");
  el.className = "msg";
  el.id = `msg-${id}`;
  el.innerHTML =
    '<div class="msg-content-col">' +
    '<div class="msg-header"><span class="msg-actions">' +
    '<button class="pin-btn" aria-pressed="false"></button>' +
    '<button class="bookmark-btn" aria-pressed="false"></button>' +
    "</span></div>" +
    '<div class="msg-body">text</div>' +
    "</div>";
  document.getElementById("chat").appendChild(el);
  return el;
}

function bookmark(id, overrides = {}) {
  return {
    id,
    channel: "general",
    sender: "bob",
    content: `message ${id}`,
    filename: null,
    ts: 1000 + id,
    bookmarked_ts: 2000 + id,
    ...overrides,
  };
}

const wrap = () => document.getElementById("topbar-bookmarks");
const isOpen = (id) => document.getElementById(id).classList.contains("open");

beforeAll(() => {
  document.body.innerHTML = `
    <div id="topbar-pins">
      <button id="pins-btn" style="display:none" aria-expanded="false">
        <span id="pins-count"></span>
      </button>
      <div id="pins-panel"><div id="pins-list"></div></div>
    </div>
    <div id="topbar-bookmarks">
      <button id="bookmarks-btn" aria-expanded="false">
        <span id="bookmarks-count"></span>
      </button>
      <div id="bookmarks-panel"><div id="bookmarks-list"></div></div>
    </div>
    <div id="chat"></div>`;

  global.channel = "general";
  global.escapeHtml = (t) =>
    String(t)
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;");
  global.messagePreviewText = (c, n) => String(c).slice(0, n);
  global.showToast = jest.fn();
  global.revealMessage = jest.fn();
  global._searchChannelLabel = (ch) => (ch === "dm:alice:bob" ? "bob" : ch);

  loadScript("chat-pins.js");
  loadScript("chat-bookmarks.js");
});

beforeEach(() => {
  jest.clearAllMocks();
  document.getElementById("chat").innerHTML = "";
  applyBookmarks([]);
  closeBookmarksPanel();
  closePinsPanel();
});

// ── applyBookmarks ────────────────────────────────────────────────────────────

describe("applyBookmarks()", () => {
  test("is hidden until something is bookmarked", () => {
    const btn = document.getElementById("bookmarks-btn");
    expect(btn.style.display).toBe("none");
    expect(document.getElementById("bookmarks-count").textContent).toBe("");
  });

  test("shows the button once something is bookmarked, and hides it again", () => {
    const btn = document.getElementById("bookmarks-btn");
    applyBookmarks([bookmark(1)]);
    expect(btn.style.display).toBe("");
    applyBookmarks([]);
    expect(btn.style.display).toBe("none");
  });

  test("closes the panel when the last bookmark goes away", () => {
    applyBookmarks([bookmark(1)]);
    toggleBookmarksPanel();
    expect(isOpen("topbar-bookmarks")).toBe(true);
    applyBookmarks([]);
    expect(isOpen("topbar-bookmarks")).toBe(false);
  });

  test("counts bookmarks and keeps the privacy note in the label", () => {
    applyBookmarks([bookmark(1), bookmark(2)]);
    const btn = document.getElementById("bookmarks-btn");
    expect(document.getElementById("bookmarks-count").textContent).toBe("2");
    expect(btn.title).toBe("2 bookmarks — only you can see these");
    expect(btn.getAttribute("aria-label")).toBe(btn.title);
  });

  test("singular label for one bookmark", () => {
    applyBookmarks([bookmark(1)]);
    expect(document.getElementById("bookmarks-btn").title).toBe(
      "1 bookmark — only you can see these",
    );
  });

  test("is not channel-scoped: switching channel keeps the list", () => {
    applyBookmarks([bookmark(1, { channel: "software" })]);
    global.channel = "random";
    expect(document.getElementById("bookmarks-count").textContent).toBe("1");
    global.channel = "general";
  });

  test("tolerates a non-array payload", () => {
    expect(() => applyBookmarks(null)).not.toThrow();
    expect(document.getElementById("bookmarks-count").textContent).toBe("");
  });
});

// ── paintBookmarkMarkers ──────────────────────────────────────────────────────

describe("paintBookmarkMarkers()", () => {
  test("marks a bookmarked message as private", () => {
    const el = addMessage(1);
    applyBookmarks([bookmark(1)]);

    expect(el.classList.contains("bookmarked")).toBe(true);
    expect(el.querySelector(".bookmark-marker").textContent).toBe(
      "Bookmarked · only you can see this",
    );
    const btn = el.querySelector(".bookmark-btn");
    expect(btn.classList.contains("active")).toBe(true);
    expect(btn.getAttribute("aria-pressed")).toBe("true");
    expect(btn.title).toBe("Remove bookmark");
  });

  test("an unbookmarked message offers a private bookmark", () => {
    const el = addMessage(1);
    applyBookmarks([bookmark(2)]);

    expect(el.querySelector(".bookmark-marker")).toBeNull();
    expect(el.querySelector(".bookmark-btn").title).toBe(
      "Bookmark (private, only you can see it)",
    );
  });

  test("removes the caption when the bookmark goes away", () => {
    const el = addMessage(1);
    applyBookmarks([bookmark(1)]);
    applyBookmarks([]);

    expect(el.classList.contains("bookmarked")).toBe(false);
    expect(el.querySelector(".bookmark-marker")).toBeNull();
  });

  test("coexists with a pin caption on the same message", () => {
    const el = addMessage(1);
    applyPins([
      {
        ...bookmark(1),
        pinned_by: "carol",
        pinned_ts: 3000,
      },
    ]);
    applyBookmarks([bookmark(1)]);

    expect(el.querySelector(".pin-marker")).not.toBeNull();
    expect(el.querySelector(".bookmark-marker")).not.toBeNull();
    // Clearing one leaves the other.
    applyBookmarks([]);
    expect(el.querySelector(".pin-marker")).not.toBeNull();
    applyPins([]);
  });

  test("paints only the nodes it is handed, skipping non-messages", () => {
    const painted = addMessage(1);
    const untouched = addMessage(2);
    applyBookmarks([bookmark(1), bookmark(2)]);
    untouched.classList.remove("bookmarked");

    const divider = document.createElement("div");
    divider.className = "date-divider";
    paintBookmarkMarkers([divider, painted]);

    expect(painted.classList.contains("bookmarked")).toBe(true);
    expect(untouched.classList.contains("bookmarked")).toBe(false);
  });
});

// ── Panel ─────────────────────────────────────────────────────────────────────

describe("bookmarks panel", () => {
  test("explains bookmarks when the list is empty", () => {
    toggleBookmarksPanel();
    expect(isOpen("topbar-bookmarks")).toBe(true);
    expect(document.getElementById("bookmarks-list").textContent).toMatch(
      /only you will see it/,
    );
  });

  test("lists each bookmark with its sender and channel", () => {
    applyBookmarks([
      bookmark(1, { channel: "dm:alice:bob", content: "see <this>" }),
    ]);
    toggleBookmarksPanel();

    const row = document.querySelector(".bookmark-item");
    expect(row.querySelector(".pin-item-meta").textContent).toMatch(
      /^bob in bob · saved /,
    );
    // Escaped, not parsed.
    expect(row.querySelector(".pin-item-text").innerHTML).toBe(
      "see &lt;this&gt;",
    );
  });

  test("clicking a row jumps to the message and closes the panel", () => {
    applyBookmarks([bookmark(5, { channel: "software" })]);
    toggleBookmarksPanel();

    document.querySelector(".bookmark-item").click();

    expect(revealMessage).toHaveBeenCalledWith("software", 5, 1005);
    expect(isOpen("topbar-bookmarks")).toBe(false);
  });

  test("the row's × removes the bookmark without jumping", async () => {
    applyBookmarks([bookmark(1)]);
    toggleBookmarksPanel();
    global.fetch.mockResolvedValue({
      ok: true,
      status: 200,
      json: () => Promise.resolve([]),
    });

    document.querySelector(".bookmark-item .pin-item-unpin").click();
    await Promise.resolve();

    expect(fetch).toHaveBeenCalledWith("/bookmark/1", { method: "POST" });
    expect(revealMessage).not.toHaveBeenCalled();
  });

  test("opening it closes the pins panel, and vice versa", () => {
    applyPins([{ ...bookmark(1), pinned_by: "a", pinned_ts: 1 }]);
    openPinsPanel();
    toggleBookmarksPanel();
    expect(isOpen("topbar-pins")).toBe(false);
    expect(isOpen("topbar-bookmarks")).toBe(true);

    openPinsPanel();
    expect(isOpen("topbar-bookmarks")).toBe(false);
    closePinsPanel();
    applyPins([]);
  });

  test("Escape and an outside click close it", () => {
    toggleBookmarksPanel();
    document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
    expect(isOpen("topbar-bookmarks")).toBe(false);

    toggleBookmarksPanel();
    document.getElementById("chat").click();
    expect(isOpen("topbar-bookmarks")).toBe(false);
  });

  test("an open panel re-renders when the list changes", () => {
    toggleBookmarksPanel();
    applyBookmarks([bookmark(1), bookmark(2)]);
    expect(document.querySelectorAll(".bookmark-item")).toHaveLength(2);
    expect(wrap().classList.contains("open")).toBe(true);
  });
});

// ── Server round trips ────────────────────────────────────────────────────────

describe("toggleBookmark()", () => {
  test("posts, repaints and confirms the bookmark is private", async () => {
    global.fetch.mockResolvedValue({
      ok: true,
      status: 200,
      json: () => Promise.resolve([bookmark(1)]),
    });
    const el = addMessage(1);

    await toggleBookmark(1);

    expect(fetch).toHaveBeenCalledWith("/bookmark/1", { method: "POST" });
    expect(el.classList.contains("bookmarked")).toBe(true);
    expect(showToast).toHaveBeenCalledWith(
      "Bookmarked — only you can see this",
      "success",
    );
  });

  test("reports a removal when the message was already bookmarked", async () => {
    applyBookmarks([bookmark(1)]);
    global.fetch.mockResolvedValue({
      ok: true,
      status: 200,
      json: () => Promise.resolve([]),
    });

    await toggleBookmark(1);

    expect(showToast).toHaveBeenCalledWith("Bookmark removed", "success");
  });

  test("explains the cap", async () => {
    global.fetch.mockResolvedValue({ ok: false, status: 409 });
    await toggleBookmark(1);
    expect(showToast).toHaveBeenCalledWith(
      "You've reached the bookmark limit — remove one first",
    );
  });

  test("reports other failures", async () => {
    global.fetch.mockResolvedValue({ ok: false, status: 404 });
    await toggleBookmark(1);
    expect(showToast).toHaveBeenCalledWith("Could not bookmark that message");

    global.fetch.mockRejectedValue(new Error("offline"));
    await toggleBookmark(1);
    expect(showToast).toHaveBeenCalledTimes(2);
  });
});

describe("refreshBookmarks()", () => {
  test("loads the list", async () => {
    global.fetch.mockResolvedValue({
      ok: true,
      json: () => Promise.resolve([bookmark(1)]),
    });
    await refreshBookmarks();
    expect(fetch).toHaveBeenCalledWith("/bookmarks");
    expect(document.getElementById("bookmarks-count").textContent).toBe("1");
  });

  test("keeps the current list on a failed load", async () => {
    applyBookmarks([bookmark(1)]);
    global.fetch.mockResolvedValue({ ok: false });
    await refreshBookmarks();
    global.fetch.mockRejectedValue(new Error("offline"));
    await refreshBookmarks();
    expect(document.getElementById("bookmarks-count").textContent).toBe("1");
  });
});
