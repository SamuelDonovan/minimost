// chat-notify.js
// ==============
// "Mark as unread".

// POST /mark_unread moves the user's read marker back to just before a
// message. Everything that reads the marker — sidebar badges, the Mentions
// list, the "New messages" line — then shows that message and the ones after
// it as unread.
//
// Opening a channel marks it read, and so does every message that arrives
// while it is on screen, which would undo this at once. So once the user
// marks something unread in the open channel, it is held unread until they
// leave it: switchChannel() clears the hold, and coming back reads it as usual.
let markReadHeldFor = null;

function markReadHeld() {
  return markReadHeldFor !== null && markReadHeldFor === channel;
}

function releaseMarkReadHold() {
  markReadHeldFor = null;
}

async function markUnread(msgId) {
  let res;
  try {
    res = await fetch(`/mark_unread/${msgId}`, { method: "POST" });
  } catch {
    res = null;
  }
  if (!res?.ok) {
    showToast("Couldn't mark that message unread");
    return;
  }
  const data = await res.json();
  if (data.channel === channel) {
    markReadHeldFor = channel;
    // Redraw the "New messages" line at the new boundary.
    if (typeof setUnreadBoundary === "function")
      setUnreadBoundary(data.last_read_ts);
  }
  // The push stream catches up on its own; refreshing now saves a beat.
  refreshChannels();
  refreshPrivateChannels();
  refreshDMs();
  refreshTotalUnreadCount();
  showToast("Marked unread from here", "success");
}

globalThis.markUnread = markUnread;
globalThis.markReadHeld = markReadHeld;
globalThis.releaseMarkReadHold = releaseMarkReadHold;
