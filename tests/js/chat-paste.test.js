/**
 * Tests for chat-paste.js: the offer to format pasted code.
 */

const { loadScript } = require("./loadScript");

const $ = (id) => document.getElementById(id);
const PYTHON = "def f(x):\n    return x";

function paste(text, before = "") {
  msgBox.value = before;
  msgBox.setSelectionRange(before.length, before.length);
  const e = new Event("paste", { cancelable: true });
  e.clipboardData = { getData: () => text };
  msgBox.dispatchEvent(e);
  msgBox.value = before + text;
  msgBox.dispatchEvent(new Event("input"));
}

beforeAll(() => {
  document.body.innerHTML = `<textarea id="msg"></textarea>
    <div id="paste-offer" hidden><button id="paste-offer-btn"></button></div>`;
  global.msgBox = $("msg");
  global.CODE_BLOCK_LANGS = [
    ["Plain", ""],
    ["Python", "python"],
  ];
  global.insertCodeBlock = jest.fn();
  loadScript("chat-paste.js");
});

beforeEach(() => jest.clearAllMocks());

describe("looksLikeCode()", () => {
  test.each([
    ["Python", PYTHON],
    ["C", "int main(void) {\n  return 0;\n}"],
    ["JSON", '{"a": 1,\n"b": [2]}'],
    ["a shell session", "cd /opt\nmake install"],
    ["a diff", "diff --git a/x b/x\n-a\n+b"],
    ["SQL", "SELECT *\nFROM t"],
  ])("%s does", (_, text) => expect(looksLikeCode(text)).toBe(true));

  test.each([
    ["prose", "Hi all,\nthe build is red again.\nCan someone look?"],
    ["a list", "- one\n- two\n- three"],
    ["addresses", "https://a.example\nhttps://b.example"],
    ["a single line", "const a = 1;"],
    ["a finished code block", "```\nconst a = 1;\n```"],
  ])("%s does not", (_, text) => expect(looksLikeCode(text)).toBe(false));
});

test.each([
  ["python", PYTHON],
  ["json", '{"a": 1}'],
  ["javascript", "const a = 1;"],
  ["bash", "git pull\nmake"],
  ["", "SELECT *\nFROM t"],
])("guesses %p", (lang, text) => expect(guessCodeLanguage(text)).toBe(lang));

describe("the offer", () => {
  test("names the language, and formats what was pasted", () => {
    paste(PYTHON, "look: ");
    expect($("paste-offer").hidden).toBe(false);
    expect($("paste-offer-btn").textContent).toBe("Format as Python");
    acceptPasteOffer();
    expect(insertCodeBlock).toHaveBeenCalledWith("python");
    expect($("paste-offer").hidden).toBe(true);
  });
  test("goes away when the text does", () => {
    paste(PYTHON);
    msgBox.value = "";
    msgBox.dispatchEvent(new Event("input"));
    expect($("paste-offer").hidden).toBe(true);
  });
  test("is not made inside a code block", () => {
    paste(PYTHON, "```\n");
    expect($("paste-offer").hidden).toBe(true);
  });
});
