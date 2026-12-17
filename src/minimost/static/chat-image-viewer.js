// Full-screen image viewer: clicking an image in a message opens it over the
// app instead of in a new tab.
//
// A plain left click opens the viewer; Ctrl/⌘/Shift/middle click still follow
// the image's link, so "open in new tab" keeps working. Inside the viewer:
// ← / → step through the images loaded in the conversation, clicking the
// picture toggles between fit-to-screen and actual size, and Escape, the close
// button or a click on the backdrop closes it. Focus handling goes through
// openModal/closeModal (chat-modals.js) like every other overlay.
//
// Resting the mouse on an image for IMAGE_HOVER_DELAY_MS shows a larger copy
// floating over it, for a quick look without opening the viewer.

// Shown in place of an image whose upload has been purged — nothing to enlarge.
const IMAGE_VIEWER_PLACEHOLDER = "/static/retention.png";

let _viewerEl = null;
let _viewerImages = [];
let _viewerIndex = 0;

// Original (display) name of an upload: the stored name minus its 32-char
// UUID prefix.
function _imageDisplayName(src) {
  let name = (src || "").split("?")[0].split("/").pop() || "";
  try {
    name = decodeURIComponent(name);
  } catch {
    // Leave a malformed escape as-is; it is only a caption.
  }
  return name.length > 33 && name[32] === "_" ? name.slice(33) : name;
}

function _isViewableImage(img) {
  return !!img && !img.getAttribute("src")?.endsWith(IMAGE_VIEWER_PLACEHOLDER);
}

function _buildImageViewer() {
  const el = document.createElement("div");
  el.id = "image-viewer";
  el.style.display = "none";
  el.innerHTML = `
    <div class="image-viewer-bar">
      <span class="image-viewer-name"></span>
      <span class="image-viewer-count"></span>
      <a class="image-viewer-open" target="_blank" rel="noopener noreferrer" title="Open in new tab" aria-label="Open in new tab">↗</a>
      <a class="image-viewer-download" title="Download" aria-label="Download">⤓</a>
      <button type="button" class="modal-close-x image-viewer-close" title="Close (Esc)" aria-label="Close image viewer">&times;</button>
    </div>
    <div class="image-viewer-stage">
      <button type="button" class="image-viewer-nav image-viewer-prev" title="Previous image (←)" aria-label="Previous image">‹</button>
      <img class="image-viewer-img" alt="">
      <button type="button" class="image-viewer-nav image-viewer-next" title="Next image (→)" aria-label="Next image">›</button>
    </div>`;

  el.querySelector(".image-viewer-close").addEventListener("click", () =>
    closeImageViewer(),
  );
  el.querySelector(".image-viewer-prev").addEventListener("click", () =>
    stepImageViewer(-1),
  );
  el.querySelector(".image-viewer-next").addEventListener("click", () =>
    stepImageViewer(1),
  );
  el.querySelector(".image-viewer-img").addEventListener("click", () =>
    el.classList.toggle("zoomed"),
  );
  // A click on the backdrop (not the picture or a control) closes.
  el.addEventListener("click", (e) => {
    if (e.target === el || e.target.classList.contains("image-viewer-stage")) {
      closeImageViewer();
    }
  });
  document.body.appendChild(el);
  return el;
}

function _renderImageViewer() {
  const src = _viewerImages[_viewerIndex].getAttribute("src");
  const name = _imageDisplayName(src);
  const el = _viewerEl;
  el.classList.remove("zoomed");

  const img = el.querySelector(".image-viewer-img");
  img.src = src;
  img.alt = name;
  el.querySelector(".image-viewer-name").textContent = name;
  el.querySelector(".image-viewer-open").href = src;
  const download = el.querySelector(".image-viewer-download");
  download.href = src;
  download.setAttribute("download", name);

  const many = _viewerImages.length > 1;
  el.querySelector(".image-viewer-count").textContent = many
    ? `${_viewerIndex + 1} / ${_viewerImages.length}`
    : "";
  el.querySelector(".image-viewer-prev").hidden = !many || _viewerIndex === 0;
  el.querySelector(".image-viewer-next").hidden =
    !many || _viewerIndex === _viewerImages.length - 1;
}

// Open the viewer on *img*. Its siblings in the message list become the
// ←/→ sequence; an image elsewhere (a panel) is shown on its own.
function openImageViewer(img) {
  if (!_isViewableImage(img)) return;
  const inChat = [...document.querySelectorAll("#chat img.chat-image")].filter(
    _isViewableImage,
  );
  _viewerImages = inChat.includes(img) ? inChat : [img];
  _viewerIndex = _viewerImages.indexOf(img);

  hideImageHover();
  _viewerEl ||= _buildImageViewer();
  _renderImageViewer();
  openModal(_viewerEl, { display: "flex", label: "Image viewer" });
}

function closeImageViewer() {
  if (!_viewerEl || _viewerEl.style.display === "none") return;
  _viewerEl.querySelector(".image-viewer-img").removeAttribute("src");
  closeModal(_viewerEl);
}

function stepImageViewer(delta) {
  const next = _viewerIndex + delta;
  if (next < 0 || next >= _viewerImages.length) return;
  _viewerIndex = next;
  _renderImageViewer();
}

function imageViewerOpen() {
  return !!_viewerEl && _viewerEl.style.display !== "none";
}

document.addEventListener("click", (e) => {
  if (e.button !== 0 || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) {
    return;
  }
  const img = e.target.closest?.("img.chat-image");
  if (!_isViewableImage(img)) return;
  e.preventDefault();
  openImageViewer(img);
});

// Capture phase, ahead of the app's vim-style shortcuts: while the viewer is
// up, keys belong to it and must not scroll or act on the chat behind it.
// Tab is left alone so chat-modals.js can keep focus inside the viewer.
document.addEventListener(
  "keydown",
  (e) => {
    if (!imageViewerOpen() || e.key === "Tab") return;
    // Every other key stops here, but keeps its default action, so Enter and
    // Space still press the focused viewer button.
    e.stopPropagation();
    const actions = {
      Escape: closeImageViewer,
      ArrowLeft: () => stepImageViewer(-1),
      ArrowRight: () => stepImageViewer(1),
    };
    if (!actions[e.key]) return;
    e.preventDefault();
    actions[e.key]();
  },
  true,
);

// ── Hover-to-enlarge ─────────────────────────────────────────────────────────

const IMAGE_HOVER_DELAY_MS = 2000;
// The enlarged copy fits inside this share of the window. A small image is
// scaled up too, by at most IMAGE_HOVER_MAX_UPSCALE so it doesn't turn to
// mush, and nothing is shown unless the copy comes out meaningfully bigger
// than the thumbnail already on screen.
const IMAGE_HOVER_MAX_FRACTION = 0.7;
const IMAGE_HOVER_MAX_UPSCALE = 2;
const IMAGE_HOVER_MIN_GAIN = 1.2;
const IMAGE_HOVER_MARGIN = 8;

let _hoverTimer = null;
let _hoverEl = null;
let _hoverSrc = null;
let _hoverX = 0;
let _hoverY = 0;

// Size and place the enlarged copy of *img*: its natural size scaled to fit
// the window box, centred on the thumbnail but kept on screen. Returns null
// when it would not be noticeably larger than the thumbnail.
function _imageHoverRect(img) {
  const natW = img.naturalWidth;
  const natH = img.naturalHeight;
  if (!natW || !natH) return null;
  const vw = window.innerWidth;
  const vh = window.innerHeight;
  const scale = Math.min(
    IMAGE_HOVER_MAX_UPSCALE,
    (vw * IMAGE_HOVER_MAX_FRACTION) / natW,
    (vh * IMAGE_HOVER_MAX_FRACTION) / natH,
  );
  const width = Math.round(natW * scale);
  const height = Math.round(natH * scale);
  const thumb = img.getBoundingClientRect();
  if (width < thumb.width * IMAGE_HOVER_MIN_GAIN) return null;

  const clamp = (v, size, max) =>
    Math.min(
      Math.max(v, IMAGE_HOVER_MARGIN),
      Math.max(IMAGE_HOVER_MARGIN, max - size - IMAGE_HOVER_MARGIN),
    );
  return {
    left: clamp(thumb.left + thumb.width / 2 - width / 2, width, vw),
    top: clamp(thumb.top + thumb.height / 2 - height / 2, height, vh),
    width,
    height,
  };
}

function showImageHover(img) {
  if (!_isViewableImage(img) || !img.isConnected || imageViewerOpen()) return;
  const rect = _imageHoverRect(img);
  if (!rect) return;
  if (!_hoverEl) {
    _hoverEl = document.createElement("img");
    _hoverEl.id = "image-hover-preview";
    _hoverEl.alt = "";
    // Decorative duplicate of an image that is already on the page.
    _hoverEl.setAttribute("aria-hidden", "true");
    document.body.appendChild(_hoverEl);
  }
  _hoverEl.src = img.getAttribute("src");
  Object.assign(_hoverEl.style, {
    left: `${rect.left}px`,
    top: `${rect.top}px`,
    width: `${rect.width}px`,
    height: `${rect.height}px`,
  });
  _hoverEl.hidden = false;
}

function _imageHoverShown() {
  return !!_hoverEl && !_hoverEl.hidden;
}

function hideImageHover() {
  clearTimeout(_hoverTimer);
  _hoverTimer = null;
  _hoverSrc = null;
  if (_hoverEl) {
    _hoverEl.hidden = true;
    _hoverEl.removeAttribute("src");
  }
}

// The delay is up: show the image the pointer is resting on *now*. Looked up
// by position rather than kept from the pointerover, because the message list
// re-renders messages in place (a pushed update, a read receipt) and the node
// that was hovered two seconds ago may have been swapped for an identical one.
function _imageHoverFire() {
  _hoverTimer = null;
  const under = document
    .elementFromPoint?.(_hoverX, _hoverY)
    ?.closest?.("img.chat-image");
  if (under?.getAttribute("src") === _hoverSrc) showImageHover(under);
}

// Driven by pointer events, gated on the pointer that actually moved: a mouse
// or pen can rest on an image, a finger can't (touch fires these on tap). A
// (hover: hover) media query only describes the primary input, so on a
// touchscreen laptop it can rule out hovering even while the mouse is in use.
document.addEventListener("pointerover", (e) => {
  if (e.pointerType === "touch") return;
  const img = e.target.closest?.("img.chat-image");
  if (!_isViewableImage(img)) return;
  hideImageHover();
  _hoverSrc = img.getAttribute("src");
  _hoverX = e.clientX;
  _hoverY = e.clientY;
  _hoverTimer = setTimeout(_imageHoverFire, IMAGE_HOVER_DELAY_MS);
});

document.addEventListener(
  "pointermove",
  (e) => {
    _hoverX = e.clientX;
    _hoverY = e.clientY;
  },
  { passive: true },
);

document.addEventListener("pointerout", (e) => {
  if (e.target.closest?.("img.chat-image")) hideImageHover();
});

// Deliberate input cancels a pending preview and drops a shown one.
for (const type of ["keydown", "pointerdown", "wheel"]) {
  document.addEventListener(type, hideImageHover, {
    capture: true,
    passive: true,
  });
}

// A scroll only drops a preview that is already up (it is pinned where the
// thumbnail was, so after a scroll it would float over the wrong message). It
// must not cancel one that is still pending: the app scrolls the message list
// on its own — keeping it pinned to the newest message as images load and
// updates arrive — and that would cancel the preview before it ever showed.
document.addEventListener(
  "scroll",
  () => {
    if (_imageHoverShown()) hideImageHover();
  },
  { capture: true, passive: true },
);
