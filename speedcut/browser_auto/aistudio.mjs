// The Python wrapper prepends a JSON-serialized request to this program.
const fs = await import("node:fs/promises");
const url = "https://aistudio.google.com/generate-speech";
const speak = 'loc=role:textbox[name="Speech block text"]';
const settings = 'loc=role:button[name="Open voice settings"]';
const voiceSearch = 'loc=role:textbox[name="Search voices"]';
const out = (value) => console.log(JSON.stringify(value));

const entry = request.space === null ? undefined : (await listTaskSpaces()).find((item) => item.id === request.space);
if (request.space !== null && !entry) throw new Error("The requested Ego task space no longer exists.");
const task = !entry ? await taskSpace("SpeedCut AI Studio TTS") : entry.ownership === "user"
  ? await claimTaskSpace(entry.id) : entry.ownership === "agentDelegatedToUser"
    ? await takeOverTaskSpace(entry.id) : await taskSpace(entry.id);
const page = (await task.pages())[0] ?? (await task.adopt((await task.tabs())[0].page));
out({ type: "space", id: task.spaceId });

async function checkManual() {
  const here = new URL(await page.url());
  if (here.origin !== new URL(url).origin) throw new Error("LOGIN_OR_UNEXPECTED_PAGE");
  const needsUser = await page.evaluate(() =>
    !!document.querySelector('iframe[src*="recaptcha"], input[autocomplete="current-password"]') ||
    /verify (you are|that you.re) human|unusual traffic|캡차|로봇이 아닙니다/.test(document.body.innerText.toLowerCase()));
  if (needsUser) throw new Error("LOGIN_OR_CAPTCHA");
}

async function start() {
  await page.goto(url);
  await checkManual();
  await page.click('loc=text="Create new dialog"', { label: "Open AI Studio speech" });
  await page.waitForSelector(speak, { timeout: 15000 });
  const model = await page.evaluate(() => document.body.innerText.includes("gemini-3.8-flash-tts"));
  if (!model) throw new Error("Expected the Gemini 3.8 Flash TTS model.");
}

async function selectVoice(name) {
  await page.click(settings, { label: "Open speech voice settings" });
  await page.fill(voiceSearch, name);
  await page.click("loc=role:button[name=" + JSON.stringify(name) + "]", { label: "Select narration voice" });
  if (await page.evaluate(() => !!document.querySelector('input[aria-label="Search voices"], input[placeholder^="Search 2,000"]'))) {
    await page.click('loc=css:button[aria-label="패널 닫기"],button[aria-label="Close panel"]', { label: "Close speech voice settings" });
  }
  await page.waitForFunction((expected) => {
    const button = document.querySelector('button[aria-label="Open voice settings"]');
    return !!button && button.parentElement.innerText.split("\n").some((text) => text.trim() === expected);
  }, name, { timeout: 7000 });
}

async function generate(row) {
  const source = await page.evaluate(() => Array.from(document.querySelectorAll("audio"), (node) => node.src));
  await page.fill(speak, row.narration);
  await page.click('loc=text="Run"', { label: "Generate this scene audio" });
  await page.waitForFunction((old) => {
    const now = performance.now();
    const current = Array.from(document.querySelectorAll("audio"), (node) => node.src)
      .find((src) => src.startsWith("data:audio/wav;base64,") && src.length >= 50000 && !old.includes(src));
    if (!current || window.speedcutAudio?.src !== current) window.speedcutAudio = { src: current, since: now };
    return !!current && now - window.speedcutAudio.since >= 3000;
  }, source, { timeout: 85000 });
  await checkManual();
  const data = await page.evaluate(() => window.speedcutAudio.src.split(",")[1]);
  await fs.writeFile(row.destination, Buffer.from(data, "base64"), { flag: "wx" });
  out({ type: "saved", scene: row.id });
}

let voice = "";
let shouldStart = true;
let handedOff = false;
for (const row of request.rows) {
  out({ type: "running", scene: row.id });
  for (let attempt = 0; attempt < 2; attempt += 1) {
    try {
      if (shouldStart) {
        await start();
        shouldStart = false;
        voice = "";
      }
      await checkManual();
      if (voice !== row.voice) {
        await selectVoice(row.voice);
        voice = row.voice;
      }
      await generate(row);
      break;
    } catch (err) {
      let error = String(err?.message || err).split("\n")[0];
      try { await checkManual(); } catch (guard) { error = String(guard.message); }
      if (!/LOGIN_OR/.test(error) && attempt === 0) {
        out({ type: "retry", scene: row.id, message: error });
        shouldStart = true;
        continue;
      }
      out({ type: "handoff", scene: row.id, message: error, id: task.spaceId });
      await task.handOff();
      handedOff = true;
      break;
    }
  }
  if (handedOff) break;
}
if (!handedOff) out({ type: "complete", id: task.spaceId });
