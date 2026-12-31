// Offers to format pasted code as a code block.
//
// The paste itself is left alone: the text goes in as usual, and a bar above
// the message box offers to wrap it, with the language guessed.

const CODE_PASTE_MIN_LINES = 2;
// The share of lines that must look like code. Prose rarely has more than the
// odd one.
const CODE_PASTE_SHARE = 0.5;
// How much of a paste is looked at. Its beginning says what it is, and this
// keeps a huge one from holding up the page.
const CODE_PASTE_SCAN_LINES = 200;
const CODE_PASTE_SCAN_WIDTH = 200;

const _words = (list) => new Set(list.split(" "));
// Words that start a statement when the line also ends like one…
const _BLOCK_WORDS = _words(
  "def class if elif else: for while try: except except: finally: with async",
);
// …and words that start one whatever follows.
const _DECLARATION_WORDS = _words(
  "import from const let var function export package func fn impl public private static return #include #define",
);
const _CODE_ENDINGS = [";", "{", "}", "};", ");", "})"];
const _SHELL_WORDS = _words(
  "$ sudo cd echo git pip pip3 npm apt apt-get curl make docker export source systemctl ssh mkdir chmod",
);
const _SQL_WORDS = _words("SELECT FROM WHERE INSERT UPDATE CREATE JOIN VALUES");
const _CODE_STARTS = ["}", ")", "]", "//", "/*", "#!", "@@ ", "</"];
const _ASSIGNMENT = /^[\w.[\]]+ ?[-+*|&:]?= ?[^=\s]/;
const _CALL = /^[\w.]+\([^)]*\)$/;
// Quotes, lists, tables and headings, which have formatting of their own.
const _MARKDOWN_LINE = /^(?:[-*+>|] ?|\d+[.)] |#{1,3} |https?:)/;

const _firstWord = (line) => line.split(" ", 1)[0];

function _isCodeLine(raw) {
  const line = raw.trim();
  const word = _firstWord(line);
  return (
    _CODE_ENDINGS.some((end) => line.endsWith(end)) ||
    _CODE_STARTS.some((start) => line.startsWith(start)) ||
    (_BLOCK_WORDS.has(word) && line.endsWith(":")) ||
    // Sentences start with some of these too, but with a capital or a full stop.
    ((_DECLARATION_WORDS.has(word) || _SHELL_WORDS.has(word)) &&
      !/[.?!,]$/.test(line)) ||
    _SQL_WORDS.has(word) ||
    raw.startsWith("  ") ||
    raw.startsWith("\t") ||
    _ASSIGNMENT.test(line) ||
    _CALL.test(line)
  );
}

// Each language with a test for a line, trimmed, that gives it away. The first
// language to match any line wins, so the more telling ones come first. The
// tags are those of CODE_BLOCK_LANGS.
const _startsWith = (list) => (line) =>
  list.split("|").some((start) => line.startsWith(start));
const _LANGUAGE_SIGNS = [
  { lang: "diff", sign: _startsWith("diff --git |@@ -") },
  {
    lang: "bash",
    sign: _startsWith("#!/bin/|#!/usr/bin/env bash|#!/usr/bin/env sh"),
  },
  {
    lang: "cpp",
    sign: (l) => l.includes("std::") || /^#include <\w+>/.test(l),
  },
  {
    lang: "c",
    sign: (l) =>
      _startsWith("#include |#define |#ifdef |#ifndef ")(l) ||
      /\bint\d+_t\b/.test(l),
  },
  { lang: "go", sign: (l) => /^package \w+$|^func [\w(]|\w := /.test(l) },
  { lang: "rust", sign: (l) => /^(?:pub )?fn \w|^let mut |^impl[ <]/.test(l) },
  {
    lang: "java",
    sign: (l) => /^(?:public|private) (?:static|final|class|void) /.test(l),
  },
  { lang: "python", sign: _isPythonLine },
  {
    lang: "vhdl",
    sign: (l) => /^(?:entity|architecture) \w+ (?:is|of)\b/i.test(l),
  },
  {
    lang: "verilog",
    sign: (l) => /^(?:module \w|endmodule|always ?@|always_ff)/.test(l),
  },
  {
    lang: "cmake",
    sign: _startsWith("cmake_minimum_required|add_executable(|target_"),
  },
  {
    lang: "typescript",
    sign: (l) => /^(?:export )?(?:interface|type) \w/.test(l),
  },
  {
    lang: "javascript",
    sign: (l) => /^(?:const|let|var) \w|=> |^function /.test(l),
  },
  {
    lang: "html",
    sign: (l) => /^<(?:!doctype|html|div|span|head|body|script)\b/i.test(l),
  },
  { lang: "xml", sign: (l) => /^<[?\w][^>]*>/.test(l) },
  { lang: "bash", sign: _startsWith("sudo |export |cd |echo |git |pip |apt ") },
];

function _isPythonLine(line) {
  if (line.startsWith("Traceback (most recent call last)")) return true;
  if (/^(?:from [\w.]+ import |import [\w.]+$)/.test(line)) return true;
  return _BLOCK_WORDS.has(_firstWord(line)) && line.endsWith(":");
}

function _scanLines(text) {
  return text
    .split("\n", CODE_PASTE_SCAN_LINES)
    .filter((line) => line.trim())
    .map((line) => line.slice(0, CODE_PASTE_SCAN_WIDTH));
}

function _isJson(text) {
  if (!"[{".includes(text.trim()[0] ?? " ")) return false;
  try {
    JSON.parse(text);
    return true;
  } catch {
    return false;
  }
}

function guessCodeLanguage(text) {
  if (_isJson(text)) return "json";
  const lines = _scanLines(text).map((line) => line.trim());
  return _LANGUAGE_SIGNS.find(({ sign }) => lines.some(sign))?.lang ?? "";
}

const _UNMISTAKABLE = _startsWith(
  "diff --git |@@ -|#!/|Traceback (most recent call last)",
);

function looksLikeCode(text) {
  const lines = _scanLines(text);
  if (lines.length < CODE_PASTE_MIN_LINES || text.includes("```")) return false;
  if (_isJson(text) || lines.some(_UNMISTAKABLE)) return true;
  if (lines.every((line) => _MARKDOWN_LINE.test(line.trim()))) return false;
  const code = lines.filter(_isCodeLine).length;
  return code / lines.length >= CODE_PASTE_SHARE;
}

// Whether position *at* is inside a code block that is already open.
function _insideFence(value, at) {
  return (value.slice(0, at).match(/^```/gm) || []).length % 2 === 1;
}

const pasteOffer = document.getElementById("paste-offer");
let _pasted = null; // { start, text, lang }

function hidePasteOffer() {
  _pasted = null;
  if (pasteOffer) pasteOffer.hidden = true;
}

function offerCodeFormat(start, text) {
  const lang = guessCodeLanguage(text);
  // The line break after the last line would show as an empty line.
  _pasted = { start, text: text.trimEnd(), lang };
  const name = CODE_BLOCK_LANGS.find(([, tag]) => tag && tag === lang)?.[0];
  document.getElementById("paste-offer-btn").textContent = name
    ? `Format as ${name}`
    : "Format as code";
  pasteOffer.hidden = false;
}

function acceptPasteOffer() {
  if (!_pasted) return;
  const { start, text, lang } = _pasted;
  hidePasteOffer();
  // The text may have moved if something was typed before it.
  const at = msgBox.value.startsWith(text, start)
    ? start
    : msgBox.value.indexOf(text);
  if (at === -1) return;
  msgBox.setSelectionRange(at, at + text.length);
  insertCodeBlock(lang);
  // Past the closing fence, to carry on writing.
  const end = msgBox.value.indexOf("\n```", msgBox.selectionStart) + 4;
  msgBox.setSelectionRange(end, end);
}

msgBox?.addEventListener("paste", (e) => {
  hidePasteOffer();
  if (e.defaultPrevented) return; // files, handled in chat.html
  // Textareas hold "\n" whatever the clipboard had.
  const text = (e.clipboardData?.getData("text/plain") || "").replace(
    /\r\n?/g,
    "\n",
  );
  const start = msgBox.selectionStart;
  if (!looksLikeCode(text) || _insideFence(msgBox.value, start)) return;
  offerCodeFormat(start, text);
});

// Gone once the text is: sent, deleted, or edited beyond recognition.
msgBox?.addEventListener("input", () => {
  if (_pasted && !msgBox.value.includes(_pasted.text)) hidePasteOffer();
});
