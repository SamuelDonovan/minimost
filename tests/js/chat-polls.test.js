/**
 * Tests for chat-polls.js: the poll card, voting and the New poll dialog.
 */

const { loadScript } = require("./loadScript");

const settle = () => new Promise((resolve) => setTimeout(resolve));
const $ = (selector) => document.querySelector(selector);

const option = (id, label, voters = []) => ({
  id,
  label,
  votes: voters.length,
  mine: voters.includes("alice"),
  voters,
});
const poll = (changes = {}) => ({
  multiple: false,
  anonymous: false,
  open_options: false,
  closes_ts: null,
  ended: false,
  voters: 1,
  options: [option(1, "Pizza", ["bob"]), option(2, "<b>Tacos</b>")],
  ...changes,
});
const message = (changes, sender = "bob") => ({
  id: 7,
  sender,
  poll: poll(changes),
});
const show = (m) => {
  $("#row").innerHTML = pollHtml(m);
};
const counts = () =>
  Array.from(document.querySelectorAll(".poll-count"), (e) => e.textContent);
const reply = (ok, body) =>
  fetch.mockResolvedValueOnce({ ok, json: () => Promise.resolve(body) });
const sentOptions = () =>
  fetch.mock.calls.map(([, init]) => JSON.parse(init.body).options);

beforeAll(() => {
  document.body.innerHTML = `<div id="row"></div><b id="chan">general</b>
    <div id="poll-modal"><form id="poll-form"><p id="poll-where"></p>
      <input type="text" id="poll-question" name="question">
      <div id="poll-option-list"></div><div id="poll-error"></div>
      <button type="submit" id="poll-post-btn"></button></form></div>`;
  Object.assign(global, {
    CURRENT_USER: "alice",
    MENTIONS_CHANNEL: "mentions",
    channel: "general",
    escapeHtml: (s) => s.replace(/</g, "&lt;").replace(/>/g, "&gt;"),
    _plural: (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`,
    showToast: jest.fn(),
    openModal: jest.fn(),
    closeModal: jest.fn(),
    closePopups: jest.fn(),
    newClientMsgId: () => "client-id-1",
    clearSentDraft: jest.fn(),
    showNextPost: jest.fn(),
    focusMessageInput: jest.fn(),
  });
  loadScript("chat-polls.js");
});

beforeEach(() => {
  jest.clearAllMocks();
  fetch.mockReset();
  channel = "general";
});

describe("the card", () => {
  test("is only drawn for polls, with options escaped", () => {
    expect(pollHtml({ id: 1, sender: "bob" })).toBe("");
    show(message());
    expect(counts()).toEqual(["1", "0"]);
    expect($("#row b")).toBeNull();
  });

  test("offers ending to the author only, and adding where allowed", () => {
    show(message());
    expect($("[data-msg-action=poll-end]")).toBeNull();
    expect($(".poll-add").hidden).toBe(true);
    show(message({ open_options: true }));
    expect($(".poll-add").hidden).toBe(false);
    show(message({}, "alice"));
    expect($("[data-msg-action=poll-end]")).not.toBeNull();
    expect($(".poll-add").hidden).toBe(false);
  });

  test("is locked and marks the winner once its time has passed", () => {
    show(message({ closes_ts: Date.now() / 1000 - 1 }));
    expect($(".poll-option").disabled).toBe(true);
    expect($(".poll-option").classList.contains("won")).toBe(true);
    expect($(".poll-time").textContent).toBe("Ended");
  });

  test("says how long is left", () => {
    const left = (seconds) => {
      show(message({ closes_ts: Date.now() / 1000 + seconds }));
      return $(".poll-time").textContent;
    };
    expect(left(90)).toBe("Ends in 2 min");
    expect(left(3 * 3600)).toBe("Ends in 3 hours");
    expect(left(3 * 86400)).toBe("Ends in 3 days");
  });

  test("lists names on request, but never for an anonymous poll", () => {
    show(message());
    togglePollNames(7);
    expect($(".poll-names").textContent).toBe("bob");
    togglePollNames(7);
    expect($(".poll-names")).toBeNull();
    show(message({ anonymous: true }));
    expect($("[data-msg-action=poll-names]")).toBeNull();
  });

  test("keeps an option being typed when the message is drawn again", () => {
    show(message({ open_options: true }));
    const input = $(".poll-add input");
    input.value = "Sus";
    input.focus();
    keepPollCard($("#row"), () =>
      show(
        message({
          open_options: true,
          options: [option(1, "Pizza", ["bob", "cy"]), option(2, "Tacos")],
        }),
      ),
    );
    expect(document.activeElement).toBe(input);
    expect($(".poll-add input").value).toBe("Sus");
    expect(counts()).toEqual(["2", "0"]);
  });
});

describe("voting", () => {
  test("shows at once, moves the vote, and takes it back", async () => {
    show(message());
    reply(true, {});
    votePoll(7, 1);
    expect(counts()).toEqual(["2", "0"]);
    await settle();
    reply(true, {});
    votePoll(7, 2);
    expect(counts()).toEqual(["1", "1"]);
    await settle();
    reply(true, {});
    votePoll(7, 2);
    await settle();
    expect(counts()).toEqual(["1", "0"]);
    expect(sentOptions()).toEqual([[1], [2], []]);
  });

  test("adds up where several picks are allowed", async () => {
    show(message({ multiple: true }));
    fetch.mockResolvedValue({ ok: true, json: () => Promise.resolve({}) });
    votePoll(7, 1);
    votePoll(7, 2);
    await settle();
    expect(sentOptions()).toEqual([[1], [1, 2]]);
    expect($(".poll-foot").textContent).toContain("2 people voted");
  });

  test("goes back and says why when it cannot be saved", async () => {
    show(message());
    reply(false, { error: "This poll has ended." });
    votePoll(7, 2);
    await settle();
    expect(counts()).toEqual(["1", "0"]);
    expect(showToast).toHaveBeenCalledWith("This poll has ended.");
  });

  test("ending takes two clicks", async () => {
    show(message({}, "alice"));
    const button = $("[data-msg-action=poll-end]");
    await endPoll(7, button);
    expect(fetch).not.toHaveBeenCalled();
    reply(true, poll({ ended: true }));
    await endPoll(7, button);
    expect($(".poll-time").textContent).toBe("Ended");
  });

  test("an added option shows up, and a refused one stays typed", async () => {
    show(message({}, "alice"));
    const input = $(".poll-add input");
    const submit = async () => {
      $(".poll-add").dispatchEvent(new Event("submit", { bubbles: true }));
      await settle();
    };
    input.value = "Pizza";
    reply(false, { error: "That option is already there." });
    await submit();
    expect(input.value).toBe("Pizza");
    reply(true, poll({ options: [option(1, "Pizza"), option(3, "Ramen")] }));
    await submit();
    expect(input.value).toBe("");
    expect($("#row").textContent).toContain("Ramen");
  });
});

describe("/poll", () => {
  test.each([
    ["/poll", "", []],
    ["/poll Lunch?", "Lunch?", []],
    ['/poll "Lunch?" "Pizza" “Tacos”', "Lunch?", ["Pizza", "Tacos"]],
    ["/poll Lunch?\nPizza\n\nTacos", "Lunch?", ["Pizza", "Tacos"]],
  ])("%j", (text, question, options) => {
    expect(parsePollCommand(text)).toEqual({ question, options });
  });

  test("leaves other messages alone", () => {
    expect(openPollFromText("/pollen count is high")).toBe(false);
    expect(openModal).not.toHaveBeenCalled();
  });

  test("fills the dialog, and the box is cleared once it is posted", async () => {
    expect(openPollFromText('/poll "Ship?" "Yes" "No"')).toBe(true);
    expect($("#poll-question").value).toBe("Ship?");
    expect($("#poll-where").textContent).toBe("In #general");
    // Two options and an empty row for the next.
    expect($("#poll-option-list").children).toHaveLength(3);
    reply(false, { error: "Nope." });
    await submitPoll();
    expect($("#poll-error").textContent).toBe("Nope.");
    expect(clearSentDraft).not.toHaveBeenCalled();
    reply(true, { status: "ok" });
    await submitPoll();
    const [url, { body }] = fetch.mock.calls[1];
    expect(url).toBe("/polls/general");
    expect(body.getAll("option")).toEqual(["Yes", "No", ""]);
    expect(clearSentDraft).toHaveBeenCalledWith("general");
    expect(closeModal).toHaveBeenCalled();
  });
});

test("the dialog needs a conversation to post to", () => {
  channel = "mentions";
  openPollDialog();
  expect(openModal).not.toHaveBeenCalled();
  expect(showToast).toHaveBeenCalled();
});
