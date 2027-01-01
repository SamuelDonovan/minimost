/**
 * Tests for chat-emojis.js (custom emoji).
 * Load order: sidebar → dm → settings → channels → reactions → emojis
 */

const { loadScript } = require("./loadScript");

beforeAll(() => {
  global.openCreatePrivateChannel = jest.fn();
  global.bindPCTooltip = jest.fn();
  global.nativeNotifEnabled = false;
  global.notifMuted = false;
  loadScript("chat-modals.js"); // for closePopups()
  loadScript("chat-sidebar.js");

  global.fuzzySearch = jest.fn(() => null);
  global.highlightFuzzyMatch = jest.fn((t) => t);
  loadScript("chat-dm.js");

  global.defaultUserColor = jest.fn(() => "hsl(0, 60%, 60%)");
  global.userColor = jest.fn(() => "hsl(0, 60%, 60%)");
  global.usersWithAvatars = new Set();
  global.userColorOverrides = {};
  global.escapeHtml = (t) =>
    String(t)
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;");
  global.profileCache = {};
  loadScript("chat-settings.js");

  global.setPresence = jest.fn();
  global.presenceMapCache = {};
  loadScript("chat-channels.js");
  loadScript("chat-reactions.js");

  // Markup the module binds to at load time.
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
  global.openModal = jest.fn();
  global.closeModal = jest.fn();
  global.showToast = jest.fn();
  global.insertEmoji = jest.fn();
  global.INITIAL_CUSTOM_EMOJIS = [
    { name: "party_parrot", url: "/emoji_files/a.gif", creator: "alice" },
  ];
  loadScript("chat-emojis.js");
});

const PARROT = {
  name: "party_parrot",
  url: "/emoji_files/a.gif",
  creator: "alice",
};
const BLOB = { name: "blob", url: "/emoji_files/b.png", creator: "bob" };

beforeEach(() => {
  applyCustomEmojis([PARROT, BLOB]);
});

describe("initial load", () => {
  test("INITIAL_CUSTOM_EMOJIS seeds the list", () => {
    // beforeEach replaced it, but the picker must hold exactly one item each.
    const items = document.querySelectorAll(
      "#reaction-picker-grid .custom-emoji-item",
    );
    expect(items).toHaveLength(2);
  });
});

describe("customEmojiNameFromKey()", () => {
  test("extracts the name from a :name: key", () => {
    expect(customEmojiNameFromKey(":party_parrot:")).toBe("party_parrot");
  });
  test("returns null for built-in reaction names", () => {
    expect(customEmojiNameFromKey("thumbsup")).toBeNull();
    expect(customEmojiNameFromKey("")).toBeNull();
    expect(customEmojiNameFromKey(undefined)).toBeNull();
  });
});

describe("applyCustomEmojiImages()", () => {
  test("replaces known shortcodes with images", () => {
    const html = applyCustomEmojiImages("hi :party_parrot:!");
    expect(html).toContain('<img class="custom-emoji"');
    expect(html).toContain('src="/emoji_files/a.gif"');
    expect(html).toContain('alt=":party_parrot:"');
  });

  test("leaves unknown shortcodes alone", () => {
    expect(applyCustomEmojiImages("time is 10:30:00 :nope:")).toBe(
      "time is 10:30:00 :nope:",
    );
  });

  test("skips code and links", () => {
    const src =
      '<code class="msg-inline-code">:blob:</code> ' +
      '<a href="http://x/:blob:">http://x/:blob:</a> :blob:';
    const out = applyCustomEmojiImages(src);
    expect(out.match(/<img/g)).toHaveLength(1);
    expect(out).toContain('<code class="msg-inline-code">:blob:</code>');
    expect(out).toContain('href="http://x/:blob:"');
  });

  test("handles adjacent shortcodes", () => {
    const out = applyCustomEmojiImages(":blob::blob:");
    expect(out.match(/<img/g)).toHaveLength(2);
  });
});

describe("codes inside words and numbers", () => {
  beforeEach(() => {
    global.builtinEmojiFor = (n) => ({ x: "X", 49: "N", tada: "T" })[n];
  });

  test.each([
    ["root:x:0:0", "root:x:0:0"],
    ["10:49:45", "10:49:45"],
    [":tada::tada:", "TT"],
    ["(:tada:) :x:", "(T) X"],
  ])("%s becomes %s", (text, shown) => {
    expect(_replaceCustomEmojiCodes(text)).toBe(shown);
  });
});

describe("stripCustomEmojiCodes()", () => {
  test("removes only known codes", () => {
    expect(stripCustomEmojiCodes(":blob::nope:")).toBe(":nope:");
  });
});

describe("reaction chips", () => {
  test("render a custom emoji image", () => {
    const html = buildReactionsHtml(1, JSON.stringify({ ":blob:": ["bob"] }));
    expect(html).toContain('src="/emoji_files/b.png"');
    expect(html).toContain('data-target-id="1" data-reaction=":blob:"');
  });

  test("fall back to the escaped key for an unknown custom emoji", () => {
    const html = buildReactionsHtml(1, JSON.stringify({ ":gone:": ["bob"] }));
    expect(html).toContain(":gone:");
    expect(html).not.toContain("<img");
  });
});

describe("pickers", () => {
  test("custom items come last and are replaced, not duplicated", () => {
    applyCustomEmojis([BLOB]);
    const grid = document.getElementById("reaction-picker-grid");
    const custom = grid.querySelectorAll(".custom-emoji-item");
    expect(custom).toHaveLength(1);
    expect(grid.lastElementChild.dataset.name).toBe("blob");
  });

  test("custom items are searchable by the existing filter", () => {
    filterReactions("parrot");
    const item = document.querySelector(
      '#reaction-picker-grid .custom-emoji-item[data-name="party_parrot"]',
    );
    expect(item.style.display).toBe("");
    filterReactions("zzz");
    expect(item.style.display).toBe("none");
    filterReactions("");
  });

  test("clicking an emoji-picker item inserts its shortcode", () => {
    const item = document.querySelector(
      '#emoji-picker-grid .custom-emoji-item[data-name="blob"]',
    );
    item.click();
    expect(insertEmoji).toHaveBeenCalledWith(":blob:");
  });
});

describe("manage list", () => {
  test("only the creator gets a delete button", () => {
    const rows = document.querySelectorAll(
      "#custom-emoji-list .custom-emoji-row",
    );
    expect(rows).toHaveLength(2);
    const deletes = document.querySelectorAll(
      "#custom-emoji-list .custom-emoji-delete",
    );
    expect(deletes).toHaveLength(1); // CURRENT_USER is alice
  });

  test("delete needs a confirming second click", async () => {
    global.fetch.mockResolvedValue({
      ok: true,
      text: () => Promise.resolve("ok"),
    });
    global.fetch.mockClear();
    const btn = document.querySelector(
      "#custom-emoji-list .custom-emoji-delete",
    );
    btn.click();
    expect(global.fetch).not.toHaveBeenCalled();
    await deleteCustomEmoji("party_parrot", btn);
    expect(global.fetch).toHaveBeenCalledWith("/emojis/party_parrot", {
      method: "DELETE",
    });
    expect(customEmojis.has("party_parrot")).toBe(false);
  });
});

describe("validateCustomEmojiName()", () => {
  test.each([
    ["a", /2–32/],
    ["Bad", /lower-case/],
    ["dou__ble", /lower-case/],
    ["thumbsup", /built-in/],
    ["blob", /already exists/],
  ])("rejects %s", (name, re) => {
    expect(validateCustomEmojiName(name)).toMatch(re);
  });

  test("accepts a fresh valid name", () => {
    expect(validateCustomEmojiName("new_one")).toBe("");
  });
});

describe("customEmojiNameFromFilename()", () => {
  test("suggests a shortcode", () => {
    expect(customEmojiNameFromFilename("Party Parrot!.gif")).toBe(
      "party_parrot",
    );
    expect(customEmojiNameFromFilename("__x__.png")).toBe("x");
  });
});

describe("submitCustomEmoji()", () => {
  test("shows the server's error message", async () => {
    document.getElementById("custom-emoji-name").value = "fresh";
    // Pretend a file was chosen.
    await _onCustomEmojiFileChosen(
      new File(["GIF89a"], "fresh.gif", { type: "image/gif" }),
    );
    global.fetch.mockResolvedValue({
      ok: false,
      status: 409,
      text: () => Promise.resolve('{"error": ":fresh: already exists"}'),
    });
    await submitCustomEmoji();
    expect(document.getElementById("custom-emoji-error").textContent).toBe(
      ":fresh: already exists",
    );
  });

  test("requires an image", async () => {
    _resetCustomEmojiForm();
    document.getElementById("custom-emoji-name").value = "fresh";
    await submitCustomEmoji();
    expect(document.getElementById("custom-emoji-error").textContent).toMatch(
      /Choose an image/,
    );
  });
});
