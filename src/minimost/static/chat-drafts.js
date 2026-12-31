// Drafts that survive a reload, and the conversation to come back to.
//
// chat.html keeps each conversation's unsent text in `channelDrafts`; this file
// mirrors the text to localStorage so a reload, a crash or a closed tab does
// not lose it. Attachments cannot be stored there and are not kept.
//
// Everything is stored under the account's name, and removed when the user
// signs out: the next person at a shared computer should not find it.

const _DRAFTS_KEY = `minimost:drafts:${CURRENT_USER}`;
const _LAST_CHANNEL_KEY = `minimost:last-channel:${CURRENT_USER}`;
const _RECENT_KEY = `minimost:recent:${CURRENT_USER}`;
const _RECENT_MAX = 20;
const _OUTBOX_KEY = `minimost:outbox:${CURRENT_USER}`;
const _DRAFT_SAVE_DELAY_MS = 300;

// Read a JSON value, or *fallback* if it is missing, corrupt, or storage is
// unavailable (some browsers throw on access in private windows).
function readStored(key, fallback) {
  try {
    return JSON.parse(localStorage.getItem(key)) ?? fallback;
  } catch {
    return fallback;
  }
}

function writeStored(key, value) {
  try {
    localStorage.setItem(key, JSON.stringify(value));
  } catch {
    // Full or unavailable: drafts still work, they just end with the page.
  }
}

// Mirror one conversation's draft. Only that entry is rewritten, so two tabs
// writing in different conversations do not erase each other's drafts.
function storeDraft(ch) {
  const stored = readStored(_DRAFTS_KEY, {});
  const draft = channelDrafts.get(ch);
  if (draft?.text) stored[ch] = { text: draft.text, replyId: draft.replyId };
  else if (ch in stored) delete stored[ch];
  else return;
  writeStored(_DRAFTS_KEY, stored);
}

let _draftTimer = null;

// Save what is in the composer once the typing pauses.
function scheduleDraftSave() {
  clearTimeout(_draftTimer);
  _draftTimer = setTimeout(saveDraftNow, _DRAFT_SAVE_DELAY_MS);
}

function saveDraftNow() {
  clearTimeout(_draftTimer);
  _draftTimer = null;
  saveDraft(channel);
}

function rememberChannel(ch) {
  writeStored(_LAST_CHANNEL_KEY, ch);
  const recent = [ch, ...recentChannels().filter((c) => c !== ch)];
  writeStored(_RECENT_KEY, recent.slice(0, _RECENT_MAX));
}

// Conversations opened lately, newest first, for the Ctrl+K list.
function recentChannels() {
  const recent = readStored(_RECENT_KEY, []);
  return Array.isArray(recent) ? recent : [];
}

function lastChannel() {
  const ch = readStored(_LAST_CHANNEL_KEY, null);
  return typeof ch === "string" ? ch : null;
}

function forgetDrafts() {
  clearTimeout(_draftTimer);
  // The page is about to go away, which would save the draft again.
  removeEventListener("pagehide", saveDraftNow);
  for (const key of [
    _DRAFTS_KEY,
    _LAST_CHANNEL_KEY,
    _RECENT_KEY,
    _OUTBOX_KEY,
  ]) {
    try {
      localStorage.removeItem(key);
    } catch {
      // Storage unavailable, so there was nothing stored.
    }
  }
}

(function initDrafts() {
  for (const [ch, d] of Object.entries(readStored(_DRAFTS_KEY, {}))) {
    if (typeof d?.text !== "string") continue;
    channelDrafts.set(ch, {
      text: d.text,
      files: [],
      replyId: d.replyId ?? null,
    });
  }
  addEventListener("pagehide", saveDraftNow);
  document
    .getElementById("logout-everywhere-btn")
    ?.closest("form")
    ?.addEventListener("submit", forgetDrafts);
})();

globalThis.storeDraft = storeDraft;
globalThis.scheduleDraftSave = scheduleDraftSave;
globalThis.saveDraftNow = saveDraftNow;
globalThis.rememberChannel = rememberChannel;
globalThis.lastChannel = lastChannel;
globalThis.recentChannels = recentChannels;
globalThis.forgetDrafts = forgetDrafts;
