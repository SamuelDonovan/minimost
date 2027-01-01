/**
 * Tests for how tabs share live-update connections (chat-events.js).
 */

const { loadScript } = require("./loadScript");

// The Web Locks of the whole browser: name -> held.
const held = new Set();
const opened = [];
let posted = [];
let onMessage;
let view = "visible";

class FakeEventSource {
  constructor() {
    this.close = jest.fn();
    opened.push(this);
  }
  addEventListener() {}
}

const othersHold = (...places) =>
  places.forEach((i) => held.add(`minimost-stream-${i}`));
const look = (state) => {
  view = state;
  document.dispatchEvent(new Event("visibilitychange"));
};
const settle = (ms = 0) => jest.advanceTimersByTimeAsync(ms);

beforeAll(() => {
  jest.useFakeTimers();
  Object.defineProperty(document, "visibilityState", { get: () => view });
  Object.defineProperty(navigator, "locks", {
    configurable: true,
    value: {
      request: async (name, _options, callback) => {
        if (held.has(name)) return callback(null);
        held.add(name);
        await callback({ name });
        held.delete(name);
      },
    },
  });
  global.BroadcastChannel = class {
    addEventListener(_type, handler) {
      onMessage = handler;
    }
    postMessage(data) {
      posted.push(data);
    }
  };
  global.EventSource = FakeEventSource;
  global.activeCallId = null;
  for (const name of [
    "fetchMessages",
    "refreshChannels",
    "refreshPrivateChannels",
    "refreshDMs",
    "refreshTotalUnreadCount",
  ])
    global[name] = jest.fn();
  loadScript("chat-events.js");
});

afterAll(() => {
  delete navigator.locks;
  delete global.BroadcastChannel;
  jest.useRealTimers();
});

// The steps build on each other, as the life of one tab.
test("waits while every place is taken, and asks for news meanwhile", async () => {
  othersHold(0, 1, 2, 3);
  connectEvents();
  await settle(2000);
  expect(opened).toHaveLength(0);
  expect(posted.map((m) => m.wanted)).toEqual([0, 1, 2, 3]);
  expect(fetchMessages).toHaveBeenCalled();
});

test("connects once a place is free", async () => {
  held.delete("minimost-stream-2");
  await settle(6000);
  expect(opened).toHaveLength(1);
  expect(held.has("minimost-stream-2")).toBe(true);
});

test("keeps its place while in view or on a call", async () => {
  onMessage({ data: { wanted: 2 } });
  look("hidden");
  onMessage({ data: { wanted: 1 } });
  global.activeCallId = "c1";
  onMessage({ data: { wanted: 2 } });
  global.activeCallId = null;
  await settle();
  expect(opened[0].close).not.toHaveBeenCalled();
});

test("gives it up from the background, and returns when looked at", async () => {
  onMessage({ data: { wanted: 2 } });
  await settle();
  expect(opened[0].close).toHaveBeenCalled();
  expect(held.has("minimost-stream-2")).toBe(false);

  othersHold(2);
  posted = [];
  await settle(6000);
  // Nobody is looking at it, so it does not ask others for theirs.
  expect(posted).toEqual([]);

  held.delete("minimost-stream-0");
  look("visible");
  await settle(100);
  expect(opened).toHaveLength(2);
});
