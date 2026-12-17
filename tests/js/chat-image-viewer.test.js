/**
 * Tests for chat-image-viewer.js — the full-screen image viewer.
 */

const { loadScript } = require("./loadScript");

beforeAll(() => {
  loadScript("chat-modals.js");
  loadScript("chat-image-viewer.js");
});

const UUID = "0123456789abcdef0123456789abcdef";

// Render images into #chat the way chat.html does: an <img class="chat-image">
// inside a link to the file.
function renderChatImages(names) {
  const chat = document.getElementById("chat");
  chat.innerHTML = names
    .map(
      (n) =>
        `<a href="/files/${n}" target="_blank"><img src="/files/${n}" class="chat-image"></a>`,
    )
    .join("");
  return [...chat.querySelectorAll("img.chat-image")];
}

function click(el, opts = {}) {
  const ev = new MouseEvent("click", {
    bubbles: true,
    cancelable: true,
    ...opts,
  });
  el.dispatchEvent(ev);
  return ev;
}

function key(k) {
  const ev = new KeyboardEvent("keydown", {
    key: k,
    bubbles: true,
    cancelable: true,
  });
  document.dispatchEvent(ev);
  return ev;
}

const viewer = () => document.getElementById("image-viewer");
const q = (sel) => viewer().querySelector(sel);

afterEach(() => {
  closeImageViewer();
});

describe("opening", () => {
  test("a plain click on a chat image opens it full screen", () => {
    const [img] = renderChatImages([`${UUID}_cat.png`]);
    const ev = click(img);
    expect(ev.defaultPrevented).toBe(true);
    expect(imageViewerOpen()).toBe(true);
    expect(viewer().style.display).toBe("flex");
    expect(viewer().getAttribute("role")).toBe("dialog");
    expect(q(".image-viewer-img").getAttribute("src")).toBe(
      `/files/${UUID}_cat.png`,
    );
  });

  test("captions with the original name and offers open/download links", () => {
    const [img] = renderChatImages([`${UUID}_my%20cat.png`]);
    openImageViewer(img);
    expect(q(".image-viewer-name").textContent).toBe("my cat.png");
    expect(q(".image-viewer-img").alt).toBe("my cat.png");
    expect(q(".image-viewer-open").getAttribute("href")).toBe(
      `/files/${UUID}_my%20cat.png`,
    );
    expect(q(".image-viewer-download").getAttribute("download")).toBe(
      "my cat.png",
    );
  });

  test.each([{ ctrlKey: true }, { metaKey: true }, { shiftKey: true }])(
    "a modified click (%o) still follows the link",
    (mods) => {
      const [img] = renderChatImages(["a.png"]);
      const ev = click(img, mods);
      expect(ev.defaultPrevented).toBe(false);
      expect(imageViewerOpen()).toBe(false);
    },
  );

  test("a purged image (retention placeholder) does not open", () => {
    const [img] = renderChatImages(["gone.png"]);
    img.setAttribute("src", "/static/retention.png");
    click(img);
    expect(imageViewerOpen()).toBe(false);
  });
});

describe("navigation", () => {
  test("arrow keys step through the conversation's images", () => {
    const imgs = renderChatImages(["a.png", "b.png", "c.png"]);
    openImageViewer(imgs[1]);
    expect(q(".image-viewer-count").textContent).toBe("2 / 3");

    key("ArrowRight");
    expect(q(".image-viewer-img").getAttribute("src")).toBe("/files/c.png");
    expect(q(".image-viewer-next").hidden).toBe(true);

    key("ArrowRight"); // already at the last one
    expect(q(".image-viewer-count").textContent).toBe("3 / 3");

    key("ArrowLeft");
    key("ArrowLeft");
    expect(q(".image-viewer-img").getAttribute("src")).toBe("/files/a.png");
    expect(q(".image-viewer-prev").hidden).toBe(true);
  });

  test("the prev/next buttons step too", () => {
    const imgs = renderChatImages(["a.png", "b.png"]);
    openImageViewer(imgs[0]);
    q(".image-viewer-next").click();
    expect(q(".image-viewer-count").textContent).toBe("2 / 2");
    q(".image-viewer-prev").click();
    expect(q(".image-viewer-count").textContent).toBe("1 / 2");
  });

  test("a single image shows no counter or arrows", () => {
    const [img] = renderChatImages(["only.png"]);
    openImageViewer(img);
    expect(q(".image-viewer-count").textContent).toBe("");
    expect(q(".image-viewer-prev").hidden).toBe(true);
    expect(q(".image-viewer-next").hidden).toBe(true);
  });

  test("clicking the picture toggles actual size", () => {
    const [img] = renderChatImages(["a.png"]);
    openImageViewer(img);
    q(".image-viewer-img").click();
    expect(viewer().classList.contains("zoomed")).toBe(true);
    q(".image-viewer-img").click();
    expect(viewer().classList.contains("zoomed")).toBe(false);
  });

  test("keys don't reach the app's shortcuts while the viewer is open", () => {
    const [img] = renderChatImages(["a.png"]);
    openImageViewer(img);
    const spy = jest.fn();
    document.addEventListener("keydown", spy);
    const ev = key("j");
    document.removeEventListener("keydown", spy);
    expect(spy).not.toHaveBeenCalled();
    // ...but keep their default action (Enter/Space press focused buttons).
    expect(ev.defaultPrevented).toBe(false);
  });
});

describe("closing", () => {
  test("Escape closes", () => {
    const [img] = renderChatImages(["a.png"]);
    openImageViewer(img);
    key("Escape");
    expect(imageViewerOpen()).toBe(false);
    expect(q(".image-viewer-img").hasAttribute("src")).toBe(false);
  });

  test("the close button closes", () => {
    const [img] = renderChatImages(["a.png"]);
    openImageViewer(img);
    q(".image-viewer-close").click();
    expect(imageViewerOpen()).toBe(false);
  });

  test("a backdrop click closes, a click on the picture does not", () => {
    const [img] = renderChatImages(["a.png"]);
    openImageViewer(img);
    q(".image-viewer-img").click();
    expect(imageViewerOpen()).toBe(true);
    click(q(".image-viewer-stage"));
    expect(imageViewerOpen()).toBe(false);
  });

  test("keys pass through normally once it is closed", () => {
    renderChatImages([]);
    const spy = jest.fn();
    document.addEventListener("keydown", spy);
    key("j");
    document.removeEventListener("keydown", spy);
    expect(spy).toHaveBeenCalled();
  });
});

describe("hover to enlarge", () => {
  // jsdom loads no images and lays nothing out, so give the thumbnail a
  // natural size and an on-screen box by hand.
  function hoverable(name, { natW = 1600, natH = 1200, thumbW = 400 } = {}) {
    const [img] = renderChatImages([name]);
    sizeImage(img, { natW, natH, thumbW });
    return img;
  }

  function sizeImage(img, { natW = 1600, natH = 1200, thumbW = 400 } = {}) {
    Object.defineProperty(img, "naturalWidth", { value: natW });
    Object.defineProperty(img, "naturalHeight", { value: natH });
    img.getBoundingClientRect = () => ({
      left: 100,
      top: 100,
      width: thumbW,
      height: (thumbW * natH) / natW,
    });
  }

  // jsdom has no PointerEvent; a MouseEvent with pointerType bolted on is
  // what the handlers read.
  function pointer(type, target, pointerType = "mouse") {
    const ev = new MouseEvent(type, {
      bubbles: true,
      clientX: 150,
      clientY: 150,
    });
    Object.defineProperty(ev, "pointerType", { value: pointerType });
    target.dispatchEvent(ev);
  }

  // What elementFromPoint reports under the pointer when the timer fires.
  let underPointer = null;

  const preview = () => document.getElementById("image-hover-preview");
  const shown = () => !!preview() && !preview().hidden;
  const hover = (img, type = "mouse") => {
    underPointer = img;
    pointer("pointerover", img, type);
  };

  beforeEach(() => {
    jest.useFakeTimers();
    window.innerWidth = 1000;
    window.innerHeight = 800;
    document.elementFromPoint = () => underPointer;
  });
  afterEach(() => {
    hideImageHover();
    jest.useRealTimers();
    delete document.elementFromPoint;
    underPointer = null;
  });

  test("shows a larger copy only after resting on the image", () => {
    const img = hoverable("big.png");
    hover(img);
    jest.advanceTimersByTime(IMAGE_HOVER_DELAY_MS - 1);
    expect(shown()).toBe(false);
    jest.advanceTimersByTime(1);
    expect(shown()).toBe(true);
    expect(preview().getAttribute("src")).toBe("/files/big.png");
    // 1600×1200 fitted into 70% of a 1000×800 window → 700×525.
    expect(preview().style.width).toBe("700px");
    expect(preview().style.height).toBe("525px");
  });

  test("scales a small image up, capped at 2×", () => {
    const img = hoverable("small.png", { natW: 300, natH: 200, thumbW: 300 });
    hover(img);
    jest.advanceTimersByTime(IMAGE_HOVER_DELAY_MS);
    expect(shown()).toBe(true);
    expect(preview().style.width).toBe("600px");
    expect(preview().style.height).toBe("400px");
  });

  test("stays on screen", () => {
    const img = hoverable("big.png");
    hover(img);
    jest.advanceTimersByTime(IMAGE_HOVER_DELAY_MS);
    const left = Number.parseFloat(preview().style.left);
    const top = Number.parseFloat(preview().style.top);
    expect(left).toBeGreaterThanOrEqual(IMAGE_HOVER_MARGIN);
    expect(left + 700).toBeLessThanOrEqual(1000 - IMAGE_HOVER_MARGIN);
    expect(top + 525).toBeLessThanOrEqual(800 - IMAGE_HOVER_MARGIN);
  });

  test("survives the message being re-rendered during the delay", () => {
    const img = hoverable("big.png");
    hover(img);
    // The list rebuilds the message: same image, new node.
    const [fresh] = renderChatImages(["big.png"]);
    sizeImage(fresh);
    underPointer = fresh;
    expect(img.isConnected).toBe(false);
    jest.advanceTimersByTime(IMAGE_HOVER_DELAY_MS);
    expect(shown()).toBe(true);
  });

  test("an automatic scroll during the delay doesn't cancel it", () => {
    const img = hoverable("big.png");
    hover(img);
    document.getElementById("chat").dispatchEvent(new Event("scroll"));
    jest.advanceTimersByTime(IMAGE_HOVER_DELAY_MS);
    expect(shown()).toBe(true);
  });

  test("nothing shows if the pointer is no longer on that image", () => {
    const img = hoverable("big.png");
    hover(img);
    underPointer = document.getElementById("chat");
    jest.advanceTimersByTime(IMAGE_HOVER_DELAY_MS);
    expect(shown()).toBe(false);
  });

  test("leaving before the delay cancels it", () => {
    const img = hoverable("big.png");
    hover(img);
    pointer("pointerout", img);
    jest.advanceTimersByTime(IMAGE_HOVER_DELAY_MS);
    expect(shown()).toBe(false);
  });

  test.each(["pointerout", "pointerdown", "keydown", "wheel", "scroll"])(
    "%s hides a shown preview",
    (type) => {
      const img = hoverable("big.png");
      hover(img);
      jest.advanceTimersByTime(IMAGE_HOVER_DELAY_MS);
      expect(shown()).toBe(true);
      img.dispatchEvent(new Event(type, { bubbles: true }));
      expect(shown()).toBe(false);
    },
  );

  test("not shown when it would be no bigger than the thumbnail", () => {
    // Already shown at twice its natural size: no room to grow.
    const img = hoverable("tiny.png", { natW: 100, natH: 100, thumbW: 200 });
    hover(img);
    jest.advanceTimersByTime(IMAGE_HOVER_DELAY_MS);
    expect(shown()).toBe(false);
  });

  test("a touch doesn't start it", () => {
    const img = hoverable("big.png");
    hover(img, "touch");
    jest.advanceTimersByTime(IMAGE_HOVER_DELAY_MS);
    expect(shown()).toBe(false);
  });

  test("a pen does", () => {
    const img = hoverable("big.png");
    hover(img, "pen");
    jest.advanceTimersByTime(IMAGE_HOVER_DELAY_MS);
    expect(shown()).toBe(true);
  });

  test("opening the viewer drops the preview", () => {
    const img = hoverable("big.png");
    hover(img);
    jest.advanceTimersByTime(IMAGE_HOVER_DELAY_MS);
    openImageViewer(img);
    expect(shown()).toBe(false);
  });
});
