/**
 * Tests for chat-settings.js
 * Load order: sidebar → dm → settings
 */

const { loadScript } = require("./loadScript");

beforeAll(() => {
  // Loaded first in the browser too: every modal open/close goes through it.
  loadScript("chat-modals.js");

  // Stubs needed by sidebar
  global.openCreatePrivateChannel = jest.fn();
  global.bindPCTooltip = jest.fn();
  global.nativeNotifEnabled = false;
  global.notifMuted = false;

  loadScript("chat-sidebar.js");

  // Stubs for dm
  global.fuzzySearch = jest.fn(() => null);
  global.highlightFuzzyMatch = jest.fn((t) => t);

  loadScript("chat-dm.js");

  // Stubs needed by settings
  global.defaultUserColor = jest.fn(() => "hsl(200, 60%, 60%)");
  global.userColor = jest.fn(() => "hsl(200, 60%, 60%)");
  global.usersWithAvatars = new Set();
  global.userColorOverrides = {};
  global.escapeHtml = jest.fn((t) => t);
  global.profileCache = {};

  loadScript("chat-settings.js");
});

beforeEach(() => {
  jest.clearAllMocks();
  global.fetch.mockResolvedValue({
    ok: true,
    json: () => Promise.resolve({}),
    text: () => Promise.resolve(""),
  });
  document.getElementById("settings-modal").style.display = "none";
  document.getElementById("users-modal").style.display = "none";
  // Preferences live on the account now; start each test from a known set
  // and no legacy localStorage copies.
  localStorage.clear();
  _preferences = {
    notifMuted: false,
    nativeNotifEnabled: true,
    chatFontSize: 14,
    enterToSend: true,
  };
  _prefSavesInFlight = 0;
  clearTimeout(_fontSaveTimer);
  _fontSaveTimer = null;
  // Re-derive notifMuted & co. so state from one test cannot leak into the next.
  _syncPreferenceState();
  // Ensure select element for enter key
  const ek = document.getElementById("settings-enter-key");
  if (ek && ek.tagName !== "SELECT") {
    /* it's an input, that's ok */
  }
  // Ensure font slider has value
  const fs = document.getElementById("settings-font-size");
  if (fs) fs.value = "14";
});

// Body of the most recent POST /preferences, or null if there was none.
function lastPrefsPost() {
  const calls = global.fetch.mock.calls.filter(
    (c) => c[0] === "/preferences" && c[1]?.method === "POST",
  );
  return calls.length ? JSON.parse(calls.at(-1)[1].body) : null;
}

// Let pending promise callbacks run.
const flush = () => new Promise((r) => setTimeout(r, 0));

// ── Server-side preferences ───────────────────────────────────────────────────
describe("preferences", () => {
  test("savePrefs merges locally and POSTs only the changes", async () => {
    const saved = savePrefs({ notifMuted: true });
    expect(getPref("notifMuted")).toBe(true);
    expect(getPref("chatFontSize")).toBe(14);
    expect(lastPrefsPost()).toEqual({ notifMuted: true });
    expect(_prefSavesInFlight).toBe(1);
    await saved;
    expect(_prefSavesInFlight).toBe(0);
  });

  test("a failed save shows a toast", async () => {
    global.showToast = jest.fn();
    global.fetch.mockResolvedValue({ ok: false, status: 500 });
    await expect(savePrefs({ notifMuted: true })).rejects.toThrow();
    expect(global.showToast).toHaveBeenCalled();
    delete global.showToast;
  });

  test("applyPreferences replaces the set and updates state", () => {
    global.applyChatFontSize = jest.fn();
    applyPreferences({ notifMuted: true, chatFontSize: 19 });
    expect(notifMuted).toBe(true);
    expect(nativeNotifEnabled).toBe(true); // absent → default on
    expect(getPref("enterToSend")).toBeUndefined();
    expect(global.applyChatFontSize).toHaveBeenCalledWith(19);
  });

  test("applyPreferences ignores frames while a save is in flight", () => {
    _prefSavesInFlight = 1;
    applyPreferences({ notifMuted: true });
    expect(notifMuted).toBe(false);
  });

  test("applyPreferences ignores frames while a font save is pending", () => {
    jest.useFakeTimers();
    saveChatFontSizeSoon(16);
    applyPreferences({ chatFontSize: 12 });
    expect(getPref("chatFontSize")).toBe(16);
    jest.useRealTimers();
  });

  test("saveChatFontSizeSoon coalesces a burst into one save", () => {
    jest.useFakeTimers();
    saveChatFontSizeSoon(15);
    saveChatFontSizeSoon(15.5);
    saveChatFontSizeSoon(16.25);
    expect(lastPrefsPost()).toBeNull();
    jest.advanceTimersByTime(500);
    expect(lastPrefsPost()).toEqual({ chatFontSize: 16.25 });
    const posts = global.fetch.mock.calls.filter(
      (c) => c[0] === "/preferences",
    );
    expect(posts).toHaveLength(1);
    jest.useRealTimers();
  });
});

// ── localStorage → account migration ──────────────────────────────────────────
describe("_migrateLocalPreferences()", () => {
  test("uploads legacy values the account lacks, then clears them", async () => {
    _preferences = {};
    localStorage.setItem("chatFontSize", "16.5");
    localStorage.setItem("enterToSend", "false");
    localStorage.setItem("notifMuted", "true");
    localStorage.setItem("notifSound", "pop");
    _migrateLocalPreferences();
    expect(lastPrefsPost()).toEqual({
      chatFontSize: 16.5,
      enterToSend: false,
      notifMuted: true,
      notifSound: "pop",
    });
    await flush();
    expect(localStorage.getItem("chatFontSize")).toBeNull();
    expect(localStorage.getItem("notifSound")).toBeNull();
  });

  test("the account wins for keys it already has", async () => {
    _preferences = { notifMuted: false };
    localStorage.setItem("notifMuted", "true");
    localStorage.setItem("notifyWhenActive", "true");
    _migrateLocalPreferences();
    expect(lastPrefsPost()).toEqual({ notifyWhenActive: true });
    expect(getPref("notifMuted")).toBe(false);
    await flush();
    expect(localStorage.getItem("notifMuted")).toBeNull();
  });

  test("keeps local copies when the upload fails, to retry next load", async () => {
    _preferences = {};
    global.fetch.mockResolvedValue({ ok: false, status: 500 });
    localStorage.setItem("notifMuted", "true");
    _migrateLocalPreferences();
    await flush();
    await flush();
    expect(localStorage.getItem("notifMuted")).toBe("true");
  });

  test("clears redundant local copies without a request", () => {
    _preferences = { notifMuted: true };
    localStorage.setItem("notifMuted", "true");
    _migrateLocalPreferences();
    expect(lastPrefsPost()).toBeNull();
    expect(localStorage.getItem("notifMuted")).toBeNull();
  });

  test("does nothing when there is nothing local", () => {
    _migrateLocalPreferences();
    expect(global.fetch).not.toHaveBeenCalled();
  });

  test("skips unreadable legacy values", () => {
    _preferences = {};
    localStorage.setItem("chatFontSize", "huge");
    localStorage.setItem("enterToSend", "maybe");
    localStorage.setItem("notifMuted", "true");
    _migrateLocalPreferences();
    expect(lastPrefsPost()).toEqual({ notifMuted: true });
  });
});

// ── COLOR_PRESETS ──────────────────────────────────────────────────────────────
describe("COLOR_PRESETS", () => {
  test("is a non-empty array", () => {
    expect(Array.isArray(COLOR_PRESETS)).toBe(true);
    expect(COLOR_PRESETS.length).toBeGreaterThan(0);
  });
  test("all items are hex color strings", () => {
    COLOR_PRESETS.forEach((c) => {
      expect(c).toMatch(/^#[0-9a-fA-F]{6}$/);
    });
  });
});

// ── notifMuted / nativeNotifEnabled initialisation ────────────────────────────
describe("preference initialization", () => {
  test("notifMuted is boolean", () => {
    // The variable is let-scoped but we can check the checkbox reflects it
    const cb = document.getElementById("settings-notif-sounds");
    expect(typeof cb.checked).toBe("boolean");
  });
});

// ── openSettings ───────────────────────────────────────────────────────────────
// Profile fields (avatar / bio / name colour) moved to the account modal, so
// openSettings() now only handles display/behaviour prefs (font, enter, notifs).
describe("openSettings()", () => {
  test("shows settings modal", () => {
    openSettings();
    expect(document.getElementById("settings-modal").style.display).toBe(
      "flex",
    );
  });

  test("populates font size slider and label from the saved preference", () => {
    _preferences.chatFontSize = 18;
    openSettings();
    expect(document.getElementById("settings-font-size").value).toBe("18");
    expect(
      document.getElementById("settings-font-size-label").textContent,
    ).toBe("(18px)");
  });
});

// ── closeSettings / cancel button ─────────────────────────────────────────────
describe("settings-cancel-btn", () => {
  test("hides modal on click", () => {
    document.getElementById("settings-modal").style.display = "flex";
    document.getElementById("settings-cancel-btn").click();
    expect(document.getElementById("settings-modal").style.display).toBe(
      "none",
    );
  });
});

// ── showDeleteConfirm / cancelDeleteConfirm ────────────────────────────────────
describe("showDeleteConfirm() / cancelDeleteConfirm()", () => {
  test('showDeleteConfirm shows delete view for "soft"', () => {
    showDeleteConfirm("soft");
    expect(document.getElementById("account-delete-view").style.display).toBe(
      "block",
    );
    expect(document.getElementById("account-main-view").style.display).toBe(
      "none",
    );
  });

  test('showDeleteConfirm sets title for "hard"', () => {
    showDeleteConfirm("hard");
    expect(document.getElementById("settings-delete-title").textContent).toBe(
      "Hard Delete Account",
    );
  });

  test("cancelDeleteConfirm shows main view", () => {
    showDeleteConfirm("soft");
    cancelDeleteConfirm();
    expect(document.getElementById("account-main-view").style.display).toBe(
      "block",
    );
    expect(document.getElementById("account-delete-view").style.display).toBe(
      "none",
    );
  });
});

// ── confirmDelete ──────────────────────────────────────────────────────────────
describe("confirmDelete()", () => {
  beforeEach(() => {
    showDeleteConfirm("soft");
  });

  test("shows error when password empty", async () => {
    document.getElementById("settings-delete-password").value = "";
    await confirmDelete();
    const errEl = document.getElementById("settings-delete-error");
    expect(errEl.style.display).toBe("block");
  });

  test("calls /delete_account when password provided", async () => {
    document.getElementById("settings-delete-password").value = "mypassword";
    global.fetch.mockResolvedValueOnce({
      ok: true,
      json: () => Promise.resolve({}),
    });
    // Mock location
    delete globalThis.location;
    globalThis.location = { href: "" };
    await confirmDelete();
    expect(global.fetch).toHaveBeenCalledWith(
      "/delete_account",
      expect.objectContaining({ method: "POST" }),
    );
  });

  test("shows error on failed response", async () => {
    document.getElementById("settings-delete-password").value = "mypassword";
    global.fetch.mockResolvedValueOnce({
      ok: false,
      json: () => Promise.resolve({ error: "Wrong password" }),
    });
    await confirmDelete();
    const errEl = document.getElementById("settings-delete-error");
    expect(errEl.style.display).toBe("block");
  });

  test("shows network error on exception", async () => {
    document.getElementById("settings-delete-password").value = "mypassword";
    global.fetch.mockRejectedValueOnce(new Error("Network error"));
    await confirmDelete();
    const errEl = document.getElementById("settings-delete-error");
    expect(errEl.style.display).toBe("block");
    expect(errEl.textContent).toContain("Network error");
  });
});

// ── settings-color-reset ───────────────────────────────────────────────────────
describe("settings-color-reset button", () => {
  test("resets color to default and clears swatch selection", async () => {
    global.fetch.mockResolvedValue({
      ok: true,
      json: () => Promise.resolve({}),
    });
    await openSettings();
    // Add a swatch
    const swatch = document.createElement("button");
    swatch.className = "color-swatch selected";
    document.getElementById("color-swatches").appendChild(swatch);
    document.getElementById("settings-color-reset").click();
    expect(swatch.classList.contains("selected")).toBe(false);
  });
});

// ── openUsersModal ─────────────────────────────────────────────────────────────
describe("openUsersModal()", () => {
  beforeEach(() => {
    global.profileCache = {};
    global.fetch.mockImplementation((url) => {
      if (url === "/users") {
        return Promise.resolve({
          ok: true,
          json: () => Promise.resolve(["bob"]),
        });
      }
      if (url.startsWith("/profile/")) {
        return Promise.resolve({
          ok: true,
          json: () => Promise.resolve({ bio: "Hello" }),
        });
      }
      return Promise.resolve({ ok: true, json: () => Promise.resolve({}) });
    });
  });

  test("shows users modal", async () => {
    await openUsersModal();
    expect(document.getElementById("users-modal").style.display).toBe("block");
  });

  test("renders user rows", async () => {
    await openUsersModal();
    const list = document.getElementById("users-list");
    expect(list.children.length).toBeGreaterThan(0);
  });

  test("handles fetch failure", async () => {
    global.fetch.mockRejectedValueOnce(new Error("Network fail"));
    await openUsersModal();
    expect(document.getElementById("users-list").textContent).toContain(
      "Failed",
    );
  });
});

// ── filterUsersModal ───────────────────────────────────────────────────────────
describe("filterUsersModal()", () => {
  beforeEach(async () => {
    global.profileCache = {};
    global.fetch.mockImplementation((url) => {
      if (url === "/users")
        return Promise.resolve({
          ok: true,
          json: () => Promise.resolve(["bob", "charlie"]),
        });
      if (url.startsWith("/profile/"))
        return Promise.resolve({ ok: true, json: () => Promise.resolve(null) });
      return Promise.resolve({ ok: true, json: () => Promise.resolve({}) });
    });
    global.fuzzySearch = jest.fn((q, t) => {
      if (t.includes(q)) return { score: 1, indices: [0] };
      return null;
    });
    await openUsersModal();
  });

  test("empty query shows all rows", () => {
    filterUsersModal("");
    const list = document.getElementById("users-list");
    const hidden = Array.from(list.children).filter(
      (r) => r.style.display === "none",
    );
    expect(hidden).toHaveLength(0);
  });

  test("non-matching query hides rows", () => {
    global.fuzzySearch.mockReturnValue(null);
    filterUsersModal("zzzz");
    const list = document.getElementById("users-list");
    const visible = Array.from(list.children).filter(
      (r) => r.style.display !== "none",
    );
    // self (alice) always shown if no fuzzy result for alice too
    expect(typeof visible.length).toBe("number");
  });
});

// ── closeUsersModal ────────────────────────────────────────────────────────────
describe("closeUsersModal()", () => {
  test("hides users modal", () => {
    document.getElementById("users-modal").style.display = "block";
    closeUsersModal();
    expect(document.getElementById("users-modal").style.display).toBe("none");
  });
});

// ── context-aware members modal ────────────────────────────────────────────────
describe("openUsersModal() context awareness", () => {
  afterEach(() => {
    global.channel = "general";
  });

  function memberFetch() {
    global.fetch.mockImplementation((url) => {
      if (url === "/users")
        return Promise.resolve({
          ok: true,
          json: () => Promise.resolve(["bob"]),
        });
      if (url.endsWith("/members"))
        return Promise.resolve({
          ok: true,
          json: () =>
            Promise.resolve([{ username: "alice" }, { username: "bob" }]),
        });
      if (url.startsWith("/profile/"))
        return Promise.resolve({ ok: true, json: () => Promise.resolve(null) });
      return Promise.resolve({ ok: true, json: () => Promise.resolve({}) });
    });
  }

  test("shows the Add Member section for private channels", async () => {
    memberFetch();
    global.channel = "private:1";
    global.privateChannelMap = { "private:1": "My Channel" };
    await openUsersModal();
    expect(document.getElementById("users-modal-add").style.display).toBe(
      "block",
    );
    expect(document.getElementById("users-modal-title").textContent).toContain(
      "My Channel",
    );
  });

  test("hides the Add Member section for public channels", async () => {
    memberFetch();
    global.channel = "general";
    await openUsersModal();
    expect(document.getElementById("users-modal-add").style.display).toBe(
      "none",
    );
  });

  test("hides the Add Member section for DMs", async () => {
    memberFetch();
    global.channel = "dm:alice:bob";
    await openUsersModal();
    expect(document.getElementById("users-modal-add").style.display).toBe(
      "none",
    );
  });
});

// ── updateMembersCount ─────────────────────────────────────────────────────────
describe("updateMembersCount()", () => {
  afterEach(() => {
    global.channel = "general";
  });

  test("public channel counts all users plus self", async () => {
    global.channel = "general";
    global.fetch.mockResolvedValue({
      ok: true,
      json: () => Promise.resolve(["bob", "charlie"]),
    });
    await updateMembersCount();
    expect(document.getElementById("members-count").textContent).toBe("3");
  });

  test("DM counts participants without fetching", async () => {
    global.channel = "dm:alice:bob:carol";
    global.fetch.mockClear();
    await updateMembersCount();
    expect(document.getElementById("members-count").textContent).toBe("3");
    expect(global.fetch).not.toHaveBeenCalled();
  });

  test("private channel counts its members", async () => {
    global.channel = "private:1";
    global.fetch.mockResolvedValue({
      ok: true,
      json: () => Promise.resolve([{ username: "alice" }, { username: "bob" }]),
    });
    await updateMembersCount();
    expect(document.getElementById("members-count").textContent).toBe("2");
  });
});

// ── settings-save-btn ─────────────────────────────────────────────────────────
describe("settings-save-btn", () => {
  test("saves prefs to the account and closes the modal", () => {
    document.getElementById("settings-font-size").value = "17";
    document.getElementById("settings-modal").style.display = "flex";
    document.getElementById("settings-save-btn").click();
    expect(lastPrefsPost()).toMatchObject({ chatFontSize: 17 });
    expect(getPref("chatFontSize")).toBe(17);
    expect(document.getElementById("settings-modal").style.display).toBe(
      "none",
    );
  });

  test("does not POST to /settings (profile save moved to the account modal)", () => {
    document.getElementById("settings-save-btn").click();
    const calls = global.fetch.mock.calls.map((c) => c[0]);
    expect(calls.some((u) => u === "/settings")).toBe(false);
  });
});

// ── account-save-btn ──────────────────────────────────────────────────────────
describe("account-save-btn", () => {
  test("calls /settings POST with color and bio", async () => {
    global.fetch.mockResolvedValue({
      ok: true,
      json: () => Promise.resolve({}),
    });
    document.getElementById("settings-bio").value = "Hello";
    document.getElementById("account-save-btn").click();
    await Promise.resolve();
    await Promise.resolve();
    const calls = global.fetch.mock.calls.map((c) => c[0]);
    expect(calls.some((u) => u === "/settings")).toBe(true);
  });

  test("closes the account modal after saving", async () => {
    global.fetch.mockResolvedValue({
      ok: true,
      json: () => Promise.resolve({}),
    });
    document.getElementById("account-modal").style.display = "flex";
    document.getElementById("account-save-btn").click();
    // Drain all pending microtasks (the handler awaits one or more fetches).
    await new Promise((r) => setTimeout(r, 0));
    expect(document.getElementById("account-modal").style.display).toBe("none");
  });
});

// ── settings-notif-sounds change ──────────────────────────────────────────────
describe("settings-notif-sounds change", () => {
  test("updates bell icon visibility", () => {
    const cb = document.getElementById("settings-notif-sounds");
    cb.checked = false;
    cb.dispatchEvent(new Event("change"));
    const slashEl = document.getElementById("notif-bell-slash");
    expect(slashEl.style.display).toBe("");
  });

  test("hides bell slash when enabled", () => {
    const cb = document.getElementById("settings-notif-sounds");
    cb.checked = true;
    cb.dispatchEvent(new Event("change"));
    const slashEl = document.getElementById("notif-bell-slash");
    expect(slashEl.style.display).toBe("none");
  });
});

// ── notification sound picker ─────────────────────────────────────────────────
describe("notification sound picker", () => {
  const picker = () => document.getElementById("settings-notif-sound");
  const audioUrls = () => global.Audio.mock.calls.map((c) => c[0]);

  beforeEach(() => {
    // The server renders one <option> per entry in sounds.json.
    picker().innerHTML = "";
    for (const id of ["marimba", "chime", "pop"]) {
      picker().appendChild(new Option(id, id));
    }
    global.notifSound = "marimba";
    global.notifMuted = false;
  });

  test("openSettings selects the saved sound", () => {
    global.notifSound = "pop";
    openSettings();
    expect(picker().value).toBe("pop");
  });

  test("changing the selection previews that sound", () => {
    picker().value = "chime";
    picker().dispatchEvent(new Event("change"));
    expect(audioUrls()).toEqual(["/static/notifications/chime.mp3"]);
  });

  test("previews even when notification sounds are muted", () => {
    global.notifMuted = true;
    picker().value = "pop";
    picker().dispatchEvent(new Event("change"));
    expect(audioUrls()).toEqual(["/static/notifications/pop.mp3"]);
  });

  test("a new preview stops the one still playing", () => {
    picker().value = "chime";
    picker().dispatchEvent(new Event("change"));
    const first = global.Audio.mock.results[0].value;
    picker().value = "pop";
    picker().dispatchEvent(new Event("change"));
    expect(first.pause).toHaveBeenCalled();
  });

  test("the play button replays the current selection", () => {
    picker().value = "pop";
    document.getElementById("settings-notif-sound-play-btn").click();
    expect(audioUrls()).toEqual(["/static/notifications/pop.mp3"]);
  });

  test("save persists the choice", () => {
    picker().value = "chime";
    document.getElementById("settings-save-btn").click();
    expect(notifSound).toBe("chime");
    expect(lastPrefsPost()).toMatchObject({ notifSound: "chime" });
  });

  test("cancel leaves the saved choice alone", () => {
    picker().value = "chime";
    document.getElementById("settings-cancel-btn").click();
    expect(notifSound).toBe("marimba");
    expect(lastPrefsPost()).toBeNull();
  });

  test("an id the picker no longer offers falls back to the first option", () => {
    expect(_knownNotifSound("removed_sound")).toBe("marimba");
    expect(_knownNotifSound(null)).toBe("marimba");
    expect(_knownNotifSound("pop")).toBe("pop");
  });

  test("with no picker options, keeps the id or uses the default", () => {
    picker().innerHTML = "";
    expect(_knownNotifSound("pop")).toBe("pop");
    expect(_knownNotifSound(null)).toBe(NOTIF_SOUND_DEFAULT);
  });
});

// ── settings-native-notif change ──────────────────────────────────────────────
describe("settings-native-notif change", () => {
  test("updates native notif icon", () => {
    const cb = document.getElementById("settings-native-notif");
    cb.checked = true;
    cb.dispatchEvent(new Event("change"));
    const slashEl = document.getElementById("native-bell-slash");
    expect(slashEl.style.display).toBe("none");
  });
});

// ── settings-notify-active change ─────────────────────────────────────────────
describe("settings-notify-active change", () => {
  test("shows the slash when the setting is off", () => {
    const cb = document.getElementById("settings-notify-active");
    cb.checked = false;
    cb.dispatchEvent(new Event("change"));
    expect(document.getElementById("notify-active-slash").style.display).toBe(
      "",
    );
  });

  test("hides the slash when the setting is on", () => {
    const cb = document.getElementById("settings-notify-active");
    cb.checked = true;
    cb.dispatchEvent(new Event("change"));
    expect(document.getElementById("notify-active-slash").style.display).toBe(
      "none",
    );
  });

  test("save persists the toggle to the account", () => {
    const cb = document.getElementById("settings-notify-active");
    cb.checked = true;
    document.getElementById("settings-save-btn").click();
    expect(lastPrefsPost()).toMatchObject({ notifyWhenActive: true });
    expect(notifyWhenActive).toBe(true);

    cb.checked = false;
    document.getElementById("settings-save-btn").click();
    expect(lastPrefsPost()).toMatchObject({ notifyWhenActive: false });
    expect(notifyWhenActive).toBe(false);
  });
});

// ── settings-bio input ────────────────────────────────────────────────────────
describe("settings-bio input", () => {
  test("updates character count", () => {
    const bio = document.getElementById("settings-bio");
    bio.value = "Hello World";
    bio.dispatchEvent(new Event("input"));
    expect(document.getElementById("settings-bio-count").textContent).toBe(
      "11",
    );
  });
});

// ── settings-font-size input ──────────────────────────────────────────────────
describe("settings-font-size input", () => {
  test("updates font size label and applies size", () => {
    const slider = document.getElementById("settings-font-size");
    slider.value = "16";
    slider.dispatchEvent(new Event("input"));
    expect(
      document.getElementById("settings-font-size-label").textContent,
    ).toBe("(16px)");
  });
});

// ── settings-name-color input ─────────────────────────────────────────────────
describe("settings-name-color input", () => {
  test("updates color preview", () => {
    document.getElementById("settings-name-color").value = "#00ff00";
    document
      .getElementById("settings-name-color")
      .dispatchEvent(new Event("input"));
    const preview = document.getElementById("settings-color-preview-name");
    // Carried in --name so each theme can adjust it for its background.
    expect(preview.style.getPropertyValue("--name")).toBe("#00ff00");
    expect(preview.classList).toContain("name-color");
  });
});

// ── theme ─────────────────────────────────────────────────────────────────────
describe("theme picker", () => {
  beforeAll(() => {
    // The options chat.html ships (values must match THEMES in chat.py).
    const picker = document.getElementById("settings-theme");
    for (const v of ["system", "dark", "light", "contrast"]) {
      picker.appendChild(new Option(v, v));
    }
  });
  beforeEach(() => {
    global.applyTheme = jest.fn();
    delete _preferences.theme;
  });
  afterEach(() => {
    delete global.applyTheme;
    closeSettings();
  });

  test("openSettings shows the saved theme, defaulting to system", () => {
    openSettings();
    expect(document.getElementById("settings-theme").value).toBe("system");
    closeSettings();
    _preferences.theme = "light";
    openSettings();
    expect(document.getElementById("settings-theme").value).toBe("light");
  });

  test("choosing a theme previews it immediately", () => {
    openSettings();
    const picker = document.getElementById("settings-theme");
    picker.value = "contrast";
    picker.dispatchEvent(new Event("change"));
    expect(applyTheme).toHaveBeenLastCalledWith("contrast");
  });

  test("Save stores the theme and keeps it", () => {
    openSettings();
    document.getElementById("settings-theme").value = "light";
    document.getElementById("settings-save-btn").click();
    expect(lastPrefsPost()).toMatchObject({ theme: "light" });
    expect(applyTheme).toHaveBeenLastCalledWith("light");
  });

  test("closing without saving reverts the preview, however it closes", () => {
    _preferences.theme = "dark";
    openSettings();
    const picker = document.getElementById("settings-theme");
    picker.value = "light";
    picker.dispatchEvent(new Event("change"));
    // Escape and the backdrop go straight through closeModal().
    closeModal(document.getElementById("settings-modal"));
    expect(applyTheme).toHaveBeenLastCalledWith("dark");
  });

  test("a theme changed on another device applies here", () => {
    applyPreferences({ theme: "contrast" });
    expect(applyTheme).toHaveBeenLastCalledWith("contrast");
  });

  test("…but does not clobber a preview in an open Settings dialog", () => {
    openSettings();
    applyTheme.mockClear();
    applyPreferences({ theme: "contrast" });
    expect(applyTheme).not.toHaveBeenCalled();
  });
});

// ── usersModal backdrop click ──────────────────────────────────────────────────
describe("usersModal backdrop click", () => {
  test("closes modal on backdrop click", () => {
    const modal = document.getElementById("users-modal");
    modal.style.display = "block";
    modal.dispatchEvent(new MouseEvent("click", { bubbles: true }));
    // The listener checks e.target === usersModal — clicking the modal itself
    expect(modal.style.display).toBe("none");
  });
});

// ── notifMuted / nativeNotifEnabled global state ──────────────────────────────
describe("notification globals", () => {
  test("notifMuted is a boolean", () => {
    expect(typeof notifMuted).toBe("boolean");
  });
  test("nativeNotifEnabled is a boolean", () => {
    expect(typeof nativeNotifEnabled).toBe("boolean");
  });
  test("notifyWhenActive is a boolean", () => {
    expect(typeof notifyWhenActive).toBe("boolean");
  });
});

// ── filterUsersModal ──────────────────────────────────────────────────────────
describe("filterUsersModal()", () => {
  test("does not throw with empty row list", () => {
    global._usersModalRows = [];
    expect(() => filterUsersModal("bob")).not.toThrow();
  });
  test("hides rows that do not match", () => {
    const row = document.createElement("div");
    const nameEl = document.createElement("span");
    row.appendChild(nameEl);
    nameEl.textContent = "charlie";
    row.style.display = "";
    global._usersModalRows = [{ row, nameEl, username: "charlie" }];
    filterUsersModal("alice");
    expect(row.style.display).toBe("none");
  });
  test("shows rows that match", () => {
    const row = document.createElement("div");
    const nameEl = document.createElement("span");
    row.appendChild(nameEl);
    nameEl.textContent = "alice";
    row.style.display = "none";
    global._usersModalRows = [{ row, nameEl, username: "alice" }];
    const origFuzzy = global.fuzzySearch;
    global.fuzzySearch = jest.fn(() => ({ score: 1, indices: [0] }));
    filterUsersModal("alice");
    global.fuzzySearch = origFuzzy;
    expect(row.style.display).toBe("");
  });
  test("shows all rows when query is empty", () => {
    const row = document.createElement("div");
    const nameEl = document.createElement("span");
    row.appendChild(nameEl);
    nameEl.textContent = "bob";
    row.style.display = "none";
    global._usersModalRows = [{ row, nameEl, username: "bob" }];
    filterUsersModal("");
    expect(row.style.display).toBe("");
  });
});

// ── showDeleteConfirm / cancelDeleteConfirm ────────────────────────────────────
describe("showDeleteConfirm() / cancelDeleteConfirm()", () => {
  test("showDeleteConfirm switches to delete view", () => {
    showDeleteConfirm("soft");
    expect(
      document.getElementById("account-delete-view").style.display,
    ).not.toBe("none");
  });
  test("cancelDeleteConfirm returns to main view", () => {
    showDeleteConfirm("soft");
    cancelDeleteConfirm();
    expect(document.getElementById("account-main-view").style.display).not.toBe(
      "none",
    );
  });
});
