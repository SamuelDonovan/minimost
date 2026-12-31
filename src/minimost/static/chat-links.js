// Jumping to a message, and links to one.
//
// A link such as https://chat.example.lan:6767/m/4812 names a message only by
// its ID. The server turns that into a channel and a timestamp, for whoever may
// read the message, and revealMessage() does the rest, as it does for search
// results, pins, bookmarks, mentions and reminders.

// ── Jumping to a message ─────────────────────────────────────────────────────
// Channels render a page at a time, so the message a search hit or a link
// points at is usually *not* on screen — anything older than the newest
// HISTORY_PAGE_SIZE messages has no element to scroll to. A jump therefore
// pulls in the history between here and there first.

// How long to wait for the incoming channel's first page to paint.
const JUMP_RENDER_TIMEOUT_MS = 8000;
// Let the reveal scroll settle before releasing the auto-scroll suppression, so
// the next render pass doesn't snap the list straight back to the bottom.
const JUMP_SETTLE_MS = 600;
// Ceiling on how much history one jump will page in: at HISTORY_PAGE_SIZE a
// page, about 2100 messages back. Bounded so a jump into the distant past can't
// walk a whole channel a page at a time.
const JUMP_MAX_PAGES = 20;
const JUMP_POLL_MS = 50;
const JUMP_FLASH_MS = 1200;
const _flashTimers = new WeakMap();

const JUMP_FAILED = "Couldn't reach that message.";
const JUMP_TOO_FAR = "That message is too far back to open.";
const JUMP_GONE = "Couldn't reach that message — it may have been deleted.";

// Scroll a loaded message into the middle of the list and flash it.
function scrollToMsg(msgId, behavior = "smooth") {
  const el = document.getElementById(`msg-${msgId}`);
  if (!el) return;
  stopFollowingBottom();
  el.scrollIntoView({ behavior, block: "center" });
  el.classList.add("jump-target");
  // Restarted, so an earlier jump here can't cut this flash short.
  clearTimeout(_flashTimers.get(el));
  _flashTimers.set(
    el,
    setTimeout(() => el.classList.remove("jump-target"), JUMP_FLASH_MS),
  );
}

// Poll *predicate* on a timer rather than requestAnimationFrame: frames stop in
// a backgrounded tab, and a jump left waiting on one would never finish — which
// stranded pendingJumpMsgId set, silently suppressing every scroll-to-bottom
// for the rest of the session.
function _waitUntil(predicate, timeoutMs) {
  return new Promise((resolve) => {
    const deadline = Date.now() + timeoutMs;
    const tick = () => {
      if (predicate()) return resolve(true);
      if (Date.now() >= deadline) return resolve(false);
      setTimeout(tick, JUMP_POLL_MS);
    };
    tick();
  });
}

// Page history backwards until the loaded window reaches back to *targetTs*.
// Returns what to tell the user if the message still isn't there afterwards.
async function _loadHistoryBackTo(targetTs, requestedChannel) {
  const reached = () => oldestLoadedTs !== null && oldestLoadedTs <= targetTs;
  for (let page = 0; page < JUMP_MAX_PAGES; page++) {
    // Scrolling may have started a load of its own, and loadOlderMessages()
    // does nothing while one is running.
    await _waitUntil(() => !loadingOlderHistory, JUMP_RENDER_TIMEOUT_MS);
    if (channel !== requestedChannel || reached() || !hasMoreHistory)
      return JUMP_GONE;
    const before = oldestLoadedTs;
    await loadOlderMessages();
    // It reports a failed request only to the console; the window not having
    // moved, with more still to load, is what gives it away.
    if (oldestLoadedTs === before && hasMoreHistory) return JUMP_FAILED;
  }
  return reached() || !hasMoreHistory ? JUMP_GONE : JUMP_TOO_FAR;
}

// Open *msgChannel*, bring message *msgId* on screen, and flash it. *ts* is the
// message's timestamp, which is what tells us how far back to load.
async function revealMessage(msgChannel, msgId, ts) {
  const present = () => document.getElementById(`msg-${msgId}`);
  // Claim the jump before switching: switchChannel() requests a scroll to the
  // bottom for the incoming channel, which would otherwise land on top of ours.
  globalThis.pendingJumpMsgId = msgId;
  try {
    switchChannel(msgChannel);
    // The first page is what sets oldestLoadedTs, and paging back needs it.
    await _waitUntil(
      () => channel !== msgChannel || present() || oldestLoadedTs !== null,
      JUMP_RENDER_TIMEOUT_MS,
    );
    if (channel !== msgChannel) return;

    let problem = JUMP_GONE;
    if (!present() && Number.isFinite(ts)) {
      problem = await _loadHistoryBackTo(ts, msgChannel);
      if (channel !== msgChannel) return;
    }

    if (present()) {
      // At once, not smoothly: a channel just opened is still at its top, which
      // sets off a load of older history, and holding the reading position when
      // that lands would cancel the animation far short of the message.
      scrollToMsg(msgId, "auto");
      await new Promise((r) => setTimeout(r, JUMP_SETTLE_MS));
    } else {
      showToast(problem);
    }
  } catch {
    // Say so, rather than leaving the jump to fail silently.
    showToast(JUMP_FAILED);
  } finally {
    if (globalThis.pendingJumpMsgId === msgId)
      globalThis.pendingJumpMsgId = null;
  }
}

// ── Links to a message ───────────────────────────────────────────────────────

// Whether the page was opened at an address that only works on this computer,
// which makes any link copied from it useless to everybody else.
function isLocalOnlyAddress() {
  return ["localhost", "127.0.0.1", "[::1]"].includes(
    globalThis.location.hostname,
  );
}

async function copyMessageLink(msgId, hash = "") {
  const link = `${globalThis.location.origin}/m/${msgId}${hash}`;
  try {
    await navigator.clipboard.writeText(link);
  } catch {
    showToast("Could not copy — clipboard unavailable");
    return;
  }
  if (isLocalOnlyAddress())
    showToast(
      `Link copied, but ${globalThis.location.hostname} only works on this computer`,
    );
  else showToast("Link copied", "success");
}

// ── Links to a line of code ──────────────────────────────────────────────────
// The part after "#" names the line, "#L12", and which code block it is in when
// that is not the message's first, "#b2L12". The server never sees it.

const _LINE_HASH = /^#(?:b(\d{1,3}))?L(\d{1,5})$/;

function copyLineLink(numberEl) {
  const msg = numberEl.closest(".msg");
  if (!msg) return; // one still waiting to be sent has no address
  const blocks = [...msg.querySelectorAll(".msg-code-block")];
  const block = blocks.indexOf(numberEl.closest(".msg-code-block")) + 1;
  const line = numberEl.dataset.line;
  const hash = block > 1 ? `#b${block}L${line}` : `#L${line}`;
  _markLine(numberEl);
  return copyMessageLink(msg.id.replace("msg-", ""), hash);
}

function _markLine(numberEl) {
  document.querySelector(".code-line-mark")?.remove();
  const mark = document.createElement("div");
  mark.className = "code-line-mark";
  mark.style.top = `${numberEl.offsetTop}px`;
  mark.style.height = `${numberEl.offsetHeight}px`;
  numberEl.closest(".msg-code-body").appendChild(mark);
}

// Show the line *hash* names in message *msgId*, once that is on screen.
function revealLine(msgId, hash) {
  const match = _LINE_HASH.exec(hash || "");
  const msg = match && document.getElementById(`msg-${msgId}`);
  if (!msg) return;
  const block = msg.querySelectorAll(".msg-code-block")[(match[1] || 1) - 1];
  const number = block?.querySelector(`[data-line="${match[2]}"]`);
  if (!number) return;
  const text = number.closest(".text");
  if (text?.classList.contains("collapsed")) toggleMsgCollapse(text);
  _markLine(number);
  number.scrollIntoView({ block: "center" });
}

// Go to the message a clicked link names.
async function openMessageLink(msgId, hash = "") {
  let target;
  try {
    const resp = await fetch(`/message/${msgId}/location`);
    target = await resp.json();
  } catch {
    showToast(JUMP_FAILED);
    return;
  }
  if (target.error) showToast(target.error);
  else {
    await revealMessage(target.channel, target.id, target.ts);
    revealLine(target.id, hash);
  }
}

// The conversation the page was opened on by a message link, or null when it
// should start as usual. Called once, at startup (chat-search.js).
//
// The address goes back to "/" either way, so that refreshing later does not
// jump back to an old message.
function takePendingMessage() {
  if (typeof PENDING_MESSAGE === "undefined" || !PENDING_MESSAGE) return null;
  const { hash } = globalThis.location;
  history.replaceState(null, "", "/");
  if (!PENDING_MESSAGE.error)
    return hash ? { ...PENDING_MESSAGE, hash } : PENDING_MESSAGE;
  showToast(PENDING_MESSAGE.error);
  return null;
}

// A link in a message to another message here opens in place. Anything asking
// for a new tab, and links to other servers, are left to the browser.
document.getElementById("chat")?.addEventListener("click", (e) => {
  if (e.button || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
  const link = e.target.closest?.("a[href]");
  if (link?.origin !== globalThis.location.origin) return;
  const match = /^\/m\/(\d+)$/.exec(link.pathname);
  if (!match) return;
  e.preventDefault();
  void openMessageLink(match[1], link.hash);
});
