const beats = Array.from(document.querySelectorAll(".beat"));
window.speedcutAuditTimes = beats.map((beat) => {
  const start = Number(beat.dataset.start);
  const end = Number(beat.dataset.end);
  return {start, sample: start + Math.min(680, (end - start) * .80), end: end - .005};
});
window.speedcutSamples = beats.map((beat) => [Number(beat.dataset.start),
  beat.matches(".icon_burst,.loop_end,.chart_bar") || beat.querySelector("video, .material[data-camera]:not([data-camera='none']), .material-graphic")
    ? null : Number(beat.dataset.start) + 630]);
let active;
window.__setTime = async (ms) => {
  const next = beats.findLast((beat) => Number(beat.dataset.start) <= ms + 0.002) ?? beats[0];
  if (active !== next) {
    if (active) active.hidden = true;
    next.hidden = false;
    active = next;
  }
  const delta = Math.max(0, ms - Number(next.dataset.start));
  const duration = Number(next.dataset.end) - Number(next.dataset.start);
  const progress = Math.min(1, delta / duration);
  const attack = Math.min(1, delta / Math.min(520, duration * .92));
  const punch = Math.sin(Math.PI * attack);
  const press = Math.sin(Math.PI * Math.min(1, attack * 1.2)) ** 2;
  next.style.setProperty("--slide", ((1 - attack) ** 3).toFixed(4));
  next.style.setProperty("--punch", (1 + .08 * punch).toFixed(4));
  next.style.setProperty("--press", press.toFixed(4));
  next.style.setProperty("--progress", progress.toFixed(4));
  next.style.setProperty("--camera", Math.min(1, progress / .85).toFixed(4));
  const growth = Math.min(1, delta / Math.min(580, duration * .92));
  next.style.setProperty("--growth", (1 - (1 - growth) ** 2).toFixed(4));
  next.style.setProperty("--wave", (0.5 + 0.5 * Math.sin(progress * Math.PI * 4)).toFixed(4));
  next.querySelectorAll("kbd[data-enter]").forEach((key, index) => {
    const delay = Math.min(70, duration / 9) * index;
    const motion = Math.max(0, Math.min(1, (delta - delay) / Math.min(185, duration * .68)));
    key.style.setProperty("--key-alpha", Math.min(1, motion * 3.4).toFixed(4));
    key.style.setProperty("--key-press", (Math.sin(Math.PI * motion) ** 2).toFixed(4));
  });
  next.querySelectorAll("[data-track][data-enter]").forEach((bar, index) => {
    const t = Math.max(0, Math.min(1, (delta - index * Math.min(135, duration / 6)) / Math.min(460, duration * .65)));
    bar.style.setProperty("--bar-fill", (1 - (1 - t) ** 2).toFixed(4));
  });

  const video = next.querySelector("video");
  if (video) {
    if (video.readyState < 2) {
      await new Promise((resolve, reject) => {
        video.addEventListener("loadeddata", resolve, { once: true });
        video.addEventListener("error", reject, { once: true });
      });
    }
    const time = (delta / 1000) % video.duration;
    if (Math.abs(video.currentTime - time) >= 0.002) {
      await new Promise((resolve) => {
        video.addEventListener("seeked", resolve, { once: true });
        video.currentTime = time;
      });
    }
  }
};

window.speedcutPrepare = async () => {
  const portrait = innerHeight > innerWidth;
  const factor = (portrait ? 1080 : 1920) / innerWidth;
  const floors = portrait ? {main:120, hero:280, support:56, value:72} : {main:96, hero:96, support:44, value:72};
  for (const beat of beats) {
    await window.__setTime(Number(beat.dataset.start));
    const composition = beat.getBoundingClientRect();
    for (const group of beat.querySelectorAll("[data-type]")) {
      const original = parseFloat(getComputedStyle(group).fontSize);
      const minimum = (floors[group.dataset.type] ?? (portrait ? 44 : 36)) / factor;
      const width = Math.min(group.getBoundingClientRect().width || composition.width, composition.width);
      const longest = Math.max(0, ...Array.from(group.querySelectorAll(".lexeme"), word => word.getBoundingClientRect().width));
      if (longest > width + 1 && original > minimum) {
        group.style.fontSize = Math.max(minimum, Math.floor(original * width / longest)).toFixed(2) + "px";
      }
    }
  }
};

window.speedcutKeys = () => {
  const visible = [];
  for (const mark of active.querySelectorAll('[data-role="key"]')) {
    let opacity = 1;
    let node = mark;
    while (node) {
      const style = getComputedStyle(node);
      if (style.display === "none" || style.visibility !== "visible") { opacity = 0; break; }
      opacity *= Number(style.opacity);
      if (node === active) break;
      node = node.parentElement;
    }
    const box = mark.getBoundingClientRect();
    const bar = mark.querySelector("[data-track]");
    const barShown = !bar || !Number(bar.style.getPropertyValue("--bar")) || bar.getBoundingClientRect().width >= 1;
    if (opacity >= .34 && box.width > 1 && box.height > 1 && box.left >= -1 && box.right <= innerWidth + 1 &&
        box.top >= -1 && box.bottom <= innerHeight + 1 && barShown) visible.push(mark.dataset.key);
  }
  return [...new Set(visible)].sort();
};

window.speedcutMeasure = () => {
  const portrait = innerHeight > innerWidth;
  const factor = (portrait ? 1080 : 1920) / innerWidth;
  const safe = document.querySelector(".shorts-safe") !== null;
  const safeWidth = innerWidth - (safe ? 160 / factor : 0);
  const content = active.querySelector("[data-safe]");
  const bounds = content.getBoundingClientRect();
  const composition = active.getBoundingClientRect();
  const fonts = {};
  let minFont = Infinity;
  const occupied = [];
  const faults = [];
  const words = Array.from(content.querySelectorAll(".lexeme"));
  for (const token of words) {
    const range = document.createRange();
    range.selectNodeContents(token);
    const rows = [...new Set(Array.from(range.getClientRects(), rect => Math.round(rect.top * 4) / 4))];
    if (rows.length > 1) faults.push({type:"split_word", text:token.textContent});
  }
  const walker = document.createTreeWalker(content, NodeFilter.SHOW_TEXT);
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    const element = node.parentElement;
    if (!node.textContent.trim() || element.closest("[aria-hidden=true]")) continue;
    const size = Math.round(parseFloat(getComputedStyle(element).fontSize) * factor * 100) / 100;
    const role = element.closest("[data-type]")?.dataset.type || "other";
    minFont = Math.min(minFont, size);
    fonts[role] = Math.min(fonts[role] ?? Infinity, size);
    const range = new Range();
    range.selectNodeContents(node);
    for (const rect of range.getClientRects()) {
      occupied.push([rect.top, rect.bottom]);
      if (safe && (rect.top * factor < 219 || rect.bottom > innerHeight - 420 / factor || rect.right > safeWidth + 1 || rect.left < 0)) {
        faults.push({type:"text_safe_zone", text:node.textContent.trim()});
      }
      if (rect.top < composition.top - 2 || rect.bottom > composition.bottom + 2 ||
          rect.left < composition.left - 2 || rect.right > composition.right + 2) {
        faults.push({type:"text_outside_content", text:node.textContent.trim()});
      }
    }
  }
  for (const item of document.querySelectorAll("[data-art]")) {
    const box = item.getBoundingClientRect();
    if (box.height > 0) occupied.push([box.top, box.bottom]);
  }
  for (const item of content.querySelectorAll(".material, .bar i, .line-chart svg, .burst, .compare-box, .item, kbd")) {
    const box = item.getBoundingClientRect();
    if (box.height > 0 && box.width > 0) occupied.push([box.top, box.bottom]);
  }
  occupied.sort((a, b) => a[0] - b[0]);
  let previous = 0, gap = 0;
  for (const [top, bottom] of occupied) {
    gap = Math.max(gap, Math.min(innerHeight, top) - previous);
    previous = Math.max(previous, Math.min(innerHeight, bottom));
  }
  gap = Math.max(gap, innerHeight - previous);
  const boxes = (selector) => Array.from(content.querySelectorAll(selector), (item) => item.getBoundingClientRect());
  const media = content.querySelector(".material:not(.material-graphic)");
  const photo = media?.matches(".guided") ? media.querySelector("img") : null;
  let photoMargin = null;
  if (photo) {
    const card = media.getBoundingClientRect();
    const image = photo.getBoundingClientRect();
    photoMargin = Math.round(Math.min(image.left - card.left, card.right - image.right,
                                      image.top - card.top, card.bottom - image.bottom) * factor);
  }
  return {
    template: active.classList[1],
    words_checked: words.length,
    key_ids: window.speedcutKeys(),
    media_padding_px: photoMargin,
    palette_bg: getComputedStyle(document.querySelector(".canvas-deck")).backgroundColor,
    min_font_px: Number.isFinite(minFont) ? minFont : null,
    fonts_px: fonts,
    content_width_ratio: bounds.width / safeWidth,
    empty_band_ratio: gap / innerHeight,
    keycap_min_px: boxes("kbd").length ? Math.min(...boxes("kbd").map((box) => box.width * factor)) : null,
    bar_thickness_min_px: boxes(".bar i").length ? Math.min(...boxes(".bar i").map((box) => box.height * factor)) : null,
    image_area_ratio: media ? media.offsetWidth * media.offsetHeight / (content.offsetWidth * content.offsetHeight) : null,
    faults,
  };
};
