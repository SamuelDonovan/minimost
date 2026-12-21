// Bookmarks: the private counterpart to pins (chat-pins.js).
//
// A pin belongs to the channel and everyone in it sees it. A bookmark belongs
// to the user who set it, nobody else ever sees it, and one list spans every
// channel they can read. Because the two look alike, every surface here says
// "only you" in so many words, and the pin side says "everyone".
//
// As with pins, the server is the only source of truth: the POST's response, or
// the `bookmarks` SSE event (which also keeps the user's other tabs in step),
// hands back the whole list and applyBookmarks() repaints from it.
//
// Three surfaces render from that one payload:
//   * the topbar button with its count, shown only once something is saved,
//   * the dropdown panel listing each bookmark (click to jump to it), and
//   * a "Bookmarked · only you can see this" caption on the message itself.

let bookmarkedMessages = [];
// message id -> bookmark, for the per-message repaint.
let bookmarksById = new Map();

const BOOKMARK_MARKER_SVG =
  '<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10" fill="currentColor" viewBox="0 0 16 16" aria-hidden="true">' +
  '<path d="M2 2v13.5a.5.5 0 0 0 .74.439L8 13.069l5.26 2.87A.5.5 0 0 0 14 15.5V2a2 2 0 0 0-2-2H4a2 2 0 0 0-2 2z"/>' +
  "</svg>";

const bookmarksWrap = document.getElementById("topbar-bookmarks");
const bookmarksBtn = document.getElementById("bookmarks-btn");
const bookmarksCount = document.getElementById("bookmarks-count");
const bookmarksList = document.getElementById("bookmarks-list");

// ── Rendering ────────────────────────────────────────────────────────────────

// Hidden at zero, like the pins button: the per-message bookmark action is how
// the feature is found, and an empty list is nothing worth a topbar slot.
function _renderBookmarksButton() {
  if (!bookmarksBtn) return;
  const n = bookmarkedMessages.length;
  bookmarksBtn.style.display = n ? "" : "none";
  if (bookmarksCount) bookmarksCount.textContent = n ? String(n) : "";
  const label = `${n} ${n === 1 ? "bookmark" : "bookmarks"} — only you can see these`;
  bookmarksBtn.title = label;
  bookmarksBtn.setAttribute("aria-label", label);
}

// The sidebar's name for a channel ("# general", a DM partner, a private
// channel's name), since a bookmark can come from anywhere.
function _bookmarkChannelLabel(ch) {
  return globalThis._searchChannelLabel?.(ch) || ch;
}

function _bookmarkRowHtml(b) {
  return (
    `<div class="pin-item-meta">` +
    `<b>${escapeHtml(b.sender)}</b> in ${escapeHtml(_bookmarkChannelLabel(b.channel))} · saved ${savedItemWhen(b.bookmarked_ts)}` +
    `</div>` +
    `<div class="pin-item-text">${savedItemPreviewHtml(b)}</div>`
  );
}

function renderBookmarks() {
  if (!bookmarksList) return;
  bookmarksList.innerHTML = "";

  if (!bookmarkedMessages.length) {
    const empty = document.createElement("div");
    empty.className = "pins-empty";
    empty.textContent =
      "No bookmarks yet. Hover a message and click the bookmark to save it here — only you will see it.";
    bookmarksList.appendChild(empty);
    return;
  }

  bookmarkedMessages.forEach((b) => {
    const row = document.createElement("div");
    row.className = "pin-item bookmark-item";
    row.dataset.msgId = String(b.id);
    row.innerHTML = _bookmarkRowHtml(b);

    const remove = document.createElement("button");
    remove.className = "pin-item-unpin";
    remove.type = "button";
    remove.title = "Remove bookmark";
    remove.setAttribute(
      "aria-label",
      `Remove bookmark on message from ${b.sender}`,
    );
    remove.textContent = "×";
    remove.onclick = (e) => {
      // Keep the row's own jump handler out of it.
      e.stopPropagation();
      void toggleBookmark(b.id);
    };
    row.appendChild(remove);

    row.onclick = () => {
      closeBookmarksPanel();
      void revealMessage(b.channel, b.id, b.ts);
    };
    bookmarksList.appendChild(row);
  });
}

// Reflect the bookmarked state on loaded messages. Pass *nodes* to paint only a
// freshly rendered batch; with no argument every loaded message is re-checked.
function paintBookmarkMarkers(nodes = null) {
  const els = nodes || document.querySelectorAll("#chat .msg:not(.system-msg)");
  els.forEach((el) => {
    // The append path hands over its whole tail, which includes date dividers.
    if (!el.classList?.contains("msg")) return;
    const saved = bookmarksById.has(Number(el.id.replace("msg-", "")));
    el.classList.toggle("bookmarked", saved);
    setMsgCaption(
      el,
      "bookmark-marker",
      BOOKMARK_MARKER_SVG,
      saved ? "Bookmarked · only you can see this" : null,
      saved ? "Bookmarks are private — nobody else is told" : "",
    );
    const btn = el.querySelector(".bookmark-btn");
    if (btn) {
      btn.classList.toggle("active", saved);
      btn.title = saved
        ? "Remove bookmark"
        : "Bookmark (private, only you can see it)";
      btn.setAttribute("aria-pressed", String(saved));
    }
  });
}

// ── Server state ─────────────────────────────────────────────────────────────

// Entry point for the SSE `bookmarks` event, the first load and the toggle's own
// response. Not channel-scoped: the list is the same whichever channel is open.
function applyBookmarks(data) {
  bookmarkedMessages = Array.isArray(data) ? data : [];
  bookmarksById = new Map(bookmarkedMessages.map((b) => [b.id, b]));
  _renderBookmarksButton();
  paintBookmarkMarkers();
  // Only rebuild the list while it is on screen; the next open does it otherwise.
  if (bookmarksWrap?.classList.contains("open")) renderBookmarks();
  // The last bookmark just went away, taking the button with it.
  if (!bookmarkedMessages.length) closeBookmarksPanel();
}

// First paint after load. The SSE stream pushes every later change.
function refreshBookmarks() {
  return fetch("/bookmarks")
    .then((r) => (r.ok ? r.json() : null))
    .then((data) => {
      if (data) applyBookmarks(data);
    })
    .catch(() => {
      // Self-correcting: the stream pushes the list on the next change.
    });
}

function toggleBookmark(msgId) {
  const id = Number(msgId);
  return fetch(`/bookmark/${id}`, { method: "POST" })
    .then((r) => {
      if (r.status === 409) {
        showToast("You've reached the bookmark limit — remove one first");
        return null;
      }
      if (!r.ok) {
        showToast("Could not bookmark that message");
        return null;
      }
      return r.json();
    })
    .then((data) => {
      if (!data) return;
      const wasSaved = bookmarksById.has(id);
      applyBookmarks(data);
      showToast(
        wasSaved ? "Bookmark removed" : "Bookmarked — only you can see this",
        "success",
      );
    })
    .catch(() => showToast("Could not bookmark that message"));
}

// ── Panel ────────────────────────────────────────────────────────────────────

function openBookmarksPanel() {
  if (!bookmarksWrap || bookmarksWrap.classList.contains("open")) return;
  // One dropdown at a time: the two panels open from neighbouring buttons and
  // would otherwise stack on top of each other.
  globalThis.closePinsPanel?.();
  renderBookmarks();
  bookmarksWrap.classList.add("open");
  bookmarksBtn?.setAttribute("aria-expanded", "true");
}

function closeBookmarksPanel() {
  if (!bookmarksWrap?.classList.contains("open")) return;
  bookmarksWrap.classList.remove("open");
  bookmarksBtn?.setAttribute("aria-expanded", "false");
}

function toggleBookmarksPanel() {
  if (bookmarksWrap?.classList.contains("open")) closeBookmarksPanel();
  else openBookmarksPanel();
}

// Click anywhere outside closes the panel, matching the pins panel.
document.addEventListener("click", (e) => {
  if (!bookmarksWrap?.classList.contains("open")) return;
  if (!bookmarksWrap.contains(e.target)) closeBookmarksPanel();
});

document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") closeBookmarksPanel();
});

// Referenced from inline onclick handlers in chat.html, the visual-mode key
// handler in chat-search.js and the SSE binding in chat-events.js.
globalThis.toggleBookmark = toggleBookmark;
globalThis.toggleBookmarksPanel = toggleBookmarksPanel;
globalThis.applyBookmarks = applyBookmarks;
globalThis.refreshBookmarks = refreshBookmarks;
globalThis.paintBookmarkMarkers = paintBookmarkMarkers;
globalThis.closeBookmarksPanel = closeBookmarksPanel;
