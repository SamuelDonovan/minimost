let visualMode = false;
let visualMsgId = null;

// Prevent HTML injection when re-inserting text. Quotes are escaped too so the
// result is safe to interpolate into an HTML *attribute* (e.g. an href), not
// just element text.
function escapeHtml(text) {
  return text
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

// Fuzzy-matches query against text as a subsequence (case-insensitive).
// Returns {score, indices} on match, null on no match.
// Score bonuses: consecutive runs, word-boundary hits, start-of-string.
function fuzzySearch(query, text) {
  const q = query.toLowerCase();
  const t = text.toLowerCase();
  if (!q) return { score: 0, indices: [] };

  const indices = [];
  let qi = 0;
  for (let ti = 0; ti < t.length && qi < q.length; ti++) {
    if (t[ti] === q[qi]) {
      indices.push(ti);
      qi++;
    }
  }
  if (qi < q.length) return null;

  let score = 0;
  let run = 0;
  for (let i = 0; i < indices.length; i++) {
    if (i > 0 && indices[i] === indices[i - 1] + 1) {
      score += ++run * 2;
    } else {
      run = 0;
    }
    const idx = indices[i];
    if (idx === 0 || /[\s_-]/.test(t[idx - 1])) score += 8;
  }
  if (indices[0] === 0) score += 5;
  return { score, indices };
}

// Wraps matched character positions in <mark class="fuzzy-highlight">.
function highlightFuzzyMatch(text, indices) {
  const set = new Set(indices);
  let out = "";
  for (let i = 0; i < text.length; i++) {
    const ch = escapeHtml(text[i]);
    out += set.has(i) ? `<mark class="fuzzy-highlight">${ch}</mark>` : ch;
  }
  return out;
}

// The text of a message as it reads on screen, for search results: formatting
// marks (**bold**, ~~strike~~, `code`, fences), quote and list markers and line
// breaks are dropped, so a result never shows "> did it" or "**thanks**".
// Matching runs on this text too, so highlight positions line up with it.
function plainSearchText(content) {
  return String(content || "")
    .replace(/^```[^\n]*$/gm, "")
    .replace(/^\s{0,3}(?:>\s?|#{1,3}\s+|[-*+]\s+|\d+[.)]\s+)/gm, "")
    .replace(/^[ \t|:-]+$/gm, "") // the rule under a table's header
    .replace(/\[([^[\]\n]+)\]\((https?:\/\/[^\s)]+)\)/g, "$1 ($2)")
    .replace(/(\*\*|__|~~)(?=\S)([\s\S]*?\S)\1/g, "$2")
    .replace(/(^|[^\w*])\*(?=\S)([^*\n]*?\S)\*(?!\w)/g, "$1$2")
    .replace(/`([^`\n]+)`/g, "$1")
    .replace(/\s+/g, " ")
    .trim();
}

// The pieces a result must contain: words, and "quoted phrases" kept whole.
// Splits the same way as _search_terms() in chat.py, which does the matching.
function searchTerms(query) {
  return Array.from(
    query.matchAll(/"([^"]+)"|(\S+)/g),
    ([, phrase, word]) => phrase?.trim() || (word || "").replace(/^"|"$/g, ""),
  ).filter(Boolean);
}

// Positions in *text* covered by any of *terms*, in order.
function findTermIndices(terms, text) {
  const lower = text.toLowerCase();
  const found = new Set();
  for (const term of terms) {
    const needle = term.toLowerCase();
    let at = lower.indexOf(needle);
    while (at !== -1) {
      for (let i = at; i < at + needle.length; i++) found.add(i);
      at = lower.indexOf(needle, at + needle.length);
    }
  }
  return [...found].sort((a, b) => a - b);
}

// Returns an HTML snippet of content (~maxLen chars) centered on the first match,
// with matched characters highlighted. Adds ellipsis when content is trimmed.
function buildSearchSnippet(content, indices, maxLen = 120) {
  if (!indices.length) {
    const clipped = content.slice(0, maxLen);
    return escapeHtml(clipped) + (content.length > maxLen ? "…" : "");
  }
  const start = Math.max(0, indices[0] - 30);
  const end = Math.min(content.length, start + maxLen);
  const snippet = content.slice(start, end);
  const prefix = start > 0 ? "…" : "";
  const suffix = end < content.length ? "…" : "";
  const remapped = indices
    .filter((i) => i >= start && i < end)
    .map((i) => i - start);
  return prefix + highlightFuzzyMatch(snippet, remapped) + suffix;
}

let searchSelectedIndex = -1;

// Mirror a channel identifier to its sidebar display name (e.g. a DM or
// private-channel id → its friendly label). Falls back to the raw id.
function _searchChannelLabel(ch) {
  const escaped = (ch || "").replaceAll('"', String.raw`\"`);
  const item = document.querySelector(
    `#sidebar-dynamic .sidebar-item[data-channel="${escaped}"]`,
  );
  return item?.querySelector(".label")?.textContent || ch;
}

// Rebuild the channel <select> from the channels currently in the sidebar so
// the filter always reflects what the user can actually see.
function populateSearchChannels() {
  const previous = searchChannel.value;
  searchChannel.innerHTML = '<option value="">All channels</option>';
  document
    .querySelectorAll("#sidebar-dynamic .sidebar-item[data-channel]")
    .forEach((item) => {
      const opt = document.createElement("option");
      opt.value = item.dataset.channel;
      opt.textContent =
        item.querySelector(".label")?.textContent || item.dataset.channel;
      searchChannel.appendChild(opt);
    });
  searchChannel.value = previous;
}

// ── "From" user fuzzy finder ──────────────────────────────────────────────────
// Reuses the shared globalThis.allUsers/globalThis.usersLoaded cache (populated by the DM modal) and
// the same fuzzySearch/highlight helpers as the @mention and DM autocompletes.

let searchFromMatches = [];
let searchFromIndex = -1;

async function ensureSearchUsersLoaded() {
  if (globalThis.usersLoaded) return;
  try {
    const resp = await fetch("/users");
    if (resp.ok) {
      globalThis.allUsers = await resp.json();
      globalThis.usersLoaded = true;
    }
  } catch {
    /* offline — finder stays empty, typed text still filters */
  }
}

function hideSearchFromSuggestions() {
  searchFromSuggestions.style.display = "none";
  searchFromIndex = -1;
}

function updateSearchFromHighlight() {
  Array.from(searchFromSuggestions.children).forEach((el, i) => {
    el.classList.toggle("active", i === searchFromIndex);
  });
}

function updateSearchFromSuggestions() {
  const q = searchFrom.value.trim().toLowerCase();
  searchFromIndex = -1;
  if (!q) {
    hideSearchFromSuggestions();
    return;
  }

  // /users excludes the caller, so add them back — you may want your own messages.
  const candidates = [CURRENT_USER, ...allUsers];
  searchFromMatches = candidates
    .map((user) => ({ user, result: fuzzySearch(q, user) }))
    .filter(({ result }) => result !== null)
    .sort((a, b) => b.result.score - a.result.score)
    .slice(0, 8);

  if (!searchFromMatches.length) {
    hideSearchFromSuggestions();
    return;
  }

  searchFromSuggestions.innerHTML = "";
  searchFromMatches.forEach(({ user, result }, idx) => {
    const div = document.createElement("div");
    div.className = "autocomplete-suggestion";
    div.innerHTML = highlightFuzzyMatch(user, result.indices);
    // mousedown (not click) so the input doesn't blur away before selection.
    div.onmousedown = (e) => {
      e.preventDefault();
      selectSearchFrom(idx);
    };
    searchFromSuggestions.appendChild(div);
  });
  searchFromSuggestions.style.display = "block";
}

function selectSearchFrom(idx) {
  searchFrom.value = searchFromMatches[idx].user;
  hideSearchFromSuggestions();
  searchFrom.focus();
  runSearch();
}

// Keyboard navigation + dismissal for the "From" finder. Attached further down,
// after the searchFrom element reference is initialised.
function _onSearchFromKeydown(e) {
  const items = searchFromSuggestions.children;
  const visible = searchFromSuggestions.style.display === "block";
  if (!visible || !items.length) {
    // Let Escape bubble to the global handler to close the modal.
    return;
  }
  if (e.key === "ArrowDown") {
    e.preventDefault();
    searchFromIndex = (searchFromIndex + 1) % items.length;
    updateSearchFromHighlight();
  } else if (e.key === "ArrowUp") {
    e.preventDefault();
    searchFromIndex = (searchFromIndex - 1 + items.length) % items.length;
    updateSearchFromHighlight();
  } else if (e.key === "Enter" || e.key === "Tab") {
    e.preventDefault();
    selectSearchFrom(Math.max(searchFromIndex, 0));
  } else if (e.key === "Escape") {
    // Close just the dropdown, not the whole modal.
    e.stopPropagation();
    hideSearchFromSuggestions();
  }
}

// Reveal the dropdown panel beneath the topbar search box, refreshing the
// channel list and user suggestions each time it opens.
function openSearchPanel() {
  if (searchWrap.classList.contains("open")) return;
  searchWrap.classList.add("open");
  populateSearchChannels();
  void ensureSearchUsersLoaded();
}

function closeSearchPanel() {
  searchWrap.classList.remove("open");
  hideSearchFromSuggestions();
  searchSelectedIndex = -1;
}

// Entry point for the keyboard shortcut: clear any previous query and open a
// fresh search with the box focused.
function startSearch() {
  searchInput.value = "";
  searchFrom.value = "";
  searchStart.value = "";
  searchEnd.value = "";
  searchResults.innerHTML = "";
  openSearchPanel();
  searchChannel.value = "";
  searchInput.focus();
}

function updateSearchHighlight() {
  const items = searchResults.querySelectorAll(".search-result");
  items.forEach((el, i) => {
    el.classList.toggle("active", i === searchSelectedIndex);
    if (i === searchSelectedIndex) scrollIntoViewIfNeeded(el);
  });
}

// Message search
const searchWrap = document.getElementById("topbar-search");
const searchInput = document.getElementById("msg-search-input");
const searchResults = document.getElementById("msg-search-results");
const searchFrom = document.getElementById("msg-search-from");
const searchFromSuggestions = document.getElementById(
  "msg-search-from-suggestions",
);
const searchChannel = document.getElementById("msg-search-channel");
const searchStart = document.getElementById("msg-search-start");
const searchEnd = document.getElementById("msg-search-end");

// Open the dropdown as soon as the user engages either search field.
searchInput.addEventListener("focus", openSearchPanel);
searchFrom.addEventListener("focus", openSearchPanel);

// Close the dropdown on any click outside the search component.
globalThis.onclick = (e) => {
  if (!searchWrap.contains(e.target)) closeSearchPanel();
  if (e.target === dmModal) closeDmModal();
};

// URL run inside a message body. `<` terminates the match so a link that
// happens to sit at the end of a formatted span (**https://x/y**) doesn't
// swallow the `</strong>` the formatting step just emitted. The
// placeholders formatText() leaves for code blocks and links end it too, and so
// does an escaped quote or angle bracket, which no address contains.
const _URL_REGEX =
  /(https?:\/\/|www\.)(?:(?!&(?:quot|lt|gt);)[^\s<\uE002-\uE005])+/gi;

// True when *url* ends in an HTML entity (`&amp;`, `&#39;`). The text has
// already been escaped by the time we look at it, so the `;` closing an entity
// must never be mistaken for sentence punctuation and trimmed away.
function _endsWithEntity(url) {
  return /&(?:[a-zA-Z]+|#\d+);$/.test(url);
}

// Strip trailing characters that are punctuation around the URL rather than
// part of it. "See https://example.org/page)." should link the page, not a
// URL ending in ")." — while a genuinely parenthesised path such as
// .../Foo_(bar) keeps its balanced closing bracket.
function _trimUrlPunctuation(url) {
  while (url.length > 1) {
    // An escaped apostrophe closing a quoted address.
    if (url.endsWith("&#39;")) {
      url = url.slice(0, -"&#39;".length);
      continue;
    }
    if (_endsWithEntity(url)) break;
    const last = url.at(-1);
    if (".,:;!?*~".includes(last)) {
      url = url.slice(0, -1);
      continue;
    }
    if (url.endsWith("__")) {
      url = url.slice(0, -2);
      continue;
    }
    const pairs = { ")": "(", "]": "[", "}": "{" };
    if (pairs[last]) {
      const opens = url.split(pairs[last]).length - 1;
      const closes = url.split(last).length - 1;
      if (closes > opens) {
        url = url.slice(0, -1);
        continue;
      }
    }
    break;
  }
  return url;
}

// True when *href* is a MiniMost meeting link (chat-meetings.js), whichever
// address of the server it was copied from.
function isMeetingUrl(href) {
  return /^https?:\/\/[^/?#]+\/meet\/[\w-]+$/i.test(href);
}

// ── Automatic links ──────────────────────────────────────────────────────────
// "#channel", and whatever the server's `auto_links` setting describes, such as
// ticket numbers and commit hashes.

function _compileAutoLinks(entries) {
  const compiled = [];
  for (const { pattern, url } of entries) {
    try {
      // Whole words only: TICKET-12 is not in XTICKET-12 or TICKET-12-draft.
      const re = new RegExp(
        String.raw`(?<![\w/#-])(?:${pattern})(?![\w-])`,
        "g",
      );
      compiled.push({ re, url });
    } catch (err) {
      console.error("Ignoring an auto_links pattern:", pattern, err.message);
    }
  }
  return compiled;
}

const _autoLinks = _compileAutoLinks(
  typeof AUTO_LINKS === "undefined" ? [] : AUTO_LINKS,
);

const _CHANNEL_REF = /(?<![\w/&#])#([\w-]+)/g;
const _TAG_OR_PLACEHOLDER = /(<[^<>]*>|[\uE002\uE004]\d+[\uE003\uE005])/;

function _channelLink(match, name) {
  if (typeof PUBLIC_CHANNELS === "undefined") return match;
  if (!PUBLIC_CHANNELS.includes(name)) return match;
  return `<button type="button" class="channel-link" data-msg-action="open-channel" data-channel="${name}">#${name}</button>`;
}

function _autoLinkText(text) {
  // One pattern's links are set aside so the next cannot match inside them.
  const links = [];
  for (const { re, url } of _autoLinks) {
    text = text.replace(re, (match) => {
      if (!match) return match;
      const href = url.replaceAll("$0", encodeURIComponent(match));
      links.push(_linkHtml(escapeHtml(href), match, ' class="auto-link"'));
      return `\uE006${links.length - 1}\uE007`;
    });
  }
  return text
    .replace(_CHANNEL_REF, _channelLink)
    .replace(/\uE006(\d+)\uE007/g, (_, i) => links[Number(i)]);
}

// Only text outside links and code is looked at.
function _autoLink(html) {
  let inside = null; // the closing tag to wait for
  // Splitting on a group keeps what matched it, at the odd positions.
  const parts = html.split(_TAG_OR_PLACEHOLDER).map((part, i) => {
    if (i % 2 === 0) return inside ? part : _autoLinkText(part);
    if (part === inside) inside = null;
    else if (part.startsWith("<a ")) inside = "</a>";
    else if (part.startsWith("<code")) inside = "</code>";
    return part;
  });
  return parts.join("");
}

// True when *href* is a link to a MiniMost message (chat-links.js), likewise.
function isMessageUrl(href) {
  return /^https?:\/\/[^/?#]+\/m\/\d+(?:#\w*)?$/i.test(href);
}

// Wrap every URL in already-escaped *safe* HTML in an anchor.
//
// A bare `www.example.com` has no scheme, so using the matched text as the
// href made it a *relative* URL: the browser resolved it against the app's own
// origin and the link led to a 404 on MiniMost instead of to the site.
//
// One of this server's meeting links opens in the current tab: a second tab
// would put the same person in the call twice, competing for its signals.
function _linkifyEscaped(safe, wrap = (html) => html) {
  return safe.replace(_URL_REGEX, (match) => {
    const url = _trimUrlPunctuation(match);
    const href = /^www\./i.test(url) ? `https://${url}` : url;
    return wrap(_linkHtml(href, url)) + match.slice(url.length);
  });
}

function _linkHtml(href, label, attrs = "") {
  if (isMeetingUrl(href) && href.startsWith(`${globalThis.location.origin}/`))
    return `<a href="${href}" class="meeting-link"${attrs}>${label}</a>`;
  return `<a href="${href}" target="_blank" rel="noopener noreferrer"${attrs}>${label}</a>`;
}

// True if a message is nothing but emoji (and whitespace) — used to render
// such messages at a larger size. Matches an emoji base (pictographic char or
// regional-indicator) plus any trailing variation selector, skin-tone
// modifier, or ZWJ-joined sequence (families, professions, etc.).
const _EMOJI_BASE = String.raw`\p{Extended_Pictographic}|\p{Regional_Indicator}`;
const _EMOJI_SEQ = new RegExp(
  String.raw`(?:${_EMOJI_BASE})(?:\uFE0F|[\u{1F3FB}-\u{1F3FF}]|\u200D(?:${_EMOJI_BASE}))*`,
  "gu",
);

function isEmojiOnly(text) {
  let t = (text || "").replace(/\s+/g, "");
  if (!t) return false;
  // Known custom emoji (`:name:`, chat-emojis.js) count as emoji too.
  if (typeof stripCustomEmojiCodes === "function") t = stripCustomEmojiCodes(t);
  return t.replace(_EMOJI_SEQ, "").length === 0;
}

// A marker counts only where it hugs the words it is around. That leaves
// "2 * 3 * 4", "5*3 and 4*2", "/usr/*/lib" and snake__case__names alone.
const _EMPHASIS = [
  ["strong", /(?<![\w*/])\*\*(?!\s)(.+?)(?<!\s)\*\*(?![\w*/])/gs],
  ["u", /(?<!\w)__(?!\s)(.+?)(?<!\s)__(?!\w)/gs],
  ["s", /~~(?!\s)(.+?)(?<!\s)~~/gs],
  ["em", /(?<![\w*/])\*(?![\s*])(.+?)(?<!\s)\*(?![\w*/])/gs],
];

function _formatEmphasis(safe) {
  return _EMPHASIS.reduce(
    (text, [tag, marks]) => text.replace(marks, `<${tag}>$1</${tag}>`),
    safe,
  );
}

// The same text without its emphasis markers, for one-line previews.
function stripEmphasis(text) {
  return _EMPHASIS.reduce((t, [, marks]) => t.replace(marks, "$1"), text);
}

// [text](https://…)
// The address may hold brackets of its own, in pairs: /wiki/Orbit_(disambiguation)
const _LINK_ADDRESS = String.raw`https?:\/\/[^\s()<>\uE002-\uE005]+(?:\([^\s()<>\uE002-\uE005]*\)[^\s()<>\uE002-\uE005]*)*`;
const _TEXT_LINK_REGEX = new RegExp(
  String.raw`\[([^[\]\n]+)\]\((${_LINK_ADDRESS})\)`,
  "gi",
);

// Inline formatting of already-escaped text: code spans, links with their own
// text, bare links, emphasis and @mention pills, in that order.
function _formatInline(safe) {
  // Code and links are set aside until the end, so that nothing after them
  // rewrites what the code says or where the link goes.
  const aside = [];
  const setAside = (html) => `\uE004${aside.push(html) - 1}\uE005`;
  const putBack = (html) =>
    html.replace(/\uE004(\d+)\uE005/g, (_, i) =>
      putBack(aside[Number(i)] ?? ""),
    );

  safe = safe.replace(/`([^`\n]+)`/g, (_, code) =>
    setAside(`<code class="msg-inline-code">${code}</code>`),
  );

  safe = safe.replace(_TEXT_LINK_REGEX, (match, label, href) => {
    // A label that is itself an address could claim to lead somewhere else.
    if (/https?:|www\./i.test(putBack(label))) return match;
    return setAside(
      _linkHtml(href, _formatEmphasis(label), ` title="${href}"`),
    );
  });
  safe = _linkifyEscaped(safe, setAside);

  safe = _formatEmphasis(safe);

  // @mention pills (after links so URLs containing @ are left untouched)
  if (typeof applyMentionPills === "function") {
    safe = applyMentionPills(safe);
  }
  safe = _autoLink(safe);
  return putBack(safe);
}

// Line-level markdown, matched against escaped text (so ">" is "&gt;"):
//   > quoted line          (a ">" alone is an empty quoted line)
//   - item  * item  • item
//   1. item  1) item       (up to three digits, so "2024. was busy" stays text)
const _QUOTE_LINE = /^&gt;(?: (.*))?$/;
const _BULLET_LINE = /^[ \t]*[-*•] +(\S.*)$/;
const _NUMBER_LINE = /^[ \t]*(\d{1,3})[.)] +(\S.*)$/;
//   # Heading  (one to three; the space keeps "#general" as text)
const _HEADING_LINE = /^(#{1,3}) +(\S.*)$/;

function _lineKind(line) {
  if (_QUOTE_LINE.test(line)) return "quote";
  if (_BULLET_LINE.test(line)) return "ul";
  if (_NUMBER_LINE.test(line)) return "ol";
  if (_HEADING_LINE.test(line)) return "heading";
  return "text";
}

// Tables, as GitHub writes them:
//   | Board | Pass |
//   |-------|-----:|     colons set the alignment
//   | rev A |  120 |     "\|" is a literal bar
function _tableCells(line) {
  const row = line
    .replaceAll(String.raw`\|`, "&#124;")
    .trim()
    .replace(/^\|/, "")
    .replace(/\|$/, "");
  return row.split("|").map((cell) => cell.trim());
}

// The column alignments if a table starts at line *i*, else null.
function _tableAlignments(lines, i) {
  if (!lines[i].includes("|") || !lines[i + 1]?.includes("|")) return null;
  const rule = _tableCells(lines[i + 1]);
  if (rule.length !== _tableCells(lines[i]).length) return null;
  if (!rule.every((cell) => /^:?-+:?$/.test(cell))) return null;
  return rule.map((cell) => {
    if (!cell.endsWith(":")) return "";
    return cell.startsWith(":") ? "center" : "right";
  });
}

function _tableHtml(lines, alignments) {
  const row = (line, tag) => {
    const cells = _tableCells(line);
    const html = alignments.map((align, i) => {
      const cls = align ? ` class="align-${align}"` : "";
      return `<${tag}${cls}>${_formatInline(cells[i] || "")}</${tag}>`;
    });
    return `<tr>${html.join("")}</tr>`;
  };
  const [header, , ...body] = lines;
  const rows = body.map((line) => row(line, "td")).join("");
  return (
    `<div class="msg-table-wrap"><table class="msg-table">` +
    `<thead>${row(header, "th")}</thead><tbody>${rows}</tbody></table></div>`
  );
}

function _headingHtml(line) {
  const [, marks, text] = _HEADING_LINE.exec(line);
  return `<div class="msg-heading msg-heading-${marks.length}">${_formatInline(text)}</div>`;
}

function _blockHtml(kind, lines) {
  if (kind === "heading") return lines.map(_headingHtml).join("");
  if (kind === "quote") {
    const body = lines.map((l) => _QUOTE_LINE.exec(l)[1] || "").join("\n");
    return `<blockquote class="msg-quote">${_formatInline(body)}</blockquote>`;
  }
  if (kind === "ul") {
    const items = lines.map(
      (l) => `<li>${_formatInline(_BULLET_LINE.exec(l)[1])}</li>`,
    );
    return `<ul class="msg-list">${items.join("")}</ul>`;
  }
  const first = Number(_NUMBER_LINE.exec(lines[0])[1]);
  const start = first === 1 ? "" : ` start="${first}"`;
  const items = lines.map(
    (l) => `<li>${_formatInline(_NUMBER_LINE.exec(l)[2])}</li>`,
  );
  return `<ol class="msg-list"${start}>${items.join("")}</ol>`;
}

// Group consecutive lines of the same kind into quotes and lists, formatting
// each block's text on its own so emphasis cannot straddle two list items.
// A block element already breaks the line, so the newline either side of one
// is dropped — with pre-wrap text it would show as an extra blank line.
function _formatBlocks(safe) {
  const lines = safe.split("\n");
  let html = "";
  let i = 0;
  while (i < lines.length) {
    const alignments = _tableAlignments(lines, i);
    if (alignments) {
      let end = i + 2;
      while (end < lines.length && lines[end].includes("|")) end++;
      html += _tableHtml(lines.slice(i, end), alignments);
      i = end;
      continue;
    }
    const kind = _lineKind(lines[i]);
    let j = i + 1;
    while (
      j < lines.length &&
      _lineKind(lines[j]) === kind &&
      !_tableAlignments(lines, j)
    )
      j++;
    const run = lines.slice(i, j);
    html +=
      kind === "text" ? _formatInline(run.join("\n")) : _blockHtml(kind, run);
    i = j;
  }
  return html;
}

// Put a message's read receipt (✓) at the end of what it says. Plain text
// takes it inline; a message ending in a list or quote takes it inside the
// last line of that block, and one ending in a code block in the block's
// bottom corner — appended after a block it used to fall onto a line of its
// own underneath.
const CODE_NUMBERED_MIN_LINES = 5;

// The column of line numbers beside a longer code block. Each copies a link to
// its line (chat-links.js). Kept apart from the code, so selecting or copying
// that does not pick them up.
function _lineNumbers(code) {
  const count = code.split("\n").length;
  if (count < CODE_NUMBERED_MIN_LINES) return "";
  const numbers = Array.from(
    { length: count },
    (_, i) =>
      `<span data-msg-action="copy-line" data-line="${i + 1}" title="Copy a link to line ${i + 1}">${i + 1}</span>`,
  );
  return `<div class="msg-code-numbers" aria-hidden="true">${numbers.join("")}</div>`;
}

function withReadReceipt(html, receipt) {
  if (!receipt) return html;
  const lastLi = html.lastIndexOf("</li>");
  if (/<\/li><\/[uo]l>$/.test(html)) {
    return html.slice(0, lastLi) + receipt + html.slice(lastLi);
  }
  if (html.endsWith("</table></div>")) {
    const lastCell = Math.max(
      html.lastIndexOf("</td>"),
      html.lastIndexOf("</th>"),
    );
    return html.slice(0, lastCell) + receipt + html.slice(lastCell);
  }
  if (/<div class="msg-heading[^\n]*<\/div>$/.test(html)) {
    return html.slice(0, -"</div>".length) + receipt + "</div>";
  }
  if (html.endsWith("</blockquote>")) {
    return html.slice(0, -"</blockquote>".length) + receipt + "</blockquote>";
  }
  if (html.endsWith("</code></pre></div></div>")) {
    return (
      html.slice(0, -"</div>".length) +
      `<span class="code-block-receipt">${receipt}</span></div>`
    );
  }
  return html + receipt;
}

function formatText(text) {
  // Normalise line endings up front. Textarea/clipboard content can carry CRLF
  // (or lone CR); leaving the \r in place defeats the \n-only fence regex and
  // trim below, which surfaces as a blank first line inside code blocks.
  text = text.replace(/\r\n?/g, "\n");

  // Strip the private-use sentinels that step 1 uses to stand in for extracted
  // code blocks. They are not typeable by accident, but nothing stopped a
  // message from *containing* them — and step 6 would then try to resolve a
  // placeholder that was never created, throw, and take down the render of
  // every message after it in the batch.
  // \uE004 to \uE007 do the same for links in _formatInline().
  text = text.replace(/[\uE002-\uE007]/g, "");

  // 1. Extract fenced code blocks before any escaping.
  // Strip the newline immediately before/after each fence so the block
  // element doesn't double up with the pre-wrap newline character.
  const blocks = [];
  let s = text.replace(
    /\n?```(?:([\w+#.-]*)[ \t]*\n)?([\s\S]{0,50000}?)```\n?/g,
    (_, lang, code) => {
      const idx = blocks.length;
      blocks.push({ lang: (lang ?? "").trim(), code });
      return `\uE002${idx}\uE003`;
    },
  );

  // 2. Escape HTML for the non-code portions. Quotes are escaped along with
  // &, < and > so a URL containing a double quote can't break out of the
  // href="" attribute the link step (5) builds and inject markup.
  const div = document.createElement("div");
  div.textContent = s;
  let safe = div.innerHTML.replaceAll('"', "&quot;").replaceAll("'", "&#39;");

  // 3–5. Block structure (quotes, lists), then the inline formatting inside
  // each block.
  safe = _formatBlocks(safe);

  // 6. Restore code blocks with syntax highlighting
  safe = safe.replace(/\uE002(\d+)\uE003/g, (_, i) => {
    const block = blocks[Number(i)];
    // Belt and braces: the strip above means user text can't forge a
    // placeholder, but an unresolvable one must never throw out of a render.
    if (!block) return "";
    const { lang, code } = block;
    const trimmed = code.replace(/^\n/, "").replace(/\n$/, "");
    const highlighted = _syntaxHighlight(trimmed, lang);
    const langLabel = lang
      ? `<span class="msg-code-lang">${escapeHtml(lang)}</span>`
      : `<span></span>`;
    const copyBtn = `<button class="code-copy-btn" data-msg-action="copy-code" title="Copy code" aria-label="Copy code">${_COPY_ICON}<span class="code-copy-label">Copy</span></button>`;
    return `<div class="msg-code-block"><div class="msg-code-header">${langLabel}${copyBtn}</div><div class="msg-code-body">${_lineNumbers(trimmed)}<pre class="msg-code-pre"><code>${highlighted}</code></pre></div></div>`;
  });

  // 7. Custom emoji (`:name:` → image). Last, so it can skip code and links.
  if (typeof applyCustomEmojiImages === "function") {
    safe = applyCustomEmojiImages(safe);
  }

  return safe;
}

const _COPY_ICON =
  '<svg class="code-copy-icon" aria-hidden="true" xmlns="http://www.w3.org/2000/svg" width="13" height="13" fill="currentColor" viewBox="0 0 16 16"><path fill-rule="evenodd" d="M4 2a2 2 0 0 1 2-2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2zm2-1a1 1 0 0 0-1 1v8a1 1 0 0 0 1 1h8a1 1 0 0 0 1-1V2a1 1 0 0 0-1-1zM2 5a1 1 0 0 0-1 1v8a1 1 0 0 0 1 1h8a1 1 0 0 0 1-1v-1h1v1a2 2 0 0 1-2 2H2a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h1v1z"/></svg>';
const _COPIED_ICON =
  '<svg class="code-copy-icon" aria-hidden="true" xmlns="http://www.w3.org/2000/svg" width="13" height="13" fill="currentColor" viewBox="0 0 16 16"><path d="M13.854 3.646a.5.5 0 0 1 0 .708l-7 7a.5.5 0 0 1-.708 0l-3.5-3.5a.5.5 0 1 1 .708-.708L6.5 10.293l6.646-6.647a.5.5 0 0 1 .708 0"/></svg>';

// Copy a code block's text, then show "Copied" with a tick for two seconds.
function copyCodeBlock(btn) {
  const code = btn.closest(".msg-code-block").querySelector("code");
  const show = (icon, label, copied) => {
    btn.innerHTML = `${icon}<span class="code-copy-label">${label}</span>`;
    btn.classList.toggle("copied", copied);
  };
  return navigator.clipboard
    .writeText(code.textContent)
    .then(() => {
      show(_COPIED_ICON, "Copied", true);
      clearTimeout(btn._copyTimer);
      btn._copyTimer = setTimeout(() => show(_COPY_ICON, "Copy", false), 2000);
    })
    .catch(() => {
      if (typeof showToast === "function") showToast("Couldn't copy the code.");
    });
}

// Whether *wrapper* is what surrounds the selection. Asterisks are counted,
// since the two of bold are not italic but the three of both are.
function _isWrapped(value, start, end, wrapper) {
  const mark = wrapper[0];
  let before = 0;
  let after = 0;
  while (value[start - 1 - before] === mark) before++;
  while (value[end + after] === mark) after++;
  const around = Math.min(before, after);
  return wrapper.length === 1 ? around % 2 === 1 : around >= 2;
}

// Put *wrapper* around the selection, or take it away if it is there.
function wrapSelection(el, wrapper) {
  const { selectionStart: start, selectionEnd: end, value } = el;
  const selected = value.slice(start, end);
  const n = wrapper.length;
  if (_isWrapped(value, start, end, wrapper)) {
    replaceText(el, start - n, end + n, selected, start - n, end - n);
  } else {
    const text = wrapper + selected + wrapper;
    replaceText(el, start, end, text, start + n, end + n);
  }
}

function _getVisualMsgs() {
  return Array.from(document.querySelectorAll("#chat .msg"));
}

function _visualSelectMsg(msgId) {
  if (visualMsgId) {
    const prev = document.getElementById(`msg-${visualMsgId}`);
    if (prev) prev.classList.remove("visual-selected");
  }
  visualMsgId = msgId;
  const el = document.getElementById(`msg-${msgId}`);
  if (!el) return;
  el.classList.add("visual-selected");
  el.scrollIntoView({ behavior: "smooth", block: "nearest" });
}

function enterVisualMode() {
  const msgs = _getVisualMsgs();
  if (!msgs.length) return;
  const last = msgs.at(-1);
  visualMode = true;
  document.getElementById("vim-mode-indicator").classList.add("active");
  _visualSelectMsg(last.id.replace("msg-", ""));
}

function exitVisualMode() {
  visualMode = false;
  if (visualMsgId) {
    const el = document.getElementById(`msg-${visualMsgId}`);
    if (el) el.classList.remove("visual-selected");
    visualMsgId = null;
  }
  document.getElementById("vim-mode-indicator").classList.remove("active");
}

function _visualMoveDown() {
  const msgs = _getVisualMsgs();
  const idx = msgs.findIndex((m) => m.id === `msg-${visualMsgId}`);
  if (idx === -1 || idx >= msgs.length - 1) return;
  _visualSelectMsg(msgs[idx + 1].id.replace("msg-", ""));
}

function _visualMoveUp() {
  const msgs = _getVisualMsgs();
  const idx = msgs.findIndex((m) => m.id === `msg-${visualMsgId}`);
  if (idx <= 0) return;
  _visualSelectMsg(msgs[idx - 1].id.replace("msg-", ""));
}

// Only the message box and an open edit take formatting. In a search or
// password field the markers would just be typed into it.
function _takesFormatting(el) {
  return el.id === "msg" || el.classList.contains("edit-input");
}

function _handleCtrlKey(e, isInput) {
  if (!isInput) {
    const items = Array.from(
      document.querySelectorAll("#sidebar-dynamic [data-channel]"),
    );
    if (!items.length) return;
    let currentIndex = items.findIndex((el) => el.dataset.channel === channel);
    if (currentIndex === -1) currentIndex = 0;
    if (e.key === "j") {
      switchChannel(items[(currentIndex + 1) % items.length].dataset.channel);
      e.preventDefault();
    }
    return;
  }
  if (!_takesFormatting(e.target)) return;
  if (e.key === "b") {
    e.preventDefault();
    wrapSelection(e.target, "**");
  } else if (e.key === "i") {
    e.preventDefault();
    wrapSelection(e.target, "*");
  } else if (e.key === "u") {
    e.preventDefault();
    wrapSelection(e.target, "__");
  } else if (e.key === "s") {
    e.preventDefault();
    wrapSelection(e.target, "~~");
  }
}

// Whether the current user may edit (c) or delete (d) a given message. The
// rendered DOM is the source of truth: an .edit-btn is emitted only for your own,
// non-system messages, so this needs no separate ownership check to drift out
// of step with the renderer. A poll can be deleted but not edited.
function _canModifyMsg(key, id) {
  const own = key === "d" ? ":is(.edit-btn, .poll-mine)" : ".edit-btn";
  return !!document.querySelector(`#msg-${id} ${own}`);
}

function _handleVisualKey(e) {
  const key = e.key;
  if (key === "j" || key === "ArrowDown") {
    e.preventDefault();
    _visualMoveDown();
    return;
  }
  if (key === "k" || key === "ArrowUp") {
    e.preventDefault();
    _visualMoveUp();
    return;
  }
  const id = visualMsgId;
  if (!id) return;
  e.preventDefault();
  if (key === "d" || key === "c") {
    _visualModifyMsg(key, id);
  } else if (key === "o") {
    exitVisualMode();
    startReply(id);
  } else if (key === "e") {
    exitVisualMode();
    document.querySelector(`#msg-${id} .react-btn`)?.click();
  } else if (key === "y") {
    _visualCopyMsg(id);
  } else if (key === "l") {
    void copyMessageLink(id);
  } else if (key === "p") {
    // Stay in visual mode: unlike reply or edit, pinning does not move focus
    // anywhere, so dropping the selection would just cost the user their place.
    void togglePin(id);
  } else if (key === "b") {
    // Same reasoning as "p": the private bookmark leaves the selection put.
    void toggleBookmark(id);
  } else if (key === "m") {
    exitVisualMode();
    void markUnread(id);
  }
}

// Edit (c) or delete (d) the highlighted message.
//
// The hover controls only offer these on your own messages, but the keyboard
// path used to run on whatever was highlighted. Pressing `c` on someone else's
// message replaced their text with an edit box that could only ever fail to
// save, and `d` produced a bare "Could not delete" with no hint as to why.
function _visualModifyMsg(key, id) {
  if (key === "c" && document.querySelector(`#msg-${id} .poll-mine`)) {
    showToast("A poll can't be edited once it is posted");
    return;
  }
  if (!_canModifyMsg(key, id)) {
    showToast(
      key === "d"
        ? "You can only delete your own messages"
        : "You can only edit your own messages",
    );
    return;
  }
  if (key === "d") {
    // Same two-step as the trash button: the first `d` arms the message's
    // delete control, a second `d` on the same message deletes it.
    if (requestDeleteMsg(id)) exitVisualMode();
    else showToast("Press d again to delete this message", "info");
    return;
  }
  exitVisualMode();
  startEdit(id);
}

function _visualCopyMsg(id) {
  const el = document.getElementById(`msg-text-${id}`);
  if (!el) return;
  // data-raw is the message as it was typed. innerText would drag in the
  // read-receipt ✓ that lives inside this div — so a copied message came out as
  // "ship it ✓" — and would have flattened the markdown along the way.
  const text = el.dataset.raw ?? el.innerText;
  navigator.clipboard
    .writeText(text)
    .then(() => showToast("Message copied", "success"))
    .catch(() => showToast("Could not copy — clipboard unavailable"));
}

// Half of a pending `gg`. Both the help dialog and docs/keyboard_shortcuts.rst
// have described `gg` as a two-press chord since the shortcut existed, but a
// lone `g` did it — so brushing the key while reading scrollback threw you to
// the very first message in the channel, hundreds of messages from where you
// were. 500 ms is the window the docs promise.
const GG_CHORD_MS = 500;
let _ggPending = false;
let _ggTimer = null;

function _armGg() {
  _ggPending = true;
  clearTimeout(_ggTimer);
  _ggTimer = setTimeout(() => {
    _ggPending = false;
  }, GG_CHORD_MS);
}

function _clearGg() {
  _ggPending = false;
  clearTimeout(_ggTimer);
}

// The start of the conversation, not just of what has been loaded of it.
async function _goToOldest(container) {
  const from = channel;
  let oldest = null;
  while (hasMoreHistory && oldest !== oldestLoadedTs) {
    oldest = oldestLoadedTs;
    await loadOlderMessages();
    if (channel !== from) return; // they opened another conversation
  }
  container.scrollTop = 0;
}

function _handleNormalKey(e) {
  const scrollContainer = document.getElementById("chat");
  const scrollRate = 200;
  // Any other key abandons a half-typed gg, the way vim does.
  if (e.key !== "g") _clearGg();
  if (e.key === "v") {
    e.preventDefault();
    enterVisualMode();
  } else if (e.key === "j") {
    scrollContainer.scrollBy({ top: scrollRate, behavior: "smooth" });
  } else if (e.key === "k") {
    scrollContainer.scrollBy({ top: -scrollRate, behavior: "smooth" });
  } else if (e.key === "d") {
    scrollContainer.scrollBy({ top: 2 * scrollRate, behavior: "smooth" });
  } else if (e.key === "u") {
    scrollContainer.scrollBy({ top: -2 * scrollRate, behavior: "smooth" });
  } else if (e.key === "G") {
    scrollContainer.scrollTop = scrollContainer.scrollHeight;
  } else if (e.key === "g") {
    if (_ggPending) {
      _clearGg();
      void _goToOldest(scrollContainer);
    } else {
      _armGg();
    }
  } else if (e.key === "i") {
    e.preventDefault();
    focusMessageInput();
  } else if (e.key === "o") {
    e.preventDefault();
    void openDmModal();
  } else if (e.key === "/" || e.key === "f") {
    e.preventDefault();
    startSearch();
  }
}

function _handleVimKey(e) {
  if (visualMode) {
    _handleVisualKey(e);
  } else {
    _handleNormalKey(e);
  }
}

// Close what is open, and only if nothing was, drop the reply being written.
function _handleEscape() {
  const popup = [...document.querySelectorAll(_POPUPS)].some(
    (el) => el.checkVisibility?.() && !el.hidden,
  );
  if (openModalStack.length) {
    // closeModal() gives the focus back to what opened the dialog.
    closeAllModalsAndFocusChat(false);
  } else if (popup) {
    closePopups();
    focusMessageInput();
  } else if (currentReplyId === null) {
    document.activeElement?.blur();
    closeAllModalsAndFocusChat();
  } else {
    cancelReply();
    focusMessageInput();
  }
}

const _POPUPS =
  "#reaction-picker, #emoji-picker, #codeblock-picker, #schedule-menu, #reminder-menu, #msg-menu";

function userInput(e) {
  const isInput = e.target.matches("input, textarea, select");
  // A dialog has the keyboard to itself, apart from Escape, which closes it.
  if (openModalStack.length && e.key !== "Escape") return;

  if (e.key === "Escape") {
    if (visualMode) {
      exitVisualMode();
      return;
    }
    _handleEscape();
  } else if (e.key === "?" && !isInput) {
    e.preventDefault();
    openHelp();
  }

  if (e.ctrlKey || e.metaKey) {
    _handleCtrlKey(e, isInput);
  } else if (!isInput) {
    _handleVimKey(e);
  }
}

// Debounce helper
function debounce(func, wait = 200) {
  let timeout;
  return function (...args) {
    clearTimeout(timeout);
    timeout = setTimeout(() => func.apply(this, args), wait);
  };
}

function focusChatContainer() {
  const chatContainer = document.getElementById("chat");
  if (!chatContainer) return;

  chatContainer.focus(); // focus the div
}

function closeAllModalsAndFocusChat(focusChat = true) {
  // Each overlay goes through its own close function rather than hiding the
  // element here: that is what unwinds the shared focus stack in chat-modals.js
  // (and, for Account and Members, backs out of any armed confirmation).
  closeDmModal();

  // Hide DM suggestions
  if (dmSuggestions.style.display === "block") {
    dmSuggestions.style.display = "none";
    resetDmSuggestions();
  }

  // Close the search dropdown if it's open
  closeSearchPanel();

  // Close private channel modals
  closeCreatePrivateChannel();
  closeRenameChannel();
  closeUsersModal();

  closeHelp();

  // Settings and Account. Account matters most: it holds the delete-account
  // buttons, so leaving it open when every other overlay dismisses on Escape
  // is the one place where the inconsistency is actively risky. closeAccount()
  // also backs out of the delete/change-password confirmation sub-views.
  closeSettings();
  if (typeof closeAccount === "function") closeAccount();
  if (typeof closeStatusEditor === "function") closeStatusEditor();
  if (typeof closeMeetingsModal === "function") closeMeetingsModal();
  if (typeof closeRoomModal === "function") closeRoomModal();
  if (typeof closePollDialog === "function") closePollDialog();
  if (typeof closePalette === "function") closePalette();
  if (typeof closeMeetingPrompt === "function") closeMeetingPrompt();

  // Reset DM input state
  if (dmUsersInput) {
    dmUsersInput.value = "";
  }

  if (focusChat) focusChatContainer();
}

function scrollIntoViewIfNeeded(el) {
  const container = searchResults;
  if (!el || !container) return;

  const containerTop = container.scrollTop;
  const containerBottom = containerTop + container.clientHeight;

  const elTop = el.offsetTop;
  const elBottom = elTop + el.offsetHeight;

  if (elTop < containerTop) {
    container.scrollTop = elTop;
  } else if (elBottom > containerBottom) {
    container.scrollTop = elBottom - container.clientHeight;
  }
}

// Jump to a search hit. revealMessage() (chat-links.js) owns the hard part: the
// target is usually outside the loaded page, so the history in between has to
// be pulled in before there is anything to scroll to.
function _goToSearchResult(msgChannel, msgId, ts) {
  closeSearchPanel();
  searchInput.blur();
  void revealMessage(msgChannel, msgId, ts);
}

// Collect the active filters into a query string. A date picker value is
// converted to epoch seconds in the viewer's local timezone; "Before" is made
// inclusive of the chosen day by advancing one day to the exclusive bound.
function buildSearchQuery() {
  const params = new URLSearchParams();
  const q = searchInput.value.trim();
  if (q) params.set("q", q);

  const from = searchFrom.value.trim();
  if (from) params.set("from", from);

  if (searchChannel.value) params.set("channel", searchChannel.value);

  if (searchStart.value) {
    const t = Date.parse(`${searchStart.value}T00:00:00`);
    if (!Number.isNaN(t)) params.set("start", String(t / 1000));
  }
  if (searchEnd.value) {
    // Up to the next midnight, which is not always 24 hours on.
    const t = new Date(`${searchEnd.value}T00:00:00`);
    t.setDate(t.getDate() + 1);
    if (!Number.isNaN(t.getTime())) params.set("end", String(t / 1000));
  }
  return params;
}

// An attachment has no text, so its file name stands in. The name follows the
// id the file is stored under.
function _searchResultText(msg) {
  return plainSearchText(msg.content) || (msg.filename || "").slice(33);
}

function _renderSearchResults(data, q) {
  searchResults.innerHTML = "";
  searchSelectedIndex = -1;

  // Newest first, as the server sent them, after any that contain the words
  // exactly as typed.
  const terms = searchTerms(q);
  const typed = terms.join(" ").toLowerCase();
  const found = data
    .map((msg) => ({ msg, text: _searchResultText(msg) }))
    .map((r) => ({ ...r, exact: r.text.toLowerCase().includes(typed) }))
    .sort((a, b) => Number(b.exact) - Number(a.exact));

  if (!found.length) {
    const empty = document.createElement("div");
    empty.className = "search-empty";
    empty.textContent = "No matching messages";
    searchResults.appendChild(empty);
    return;
  }

  found.forEach(({ msg, text }) => {
    const d = document.createElement("div");
    d.className = "search-result";
    const when = new Date(msg.ts * 1000).toLocaleString([], {
      month: "short",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    });
    const snippet = buildSearchSnippet(text, findTermIndices(terms, text));
    d.innerHTML =
      `<div class="search-result-meta">` +
      `<span class="search-result-chan">${escapeHtml(_searchChannelLabel(msg.channel))}</span>` +
      ` · ${when} · <b>${escapeHtml(msg.sender)}</b></div>` +
      `<div class="search-result-text">${snippet}</div>`;
    d.onclick = () => _goToSearchResult(msg.channel, msg.id, msg.ts);
    searchResults.appendChild(d);
  });
}

// Live search — re-runs whenever the keyword or any filter changes. Answers can
// overtake each other, so only the one to the latest question is shown.
let _searchNo = 0;
const runSearch = debounce(() => {
  const params = buildSearchQuery();
  const no = ++_searchNo;
  if ([...params.keys()].length === 0) {
    searchResults.innerHTML = "";
    return;
  }
  const q = searchInput.value.trim();
  void fetch(`/search_messages?${params.toString()}`)
    .then((r) => r.json())
    .then((data) => {
      if (no === _searchNo) _renderSearchResults(data, q);
    })
    .catch(() => {
      if (no !== _searchNo) return;
      searchResults.innerHTML = `<div class="search-empty">Couldn't search. Check your connection and try again.</div>`;
    });
}, 250);

searchInput.addEventListener("input", runSearch);
searchFrom.addEventListener("input", () => {
  updateSearchFromSuggestions();
  runSearch();
});
searchFrom.addEventListener("keydown", _onSearchFromKeydown);
searchFrom.addEventListener("blur", () => {
  // Delay so a mousedown selection is processed before the list disappears.
  setTimeout(hideSearchFromSuggestions, 120);
});
searchChannel.addEventListener("change", runSearch);
searchStart.addEventListener("change", runSearch);
searchEnd.addEventListener("change", runSearch);

searchInput.addEventListener("keydown", (e) => {
  const items = searchResults.querySelectorAll(".search-result");
  const hasResults = items.length > 0;

  if (!hasResults) return;

  if (e.key === "ArrowDown") {
    e.preventDefault();
    searchSelectedIndex = (searchSelectedIndex + 1) % items.length;
    updateSearchHighlight();
  } else if (e.key === "ArrowUp") {
    e.preventDefault();
    searchSelectedIndex =
      (searchSelectedIndex - 1 + items.length) % items.length;
    updateSearchHighlight();
  } else if (e.key === "Enter") {
    e.preventDefault();
    if (searchSelectedIndex >= 0) {
      items[searchSelectedIndex].click();
    }
  } else if (e.key === "Escape") {
    closeSearchPanel();
    searchInput.blur();
  }
});

// Open the conversation the page starts in: where the message link it was opened
// with points (chat-links.js), or the one that was open before a reload
// (chat-drafts.js), or "general".
//
// *sidebarReady* is loadSidebar()'s promise. It brings the names of private
// channels, without which switching to one would title it "private:3", and says
// which conversations still exist.
async function startConversation(sidebarReady) {
  const target = takePendingMessage();
  const last = target ? null : globalThis.lastChannel?.();
  if ((target ?? { channel: last ?? channel }).channel !== channel) {
    document.getElementById("chan").innerText = "";
    await Promise.resolve(sidebarReady).catch(() => {});
    const fallback = channel;
    // Nothing is open yet, so there is no draft to put away.
    setChannel(null);
    if (target) {
      await revealMessage(target.channel, target.id, target.ts);
      globalThis.revealLine?.(target.id, target.hash);
      return;
    }
    if (_inSidebar(last)) {
      switchChannel(last);
      return;
    }
    setChannel(fallback);
  }

  // switchChannel() returns early for the channel that is already open, so do
  // here what it would have done.
  document.getElementById("chan").innerText = channel;
  globalThis.restoreDraft?.(channel);
  void updateMembersCount();
  void refreshPins();
  if (target)
    void revealMessage(target.channel, target.id, target.ts).then(() =>
      globalThis.revealLine?.(target.id, target.hash),
    );

  // Everything that changes from here on (messages, presence, typing, badges,
  // calls and so on) arrives over a single Server-Sent Events stream; see
  // chat-events.js. Load the first page, then open the stream at the cursor
  // that load reached. Connecting straight away would open the stream at
  // after=0 and have it deliver the channel's entire history, defeating the
  // paging. If that first load fails (server not up yet, link down), still open
  // the stream: EventSource keeps retrying on its own and the connection banner
  // reports the state, whereas an unhandled rejection here would leave the app
  // with no live stream at all and no way back short of a reload.
  await fetchMessages().catch(() => {});
  connectEvents();
}

function _inSidebar(ch) {
  return [...document.querySelectorAll("#sidebar-dynamic .sidebar-item")].some(
    (el) => el.dataset.channel === ch,
  );
}

// Startup
document.addEventListener("DOMContentLoaded", () => {
  initFavicon();
  void startConversation(loadSidebar());
  void fetchMentions();
  // Bookmarks span every channel, so they load once here rather than on each
  // switch; the SSE stream keeps them current after that.
  void refreshBookmarks();
  // Announce presence immediately on load rather than waiting for the first input event.
  sendPresence(document.visibilityState === "visible" ? "active" : "hidden");

  // Heartbeat: refresh last_seen even when the presence state hasn't changed.
  // Without this, a user who stays "active" for >1 hour would appear offline
  // because sendPresence deduplicates and never re-sends the same state.
  setInterval(() => {
    if (currentPresence !== "offline") {
      fetch("/presence", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ state: currentPresence }),
      }).catch(() => {
        // See sendPresence(): a missed heartbeat is self-correcting, and the
        // connection banner is what tells the user the link is down.
      });
    }
  }, 30_000);

  setInterval(() => {
    if (
      document.visibilityState === "visible" &&
      Date.now() - lastActivity > 300_000 &&
      !idleSent
    ) {
      sendPresence("idle");
      setIdleSent(true);
    }
  }, 5000);
});

// ── Link previews ─────────────────────────────────────────────────────────────

function _previewOgEl(data) {
  const wrap = document.createElement("div");
  wrap.className = "preview-og";

  if (data.image) {
    const img = document.createElement("img");
    img.className = "preview-og-thumb";
    img.src = data.image;
    img.loading = "lazy";
    img.addEventListener("error", () => img.remove());
    wrap.appendChild(img);
  }

  const text = document.createElement("div");
  text.className = "preview-og-text";

  const domainEl = document.createElement("div");
  domainEl.className = "preview-og-domain";
  domainEl.textContent = data.domain;
  text.appendChild(domainEl);

  const titleEl = document.createElement("a");
  titleEl.className = "preview-og-title";
  titleEl.href = data.url;
  titleEl.target = "_blank";
  titleEl.rel = "noopener noreferrer";
  titleEl.textContent = data.title;
  text.appendChild(titleEl);

  if (data.description) {
    const descEl = document.createElement("div");
    descEl.className = "preview-og-desc";
    descEl.textContent = data.description;
    text.appendChild(descEl);
  }

  wrap.appendChild(text);
  return wrap;
}

// ── Pull-request card (Bitbucket) ────────────────────────────────────────────

const _PR_STATE_LABELS = {
  open: "Open",
  merged: "Merged",
  declined: "Declined",
  superseded: "Superseded",
};

// "5m ago", "3h ago", "2d ago", or a date once it is over a month old.
function _prUpdatedText(iso, now = Date.now()) {
  const t = Date.parse(iso);
  if (!Number.isFinite(t)) return "";
  const s = Math.max(0, Math.round((now - t) / 1000));
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)}m ago`;
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`;
  if (s < 30 * 86400) return `${Math.floor(s / 86400)}d ago`;
  return new Date(t).toLocaleDateString();
}

const _plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;

function _prEl(tag, className, text) {
  const el = document.createElement(tag);
  el.className = className;
  if (text !== undefined) el.textContent = text;
  return el;
}

// The review / comment / updated line, e.g.
// "2 of 3 approved · 1 change requested · 5 comments · updated 3h ago".
function _prStatsEl(data) {
  const stats = _prEl("div", "preview-pr-stats");
  const add = (text, cls = "") => {
    if (stats.childElementCount) stats.append(" · ");
    stats.appendChild(_prEl("span", cls, text));
  };
  if (data.reviewers) {
    add(
      `${data.approvals} of ${data.reviewers} approved`,
      data.approvals ? "pr-approved" : "",
    );
  } else if (data.approvals) {
    add(`${data.approvals} approved`, "pr-approved");
  }
  if (data.changes_requested) {
    add(`${data.changes_requested} requested changes`, "pr-changes-requested");
  }
  add(_plural(data.comments || 0, "comment"));
  const updated = _prUpdatedText(data.updated);
  if (updated) add(`updated ${updated}`);
  return stats;
}

function _previewPrEl(data) {
  const state = data.draft && data.state === "open" ? "draft" : data.state;
  const wrap = _prEl("div", `preview-pr pr-${state}`);

  const head = _prEl("div", "preview-pr-head");
  head.appendChild(
    _prEl(
      "span",
      "preview-pr-state",
      state === "draft" ? "Draft" : _PR_STATE_LABELS[state] || state,
    ),
  );
  head.appendChild(
    _prEl("span", "preview-pr-repo", `${data.repo} · #${data.number}`),
  );
  wrap.appendChild(head);

  const title = _prEl("a", "preview-pr-title", data.title);
  title.href = data.url;
  title.target = "_blank";
  title.rel = "noopener noreferrer";
  wrap.appendChild(title);

  if (data.source_branch || data.dest_branch) {
    const branches = _prEl("div", "preview-pr-branches");
    if (data.author) branches.append(`${data.author} · `);
    branches.appendChild(_prEl("code", "", data.source_branch));
    branches.append(" → ");
    branches.appendChild(_prEl("code", "", data.dest_branch));
    wrap.appendChild(branches);
  }

  if (data.description) {
    wrap.appendChild(_prEl("div", "preview-pr-desc", data.description));
  }

  wrap.appendChild(_prStatsEl(data));
  return wrap;
}

// ── Syntax highlighter ───────────────────────────────────────────────────────

const _EXT_TO_LANG = {
  py: "python",
  pyx: "python",
  pyi: "python",
  python: "python",
  python3: "python",
  js: "js",
  mjs: "js",
  cjs: "js",
  ts: "js",
  tsx: "js",
  jsx: "js",
  javascript: "js",
  typescript: "js",
  c: "c",
  h: "c",
  cpp: "c",
  cc: "c",
  cxx: "c",
  hpp: "c",
  hxx: "c",
  cplusplus: "c",
  "c++": "c",
  sh: "sh",
  bash: "sh",
  zsh: "sh",
  shell: "sh",
  makefile: "make",
  mk: "make",
  make: "make",
  cmake: "cmake",
  groovy: "groovy",
  gradle: "groovy",
  jenkinsfile: "groovy",
  vhd: "vhdl",
  vhdl: "vhdl",
  v: "verilog",
  vh: "verilog",
  sv: "verilog",
  svh: "verilog",
  verilog: "verilog",
  java: "java",
  go: "go",
  golang: "go",
  rs: "rust",
  rust: "rust",
  xml: "xml",
  xsl: "xml",
  xslt: "xml",
  xsd: "xml",
  svg: "xml",
  html: "xml",
  htm: "xml",
  diff: "diff",
  patch: "diff",
};

const _HL_RULES = (() => {
  // Plain string (double or single quoted, single-line, with escape sequences)
  const STR = /"[^"\\\n]*(?:\\.[^"\\\n]*)*"|'[^'\\\n]*(?:\\.[^'\\\n]*)*'/y; // NOSONAR
  // Python strings: optional f/b/r/u prefix before the quote
  const STR_PY =
    /(?:[fFbBrRuU]|rb|br|RB|BR|fr|rf)?(?:"[^"\\\n]*(?:\\.[^"\\\n]*)*"|'[^'\\\n]*(?:\\.[^'\\\n]*)*')/y; // NOSONAR
  const NUM_HEX = /\b0x[\da-fA-F]+[uUlL]*/y;
  const NUM_DEC = /\b\d+(?:\.\d+)?(?:[eE][+-]?\d+)?[fFlLuU]*\b/y;
  const CMT_SL = /\/\/[^\n]*/y;
  const CMT_BLK = /\/\*[\s\S]*?\*\//y; // [\s\S] handles multi-line in inline code blocks
  const CMT_HSH = /#[^\n]*/y;
  const CMT_DASH = /--[^\n]*/y;
  const MK_VAR = /\$[@<^*%?|]|\$\([^)]*\)|\$\{[^}]*\}/y;
  const CM_VAR = /\$(?:ENV|CACHE)?\{[^}]*\}/y;
  const SH_VAR = /\$\{[^}]*\}|\$[@#?$!*-]|\$\w+/y;
  const VL_NUM = /\d+\s*'\s*[bBoOdDhH][0-9a-fA-FxXzZ_]*/y;
  const VL_DIR = /`\w+/y;
  const PP_DIR = /#\s*\w+/y;
  const INCL_ANG = /<[^\s>][^>\n]*>/y;
  const DEC_PY = /@[\w.]+/y;
  const kw = (s) =>
    new RegExp(String.raw`\b(?:${s.trim().replaceAll(/\s+/g, "|")})\b`, "y");
  const kwi = (s) =>
    new RegExp(String.raw`\b(?:${s.trim().replaceAll(/\s+/g, "|")})\b`, "yi");

  return {
    diff: [
      [/^(?:\+\+\+|---|diff|index) [^\n]*/my, "cmt"],
      [/^@@[^\n]*/my, "dec"],
      [/^\+[^\n]*/my, "add"],
      [/^-[^\n]*/my, "del"],
    ],
    python: [
      [STR_PY, "str"],
      [CMT_HSH, "cmt"],
      [DEC_PY, "dec"],
      [
        kw(
          "False None True and as assert async await break class continue def del elif else except finally for from global if import in is lambda nonlocal not or pass raise return try while with yield match case",
        ),
        "kw",
      ],
      [
        kw(
          "bool bytes bytearray complex dict float frozenset int list memoryview object set str tuple type Exception BaseException ValueError TypeError KeyError IndexError AttributeError RuntimeError StopIteration NotImplementedError OSError IOError FileNotFoundError PermissionError NameError ImportError ModuleNotFoundError ArithmeticError ZeroDivisionError OverflowError",
        ),
        "type",
      ],
      [
        kw(
          "abs all any ascii bin callable chr compile delattr dir divmod enumerate eval exec filter format getattr globals hasattr hash help hex id input isinstance issubclass iter len locals map max min next oct open ord pow print repr reversed round setattr slice sorted staticmethod classmethod property super sum vars zip",
        ),
        "bi",
      ],
      [NUM_HEX, "num"],
      [NUM_DEC, "num"],
    ],
    js: [
      [STR, "str"],
      [CMT_BLK, "cmt"],
      [CMT_SL, "cmt"],
      [
        kw(
          "async await break case catch class const continue debugger default delete do else export extends false finally for function if import in instanceof let new null of return static super switch this throw true try typeof undefined var void while with yield",
        ),
        "kw",
      ],
      [
        kw(
          "Array Boolean Date Error Function JSON Map Math Number Object Promise Proxy Reflect RegExp Set String Symbol WeakMap WeakSet console document window globalThis parseInt parseFloat isNaN isFinite encodeURIComponent decodeURIComponent setTimeout clearTimeout setInterval clearInterval fetch",
        ),
        "bi",
      ],
      [NUM_HEX, "num"],
      [NUM_DEC, "num"],
    ],
    c: [
      [STR, "str"],
      [CMT_BLK, "cmt"],
      [CMT_SL, "cmt"],
      [PP_DIR, "dec"],
      [INCL_ANG, "str"],
      [
        kw(
          "auto break case continue default do else enum extern for goto if inline return sizeof static struct switch typedef union while namespace class template typename public private protected virtual override new delete this throw try catch operator nullptr NULL true false const_cast static_cast dynamic_cast reinterpret_cast using constexpr consteval constinit noexcept explicit friend mutable volatile register co_await co_return co_yield requires concept",
        ),
        "kw",
      ],
      [
        kw(
          "bool char double float int long short signed unsigned void wchar_t char8_t char16_t char32_t int8_t int16_t int32_t int64_t uint8_t uint16_t uint32_t uint64_t size_t ptrdiff_t ssize_t intptr_t uintptr_t auto",
        ),
        "type",
      ],
      [NUM_HEX, "num"],
      [NUM_DEC, "num"],
    ],
    sh: [
      [STR, "str"],
      [CMT_HSH, "cmt"],
      [SH_VAR, "var"],
      [
        kw(
          "if then else elif fi for while until do done case esac in function return local export readonly declare typeset select time coproc",
        ),
        "kw",
      ],
      [
        kw(
          "echo printf read cd pwd source alias unalias set unset shift trap exec eval exit test true false grep sed awk find sort cut xargs mkdir rm cp mv cat head tail",
        ),
        "bi",
      ],
      [NUM_HEX, "num"],
      [NUM_DEC, "num"],
    ],
    make: [
      [CMT_HSH, "cmt"],
      [MK_VAR, "var"],
      [
        kw(
          "ifeq ifneq ifdef ifndef else endif include override export unexport define endef undefine",
        ),
        "kw",
      ],
    ],
    groovy: [
      [STR, "str"],
      [CMT_BLK, "cmt"],
      [CMT_SL, "cmt"],
      [DEC_PY, "dec"], // @Library, @NonCPS and other annotations
      [
        kw(
          "as assert break case catch class const continue def default do else enum extends false finally for goto if implements import in instanceof interface new null package return super switch this throw throws trait true try while abstract final native private protected public static strictfp synchronized transient volatile var",
        ),
        "kw",
      ],
      [
        kw(
          "boolean byte char double float int long short void String Object List Map Set Boolean Integer Long Double Float Number BigDecimal BigInteger Closure GString",
        ),
        "type",
      ],
      [
        kw(
          "pipeline agent stages stage steps script environment options parameters triggers tools when post always success failure unstable changed cleanup parallel matrix node sh bat echo dir withEnv withCredentials checkout git input timeout retry build archiveArtifacts junit stash unstash error catchError readFile writeFile fileExists emailext docker label",
        ),
        "bi",
      ],
      [NUM_HEX, "num"],
      [NUM_DEC, "num"],
    ],
    cmake: [
      [STR, "str"],
      [CMT_HSH, "cmt"],
      [CM_VAR, "var"],
      [
        kwi(
          "if else elseif endif foreach endforeach while endwhile function endfunction macro endmacro return break continue cmake_minimum_required cmake_policy project add_executable add_library add_subdirectory target_link_libraries target_include_directories target_compile_options target_compile_definitions target_sources target_precompile_headers target_link_directories target_link_options set unset option message string list math include find_package find_library find_path find_program find_file install configure_file file execute_process add_custom_command add_custom_target add_test enable_testing enable_language include_directories link_directories link_libraries get_filename_component get_target_property set_target_properties set_property get_property add_definitions add_compile_options add_compile_definitions add_link_options cmake_parse_arguments mark_as_advanced check_cxx_compiler_flag check_c_compiler_flag check_include_file check_function_exists include_guard block endblock FetchContent_Declare FetchContent_MakeAvailable FetchContent_GetProperties FetchContent_Populate ExternalProject_Add ExternalProject_Get_Property target_compile_features write_basic_package_version_file configure_package_config_file",
        ),
        "kw",
      ],
      [
        kwi(
          "ON OFF TRUE FALSE YES NO NOTFOUND PUBLIC PRIVATE INTERFACE SHARED STATIC MODULE OBJECT ALIAS IMPORTED STATUS WARNING SEND_ERROR FATAL_ERROR DEPRECATION REQUIRED COMPONENTS OPTIONAL_COMPONENTS DESTINATION FILES PROGRAMS DIRECTORY TARGETS STREQUAL STRLESS STRGREATER EQUAL LESS GREATER MATCHES EXISTS IS_DIRECTORY IS_ABSOLUTE DEFINED COMMAND POLICY APPEND PREPEND VERSION",
        ),
        "type",
      ],
      [NUM_HEX, "num"],
      [NUM_DEC, "num"],
    ],
    vhdl: [
      [STR, "str"],
      [CMT_DASH, "cmt"],
      [
        kwi(
          "abs access after alias all and architecture array assert attribute begin block body buffer bus case component configuration constant disconnect downto else elsif end entity exit file for function generate generic group guarded if impure in inertial inout is label library linkage literal loop map mod nand new next nor not null of on open or others out package port postponed procedure process pure range record register reject rem report return rol ror select severity shared signal sla sll sra srl subtype then to transport type unaffected units until use variable wait when while with xnor xor",
        ),
        "kw",
      ],
      [
        kwi(
          "std_logic std_logic_vector std_ulogic std_ulogic_vector unsigned signed integer natural positive boolean bit bit_vector character string real time severity_level line text side width rising_edge falling_edge to_integer to_unsigned to_signed to_std_logic_vector to_bitvector conv_integer conv_std_logic_vector resize shift_left shift_right ieee std_logic_1164 numeric_std numeric_bit std_textio textio work",
        ),
        "type",
      ],
      [NUM_HEX, "num"],
      [NUM_DEC, "num"],
    ],
    verilog: [
      [STR, "str"],
      [CMT_BLK, "cmt"],
      [CMT_SL, "cmt"],
      [VL_DIR, "dec"],
      [
        kw(
          "always always_comb always_ff always_latch assign automatic begin buf bufif0 bufif1 case casex casez deassign default defparam disable edge else end endcase endfunction endgenerate endmodule endprimitive endspecify endtable endtask event for force forever fork function generate genvar if initial inout input join localparam macromodule module nand negedge nor not or output parameter posedge primitive release repeat return specify specparam supply0 supply1 table task tri tri0 tri1 triand trior trireg wait wand while wire wor xnor xor bit byte chandle class clocking const constraint covergroup coverpoint do endclass endclocking endgroup endinterface endpackage endprogram enum extends final foreach iff import inside interface join_any join_none local modport new null package priority program property protected pure rand randc randcase ref sequence shortint shortreal static string struct super this typedef union unique unique0 var virtual void with within intersect bind checker endchecker cover expect global matches soft solve until",
        ),
        "kw",
      ],
      [
        kw(
          "logic reg integer real realtime signed unsigned int longint byte shortint time bit chandle event",
        ),
        "type",
      ],
      [VL_NUM, "num"],
      [NUM_HEX, "num"],
      [NUM_DEC, "num"],
    ],
    java: [
      [STR, "str"],
      [CMT_BLK, "cmt"],
      [CMT_SL, "cmt"],
      [
        kw(
          "abstract assert break case catch class const continue default do else enum extends final finally for goto if implements import instanceof interface native new null package private protected public return static strictfp super switch synchronized this throw throws transient try volatile while true false record sealed permits yield var",
        ),
        "kw",
      ],
      [
        kw(
          "boolean byte char double float int long short void String Integer Long Double Float Boolean Byte Short Character Object Number Exception RuntimeException Error List Map Set Collection ArrayList HashMap HashSet LinkedList Optional Stream Iterator Iterable Comparable Cloneable Runnable Callable",
        ),
        "type",
      ],
      [NUM_HEX, "num"],
      [NUM_DEC, "num"],
    ],
    go: [
      [STR, "str"],
      [CMT_BLK, "cmt"],
      [CMT_SL, "cmt"],
      [
        kw(
          "break case chan const continue default defer else fallthrough for func go goto if import interface map package range return select struct switch type var nil true false iota",
        ),
        "kw",
      ],
      [
        kw(
          "any error bool byte rune string int int8 int16 int32 int64 uint uint8 uint16 uint32 uint64 uintptr float32 float64 complex64 complex128",
        ),
        "type",
      ],
      [
        kw(
          "append cap clear close complex copy delete imag len make max min new panic print println real recover",
        ),
        "bi",
      ],
      [NUM_HEX, "num"],
      [NUM_DEC, "num"],
    ],
    rust: [
      [STR, "str"],
      [CMT_BLK, "cmt"],
      [CMT_SL, "cmt"],
      [
        kw(
          "as async await break const continue crate dyn else enum extern false fn for if impl in let loop match mod move mut pub ref return self Self static struct super trait true type union unsafe use where while",
        ),
        "kw",
      ],
      [
        kw(
          "i8 i16 i32 i64 i128 isize u8 u16 u32 u64 u128 usize f32 f64 bool char str String Option Result Vec Box Arc Rc HashMap HashSet BTreeMap BTreeSet Some None Ok Err",
        ),
        "type",
      ],
      [NUM_HEX, "num"],
      [NUM_DEC, "num"],
    ],
    xml: [
      [/<!--[\s\S]*?-->/y, "cmt"], // comments
      [/<!\[CDATA\[[\s\S]*?\]\]>/y, "str"], // CDATA content
      [/<\?[\s\S]*?\?>/y, "dec"], // processing instructions
      [/<!(?!--)[^>]*>/y, "dec"], // DOCTYPE / declarations
      [/<\/?[\w:.-]+/y, "kw"], // <tagName or </tagName
      [/\/?>/y, "kw"], // > or />
      [/[\w:.-]+(?=\s*=)/y, "var"], // attribute names (before =)
      [/"[^"]*"|'[^']*'/y, "str"], // attribute values
    ],
  };
})();

function _syntaxHighlight(text, ext) {
  const _esc = (s) =>
    s.replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;");
  const lang = _EXT_TO_LANG[(ext || "").toLowerCase()];
  const rules = lang ? _HL_RULES[lang] : null;
  if (!rules) return _esc(text);

  let out = "",
    plain = "",
    i = 0;
  while (i < text.length) {
    let hit = false;
    for (const [re, cls] of rules) {
      re.lastIndex = i;
      const m = re.exec(text);
      if (m) {
        if (plain) {
          out += _esc(plain);
          plain = "";
        }
        out += `<span class="hl-${cls}">${_esc(m[0])}</span>`;
        i += m[0].length;
        hit = true;
        break;
      }
    }
    if (!hit) plain += text[i++];
  }
  return out + _esc(plain);
}

// ─────────────────────────────────────────────────────────────────────────────

// Resolve the highlighter language from a basename, covering extensionless
// files (Jenkinsfile → groovy, Makefile → make) the server can't key off an
// extension. Falls back to the server-provided language (the file extension).
function _previewLang(filename, language) {
  const base = (filename || "").toLowerCase();
  if (base === "cmakelists.txt") return "cmake";
  if (base.startsWith("jenkinsfile")) return "groovy";
  if (base === "makefile" || base === "gnumakefile") return "make";
  return language || "";
}

function _previewCodeEl(data) {
  const wrap = document.createElement("div");
  wrap.className = "preview-code";

  const header = document.createElement("div");
  header.className = "preview-code-header";

  if (data._fileChip) {
    // Uploaded file: reuse the download chip (logo + name + size) as the
    // header instead of a duplicate plain filename link. Moving it here
    // removes it as a standalone sibling, so the file shows as one card.
    header.appendChild(data._fileChip);
  } else {
    const link = document.createElement("a");
    link.href = data.url;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    link.textContent = data.filepath;
    header.appendChild(link);
  }

  if (data.highlight_start) {
    const rangeEl = document.createElement("span");
    rangeEl.className = "preview-code-range";
    const end = data.highlight_end || data.highlight_start;
    rangeEl.textContent =
      data.highlight_start === end
        ? ` · line ${data.highlight_start}`
        : ` · lines ${data.highlight_start}–${end}`;
    header.appendChild(rangeEl);
  }
  wrap.appendChild(header);

  const pre = document.createElement("pre");
  pre.className = "preview-code-body";

  const codeLines = data.code.split("\n");
  const firstNum = data.first_line_num || 1;
  const hlStart = data.highlight_start;
  const hlEnd = data.highlight_end || hlStart;
  const codeLang = _previewLang(data.filename, data.language);

  codeLines.forEach((line, i) => {
    const lineNum = firstNum + i;
    const isHl = hlStart && lineNum >= hlStart && lineNum <= hlEnd;

    const row = document.createElement("span");
    row.className = "code-row" + (isHl ? " hl" : "");

    const ln = document.createElement("span");
    ln.className = "ln";
    ln.textContent = lineNum;
    row.appendChild(ln);

    const content = document.createElement("span");
    content.innerHTML = _syntaxHighlight(line, codeLang);
    row.appendChild(content);

    pre.appendChild(row);
    // No \n text node — display:block on .code-row already creates line breaks
  });

  wrap.appendChild(pre);

  if (hlStart) {
    requestAnimationFrame(() => {
      const hlRow = pre.querySelector(".code-row.hl");
      if (hlRow) {
        pre.scrollTop =
          hlRow.offsetTop - pre.clientHeight / 2 + hlRow.clientHeight / 2;
      }
    });
  }

  return wrap;
}

const _previewObserver = new IntersectionObserver(
  (entries) => {
    entries.forEach((entry) => {
      if (!entry.isIntersecting) return;
      _previewObserver.unobserve(entry.target);
      void attachPreview(entry.target);
    });
  },
  {
    root: document.getElementById("chat"),
    rootMargin: "300px 0px 300px 0px",
    threshold: 0,
  },
);

// Any uploaded (non-image) file may get a preview: the server decides whether
// it is text — by name for known source files, otherwise by sniffing its
// content — and answers {} for binaries, which then keep the plain chip.
function _msgHasPreviewableContent(msgEl) {
  if (msgEl.querySelector(".text a[href^='http']")) return true;
  return !!msgEl.querySelector("a.file-download[data-fn]");
}

function schedulePreview(msgEl) {
  if (!_msgHasPreviewableContent(msgEl)) return;
  _previewObserver.observe(msgEl);
}

function _attachPreviewEl(msgEl, data) {
  if (!data?.type) return;
  const previewEl = document.createElement("div");
  previewEl.className = "link-preview";
  if (data.type === "og") {
    previewEl.appendChild(_previewOgEl(data));
  } else if (data.type === "code") {
    previewEl.appendChild(_previewCodeEl(data));
  } else if (data.type === "pr") {
    previewEl.appendChild(_previewPrEl(data));
  }
  (msgEl.querySelector(".msg-body") || msgEl).appendChild(previewEl);
}

async function attachPreview(msgEl) {
  if (msgEl.querySelector(".link-preview")) return;
  // The fetch below is async, but the same message can be scheduled again while
  // it's in flight: a re-render (e.g. the SSE push echoing a just-sent message)
  // replaces the message body and re-observes the element, firing a second
  // attachPreview. Without a flag both calls clear the ".link-preview" guard
  // above and each append a card, so the preview shows twice. Mark the element
  // synchronously and bail on re-entry; the flag survives innerHTML rebuilds
  // because it lives on the message <div>, not its replaced children.
  if (msgEl.dataset.previewLoading === "1") return;
  msgEl.dataset.previewLoading = "1";
  try {
    // Priority 1: HTTP link in message text (Bitbucket file or pull request /
    // text file / OG). A meeting or message link has nothing to preview:
    // fetched by the server, it is only ever the login page.
    const firstLink = [...msgEl.querySelectorAll(".text a[href^='http']")].find(
      (a) =>
        !isMeetingUrl(a.href) &&
        !isMessageUrl(a.href) &&
        !a.classList.contains("auto-link"),
    );
    if (firstLink) {
      let data;
      try {
        const resp = await fetch(
          `/link_preview?url=${encodeURIComponent(firstLink.href)}`,
        );
        data = await resp.json();
      } catch {
        return;
      }
      if (msgEl.querySelector(".link-preview")) return;
      _attachPreviewEl(msgEl, data);
      return;
    }

    // Priority 2: uploaded text file attachment
    const fileLink = msgEl.querySelector("a.file-download[data-fn]");
    if (!fileLink) return;
    const fn = fileLink.dataset.fn;

    let data;
    try {
      const resp = await fetch(`/file_preview/${encodeURIComponent(fn)}`);
      data = await resp.json();
    } catch {
      return;
    }
    if (msgEl.querySelector(".link-preview")) return;
    // Fold the standalone download chip into the preview's header so the same
    // file isn't shown as two separate cards (chip + preview). Re-query it
    // rather than reusing the pre-fetch reference: a re-render during the fetch
    // may have replaced the chip node, and folding in a detached one would
    // leave the fresh chip standing alone beside the card.
    const chip = msgEl.querySelector("a.file-download[data-fn]");
    if (data?.type === "code" && chip) data._fileChip = chip;
    _attachPreviewEl(msgEl, data);
  } finally {
    delete msgEl.dataset.previewLoading;
  }
}

// Pinching adjusts the message font size rather than scaling the page. The
// browser's own zoom is switched off (touch-action in styles.css, and the
// gesture events iOS Safari zooms with are cancelled below), because zooming
// the page pushes the top bar and composer off screen and leaves the layout
// panning about. A pinch anywhere resizes the text between CHAT_FONT_MIN and
// CHAT_FONT_MAX; past either end it simply stops.
const CHAT_FONT_MIN = 11;
const CHAT_FONT_MAX = 22;
const CHAT_FONT_DEFAULT = 14;

function applyChatFontSize(size) {
  document.getElementById("chat").style.fontSize = size + "px";
  document.getElementById("msg").style.fontSize = size + "px";
  document.getElementById("typing-indicator").style.fontSize = size + "px";
  // The composer sizes itself to its content; re-measure at the new font size.
  globalThis.autosizeComposer?.();
}

(function () {
  // The saved size is an account preference (chat-settings.js), so it follows
  // the user between machines.
  const saved =
    typeof getPref === "function" ? getPref("chatFontSize") : undefined;
  let fontSize = Math.min(
    CHAT_FONT_MAX,
    Math.max(CHAT_FONT_MIN, Number(saved) || CHAT_FONT_DEFAULT),
  );
  applyChatFontSize(fontSize);

  // The size can also change from Settings or another device; start each
  // gesture from what is on screen rather than this closure's last value.
  function currentFontSize() {
    const px = Number.parseFloat(
      document.getElementById("chat").style.fontSize,
    );
    return Number.isFinite(px) ? px : fontSize;
  }

  function saveFontSize(size) {
    if (typeof saveChatFontSizeSoon === "function") saveChatFontSizeSoon(size);
  }

  let startDist = null;
  let startSize = fontSize;

  function pinchDist(touches) {
    const dx = touches[0].clientX - touches[1].clientX;
    const dy = touches[0].clientY - touches[1].clientY;
    return Math.hypot(dx, dy);
  }

  const chatEl = document.getElementById("chat");

  // A pinch over the full-screen image viewer belongs to the picture, not the
  // chat text behind it: there it does nothing at all.
  function inImageViewer(e) {
    return !!e.target?.closest?.("#image-viewer");
  }

  document.addEventListener(
    "touchstart",
    (e) => {
      if (e.touches.length === 2 && !inImageViewer(e)) {
        startDist = pinchDist(e.touches);
        startSize = currentFontSize();
      }
    },
    { passive: true },
  );

  document.addEventListener(
    "touchmove",
    (e) => {
      if (e.touches.length < 2) return;
      // Two fingers never scroll or zoom the page, wherever they land.
      e.preventDefault();
      if (startDist === null) return;
      const scale = pinchDist(e.touches) / startDist;
      const next = Math.min(
        CHAT_FONT_MAX,
        Math.max(CHAT_FONT_MIN, startSize * scale),
      );
      if (next === fontSize) return;
      fontSize = next;
      applyChatFontSize(fontSize);
    },
    { passive: false },
  );

  function endPinch(e) {
    if (e.touches.length >= 2 || startDist === null) return;
    startDist = null;
    saveFontSize(fontSize);
  }
  document.addEventListener("touchend", endPinch, { passive: true });
  document.addEventListener("touchcancel", endPinch, { passive: true });

  // iOS Safari zooms through its own gesture events and ignores both the
  // viewport's user-scalable and touch-action for them; cancelling them is
  // the only way to keep it from scaling the page.
  for (const type of ["gesturestart", "gesturechange", "gestureend"]) {
    document.addEventListener(type, (e) => e.preventDefault(), {
      passive: false,
    });
  }

  chatEl.addEventListener(
    "wheel",
    (e) => {
      if (!e.ctrlKey && !e.metaKey) return;
      e.preventDefault();
      fontSize = Math.min(
        CHAT_FONT_MAX,
        Math.max(CHAT_FONT_MIN, currentFontSize() - e.deltaY * 0.05),
      );
      applyChatFontSize(fontSize);
      saveFontSize(fontSize);
    },
    { passive: false },
  );
})();
