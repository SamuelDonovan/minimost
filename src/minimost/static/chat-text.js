// Changing what is in a text box without losing the browser's undo.

// Replace the text from *start* to *end* with *text*, then select *selectFrom*
// to *selectTo* (the end of the new text by default).
//
// Assigning to .value would throw the undo history away, so that Ctrl+Z after
// Ctrl+B or an accepted @mention did nothing, or brought back something old.
// execCommand is deprecated, but nothing else records a change for undo.
function replaceText(
  el,
  start,
  end,
  text,
  selectFrom = start + text.length,
  selectTo = selectFrom,
) {
  el.focus();
  el.setSelectionRange(start, end);
  const command = text ? "insertText" : "delete";
  const done = document.execCommand?.(command, false, text); // NOSONAR — no replacement keeps undo
  if (!done) el.setRangeText(text, start, end);
  el.setSelectionRange(selectFrom, selectTo);
}
