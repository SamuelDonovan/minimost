/**
 * Tests for chat-status.js: custom status display and the "clear after" maths.
 */

const { loadScript } = require("./loadScript");

beforeAll(() => {
  global.escapeHtml = (t) =>
    String(t)
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;");
  global.showToast = jest.fn();
  loadScript("chat-status.js");
});

beforeEach(() => {
  applyUserStatuses({});
});

describe("statusExpiryFor()", () => {
  // A Wednesday afternoon, in whatever zone the tests run in.
  const now = new Date(2026, 11, 16, 14, 30, 0);
  const secs = (d) => d.getTime() / 1000;

  test("never clears", () => {
    expect(statusExpiryFor("never", "", now)).toBeNull();
  });
  test("fixed durations count from now", () => {
    expect(statusExpiryFor("30m", "", now)).toBe(secs(now) + 30 * 60);
    expect(statusExpiryFor("1h", "", now)).toBe(secs(now) + 3600);
    expect(statusExpiryFor("4h", "", now)).toBe(secs(now) + 4 * 3600);
  });
  test("today means the end of the user's own day", () => {
    expect(statusExpiryFor("today", "", now)).toBe(
      secs(new Date(2026, 11, 16, 23, 59, 59)),
    );
  });
  test("this week runs to the end of Sunday", () => {
    expect(statusExpiryFor("week", "", now)).toBe(
      secs(new Date(2026, 11, 20, 23, 59, 59)),
    );
    const sunday = new Date(2026, 11, 20, 9, 0, 0);
    expect(statusExpiryFor("week", "", sunday)).toBe(
      secs(new Date(2026, 11, 20, 23, 59, 59)),
    );
  });
  test("a custom time is read as local time", () => {
    expect(statusExpiryFor("custom", "2026-12-18T09:15", now)).toBe(
      secs(new Date(2026, 11, 18, 9, 15, 0)),
    );
  });
  test("a custom choice with no time is invalid", () => {
    expect(statusExpiryFor("custom", "", now)).toBeNaN();
  });
});

describe("statusExpiryText()", () => {
  const now = new Date(2026, 11, 16, 14, 30, 0).getTime();
  test("is empty with no expiry", () => {
    expect(statusExpiryText(null, now)).toBe("");
  });
  test("names tomorrow", () => {
    const at = new Date(2026, 11, 17, 9, 0, 0).getTime() / 1000;
    expect(statusExpiryText(at, now)).toMatch(/^until tomorrow /);
  });
  test("a later-today expiry has just the time", () => {
    const at = new Date(2026, 11, 16, 17, 0, 0).getTime() / 1000;
    expect(statusExpiryText(at, now)).toMatch(/^until \d/);
  });
});

describe("status badges", () => {
  test("an empty badge is still rendered, ready to be filled", () => {
    expect(statusBadgeHtml("bob")).toBe(
      '<span class="user-status" data-status-user="bob"></span>',
    );
  });
  test("a status shows its emoji and says what it is", () => {
    applyUserStatuses({
      bob: { text: "In a meeting", emoji: "📅", expires_at: null },
    });
    const html = statusBadgeHtml("bob");
    expect(html).toContain(">📅</span>");
    expect(html).toContain('title="In a meeting"');
  });
  test("status text is escaped", () => {
    applyUserStatuses({
      bob: { text: '<img src=x>"', emoji: "🙂", expires_at: null },
    });
    const html = statusBadgeHtml("bob");
    expect(html).not.toContain("<img");
    expect(html).toContain("&lt;img src=x&gt;&quot;");
  });
  test("badges already on the page update when statuses change", () => {
    document.body.insertAdjacentHTML(
      "beforeend",
      '<span id="badge-test" class="user-status" data-status-user="carol"></span>',
    );
    const el = document.getElementById("badge-test");
    applyUserStatuses({ carol: { text: "", emoji: "🌴", expires_at: null } });
    expect(el.textContent).toBe("🌴");
    expect(el.getAttribute("aria-label")).toBe("Status");
    applyUserStatuses({});
    expect(el.textContent).toBe("");
    expect(el.hasAttribute("title")).toBe(false);
    el.remove();
  });
});
