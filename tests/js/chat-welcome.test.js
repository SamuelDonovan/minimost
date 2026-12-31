/**
 * Tests for chat-welcome.js: the checklist for new accounts.
 */

const { loadScript } = require("./loadScript");

const $ = (id) => document.getElementById(id);

beforeAll(() => {
  document.body.innerHTML = `<section id="welcome-card" hidden>
    <span id="welcome-progress"></span><ul id="welcome-steps"></ul></section>`;
  global.savePrefs = jest.fn(() => Promise.resolve());
  global.usersWithAvatars = new Set();
  loadScript("chat-welcome.js");
});

beforeEach(() => {
  jest.clearAllMocks();
  usersWithAvatars.clear();
});

test("accounts without the preference never see it", () => {
  applyWelcome({});
  expect($("welcome-card").hidden).toBe(true);
});

test("a finished step is saved, and the last one closes the card", () => {
  applyWelcome({ welcome: ["hello", "jump"] });
  expect($("welcome-card").hidden).toBe(false);
  welcomeStepDone("hello");
  expect(savePrefs).toHaveBeenLastCalledWith({ welcome: ["jump"] });
  welcomeStepDone("hello");
  expect(savePrefs).toHaveBeenCalledTimes(1);
  welcomeStepDone("jump");
  expect($("welcome-card").hidden).toBe(true);
});

test("a photo added in the account dialog counts", () => {
  applyWelcome({ welcome: ["photo", "hello"] });
  usersWithAvatars.add(CURRENT_USER);
  checkWelcome();
  expect(savePrefs).toHaveBeenCalledWith({ welcome: ["hello"] });
});

test("dismissing it is remembered", () => {
  applyWelcome({ welcome: ["photo", "jump"] });
  dismissWelcome();
  expect(savePrefs).toHaveBeenCalledWith({ welcome: [] });
  expect($("welcome-card").hidden).toBe(true);
});
