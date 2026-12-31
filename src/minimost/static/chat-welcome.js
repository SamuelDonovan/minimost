// The checklist a new account starts with.
//
// The server gives each new account the list of steps to do as its "welcome"
// preference (chat.start_welcome). A step is taken off once it is done, and the
// card goes away when none are left or it is dismissed. Older accounts have no
// such preference and never see it.

const welcomeCard = document.getElementById("welcome-card");

// Must match WELCOME_STEPS in chat.py.
const WELCOME_STEPS = [
  {
    id: "photo",
    label: "Add a photo",
    why: "so people recognize your messages",
    run: () => openAccount(),
    done: () => globalThis.usersWithAvatars?.has(CURRENT_USER),
  },
  {
    id: "notifications",
    label: "Turn on notifications",
    why: "to hear about messages while you do something else",
    run: () => void _askForNotifications(),
    done: () => _notificationsSettled(),
  },
  {
    id: "hello",
    label: "Say hello",
    why: "everyone here can see it",
    run: () => _startHello(),
  },
  {
    id: "jump",
    label: globalThis.matchMedia?.("(pointer: coarse)").matches
      ? "Try “Jump to…”"
      : "Press Ctrl+K",
    why: "to jump to any person, channel or setting",
    run: () => openPalette(),
  },
];

let _welcomeLeft = null; // ids still to do, or null when there is no checklist

// Steps that can't be done here are left out, not shown as done.
function _welcomeSteps() {
  const blocked =
    !("Notification" in globalThis) ||
    !globalThis.isSecureContext ||
    Notification.permission === "denied";
  return WELCOME_STEPS.filter((s) => s.id !== "notifications" || !blocked);
}

// Nothing left to ask: already answered, or not possible (the browser only
// allows notifications on HTTPS pages).
function _notificationsSettled() {
  return (
    !("Notification" in globalThis) ||
    !globalThis.isSecureContext ||
    Notification.permission !== "default"
  );
}

async function _askForNotifications() {
  if (!_notificationsSettled()) await Notification.requestPermission();
  welcomeStepDone("notifications");
}

function _startHello() {
  switchChannel(PUBLIC_CHANNELS[0]);
  if (!msgBox.value) msgBox.value = `Hi everyone, I'm ${CURRENT_USER} 👋`;
  updateSendState();
  focusMessageInput();
}

// True while the checklist still has *step* to offer. chat-sidebar.js then
// leaves asking about notifications to it: a prompt that says why does better
// than one that appears at the first click.
function welcomePending(step) {
  return !!_welcomeLeft?.includes(step);
}

function _saveWelcome() {
  savePrefs({ welcome: _welcomeLeft }).catch(() => {});
}

function welcomeStepDone(step) {
  if (!welcomePending(step)) return;
  _welcomeLeft = _welcomeLeft.filter((id) => id !== step);
  _saveWelcome();
  renderWelcome();
}

function dismissWelcome() {
  _welcomeLeft = [];
  _saveWelcome();
  renderWelcome();
}

function _welcomeRow(step) {
  const left = welcomePending(step.id);
  const li = document.createElement("li");
  li.className = left ? "" : "done";
  const btn = document.createElement("button");
  btn.type = "button";
  btn.disabled = !left;
  btn.textContent = step.label;
  btn.addEventListener("click", step.run);
  const why = document.createElement("span");
  why.textContent = left ? step.why : "done";
  li.append(btn, why);
  return li;
}

function renderWelcome() {
  if (!welcomeCard) return;
  welcomeCard.hidden = !_welcomeLeft?.length;
  if (welcomeCard.hidden) return;
  const steps = _welcomeSteps();
  const done = steps.filter((s) => !welcomePending(s.id)).length;
  document.getElementById("welcome-progress").textContent =
    `${done} of ${steps.length} done`;
  document
    .getElementById("welcome-steps")
    .replaceChildren(...steps.map(_welcomeRow));
}

// Take off the steps that were done somewhere else, such as in Settings.
function checkWelcome() {
  if (!_welcomeLeft?.length) return;
  const done = new Set(
    WELCOME_STEPS.filter((s) => s.done?.()).map((s) => s.id),
  );
  const left = _welcomeLeft.filter((id) => !done.has(id));
  if (left.length === _welcomeLeft.length) return;
  _welcomeLeft = left;
  _saveWelcome();
  renderWelcome();
}

// Also called when another tab or device changes the preferences.
function applyWelcome(prefs) {
  const left = prefs?.welcome;
  _welcomeLeft = Array.isArray(left) && left.length ? left : null;
  renderWelcome();
}

applyWelcome(
  typeof SERVER_PREFERENCES === "undefined" ? null : SERVER_PREFERENCES,
);
