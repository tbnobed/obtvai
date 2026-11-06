// Targeted rendering check using normal development login and network fixtures.
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import fs from "node:fs/promises";
import os from "node:os";
import path from "node:path";
const base = process.env.BASE_URL || "http://127.0.0.1:80";
const profile = await fs.mkdtemp(path.join(os.tmpdir(), "obtv-search-preview-"));
const port = 9234;
const browser = spawn("chromium", ["--headless", "--no-sandbox", "--disable-dev-shm-usage",
  `--remote-debugging-port=${port}`, `--user-data-dir=${profile}`, "about:blank"], { stdio: "ignore" });
const delay = ms => new Promise(r => setTimeout(r, ms));
let socket;
try {
  let target;
  for (let i = 0; i < 100; i++) {
    try { target = await (await fetch(`http://127.0.0.1:${port}/json/new?about:blank`, { method: "PUT" })).json(); break; }
    catch { await delay(100); }
  }
  assert(target);
  socket = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise(r => socket.addEventListener("open", r, { once: true }));
  let id = 0;
  const pending = new Map(), errors = [];
  const call = (method, params = {}) => new Promise((resolve, reject) => {
    const key = ++id; pending.set(key, { resolve, reject });
    socket.send(JSON.stringify({ id: key, method, params }));
  });
  const result = (media_id, match_type, thumbnail_url, start_time = 42) => ({
    media_id, filename: `Search preview ${media_id}.mov`, match_type, thumbnail_url,
    start_time, end_time: start_time + 4, score: 1, snippet: "Helping families in need.",
  });
  const fixture = { query: "helping families in need", took_ms: 5, results: [
    result("fixture-a", "filename", "poster-bars.jpg", 0),
    result("fixture-a", "transcript", "scene-fixture.svg"),
    result("fixture-b", "transcript_related", null),
    result("fixture-c", "transcript", null),
  ] };
  socket.addEventListener("message", async ev => {
    const m = JSON.parse(ev.data);
    if (m.id) { const p = pending.get(m.id); pending.delete(m.id); m.error ? p?.reject(m.error) : p?.resolve(m.result); }
    if (m.method === "Runtime.exceptionThrown") errors.push(m.params.exceptionDetails.text);
    if (m.method === "Fetch.requestPaused") {
      const { requestId, request } = m.params;
      const pathname = new URL(request.url).pathname;
      if (pathname === "/api/search" && request.method === "POST") {
        await call("Fetch.fulfillRequest", { requestId, responseCode: 200,
          responseHeaders: [{ name: "Content-Type", value: "application/json" }],
          body: Buffer.from(JSON.stringify(fixture)).toString("base64") });
      } else if (pathname.endsWith("/scene-fixture.svg")) {
        await call("Fetch.fulfillRequest", { requestId, responseCode: 200,
          responseHeaders: [{ name: "Content-Type", value: "image/svg+xml" }],
          body: Buffer.from('<svg xmlns="http://www.w3.org/2000/svg" width="640" height="360"><rect width="640" height="360" fill="#b4ced8"/><text x="40" y="180" font-size="30">Matching scene at 00:42</text></svg>').toString("base64") });
      } else await call("Fetch.continueRequest", { requestId });
    }
  });
  const evaluate = async expression => {
    const r = await call("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true });
    assert(!r.exceptionDetails, r.exceptionDetails?.text);
    return r.result.value;
  };
  await call("Runtime.enable");
  await call("Page.enable");
  await call("Emulation.setDeviceMetricsOverride", { width: 1280, height: 900, deviceScaleFactor: 1, mobile: false });
  await call("Page.navigate", { url: base });
  await delay(1500);
  assert.equal(await evaluate(`fetch("/api/auth/login",{method:"POST",credentials:"include",headers:{"Content-Type":"application/json"},body:JSON.stringify({username:"admin",password:"obtv"})}).then(r=>r.status)`), 200);
  await call("Fetch.enable", { patterns: [{ urlPattern: "*api/search" }, { urlPattern: "*scene-fixture.svg" }] });
  await call("Page.navigate", { url: base + "/library?search_q=helping%20families%20in%20need" });
  for (let i = 0; i < 100; i++) {
    if (await evaluate(`document.querySelectorAll('[data-testid="search-asset-card"]').length===3`)) break;
    await delay(100);
  }
  const state = await evaluate(`({
    cards:document.querySelectorAll('[data-testid="search-asset-card"]').length,
    text:document.querySelector('[data-testid="search-results-grid"]')?.textContent,
    images:[...document.querySelectorAll('[data-testid="search-results-grid"] img')].map(e=>e.getAttribute("src")),
    hint:document.querySelector('[data-testid="search-relevance-hint"]')?.textContent
  })`);
  assert.equal(state.cards, 3);
  assert(state.text.includes("Related transcript"));
  assert(state.text.includes("1 related moment"));
  assert(state.text.includes("Moment preview unavailable"));
  assert(state.images.includes("/api/thumbnails/scene-fixture.svg"));
  assert(!state.images.some(src => src.includes("poster-bars")));
  assert(state.hint.includes("literal transcript"));
  await fs.mkdir("generated-artifacts/search-tests", { recursive: true });
  await delay(300);
  const shot = await call("Page.captureScreenshot", { format: "jpeg", quality: 80 });
  await fs.writeFile("generated-artifacts/search-tests/desktop.jpg", Buffer.from(shot.data, "base64"));
  await call("Emulation.setDeviceMetricsOverride", { width: 390, height: 844, deviceScaleFactor: 1, mobile: true });
  await delay(300);
  assert(await evaluate("document.documentElement.scrollWidth<=window.innerWidth"));
  assert.deepEqual(errors, []);
  console.log("PASS: moment preview replaces poster; missing preview explicit; related labels distinct; mobile fits; no browser exceptions.");
} finally {
  socket?.close(); browser.kill();
  await delay(200);
  await fs.rm(profile, { recursive: true, force: true });
}
