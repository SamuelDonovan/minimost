/**
 * Tests for chat-reminders.js
 *
 * chat-reminders.js reuses setMsgCaption from chat-pins.js, so that file is
 * loaded first with the markup it expects.
 */

const { loadScript } = require("./loadScript");

function addMessage(id) {
  const el = document.createElement("div");
  el.className = "msg";
  el.id = `msg-${id}`;
  el.innerHTML =
    '<div class="msg-content-col">' +
    '<div class="msg-header"><span class="msg-actions">' +
    '<button class="more-btn" aria-expanded="false"></button>' +
    "</span></div>" +
    '<div class="msg-body">text</div>' +
    "</div>";
  document.getElementById("chat").appendChild(el);
  return el;
}

const IN_AN_HOUR = () => Date.now() / 1000 + 3600;

function reminder(id, overrides = {}) {
  return {
    id,
    channel: "general",
    sender: "bob",
    content: `message ${id}`,
    filename: null,
    ts: 1000 + id,
    reminder_id: 100 + id,
    remind_at: IN_AN_HOUR(),
    due: false,
    ...overrides,
  };
}

function jsonResponse(body, status = 200) {
  return Promise.resolve({
    ok: status >= 200 && status < 300,
    status,
    json: () => Promise.resolve(body),
    text: () => Promise.resolve(typeof body === "string" ? body : ""),
  });
}

const flush = () => new Promise((r) => setTimeout(r, 0));
const menuShown = () =>
  document.getElementById("reminder-menu").style.display === "block";

beforeAll(() => {
  document.body.innerHTML = `
    <div id="topbar-pins">
      <button id="pins-btn" style="display:none"><span id="pins-count"></span></button>
      <div id="pins-panel"><div id="pins-list"></div></div>
    </div>
    <div id="chat"></div>
    <dialog id="reminder-menu" open style="display:none">
      <div id="reminder-current" hidden></div>
      <div id="reminder-presets"></div>
      <input id="reminder-custom-input" type="datetime-local">
      <button id="reminder-custom-btn"></button>
      <div id="reminder-error"></div>
    </dialog>`;

  global.channel = "general";
  global.escapeHtml = (t) => String(t);
  global.messagePreviewText = (c, n) => String(c).slice(0, n);
  global.showToast = jest.fn();
  global.revealMessage = jest.fn();
  global.playNotifSound = jest.fn();
  global.nativeNotifEnabled = true;
  global._searchChannelLabel = (ch) => `#${ch}`;

  loadScript("chat-modals.js"); // for closePopups()
  loadScript("chat-pins.js");
  loadScript("chat-reminders.js");
});

beforeEach(() => {
  jest.clearAllMocks();
  document.getElementById("chat").innerHTML = "";
  global.fetch = jest.fn(() => jsonResponse([]));
  applyReminders([]);
  closeReminderMenu();
});

describe("reminderPresets()", () => {
  // Wednesday 24 Dec 2025, 14:30 local time.
  const now = new Date(2025, 11, 24, 14, 30, 0);

  test("offers relative times and morning slots", () => {
    const presets = reminderPresets(now);
    expect(presets.map((p) => p.label)).toEqual([
      "In 20 minutes",
      "In 1 hour",
      "In 3 hours",
      "Tomorrow",
      "Next week",
    ]);
    expect(presets[0].when - now).toBe(20 * 60 * 1000);
    expect(presets[2].when - now).toBe(3 * 60 * 60 * 1000);
  });

  test("tomorrow is 9 AM the next day", () => {
    const t = reminderPresets(now)[3].when;
    expect([t.getDate(), t.getHours(), t.getMinutes()]).toEqual([25, 9, 0]);
  });

  test("next week is the coming Monday at 9 AM", () => {
    const t = reminderPresets(now)[4].when;
    expect(t.getDay()).toBe(1);
    expect([t.getDate(), t.getHours()]).toEqual([29, 9]);
  });

  test("on a Monday, next week is a week away", () => {
    const monday = new Date(2025, 11, 29, 10, 0, 0);
    const t = reminderPresets(monday)[4].when;
    expect(t.getDate()).toBe(5);
    expect(t.getMonth()).toBe(0);
  });
});

describe("formatReminderTime()", () => {
  const now = new Date(2025, 11, 24, 14, 30, 0);

  test("today and tomorrow are named", () => {
    expect(formatReminderTime(new Date(2025, 11, 24, 18, 0), now)).toMatch(
      /^today at /,
    );
    expect(formatReminderTime(new Date(2025, 11, 25, 9, 0), now)).toMatch(
      /^tomorrow at /,
    );
  });

  test("later dates show the day", () => {
    const text = formatReminderTime(new Date(2025, 11, 29, 9, 0), now);
    expect(text).toMatch(/Dec/);
    expect(text).toMatch(/29/);
    expect(text).not.toMatch(/2025/);
  });

  test("another year includes the year", () => {
    expect(formatReminderTime(new Date(2026, 0, 5, 9, 0), now)).toMatch(/2026/);
  });

  test("accepts epoch seconds", () => {
    const secs = new Date(2025, 11, 24, 18, 0).getTime() / 1000;
    expect(formatReminderTime(secs, now)).toMatch(/^today at /);
  });
});

describe("toDateTimeLocalValue()", () => {
  test("formats local time for a datetime-local input", () => {
    expect(toDateTimeLocalValue(new Date(2025, 0, 2, 3, 4))).toBe(
      "2025-01-02T03:04",
    );
  });
});

describe("markers", () => {
  test("a message with a reminder gets a caption", () => {
    const el = addMessage(1);
    applyReminders([reminder(1)]);
    expect(el.querySelector(".reminder-marker").textContent).toMatch(
      /^Reminder .* · only you$/,
    );
  });

  test("the caption goes when the reminder does", () => {
    const el = addMessage(1);
    applyReminders([reminder(1)]);
    applyReminders([]);
    expect(el.querySelector(".reminder-marker")).toBeNull();
  });

  test("painting a batch touches only those nodes", () => {
    applyReminders([reminder(1), reminder(2)]);
    const fresh = addMessage(2);
    paintReminderMarkers([fresh]);
    expect(fresh.querySelector(".reminder-marker")).not.toBeNull();
  });
});

describe("firing", () => {
  test("a due reminder is claimed and announced once", async () => {
    global.fetch = jest.fn(() => jsonResponse({ fired: true }));
    const r = reminder(1, { due: true });
    applyReminders([r]);
    applyReminders([r]); // a second push before the server drops it
    await flush();
    expect(fetch).toHaveBeenCalledTimes(1);
    expect(fetch).toHaveBeenCalledWith("/reminders/101/fire", {
      method: "POST",
    });
    expect(showToast).toHaveBeenCalledTimes(1);
    expect(showToast.mock.calls[0][0]).toBe(
      "Reminder: bob in #general — message 1",
    );
    expect(playNotifSound).toHaveBeenCalled();
  });

  test("it stays until dismissed", async () => {
    const away = jest.fn();
    showToast.mockReturnValueOnce(away);
    global.fetch = jest.fn(() => jsonResponse({ fired: true }));
    applyReminders([reminder(9, { due: true })]);
    await flush();
    expect(showToast.mock.calls[0][2]).toBe(0);
    _dismissReminder(109); // as another tab asks for
    expect(away).toHaveBeenCalledTimes(1);
  });

  test("clicking the toast jumps to the message", async () => {
    global.fetch = jest.fn(() => jsonResponse({ fired: true }));
    applyReminders([reminder(2, { due: true })]);
    await flush();
    const onClick = showToast.mock.calls[0][3];
    onClick();
    expect(revealMessage).toHaveBeenCalledWith("general", 2, 1002);
  });

  test("another tab claimed it: nothing is announced here", async () => {
    global.fetch = jest.fn(() => jsonResponse({ fired: false }));
    applyReminders([reminder(3, { due: true })]);
    await flush();
    expect(showToast).not.toHaveBeenCalled();
  });

  test("a failed claim is retried on the next push", async () => {
    global.fetch = jest.fn(() => Promise.reject(new Error("offline")));
    const r = reminder(4, { due: true });
    applyReminders([r]);
    await flush();
    global.fetch = jest.fn(() => jsonResponse({ fired: true }));
    applyReminders([r]);
    await flush();
    expect(showToast).toHaveBeenCalledTimes(1);
  });

  test("not yet due: nothing happens", async () => {
    applyReminders([reminder(5)]);
    await flush();
    expect(fetch).not.toHaveBeenCalled();
  });

  test("an attachment-only message is described as one", async () => {
    global.fetch = jest.fn(() => jsonResponse({ fired: true }));
    applyReminders([
      reminder(6, { due: true, content: "", filename: "x.png" }),
    ]);
    await flush();
    expect(showToast.mock.calls[0][0]).toMatch(/\[attachment\]$/);
  });

  test("raises an OS notification when allowed", async () => {
    const created = [];
    global.Notification = function (title, opts) {
      created.push({ title, opts });
      this.close = jest.fn();
    };
    global.Notification.permission = "granted";
    global.fetch = jest.fn(() => jsonResponse({ fired: true }));
    applyReminders([reminder(7, { due: true })]);
    await flush();
    expect(created).toHaveLength(1);
    expect(created[0].title).toBe("Reminder: bob in #general");
    expect(created[0].opts.tag).toBe("minimost-reminder-107");
    delete global.Notification;
  });
});

describe("menu", () => {
  test("opens with presets and no current reminder", () => {
    addMessage(1);
    openReminderMenu(1);
    expect(menuShown()).toBe(true);
    expect(document.querySelectorAll(".reminder-preset")).toHaveLength(5);
    expect(document.getElementById("reminder-current").hidden).toBe(true);
    expect(document.getElementById("reminder-custom-input").value).toMatch(
      /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/,
    );
  });

  test("picking a preset sets the reminder and closes the menu", async () => {
    addMessage(1);
    global.fetch = jest.fn(() => jsonResponse([reminder(1)]));
    openReminderMenu(1);
    document.querySelector(".reminder-preset").click();
    await flush();
    const [url, opts] = fetch.mock.calls[0];
    expect(url).toBe("/reminders");
    const body = JSON.parse(opts.body);
    expect(body.message_id).toBe(1);
    expect(body.remind_at - Date.now() / 1000).toBeGreaterThan(19 * 60);
    expect(menuShown()).toBe(false);
    expect(showToast.mock.calls[0][1]).toBe("success");
    expect(document.querySelector("#msg-1 .reminder-marker")).not.toBeNull();
  });

  test("an existing reminder can be cancelled from the menu", async () => {
    addMessage(1);
    applyReminders([reminder(1)]);
    openReminderMenu(1);
    expect(document.getElementById("reminder-current").hidden).toBe(false);
    global.fetch = jest.fn(() => jsonResponse([]));
    document.querySelector(".reminder-cancel").click();
    await flush();
    expect(fetch).toHaveBeenCalledWith("/reminders/101", { method: "DELETE" });
    expect(document.querySelector("#msg-1 .reminder-marker")).toBeNull();
    expect(showToast).toHaveBeenCalledWith("Reminder cancelled", "success");
  });

  test("a custom time is sent", async () => {
    global.fetch = jest.fn(() => jsonResponse([]));
    openReminderMenu(1);
    const when = new Date(Date.now() + 2 * 86400 * 1000);
    when.setSeconds(0, 0);
    document.getElementById("reminder-custom-input").value =
      toDateTimeLocalValue(when);
    submitCustomReminder();
    await flush();
    const body = JSON.parse(fetch.mock.calls[0][1].body);
    expect(body.remind_at).toBe(when.getTime() / 1000);
  });

  test("a custom time in the past or empty is refused", () => {
    openReminderMenu(1);
    const input = document.getElementById("reminder-custom-input");
    input.value = "2001-01-01T09:00";
    submitCustomReminder();
    expect(document.getElementById("reminder-error").textContent).toMatch(
      /future/,
    );
    input.value = "";
    submitCustomReminder();
    expect(document.getElementById("reminder-error").textContent).toMatch(
      /Pick a date/,
    );
    expect(fetch).not.toHaveBeenCalled();
  });

  test("a server refusal is shown in the menu", async () => {
    global.fetch = jest.fn(() =>
      jsonResponse("too many reminders (max 100)", 409),
    );
    openReminderMenu(1);
    document.querySelector(".reminder-preset").click();
    await flush();
    expect(document.getElementById("reminder-error").textContent).toBe(
      "too many reminders (max 100)",
    );
    expect(menuShown()).toBe(true);
  });

  test("Escape and an outside click close it", () => {
    openReminderMenu(1);
    document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
    expect(menuShown()).toBe(false);
    openReminderMenu(1);
    document.body.click();
    expect(menuShown()).toBe(false);
  });

  test("positions itself next to the button", () => {
    const el = addMessage(1);
    const btn = el.querySelector(".more-btn");
    btn.getBoundingClientRect = () => ({
      left: 500,
      right: 520,
      top: 100,
      bottom: 120,
    });
    openReminderMenu(1, { currentTarget: btn, stopPropagation: () => {} });
    expect(document.getElementById("reminder-menu").style.top).toBe("124px");
    expect(btn.getAttribute("aria-expanded")).toBe("true");
    closeReminderMenu();
    expect(btn.getAttribute("aria-expanded")).toBe("false");
  });
});
