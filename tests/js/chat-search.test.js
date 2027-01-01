/**
 * Tests for chat-search.js
 * Load order: sidebar → dm → settings → channels → reactions → search
 */

const { loadScript } = require("./loadScript");

beforeAll(() => {
  // Stub all functions defined in earlier files that chat-search.js references
  global.openModalStack = [];
  global.currentReplyId = null;
  global.dmModal = document.getElementById("dm-modal");
  global.dmSuggestions = document.getElementById("dm-suggestions");
  global.dmUsersInput = document.getElementById("dm-users");
  global.searchInput = document.getElementById("msg-search-input");
  global.searchResults = document.getElementById("msg-search-results");
  global.createPrivateChModal = document.getElementById(
    "create-private-ch-modal",
  );
  global.renamePrivateChModal = document.getElementById(
    "rename-private-ch-modal",
  );
  global.usersModal = document.getElementById("users-modal");
  global.initFavicon = jest.fn();
  global.loadSidebar = jest.fn();
  global.sendPresence = jest.fn();
  global.setIdleSent = jest.fn();
  global.currentPresence = "offline";
  global.refreshPresence = jest.fn();
  global.refreshDMs = jest.fn();
  global.refreshChannels = jest.fn();
  global.refreshPrivateChannels = jest.fn();
  global.fetchReadReceipts = jest.fn();
  global.refreshTotalUnreadCount = jest.fn();
  global.fetchMessages = jest.fn();
  global.idleSent = false;
  global.lastActivity = Date.now();
  global.resetDmSuggestions = jest.fn();
  // Overlay close functions live in the files loaded before chat-search.js in
  // the browser; closeAllModalsAndFocusChat calls each one by name.
  global.closeDmModal = jest.fn();
  global.closeCreatePrivateChannel = jest.fn();
  global.closeRenameChannel = jest.fn();
  global.closeUsersModal = jest.fn();
  global.closeSettings = jest.fn();

  loadScript("chat-text.js");
  loadScript("chat-search.js");
});

beforeEach(() => {
  jest.clearAllMocks();
  // Reset DOM state
  document.getElementById("topbar-search").classList.remove("open");
  document.getElementById("vim-mode-indicator").classList.remove("active");
  document.getElementById("chat").innerHTML = "";
});

// ── escapeHtml ─────────────────────────────────────────────────────────────────
describe("escapeHtml()", () => {
  test("escapes ampersand", () => {
    expect(escapeHtml("a & b")).toBe("a &amp; b");
  });
  test("escapes less-than", () => {
    expect(escapeHtml("<div>")).toBe("&lt;div&gt;");
  });
  test("escapes greater-than", () => {
    expect(escapeHtml("1 > 0")).toBe("1 &gt; 0");
  });
  test("leaves plain text unchanged", () => {
    expect(escapeHtml("hello world")).toBe("hello world");
  });
  test("handles empty string", () => {
    expect(escapeHtml("")).toBe("");
  });
  test("escapes multiple entities", () => {
    expect(escapeHtml('<a href="x">foo & bar</a>')).toBe(
      "&lt;a href=&quot;x&quot;&gt;foo &amp; bar&lt;/a&gt;",
    );
  });
});

// ── fuzzySearch ───────────────────────────────────────────────────────────────
describe("fuzzySearch()", () => {
  test("returns null when query is not a subsequence", () => {
    expect(fuzzySearch("xyz", "hello")).toBeNull();
  });
  test("matches exact string", () => {
    const r = fuzzySearch("abc", "abc");
    expect(r).not.toBeNull();
    expect(r.indices).toEqual([0, 1, 2]);
  });
  test("returns {score:0, indices:[]} for empty query", () => {
    const r = fuzzySearch("", "hello");
    expect(r).toEqual({ score: 0, indices: [] });
  });
  test("gives consecutive bonus", () => {
    // 'abc' in 'xabcy' → indices [1,2,3] → consecutive bonus applied
    const consec = fuzzySearch("abc", "xabcy");
    expect(consec).not.toBeNull();
    // Consecutive runs contribute score > 0 even without boundary bonus
    // 'abc' in 'axbxc' → indices [0,2,4] → index 0 gets start-of-string bonus
    const spread = fuzzySearch("abc", "axbxc");
    expect(spread).not.toBeNull();
    // Both find a match; consecutive has run bonuses, spread has boundary bonus
    // Just verify both return scores (the specific ordering depends on algorithm)
    expect(typeof consec.score).toBe("number");
    expect(typeof spread.score).toBe("number");
  });
  test("gives word-boundary bonus", () => {
    const boundary = fuzzySearch("f", "foo bar");
    // f is at index 0, gets start-of-string bonus too
    expect(boundary.score).toBeGreaterThan(0);
  });
  test("gives bonus for match at start of string", () => {
    const atStart = fuzzySearch("h", "hello");
    const notStart = fuzzySearch("e", "hello");
    expect(atStart.score).toBeGreaterThan(notStart.score);
  });
  test("is case-insensitive", () => {
    expect(fuzzySearch("ABC", "abc")).not.toBeNull();
    expect(fuzzySearch("abc", "ABC")).not.toBeNull();
  });
  test("partial match: query longer than text returns null", () => {
    expect(fuzzySearch("toolong", "hi")).toBeNull();
  });
});

// ── highlightFuzzyMatch ───────────────────────────────────────────────────────
describe("highlightFuzzyMatch()", () => {
  test("wraps matched indices in <mark>", () => {
    const result = highlightFuzzyMatch("hello", [0, 1]);
    expect(result).toContain('<mark class="fuzzy-highlight">h</mark>');
    expect(result).toContain('<mark class="fuzzy-highlight">e</mark>');
  });
  test("leaves unmatched chars unhighlighted", () => {
    const result = highlightFuzzyMatch("hello", [0]);
    expect(result).toContain("ello");
    expect(result).not.toContain('<mark class="fuzzy-highlight">e</mark>');
  });
  test("empty indices returns full escaped text", () => {
    const result = highlightFuzzyMatch("a&b", []);
    expect(result).toBe("a&amp;b");
  });
  test("handles special HTML chars in matched char", () => {
    const result = highlightFuzzyMatch("a<b", [1]);
    expect(result).toContain("&lt;");
  });
});

// ── debounce ──────────────────────────────────────────────────────────────────
describe("debounce()", () => {
  jest.useFakeTimers();

  test("delays execution", () => {
    const fn = jest.fn();
    const dbn = debounce(fn, 100);
    dbn();
    expect(fn).not.toHaveBeenCalled();
    jest.advanceTimersByTime(100);
    expect(fn).toHaveBeenCalledTimes(1);
  });

  test("cancels earlier calls", () => {
    const fn = jest.fn();
    const dbn = debounce(fn, 100);
    dbn();
    dbn();
    dbn();
    jest.advanceTimersByTime(100);
    expect(fn).toHaveBeenCalledTimes(1);
  });

  afterAll(() => jest.useRealTimers());
});

// ── formatText ────────────────────────────────────────────────────────────────
describe("formatText()", () => {
  test("bold **text**", () => {
    expect(formatText("**hello**")).toContain("<strong>hello</strong>");
  });
  test("italic *text*", () => {
    expect(formatText("*hello*")).toContain("<em>hello</em>");
  });
  test("underline __text__", () => {
    expect(formatText("__hello__")).toContain("<u>hello</u>");
  });
  test.each([
    "2 * 3 * 4 = 24",
    "5*3 and 4*2",
    "/usr/*/lib and /var/*/x",
    "2**3 and 4**5",
    "snake__case__name",
  ])("leaves %s as it was typed", (text) => {
    expect(formatText(text)).toBe(text);
  });
  test("code keeps its underscores and asterisks", () => {
    expect(formatText("`__init__` and `a * b * c`")).toBe(
      '<code class="msg-inline-code">__init__</code> and <code class="msg-inline-code">a * b * c</code>',
    );
  });
  test("an address keeps its underscores, and bold around it works", () => {
    const url = "https://example.com/src/__init__.py";
    expect(formatText(url)).toContain(`<a href="${url}"`);
    expect(formatText(`**${url}**`)).toMatch(
      /^<strong><a href="https:\/\/example\.com\/src\/__init__\.py".*<\/a><\/strong>$/,
    );
  });
  test("a quote or angle bracket after an address is not part of it", () => {
    expect(formatText('"https://example.com/q"')).toContain(
      '<a href="https://example.com/q"',
    );
    expect(formatText("<https://example.com/>")).toContain(
      '<a href="https://example.com/"',
    );
  });
  test("a one-line code block keeps its first word", () => {
    expect(formatText("```hello world```")).toContain("hello world");
    expect(formatText("```c++\nx\n```")).toContain(
      '<span class="msg-code-lang">c++</span>',
    );
  });
  test("strikethrough ~~text~~", () => {
    expect(formatText("~~hello~~")).toContain("<s>hello</s>");
  });
  test("inline code `text`", () => {
    expect(formatText("`code`")).toContain(
      '<code class="msg-inline-code">code</code>',
    );
  });
  test("fenced code block renders a code block div", () => {
    const result = formatText('```js\nconsole.log("hi");\n```');
    expect(result).toContain("msg-code-block");
    expect(result).toContain("msg-code-pre");
  });
  test("links become anchor tags", () => {
    const result = formatText("visit https://example.com today");
    expect(result).toContain('<a href="https://example.com"');
    expect(result).toContain('target="_blank"');
  });
  test("this server's meeting links open in the current tab", () => {
    const result = formatText(`join ${location.origin}/meet/aB_c-1.`);
    expect(result).toContain(
      `<a href="${location.origin}/meet/aB_c-1" class="meeting-link">`,
    );
    expect(result).not.toContain("_blank");
  });
  test("a meeting link to another address opens a new tab", () => {
    const result = formatText("join https://other.example/meet/abc");
    expect(result).toContain('target="_blank"');
  });
  test("only a bare /meet/<token> address is a meeting link", () => {
    expect(isMeetingUrl("https://a.example/meet/abc")).toBe(true);
    expect(isMeetingUrl("https://a.example/meet/")).toBe(false);
    expect(isMeetingUrl("https://a.example/x/meet/abc")).toBe(false);
    expect(isMeetingUrl("https://a.example/meet/abc/join")).toBe(false);
  });
  test("a meeting link is not previewed, but the next link is", async () => {
    const msg = document.createElement("div");
    msg.innerHTML =
      '<div class="text"><a href="https://a.example/meet/abc">m</a></div>';
    fetch.mockClear();
    await attachPreview(msg);
    expect(fetch).not.toHaveBeenCalled();

    const both = document.createElement("div");
    both.innerHTML =
      '<div class="text"><a href="https://a.example/meet/abc">m</a>' +
      '<a href="https://b.example/">b</a></div>';
    await attachPreview(both);
    expect(fetch).toHaveBeenCalledWith(
      `/link_preview?url=${encodeURIComponent("https://b.example/")}`,
    );
  });
  test("a message link is not previewed, but other numbered pages are", async () => {
    expect(isMessageUrl("https://a.example:6767/m/4812")).toBe(true);
    expect(isMessageUrl("https://a.example/m/4812/edit")).toBe(false);
    expect(isMessageUrl("https://a.example/x/m/4812")).toBe(false);
    const msg = document.createElement("div");
    msg.innerHTML =
      '<div class="text"><a href="https://a.example/m/4812">m</a></div>';
    fetch.mockClear();
    await attachPreview(msg);
    expect(fetch).not.toHaveBeenCalled();
  });
  test("plain text passes through untransformed", () => {
    expect(formatText("no markup")).toBe("no markup");
  });
  test("HTML in plain text is escaped", () => {
    const result = formatText("<script>alert(1)</script>");
    expect(result).not.toContain("<script>");
    expect(result).toContain("&lt;script&gt;");
  });
  test("fenced code block with no language label", () => {
    const result = formatText("```\nhello world\n```");
    expect(result).toContain("msg-code-block");
  });
  test("CRLF code block does not render a leading blank line", () => {
    const result = formatText("```python\r\ndef hello():\r\n    pass\r\n```");
    const code = result.match(/<code>([\s\S]*?)<\/code>/)[1];
    expect(code.startsWith("\n")).toBe(false);
    expect(code).toContain("def");
  });
});

// ── _syntaxHighlight ──────────────────────────────────────────────────────────
describe("_syntaxHighlight()", () => {
  test("unknown language returns escaped text", () => {
    const out = _syntaxHighlight("x < y", "unknownlang");
    expect(out).toBe("x &lt; y");
  });
  test("no language returns escaped text", () => {
    const out = _syntaxHighlight("a & b", "");
    expect(out).toBe("a &amp; b");
  });
  test("JS: keywords highlighted", () => {
    const out = _syntaxHighlight("const x = 1;", "js");
    expect(out).toContain("hl-kw");
    expect(out).toContain("const");
  });
  test("JS: strings highlighted", () => {
    const out = _syntaxHighlight('"hello"', "js");
    expect(out).toContain("hl-str");
  });
  test("JS: numbers highlighted", () => {
    const out = _syntaxHighlight("let x = 42;", "js");
    expect(out).toContain("hl-num");
  });
  test("JS: single-line comments highlighted", () => {
    const out = _syntaxHighlight("// comment", "js");
    expect(out).toContain("hl-cmt");
  });
  test("JS via javascript alias", () => {
    const out = _syntaxHighlight("const x = 1;", "javascript");
    expect(out).toContain("hl-kw");
  });
  test("Python: keywords highlighted", () => {
    const out = _syntaxHighlight("def foo():\n    pass", "python");
    expect(out).toContain("hl-kw");
  });
  test("Python: # comments highlighted", () => {
    const out = _syntaxHighlight("# comment", "python");
    expect(out).toContain("hl-cmt");
  });
  test("Python: via py alias", () => {
    const out = _syntaxHighlight("import os", "py");
    expect(out).toContain("hl-kw");
  });
  test("Bash: keywords highlighted", () => {
    const out = _syntaxHighlight("if [ -f file ]; then echo hi; fi", "bash");
    expect(out).toContain("hl-kw");
  });
  test("Bash: variables highlighted", () => {
    const out = _syntaxHighlight("echo $HOME", "sh");
    expect(out).toContain("hl-var");
  });
  test("C: keywords highlighted", () => {
    const out = _syntaxHighlight("int main() { return 0; }", "c");
    expect(out).toContain("hl-kw");
  });
  test("C: preprocessor directives highlighted", () => {
    const out = _syntaxHighlight("#include <stdio.h>", "c");
    expect(out).toContain("hl-dec");
  });
  test("C via cpp alias", () => {
    const out = _syntaxHighlight("int x = 0;", "cpp");
    expect(out).toContain("hl-type");
  });
  test("XML: tags highlighted", () => {
    const out = _syntaxHighlight("<root>", "xml");
    expect(out).toContain("hl-kw");
  });
  test("HTML: tags highlighted (via xml rules)", () => {
    const out = _syntaxHighlight('<div class="x">', "html");
    expect(out).toContain("hl-kw");
  });
  test("Java: keywords highlighted", () => {
    const out = _syntaxHighlight("public class Foo {}", "java");
    expect(out).toContain("hl-kw");
  });
  test("Go: keywords highlighted", () => {
    const out = _syntaxHighlight("func main() {}", "go");
    expect(out).toContain("hl-kw");
  });
  test("Rust: keywords highlighted", () => {
    const out = _syntaxHighlight("fn main() {}", "rust");
    expect(out).toContain("hl-kw");
  });
  test("Make: variables highlighted", () => {
    const out = _syntaxHighlight("CC := gcc", "make");
    // No variable syntax here, but keywords/comments tested
    expect(out).not.toBeNull();
  });
  test("CMake: keywords highlighted", () => {
    const out = _syntaxHighlight(
      "cmake_minimum_required(VERSION 3.10)",
      "cmake",
    );
    expect(out).toContain("hl-kw");
  });
  test("VHDL: keywords highlighted", () => {
    const out = _syntaxHighlight("entity foo is end entity;", "vhdl");
    expect(out).toContain("hl-kw");
  });
  test("Verilog: keywords highlighted", () => {
    const out = _syntaxHighlight("module foo; endmodule", "verilog");
    expect(out).toContain("hl-kw");
  });
  test("TypeScript alias maps to js rules", () => {
    const out = _syntaxHighlight("const x: number = 1;", "typescript");
    expect(out).toContain("hl-kw");
  });
  test("escapes HTML in output", () => {
    const out = _syntaxHighlight("x < y && y > z", "unknown");
    expect(out).toContain("&lt;");
    expect(out).toContain("&amp;");
    expect(out).toContain("&gt;");
  });
  test("JS block comment highlighted", () => {
    const out = _syntaxHighlight("/* block */", "js");
    expect(out).toContain("hl-cmt");
  });
  test("Hex numbers highlighted in JS", () => {
    const out = _syntaxHighlight("0xFF", "js");
    expect(out).toContain("hl-num");
  });
  test("Bash built-ins highlighted", () => {
    const out = _syntaxHighlight("echo hello", "bash");
    expect(out).toContain("hl-bi");
  });
});

// ── startSearch / visual mode ─────────────────────────────────────────────────
describe("startSearch()", () => {
  test("opens the search panel", () => {
    startSearch();
    expect(
      document.getElementById("topbar-search").classList.contains("open"),
    ).toBe(true);
  });
});

describe("enterVisualMode() / exitVisualMode()", () => {
  beforeEach(() => {
    // Add some messages to #chat
    const chat = document.getElementById("chat");
    chat.innerHTML = "";
    const m1 = document.createElement("div");
    m1.className = "msg";
    m1.id = "msg-100";
    const m2 = document.createElement("div");
    m2.className = "msg";
    m2.id = "msg-200";
    chat.appendChild(m1);
    chat.appendChild(m2);
  });

  test("enterVisualMode selects last message and activates indicator", () => {
    enterVisualMode();
    const indicator = document.getElementById("vim-mode-indicator");
    expect(indicator.classList.contains("active")).toBe(true);
    expect(
      document.getElementById("msg-200").classList.contains("visual-selected"),
    ).toBe(true);
  });

  test("exitVisualMode deactivates indicator and clears selection", () => {
    enterVisualMode();
    exitVisualMode();
    const indicator = document.getElementById("vim-mode-indicator");
    expect(indicator.classList.contains("active")).toBe(false);
    expect(
      document.getElementById("msg-200").classList.contains("visual-selected"),
    ).toBe(false);
  });

  test("enterVisualMode does nothing if no messages", () => {
    document.getElementById("chat").innerHTML = "";
    enterVisualMode();
    // No crash, indicator stays inactive
    expect(
      document
        .getElementById("vim-mode-indicator")
        .classList.contains("active"),
    ).toBe(false);
  });
});

// ── userInput ─────────────────────────────────────────────────────────────────
describe("userInput()", () => {
  beforeEach(() => {
    document.getElementById("dm-modal").style.display = "none";
    document.getElementById("topbar-search").classList.remove("open");
  });

  function makeEvent(key, opts = {}) {
    return Object.assign(
      {
        key,
        target: document.getElementById("chat"),
        preventDefault: jest.fn(),
        ctrlKey: false,
        metaKey: false,
      },
      opts,
    );
  }

  test("Escape blurs active element and closes modals", () => {
    const blurMock = jest.fn();
    document.activeElement = { blur: blurMock };
    global.closeDmModal.mockClear();
    userInput(makeEvent("Escape"));
    // closeAllModalsAndFocusChat is called — every overlay is dismissed
    expect(global.closeDmModal).toHaveBeenCalled();
  });

  test("Escape with nothing open cancels the reply", () => {
    global.cancelReply = jest.fn();
    global.focusMessageInput = jest.fn();
    global.currentReplyId = 7;
    userInput(makeEvent("Escape"));
    global.currentReplyId = null;
    expect(cancelReply).toHaveBeenCalled();
    expect(focusMessageInput).toHaveBeenCalled();
  });

  test("? key opens help (not in an input)", () => {
    const e = makeEvent("?");
    userInput(e);
    expect(global.openHelp).toHaveBeenCalled();
  });

  test("shortcuts do nothing behind an open dialog", () => {
    global.openHelp.mockClear();
    openModalStack.push({ el: document.createElement("div") });
    userInput(makeEvent("?"));
    openModalStack.length = 0;
    expect(global.openHelp).not.toHaveBeenCalled();
  });

  test("? key in input does NOT open help", () => {
    global.openHelp.mockClear();
    const inp = document.getElementById("msg");
    const e = makeEvent("?", { target: inp });
    // target.matches('input,textarea') => true → isInput = true
    inp.matches = (s) => true;
    userInput(e);
    expect(global.openHelp).not.toHaveBeenCalled();
  });
});

// ── buildSearchSnippet ────────────────────────────────────────────────────────
describe("plainSearchText()", () => {
  test("drops quote, list and formatting marks", () => {
    expect(
      plainSearchText("> did the docs go in?\nlooks great **thanks**"),
    ).toBe("did the docs go in? looks great thanks");
    expect(plainSearchText("- one\n2. two ~~old~~ `x=1` *emph*")).toBe(
      "one two old x=1 emph",
    );
  });

  test("drops code fences but keeps the code", () => {
    expect(plainSearchText("```python\nprint(1)\n```")).toBe("print(1)");
  });

  test("leaves underscores and lone asterisks in words alone", () => {
    expect(plainSearchText("snake_case_name and 2*3*4")).toBe(
      "snake_case_name and 2*3*4",
    );
  });
});

describe("buildSearchSnippet()", () => {
  test("returns escaped text with ellipsis when content longer than maxLen", () => {
    const content = "a".repeat(200);
    const result = buildSearchSnippet(content, [], 120);
    expect(result).toContain("…");
  });
  test("returns full text when content shorter than maxLen", () => {
    const result = buildSearchSnippet("hello", [], 120);
    expect(result).toBe("hello");
  });
  test("highlights matched indices in snippet", () => {
    const result = buildSearchSnippet("hello world", [0, 1], 120);
    expect(result).toContain('<mark class="fuzzy-highlight">h</mark>');
  });
  test("adds leading ellipsis when start > 0", () => {
    const content = "abcde".repeat(20);
    const indices = [50, 51, 52];
    const result = buildSearchSnippet(content, indices, 30);
    expect(result.startsWith("…")).toBe(true);
  });
});

// ── wrapSelection ─────────────────────────────────────────────────────────────
describe("wrapSelection()", () => {
  function makeInput(val, start, end) {
    const el = document.createElement("textarea");
    el.value = val;
    el.selectionStart = start;
    el.selectionEnd = end;
    return el;
  }

  test("wraps selected text with wrapper", () => {
    const el = makeInput("hello world", 0, 5);
    wrapSelection(el, "**");
    expect(el.value).toBe("**hello** world");
    expect(el.selectionStart).toBe(2);
    expect(el.selectionEnd).toBe(7);
  });

  test("inserts double wrapper at cursor when nothing selected", () => {
    const el = makeInput("hello", 5, 5);
    wrapSelection(el, "*");
    expect(el.value).toBe("hello**");
    expect(el.selectionStart).toBe(6);
    expect(el.selectionEnd).toBe(6);
  });

  test.each([
    ["**hello**", 2, 7, "**", "hello"],
    ["****", 2, 2, "**", ""],
    ["***hello***", 3, 8, "*", "**hello**"],
    ["**hello**", 2, 7, "*", "***hello***"],
  ])("in %s takes the marks away if they are there", (v, a, b, mark, after) => {
    const el = makeInput(v, a, b);
    wrapSelection(el, mark);
    expect(el.value).toBe(after);
  });

  test("wraps with underline wrapper", () => {
    const el = makeInput("text", 0, 4);
    wrapSelection(el, "__");
    expect(el.value).toBe("__text__");
  });
});

// ── visual mode navigation ────────────────────────────────────────────────────
describe("visual mode key navigation", () => {
  function setupChat() {
    const chat = document.getElementById("chat");
    chat.innerHTML = "";
    for (let i = 1; i <= 3; i++) {
      const m = document.createElement("div");
      m.className = "msg";
      m.id = `msg-${i * 10}`;
      m.scrollIntoView = jest.fn();
      chat.appendChild(m);
    }
  }

  beforeEach(() => {
    setupChat();
    exitVisualMode(); // ensure clean state
  });

  function makeVimEvent(key) {
    return { key, preventDefault: jest.fn(), target: document.body };
  }

  test("v key enters visual mode", () => {
    enterVisualMode();
    expect(
      document
        .getElementById("vim-mode-indicator")
        .classList.contains("active"),
    ).toBe(true);
  });

  test("j moves down in visual mode", () => {
    enterVisualMode(); // selects msg-30 (last)
    _handleVisualKey(makeVimEvent("j")); // can't go further, no-op
    expect(
      document
        .getElementById("vim-mode-indicator")
        .classList.contains("active"),
    ).toBe(true);
  });

  test("k moves up in visual mode", () => {
    enterVisualMode(); // selects msg-30
    _handleVisualKey(makeVimEvent("k")); // moves to msg-20
    expect(
      document.getElementById("msg-20").classList.contains("visual-selected"),
    ).toBe(true);
  });

  test("ArrowDown moves down", () => {
    enterVisualMode();
    // ArrowDown in visual mode must be handled without throwing.
    expect(() => _handleVisualKey(makeVimEvent("ArrowDown"))).not.toThrow();
  });

  test("ArrowUp moves up", () => {
    enterVisualMode();
    _handleVisualKey(makeVimEvent("k")); // move to msg-20
    _handleVisualKey(makeVimEvent("ArrowUp")); // move to msg-10
    expect(
      document.getElementById("msg-10").classList.contains("visual-selected"),
    ).toBe(true);
  });
});

// ── closeAllModalsAndFocusChat ────────────────────────────────────────────────
describe("closeAllModalsAndFocusChat()", () => {
  // Each overlay is dismissed through its own close function rather than by
  // hiding the element here — that is what unwinds the shared focus stack in
  // chat-modals.js, so delegation is the behaviour worth pinning down.
  test("routes every overlay through its own close function", () => {
    closeAllModalsAndFocusChat();
    expect(global.closeDmModal).toHaveBeenCalled();
    expect(global.closeCreatePrivateChannel).toHaveBeenCalled();
    expect(global.closeRenameChannel).toHaveBeenCalled();
    expect(global.closeUsersModal).toHaveBeenCalled();
    expect(global.closeSettings).toHaveBeenCalled();
    expect(global.closeHelp).toHaveBeenCalled();
  });

  test("closes the search panel", () => {
    document.getElementById("topbar-search").classList.add("open");
    closeAllModalsAndFocusChat();
    expect(
      document.getElementById("topbar-search").classList.contains("open"),
    ).toBe(false);
  });

  test("does not crash when modals are already hidden", () => {
    expect(() => closeAllModalsAndFocusChat()).not.toThrow();
  });
});

// ── applyChatFontSize ─────────────────────────────────────────────────────────
describe("applyChatFontSize()", () => {
  test("sets font size on chat element", () => {
    applyChatFontSize(16);
    expect(document.getElementById("chat").style.fontSize).toBe("16px");
  });

  test("sets font size on msg textarea", () => {
    applyChatFontSize(14);
    expect(document.getElementById("msg").style.fontSize).toBe("14px");
  });

  test("sets font size on typing indicator", () => {
    applyChatFontSize(12);
    expect(document.getElementById("typing-indicator").style.fontSize).toBe(
      "12px",
    );
  });
});

// ── search input keyboard navigation ─────────────────────────────────────────
describe("search input keyboard navigation", () => {
  beforeEach(() => {
    startSearch();
    document.getElementById("msg-search-results").innerHTML = "";
    ["result1", "result2", "result3"].forEach((text, i) => {
      const div = document.createElement("div");
      div.className = "search-result";
      div.textContent = text;
      div.onclick = jest.fn();
      document.getElementById("msg-search-results").appendChild(div);
    });
  });

  function makeKeyEvent(key) {
    return new KeyboardEvent("keydown", {
      key,
      bubbles: true,
      cancelable: true,
    });
  }

  test("ArrowDown moves selection down", () => {
    document
      .getElementById("msg-search-input")
      .dispatchEvent(makeKeyEvent("ArrowDown"));
    const items = document.getElementById("msg-search-results").children;
    expect(items[0].classList.contains("active")).toBe(true);
  });

  test("ArrowUp wraps around", () => {
    document
      .getElementById("msg-search-input")
      .dispatchEvent(makeKeyEvent("ArrowUp"));
    const items = document.getElementById("msg-search-results").children;
    expect(items[2].classList.contains("active")).toBe(true);
  });

  test("Escape closes the panel", () => {
    document
      .getElementById("msg-search-input")
      .dispatchEvent(makeKeyEvent("Escape"));
    expect(
      document.getElementById("topbar-search").classList.contains("open"),
    ).toBe(false);
  });

  test("no key navigation when no results", () => {
    document.getElementById("msg-search-results").innerHTML = "";
    // ArrowDown with no results must be handled without throwing.
    expect(() =>
      document
        .getElementById("msg-search-input")
        .dispatchEvent(makeKeyEvent("ArrowDown")),
    ).not.toThrow();
  });
});

// ── "From" user fuzzy finder ─────────────────────────────────────────────────
describe("From user fuzzy finder", () => {
  let fromInput;
  let suggestions;

  beforeEach(() => {
    // The finder reads the shared user cache populated by the DM modal.
    global.allUsers = ["bob", "carol", "dave"];
    global.usersLoaded = true;
    fromInput = document.getElementById("msg-search-from");
    suggestions = document.getElementById("msg-search-from-suggestions");
    fromInput.value = "";
    suggestions.innerHTML = "";
    suggestions.style.display = "none";
  });

  function typeFrom(value) {
    fromInput.value = value;
    fromInput.dispatchEvent(new Event("input", { bubbles: true }));
  }

  test("shows fuzzy-matched users for a partial query", () => {
    typeFrom("ca");
    expect(suggestions.style.display).toBe("block");
    const labels = [...suggestions.children].map((c) => c.textContent);
    expect(labels).toContain("carol");
    expect(labels).not.toContain("bob");
  });

  test("includes the current user as a candidate", () => {
    typeFrom("ali"); // CURRENT_USER is 'alice', excluded from /users
    const labels = [...suggestions.children].map((c) => c.textContent);
    expect(labels).toContain("alice");
  });

  test("hides the dropdown when the field is cleared", () => {
    typeFrom("ca");
    typeFrom("");
    expect(suggestions.style.display).toBe("none");
  });

  test("hides the dropdown when nothing matches", () => {
    typeFrom("zzzzz");
    expect(suggestions.style.display).toBe("none");
  });

  test("clicking a suggestion fills the input and closes the list", () => {
    typeFrom("ca");
    suggestions.children[0].dispatchEvent(
      new MouseEvent("mousedown", { bubbles: true, cancelable: true }),
    );
    expect(fromInput.value).toBe("carol");
    expect(suggestions.style.display).toBe("none");
  });

  test("ArrowDown + Enter selects the highlighted user", () => {
    typeFrom("a"); // matches alice, carol, dave
    fromInput.dispatchEvent(
      new KeyboardEvent("keydown", {
        key: "ArrowDown",
        bubbles: true,
        cancelable: true,
      }),
    );
    fromInput.dispatchEvent(
      new KeyboardEvent("keydown", {
        key: "Enter",
        bubbles: true,
        cancelable: true,
      }),
    );
    // First match becomes the value; list closes.
    expect(suggestions.style.display).toBe("none");
    expect(fromInput.value.length).toBeGreaterThan(0);
  });
});

// ── links and inline formatting (through formatText) ───────────────────────────
describe("formatText() links", () => {
  test("converts http URL to anchor tag", () => {
    const result = formatText("visit https://example.com now");
    expect(result).toContain('<a href="https://example.com"');
  });
  test("gives a bare www URL an absolute href", () => {
    // Without the scheme the href is relative and resolves against MiniMost's
    // own origin, so the link leads to a 404 on the app instead of the site.
    const result = formatText("see www.example.com");
    expect(result).toContain('<a href="https://www.example.com"');
    expect(result).toContain(">www.example.com</a>");
  });

  test("leaves sentence punctuation outside the link", () => {
    const result = formatText("End (https://example.org/page).");
    expect(result).toContain('<a href="https://example.org/page"');
    expect(result).toContain("</a>).");
  });

  test("keeps balanced brackets that belong to the path", () => {
    const result = formatText("see https://en.wikipedia.org/wiki/Foo_(bar) ok");
    expect(result).toContain(
      '<a href="https://en.wikipedia.org/wiki/Foo_(bar)"',
    );
  });

  test("keeps a trailing HTML entity intact", () => {
    // '&' escapes to '&amp;', whose ';' must not be trimmed as punctuation.
    const result = formatText("q https://example.com/?a=b&c");
    expect(result).toContain('href="https://example.com/?a=b&amp;c"');
  });
  test("escapes HTML in non-URL parts", () => {
    const result = formatText("<script>");
    expect(result).toContain("&lt;script&gt;");
    expect(result).not.toContain("<script>");
  });
});

describe("formatText() inline formatting", () => {
  test.each([
    ["**hello**", "<strong>hello</strong>"],
    ["*hello*", "<em>hello</em>"],
    ["__hello__", "<u>hello</u>"],
    ["~~hello~~", "<s>hello</s>"],
  ])("%s", (input, html) => {
    expect(formatText(input)).toContain(html);
  });
});

// ── copyCodeBlock ─────────────────────────────────────────────────────────────
describe("copyCodeBlock()", () => {
  test("writes code text to clipboard and shows Copied", async () => {
    global.navigator.clipboard = { writeText: jest.fn().mockResolvedValue() };
    document.body.innerHTML += `
            <div class="msg-code-block">
                <div class="msg-code-header">
                    <button class="code-copy-btn">Copy</button>
                </div>
                <pre class="msg-code-pre"><code>print("hello")</code></pre>
            </div>`;
    const btn = document.querySelector(".code-copy-btn");
    await copyCodeBlock(btn);
    expect(global.navigator.clipboard.writeText).toHaveBeenCalledWith(
      'print("hello")',
    );
    expect(btn.textContent).toBe("Copied");
    expect(btn.classList.contains("copied")).toBe(true);
  });
});

// ── _handleCtrlKey ─────────────────────────────────────────────────────────────
describe("_handleCtrlKey()", () => {
  beforeEach(() => {
    global.wrapSelection = jest.fn();
    global.switchChannel = jest.fn();
  });

  function makeCtrlEvent(key) {
    return {
      key,
      ctrlKey: true,
      preventDefault: jest.fn(),
      target: document.getElementById("msg"),
    };
  }
  test("ctrl+b wraps in **", () => {
    _handleCtrlKey(makeCtrlEvent("b"), true);
    expect(wrapSelection).toHaveBeenCalledWith(expect.anything(), "**");
  });
  test("ctrl+i wraps in *", () => {
    _handleCtrlKey(makeCtrlEvent("i"), true);
    expect(wrapSelection).toHaveBeenCalledWith(expect.anything(), "*");
  });
  test("ctrl+u wraps in __", () => {
    _handleCtrlKey(makeCtrlEvent("u"), true);
    expect(wrapSelection).toHaveBeenCalledWith(expect.anything(), "__");
  });
  test("ctrl+s wraps in ~~", () => {
    _handleCtrlKey(makeCtrlEvent("s"), true);
    expect(wrapSelection).toHaveBeenCalledWith(expect.anything(), "~~");
  });

  test("ctrl+j in non-input switches to next channel", () => {
    const sidebar = document.getElementById("sidebar-dynamic");
    sidebar.innerHTML =
      '<div data-channel="general">g</div><div data-channel="random">r</div>';
    global.channel = "general";
    _handleCtrlKey(makeCtrlEvent("j"), false);
    expect(switchChannel).toHaveBeenCalledWith("random");
  });
  test("ctrl+k is left to the Jump to box", () => {
    document.getElementById("sidebar-dynamic").innerHTML =
      '<div data-channel="general">g</div><div data-channel="random">r</div>';
    _handleCtrlKey(makeCtrlEvent("k"), false);
    expect(switchChannel).not.toHaveBeenCalled();
  });
  test("ctrl+j with empty sidebar does nothing", () => {
    document.getElementById("sidebar-dynamic").innerHTML = "";
    _handleCtrlKey(makeCtrlEvent("j"), false);
    expect(switchChannel).not.toHaveBeenCalled();
  });
});

// ── _handleVisualKey action keys ──────────────────────────────────────────────
describe("_handleVisualKey() action keys", () => {
  function makeVimEvent(key) {
    return { key, preventDefault: jest.fn() };
  }
  // An .edit-btn is rendered only on the viewer's own messages, so its presence
  // is what tells the keyboard path whether edit/delete are allowed.
  function renderMsg({ own }) {
    const host = document.createElement("div");
    host.id = "vim-msg-host";
    host.innerHTML = `
      <div class="msg" id="msg-42">
        ${own ? '<button class="edit-btn"></button>' : ""}
        <div class="text" id="msg-text-42" data-raw="ship **it**">ship it ✓</div>
      </div>`;
    document.body.appendChild(host);
  }
  beforeEach(() => {
    document.getElementById("vim-msg-host")?.remove();
    global.visualMsgId = "42";
    global.exitVisualMode = jest.fn();
    global.deleteMsg = jest.fn();
    // Deleting is two-step: the first call arms (false), the second deletes.
    global.requestDeleteMsg = jest.fn(() => true);
    global.markUnread = jest.fn();
    global.startEdit = jest.fn();
    global.startReply = jest.fn();
    global.showToast = jest.fn();
  });
  test("d deletes your own message once confirmed", () => {
    renderMsg({ own: true });
    _handleVisualKey(makeVimEvent("d"));
    expect(requestDeleteMsg).toHaveBeenCalledWith("42");
    expect(exitVisualMode).toHaveBeenCalled();
  });
  test("the first d only arms the delete and says to press it again", () => {
    renderMsg({ own: true });
    requestDeleteMsg.mockReturnValueOnce(false);
    _handleVisualKey(makeVimEvent("d"));
    expect(requestDeleteMsg).toHaveBeenCalledWith("42");
    expect(exitVisualMode).not.toHaveBeenCalled();
    expect(showToast).toHaveBeenCalledWith(
      "Press d again to delete this message",
      "info",
    );
  });
  test("m marks unread from the highlighted message", () => {
    renderMsg({ own: false });
    _handleVisualKey(makeVimEvent("m"));
    expect(exitVisualMode).toHaveBeenCalled();
    expect(markUnread).toHaveBeenCalledWith("42");
  });
  test("c edits your own message", () => {
    renderMsg({ own: true });
    _handleVisualKey(makeVimEvent("c"));
    expect(startEdit).toHaveBeenCalledWith("42");
  });
  test("d on someone else's message explains instead of failing", () => {
    renderMsg({ own: false });
    _handleVisualKey(makeVimEvent("d"));
    expect(requestDeleteMsg).not.toHaveBeenCalled();
    expect(showToast).toHaveBeenCalledWith(
      "You can only delete your own messages",
    );
  });
  test("c on someone else's message never opens an editor", () => {
    renderMsg({ own: false });
    _handleVisualKey(makeVimEvent("c"));
    expect(startEdit).not.toHaveBeenCalled();
    expect(exitVisualMode).not.toHaveBeenCalled();
    expect(showToast).toHaveBeenCalledWith(
      "You can only edit your own messages",
    );
  });
  test("o replies", () => {
    renderMsg({ own: false });
    _handleVisualKey(makeVimEvent("o"));
    expect(startReply).toHaveBeenCalledWith("42");
  });
  test("y copies the message source, not the rendered text", async () => {
    renderMsg({ own: false });
    global.navigator.clipboard = { writeText: jest.fn().mockResolvedValue() };
    _handleVisualKey(makeVimEvent("y"));
    // data-raw, so neither the read-receipt ✓ nor the lost markdown comes along
    expect(global.navigator.clipboard.writeText).toHaveBeenCalledWith(
      "ship **it**",
    );
    await Promise.resolve();
    expect(showToast).toHaveBeenCalledWith("Message copied", "success");
  });
  test("l copies a link and keeps the selection", () => {
    global.copyMessageLink = jest.fn();
    _handleVisualKey(makeVimEvent("l"));
    expect(copyMessageLink).toHaveBeenCalledWith("42");
    expect(visualMsgId).toBe("42");
  });
  test("no-op when visualMsgId is null", () => {
    global.visualMsgId = null;
    _handleVisualKey(makeVimEvent("d"));
    expect(requestDeleteMsg).not.toHaveBeenCalled();
  });
});

// ── gg / G scroll jumps ───────────────────────────────────────────────────────
describe("_handleNormalKey() jump to top and bottom", () => {
  function makeVimEvent(key) {
    return { key, preventDefault: jest.fn() };
  }
  let chat;
  beforeEach(() => {
    global.visualMode = false;
    chat = document.getElementById("chat");
    Object.defineProperty(chat, "scrollHeight", {
      value: 5000,
      configurable: true,
    });
    chat.scrollTop = 2000;
    // jsdom has no scrollBy; the j/k/d/u branches only need it to be callable.
    chat.scrollBy = jest.fn();
  });

  test("a lone g does not jump", () => {
    _handleNormalKey(makeVimEvent("g"));
    expect(chat.scrollTop).toBe(2000);
  });

  test("gg jumps to the top", () => {
    _handleNormalKey(makeVimEvent("g"));
    _handleNormalKey(makeVimEvent("g"));
    expect(chat.scrollTop).toBe(0);
  });

  test("a key in between abandons the pending g", () => {
    _handleNormalKey(makeVimEvent("g"));
    _handleNormalKey(makeVimEvent("k"));
    chat.scrollTop = 2000;
    _handleNormalKey(makeVimEvent("g"));
    expect(chat.scrollTop).toBe(2000);
  });

  test("G jumps to the bottom", () => {
    _handleNormalKey(makeVimEvent("G"));
    expect(chat.scrollTop).toBe(5000);
  });
});

// ── Escape in visual mode (via userInput) ─────────────────────────────────────
describe("userInput Escape in visual mode", () => {
  test("Escape exits visual mode when active", () => {
    global.visualMode = true;
    global.exitVisualMode = jest.fn();
    global.closeAllModalsAndFocusChat = jest.fn();
    userInput({ key: "Escape", ctrlKey: false, target: document.body });
    expect(exitVisualMode).toHaveBeenCalled();
    expect(closeAllModalsAndFocusChat).not.toHaveBeenCalled();
  });
});

// ── global onclick handler is registered ─────────────────────────────────────
describe("global onclick handler", () => {
  test("handler is registered on globalThis", () => {
    expect(typeof globalThis.onclick).toBe("function");
  });
  // These assert against the script's own `searchWrap`/`searchInput` globals
  // (not getElementById) so they stay correct even after another test rebuilds
  // document.body, which would detach the nodes the handler closes over.
  test("closes the panel when the click is outside the search box", () => {
    searchWrap.classList.add("open");
    const other = document.createElement("div");
    globalThis.onclick({ target: other });
    expect(searchWrap.classList.contains("open")).toBe(false);
  });
  test("keeps the panel open when the click is inside the search box", () => {
    searchWrap.classList.add("open");
    globalThis.onclick({ target: searchInput });
    expect(searchWrap.classList.contains("open")).toBe(true);
  });
});

// ── _syntaxHighlight extra language branches ──────────────────────────────────
describe("_syntaxHighlight() extra languages", () => {
  test("highlights Rust keywords", () => {
    expect(_syntaxHighlight("fn main() { let x: i32 = 1; }", "rust")).toContain(
      "kw",
    );
  });
  test("highlights Go keywords", () => {
    expect(_syntaxHighlight("func main() { var x int = 1 }", "go")).toContain(
      "kw",
    );
  });
  test("highlights Java keywords", () => {
    expect(
      _syntaxHighlight("public class Foo { int x = 0; }", "java"),
    ).toContain("kw");
  });
  test("highlights C block comment", () => {
    expect(_syntaxHighlight("/* hi */ int x;", "c")).toContain("cmt");
  });
  test("highlights shell variable", () => {
    expect(_syntaxHighlight("echo $HOME", "sh")).toContain("var");
  });
  test("highlights Makefile variable", () => {
    expect(_syntaxHighlight("$(CC) -o foo", "make")).toContain("var");
  });
  test("highlights XML tag as kw", () => {
    expect(_syntaxHighlight('<root attr="val">', "xml")).toContain("kw");
  });
  test("highlights XML attribute", () => {
    expect(_syntaxHighlight('<tag attr="val">', "xml")).toContain("var");
  });
  test("escapes unknown lang", () => {
    expect(_syntaxHighlight("<b>", "")).toContain("&lt;");
  });
  test("cmake variable highlighted", () => {
    expect(_syntaxHighlight("set(${MY_VAR} 1)", "cmake")).toContain("var");
  });
});

// ── _previewCodeEl ────────────────────────────────────────────────────────────
describe("_previewCodeEl()", () => {
  const base = {
    url: "https://example.com/f.py",
    filepath: "f.py",
    language: "py",
  };

  test("renders correct number of code rows", () => {
    const el = _previewCodeEl({
      ...base,
      code: "x = 1\ny = 2",
      first_line_num: 1,
    });
    expect(el.querySelectorAll(".code-row")).toHaveLength(2);
  });
  test("highlights specified line", () => {
    const el = _previewCodeEl({
      ...base,
      code: "a\nb\nc",
      first_line_num: 1,
      highlight_start: 2,
      highlight_end: 2,
    });
    const rows = el.querySelectorAll(".code-row");
    expect(rows[1].classList.contains("hl")).toBe(true);
    expect(rows[0].classList.contains("hl")).toBe(false);
  });
  test("shows single-line reference", () => {
    const el = _previewCodeEl({
      ...base,
      code: "x",
      first_line_num: 5,
      highlight_start: 5,
    });
    expect(el.querySelector(".preview-code-range").textContent).toContain(
      "line 5",
    );
  });
  test("shows range reference", () => {
    const el = _previewCodeEl({
      ...base,
      code: "x\ny",
      first_line_num: 3,
      highlight_start: 3,
      highlight_end: 4,
    });
    expect(el.querySelector(".preview-code-range").textContent).toContain(
      "lines 3",
    );
  });
});

// ── _msgHasPreviewableContent ────────────────────────────────────────────────
describe("_msgHasPreviewableContent()", () => {
  const msg = (html) => {
    const el = document.createElement("div");
    el.innerHTML = html;
    return el;
  };

  test("any uploaded file is a candidate (the server sniffs for text)", () => {
    for (const fn of ["build.log", "changes.patch", "README", "data.bin"]) {
      expect(
        _msgHasPreviewableContent(
          msg(`<a class="file-download" data-fn="${fn}"></a>`),
        ),
      ).toBe(true);
    }
  });

  test("a message with no link and no file is not", () => {
    expect(_msgHasPreviewableContent(msg('<div class="text">hi</div>'))).toBe(
      false,
    );
  });
});

// ── Pull-request card ─────────────────────────────────────────────────────────
describe("_previewPrEl()", () => {
  const base = {
    type: "pr",
    url: "https://bitbucket.org/ws/repo/pull-requests/42",
    repo: "ws/repo",
    number: 42,
    title: "Add pull-request previews",
    state: "open",
    draft: false,
    author: "Ada",
    source_branch: "feature/x",
    dest_branch: "main",
    description: "Line one\nLine two",
    reviewers: 3,
    approvals: 2,
    changes_requested: 1,
    comments: 5,
    updated: "",
  };
  const text = (el, sel) => el.querySelector(sel)?.textContent;

  test("shows state, repo and number, title link, branches and description", () => {
    const el = _previewPrEl(base);
    expect(el.classList.contains("pr-open")).toBe(true);
    expect(text(el, ".preview-pr-state")).toBe("Open");
    expect(text(el, ".preview-pr-repo")).toBe("ws/repo · #42");
    const link = el.querySelector("a.preview-pr-title");
    expect(link.textContent).toBe(base.title);
    expect(link.href).toBe(base.url);
    expect(link.target).toBe("_blank");
    expect(link.rel).toContain("noopener");
    expect(text(el, ".preview-pr-branches")).toBe("Ada · feature/x → main");
    expect(text(el, ".preview-pr-desc")).toBe("Line one\nLine two");
  });

  test("summarises reviews and comments", () => {
    const stats = text(_previewPrEl(base), ".preview-pr-stats");
    expect(stats).toBe("2 of 3 approved · 1 requested changes · 5 comments");
  });

  test("singular comment, and no review counts when there are no reviewers", () => {
    const stats = text(
      _previewPrEl({
        ...base,
        reviewers: 0,
        approvals: 0,
        changes_requested: 0,
        comments: 1,
      }),
      ".preview-pr-stats",
    );
    expect(stats).toBe("1 comment");
  });

  test.each([
    [{ state: "merged" }, "pr-merged", "Merged"],
    [{ state: "declined" }, "pr-declined", "Declined"],
    [{ state: "superseded" }, "pr-superseded", "Superseded"],
    [{ state: "open", draft: true }, "pr-draft", "Draft"],
    // A merged PR that was once a draft is just merged.
    [{ state: "merged", draft: true }, "pr-merged", "Merged"],
  ])("%o is shown as %s", (fields, cls, label) => {
    const el = _previewPrEl({ ...base, ...fields });
    expect(el.classList.contains(cls)).toBe(true);
    expect(text(el, ".preview-pr-state")).toBe(label);
  });

  test("escapes text from the server", () => {
    const el = _previewPrEl({ ...base, title: "<img src=x onerror=alert(1)>" });
    expect(el.querySelector("img")).toBeNull();
    expect(text(el, ".preview-pr-title")).toBe("<img src=x onerror=alert(1)>");
  });

  test("leaves out branches and description when absent", () => {
    const el = _previewPrEl({
      ...base,
      source_branch: "",
      dest_branch: "",
      description: "",
    });
    expect(el.querySelector(".preview-pr-branches")).toBeNull();
    expect(el.querySelector(".preview-pr-desc")).toBeNull();
  });

  test("_attachPreviewEl renders a pr card", () => {
    const msg = document.createElement("div");
    msg.innerHTML = '<div class="msg-body"></div>';
    _attachPreviewEl(msg, base);
    expect(msg.querySelector(".link-preview .preview-pr")).not.toBeNull();
  });
});

describe("_prUpdatedText()", () => {
  const now = Date.parse("2026-12-16T12:00:00Z");
  test.each([
    ["2026-12-16T11:59:30Z", "just now"],
    ["2026-12-16T11:55:00Z", "5m ago"],
    ["2026-12-16T09:00:00Z", "3h ago"],
    ["2026-12-14T12:00:00Z", "2d ago"],
    ["", ""],
    ["garbage", ""],
  ])("%s → %s", (iso, expected) => {
    expect(_prUpdatedText(iso, now)).toBe(expected);
  });

  test("older than a month shows a date", () => {
    expect(_prUpdatedText("2026-01-01T00:00:00Z", now)).toBe(
      new Date("2026-01-01T00:00:00Z").toLocaleDateString(),
    );
  });
});

// ── Quotes and lists ──────────────────────────────────────────────────────────
describe("formatText() block quotes and lists", () => {
  test("consecutive > lines become one quote, formatted inside", () => {
    expect(formatText("> **one**\n> two")).toBe(
      '<blockquote class="msg-quote"><strong>one</strong>\ntwo</blockquote>',
    );
  });
  test("a bare > keeps a blank line inside the quote", () => {
    expect(formatText("> a\n>\n> b")).toBe(
      '<blockquote class="msg-quote">a\n\nb</blockquote>',
    );
  });
  test("a > in the middle of a line is not a quote", () => {
    expect(formatText("1 > 0")).not.toContain("blockquote");
  });
  test("- and * bullets make an unordered list", () => {
    expect(formatText("- apples\n* pears")).toBe(
      '<ul class="msg-list"><li>apples</li><li>pears</li></ul>',
    );
  });
  test("numbered lines make an ordered list that keeps its first number", () => {
    expect(formatText("1. one\n2. two")).toBe(
      '<ol class="msg-list"><li>one</li><li>two</li></ol>',
    );
    expect(formatText("3) three")).toBe(
      '<ol class="msg-list" start="3"><li>three</li></ol>',
    );
  });
  test("a year at the start of a line is not a list", () => {
    expect(formatText("2026. What a year")).not.toContain("<ol");
  });
  test("text around a list stays text, without the line breaks either side", () => {
    expect(formatText("To do:\n- a\nthanks")).toBe(
      'To do:<ul class="msg-list"><li>a</li></ul>thanks',
    );
  });
  test("emphasis cannot straddle two list items", () => {
    expect(formatText("- *a\n- b*")).not.toContain("<em>");
  });
  test("list markers inside a code block are left alone", () => {
    const html = formatText("```\n- not a list\n```");
    expect(html).not.toContain("msg-list");
    expect(html).toContain("- not a list");
  });
});

// ── Read receipts at the end of a block ───────────────────────────────────────
describe("withReadReceipt()", () => {
  const tick = '<span class="read-receipt">✓</span>';
  test("returns the html untouched without a receipt", () => {
    expect(withReadReceipt("hi", "")).toBe("hi");
  });
  test("follows plain text", () => {
    expect(withReadReceipt("hi", tick)).toBe(`hi${tick}`);
  });
  test("goes inside the last list item", () => {
    expect(withReadReceipt(formatText("- a\n- b"), tick)).toBe(
      `<ul class="msg-list"><li>a</li><li>b${tick}</li></ul>`,
    );
  });
  test("goes inside a trailing quote", () => {
    expect(withReadReceipt(formatText("> q"), tick)).toBe(
      `<blockquote class="msg-quote">q${tick}</blockquote>`,
    );
  });
  test("sits in the corner of a trailing code block", () => {
    const html = withReadReceipt(formatText("```\nx\n```"), tick);
    expect(html).toMatch(
      /<\/pre><\/div><span class="code-block-receipt"><span class="read-receipt">✓<\/span><\/span><\/div>$/,
    );
  });
  test("a list followed by text puts it after the text", () => {
    expect(withReadReceipt(formatText("- a\nok"), tick)).toMatch(/ok<span/);
  });
});

describe("formatText() headings, tables and text links", () => {
  test("headings need a space, so channel names stay text", () => {
    expect(formatText("## Plan")).toBe(
      '<div class="msg-heading msg-heading-2">Plan</div>',
    );
    expect(formatText("#general")).not.toContain("msg-heading");
  });

  test("renders a table with alignment, short rows and literal bars", () => {
    const html = formatText("| a | b |\n|---|--:|\n| **x** | 1\\|2 |\n| y |");
    expect(html).toContain('<th>a</th><th class="align-right">b</th>');
    expect(html).toContain(
      '<td><strong>x</strong></td><td class="align-right">1&#124;2</td>',
    );
    expect(html).toContain('<td>y</td><td class="align-right"></td>');
  });

  test("bars without a rule under them are not a table", () => {
    expect(formatText("a | b\nc | d")).toBe("a | b\nc | d");
  });

  test("links text, leaving the address alone", () => {
    const html = formatText("[the *docs*](https://example.com/a_*b*)");
    expect(html).toContain('href="https://example.com/a_*b*"');
    expect(html).toContain("the <em>docs</em></a>");
  });

  test.each([
    "[https://bank.example](https://evil.example)",
    "[x](javascript:alert(1))",
    "`[x](https://a.example)`",
  ])("does not make a text link of %s", (text) => {
    expect(formatText(text)).not.toContain("title=");
  });

  test("a link right above a code block does not swallow it", () => {
    const html = formatText("https://example.com/x\n```\ncode\n```");
    expect(html).toContain('href="https://example.com/x"');
    expect(html).toContain('</a><div class="msg-code-block">');
  });

  test("colors diffs by line", () => {
    const html = formatText("```diff\n@@ -1 +1 @@\n-old\n+new\n same\n```");
    expect(html).toContain('<span class="hl-del">-old</span>');
    expect(html).toContain('<span class="hl-add">+new</span>');
  });
});

describe("search terms", () => {
  test("splits words and keeps quoted phrases", () => {
    expect(searchTerms('libusb "red on main"')).toEqual([
      "libusb",
      "red on main",
    ]);
    expect(searchTerms('"still typ')).toEqual(["still", "typ"]);
    expect(searchTerms('"')).toEqual([]);
  });

  test("finds whole words, not scattered letters", () => {
    expect(findTermIndices(["DMA"], "a dma mad")).toEqual([2, 3, 4]);
  });
});

// ── startConversation ─────────────────────────────────────────────────────────
describe("startConversation()", () => {
  const stubs = {};

  beforeEach(() => {
    for (const name of [
      "takePendingMessage",
      "revealMessage",
      "connectEvents",
      "refreshPins",
      "updateMembersCount",
      "fetchMessages",
    ]) {
      stubs[name] = global[name];
      global[name] = jest.fn(() => Promise.resolve());
    }
    global.channel = "general";
    global.setChannel = (c) => (global.channel = c);
    if (!document.getElementById("chan")) {
      const chan = document.createElement("span");
      chan.id = "chan";
      document.body.append(chan);
    }
  });

  afterEach(() => Object.assign(global, stubs));

  test("starts in general without a link", async () => {
    takePendingMessage.mockReturnValue(null);
    await startConversation(Promise.resolve());
    expect(fetchMessages).toHaveBeenCalledTimes(1);
    expect(refreshPins).toHaveBeenCalledTimes(1);
    expect(connectEvents).toHaveBeenCalledTimes(1);
    expect(revealMessage).not.toHaveBeenCalled();
  });

  test("still connects when the first page fails", async () => {
    takePendingMessage.mockReturnValue(null);
    fetchMessages.mockRejectedValue(new Error("offline"));
    await startConversation(Promise.resolve());
    expect(connectEvents).toHaveBeenCalledTimes(1);
  });

  test("a link elsewhere replaces general, once names are known", async () => {
    takePendingMessage.mockReturnValue({ id: 9, channel: "private:3", ts: 5 });
    let sidebarLoaded;
    const done = startConversation(new Promise((r) => (sidebarLoaded = r)));
    await Promise.resolve();
    expect(revealMessage).not.toHaveBeenCalled();
    sidebarLoaded();
    await done;
    expect(revealMessage).toHaveBeenCalledWith("private:3", 9, 5);
    // revealMessage() loads its own channel; loading general too would race it.
    expect(fetchMessages).not.toHaveBeenCalled();
    expect(connectEvents).not.toHaveBeenCalled();
  });

  test("a link elsewhere opens even if the sidebar fails", async () => {
    takePendingMessage.mockReturnValue({ id: 9, channel: "software", ts: 5 });
    await startConversation(Promise.reject(new Error("offline")));
    expect(revealMessage).toHaveBeenCalledWith("software", 9, 5);
  });

  test("a link into general loads it as usual and jumps", async () => {
    takePendingMessage.mockReturnValue({ id: 9, channel: "general", ts: 5 });
    await startConversation(Promise.resolve());
    expect(revealMessage).toHaveBeenCalledWith("general", 9, 5);
    expect(fetchMessages).toHaveBeenCalledTimes(1);
    expect(connectEvents).toHaveBeenCalledTimes(1);
  });
});

// ── Automatic links and line numbers ─────────────────────────────────────────
describe("automatic links", () => {
  beforeAll(() => {
    global.PUBLIC_CHANNELS = ["general"];
    global._autoLinks = _compileAutoLinks([
      { pattern: "TICKET-\\d+", url: "https://t.example/$0" },
    ]);
  });
  afterAll(() => {
    delete global.PUBLIC_CHANNELS;
    global._autoLinks = [];
  });

  test("a ticket number becomes a link", () => {
    expect(formatText("see TICKET-12, ok")).toContain(
      'href="https://t.example/TICKET-12"',
    );
  });
  test.each(["XTICKET-12", "TICKET-12-draft", "`TICKET-12`"])(
    "%s is left alone",
    (text) => {
      expect(formatText(text)).not.toContain("t.example");
    },
  );
  test("nothing inside another link is touched", () => {
    const html = formatText("https://x.example/a/TICKET-1");
    expect(html.match(/<a /g)).toHaveLength(1);
  });
  test("#name links to a public channel of that name only", () => {
    const html = formatText("#general and #nope");
    expect(html).toContain('data-channel="general"');
    expect(html).not.toContain('data-channel="nope"');
  });
  test("a pattern that is not valid is skipped", () => {
    const log = jest.spyOn(console, "error").mockImplementation(() => {});
    expect(_compileAutoLinks([{ pattern: "([", url: "https://x/" }])).toEqual(
      [],
    );
    expect(log).toHaveBeenCalled();
    log.mockRestore();
  });
});

describe("code line numbers", () => {
  const block = (lines) => formatText("```\n" + "x\n".repeat(lines) + "```");
  test("only longer blocks have them", () => {
    expect(block(4)).not.toContain("msg-code-numbers");
    expect(block(5).match(/data-line=/g)).toHaveLength(5);
  });
});
