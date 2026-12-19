// Long-message collapse.
//
// A message whose text runs taller than MSG_COLLAPSE_HEIGHT_PX is clipped to
// that height, faded out at the bottom, and given a "Show more" toggle beneath
// it — the same treatment Mattermost and Slack give a wall of pasted logs, so
// one long paste no longer pushes the whole conversation off screen.
//
// Only the .text div is clipped. Attachments, link previews and reactions sit
// outside it in .msg-body and stay visible.
//
// Heights are measured, not guessed from character counts: a few lines of a
// code block can be taller than a long paragraph, and the answer changes with
// the window width. A ResizeObserver re-measures when the width changes or the
// content reflows; rows are also measured synchronously when they are inserted,
// so a collapsed row never paints at full height first and shoves the scroll
// position around.

const MSG_COLLAPSE_HEIGHT_PX = 400;
// Only collapse when doing so hides a meaningful amount. Without this a message
// a couple of lines over the limit gets a "Show more" that reveals two lines,
// which is more clicking than reading.
const MSG_COLLAPSE_SLACK_PX = 100;

// Ids of .text divs the reader has expanded. Keyed by id rather than stored on
// the element because a row is re-rendered wholesale whenever someone reacts to
// or edits it — and a reaction landing must not snap shut the message you are
// halfway through reading.
const _expandedMsgTexts = new Set();

const _collapseObserver =
  typeof ResizeObserver === "function"
    ? new ResizeObserver((entries) =>
        updateMsgCollapse(entries.map((e) => e.target)),
      )
    : null;

const COLLAPSE_CHEVRON_SVG =
  '<svg class="msg-collapse-chevron" xmlns="http://www.w3.org/2000/svg" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="6 9 12 15 18 9"/></svg>';

function _collapseToggleFor(textDiv) {
  const next = textDiv.nextElementSibling;
  return next?.classList.contains("msg-collapse-toggle") ? next : null;
}

function _paintCollapseToggle(textDiv, toggle) {
  const expanded = _expandedMsgTexts.has(textDiv.id);
  textDiv.classList.toggle("collapsed", !expanded);
  toggle.setAttribute("aria-expanded", String(expanded));
  toggle.innerHTML =
    `<span>${expanded ? "Show less" : "Show more"}</span>` +
    COLLAPSE_CHEVRON_SVG;
}

function _makeCollapseToggle(textDiv) {
  const toggle = document.createElement("button");
  toggle.type = "button";
  toggle.className = "msg-collapse-toggle";
  if (textDiv.id) toggle.setAttribute("aria-controls", textDiv.id);
  toggle.addEventListener("click", () => toggleMsgCollapse(textDiv));
  textDiv.after(toggle);
  return toggle;
}

// Re-measure *textDivs* (one element or a list) and collapse, or un-collapse,
// each to match. All heights are read before anything is written, so a batch
// costs one layout rather than one per message.
function updateMsgCollapse(textDivs) {
  const list = Array.isArray(textDivs) ? textDivs : [textDivs];
  const decisions = list
    .filter((el) => el?.isConnected)
    .map((el) => [
      el,
      // An open editor is a textarea, not the message: never clip it.
      el.dataset.editing !== "true" &&
        el.scrollHeight > MSG_COLLAPSE_HEIGHT_PX + MSG_COLLAPSE_SLACK_PX,
    ]);
  for (const [el, tooLong] of decisions) {
    const toggle = _collapseToggleFor(el);
    if (!tooLong) {
      el.classList.remove("collapsed");
      toggle?.remove();
      continue;
    }
    _paintCollapseToggle(el, toggle || _makeCollapseToggle(el));
  }
}

// Measure the message text in freshly inserted (or re-rendered) .msg rows and
// keep watching it for reflows.
function observeMsgCollapse(msgEls) {
  const texts = [];
  for (const msgEl of msgEls) {
    const text = msgEl?.querySelector?.(".msg-body > .text");
    if (text) texts.push(text);
  }
  if (!texts.length) return;
  updateMsgCollapse(texts);
  if (_collapseObserver) texts.forEach((t) => _collapseObserver.observe(t));
}

// The toggle's click handler. Collapsing a message you have scrolled down
// through would otherwise yank the toggle (and your place) far above the
// viewport, so the scroll position is corrected to keep the toggle where it
// was on screen.
function toggleMsgCollapse(textDiv) {
  const toggle = _collapseToggleFor(textDiv);
  if (!toggle) return;
  const before = toggle.getBoundingClientRect().top;
  if (_expandedMsgTexts.has(textDiv.id)) {
    _expandedMsgTexts.delete(textDiv.id);
  } else {
    _expandedMsgTexts.add(textDiv.id);
    // Expanding the newest message grows the list while the reader is at the
    // bottom; following that growth would skip them past everything they
    // just asked to read.
    if (typeof stopFollowingBottom === "function") stopFollowingBottom();
  }
  _paintCollapseToggle(textDiv, toggle);
  const scroller = textDiv.closest("#chat");
  const shift = toggle.getBoundingClientRect().top - before;
  if (scroller && shift < 0) scroller.scrollTop += shift;
}
