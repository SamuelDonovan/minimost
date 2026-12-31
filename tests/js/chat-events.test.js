/**
 * Tests for chat-events.js (the Server-Sent Events client).
 */

const { loadScript } = require("./loadScript");

// Minimal EventSource stand-in: records the URL, captures handlers registered
// with addEventListener, and lets a test synthesise incoming events.
class FakeEventSource {
  constructor(url) {
    this.url = url;
    this.readyState = 0; // CONNECTING
    this.handlers = {};
    this.closed = false;
    FakeEventSource.instances.push(this);
  }
  addEventListener(name, fn) {
    this.handlers[name] = fn;
  }
  close() {
    this.readyState = FakeEventSource.CLOSED;
    this.closed = true;
  }
  emit(name, data) {
    if (this.handlers[name]) this.handlers[name]({ data });
  }
}
FakeEventSource.CLOSED = 2;
FakeEventSource.instances = [];

const APPLY_FNS = [
  "applyMessages",
  "applyTyping",
  "applyReadReceipts",
  "applyPins",
  "applyScreenShares",
  "applyOnlineUsers",
  "applyDMs",
  "applyChannelUnreads",
  "applyPrivateChannels",
  "applyMentions",
  "applyBookmarks",
  "applyReminders",
  "applyScheduled",
  "applyRooms",
  "applyUnreadCount",
  "applyIncomingCalls",
];

beforeAll(() => {
  global.EventSource = FakeEventSource;
  loadScript("chat-events.js");
});

beforeEach(() => {
  FakeEventSource.instances = [];
  APPLY_FNS.forEach((name) => {
    global[name] = jest.fn();
  });
  global.channel = "general";
  global.lastTs = 0;
});

function lastStream() {
  return FakeEventSource.instances[FakeEventSource.instances.length - 1];
}

describe("connectEvents()", () => {
  test("opens /events scoped to the current channel and cursor", () => {
    global.channel = "general";
    global.lastTs = 42;
    connectEvents();
    expect(lastStream().url).toBe("/events?channel=general&after=42");
  });

  test("closes a previous stream when reconnecting", () => {
    connectEvents();
    const first = lastStream();
    connectEvents();
    expect(first.closed).toBe(true);
    expect(lastStream()).not.toBe(first);
  });

  test("routes a messages event to applyMessages with the stream's channel", () => {
    global.channel = "general";
    connectEvents();
    lastStream().emit("messages", JSON.stringify([{ id: 1 }]));
    expect(applyMessages).toHaveBeenCalledWith([{ id: 1 }], "general");
  });

  test("routes a pins event with the stream's channel", () => {
    global.channel = "general";
    connectEvents();
    lastStream().emit("pins", JSON.stringify([{ id: 7 }]));
    expect(applyPins).toHaveBeenCalledWith([{ id: 7 }], "general");
  });

  test("routes a bookmarks event, which is not channel-scoped", () => {
    connectEvents();
    lastStream().emit("bookmarks", JSON.stringify([{ id: 9 }]));
    expect(applyBookmarks).toHaveBeenCalledWith([{ id: 9 }]);
  });

  test("routes a scheduled event", () => {
    connectEvents();
    lastStream().emit("scheduled", JSON.stringify([{ id: 9 }]));
    expect(applyScheduled).toHaveBeenCalledWith([{ id: 9 }]);
  });

  test("routes a reminders event, which is not channel-scoped", () => {
    connectEvents();
    lastStream().emit("reminders", JSON.stringify([{ id: 4 }]));
    expect(applyReminders).toHaveBeenCalledWith([{ id: 4 }]);
  });

  test("routes a global event to its render function", () => {
    connectEvents();
    lastStream().emit("online_users", JSON.stringify({ alice: "active" }));
    expect(applyOnlineUsers).toHaveBeenCalledWith({ alice: "active" });
  });

  describe("session_ended", () => {
    let realLocation;

    beforeEach(() => {
      jest.useFakeTimers();
      realLocation = globalThis.location;
      delete globalThis.location;
      globalThis.location = { href: "" };
      // The shared fetch mock from setup.js keeps calls from earlier tests.
      global.fetch.mockClear();
    });

    afterEach(() => {
      jest.useRealTimers();
      globalThis.location = realLocation;
    });

    // Emit session_ended and let the recheck delay and the probe run out.
    async function endSession() {
      connectEvents();
      const es = lastStream();
      es.emit("session_ended", "{}");
      expect(es.closed).toBe(true);
      await jest.advanceTimersByTimeAsync(1000);
      return es;
    }

    test("goes to the login page when this browser is signed out too", async () => {
      global.fetch.mockResolvedValue({ ok: true, redirected: true });
      const count = FakeEventSource.instances.length;
      await endSession();
      expect(global.fetch).toHaveBeenCalledWith("/unread_count");
      expect(globalThis.location.href).toBe("/login?logged_out=revoked");
      expect(FakeEventSource.instances).toHaveLength(count + 1);
    });

    test("reconnects when this browser is still signed in", async () => {
      // A password change in another tab here re-issued the cookie.
      global.fetch.mockResolvedValue({ ok: true, redirected: false });
      const es = await endSession();
      expect(globalThis.location.href).toBe("");
      expect(lastStream()).not.toBe(es);
      expect(lastStream().closed).toBe(false);
    });

    test("waits before checking, so a re-issued cookie can land", () => {
      global.fetch.mockResolvedValue({ ok: true, redirected: false });
      connectEvents();
      lastStream().emit("session_ended", "{}");
      expect(global.fetch).not.toHaveBeenCalled();
    });

    test("reconnects rather than leaving when the server is unreachable", async () => {
      global.fetch.mockRejectedValue(new Error("offline"));
      const es = await endSession();
      expect(globalThis.location.href).toBe("");
      expect(lastStream()).not.toBe(es);
    });
  });

  test("swallows a malformed frame instead of throwing", () => {
    connectEvents();
    expect(() => lastStream().emit("dms", "not-json")).not.toThrow();
    expect(applyDMs).not.toHaveBeenCalled();
  });
});

describe("closeEvents()", () => {
  test("closes the active stream", () => {
    connectEvents();
    const es = lastStream();
    closeEvents();
    expect(es.closed).toBe(true);
  });
});
