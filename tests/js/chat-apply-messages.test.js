/**
 * Tests for applyMessages() and refreshQuotesOf(), which live in chat.html.
 *
 * The template cannot be loaded as a script, so the functions are cut out of it
 * and given an environment in which everything else they call does nothing.
 */

const fs = require("fs");
const path = require("path");

const template = fs.readFileSync(
  path.join(__dirname, "../../src/minimost/templates/chat.html"),
  "utf8",
);

function load(names, state) {
  const source = names.map(
    (name) =>
      template.match(new RegExp(`\\nfunction ${name}\\(.*?\\n}\\n`, "s"))[0],
  );
  const env = new Proxy(state, {
    has: (known, name) => name in known || !(name in globalThis),
    get: (known, name) => {
      if (typeof name === "symbol" || name in known) return known[name];
      return () => {};
    },
  });
  const exports = `return { ${names.join(", ")} };`;
  return new Function("env", `with (env) { ${source.join("")} ${exports} }`)(
    env,
  );
}

const message = (id, more) => ({
  id,
  ts: id,
  sender: "bob",
  content: `message ${id}`,
  ...more,
});

let state;
let page;

beforeEach(() => {
  document.body.innerHTML = '<div id="chat"></div>';
  state = {
    channel: "general",
    lastTs: 0,
    oldestLoadedTs: null,
    hasMoreHistory: true,
    HISTORY_PAGE_SIZE: 2,
    mentionNotifyArmed: false,
    currentReplyId: null,
    quotedMsgCache: {},
    _buildMsgHtml: (m) => m.content,
    renderQuotedBlock: jest.fn(),
    showReplyBanner: jest.fn(),
    CURRENT_USER: "alice",
  };
  page = load(["applyMessages", "refreshQuotesOf"], state);
  page.applyMessages([message(100), message(101)]);
});

test("a change to an older message does not move the edge of the history", () => {
  expect(state.oldestLoadedTs).toBe(100);
  // Scrolling back asks for what is older than the edge: at 5, everything
  // between 5 and 100 would never be asked for.
  page.applyMessages([message(5, { reactions_ts: 102 })]);
  expect(state.oldestLoadedTs).toBe(100);
  expect(document.getElementById("msg-5")).toBeNull();
  expect(state.lastTs).toBe(102);
});

test.each([
  ["edited", { edited: 1, edited_ts: 103, content: "new" }],
  ["deleted", { deleted: 1, deleted_ts: 103, content: "" }],
])("a message that is %s changes where it is quoted", (_how, change) => {
  document
    .getElementById("chat")
    .insertAdjacentHTML(
      "beforeend",
      '<div class="quoted-msg" id="quoted-101" data-target-id="100"></div>',
    );
  state.quotedMsgCache[100] = message(100);
  state.currentReplyId = 100;

  const changed = message(100, change);
  page.applyMessages([changed]);
  expect(state.quotedMsgCache[100]).toBe(changed);
  expect(state.renderQuotedBlock).toHaveBeenCalledWith("quoted-101", changed);
  expect(state.showReplyBanner).toHaveBeenCalledWith(changed);
});

describe("an edit left open when switching conversation", () => {
  const edit = (id, raw, typed) => {
    document.getElementById("chat").innerHTML =
      `<div id="msg-text-${id}"><textarea id="edit-input-${id}" class="edit-input"></textarea></div>`;
    document.getElementById(`msg-text-${id}`).dataset.raw = raw;
    document.getElementById(`edit-input-${id}`).value = typed;
  };
  let kept;
  let startEdit;
  let fns;

  beforeEach(() => {
    kept = new Map();
    startEdit = jest.fn();
    fns = load(["keepOpenEdits", "reopenKeptEdits"], {
      keptEdits: kept,
      startEdit,
    });
  });

  test("opens again with what was typed, once its message is back", () => {
    edit(7, "before", "after");
    fns.keepOpenEdits();
    document.getElementById("chat").innerHTML = "";
    fns.reopenKeptEdits();
    expect(startEdit).not.toHaveBeenCalled();
    document.getElementById("chat").innerHTML = '<div id="msg-text-7"></div>';
    fns.reopenKeptEdits();
    expect(startEdit).toHaveBeenCalledWith(7, "after");
    expect(kept.size).toBe(0);
  });

  test("is let go if nothing was changed", () => {
    edit(7, "same", "same");
    fns.keepOpenEdits();
    expect(kept.size).toBe(0);
  });
});

describe("putBack()", () => {
  const refused = { channel: "general", text: "first", replyId: null };

  function setUp(channel, typed) {
    const env = {
      channel,
      msgBox: { value: typed },
      sendNext: true,
      currentReplyId: null,
      channelDrafts: new Map(),
      updateCharCount: jest.fn(),
      updateSendState: jest.fn(),
      storeDraft: jest.fn(),
    };
    load(["putBack"], env).putBack(refused);
    return env;
  }

  test("goes in front of what was typed since", () => {
    const env = setUp("general", "second");
    expect(env.msgBox.value).toBe("first\nsecond");
    expect(env.sendNext).toBe(false);
  });

  test("becomes the draft of a conversation that was left", () => {
    const env = setUp("random", "other");
    expect(env.msgBox.value).toBe("other");
    expect(env.channelDrafts.get("general").text).toBe("first");
  });
});
