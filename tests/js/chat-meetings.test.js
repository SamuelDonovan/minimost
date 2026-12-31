/**
 * Tests for chat-meetings.js: the meetings dialog and the join prompt.
 *
 * chat-calls.js is not loaded; the few things this file takes from it are
 * stubbed, so these tests stay about the meeting and not the call.
 */

const { loadScript } = require("./loadScript");

const flush = () => new Promise((r) => setTimeout(r, 0));
const $ = (id) => document.getElementById(id);
const MEETING = { id: 1, token: "tok_1-A", title: "Standup" };

function jsonResponse(body, status = 200) {
  return Promise.resolve({
    ok: status < 400,
    status,
    json: () => Promise.resolve(body),
  });
}

function live(overrides = {}) {
  return { ...MEETING, expires_ts: Date.now() / 1000 + 86400, ...overrides };
}

const buttons = () => [...document.querySelectorAll(".meeting-row button")];

beforeAll(() => {
  document.body.innerHTML = `
    <div id="chat" tabindex="0"></div>
    <button id="new-meeting-btn"></button>
    <div id="meetings-modal" style="display:none">
      <p id="meeting-local-warning" hidden></p>
      <form id="meeting-form">
        <input id="meeting-title">
        <select id="meeting-expiry">
          <option value="1"></option><option value="24" selected></option>
        </select>
        <div id="meeting-error"></div>
        <button type="submit" id="meeting-create-btn"></button>
      </form>
      <h4 id="meeting-list-head" hidden></h4>
      <ul id="meeting-list"></ul>
    </div>
    <div id="meeting-join-modal" style="display:none">
      <h3 id="meeting-join-title"></h3><b id="meeting-join-user"></b>
      <button id="meeting-join-btn"></button>
    </div>`;
  global.showToast = jest.fn();
  global.meetingTitles = {};
  global._requireSecureContext = jest.fn(() => true);
  global._enterCall = jest.fn((id) => {
    global.activeCallId = id;
    return Promise.resolve();
  });
  global.leaveMeetingUrl = jest.fn();
  loadScript("chat-modals.js");
  loadScript("chat-links.js");
  loadScript("chat-meetings.js");
});

beforeEach(() => {
  jest.clearAllMocks();
  global.activeCallId = null;
  global.fetch = jest.fn(() => jsonResponse([]));
  closeMeetingPrompt();
  closeMeetingsModal();
  leaveMeetingUrl.mockClear();
  $("meeting-list").replaceChildren();
  history.replaceState(null, "", "/");
});

describe("the meetings dialog", () => {
  test("lists live meetings with a link built from this page's origin", async () => {
    fetch.mockImplementation(() => jsonResponse([live({ title: "<b>x</b>" })]));
    $("new-meeting-btn").click();
    await flush();
    const row = document.querySelector(".meeting-row");
    expect(row.querySelector("input").value).toBe(
      `${location.origin}/meet/tok_1-A`,
    );
    expect(row.querySelector(".meeting-row-title").textContent).toBe(
      "<b>x</b>",
    );
    expect($("meeting-list-head").hidden).toBe(false);
  });

  test("warns that a localhost link works for nobody else", () => {
    openMeetingsModal(); // jsdom's page is at http://localhost
    expect($("meeting-local-warning").hidden).toBe(false);
  });

  test("creates a meeting with the chosen expiry", async () => {
    openMeetingsModal();
    $("meeting-title").value = "Retro";
    fetch.mockImplementation((url, opts) =>
      jsonResponse(opts?.method === "POST" ? live() : [live()]),
    );
    $("meeting-form").dispatchEvent(new Event("submit", { cancelable: true }));
    await flush();
    await flush();
    const [url, opts] = fetch.mock.calls.find(([, o]) => o?.method === "POST");
    expect(url).toBe("/meetings");
    expect(JSON.parse(opts.body)).toEqual({
      title: "Retro",
      expires_in_hours: 24,
    });
    expect(buttons()[0].textContent).toBe("Copy link");
    expect($("meeting-create-btn").disabled).toBe(false);
  });

  test("asks for a title before contacting the server", async () => {
    $("meeting-title").value = "  ";
    await createMeeting();
    expect(fetch).not.toHaveBeenCalled();
    expect($("meeting-error").textContent).toMatch(/title/);
  });

  test("shows the server's reason for refusing", async () => {
    $("meeting-title").value = "Retro";
    fetch.mockImplementation(() => jsonResponse({ error: "slow down" }, 429));
    await createMeeting();
    expect($("meeting-error").textContent).toBe("slow down");
  });

  test("reports an unreachable server", async () => {
    $("meeting-title").value = "Retro";
    fetch.mockImplementation(() => Promise.reject(new Error("offline")));
    await createMeeting();
    expect($("meeting-error").textContent).toMatch(/reach the server/);
    await loadMeetings();
    expect(showToast).toHaveBeenCalledWith("Could not load your meetings");
  });

  test("copies the link, or offers it for selection", async () => {
    fetch.mockImplementation(() => jsonResponse([live()]));
    await loadMeetings();
    buttons()[0].click();
    await flush();
    expect(navigator.clipboard.writeText).toHaveBeenCalledWith(
      `${location.origin}/meet/tok_1-A`,
    );
    expect(showToast).toHaveBeenCalledWith("Meeting link copied", "success");

    navigator.clipboard.writeText.mockRejectedValueOnce(new Error("denied"));
    buttons()[0].click();
    await flush();
    expect(showToast).toHaveBeenLastCalledWith(
      expect.stringContaining("Could not copy"),
    );
  });

  test("revokes only on the second click", async () => {
    fetch.mockImplementation(() => jsonResponse([live()]));
    await loadMeetings();
    fetch.mockClear();
    const revoke = buttons()[2];
    revoke.click();
    expect(fetch).not.toHaveBeenCalled();
    expect(revoke.textContent).toBe("Click again to revoke");
    fetch.mockImplementation(() => jsonResponse([]));
    revoke.click();
    await flush();
    expect(fetch).toHaveBeenCalledWith("/meetings/1/revoke", {
      method: "POST",
    });
    expect(buttons()).toHaveLength(0);
  });

  test("keeps the row when revoking fails", async () => {
    fetch.mockImplementation(() => jsonResponse([live()]));
    await loadMeetings();
    fetch.mockImplementation(() => jsonResponse({}, 500));
    buttons()[2].click();
    buttons()[2].click();
    await flush();
    expect(showToast).toHaveBeenCalledWith("Could not revoke the meeting");
    expect(buttons()).toHaveLength(3);
  });

  test("the row's Join opens the prompt", async () => {
    fetch.mockImplementation(() => jsonResponse([live()]));
    openMeetingsModal();
    await flush();
    buttons()[1].click();
    expect($("meetings-modal").style.display).toBe("none");
    expect($("meeting-join-modal").style.display).toBe("block");
  });
});

describe("the join prompt", () => {
  test("opens by itself when the page came from a meeting link", () => {
    global.PENDING_MEETING = MEETING;
    document.dispatchEvent(new Event("DOMContentLoaded"));
    delete global.PENDING_MEETING;
    expect($("meeting-join-title").textContent).toBe("Standup");
    expect($("meeting-join-user").textContent).toBe(CURRENT_USER);
    // Showing it must not join anything.
    expect(fetch).not.toHaveBeenCalled();
  });

  test("does not interrupt a call", () => {
    global.activeCallId = "c1";
    openMeetingPrompt(MEETING);
    expect($("meeting-join-modal").style.display).toBe("none");
    expect(showToast).toHaveBeenCalled();
  });

  test("dismissing it clears the link from the address bar", () => {
    openMeetingPrompt(MEETING);
    closeMeetingPrompt();
    expect($("meeting-join-modal").style.display).toBe("none");
    expect(leaveMeetingUrl).toHaveBeenCalledTimes(1);
  });

  test("joining enters the call and keeps the link for a refresh", async () => {
    fetch.mockImplementation(() =>
      jsonResponse({
        call_id: "c9",
        channel: "meeting:1",
        title: "Standup",
        last_signal_id: 4,
      }),
    );
    openMeetingPrompt(MEETING);
    $("meeting-join-btn").click();
    $("meeting-join-btn").click(); // an impatient second click joins once
    await flush();
    expect(fetch).toHaveBeenCalledTimes(1);
    expect(fetch).toHaveBeenCalledWith("/meet/tok_1-A/join", {
      method: "POST",
    });
    expect(_enterCall).toHaveBeenCalledWith("c9", "meeting:1", 4);
    expect(meetingTitles["meeting:1"]).toBe("Standup");
    expect(location.pathname).toBe("/meet/tok_1-A");
    expect(leaveMeetingUrl).not.toHaveBeenCalled();
    expect($("meeting-join-modal").style.display).toBe("none");
  });

  test("a refusal is shown and leaves the prompt open", async () => {
    fetch.mockImplementation(() =>
      jsonResponse({ error: "This meeting is full." }, 409),
    );
    openMeetingPrompt(MEETING);
    await joinMeeting();
    expect(showToast).toHaveBeenCalledWith("This meeting is full.");
    expect(_enterCall).not.toHaveBeenCalled();
    expect($("meeting-join-modal").style.display).toBe("block");
    expect($("meeting-join-btn").disabled).toBe(false);
  });

  test("a network error is reported", async () => {
    fetch.mockImplementation(() => Promise.reject(new Error("offline")));
    openMeetingPrompt(MEETING);
    await joinMeeting();
    expect(showToast).toHaveBeenCalledWith("Could not join the meeting");
  });

  test("needs a secure context", async () => {
    _requireSecureContext.mockReturnValueOnce(false);
    openMeetingPrompt(MEETING);
    await joinMeeting();
    expect(fetch).not.toHaveBeenCalled();
  });
});

describe("meeting links in messages", () => {
  function clickLink(init = {}) {
    const a = document.createElement("a");
    a.className = "meeting-link";
    document.body.append(a);
    const e = new MouseEvent("click", {
      bubbles: true,
      cancelable: true,
      ...init,
    });
    a.dispatchEvent(e);
    a.remove();
    return e.defaultPrevented;
  }

  test("are held back only while a call would be dropped", () => {
    expect(clickLink()).toBe(false);
    global.activeCallId = "c1";
    expect(clickLink()).toBe(true);
    expect(clickLink({ ctrlKey: true })).toBe(false); // opens a new tab
  });
});
