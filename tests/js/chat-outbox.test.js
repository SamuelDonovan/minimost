/**
 * Tests for chat-drafts.js and chat-outbox.js
 * Load order: drafts → scheduled (row helpers, stubbed here) → outbox
 */

const { loadScript } = require("./loadScript");

const DRAFTS = "minimost:drafts:alice";
const OUTBOX = "minimost:outbox:alice";
const stored = (key) => JSON.parse(localStorage.getItem(key));
const rows = () => [...document.querySelectorAll(".outbox-msg")];
const flushed = () => new Promise((resolve) => setTimeout(resolve, 0));

const message = (id, extra = {}) => ({
  id,
  channel: "general",
  text: `text ${id}`,
  replyId: null,
  files: [],
  ...extra,
});

beforeAll(() => {
  globalThis.CURRENT_USER = "alice";
  globalThis.channel = "general";
  globalThis.channelDrafts = new Map();
  globalThis.saveDraft = jest.fn();
  globalThis.updateSendState = jest.fn();
  globalThis.fetchMessages = jest.fn();
  globalThis.formatText = (t) => t;
  globalThis.chatFollowsBottom = false;
  globalThis.msgBox = document.createElement("textarea");
  globalThis._scheduledAction = (label, onclick) => {
    const btn = document.createElement("button");
    btn.textContent = label;
    btn.onclick = onclick;
    return btn;
  };
  localStorage.setItem(
    DRAFTS,
    JSON.stringify({ general: { text: "from before", replyId: 4 } }),
  );
  localStorage.setItem(
    OUTBOX,
    JSON.stringify([message("old", { queuedAt: 0, error: null })]),
  );
  loadScript("chat-drafts.js");
  loadScript("chat-outbox.js");
});

afterAll(() => clearTimeout(_outboxTimer));

describe("drafts", () => {
  test("are restored on load, without attachments", () => {
    expect(channelDrafts.get("general")).toEqual({
      text: "from before",
      files: [],
      replyId: 4,
    });
  });

  test("storing one leaves the others alone", () => {
    channelDrafts.set("random", { text: "hi", files: [], replyId: null });
    storeDraft("random");
    expect(Object.keys(stored(DRAFTS))).toEqual(["general", "random"]);
    channelDrafts.delete("random");
    storeDraft("random");
    expect(Object.keys(stored(DRAFTS))).toEqual(["general"]);
  });

  test("corrupt storage is ignored", () => {
    localStorage.setItem("bad", "{");
    expect(readStored("bad", "fallback")).toBe("fallback");
  });
});

describe("outbox", () => {
  test("a stale message from before a reload waits for the user", () => {
    expect(outbox).toHaveLength(1);
    expect(outbox[0].error).toBeTruthy();
    expect(outboxHolds("general")).toBe(false);
    discardUnsent("old");
    expect(msgBox.value).toBe("text old"); // handed back
  });

  test("keeps a message through lost connections, then sends in order", async () => {
    globalThis.fetch = jest.fn().mockRejectedValue(new TypeError("offline"));
    queueUnsent(message("one"));
    queueUnsent(message("two"));
    expect(rows()).toHaveLength(2);
    expect(stored(OUTBOX).map((m) => m.id)).toEqual(["one", "two"]);

    await flushOutbox();
    expect(fetch).toHaveBeenCalledTimes(1); // "two" does not overtake "one"
    expect(outboxHolds("general")).toBe(true);

    globalThis.fetch = jest.fn().mockResolvedValue({ ok: true, status: 200 });
    await flushOutbox();
    const ids = fetch.mock.calls.map(([, o]) => o.body.get("client_id"));
    expect(ids).toEqual(["one", "two"]);
    expect(rows()).toHaveLength(0);
    expect(stored(OUTBOX)).toEqual([]);
  });

  test("shows why the server refused, and stops retrying", async () => {
    globalThis.fetch = jest.fn().mockResolvedValue({
      ok: false,
      status: 403,
      text: () => Promise.resolve("forbidden"),
    });
    queueUnsent(message("refused"));
    await flushOutbox();
    expect(rows()[0].textContent).toContain("Not sent: forbidden");
    await flushOutbox();
    expect(fetch).toHaveBeenCalledTimes(1);
    discardUnsent("refused");
  });

  test.each([{ status: 503 }, { status: 200, ok: true, redirected: true }])(
    "keeps the message on %p",
    async (response) => {
      globalThis.fetch = jest.fn().mockResolvedValue(response);
      queueUnsent(message("later"));
      await flushOutbox();
      expect(outboxHolds("general")).toBe(true);
      discardUnsent("later");
    },
  );

  test("does not store a message with attachments, which cannot be", async () => {
    queueUnsent(message("file", { files: [new File(["x"], "x.txt")] }));
    expect(stored(OUTBOX)).toEqual([]);
    expect(rows()[0].textContent).toContain("x.txt");
    discardUnsent("file");
    await flushed();
  });

  test("signing out clears everything stored", () => {
    forgetDrafts();
    expect(localStorage.getItem(DRAFTS)).toBeNull();
    expect(localStorage.getItem(OUTBOX)).toBeNull();
  });
});

describe("with a second tab open", () => {
  const elsewhere = (list) => {
    localStorage.setItem(OUTBOX, JSON.stringify(list));
    dispatchEvent(new StorageEvent("storage", { key: OUTBOX }));
  };
  const waiting = (id, queuedAt) =>
    message(id, { queuedAt, error: null, files: undefined });

  beforeEach(() => {
    globalThis.fetch = jest.fn(() => Promise.reject(new Error("offline")));
    globalThis.outbox = [];
    localStorage.removeItem(OUTBOX);
  });

  test("its messages are kept when this one stores its own", () => {
    localStorage.setItem(OUTBOX, JSON.stringify([waiting("theirs", 1)]));
    queueUnsent(message("mine"));
    expect(stored(OUTBOX).map((m) => m.id)).toEqual(["theirs", "mine"]);
  });

  test("what it cancels is not sent from here", () => {
    queueUnsent(message("mine"));
    elsewhere([]);
    expect(outbox).toEqual([]);
  });

  test("messages with attachments stay, as they are only known here", () => {
    queueUnsent(message("file", { files: [new File(["x"], "a.txt")] }));
    elsewhere([waiting("theirs", 1)]);
    expect(outbox.map((m) => m.id)).toEqual(["theirs", "file"]);
  });

  test("its draft is taken over, and so is its clearing one", () => {
    channelDrafts.set("random", { text: "old", files: [], replyId: null });
    writeStored(DRAFTS, { random: { text: "newer", replyId: 2 } });
    syncStoredDraft("random");
    expect(channelDrafts.get("random")).toEqual({
      text: "newer",
      files: [],
      replyId: 2,
    });
    writeStored(DRAFTS, {});
    syncStoredDraft("random");
    expect(channelDrafts.has("random")).toBe(false);
  });
});

test("a file that changed since is an error, not a lost connection", async () => {
  outbox = [];
  global.fetch = jest.fn(() => Promise.reject(new TypeError("failed")));
  const unreadable = {
    name: "a.log",
    slice: () => ({ arrayBuffer: () => Promise.reject(new Error("gone")) }),
  };
  queueUnsent(message("changed", { files: [unreadable] }));
  await flushOutbox();
  expect(outbox[0].error).toMatch(/Attach it again/);
});
