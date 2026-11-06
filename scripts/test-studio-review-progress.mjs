// Normal development sign-in; fixture only the project under test.
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import fs from "node:fs/promises";
import os from "node:os";
import path from "node:path";
const base = "http://127.0.0.1:80", port = 9237;
const profile = await fs.mkdtemp(path.join(os.tmpdir(), "studio-progress-"));
const browser = spawn("chromium", ["--headless", "--no-sandbox", "--disable-dev-shm-usage",
  `--remote-debugging-port=${port}`, `--user-data-dir=${profile}`, "about:blank"], { stdio: "ignore" });
const delay = ms => new Promise(resolve => setTimeout(resolve, ms));
let socket;
try {
  let target;
  for (let i = 0; i < 100; i++) {
    try { target = await (await fetch(`http://127.0.0.1:${port}/json/new?about:blank`, { method: "PUT" })).json(); break; }
    catch { await delay(100); }
  }
  assert(target);
  socket = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise(resolve => socket.addEventListener("open", resolve, { once: true }));
  let id = 0;
  const pending = new Map(), errors = [];
  const call = (method, params = {}) => new Promise((resolve, reject) => {
    const key = ++id;
    pending.set(key, { resolve, reject });
    socket.send(JSON.stringify({ id: key, method, params }));
  });
  const progress = "Reviewing hour-program.mov — section 8 of 14 (source 1 of 1). Existing draft is unchanged.";
  let languageAsset, languageWrite;
  socket.addEventListener("message", async event => {
    const message = JSON.parse(event.data);
    if (message.id) {
      const waiter = pending.get(message.id); pending.delete(message.id);
      if (message.error) waiter?.reject(message.error); else waiter?.resolve(message.result);
    }
    if (message.method === "Runtime.exceptionThrown") errors.push(message.params.exceptionDetails.text);
    if (message.method === "Fetch.requestPaused") {
      const { requestId, request } = message.params;
      const pathname = new URL(request.url).pathname;
      let data;
      if (languageAsset && pathname === "/api/jobs" && new URL(request.url).searchParams.get("media_id") === languageAsset.id) data = [];
      else if (languageAsset && pathname === `/api/media/${languageAsset.id}`) data = languageAsset;
      else if (languageAsset && pathname === `/api/media/${languageAsset.id}/source-language`) {
        languageWrite = JSON.parse(request.postData);
        languageAsset = { ...languageAsset, source_language_override: languageWrite.language,
          detected_language: "en", language_detection: { status: "override" } };
        data = languageAsset;
      }
      else if (pathname.endsWith("/chat")) data = [
        { id: "review-user", role: "user", content: "Make a one-minute spoken reel.", status: "ready", created_at: new Date().toISOString() },
        { id: "review-assistant", role: "assistant", content: progress, status: "running", created_at: new Date().toISOString() },
      ];
      else if (pathname.endsWith("/cut/feedback")) data = [];
      else if (pathname.endsWith("/cut")) data = { version: 0, clips: [], versions: [] };
      else if (pathname === "/api/projects/review-fixture") data = {
        id: "review-fixture", name: "Long-form review test", description: "", media_ids: [],
        media_ranges: {}, target_runtime_seconds: 60, created_at: new Date().toISOString(),
      };
      if (data !== undefined) await call("Fetch.fulfillRequest", { requestId, responseCode: 200,
        responseHeaders: [{ name: "Content-Type", value: "application/json" }],
        body: Buffer.from(JSON.stringify(data)).toString("base64") });
      else await call("Fetch.continueRequest", { requestId });
    }
  });
  const evaluate = async expression => {
    const result = await call("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true });
    assert(!result.exceptionDetails, result.exceptionDetails?.text);
    return result.result.value;
  };
  await call("Runtime.enable"); await call("Page.enable");
  await call("Page.navigate", { url: base }); await delay(1200);
  assert.equal(await evaluate(`fetch("/api/auth/login",{method:"POST",credentials:"include",
    headers:{"Content-Type":"application/json"},body:JSON.stringify({username:"admin",password:"obtv"})}).then(r=>r.status)`), 200);
  if (process.env.TEST_SOURCE_LANGUAGE) {
    const media = await evaluate(`fetch("/api/media",{credentials:"include"}).then(r=>r.json())`);
    languageAsset = (Array.isArray(media) ? media : media.items)[0];
    assert(languageAsset?.id);
    await call("Fetch.enable", { patterns: [{ urlPattern: `*api/media/${languageAsset.id}*` }, { urlPattern: "*api/jobs*" }] });
    await call("Page.navigate", { url: base + "/library/" + languageAsset.id });
    for (let i = 0; i < 100; i++) {
      if (await evaluate(`!!document.querySelector('[aria-label="Source speech language"]')`)) break;
      await evaluate(`Array.from(document.querySelectorAll("button")).find(b=>b.textContent.trim()==="Transcript")?.click()`);
      await delay(100);
    }
    await evaluate(`document.querySelector('[aria-label="Source speech language"]').click()`);
    await delay(200);
    await evaluate(`Array.from(document.querySelectorAll('[role="option"]')).find(o=>o.textContent.trim()==="English").click()`);
    await evaluate(`Array.from(document.querySelectorAll("button")).find(b=>b.textContent.trim()==="Apply and re-transcribe").click()`);
    for (let i = 0; i < 50 && !languageWrite; i++) await delay(100);
    assert.deepEqual(languageWrite, { language: "en", reprocess: true });
    await call("Page.reload");
    for (let i = 0; i < 100; i++) {
      if (await evaluate(`!!document.querySelector('[aria-label="Source speech language"]')`)) break;
      await delay(100);
    }
    assert((await evaluate(`document.querySelector('[aria-label="Source speech language"]')?.textContent`)).includes("English"));
    await evaluate(`document.querySelector('[aria-label="Source speech language"]').click()`);
    await delay(150);
    await evaluate(`Array.from(document.querySelectorAll('[role="option"]')).find(o=>o.textContent.trim()==="Detect automatically").click()`);
    languageWrite = undefined;
    await evaluate(`Array.from(document.querySelectorAll("button")).find(b=>b.textContent.trim()==="Apply and re-transcribe").click()`);
    for (let i = 0; i < 50 && !languageWrite; i++) await delay(100);
    assert.deepEqual(languageWrite, { language: null, reprocess: true });
    assert.deepEqual(errors, []);
    console.log("PASS: source-language control sends English, survives reload, and explicitly clears to automatic detection.");
    process.exitCode = 0;
  } else {
  await call("Fetch.enable", { patterns: [{ urlPattern: "*api/projects/review-fixture*" }] });
  await call("Page.navigate", { url: base + "/studio/review-fixture?tab=studio" });
  let text = "";
  for (let i = 0; i < 100; i++) {
    text = await evaluate(`document.querySelector('[data-testid="chat-msg-review-assistant"]')?.textContent || ""`);
    if (text.includes("section 8 of 14")) break;
    await delay(100);
  }
  assert(text.includes(progress), `Progress not rendered: ${text}`);
  assert.deepEqual(errors, []);
  await fs.mkdir("generated-artifacts/editorial-tests", { recursive: true });
  const shot = await call("Page.captureScreenshot", { format: "jpeg", quality: 75 });
  await fs.writeFile("generated-artifacts/editorial-tests/progress.jpg", Buffer.from(shot.data, "base64"));
  console.log("PASS: signed-in Studio displays full-source review progress without browser exceptions.");
  }
} finally {
  socket?.close(); browser.kill(); await delay(200);
  await fs.rm(profile, { recursive: true, force: true });
}
