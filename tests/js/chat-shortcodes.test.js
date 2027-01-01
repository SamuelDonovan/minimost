/**
 * Tests for emoji shortcodes: rendering `:name:` as the built-in emoji
 * (chat-emojis.js) and the `:` autocomplete in the composer
 * (chat-shortcodes.js).
 * Load order: reactions → emojis → shortcodes
 */

const { loadScript } = require("./loadScript");

let msgBox;

beforeAll(() => {
  global.escapeHtml = (t) =>
    String(t)
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;");
  global.getPref = jest.fn(() => null);
  global.savePrefs = jest.fn(() => Promise.resolve());
  global.openModal = jest.fn();
  global.closeModal = jest.fn();
  global.showToast = jest.fn();
  loadScript("chat-modals.js"); // for closePopups()
  loadScript("chat-reactions.js");

  document.body.insertAdjacentHTML(
    "beforeend",
    `<div id="emoji-picker-grid"></div>
     <div id="custom-emoji-modal">
       <div id="custom-emoji-preview"></div>
       <input id="custom-emoji-name">
       <input id="custom-emoji-file" type="file">
       <div id="custom-emoji-error"></div>
       <button id="custom-emoji-submit-btn"></button>
       <div id="custom-emoji-list"></div>
     </div>`,
  );
  global.URL.createObjectURL = jest.fn(() => "blob:x");
  global.URL.revokeObjectURL = jest.fn();
  global.INITIAL_CUSTOM_EMOJIS = [
    { name: "party_parrot", url: "/emoji_files/a.gif", creator: "alice" },
  ];
  loadScript("chat-emojis.js");

  // The shared setup makes #msg a <div>; the composer is a textarea.
  document.getElementById("msg")?.remove();
  msgBox = document.createElement("textarea");
  msgBox.id = "msg";
  document.body.appendChild(msgBox);
  global.msgBox = msgBox;
  global.updateSendState = jest.fn();
  loadScript("chat-text.js");
  loadScript("chat-shortcodes.js");
});

function typeInComposer(text) {
  msgBox.value = text;
  msgBox.setSelectionRange(text.length, text.length);
  msgBox.dispatchEvent(new Event("input"));
}

function key(name) {
  const e = new KeyboardEvent("keydown", { key: name, cancelable: true });
  msgBox.dispatchEvent(e);
  return e;
}

const box = () => document.getElementById("emoji-suggestions");
const rows = () => [...box().querySelectorAll(".shortcode-suggestion")];

describe("rendering built-in shortcodes", () => {
  test(":thumbsup: becomes the emoji", () => {
    expect(applyCustomEmojiImages("nice :thumbsup:")).toBe("nice 👍");
  });

  test("common aliases from other apps work", () => {
    expect(applyCustomEmojiImages(":joy: :100:")).toBe("😂 💯");
  });

  test("a custom emoji of the same name wins", () => {
    applyCustomEmojis([
      { name: "heart", url: "/emoji_files/h.png", creator: "bob" },
    ]);
    expect(applyCustomEmojiImages(":heart:")).toContain("<img");
    applyCustomEmojis(INITIAL_CUSTOM_EMOJIS);
  });

  test("unknown names and times stay as typed", () => {
    expect(applyCustomEmojiImages("at 10:30:00 :nope:")).toBe(
      "at 10:30:00 :nope:",
    );
  });

  test("an emoji-only message counts built-in shortcodes", () => {
    expect(stripCustomEmojiCodes(":thumbsup::fire:")).toBe("");
  });
});

describe("composer autocomplete", () => {
  afterEach(() => hideShortcodes());

  test("opens after a colon and two letters", () => {
    typeInComposer("great :th");
    expect(box().style.display).toBe("block");
    expect(rows().map((r) => r.textContent)).toContain("👍:thumbsup:");
  });

  test("stays closed for one letter, times and URLs", () => {
    for (const text of ["hi :t", "at 10:30", "see https://x"]) {
      typeInComposer(text);
      expect(box().style.display).not.toBe("block");
    }
  });

  test("ranks names that start with the query first", () => {
    typeInComposer(":fir");
    expect(rows()[0].textContent).toBe("🔥:fire:");
  });

  test("Enter inserts the emoji itself, not the code", () => {
    typeInComposer("ship it :fir");
    const e = key("Enter");
    expect(e.defaultPrevented).toBe(true);
    expect(msgBox.value).toBe("ship it 🔥 ");
    expect(box().style.display).toBe("none");
  });

  test("a custom emoji is inserted as its :name:", () => {
    typeInComposer(":party_pa");
    acceptShortcode(0);
    expect(msgBox.value).toBe(":party_parrot: ");
  });

  test("arrow keys move the highlight; Escape closes", () => {
    typeInComposer(":s");
    typeInComposer(":sm");
    key("ArrowDown");
    expect(rows()[1].classList.contains("active")).toBe(true);
    key("Escape");
    expect(box().style.display).toBe("none");
  });
});

describe("rankShortcodes()", () => {
  test("lists each built-in emoji once, under its best name", () => {
    const found = rankShortcodes("thumbs");
    const emoji = found.map((e) => e.emoji);
    expect(new Set(emoji).size).toBe(emoji.length);
    expect(found[0].name).toBe("thumbsup");
  });
});
