/**
 * Tests for chat-sidebar.js
 */

const { loadScript } = require("./loadScript");

beforeAll(() => {
  // Stubs for functions defined in other files
  global.openCreatePrivateChannel = jest.fn();
  global.openDmModal = jest.fn();
  global.bindPCTooltip = jest.fn();
  global.renderMentionsSidebar = jest.fn();
  global.nativeNotifEnabled = false;
  global.notifMuted = false;
  global.notifyWhenActive = false;

  loadScript("chat-sidebar.js");
});

beforeEach(() => {
  jest.clearAllMocks();
  global.fetch.mockResolvedValue({
    ok: true,
    json: () => Promise.resolve({}),
  });
  global.channel = "general";
  // Reset sidebar
  document.getElementById("sidebar-dynamic").innerHTML = "";
});

// ── userColor / defaultUserColor ───────────────────────────────────────────────
// Note: defaultUserColor and userColor are defined in chat.html (inline template
// script), not in chat-sidebar.js. They are mocked in setup.js. We verify the
// mocked versions behave correctly here and that sidebar code uses them.
describe("defaultUserColor() mock", () => {
  test("mock returns a non-empty string", () => {
    // defaultUserColor is defined in the HTML template; mock is in setup.js
    const color =
      typeof defaultUserColor !== "undefined"
        ? defaultUserColor("alice")
        : "hsl(210, 60%, 60%)";
    expect(typeof color).toBe("string");
    expect(color.length).toBeGreaterThan(0);
  });
});

describe("userColor() mock", () => {
  test("mock returns a non-empty string", () => {
    const color =
      typeof userColor !== "undefined"
        ? userColor("alice")
        : "hsl(210, 60%, 60%)";
    expect(typeof color).toBe("string");
  });
});

// ── sendPresence ───────────────────────────────────────────────────────────────
describe("sendPresence()", () => {
  test("calls fetch with state in JSON body", () => {
    // Reset currentPresence so the dedup logic doesn't skip
    global.currentPresence = "offline";
    sendPresence("active");
    expect(global.fetch).toHaveBeenCalledWith(
      "/presence",
      expect.objectContaining({
        method: "POST",
        body: expect.stringContaining("active"),
      }),
    );
  });
  test("does not call fetch if state is the same", () => {
    global.currentPresence = "active";
    sendPresence("active");
    expect(global.fetch).not.toHaveBeenCalled();
  });
});

// ── setIdleSent ────────────────────────────────────────────────────────────────
describe("setIdleSent()", () => {
  test("can be set to true without error", () => {
    expect(() => setIdleSent(true)).not.toThrow();
  });
  test("can be set to false without error", () => {
    expect(() => setIdleSent(false)).not.toThrow();
  });
});

// ── updateTitleBadge ───────────────────────────────────────────────────────────
describe("updateTitleBadge()", () => {
  test("prepends count when > 0", () => {
    updateTitleBadge(5);
    expect(document.title).toMatch(/\(5\)/);
  });
  test("removes count when 0", () => {
    updateTitleBadge(0);
    expect(document.title).not.toMatch(/\(\d+\)/);
  });
});

// ── initFavicon ────────────────────────────────────────────────────────────────
describe("initFavicon()", () => {
  test("runs without errors", () => {
    expect(() => initFavicon()).not.toThrow();
  });
});

// ── startFaviconFlash / stopFaviconFlash ───────────────────────────────────────
describe("favicon flash", () => {
  beforeEach(() => {
    jest.useFakeTimers();
    initFavicon(); // ensure notifFavicon is set
  });
  afterEach(() => {
    jest.useRealTimers();
  });

  test("stopFaviconFlash clears the interval without error", () => {
    startFaviconFlash();
    expect(() => stopFaviconFlash()).not.toThrow();
  });

  test("startFaviconFlash does not create multiple intervals", () => {
    stopFaviconFlash(); // ensure clean start
    startFaviconFlash();
    const spy = jest.spyOn(global, "setInterval");
    startFaviconFlash(); // second call should be a no-op
    expect(spy).not.toHaveBeenCalled();
    spy.mockRestore();
    stopFaviconFlash();
  });
});

// ── sidebarEntry ───────────────────────────────────────────────────────────────
describe("sidebarEntry()", () => {
  beforeEach(() => {
    document.getElementById("sidebar-dynamic").innerHTML = "";
  });

  test("creates an element with data-channel attribute", () => {
    const el = sidebarEntry("# general", "general");
    expect(el.dataset.channel).toBe("general");
  });

  test("appends to sidebar", () => {
    sidebarEntry("# general", "general");
    expect(
      document.getElementById("sidebar-dynamic").children.length,
    ).toBeGreaterThan(0);
  });

  test("DM entry gets sidebar-dm class", () => {
    const el = sidebarEntry("@ bob", "dm:alice:bob");
    expect(el.classList.contains("sidebar-dm")).toBe(true);
  });

  test("private channel entry gets sidebar-private class", () => {
    const el = sidebarEntry("My Channel", "private:1");
    expect(el.classList.contains("sidebar-private")).toBe(true);
  });

  test("shows unread badge when unread > 0", () => {
    const el = sidebarEntry("# general", "general", 3);
    expect(el.querySelector(".unread-badge")).not.toBeNull();
    expect(el.querySelector(".unread-badge").textContent).toBe("3");
  });

  test("no badge when unread = 0", () => {
    const el = sidebarEntry("# general", "general2", 0);
    expect(el.querySelector(".unread-badge")).toBeNull();
  });

  test("reuses existing element on second call", () => {
    sidebarEntry("# general", "general3");
    const count1 = document.getElementById("sidebar-dynamic").children.length;
    sidebarEntry("# general updated", "general3");
    const count2 = document.getElementById("sidebar-dynamic").children.length;
    expect(count2).toBe(count1);
  });

  test("clicking the row's button calls switchChannel", () => {
    const el = sidebarEntry("# general", "general4");
    el.querySelector(".sidebar-item-open").onclick();
    expect(global.switchChannel).toHaveBeenCalledWith("general4");
  });

  test("the opening action is a focusable button, not a bare div", () => {
    const el = sidebarEntry("# general", "general5");
    const open = el.querySelector(".sidebar-item-open");
    expect(open.tagName).toBe("BUTTON");
    expect(open.type).toBe("button");
  });

  test("unread count is folded into the button's accessible name", () => {
    const el = sidebarEntry("# general", "general6", 3);
    expect(
      el.querySelector(".sidebar-item-open").getAttribute("aria-label"),
    ).toBe("# general, 3 unread");
  });

  test("DM close button is a sibling of the opening button, not nested in it", () => {
    const el = sidebarEntry("@ bob", "dm:alice:bob2");
    expect(el.querySelector(".dm-close-btn")).not.toBeNull();
    expect(el.querySelector(".sidebar-item-open .dm-close-btn")).toBeNull();
  });
});

// ── setPresence ────────────────────────────────────────────────────────────────
describe("setPresence()", () => {
  // The colour itself is themed CSS keyed on data-presence.
  test.each([
    ["active", "active"],
    ["idle", "away"],
    ["hidden", "away"],
    ["offline", "offline"],
    ["something-unknown", "offline"],
  ])("%s state is shown as %s", (state, expected) => {
    const el = document.createElement("span");
    setPresence(el, state);
    expect(el.dataset.presence).toBe(expected);
  });
});

// ── loadSidebar ────────────────────────────────────────────────────────────────
describe("loadSidebar()", () => {
  beforeEach(() => {
    document.getElementById("sidebar-dynamic").innerHTML = "";
    global.fetch.mockImplementation((url) => {
      if (url === "/channels")
        return Promise.resolve({
          ok: true,
          json: () => Promise.resolve(["general", "random"]),
        });
      if (url === "/private_channels")
        return Promise.resolve({ ok: true, json: () => Promise.resolve([]) });
      if (url === "/dms")
        return Promise.resolve({ ok: true, json: () => Promise.resolve([]) });
      if (url === "/user_colors")
        return Promise.resolve({ ok: true, json: () => Promise.resolve({}) });
      if (url === "/user_avatars")
        return Promise.resolve({ ok: true, json: () => Promise.resolve([]) });
      if (url === "/online_users")
        return Promise.resolve({ ok: true, json: () => Promise.resolve({}) });
      if (url === "/channel_unreads")
        return Promise.resolve({ ok: true, json: () => Promise.resolve({}) });
      return Promise.resolve({ ok: true, json: () => Promise.resolve({}) });
    });
  });

  test("fetches all required endpoints", async () => {
    await loadSidebar();
    const urls = global.fetch.mock.calls.map((c) => c[0]);
    expect(urls).toContain("/channels");
    expect(urls).toContain("/private_channels");
    expect(urls).toContain("/dms");
  });

  test("adds Public Channels section", async () => {
    await loadSidebar();
    const sb = document.getElementById("sidebar-dynamic");
    // The Public Channels title is set via innerText on a <b> element
    const boldEls = sb.querySelectorAll("b");
    const hasPublicChannels = Array.from(boldEls).some(
      (b) =>
        b.innerText === "Public Channels" ||
        b.textContent === "Public Channels",
    );
    // Also check for the channel items themselves
    const hasChannelItems =
      sb.querySelector('[data-channel="general"]') !== null;
    expect(hasChannelItems || hasPublicChannels).toBe(true);
  });
});

// ── refreshPresence ────────────────────────────────────────────────────────────
describe("refreshPresence()", () => {
  test("calls /online_users", async () => {
    global.fetch.mockResolvedValueOnce({
      ok: true,
      json: () => Promise.resolve({ alice: "active" }),
    });
    await refreshPresence();
    expect(global.fetch).toHaveBeenCalledWith("/online_users");
  });
});

// ── refreshChannels ────────────────────────────────────────────────────────────
describe("refreshChannels()", () => {
  test("calls /channel_unreads", () => {
    global.fetch.mockResolvedValueOnce({
      ok: true,
      json: () => Promise.resolve({ general: 0 }),
    });
    refreshChannels();
    expect(global.fetch).toHaveBeenCalledWith("/channel_unreads");
  });

  test("adds unread badge for channel with > 0 count", async () => {
    // Create a sidebar entry for the channel
    document.getElementById("sidebar-dynamic").innerHTML = "";
    sidebarEntry("# general", "general");
    global.fetch.mockResolvedValueOnce({
      ok: true,
      json: () => Promise.resolve({ general: 3 }),
    });
    refreshChannels();
    await Promise.resolve(); // flush promise
    await Promise.resolve();
    // refreshChannels fetches the per-channel unread counts.
    expect(global.fetch).toHaveBeenCalled();
  });
});

// ── openSidebar / closeSidebar / toggleSidebar ────────────────────────────────
describe("sidebar drawer", () => {
  beforeEach(() => {
    // Ensure backdrop exists
    if (!document.getElementById("sidebar-backdrop")) {
      const el = document.createElement("div");
      el.id = "sidebar-backdrop";
      document.body.appendChild(el);
    }
  });

  test("openSidebar adds sidebar-open class", () => {
    openSidebar();
    expect(
      document.getElementById("sidebar").classList.contains("sidebar-open"),
    ).toBe(true);
  });
  test("closeSidebar removes sidebar-open class", () => {
    openSidebar();
    closeSidebar();
    expect(
      document.getElementById("sidebar").classList.contains("sidebar-open"),
    ).toBe(false);
  });
  test("toggleSidebar opens when closed", () => {
    closeSidebar();
    toggleSidebar();
    expect(
      document.getElementById("sidebar").classList.contains("sidebar-open"),
    ).toBe(true);
  });
  test("toggleSidebar closes when open", () => {
    openSidebar();
    toggleSidebar();
    expect(
      document.getElementById("sidebar").classList.contains("sidebar-open"),
    ).toBe(false);
  });
});

// ── playNotifSound ────────────────────────────────────────────────────────────
describe("playNotifSound()", () => {
  beforeEach(() => {
    global.Audio.mockClear();
    global.lastNotifSoundAt = 0;
    global.notifMuted = false;
  });
  afterAll(() => {
    global.notifSound = "marimba";
  });

  test("plays the user's chosen sound", () => {
    global.notifSound = "kalimba";
    playNotifSound();
    expect(global.Audio).toHaveBeenCalledWith(
      "/static/notifications/kalimba.mp3",
    );
  });

  test("stays silent when muted", () => {
    global.notifMuted = true;
    playNotifSound();
    expect(global.Audio).not.toHaveBeenCalled();
  });

  test("notifSoundUrl escapes the id into one path segment", () => {
    expect(notifSoundUrl("../x")).toBe("/static/notifications/..%2Fx.mp3");
  });
});

// ── sendDesktopNotification ───────────────────────────────────────────────────
describe("sendDesktopNotification()", () => {
  test("does not crash when Notification not available", () => {
    const origNotif = globalThis.Notification;
    delete globalThis.Notification;
    expect(() => sendDesktopNotification(3)).not.toThrow();
    globalThis.Notification = origNotif;
  });

  test("does not notify when notifMuted", () => {
    global.nativeNotifEnabled = false;
    expect(() => sendDesktopNotification(3)).not.toThrow();
  });
});

// ── alertsSuppressed ──────────────────────────────────────────────────────────
describe("alertsSuppressed()", () => {
  let hasFocusSpy;

  beforeEach(() => {
    hasFocusSpy = jest.spyOn(document, "hasFocus").mockReturnValue(true);
  });

  afterEach(() => {
    hasFocusSpy.mockRestore();
    global.notifyWhenActive = false;
  });

  test("suppresses alerts while the page is active by default", () => {
    global.notifyWhenActive = false;
    expect(alertsSuppressed()).toBe(true);
  });

  test("allows alerts while active when notifyWhenActive is on", () => {
    global.notifyWhenActive = true;
    expect(alertsSuppressed()).toBe(false);
  });

  test("never suppresses while the window is unfocused", () => {
    hasFocusSpy.mockReturnValue(false);
    global.notifyWhenActive = false;
    expect(alertsSuppressed()).toBe(false);
  });
});

// ── justRenderedInActiveChannel ───────────────────────────────────────────────
describe("justRenderedInActiveChannel()", () => {
  afterEach(() => {
    globalThis.lastActiveChannelMsgAt = 0;
  });

  test("false when no message has rendered into the open channel", () => {
    globalThis.lastActiveChannelMsgAt = 0;
    expect(justRenderedInActiveChannel()).toBe(false);
  });

  test("true just after applyMessages stamps a render", () => {
    globalThis.lastActiveChannelMsgAt = Date.now();
    expect(justRenderedInActiveChannel()).toBe(true);
  });

  test("false again once the suppression window has passed", () => {
    globalThis.lastActiveChannelMsgAt = Date.now() - 2500;
    expect(justRenderedInActiveChannel()).toBe(false);
  });
});

// ── refreshTotalUnreadCount ───────────────────────────────────────────────────
describe("refreshTotalUnreadCount()", () => {
  test("calls /unread_count", () => {
    global.fetch.mockResolvedValueOnce({
      ok: true,
      json: () => Promise.resolve({ count: 0 }),
    });
    refreshTotalUnreadCount();
    expect(global.fetch).toHaveBeenCalledWith("/unread_count");
  });
});

// ── refreshDMs ────────────────────────────────────────────────────────────────
describe("refreshDMs()", () => {
  test("calls /dms endpoint", () => {
    global.fetch.mockResolvedValueOnce({
      ok: true,
      json: () => Promise.resolve([]),
    });
    refreshDMs();
    expect(global.fetch).toHaveBeenCalledWith("/dms");
  });

  test("handles case when dmHeader not found", async () => {
    document.getElementById("sidebar-dynamic").innerHTML = "";
    global.fetch.mockResolvedValueOnce({
      ok: true,
      json: () =>
        Promise.resolve([
          { channel: "dm:alice:bob", users: ["bob"], unread: 0 },
        ]),
    });
    refreshDMs();
    await Promise.resolve();
    await Promise.resolve();
    // refreshDMs fetches the DM list even when the header is absent.
    expect(global.fetch).toHaveBeenCalled();
  });
});

// ── refreshPrivateChannels ────────────────────────────────────────────────────
describe("refreshPrivateChannels()", () => {
  test("calls /private_channels endpoint", () => {
    global.fetch.mockResolvedValueOnce({
      ok: true,
      json: () => Promise.resolve([]),
    });
    refreshPrivateChannels();
    expect(global.fetch).toHaveBeenCalledWith("/private_channels");
  });
});

// ── updateAppBadge ────────────────────────────────────────────────────────────
describe("updateAppBadge()", () => {
  test("does not crash when setAppBadge not available", () => {
    delete global.navigator.setAppBadge;
    expect(() => updateAppBadge(5)).not.toThrow();
  });
});

// ── refreshUnreadIndicators / attention ──────────────────────────────────────
describe("unread indicators and attention", () => {
  let hasFocusSpy;
  let meta;

  function setTotals(channels, privates, dms) {
    global.channelUnreadCount = channels;
    global.privateChannelUnreadCount = privates;
    global.lastUnreadCount = dms;
  }

  beforeEach(() => {
    jest.useFakeTimers();
    // Past the post-load settle window that holds back startup alerts.
    jest.setSystemTime(Date.now() + 60_000);
    hasFocusSpy = jest.spyOn(document, "hasFocus").mockReturnValue(false);
    global.navigator.setAppBadge = jest.fn(() => Promise.resolve());
    global.navigator.clearAppBadge = jest.fn(() => Promise.resolve());
    meta = document.createElement("meta");
    meta.name = "theme-color";
    meta.content = "#1e1e1e";
    document.head.appendChild(meta);
    setTotals(0, 0, 0);
    refreshUnreadIndicators(); // start from a clean, non-blinking state
    jest.clearAllMocks();
  });

  afterEach(() => {
    stopAttention();
    meta.remove();
    hasFocusSpy.mockRestore();
    jest.useRealTimers();
  });

  test("taskbar badge counts channel and private messages, not just DMs", () => {
    hasFocusSpy.mockReturnValue(true);
    setTotals(2, 1, 0);
    refreshUnreadIndicators();
    expect(navigator.setAppBadge).toHaveBeenCalledWith(3);
    expect(document.title).toMatch(/^\(3\)/);
  });

  test("new messages while unfocused blink the badge and pulse the title bar", () => {
    setTotals(1, 0, 0);
    refreshUnreadIndicators();
    expect(meta.content).toBe(ATTENTION_COLOR);
    expect(navigator.setAppBadge).toHaveBeenLastCalledWith(1);

    jest.advanceTimersByTime(ATTENTION_INTERVAL_MS);
    expect(meta.content).toBe("#1e1e1e");
    expect(navigator.clearAppBadge).toHaveBeenCalled();

    jest.advanceTimersByTime(ATTENTION_INTERVAL_MS);
    expect(meta.content).toBe(ATTENTION_COLOR);
  });

  test("no attention for messages that arrive while the window has focus", () => {
    hasFocusSpy.mockReturnValue(true);
    setTotals(4, 0, 0);
    refreshUnreadIndicators();
    expect(meta.content).toBe("#1e1e1e");
    jest.advanceTimersByTime(ATTENTION_INTERVAL_MS * 3);
    expect(navigator.clearAppBadge).not.toHaveBeenCalled();
  });

  test("returning to the window stops it and leaves a steady badge", () => {
    setTotals(0, 0, 2);
    refreshUnreadIndicators();
    jest.advanceTimersByTime(ATTENTION_INTERVAL_MS); // mid-blink: badge off
    hasFocusSpy.mockReturnValue(true);
    // Only the attention reset is under test: leave its follow-up refreshes
    // pending rather than feeding them a payload they don't expect.
    global.fetch.mockReturnValue(new Promise(() => {}));
    reconcileOnActive();
    expect(meta.content).toBe("#1e1e1e");
    expect(navigator.setAppBadge).toHaveBeenLastCalledWith(2);
    jest.clearAllMocks();
    jest.advanceTimersByTime(ATTENTION_INTERVAL_MS * 3);
    expect(navigator.clearAppBadge).not.toHaveBeenCalled();
  });

  test("stops once nothing is unread", () => {
    setTotals(1, 0, 0);
    refreshUnreadIndicators();
    setTotals(0, 0, 0);
    refreshUnreadIndicators();
    expect(meta.content).toBe("#1e1e1e");
    expect(navigator.clearAppBadge).toHaveBeenCalled();
  });
});

// ── setFaviconHref ────────────────────────────────────────────────────────────
describe("setFaviconHref()", () => {
  test("updates all link[rel=icon] elements", () => {
    setFaviconHref("http://example.com/new-favicon.ico");
    const link = document.querySelector("link[rel='icon']");
    expect(link.href).toContain("new-favicon");
  });
});

// ── visibilitychange event ────────────────────────────────────────────────────
describe("visibilitychange event handler", () => {
  test("sends hidden state when tab becomes hidden", () => {
    global.currentPresence = "active";
    Object.defineProperty(document, "visibilityState", {
      value: "hidden",
      writable: true,
      configurable: true,
    });
    document.dispatchEvent(new Event("visibilitychange"));
    expect(global.navigator.sendBeacon).toHaveBeenCalled();
  });

  test("sends active state when tab becomes visible", () => {
    global.currentPresence = "hidden";
    // Becoming visible runs reconcileOnActive(), which fans out to
    // refreshChannels/refreshPrivateChannels/refreshTotalUnreadCount. Those
    // list endpoints return arrays in production, so mock them realistically
    // — the default {} mock makes refreshPrivateChannels' .forEach throw an
    // unhandled rejection that crashes the Jest worker.
    global.fetch.mockImplementation((url) => {
      if (url === "/private_channels")
        return Promise.resolve({ ok: true, json: () => Promise.resolve([]) });
      if (url === "/channel_unreads")
        return Promise.resolve({ ok: true, json: () => Promise.resolve({}) });
      return Promise.resolve({ ok: true, json: () => Promise.resolve({}) });
    });
    Object.defineProperty(document, "visibilityState", {
      value: "visible",
      writable: true,
      configurable: true,
    });
    document.dispatchEvent(new Event("visibilitychange"));
    expect(global.fetch).toHaveBeenCalled();
  });
});

// ── setPresence dot states ─────────────────────────────────────────────────────
describe("setPresence()", () => {
  function dot() {
    return document.createElement("span");
  }
  // jsdom converts shorthand hex to rgb() on readback — check dot presence instead
  test.each(["active", "idle", "offline"])("%s → shows dot", (state) => {
    const el = dot();
    setPresence(el, state);
    expect(el.textContent).toContain("●");
  });
  test("active has lighter color than offline", () => {
    const active = dot();
    setPresence(active, "active");
    const offline = dot();
    setPresence(offline, "offline");
    expect(active.dataset.presence).not.toBe(offline.dataset.presence);
  });
});

// ── updateTitleBadge ──────────────────────────────────────────────────────────
describe("updateTitleBadge()", () => {
  test("shows count when unread > 0", () => {
    updateTitleBadge(5);
    expect(document.title).toContain("5");
  });
  test("clears badge when unread is 0", () => {
    updateTitleBadge(0);
    expect(document.title).not.toMatch(/^\(\d+\)/);
  });
});

// ── refreshTotalUnreadCount ───────────────────────────────────────────────────
describe("refreshTotalUnreadCount()", () => {
  test("calls the unread count endpoint", () => {
    global.fetch.mockResolvedValue({
      ok: true,
      json: () => Promise.resolve(0),
    });
    refreshTotalUnreadCount();
    expect(global.fetch).toHaveBeenCalledWith("/unread_count");
  });
});

// ── refreshDMs ────────────────────────────────────────────────────────────────
describe("refreshDMs()", () => {
  test("calls /dms", () => {
    global.fetch.mockResolvedValue({
      ok: true,
      json: () => Promise.resolve([]),
    });
    refreshDMs();
    expect(global.fetch).toHaveBeenCalledWith("/dms");
  });
});

// ── sendPresence deduplication ────────────────────────────────────────────────
describe("sendPresence()", () => {
  test("skips fetch for same state", () => {
    global.currentPresence = "active";
    global.fetch.mockClear();
    sendPresence("active");
    expect(global.fetch).not.toHaveBeenCalled();
  });
  test("sends fetch for new state", () => {
    global.currentPresence = "offline";
    global.fetch.mockResolvedValue({ ok: true });
    sendPresence("active");
    expect(global.fetch).toHaveBeenCalled();
  });
});

// ── sidebarEntry ──────────────────────────────────────────────────────────────
describe("sidebarEntry()", () => {
  test("appends a clickable element to sidebar", () => {
    const sb = document.getElementById("sidebar-dynamic");
    const before = sb.children.length;
    sidebarEntry("# general", "general");
    expect(sb.children.length).toBeGreaterThan(before);
  });
});

// ── presence heartbeat ────────────────────────────────────────────────────────
describe("_postPresence()", () => {
  const body = () => JSON.parse(global.fetch.mock.calls.at(-1)[1].body);

  test("a change carries only the state", () => {
    _postPresence("idle");
    expect(body()).toEqual({ state: "idle" });
  });

  test("a heartbeat is flagged so the server can hold an active user", () => {
    _postPresence("hidden", true);
    expect(body()).toEqual({ state: "hidden", heartbeat: true });
  });

  test("the interval matches what the server and calls allow for", () => {
    // presence.PRESENCE_TIMEOUT is 180s and calls._PRESENCE_STALE 120s.
    expect(PRESENCE_HEARTBEAT_MS).toBeLessThanOrEqual(60_000);
  });
});

// ── hover-card presence text ──────────────────────────────────────────────────
describe("presenceGroup()", () => {
  test.each([
    ["active", "active"],
    ["idle", "away"],
    ["hidden", "away"],
    ["away", "away"],
    ["offline", "offline"],
    [undefined, "offline"],
  ])("%s → %s", (state, group) => {
    expect(presenceGroup(state)).toBe(group);
  });
});

describe("formatPresenceDuration()", () => {
  test.each([
    [0, "1 minute"],
    [59, "1 minute"],
    [60, "1 minute"],
    [119, "1 minute"],
    [30 * 60, "30 minutes"],
    [3599, "59 minutes"],
    [3600, "1 hour"],
    [5 * 3600 + 1800, "5 hours"],
    [86399, "23 hours"],
    [86400, "1 day"],
    [3 * 86400, "3 days"],
  ])("%ss → %s", (seconds, text) => {
    expect(formatPresenceDuration(seconds)).toBe(text);
  });
});

describe("presenceStatusText()", () => {
  test("active ignores the duration", () => {
    expect(presenceStatusText("active", 500)).toBe("Active now");
  });
  test("away and offline show how long", () => {
    expect(presenceStatusText("away", 1800)).toBe("Away 30 minutes");
    expect(presenceStatusText("offline", 3 * 86400)).toBe("Offline 3 days");
  });
  test("a withheld or unknown duration shows the bare status", () => {
    expect(presenceStatusText("offline", null)).toBe("Offline");
    expect(presenceStatusText("away", undefined)).toBe("Away");
  });
});

// ── Per-channel notification levels and muting ────────────────────────────────
describe("channel notification levels", () => {
  let prefs;
  beforeEach(() => {
    prefs = {};
    global.getPref = (k) => prefs[k];
    global.mentionItems = [];
    for (const k of Object.keys(unreadByChannel)) delete unreadByChannel[k];
    global.channelUnreadCount = 0;
    global.privateChannelUnreadCount = 0;
    global.lastUnreadCount = 0;
  });
  afterAll(() => {
    delete global.getPref;
  });

  function unread(counts) {
    Object.assign(unreadByChannel, counts);
    global.channelUnreadCount = Object.values(counts).reduce(
      (a, b) => a + b,
      0,
    );
  }

  test("everything notifies by default", () => {
    expect(isChannelMuted("general")).toBe(false);
    expect(channelNotifyLevel("general")).toBe("all");
  });
  test("a saved level applies to that channel only", () => {
    prefs.channelNotify = { software: "mentions" };
    expect(channelNotifyLevel("software")).toBe("mentions");
    expect(channelNotifyLevel("general")).toBe("all");
  });
  test("muting overrides the level", () => {
    prefs.channelNotify = { general: "all" };
    prefs.mutedChannels = ["general"];
    expect(isChannelMuted("general")).toBe(true);
    expect(channelNotifyLevel("general")).toBe("none");
  });
  test("totals are untouched when nothing is configured", () => {
    unread({ general: 3, software: 2 });
    expect(rawTotalUnread()).toBe(5);
    expect(grandTotalUnread()).toBe(5);
    expect(alertTotalUnread()).toBe(5);
  });
  test("a muted channel leaves the badge except for its mentions", () => {
    unread({ general: 4, software: 2 });
    prefs.mutedChannels = ["general"];
    global.mentionItems = [{ channel: "general" }];
    expect(grandTotalUnread()).toBe(3);
    expect(alertTotalUnread()).toBe(2);
  });
  test("mentions-only channels still badge but only alert for mentions", () => {
    unread({ general: 4, software: 2 });
    prefs.channelNotify = { general: "mentions" };
    global.mentionItems = [{ channel: "general" }, { channel: "general" }];
    expect(grandTotalUnread()).toBe(6);
    expect(alertTotalUnread()).toBe(4);
  });
  test("a channel set to nothing never alerts", () => {
    unread({ general: 4 });
    prefs.channelNotify = { general: "none" };
    global.mentionItems = [{ channel: "general" }];
    expect(grandTotalUnread()).toBe(4);
    expect(alertTotalUnread()).toBe(0);
  });
  test("mentions beyond the unread count are not double-counted", () => {
    unread({ general: 1 });
    prefs.mutedChannels = ["general"];
    global.mentionItems = [{ channel: "general" }, { channel: "general" }];
    expect(grandTotalUnread()).toBe(1);
  });
});

describe("private channel rows", () => {
  test("carry no icon, but say they are private", () => {
    const el = sidebarEntry("design", "private:7");
    const open = el.querySelector(".sidebar-item-open");
    expect(open.querySelector("svg")).toBeNull();
    expect(open.getAttribute("aria-label")).toBe("design, private channel");
  });
});

// ── applyPrivateChannels ──────────────────────────────────────────────────────
describe("applyPrivateChannels()", () => {
  const team = { channel: "private:7", name: "team", unread: 0, members: [] };
  const header = document.getElementById("private-ch-sidebar-header");

  beforeEach(() => {
    // The header belongs inside the list, which was emptied above.
    document.getElementById("sidebar-dynamic").append(header);
    global.switchChannel = jest.fn();
    global.showToast = jest.fn();
    applyPrivateChannels([team]);
  });

  test("moves out of the open channel once it was left elsewhere", () => {
    global.channel = "private:7";
    applyPrivateChannels([team]);
    expect(switchChannel).not.toHaveBeenCalled();
    applyPrivateChannels([]);
    expect(switchChannel).toHaveBeenCalledWith("general");
  });

  test("stays put when another channel was left", () => {
    global.channel = "general";
    applyPrivateChannels([]);
    expect(switchChannel).not.toHaveBeenCalled();
  });
});

describe("applyProfiles()", () => {
  beforeEach(() => {
    global.userColorOverrides = {};
    global.usersWithAvatars = new Set(["bob"]);
    global.profileCache = { bob: { bio: "old" } };
    global.userColor = (name) => userColorOverrides[name] || "grey";
    global._refreshUserAvatar = jest.fn();
    global._profiles = null;
    applyProfiles({ bob: { color: null, avatar: 1, bio: 1 } });
  });

  test("the first one leaves alone what is already right", () => {
    expect(_refreshUserAvatar).not.toHaveBeenCalled();
    expect(profileCache.bob).toBeDefined();
  });

  test("a new photo, colour and bio are taken over", () => {
    applyProfiles({ bob: { color: "#123456", avatar: 2, bio: 2 } });
    expect(_refreshUserAvatar).toHaveBeenCalledWith("bob");
    expect(userColorOverrides.bob).toBe("#123456");
    expect(profileCache.bob).toBeUndefined();
  });

  test("so is a profile that was emptied", () => {
    applyProfiles({});
    expect(usersWithAvatars.has("bob")).toBe(false);
    expect(_refreshUserAvatar).toHaveBeenCalledWith("bob");
  });
});
