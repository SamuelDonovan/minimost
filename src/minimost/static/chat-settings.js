// ── Preferences ───────────────────────────────────────────────────────────────
// Stored on the server per account (GET/POST /preferences) so they follow the
// user to any machine. The page embeds the saved set as SERVER_PREFERENCES so
// the first render is already right, and the SSE `preferences` event keeps
// every other open tab in step. A key that is absent means "use the default".
//
// These used to live in localStorage under the same names; on load, any of
// them the account does not have yet is uploaded once (see
// _migrateLocalPreferences) so nobody loses what they had set.

const PREFERENCE_KEYS = [
  "chatFontSize",
  "enterToSend",
  "notifMuted",
  "notifSound",
  "nativeNotifEnabled",
  "notifyWhenActive",
];

let _preferences = { ...globalThis.SERVER_PREFERENCES };
// While a save is in flight, an SSE frame may still carry the old values;
// applying it would briefly undo the change, so such frames are skipped. The
// server pushes again once the save commits.
let _prefSavesInFlight = 0;

function getPref(key) {
  return _preferences[key];
}

// Merge *changes* into the preferences and save them to the account.
function savePrefs(changes) {
  Object.assign(_preferences, changes);
  _prefSavesInFlight++;
  return fetch("/preferences", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(changes),
  })
    .then((res) => {
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return res.json();
    })
    .catch((err) => {
      console.error("Saving preferences failed:", err);
      globalThis.showToast?.("Couldn't save your preferences.");
      throw err;
    })
    .finally(() => {
      _prefSavesInFlight--;
    });
}

// Turn one legacy localStorage string into the value the server stores, or
// undefined to skip it.
function _parseLocalPref(key, raw) {
  if (key === "chatFontSize") {
    const n = Number.parseFloat(raw);
    return Number.isFinite(n) ? n : undefined;
  }
  if (key === "notifSound") return _knownNotifSound(raw);
  if (raw === "true") return true;
  if (raw === "false") return false;
  return undefined;
}

function _clearLocalPrefs() {
  PREFERENCE_KEYS.forEach((key) => localStorage.removeItem(key));
}

// Upload whatever this browser still holds in localStorage that the account
// has not set yet. The account wins for keys it already has. The local copies
// are only removed once the server has them, so a failed upload loses nothing
// and is simply retried on the next load.
function _migrateLocalPreferences() {
  const upload = {};
  let anyLocal = false;
  for (const key of PREFERENCE_KEYS) {
    const raw = localStorage.getItem(key);
    if (raw === null) continue;
    anyLocal = true;
    if (key in _preferences) continue;
    const value = _parseLocalPref(key, raw);
    if (value !== undefined) upload[key] = value;
  }
  if (!anyLocal) return;
  if (Object.keys(upload).length === 0) {
    _clearLocalPrefs();
    return;
  }
  savePrefs(upload).then(_clearLocalPrefs, () => {
    /* keep the local copies for the next attempt */
  });
}

// SSE handler: the account's preferences changed (possibly on another device).
function applyPreferences(prefs) {
  if (!prefs || typeof prefs !== "object") return;
  // A local change not yet saved (or still saving) is newer than this frame.
  if (_prefSavesInFlight > 0 || _fontSaveTimer !== null) return;
  const oldFont = getPref("chatFontSize");
  const oldTheme = getPref("theme");
  _preferences = { ...prefs };
  _syncPreferenceState();
  // Per-channel notification settings may have changed on another device.
  if (typeof refreshChannelMuteState === "function") refreshChannelMuteState();
  if (typeof updateNotifyButton === "function") updateNotifyButton();
  // Leave an open Settings dialog's live preview alone; it reverts to the
  // saved theme (this one) when the dialog closes.
  if (getPref("theme") !== oldTheme && !_settingsOpen()) _applySavedTheme();
  const font = getPref("chatFontSize");
  if (font !== oldFont && typeof applyChatFontSize === "function") {
    applyChatFontSize(
      font ?? (typeof CHAT_FONT_DEFAULT === "number" ? CHAT_FONT_DEFAULT : 14),
    );
  }
  globalThis.applyWelcome?.(prefs);
}

// The colour theme lives on <html data-theme>; theme_script() in
// _assets.html resolves "system" from the OS and defines applyTheme().
function _applySavedTheme() {
  globalThis.applyTheme?.(getPref("theme") || "system");
}

function _settingsOpen() {
  const modal = document.getElementById("settings-modal");
  return (
    !!modal && modal.style.display !== "none" && modal.style.display !== ""
  );
}

// Save the chat font size, coalescing the burst of calls a pinch or a
// ctrl+wheel scroll produces into one request.
let _fontSaveTimer = null;
function saveChatFontSizeSoon(size) {
  _preferences.chatFontSize = size;
  clearTimeout(_fontSaveTimer);
  _fontSaveTimer = setTimeout(() => {
    _fontSaveTimer = null;
    savePrefs({ chatFontSize: size }).catch(() => {});
  }, 500);
}

let notifMuted;
let nativeNotifEnabled;
// Alerts normally stay quiet while MiniMost is the focused window, on the
// assumption that a message you can already see needs no announcing. Opt in to
// alerting on every message regardless of focus. Off by default.
let notifyWhenActive;
// Which new-message sound to play: an id from static/notifications/sounds.json,
// which the server renders into the Settings picker. A saved id the picker no
// longer offers (a sound renamed or removed) falls back to the default.
let notifSound;

// Copy the stored preferences into the state variables the rest of the app
// reads directly.
function _syncPreferenceState() {
  notifMuted = getPref("notifMuted") === true;
  nativeNotifEnabled = getPref("nativeNotifEnabled") !== false;
  notifyWhenActive = getPref("notifyWhenActive") === true;
  notifSound = _knownNotifSound(getPref("notifSound"));
}

_migrateLocalPreferences();
_syncPreferenceState();

function _knownNotifSound(id) {
  const picker = document.getElementById("settings-notif-sound");
  const ids = picker ? [...picker.options].map((o) => o.value) : [];
  if (ids.length === 0) return id || NOTIF_SOUND_DEFAULT;
  return ids.includes(id) ? id : ids[0];
}

// ── Settings ──────────────────────────────────────────────────────────────────

const COLOR_PRESETS = [
  // Reds
  "#ff4d4d",
  "#e06c75",
  "#d62828",
  "#c9184a",
  "#ff0054",
  "#ff6666",
  // Pinks & rose
  "#ff6b9d",
  "#f72585",
  "#ff8fa3",
  "#f48fb1",
  "#ff85a1",
  "#e91e8c",
  // Oranges & coral
  "#fb5607",
  "#ff7f2a",
  "#e76f51",
  "#ff6f61",
  "#ff9500",
  "#ff8c42",
  // Yellows & amber
  "#d19a66",
  "#e5c07b",
  "#ffd93d",
  "#ffb703",
  "#f9c74f",
  "#e9c46a",
  // Lime & chartreuse
  "#c5e063",
  "#b5e48c",
  "#a7c957",
  "#90be6d",
  "#8fc93a",
  "#d4e157",
  // Greens
  "#98c379",
  "#6bcb77",
  "#52b788",
  "#2dc653",
  "#80ed99",
  "#b7e4c7",
  // Teals & mint
  "#43aa8b",
  "#57cc99",
  "#2ec4b6",
  "#14b8a6",
  "#4ecdc4",
  "#a8dadc",
  // Sky blues & cyans
  "#56b6c2",
  "#00b4d8",
  "#48cae4",
  "#90e0ef",
  "#ade8f4",
  "#0096c7",
  // Blues
  "#61afef",
  "#4d96ff",
  "#3a86ff",
  "#4895ef",
  "#4361ee",
  "#0891b2",
  // Indigo & blue-violet
  "#6741d9",
  "#7c3aed",
  "#845ef7",
  "#6c5ce7",
  "#6c63ff",
  "#a78bfa",
  // Purples & violets
  "#c678dd",
  "#7209b7",
  "#9d4edd",
  "#b5179e",
  "#d0a0f0",
  "#7b2ff7",
  // Lavender & neutrals
  "#da77f2",
  "#e2d9f3",
  "#c0b9dd",
  "#ffffff",
  "#cccccc",
  "#aaaaaa",
];

const settingsModal = document.getElementById("settings-modal");
let _settingsUseDefault = false;
let _pendingAvatarBlob = null;
let _removeAvatar = false;

function _resizeImage(file, size, onDone) {
  const url = URL.createObjectURL(file);
  const img = new Image();
  img.onload = () => {
    URL.revokeObjectURL(url);
    const canvas = document.createElement("canvas");
    canvas.width = size;
    canvas.height = size;
    const ctx = canvas.getContext("2d");
    const srcMin = Math.min(img.width, img.height);
    const sx = (img.width - srcMin) / 2;
    const sy = (img.height - srcMin) / 2;
    ctx.drawImage(img, sx, sy, srcMin, srcMin, 0, 0, size, size);
    canvas.toBlob((blob) => onDone(blob), "image/jpeg", 0.88);
  };
  img.onerror = () => {
    URL.revokeObjectURL(url);
    showToast(`"${file.name}" is not a picture that can be used here.`);
  };
  img.src = url;
}

// Whether the account dialog would leave the user with a photo: a new one
// picked, or a saved one not marked for removal.
function _avatarWillExist() {
  if (_pendingAvatarBlob) return true;
  return !_removeAvatar && window.usersWithAvatars.has(CURRENT_USER);
}

// "Remove photo" only makes sense when there is a photo, and the upload
// button says "Change photo" once there is one to change.
function _syncAvatarButtons() {
  const has = _avatarWillExist();
  document.getElementById("settings-avatar-remove").hidden = !has;
  document.getElementById("settings-avatar-btn").textContent = has
    ? "Change photo"
    : "Upload photo";
}

function _populateAvatarPreview(srcBlob) {
  const previewDiv = document.getElementById("settings-avatar-preview");
  previewDiv.innerHTML = "";
  const wrap = makeAvatarWrap(CURRENT_USER, 64);
  wrap.querySelector(".avatar-presence")?.remove();
  if (srcBlob) {
    const inner = wrap.querySelector(".avatar");
    inner.innerHTML = "";
    const img = document.createElement("img");
    img.className = "avatar-img";
    img.src = URL.createObjectURL(srcBlob);
    inner.appendChild(img);
  }
  previewDiv.appendChild(wrap);
  _syncAvatarButtons();
}

document.getElementById("settings-avatar-btn").addEventListener("click", () => {
  document.getElementById("settings-avatar-file").click();
});

document
  .getElementById("settings-avatar-file")
  .addEventListener("change", (e) => {
    const file = e.target.files[0];
    if (!file) return;
    if (file.size > MAX_AVATAR_MB * 1024 * 1024) {
      showToast(`Avatar image must be under ${MAX_AVATAR_MB} MB.`);
      e.target.value = "";
      return;
    }
    _removeAvatar = false;
    _resizeImage(file, 128, (blob) => {
      _pendingAvatarBlob = blob;
      _populateAvatarPreview(blob);
    });
    e.target.value = "";
  });

document
  .getElementById("settings-avatar-remove")
  .addEventListener("click", () => {
    _pendingAvatarBlob = null;
    _removeAvatar = true;
    // Show initials preview (force, ignoring current avatar)
    const previewDiv = document.getElementById("settings-avatar-preview");
    previewDiv.innerHTML = "";
    const wrap = document.createElement("div");
    wrap.className = "avatar-wrap";
    wrap.style.cssText = "width:64px;height:64px";
    const inner = document.createElement("div");
    inner.className = "avatar";
    _setInitials(inner, CURRENT_USER, 64);
    wrap.appendChild(inner);
    previewDiv.appendChild(wrap);
    _syncAvatarButtons();
  });

function _buildColorSwatches(currentColor) {
  const container = document.getElementById("color-swatches");
  container.innerHTML = "";
  COLOR_PRESETS.forEach((hex) => {
    const sw = document.createElement("button");
    sw.className =
      "color-swatch" +
      (hex.toLowerCase() === currentColor?.toLowerCase() ? " selected" : "");
    sw.style.background = hex;
    sw.title = hex;
    sw.addEventListener("click", () => {
      document.getElementById("settings-name-color").value = hex;
      _settingsUseDefault = false;
      _updateColorPreview(hex);
      container
        .querySelectorAll(".color-swatch")
        .forEach((s) =>
          s.classList.toggle(
            "selected",
            s.title.toLowerCase() === hex.toLowerCase(),
          ),
        );
    });
    container.appendChild(sw);
  });
}

function _updateColorPreview(color) {
  const preview = document.getElementById("settings-color-preview-name");
  preview.textContent = CURRENT_USER;
  preview.classList.add("name-color");
  preview.style.setProperty("--name", color);
}

function openSettings() {
  const fontSize = getPref("chatFontSize") || CHAT_FONT_DEFAULT;
  const fontSlider = document.getElementById("settings-font-size");
  fontSlider.value = Math.round(
    Math.min(CHAT_FONT_MAX, Math.max(CHAT_FONT_MIN, fontSize)),
  );
  document.getElementById("settings-font-size-label").textContent =
    `(${fontSlider.value}px)`;

  const enterToSend = getPref("enterToSend") !== false;
  document.getElementById("settings-enter-key").value = enterToSend
    ? "send"
    : "newline";

  document.getElementById("settings-notif-sounds").checked = !notifMuted;
  _updateNotifSoundIcon();
  document.getElementById("settings-notif-sound").value = notifSound;

  const notifDenied =
    !("Notification" in globalThis) || Notification.permission === "denied";
  const nativeToggle = document.getElementById("settings-native-notif");
  nativeToggle.checked = nativeNotifEnabled && !notifDenied;
  nativeToggle.disabled = notifDenied;
  document.getElementById("native-notif-hint").style.display = notifDenied
    ? ""
    : "none";
  _updateNativeNotifIcon();

  document.getElementById("settings-notify-active").checked = notifyWhenActive;
  _updateNotifyActiveIcon();

  document.getElementById("settings-theme").value =
    getPref("theme") || "system";

  openModal(settingsModal, { display: "flex", label: "Settings" });
}

document.getElementById("settings-bio").addEventListener("input", (e) => {
  document.getElementById("settings-bio-count").textContent =
    e.target.value.length;
});

function _updateNotifSoundIcon() {
  const on = document.getElementById("settings-notif-sounds").checked;
  document.getElementById("notif-bell-slash").style.display = on ? "none" : "";
}
document
  .getElementById("settings-notif-sounds")
  .addEventListener("change", _updateNotifSoundIcon);

// Preview the picked sound — on change, so arrowing through the list auditions
// each one, and on the play button to hear the current choice again. Plays even
// when sounds are muted: it is an explicit request to hear it. Only one preview
// at a time, so skimming the list doesn't pile sounds on top of each other.
let _notifSoundPreview = null;
function previewNotifSound() {
  if (_notifSoundPreview) _notifSoundPreview.pause();
  const id = document.getElementById("settings-notif-sound").value;
  _notifSoundPreview = new Audio(notifSoundUrl(id));
  _notifSoundPreview.play().catch(() => {});
}
document
  .getElementById("settings-notif-sound")
  .addEventListener("change", previewNotifSound);
document
  .getElementById("settings-notif-sound-play-btn")
  .addEventListener("click", previewNotifSound);

function _updateNativeNotifIcon() {
  const on = document.getElementById("settings-native-notif").checked;
  document.getElementById("native-bell-slash").style.display = on ? "none" : "";
}
document
  .getElementById("settings-native-notif")
  .addEventListener("change", async function () {
    if (
      this.checked &&
      "Notification" in globalThis &&
      Notification.permission === "default"
    ) {
      const perm = await Notification.requestPermission();
      if (perm !== "granted") {
        this.checked = false;
        document.getElementById("native-notif-hint").style.display = "";
      }
    }
    _updateNativeNotifIcon();
    saveSettingsNow();
  });

function _updateNotifyActiveIcon() {
  const on = document.getElementById("settings-notify-active").checked;
  document.getElementById("notify-active-slash").style.display = on
    ? "none"
    : "";
}
document
  .getElementById("settings-notify-active")
  .addEventListener("change", _updateNotifyActiveIcon);

// Settings take effect, and are saved, the moment they change: there is no
// Save button to forget, and the theme or font size you see is the one you get.
document.getElementById("settings-theme").addEventListener("change", (e) => {
  globalThis.applyTheme?.(e.target.value);
  saveSettingsNow();
});

document.getElementById("settings-font-size").addEventListener("input", (e) => {
  document.getElementById("settings-font-size-label").textContent =
    `(${e.target.value}px)`;
  const size = Number(e.target.value);
  applyChatFontSize(size);
  saveChatFontSizeSoon(size);
});

for (const id of [
  "settings-enter-key",
  "settings-notif-sounds",
  "settings-notif-sound",
  "settings-notify-active",
]) {
  document
    .getElementById(id)
    .addEventListener("change", () => saveSettingsNow());
}

document
  .getElementById("settings-name-color")
  .addEventListener("input", (e) => {
    _settingsUseDefault = false;
    _updateColorPreview(e.target.value);
    document
      .querySelectorAll(".color-swatch")
      .forEach((s) =>
        s.classList.toggle(
          "selected",
          s.title.toLowerCase() === e.target.value.toLowerCase(),
        ),
      );
  });

document
  .getElementById("settings-color-reset")
  .addEventListener("click", () => {
    _settingsUseDefault = true;
    const def = defaultUserColor(CURRENT_USER);
    document.getElementById("settings-name-color").value = def;
    _updateColorPreview(def);
    document
      .querySelectorAll(".color-swatch")
      .forEach((s) => s.classList.remove("selected"));
  });

function closeSettings() {
  closeModal(settingsModal);
}

// Belt and braces: whatever closes the dialog, show the theme that is saved.
settingsModal.addEventListener("modalclose", _applySavedTheme);

// Read every control in the Settings dialog, apply it, and save it to the
// account (so the same choices apply on every machine). Runs on each change.
function saveSettingsNow() {
  // Font size
  const fontSize = Number(document.getElementById("settings-font-size").value);
  applyChatFontSize(fontSize);

  // Enter key behavior
  const enterToSend =
    document.getElementById("settings-enter-key").value === "send";

  // Notification sounds mute
  notifMuted = !document.getElementById("settings-notif-sounds").checked;
  notifSound = _knownNotifSound(
    document.getElementById("settings-notif-sound").value,
  );

  // Native OS notifications
  nativeNotifEnabled = document.getElementById("settings-native-notif").checked;

  // Alert even while MiniMost has focus
  notifyWhenActive = document.getElementById("settings-notify-active").checked;

  const theme = document.getElementById("settings-theme").value;

  // Saved to the account, so the same choices apply on every machine.
  clearTimeout(_fontSaveTimer);
  _fontSaveTimer = null;
  savePrefs({
    chatFontSize: fontSize,
    enterToSend,
    notifMuted,
    notifSound,
    nativeNotifEnabled,
    notifyWhenActive,
    theme,
  }).catch(() => {});
}

document.getElementById("settings-save-btn").addEventListener("click", () => {
  closeSettings();
});

settingsModal.addEventListener("click", (e) => {
  if (e.target === settingsModal) closeSettings();
});

// ── Account profile (avatar / bio / name colour) ───────────────────────────────
// These live in the account modal; loading happens in openAccount() (chat.html).

document
  .getElementById("account-save-btn")
  .addEventListener("click", async () => {
    // Avatar
    if (_pendingAvatarBlob) {
      const fd = new FormData();
      fd.append("avatar", _pendingAvatarBlob, "avatar.jpg");
      const r = await fetch("/avatar", { method: "POST", body: fd });
      if (r.ok) {
        globalThis.usersWithAvatars.add(CURRENT_USER);
        _refreshUserAvatar(CURRENT_USER);
      } else if (r.status === 429) {
        showToast(
          (await r.text()) ||
            "You're updating your avatar too quickly. Please slow down.",
        );
      }
      _pendingAvatarBlob = null;
    } else if (_removeAvatar) {
      const r = await fetch("/avatar", { method: "DELETE" });
      if (r.ok) {
        globalThis.usersWithAvatars.delete(CURRENT_USER);
        _refreshUserAvatar(CURRENT_USER);
      }
      _removeAvatar = false;
    }

    // Name color + bio
    const color = _settingsUseDefault
      ? null
      : document.getElementById("settings-name-color").value;
    const bio =
      document.getElementById("settings-bio").value.trim().slice(0, 160) ||
      null;
    const resp = await fetch("/settings", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name_color: color, bio }),
    });

    if (!resp.ok) {
      showToast("Failed to save account.");
      return;
    }

    delete profileCache[CURRENT_USER];

    if (color) {
      userColorOverrides[CURRENT_USER] = color;
    } else {
      delete userColorOverrides[CURRENT_USER];
    }

    const applied = color || defaultUserColor(CURRENT_USER);
    document.querySelectorAll(".user").forEach((el) => {
      if (el.textContent === CURRENT_USER)
        el.style.setProperty("--name", applied);
    });

    closeAccount();
  });

// ── Account deletion ──────────────────────────────────────────────────────────

let _deleteType = null;

const _deleteInfo = {
  soft: {
    title: "Soft delete account",
    warning: `<p>Your login credentials will be permanently removed and your messages will be
            re-attributed to <strong>Deleted User</strong>. You will no longer be able to log in
            or recover your account.</p>
            <p>Message content and chat history will remain visible to other users.</p>
            <p>Your username will be retired and cannot be registered again.</p>`,
    btnLabel: "Soft delete my account",
  },
  hard: {
    title: "Hard delete account",
    warning: `<p>Your account <strong>and every message you have ever sent</strong> will be
            permanently and irreversibly deleted from all channels and conversations.</p>
            <p>Your username will be retired and cannot be registered again.</p>
            <p>This action cannot be undone under any circumstances.</p>`,
    btnLabel: "Permanently delete everything",
  },
};

function showDeleteConfirm(type) {
  _deleteType = type;
  const info = _deleteInfo[type];
  document.getElementById("settings-delete-title").textContent = info.title;
  document.getElementById("settings-delete-warning").innerHTML = info.warning;
  document.getElementById("settings-delete-confirm-btn").textContent =
    info.btnLabel;
  document.getElementById("settings-delete-password").value = "";
  document.getElementById("settings-delete-error").style.display = "none";
  document.getElementById("account-main-view").style.display = "none";
  document.getElementById("account-delete-view").style.display = "block";
  document.getElementById("settings-delete-password").focus();
}

function cancelDeleteConfirm() {
  _deleteType = null;
  document.getElementById("account-delete-view").style.display = "none";
  document.getElementById("account-main-view").style.display = "block";
}

async function confirmDelete() {
  const password = document.getElementById("settings-delete-password").value;
  const errEl = document.getElementById("settings-delete-error");
  if (!password) {
    errEl.textContent = "Please enter your password.";
    errEl.style.display = "block";
    return;
  }
  const btn = document.getElementById("settings-delete-confirm-btn");
  btn.disabled = true;
  btn.textContent = "Deleting…";
  try {
    const resp = await fetch("/delete_account", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ type: _deleteType, password }),
    });
    if (resp.ok) {
      globalThis.forgetDrafts?.();
      globalThis.location.href = "/login";
    } else {
      const data = await resp.json().catch(() => ({}));
      errEl.textContent = data.error || "Deletion failed. Please try again.";
      errEl.style.display = "block";
      btn.disabled = false;
      btn.textContent = _deleteInfo[_deleteType].btnLabel;
    }
  } catch {
    errEl.textContent = "Network error. Please try again.";
    errEl.style.display = "block";
    btn.disabled = false;
    btn.textContent = _deleteInfo[_deleteType].btnLabel;
  }
}

// ── Change password ─────────────────────────────────────────────────────────
// The new-password / confirm fields reuse the signup page's live requirement
// checker (auth-password-rules.js) and Show/Hide toggle (auth-password-field.js),
// both loaded on the chat page.  Those scripts enable #change-password-submit
// only once the new password is valid and the two fields match; here we add the
// current-password check and the fetch that actually applies the change.

function showChangePassword() {
  const form = document.getElementById("change-password-form");
  form.reset();
  document.getElementById("change-password-status").style.display = "none";
  // Reset the live requirement UI for the cleared fields and re-disable submit.
  document.getElementById("password").dispatchEvent(new Event("input"));
  document.getElementById("account-main-view").style.display = "none";
  document.getElementById("account-password-view").style.display = "block";
  document.getElementById("change-current-password").focus();
}

function cancelChangePassword() {
  document.getElementById("account-password-view").style.display = "none";
  document.getElementById("account-main-view").style.display = "block";
}

document
  .getElementById("change-password-form")
  ?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const submitBtn = document.getElementById("change-password-submit");
    const statusEl = document.getElementById("change-password-status");
    statusEl.style.display = "none";

    // auth-password-rules.js keeps the button disabled until the new password is
    // valid and matches; bail out if it is not satisfied.
    if (submitBtn.disabled) return;

    const current = document.getElementById("change-current-password").value;
    if (!current) {
      statusEl.textContent = "Please enter your current password.";
      statusEl.style.color = "";
      statusEl.style.display = "block";
      return;
    }

    const origLabel = submitBtn.textContent;
    submitBtn.disabled = true;
    submitBtn.textContent = "Changing…";
    try {
      const body = new URLSearchParams({
        csrf_token: CSRF_TOKEN,
        current_password: current,
        new_password: document.getElementById("password").value,
        confirm_password: document.getElementById("confirm_password").value,
      });
      const resp = await fetch("/change-password", {
        method: "POST",
        headers: { "Content-Type": "application/x-www-form-urlencoded" },
        body,
      });
      if (resp.ok) {
        statusEl.textContent = "Password changed.";
        statusEl.style.color = "var(--fg-seen)";
        statusEl.style.display = "block";
        document.getElementById("change-password-form").reset();
        document.getElementById("password").dispatchEvent(new Event("input"));
        submitBtn.textContent = origLabel;
        // Submit stays disabled (fields are now empty) until the user types.
      } else {
        const data = await resp.json().catch(() => ({}));
        statusEl.textContent = data.error || "Could not change password.";
        statusEl.style.color = "";
        statusEl.style.display = "block";
        submitBtn.disabled = false;
        submitBtn.textContent = origLabel;
      }
    } catch {
      statusEl.textContent = "Network error. Please try again.";
      statusEl.style.color = "";
      statusEl.style.display = "block";
      submitBtn.disabled = false;
      submitBtn.textContent = origLabel;
    }
  });

// ── Users Modal ───────────────────────────────────────────────────────────────

const usersModal = document.getElementById("users-modal");
let _usersModalRows = []; // { username, nameEl, row } — populated after fetch

// Resolve the members of the *current* channel, with the current user first.
//   public channel → every registered user
//   private:<id>   → the channel's members
//   dm:a:b[:…]     → the conversation participants
async function membersForChannel(ch) {
  let names;
  if (ch.startsWith("dm:")) {
    names = ch.split(":").slice(1);
  } else if (ch.startsWith("private:")) {
    const id = ch.split(":")[1];
    const members = await fetch(`/private_channels/${id}/members`).then((r) =>
      r.json(),
    );
    names = members.map((m) => m.username);
  } else {
    const others = await fetch("/users").then((r) => r.json());
    names = [CURRENT_USER, ...others];
  }
  // Current user first, then everyone else, de-duplicated.
  return [CURRENT_USER, ...names.filter((u) => u !== CURRENT_USER)];
}

// Update the count badge on the top-bar members icon for the current channel.
async function updateMembersCount() {
  const badge = document.getElementById("members-count");
  if (!badge) return;
  const forChannel = channel;
  let count;
  try {
    if (forChannel.startsWith("dm:")) {
      count = forChannel.split(":").slice(1).length;
    } else if (forChannel.startsWith("private:")) {
      const id = forChannel.split(":")[1];
      const members = await fetch(`/private_channels/${id}/members`).then((r) =>
        r.json(),
      );
      count = members.length;
    } else {
      const others = await fetch("/users").then((r) => r.json());
      count = others.length + 1; // include self
    }
  } catch {
    count = 0;
  }
  if (channel !== forChannel) return; // channel changed while fetching — ignore
  badge.textContent = count > 0 ? String(count) : "";
}

async function openUsersModal() {
  const searchEl = document.getElementById("users-modal-search");
  openModal(usersModal, { label: "Channel members", focus: searchEl });
  searchEl.value = "";

  // The "Add Member" controls only make sense for private channels.
  const isPrivate = channel.startsWith("private:");
  document.getElementById("users-modal-add").style.display = isPrivate
    ? "block"
    : "none";
  document.getElementById("users-modal-leave").style.display = isPrivate
    ? "block"
    : "none";
  // Back out of a leave confirmation left armed from a previous visit, so the
  // dialog never reopens sitting on a destructive button.
  cancelLeaveChannel();
  document.getElementById("users-modal-title").textContent = isPrivate
    ? "Members: " + (privateChannelMap[channel] || "channel")
    : "Members";
  if (isPrivate) {
    document.getElementById("add-member-input").value = "";
    document.getElementById("add-member-suggestions").style.display = "none";
    if (!globalThis.usersLoaded) {
      void fetch("/users")
        .then((r) => r.json())
        .then((u) => {
          globalThis.allUsers = u;
          globalThis.usersLoaded = true;
        });
    }
  }

  await renderMembersList();
  searchEl.focus();
}

// (Re-)render the member rows for the current channel into the modal list.
async function renderMembersList() {
  const list = document.getElementById("users-list");
  const forChannel = channel;
  list.innerHTML = '<div class="users-list-loading">Loading…</div>';

  let allUsernames;
  try {
    allUsernames = await membersForChannel(forChannel);
  } catch {
    list.innerHTML =
      '<div class="users-list-loading">Failed to load members.</div>';
    return;
  }
  if (channel !== forChannel) return; // channel changed while fetching

  const profiles = await Promise.all(
    allUsernames.map((u) => {
      if (profileCache[u]) return Promise.resolve(profileCache[u]);
      return fetch(`/profile/${encodeURIComponent(u)}`)
        .then((r) => (r.ok ? r.json() : null))
        .then((d) => {
          if (d) {
            profileCache[u] = d;
          }
          return d;
        })
        .catch(() => null);
    }),
  );
  if (channel !== forChannel) return;

  list.innerHTML = "";
  _usersModalRows = [];
  allUsernames.forEach((u, i) => {
    const profile = profiles[i];
    const color = userColor(u);

    const row = document.createElement("div");
    row.className = "users-list-row";

    const avatarWrap = makeAvatarWrap(u, 40);
    avatarWrap.style.flexShrink = "0";

    const info = document.createElement("div");
    info.className = "users-list-info";

    const name = document.createElement("span");
    name.className = "users-list-name name-color";
    name.style.setProperty("--name", color);
    name.textContent = u + (u === CURRENT_USER ? " (you)" : "");
    info.appendChild(name);
    _usersModalRows.push({ username: u, nameEl: name, row });

    if (profile?.bio) {
      const bio = document.createElement("p");
      bio.className = "users-list-bio";
      bio.textContent = profile.bio;
      info.appendChild(bio);
    }

    row.appendChild(avatarWrap);
    row.appendChild(info);

    if (u !== CURRENT_USER) {
      // Code-unit sort, matching chat.normalize_dm server-side and the DM modal
      // in chat-dm.js. localeCompare would order mixed-case usernames
      // differently from the server and produce a channel it does not resolve.
      const dmCh =
        "dm:" +
        [u, CURRENT_USER]
          .sort((a, b) => {
            if (a === b) return 0;
            return a < b ? -1 : 1;
          })
          .join(":");

      const actions = document.createElement("div");
      actions.className = "users-list-actions";

      const dmBtn = document.createElement("button");
      dmBtn.className = "icon-btn";
      dmBtn.title = "Direct message";
      dmBtn.innerHTML = `<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" fill="currentColor" viewBox="0 0 16 16"><path d="M2.678 11.894a1 1 0 0 1 .287.801 11 11 0 0 1-.398 2c1.395-.323 2.247-.697 2.634-.893a1 1 0 0 1 .71-.074A8 8 0 0 0 8 14c3.996 0 7-2.807 7-6s-3.004-6-7-6-7 2.808-7 6c0 1.468.617 2.83 1.678 3.894zm-.493 3.905a22 22 0 0 1-.713.129c-.2.032-.352-.176-.273-.362a10 10 0 0 0 .244-.637l.003-.01c.248-.72.45-1.548.524-2.319C.743 11.37 0 9.76 0 8c0-3.866 3.582-7 8-7s8 3.134 8 7-3.582 7-8 7a9 9 0 0 1-2.347-.306c-.52.263-1.639.742-3.468 1.105z"/></svg>`;
      dmBtn.onclick = () => {
        closeUsersModal();
        switchChannel(dmCh);
        focusMessageInput();
      };

      const callBtn = document.createElement("button");
      callBtn.className = "icon-btn";
      callBtn.title = "Start call";
      callBtn.innerHTML = `<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" fill="currentColor" viewBox="0 0 16 16"><path fill-rule="evenodd" d="M1.885.511a1.745 1.745 0 0 1 2.61.163L6.29 2.98c.329.423.445.974.315 1.494l-.547 2.19a.678.678 0 0 0 .178.643l2.457 2.457a.678.678 0 0 0 .644.178l2.189-.547a1.745 1.745 0 0 1 1.494.315l2.306 1.794c.829.645.905 1.87.163 2.611l-1.034 1.034c-.74.74-1.846 1.065-2.877.702a18.634 18.634 0 0 1-7.01-4.42 18.634 18.634 0 0 1-4.42-7.009c-.362-1.03-.037-2.137.703-2.877L1.885.511z"/></svg>`;
      callBtn.onclick = () => {
        closeUsersModal();
        switchChannel(dmCh);
        void startCall();
      };

      const ssBtn = document.createElement("button");
      ssBtn.className = "icon-btn";
      ssBtn.title = "Share screen";
      ssBtn.innerHTML = `<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" fill="currentColor" viewBox="0 0 16 16"><path d="M0 4s0-2 2-2h12s2 0 2 2v6s0 2-2 2h-4c0 .667.083 1.167.25 1.5H11a.5.5 0 0 1 0 1H5a.5.5 0 0 1 0-1h.75c.167-.333.25-.833.25-1.5H2s-2 0-2-2zm1.398-.855A1.002 1.002 0 0 0 1 4v6c0 .255.098.292.412.637C1.574 10.89 1.851 11 2 11h12c.149 0 .426-.11.588-.363C14.902 10.292 15 10.255 15 10V4c0-.255-.098-.292-.412-.637C14.426 3.11 14.149 3 14 3H2c-.149 0-.426.11-.588.363z"/></svg>`;
      ssBtn.onclick = () => {
        closeUsersModal();
        switchChannel(dmCh);
        void toggleStandaloneScreenShare();
      };

      actions.appendChild(dmBtn);
      actions.appendChild(callBtn);
      actions.appendChild(ssBtn);
      row.appendChild(actions);
    }

    list.appendChild(row);
  });
  // Preserve any active search filter across re-renders (e.g. after adding a member).
  filterUsersModal(document.getElementById("users-modal-search").value);
}

function filterUsersModal(query) {
  for (const { username, nameEl, row } of _usersModalRows) {
    const isSelf = username === CURRENT_USER;
    const suffix = isSelf ? " (you)" : "";
    if (!query) {
      row.style.display = "";
      nameEl.innerHTML = escapeHtml(username) + suffix;
      continue;
    }
    const result = fuzzySearch(query, username);
    if (result) {
      row.style.display = "";
      nameEl.innerHTML = highlightFuzzyMatch(username, result.indices) + suffix;
    } else {
      row.style.display = "none";
    }
  }
}

function closeUsersModal() {
  closeModal(usersModal);
  cancelLeaveChannel();
}

usersModal.addEventListener("click", (e) => {
  if (e.target === usersModal) closeUsersModal();
});
