// Server-Sent Events client.
//
// One long-lived EventSource connection replaces the dozen interval pollers the
// app used to run. The server (minimost.events) holds GET /events open and
// pushes a named event whenever the relevant shared state changes; each handler
// below hands the payload to the very same render function the old poller used,
// so the UI behaviour is unchanged — only the transport differs.
//
// The stream is scoped to the open channel for message/typing/read-receipt/
// screen-share events, so connectEvents() is re-invoked on every channel switch
// to re-point it. The browser's native EventSource reconnects automatically
// after a dropped connection or the server's periodic stream recycle.

let _eventSource = null;

// ── Connection status ───────────────────────────────────────────────────────
// EventSource reconnects silently, which is the right transport behaviour but
// the wrong user experience: a server that has gone down looks identical to a
// channel where nobody is talking. The banner is only raised once a reconnect
// has actually failed to land, so the server's routine stream recycle — which
// briefly trips onerror every few minutes — never flashes it.
//
// The grace comfortably clears the server's `retry: 3000`, so an ordinary
// recycle reconnects well inside it. The instant case is covered separately by
// the browser's own `offline` event, which needs no waiting.
const _RECONNECT_GRACE_MS = 8000;
let _connGraceTimer = null;

function _setConnectionBanner(down) {
  const banner = document.getElementById("connection-banner");
  if (banner) banner.hidden = !down;
}

// Call when a frame arrives or the stream opens: the link is demonstrably up.
function _markConnected() {
  clearTimeout(_connGraceTimer);
  _connGraceTimer = null;
  _setConnectionBanner(false);
}

// Call when the stream errors. Waits out the grace period before complaining,
// so only an outage the user could actually notice raises the banner.
function _markMaybeDisconnected() {
  if (_connGraceTimer) return;
  _connGraceTimer = setTimeout(() => {
    _connGraceTimer = null;
    _setConnectionBanner(true);
  }, _RECONNECT_GRACE_MS);
}

// The browser knowing it is offline is immediate and certain — no grace needed.
globalThis.addEventListener?.("offline", () => {
  clearTimeout(_connGraceTimer);
  _connGraceTimer = null;
  _setConnectionBanner(true);
});
globalThis.addEventListener?.("online", () => {
  // Don't clear the banner yet: being back on a network is not the same as the
  // server answering. Re-open the stream and let its onopen confirm.
  connectEvents();
});

// Parse an event payload and forward it to a render function, swallowing a
// malformed frame rather than letting it throw out of the event loop.
function _bindEvent(es, name, handler) {
  es.addEventListener(name, (e) => {
    // Any frame at all proves the stream is alive, even one that fails to
    // parse — that is a payload problem, not a connectivity one.
    _markConnected();
    let data;
    try {
      data = JSON.parse(e.data);
    } catch {
      return;
    }
    handler(data);
  });
}

// How long to wait before checking whether this browser is still signed in,
// so the response to a password change made in another tab here has time to
// land and re-issue the cookie first (see _onSessionEnded).
const _SESSION_RECHECK_DELAY_MS = 1000;

// The stream ended because the session it was opened with was revoked: the
// user signed out everywhere, or their password was changed or reset.
//
// That is not always the end for this tab. A password change in another tab of
// this same browser keeps that browser signed in — its response re-issues the
// shared cookie — while still revoking the session this stream was opened
// under. So check the current cookie against a passive endpoint (one that does
// not count as activity for the idle timeout): still signed in means reconnect;
// sent to the login page means the session really is over.
async function _onSessionEnded() {
  closeEvents();
  await new Promise((resolve) =>
    setTimeout(resolve, _SESSION_RECHECK_DELAY_MS),
  );
  let resp;
  try {
    resp = await fetch("/unread_count");
  } catch {
    // Unreachable server: reconnecting retries, and shows the offline banner.
    connectEvents();
    return;
  }
  if (resp.ok && !resp.redirected) {
    connectEvents();
    return;
  }
  globalThis.forgetDrafts?.();
  globalThis.location.href = "/login?logged_out=revoked";
}

// ── Sharing connections between tabs ────────────────────────────────────────
// Over HTTP/1.1 a browser opens at most six connections to one server, for all
// its tabs together, and each open stream keeps one for good. Six tabs used to
// leave none over: a seventh never loaded, and sending hung in all of them.
//
// So the tabs share a few places, each a Web Lock, which the browser gives up
// by itself when a tab closes or crashes. A tab keeps its place while in the
// background, as it is what makes the sounds and notifications. Once they are
// all taken, a tab being looked at asks those in the background for theirs, and
// a background tab without one waits: it catches up when it is next opened, and
// the tabs that do have a place still notify. If every place is taken by a tab
// in view, one more asks the server for news every few seconds.
const _STREAM_PLACES = 4;
const _PLACE_REPLY_MS = 250; // for a background tab to give its place up
const _PLACE_RETRY_MS = 5000;
const _sharesPlaces =
  typeof BroadcastChannel !== "undefined" && !!navigator.locks;
const _placeChannel = _sharesPlaces
  ? new BroadcastChannel("minimost-stream-places")
  : null;
let _place = null; // {index, release} while this tab has one
let _placeTimer = null;
let _findingPlace = false;

const _inView = () => document.visibilityState === "visible";

// Take place *index* if it is free. Resolves to whether it was.
function _takePlace(index) {
  return new Promise((resolve) => {
    navigator.locks
      .request(
        `minimost-stream-${index}`,
        { ifAvailable: true },
        (lock) =>
          // The lock is held until the promise returned here settles.
          lock &&
          new Promise((release) => {
            _place = { index, release };
            resolve(true);
          }),
      )
      .then(() => resolve(false))
      .catch(() => resolve(false));
  });
}

async function _findPlace() {
  for (let i = 0; i < _STREAM_PLACES; i++) {
    if (await _takePlace(i)) return true;
  }
  for (let i = 0; i < _STREAM_PLACES && _inView(); i++) {
    _placeChannel.postMessage({ wanted: i });
    await new Promise((resolve) => setTimeout(resolve, _PLACE_REPLY_MS));
    if (await _takePlace(i)) return true;
  }
  return false;
}

// Connect once there is a place, and keep looking until there is.
async function _connectWhenPlaced() {
  clearTimeout(_placeTimer);
  if (_findingPlace) return;
  _findingPlace = true;
  const found = await _findPlace().finally(() => {
    _findingPlace = false;
  });
  if (found) {
    connectEvents();
    return;
  }
  if (_inView()) _fetchNews();
  _placeTimer = setTimeout(_connectWhenPlaced, _PLACE_RETRY_MS);
}

// What matters most of what the stream would have brought.
function _fetchNews() {
  void fetchMessages();
  refreshChannels();
  refreshPrivateChannels();
  refreshDMs();
  refreshTotalUnreadCount();
}

// Another tab is being looked at and has no place. Give it ours if we are in
// the background, unless a call is going on here.
_placeChannel?.addEventListener("message", ({ data }) => {
  if (data.wanted !== _place?.index || _inView() || activeCallId) return;
  closeEvents();
  clearTimeout(_connGraceTimer);
  _connGraceTimer = null;
  _place.release();
  _place = null;
  _placeTimer = setTimeout(_connectWhenPlaced, _PLACE_RETRY_MS);
});

document.addEventListener("visibilitychange", () => {
  if (_sharesPlaces && !_place && _placeTimer && _inView()) {
    void _connectWhenPlaced();
  }
});

function connectEvents() {
  // Ancient browsers without EventSource keep working via the one-shot loads in
  // switchChannel/loadSidebar; they just won't receive live push updates.
  if (typeof EventSource === "undefined") return;

  closeEvents();
  if (_sharesPlaces && !_place) {
    void _connectWhenPlaced();
    return;
  }

  // Capture the channel this stream is opened for; message events render only
  // into it, so a late frame after a channel switch is dropped by applyMessages.
  const streamChannel = channel;
  const params = new URLSearchParams({
    channel: streamChannel || "",
    after: String(lastTs || 0),
  });
  const es = new EventSource(`/events?${params.toString()}`);
  _eventSource = es;

  // Channel-scoped events.
  _bindEvent(es, "messages", (d) => applyMessages(d, streamChannel));
  _bindEvent(es, "typing", applyTyping);
  _bindEvent(es, "read_receipts", applyReadReceipts);
  _bindEvent(es, "pins", (d) => applyPins(d, streamChannel));
  _bindEvent(es, "screenshares", applyScreenShares);
  _bindEvent(es, "active_call", applyActiveCall);

  // Global events, independent of the open channel.
  _bindEvent(es, "online_users", applyOnlineUsers);
  _bindEvent(es, "dms", applyDMs);
  _bindEvent(es, "channel_unreads", applyChannelUnreads);
  _bindEvent(es, "private_channels", applyPrivateChannels);
  _bindEvent(es, "mentions", applyMentions);
  _bindEvent(es, "bookmarks", applyBookmarks);
  _bindEvent(es, "reminders", applyReminders);
  _bindEvent(es, "scheduled", applyScheduled);
  _bindEvent(es, "unread_count", applyUnreadCount);
  _bindEvent(es, "custom_emojis", applyCustomEmojis);
  _bindEvent(es, "preferences", applyPreferences);
  _bindEvent(es, "rooms", applyRooms);
  _bindEvent(es, "incoming_calls", applyIncomingCalls);
  _bindEvent(es, "users", applyUsers);
  _bindEvent(es, "user_statuses", applyUserStatuses);
  _bindEvent(es, "profiles", applyProfiles);

  _bindEvent(es, "session_ended", _onSessionEnded);

  es.onopen = () => {
    _markConnected();
    void globalThis.flushOutbox?.();
  };

  es.onerror = () => {
    if (_eventSource === es) _markMaybeDisconnected();
    // A normal stream end (the server recycles each stream every few minutes)
    // leaves readyState === CONNECTING and EventSource reconnects on its own
    // using the server-sent `retry:` interval. Only a hard CLOSED state needs a
    // manual re-open, and only if this is still the active stream.
    if (es.readyState === EventSource.CLOSED && _eventSource === es) {
      _eventSource = null;
      setTimeout(connectEvents, 3000);
    }
  };
}

function closeEvents() {
  if (_eventSource) {
    _eventSource.close();
    _eventSource = null;
  }
}

// Expose globals for the inline switchChannel handler in chat.html.
globalThis.connectEvents = connectEvents;
globalThis.closeEvents = closeEvents;
