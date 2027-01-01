/**
 * Tests for chat-scheduled.js
 *
 * It shares the time menu helpers and the clock icon of chat-reminders.js, so
 * that file is loaded first.
 */

const { loadScript } = require("./loadScript");

const NOW = () => Date.now() / 1000;

function entry(id, overrides = {}) {
  return {
    id,
    channel: "general",
    content: `text ${id}`,
    filenames: [],
    reply_to_id: null,
    send_at: NOW() + 3600,
    error: null,
    ...overrides,
  };
}

function jsonResponse(body, status = 200) {
  return Promise.resolve({
    ok: status >= 200 && status < 300,
    status,
    json: () => Promise.resolve(body),
  });
}

const rows = () => [...document.querySelectorAll(".scheduled-msg")];
const button = (row, label) =>
  [...row.querySelectorAll("button")].find((b) => b.textContent === label);
const menuShown = () =>
  document.getElementById("schedule-menu").style.display === "block";
const flush = () => new Promise((r) => setTimeout(r, 0));

beforeAll(() => {
  document.body.innerHTML = `
    <div id="chat"></div>
    <textarea id="msg"></textarea>
    <button id="schedule-btn"></button>
    <button id="send-btn"></button>
    <dialog id="schedule-menu" open style="display:none">
      <div id="schedule-presets"></div>
      <input id="schedule-custom-input" type="datetime-local">
      <div id="schedule-error"></div>
    </dialog>`;
  loadScript("chat-modals.js"); // for closePopups()
  loadScript("chat-reminders.js");
  loadScript("chat-scheduled.js");
});

beforeEach(() => {
  global.channel = "general";
  global.CURRENT_USER = "alice";
  global.escapeHtml = (t) => String(t);
  global.formatText = (t) => String(t);
  global.attachmentHtml = (fn) => `<a class="file">${fn}</a>`;
  global._checkDeletedFiles = jest.fn();
  global.loadQuotedMsg = jest.fn();
  global.showToast = jest.fn();
  global.showResponseToast = jest.fn(() => Promise.resolve());
  global.updateSendState = jest.fn();
  global.composerLocked = () => false;
  global.send = jest.fn();
  global.msgBox = document.getElementById("msg");
  global.sendBtn = document.getElementById("send-btn");
  global.fetch = jest.fn(() => jsonResponse([]));
  msgBox.value = "";
  sendBtn.className = "";
  document.getElementById("chat").innerHTML = "";
  closeScheduleMenu();
  applyScheduled([]);
});

describe("scheduledMarkerHtml()", () => {
  test("is empty for an ordinary message", () => {
    expect(scheduledMarkerHtml({ sender: "bob", ts: 1 })).toBe("");
  });

  test("tells recipient and sender apart", () => {
    const m = { ts: 1000, scheduled_for: 999 };
    expect(scheduledMarkerHtml({ ...m, sender: "bob" })).toContain(
      "Scheduled message",
    );
    expect(scheduledMarkerHtml({ ...m, sender: "alice" })).toContain(
      "Scheduled by you",
    );
  });

  test("says when it was sent late", () => {
    const m = { sender: "bob", scheduled_for: 1000 };
    expect(scheduledMarkerHtml({ ...m, ts: 1002 })).not.toContain("sent late");
    expect(scheduledMarkerHtml({ ...m, ts: 5000 })).toContain("sent late");
  });
});

describe("pending messages", () => {
  test("shows only the open channel's, marked as not sent", () => {
    applyScheduled([entry(1), entry(2, { channel: "software" })]);
    expect(rows()).toHaveLength(1);
    expect(rows()[0].textContent).toContain("not sent yet");
    expect(rows()[0].textContent).toContain("text 1");
  });

  test("shows attachments and the message being replied to", () => {
    applyScheduled([entry(1, { filenames: ["a.txt"], reply_to_id: 7 })]);
    expect(rows()[0].querySelector(".file").textContent).toBe("a.txt");
    expect(loadQuotedMsg).toHaveBeenCalledWith("scheduled-1", 7);
  });

  test("shows why a message could not be sent", () => {
    applyScheduled([entry(1, { error: "no account named ghost" })]);
    expect(rows()[0].classList.contains("failed")).toBe(true);
    expect(rows()[0].textContent).toContain("Not sent: no account named ghost");
  });

  test("leaves the list once sent", () => {
    applyScheduled([entry(1)]);
    applyScheduled([]);
    expect(document.getElementById("scheduled-list")).toBeNull();
  });

  test("placeScheduled() keeps it below new messages", () => {
    const chat = document.getElementById("chat");
    applyScheduled([entry(1)]);
    chat.appendChild(document.createElement("div"));
    placeScheduled();
    expect(chat.lastElementChild.id).toBe("scheduled-list");
  });

  test("placeScheduled() redraws after the list was emptied", () => {
    applyScheduled([entry(1)]);
    document.getElementById("chat").innerHTML = "";
    placeScheduled();
    expect(rows()).toHaveLength(1);
  });
});

describe("cancelling", () => {
  test("puts the text back in an empty message box", async () => {
    applyScheduled([entry(1)]);
    button(rows()[0], "Cancel").click();
    await flush();
    expect(fetch).toHaveBeenCalledWith("/scheduled/1", { method: "DELETE" });
    expect(rows()).toHaveLength(0);
    expect(msgBox.value).toBe("text 1");
  });

  test("never overwrites a draft", async () => {
    applyScheduled([entry(1)]);
    msgBox.value = "draft";
    await cancelScheduled(1);
    expect(msgBox.value).toBe("draft");
  });

  test("keeps the message when the server refuses", async () => {
    applyScheduled([entry(1)]);
    fetch.mockReturnValue(jsonResponse("gone", 404));
    expect(await cancelScheduled(1)).toBe(false);
    expect(showResponseToast).toHaveBeenCalled();
    expect(rows()).toHaveLength(1);
  });
});

describe("the menu", () => {
  test("does not open with nothing to send", () => {
    sendBtn.className = "inactive";
    openScheduleMenu(null);
    expect(menuShown()).toBe(false);
    expect(showToast).toHaveBeenCalled();
  });

  test("a preset sends the composer's contents at that time", () => {
    openScheduleMenu(null);
    expect(menuShown()).toBe(true);
    document.querySelector("#schedule-presets button").click();
    expect(send.mock.calls[0][0].getTime()).toBeGreaterThan(Date.now());
    expect(menuShown()).toBe(false);
  });

  test("a second click closes it", () => {
    openScheduleMenu(null);
    openScheduleMenu(null);
    expect(menuShown()).toBe(false);
  });

  test("refuses a time in the past", () => {
    openScheduleMenu(null);
    document.getElementById("schedule-custom-input").value = "2020-01-01T10:00";
    submitCustomSchedule();
    expect(document.getElementById("schedule-error").textContent).toContain(
      "future",
    );
    expect(send).not.toHaveBeenCalled();
  });

  test("Change time moves the message instead of sending the composer", async () => {
    applyScheduled([entry(5)]);
    button(rows()[0], "Change time").click();
    document.querySelector("#schedule-presets button").click();
    await flush();
    const [url, options] = fetch.mock.calls[0];
    expect(url).toBe("/scheduled/5");
    expect(JSON.parse(options.body).send_at).toBeGreaterThan(NOW());
    expect(send).not.toHaveBeenCalled();
  });
});
