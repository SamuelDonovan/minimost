// Emoji shortcode autocomplete
//
// Typing `:` and two or more letters in the composer opens a list of matching
// emoji, built-in (chat-reactions.js, plus the aliases in chat-emojis.js) and
// custom. Picking one puts the emoji itself in the message, or `:name:` for a
// custom emoji, which only exists as an image. A shortcode typed out in full
// renders as its emoji anyway (applyCustomEmojiImages), so the list is a
// shortcut rather than the only way in.
//
// Loaded after chat-emojis.js and chat-search.js: it uses builtinShortcodes(),
// customEmojis, customEmojiImgHtml() and escapeHtml().

const shortcodeBox = document.getElementById("emoji-suggestions");
const SHORTCODE_MIN_CHARS = 2;
const SHORTCODE_MAX_RESULTS = 8;

let shortcodeMatches = []; // [{ name, emoji, custom }]
let shortcodeIndex = -1;
let shortcodeStart = -1; // caret offset of the ':' being completed

function hideShortcodes() {
  shortcodeBox.style.display = "none";
  shortcodeMatches = [];
  shortcodeIndex = -1;
  shortcodeStart = -1;
}

// The `:query` before the caret, if any. Like a mention it starts a word, so
// times ("10:30") and URLs ("https://") never open the list.
function activeShortcodeToken() {
  const caret = msgBox.selectionStart;
  if (caret !== msgBox.selectionEnd) return null;
  const before = msgBox.value.slice(0, caret);
  const m = /(?:^|\s):([a-z0-9_+-]*)$/i.exec(before);
  if (!m || m[1].length < SHORTCODE_MIN_CHARS) return null;
  return { start: caret - m[1].length - 1, query: m[1].toLowerCase() };
}

// Names starting with the query first, then names containing it, shortest
// first within each, so ":sm" offers "smile" before "smirk_cat". A built-in
// emoji appears once, under its best-matching name, even when it has aliases
// (":thumbsup:" and ":thumbs_up:").
function rankShortcodes(query) {
  const all = [];
  if (typeof customEmojis !== "undefined") {
    for (const name of customEmojis.keys()) {
      all.push({ name, emoji: null, custom: true });
    }
  }
  for (const [name, emoji] of builtinShortcodes()) {
    if (!all.some((e) => e.name === name))
      all.push({ name, emoji, custom: false });
  }
  const rank = (name) => {
    if (name.startsWith(query)) return 0;
    if (name.split(/[_-]/).some((w) => w.startsWith(query))) return 1;
    return name.includes(query) ? 2 : -1;
  };
  const seen = new Set();
  return all
    .map((e) => ({ e, r: rank(e.name) }))
    .filter(({ r }) => r >= 0)
    .sort((a, b) => a.r - b.r || a.e.name.length - b.e.name.length)
    .filter(({ e }) => {
      if (e.custom) return true;
      if (seen.has(e.emoji)) return false;
      seen.add(e.emoji);
      return true;
    })
    .slice(0, SHORTCODE_MAX_RESULTS)
    .map(({ e }) => e);
}

function _updateShortcodeHighlight() {
  Array.from(shortcodeBox.children).forEach((el, i) => {
    el.classList.toggle("active", i === shortcodeIndex);
    if (i === shortcodeIndex) el.scrollIntoView({ block: "nearest" });
  });
}

function refreshShortcodes() {
  const token = activeShortcodeToken();
  if (!token) {
    hideShortcodes();
    return;
  }
  shortcodeMatches = rankShortcodes(token.query);
  if (!shortcodeMatches.length) {
    hideShortcodes();
    return;
  }
  shortcodeStart = token.start;
  shortcodeBox.innerHTML = "";
  shortcodeMatches.forEach((e, idx) => {
    const row = document.createElement("div");
    row.className = "autocomplete-suggestion shortcode-suggestion";
    const glyph = document.createElement("span");
    glyph.className = "shortcode-glyph";
    if (e.custom) glyph.innerHTML = customEmojiImgHtml(e.name) || "";
    else glyph.textContent = e.emoji;
    const label = document.createElement("span");
    label.textContent = `:${e.name}:`;
    row.append(glyph, label);
    row.onmousedown = (ev) => {
      ev.preventDefault(); // keep focus in the textarea
      acceptShortcode(idx);
    };
    shortcodeBox.appendChild(row);
  });
  shortcodeIndex = 0;
  _updateShortcodeHighlight();
  shortcodeBox.style.display = "block";
}

// Swap the `:query` under the caret for the emoji and a trailing space.
function acceptShortcode(idx) {
  const e = shortcodeMatches[idx];
  if (!e || shortcodeStart < 0) return;
  const caret = msgBox.selectionStart;
  const before = msgBox.value.slice(0, shortcodeStart);
  const after = msgBox.value.slice(caret);
  const insert = (e.custom ? `:${e.name}:` : e.emoji) + " ";
  msgBox.value = before + insert + after;
  const pos = before.length + insert.length;
  msgBox.setSelectionRange(pos, pos);
  hideShortcodes();
  if (typeof recordEmojiUse === "function" && !e.custom) recordEmojiUse(e.name);
  updateSendState();
  msgBox.focus();
}

msgBox.addEventListener("input", refreshShortcodes);
msgBox.addEventListener("click", refreshShortcodes);
msgBox.addEventListener("blur", () => setTimeout(hideShortcodes, 100));

// Capture phase, so it runs before send-on-Enter, as the @mention list does.
msgBox.addEventListener(
  "keydown",
  (e) => {
    if (shortcodeBox.style.display !== "block" || !shortcodeMatches.length) {
      return;
    }
    const n = shortcodeMatches.length;
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      shortcodeIndex =
        (shortcodeIndex + (e.key === "ArrowDown" ? 1 : n - 1)) % n;
      _updateShortcodeHighlight();
    } else if (e.key === "Enter" || e.key === "Tab") {
      acceptShortcode(Math.max(shortcodeIndex, 0));
    } else if (e.key === "Escape") {
      hideShortcodes();
    } else {
      return;
    }
    e.preventDefault();
    e.stopPropagation();
  },
  true,
);
