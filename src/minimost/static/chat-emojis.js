// Custom emoji
//
// Workspace-wide images anyone can upload. In message text one is written as
// `:name:` and rendered as an <img>; as a reaction it is stored under that same
// `:name:` key, which can never collide with a built-in reaction name (those
// have no colons). The list starts from the page (INITIAL_CUSTOM_EMOJIS) so the
// first render already shows images, then stays current over the SSE stream's
// `custom_emojis` event.
//
// Loaded after chat-reactions.js: the picker items call its pickerReact() and
// insertEmoji().

// name -> { name, url, creator }
let customEmojis = new Map();
let _customEmojiListJson = "";

// Same shape the server enforces (chat.CUSTOM_EMOJI_NAME_RE).
const CUSTOM_EMOJI_NAME_RE = /^[a-z0-9]+(?:[_-][a-z0-9]+)*$/;
const _CUSTOM_EMOJI_CODE_RE =
  /:([a-z0-9]+(?:[_-][a-z0-9]+)*):(?![\p{L}\p{N}_])/gu;

// Uploaded stills larger than this are scaled down before upload; they are
// only ever drawn at text size.
const CUSTOM_EMOJI_MAX_PX = 128;

// The name inside a `:name:` reaction key, or null for a built-in reaction.
function customEmojiNameFromKey(key) {
  const m = /^:([a-z0-9_-]+):$/.exec(key || "");
  return m ? m[1] : null;
}

// <img> markup for a known custom emoji, or null. If the image later fails to
// load (deleted in the meantime) it falls back to its `:name:` alt text.
function customEmojiImgHtml(name) {
  const e = customEmojis.get(name);
  if (!e) return null;
  const code = `:${name}:`;
  return (
    `<img class="custom-emoji" src="${escapeHtml(e.url)}" alt="${code}"` +
    ` title="${code}" loading="lazy" data-fallback="alt">`
  );
}

// Common shortcodes from other chat apps that the built-in table (REACTIONS in
// chat-reactions.js) names differently or lacks. Only used to read `:name:` in
// text; reactions keep their own names.
const EMOJI_SHORTCODE_ALIASES = {
  100: "💯",
  confetti_ball: "🎊",
  cry: "😢",
  grin: "😁",
  heavy_check_mark: "✔️",
  joy: "😂",
  laughing: "😆",
  ok_hand: "👌",
  slightly_smiling_face: "🙂",
  smiley: "😃",
  sob: "😭",
  sparkles: "✨",
  thumbs_down: "👎",
  thumbs_up: "👍",
  white_check_mark: "✅",
  x: "❌",
};

// The emoji character a built-in `:name:` stands for, or null.
function builtinEmojiFor(name) {
  if (typeof _REACTION_BY_NAME !== "undefined" && _REACTION_BY_NAME.has(name)) {
    return _REACTION_BY_NAME.get(name).emoji;
  }
  return Object.hasOwn(EMOJI_SHORTCODE_ALIASES, name)
    ? EMOJI_SHORTCODE_ALIASES[name]
    : null;
}

// Every shortcode name the composer can complete, built-ins and aliases.
function builtinShortcodes() {
  const out = new Map();
  if (typeof REACTIONS !== "undefined") {
    for (const r of REACTIONS) out.set(r.name, r.emoji);
  }
  for (const [name, emoji] of Object.entries(EMOJI_SHORTCODE_ALIASES)) {
    if (!out.has(name)) out.set(name, emoji);
  }
  return out;
}

// Replace `:name:` with custom emoji images and built-in emoji characters in
// already-escaped HTML, skipping tag attributes and the inside of <code> and
// <a> elements so code samples and URLs stay literal.
function applyCustomEmojiImages(html) {
  if (!html.includes(":")) return html;
  // The text was HTML-escaped before this runs, so every "<" opens a real tag.
  let out = "";
  let i = 0;
  while (i < html.length) {
    const lt = html.indexOf("<", i);
    if (lt === -1) {
      out += _replaceCustomEmojiCodes(html.slice(i));
      break;
    }
    out += _replaceCustomEmojiCodes(html.slice(i, lt));
    const gt = html.indexOf(">", lt);
    if (gt === -1) {
      out += html.slice(lt);
      break;
    }
    let next = gt + 1;
    // Copy a whole <code>…</code> or <a>…</a> through untouched.
    const tag = /^<(code|a)[\s>]/.exec(html.slice(lt, next));
    if (tag) {
      const close = html.indexOf(`</${tag[1]}>`, next);
      if (close !== -1) next = close + tag[1].length + 3;
    }
    out += html.slice(lt, next);
    i = next;
  }
  return out;
}

// Whether the code at *at* is not part of a word or number: "root:x:0:0" and
// "10:49:45" hold no emoji. (Safari only learned lookbehind in 2023.)
function _standsAlone(text, at) {
  return !/[\p{L}\p{N}_]$/u.test(text.slice(Math.max(0, at - 2), at));
}

// A custom emoji wins over a built-in of the same name: someone uploaded it
// on purpose.
function _replaceCustomEmojiCodes(text) {
  return text.replace(_CUSTOM_EMOJI_CODE_RE, (code, name, at) => {
    if (!_standsAlone(text, at)) return code;
    return customEmojiImgHtml(name) || builtinEmojiFor(name) || code;
  });
}

// Remove every known `:name:` from plain text (used to spot emoji-only
// messages, which are shown large).
function stripCustomEmojiCodes(text) {
  return text.replace(_CUSTOM_EMOJI_CODE_RE, (code, name, at) => {
    const known = customEmojis.has(name) || builtinEmojiFor(name);
    return known && _standsAlone(text, at) ? "" : code;
  });
}

function _customPickerItem(e, className, onPick) {
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = `${className} custom-emoji-item`;
  btn.title = `:${e.name}:`;
  btn.dataset.name = e.name;
  btn.dataset.label = e.name.replaceAll(/[_-]/g, " ");
  const img = document.createElement("img");
  img.className = "custom-emoji";
  img.src = e.url;
  img.alt = `:${e.name}:`;
  img.loading = "lazy";
  btn.appendChild(img);
  btn.onclick = (ev) => {
    ev.stopPropagation();
    onPick(e.name);
  };
  return btn;
}

// Put the custom emoji at the end of both pickers, after the built-in set,
// replacing any from the previous list. The pickers' own search and
// Enter-to-pick cover them too, since they share the item class and data
// attributes.
function _renderCustomPickerItems() {
  const targets = [
    [
      "reaction-picker-grid",
      "reaction-picker-item",
      (name) => pickerReact(`:${name}:`),
    ],
    [
      "emoji-picker-grid",
      "emoji-picker-item",
      (name) => emojiPickerPick(`:${name}:`),
    ],
  ];
  for (const [gridId, className, onPick] of targets) {
    const grid = document.getElementById(gridId);
    if (!grid) continue;
    grid.querySelectorAll(".custom-emoji-item").forEach((el) => el.remove());
    const frag = document.createDocumentFragment();
    for (const e of customEmojis.values()) {
      frag.appendChild(_customPickerItem(e, className, onPick));
    }
    grid.append(frag);
  }
}

// SSE handler (and initial load). Only rebuilds when the list actually changed.
function applyCustomEmojis(list) {
  if (!Array.isArray(list)) return;
  const json = JSON.stringify(list);
  if (json === _customEmojiListJson) return;
  _customEmojiListJson = json;
  customEmojis = new Map(list.map((e) => [e.name, e]));
  _renderCustomPickerItems();
  _renderCustomEmojiList();
}

// ── Manage / upload modal ────────────────────────────────────────────────────

const customEmojiModal = document.getElementById("custom-emoji-modal");
let _customEmojiBlob = null;
let _customEmojiPreviewUrl = null;

function _setCustomEmojiError(msg) {
  const el = document.getElementById("custom-emoji-error");
  if (el) el.textContent = msg || "";
}

function _setCustomEmojiPreview(blob) {
  const preview = document.getElementById("custom-emoji-preview");
  if (_customEmojiPreviewUrl) URL.revokeObjectURL(_customEmojiPreviewUrl);
  _customEmojiPreviewUrl = null;
  if (!preview) return;
  preview.textContent = "";
  if (!blob) return;
  _customEmojiPreviewUrl = URL.createObjectURL(blob);
  const img = document.createElement("img");
  img.src = _customEmojiPreviewUrl;
  img.alt = "";
  preview.appendChild(img);
}

function _renderCustomEmojiList() {
  const list = document.getElementById("custom-emoji-list");
  if (!list) return;
  list.textContent = "";
  if (!customEmojis.size) {
    const empty = document.createElement("p");
    empty.className = "custom-emoji-empty";
    empty.textContent = "No custom emoji yet.";
    list.appendChild(empty);
    return;
  }
  for (const e of customEmojis.values()) {
    const row = document.createElement("div");
    row.className = "custom-emoji-row";
    const img = document.createElement("img");
    img.className = "custom-emoji";
    img.src = e.url;
    img.alt = "";
    img.loading = "lazy";
    const name = document.createElement("span");
    name.className = "custom-emoji-row-name";
    name.textContent = `:${e.name}:`;
    const by = document.createElement("span");
    by.className = "custom-emoji-row-by";
    by.textContent = e.creator;
    row.append(img, name, by);
    if (e.creator === CURRENT_USER) {
      const del = document.createElement("button");
      del.type = "button";
      del.className = "custom-emoji-delete";
      del.textContent = "Delete";
      del.setAttribute("aria-label", `Delete :${e.name}:`);
      del.onclick = () => deleteCustomEmoji(e.name, del);
      row.appendChild(del);
    }
    list.appendChild(row);
  }
}

function openCustomEmojiModal(event) {
  event?.stopPropagation();
  if (typeof closeReactionPicker === "function") closeReactionPicker();
  if (typeof closeEmojiPicker === "function") closeEmojiPicker();
  _resetCustomEmojiForm();
  _renderCustomEmojiList();
  openModal(customEmojiModal, {
    focus: document.getElementById("custom-emoji-name"),
  });
}

function closeCustomEmojiModal() {
  closeModal(customEmojiModal);
  _resetCustomEmojiForm();
}

function _resetCustomEmojiForm() {
  _customEmojiBlob = null;
  _setCustomEmojiPreview(null);
  _setCustomEmojiError("");
  const name = document.getElementById("custom-emoji-name");
  const file = document.getElementById("custom-emoji-file");
  if (name) name.value = "";
  if (file) file.value = "";
}

// Suggest a shortcode from a filename: "Party Parrot.gif" -> "party_parrot".
function customEmojiNameFromFilename(filename = "") {
  const dot = filename.lastIndexOf(".");
  const base = dot > 0 ? filename.slice(0, dot) : filename;
  return base
    .toLowerCase()
    .split(/[^a-z0-9]/)
    .filter(Boolean)
    .join("_")
    .slice(0, 32)
    .replace(/_$/, "");
}

// Scale a still image down to CUSTOM_EMOJI_MAX_PX on its longest side,
// keeping transparency (PNG). Animated formats are left alone: a canvas would
// keep only the first frame.
function _shrinkCustomEmoji(file) {
  if (file.type === "image/gif" || file.type === "image/webp") {
    return Promise.resolve(file);
  }
  return new Promise((resolve) => {
    const url = URL.createObjectURL(file);
    const img = new Image();
    img.onload = () => {
      URL.revokeObjectURL(url);
      const scale = Math.min(
        1,
        CUSTOM_EMOJI_MAX_PX / Math.max(img.naturalWidth, img.naturalHeight),
      );
      if (scale >= 1) {
        resolve(file);
        return;
      }
      const canvas = document.createElement("canvas");
      canvas.width = Math.max(1, Math.round(img.naturalWidth * scale));
      canvas.height = Math.max(1, Math.round(img.naturalHeight * scale));
      canvas.getContext("2d").drawImage(img, 0, 0, canvas.width, canvas.height);
      canvas.toBlob((blob) => resolve(blob || file), "image/png");
    };
    img.onerror = () => {
      URL.revokeObjectURL(url);
      resolve(file);
    };
    img.src = url;
  });
}

async function _onCustomEmojiFileChosen(file) {
  _setCustomEmojiError("");
  if (!file) {
    _customEmojiBlob = null;
    _setCustomEmojiPreview(null);
    return;
  }
  const nameInput = document.getElementById("custom-emoji-name");
  if (nameInput && !nameInput.value.trim()) {
    nameInput.value = customEmojiNameFromFilename(file.name);
  }
  _customEmojiBlob = await _shrinkCustomEmoji(file);
  _setCustomEmojiPreview(_customEmojiBlob);
}

// Client-side check mirroring the server's, so most mistakes are caught
// before an upload. Returns an error message or "".
function validateCustomEmojiName(name) {
  if (name.length < 2 || name.length > 32)
    return "Name must be 2–32 characters.";
  if (!CUSTOM_EMOJI_NAME_RE.test(name)) {
    return "Use lower-case letters and digits, with single _ or - between them.";
  }
  if (typeof REACTION_EMOJI !== "undefined" && name in REACTION_EMOJI) {
    return "That name is already a built-in emoji.";
  }
  if (customEmojis.has(name)) return `:${name}: already exists.`;
  return "";
}

async function submitCustomEmoji() {
  const nameInput = document.getElementById("custom-emoji-name");
  const name = (nameInput?.value || "")
    .trim()
    .replaceAll(":", "")
    .toLowerCase();
  const err = validateCustomEmojiName(name);
  if (err) {
    _setCustomEmojiError(err);
    nameInput?.focus();
    return;
  }
  if (!_customEmojiBlob) {
    _setCustomEmojiError("Choose an image.");
    return;
  }
  const btn = document.getElementById("custom-emoji-submit-btn");
  if (btn) btn.disabled = true;
  try {
    const fd = new FormData();
    fd.append("name", name);
    fd.append("image", _customEmojiBlob, _customEmojiBlob.name || "emoji.png");
    const res = await fetch("/emojis", { method: "POST", body: fd });
    if (!res.ok) {
      // Validation errors are JSON {error}; the rate limiter sends plain text.
      const text = await res.text();
      let msg = text || `Upload failed (${res.status}).`;
      try {
        msg = JSON.parse(text).error || msg;
      } catch {
        /* plain-text body */
      }
      _setCustomEmojiError(msg);
      return;
    }
    const added = await res.json();
    // Show it right away; the SSE push will confirm the same list shortly.
    applyCustomEmojis(
      [...customEmojis.values(), added].sort((a, b) =>
        a.name < b.name ? -1 : Number(a.name > b.name),
      ),
    );
    _resetCustomEmojiForm();
    showToast(`Added :${added.name}:`, "success");
  } catch (e) {
    console.error("Custom emoji upload error:", e);
    _setCustomEmojiError("Upload failed.");
  } finally {
    if (btn) btn.disabled = false;
  }
}

// Two clicks to delete, matching the in-place confirms used elsewhere rather
// than a native confirm() dialog.
async function deleteCustomEmoji(name, btn) {
  if (btn && btn.dataset.confirm !== "1") {
    btn.dataset.confirm = "1";
    btn.textContent = "Confirm";
    btn.classList.add("confirm");
    return;
  }
  const res = await fetch(`/emojis/${encodeURIComponent(name)}`, {
    method: "DELETE",
  });
  if (!res.ok) {
    showToast((await res.text()) || "Could not delete emoji");
    return;
  }
  applyCustomEmojis([...customEmojis.values()].filter((e) => e.name !== name));
}

(function initCustomEmojis() {
  if (customEmojiModal) {
    customEmojiModal.addEventListener("click", (e) => {
      if (e.target === customEmojiModal) closeCustomEmojiModal();
    });
    customEmojiModal.addEventListener("keydown", (e) => {
      if (e.key === "Escape") closeCustomEmojiModal();
    });
  }
  document
    .getElementById("custom-emoji-file")
    ?.addEventListener("change", (e) =>
      _onCustomEmojiFileChosen(e.target.files?.[0]),
    );
  document
    .getElementById("custom-emoji-name")
    ?.addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        void submitCustomEmoji();
      }
    });
  if (typeof INITIAL_CUSTOM_EMOJIS !== "undefined") {
    applyCustomEmojis(INITIAL_CUSTOM_EMOJIS);
  }
})();

// ── Bundled emoji font ───────────────────────────────────────────────────────
// Browsers fetch it once an emoji needs it, but Chrome leaves the emoji already
// on screen as empty boxes when it arrives. The class makes it draw them again
// (see styles.css).
document.fonts?.addEventListener("loadingdone", (e) => {
  if (e.fontfaces.some((f) => f.family.includes("MiniMost Emoji"))) {
    document.documentElement.classList.add("emoji-font-loaded");
  }
});
