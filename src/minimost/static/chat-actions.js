// Connects the chat page's markup to the functions behind it.
//
// The Content-Security-Policy forbids inline handlers (onclick="…") and inline
// styles (style="…"), so markup names what it wants in data attributes and this
// file acts on them. The names are looked up in the fixed lists below, never
// evaluated, so injected markup cannot run code of its own.
//
// Loaded after the page's markup and before every other chat script. The
// functions it calls are defined in those, hence the wrappers: each name is
// resolved when the button is clicked.

// ── Buttons in chat.html: data-on-click ───────────────────────────────────────

const CLICK_ACTIONS = new Map(
  Object.entries({
    acceptCall: () => acceptCall(),
    acceptPasteOffer: () => acceptPasteOffer(),
    addRoomMembers: () => addRoomMembers(),
    askLeaveChannel: () => askLeaveChannel(),
    askLeaveRoom: () => askLeaveRoom(),
    attachFile: () => fileInput.click(),
    cancelChangePassword: () => cancelChangePassword(),
    cancelDeleteConfirm: () => cancelDeleteConfirm(),
    cancelLeaveChannel: () => cancelLeaveChannel(),
    cancelLeaveRoom: () => cancelLeaveRoom(),
    cancelReply: () => cancelReply(),
    clearMyStatus: () => clearMyStatus(),
    closeAccount: () => closeAccount(),
    closeCreatePrivateChannel: () => closeCreatePrivateChannel(),
    closeCustomEmojiModal: () => closeCustomEmojiModal(),
    closeDmModal: () => closeDmModal(),
    closeMeetingPrompt: () => closeMeetingPrompt(),
    closeMeetingsModal: () => closeMeetingsModal(),
    closePollDialog: () => closePollDialog(),
    closeRenameChannel: () => closeRenameChannel(),
    closeRoomModal: () => closeRoomModal(),
    closeSettings: () => closeSettings(),
    closeShareViewer: () => closeShareViewer(),
    closeSidebar: () => closeSidebar(),
    closeStatusEditor: () => closeStatusEditor(),
    closeUsersModal: () => closeUsersModal(),
    confirmDelete: () => confirmDelete(),
    dismissWelcome: () => dismissWelcome(),
    cycleCallLayout: () => cycleCallLayout(),
    endCall: () => endCall(),
    hidePasteOffer: () => hidePasteOffer(),
    formatMsg: (event, el) => formatMsg(el.dataset.marker),
    joinActiveCall: () => joinActiveCall(),
    jumpToLatest: () => jumpToLatest(),
    leaveChannel: () => leaveChannel(),
    leaveRoom: () => leaveRoom(),
    openAccount: () => openAccount(),
    openCodeBlockPicker: (event) => openCodeBlockPicker(event),
    openCustomEmojiModal: (event) => openCustomEmojiModal(event),
    openEmojiPicker: (event) => openEmojiPicker(event),
    openHelpFromSidebar: () => {
      closeSidebar();
      openHelp();
    },
    openPalette: () => openPalette(),
    openPollDialog: () => openPollDialog(),
    openRenameChannel: () => openRenameChannel(),
    openScheduleMenu: (event) => openScheduleMenu(event),
    openSettings: () => openSettings(),
    openSettingsFromSidebar: () => {
      closeSidebar();
      openSettings();
    },
    openShareViewer: () => openShareViewer(),
    openStatusEditor: () => openStatusEditor(),
    openStatusEmojiPicker: (event) => openStatusEmojiPicker(event),
    openUsersModal: () => openUsersModal(),
    rejectCall: () => rejectCall(),
    saveMyStatus: () => saveMyStatus(),
    send: () => send(),
    setPresenceOverride: (event, el) =>
      setPresenceOverride(el.dataset.override),
    showChangePassword: () => showChangePassword(),
    showDeleteConfirm: (event, el) => showDeleteConfirm(el.dataset.mode),
    signOut: async () => {
      globalThis.forgetDrafts?.();
      await leaveCallAndShare();
      globalThis.location.assign("/logout");
    },
    startCall: () => startCall(),
    submitCustomEmoji: () => submitCustomEmoji(),
    submitCustomReminder: () => submitCustomReminder(),
    submitCustomSchedule: () => submitCustomSchedule(),
    toggleAudioMute: () => toggleAudioMute(),
    toggleBookmarksPanel: () => toggleBookmarksPanel(),
    toggleCallFullscreen: () => toggleCallFullscreen(),
    toggleCallInvitePanel: () => toggleCallInvitePanel(),
    toggleCallMinimized: () => toggleCallMinimized(),
    toggleNotifyMenu: () => toggleNotifyMenu(),
    togglePinsPanel: () => togglePinsPanel(),
    toggleScreenShare: () => toggleScreenShare(),
    toggleShareViewerFullscreen: () => toggleShareViewerFullscreen(),
    toggleSidebar: () => toggleSidebar(),
    toggleTopbarMore: () => toggleTopbarMore(),
    toggleStandaloneScreenShare: () => toggleStandaloneScreenShare(),
  }),
);

document.querySelectorAll("[data-on-click]").forEach((el) => {
  const action = CLICK_ACTIONS.get(el.dataset.onClick);
  if (action) el.addEventListener("click", (event) => action(event, el));
  else console.error("Unknown click action:", el.dataset.onClick);
});

document
  .getElementById("users-modal-search")
  ?.addEventListener("input", (e) => filterUsersModal(e.target.value));
document
  .getElementById("call-invite-search")
  ?.addEventListener("input", (e) => filterCallInviteList(e.target.value));
document
  .getElementById("delete-account-form")
  ?.addEventListener("submit", (e) => e.preventDefault());

// ── Controls inside messages: data-msg-action ─────────────────────────────────
// Messages come and go, so one listener serves them all. data-target-id holds
// the message the control acts on.

const MSG_ACTIONS = new Map(
  Object.entries({
    "copy-code": (event, el) => copyCodeBlock(el),
    "copy-line": (event, el) => void copyLineLink(el),
    edit: (event, el, id) => startEdit(id),
    jump: (event, el, id) =>
      document.getElementById(`msg-${id}`)
        ? scrollToMsg(id)
        : void openMessageLink(id),
    "open-channel": (event, el) => switchChannel(el.dataset.channel),
    menu: (event, el, id) => openMsgMenu(id, event),
    "poll-end": (event, el, id) => void endPoll(id, el),
    "poll-names": (event, el, id) => togglePollNames(id),
    "poll-vote": (event, el, id) => votePoll(id, Number(el.dataset.option)),
    react: (event, el, id) => openReactionPicker(id, event),
    reply: (event, el, id) => startReply(id),
    "toggle-reaction": (event, el, id) =>
      toggleReaction(id, el.dataset.reaction),
  }),
);

// In the capture phase, so an action that stops the event does so before the
// "click outside closes the menu" listeners on the document see it.
document.body.addEventListener(
  "click",
  (event) => {
    const el = event.target.closest?.("[data-msg-action]");
    const action = el && MSG_ACTIONS.get(el.dataset.msgAction);
    if (!action) return;
    // The menus anchor to currentTarget, which here would be <body>.
    const forEl = {
      target: event.target,
      currentTarget: el,
      stopPropagation: () => event.stopPropagation(),
      preventDefault: () => event.preventDefault(),
    };
    action(forEl, el, Number(el.dataset.targetId));
  },
  true,
);

// ── Images that fail to load: data-fallback ───────────────────────────────────
// "retention" swaps in the "file has expired" picture, "alt" the alt text.
// Error events do not bubble, so this listens in the capture phase too.

// Only a file that is gone has expired; a damaged one is still there to download.
async function _explainMissingImage(img) {
  const found = await fetch(img.src, { method: "HEAD" }).catch(() => null);
  if (found?.status === 404) img.src = "/static/retention.png";
  else
    img.replaceWith(
      "This picture can't be shown. Open it to download the file.",
    );
}

document.addEventListener(
  "error",
  (event) => {
    const img = event.target;
    const fallback = img.dataset?.fallback;
    if (!fallback) return;
    delete img.dataset.fallback; // once only, should the stand-in fail as well
    if (fallback === "retention") void _explainMissingImage(img);
    else if (fallback === "alt") img.replaceWith(img.alt);
  },
  true,
);

// ── Styles that depend on data ────────────────────────────────────────────────

// Colour the usernames in newly inserted markup. See .name-color in styles.css.
function paintNameColors(root) {
  root.querySelectorAll("[data-name-color]").forEach((el) => {
    el.style.setProperty("--name", el.dataset.nameColor);
  });
}

// Elements that start out hidden. The stylesheet hides them until this runs;
// from here on style.display alone decides, as the scripts that show and hide
// them expect.
document.querySelectorAll("[data-start-hidden]").forEach((el) => {
  el.style.display = "none";
  delete el.dataset.startHidden;
});
