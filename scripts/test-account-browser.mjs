// Real Chromium checks of invitation / password-recovery flows against the
// development preview (mock api-server). Uses the public mock login fixture.
// Valid-token flows are produced ONLY by CDP Fetch interception here — the app
// and the mock server never mint usable tokens.
// Run: node scripts/test-account-browser.mjs   (BASE_URL defaults to http://127.0.0.1:80)
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import fs from "node:fs/promises";
import os from "node:os";
import path from "node:path";

const base = process.env.BASE_URL || "http://127.0.0.1:80";
const port = 9231;
const profile = await fs.mkdtemp(path.join(os.tmpdir(), "obtv-account-browser-"));
const browser = spawn("chromium", ["--headless", "--no-sandbox", "--disable-dev-shm-usage",
  `--remote-debugging-port=${port}`, `--user-data-dir=${profile}`, "about:blank"], { stdio: "ignore" });
const delay = (ms) => new Promise((r) => setTimeout(r, ms));
let socket;
const results = [];
const step = async (name, fn) => {
  try { await fn(); results.push(["PASS", name]); console.log("PASS", name); }
  catch (e) { results.push(["FAIL", name]); console.log("FAIL", name, "\n ", e.message); }
};

try {
  let target;
  for (let i = 0; i < 100; i++) {
    try { target = await (await fetch(`http://127.0.0.1:${port}/json/new?about:blank`, { method: "PUT" })).json(); break; }
    catch { await delay(100); }
  }
  assert(target, "Chromium did not start");
  socket = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((r) => socket.addEventListener("open", r, { once: true }));
  let id = 0; const pending = new Map(); const errors = [];
  // url-suffix -> handler(postData) => {status, body} | null (continue to real server)
  const intercepts = new Map(); const captured = [];
  const call = (method, params = {}) => new Promise((resolve, reject) => {
    const r = ++id; pending.set(r, { resolve, reject }); socket.send(JSON.stringify({ id: r, method, params }));
  });
  socket.addEventListener("message", async (ev) => {
    const m = JSON.parse(ev.data);
    if (m.id) { const p = pending.get(m.id); pending.delete(m.id); if (m.error) p.reject(new Error(JSON.stringify(m.error))); else p.resolve(m.result); }
    if (m.method === "Runtime.exceptionThrown") errors.push(m.params.exceptionDetails.exception?.description ?? m.params.exceptionDetails.text);
    if (m.method === "Fetch.requestPaused") {
      const { requestId, request } = m.params;
      const pathname = new URL(request.url).pathname;
      const handler = [...intercepts.entries()].find(([k]) => pathname.endsWith(k))?.[1];
      const out = handler ? handler(request.postData ?? "", request.method, pathname) : null;
      if (out) {
        captured.push({ path: pathname, method: request.method, body: request.postData ?? "" });
        if (out.status === 204) { await call("Fetch.fulfillRequest", { requestId, responseCode: 204, responseHeaders: [] }); return; }
        await call("Fetch.fulfillRequest", { requestId, responseCode: out.status,
          responseHeaders: [{ name: "Content-Type", value: "application/json" }],
          body: Buffer.from(JSON.stringify(out.body)).toString("base64") });
      } else {
        await call("Fetch.continueRequest", { requestId });
      }
    }
  });
  const evaluate = async (expr) => {
    const r = await call("Runtime.evaluate", { expression: expr, awaitPromise: true, returnByValue: true });
    if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description ?? r.exceptionDetails.text);
    return r.result.value;
  };
  const sel = (tid) => `[data-testid="${tid}"]`;
  const waitFor = async (tid, ms = 6000) => {
    for (let i = 0; i < ms / 100; i++) { if (await evaluate(`!!document.querySelector(${JSON.stringify(sel(tid))})`)) return; await delay(100); }
    throw new Error(`Timed out waiting for ${tid}`);
  };
  const text = (tid) => evaluate(`document.querySelector(${JSON.stringify(sel(tid))})?.textContent ?? null`);
  const click = async (tid) => {
    await waitFor(tid);
    const rect = await evaluate(`(()=>{const e=document.querySelector(${JSON.stringify(sel(tid))});e.scrollIntoView({block:"center"});const r=e.getBoundingClientRect();return {x:r.x+r.width/2,y:r.y+r.height/2}})()`);
    await call("Input.dispatchMouseEvent", { type: "mousePressed", ...rect, button: "left", clickCount: 1 });
    await call("Input.dispatchMouseEvent", { type: "mouseReleased", ...rect, button: "left", clickCount: 1 });
    await delay(250);
  };
  const type = async (tid, value) => {
    await waitFor(tid);
    await evaluate(`(()=>{const e=document.querySelector(${JSON.stringify(sel(tid))});e.focus();
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,"value").set.call(e,${JSON.stringify(value)});
      e.dispatchEvent(new Event("input",{bubbles:true}));})()`);
  };
  const go = async (route) => {
    await call("Page.navigate", { url: base + route });
    for (let i = 0; i < 100; i++) {
      await delay(100);
      try { if (await evaluate(`document.readyState==="complete" && (document.querySelector("#root")?.textContent.length ?? 0) > 10`)) break; } catch { /* navigating */ }
    }
    await delay(400);
  };
  const login = async () => {
    const s = await evaluate(`fetch("/api/auth/login",{method:"POST",credentials:"include",headers:{"Content-Type":"application/json"},body:JSON.stringify({username:"admin",password:"obtv"})}).then(r=>r.status)`);
    assert.equal(s, 200, "mock admin login failed");
  };
  const meStatus = () => evaluate(`fetch("/api/auth/me",{credentials:"include"}).then(r=>r.status)`);
  const shot = async (name) => fs.writeFile(`/tmp/obtv-account-${name}.png`,
    Buffer.from((await call("Page.captureScreenshot", { format: "png" })).data, "base64"));

  await call("Runtime.enable"); await call("Page.enable");
  await call("Fetch.enable", { patterns: [{ urlPattern: "*/api/auth/invite/*" }, { urlPattern: "*/api/auth/password/*" }, { urlPattern: "*/api/users/*" }] });
  await call("Emulation.setDeviceMetricsOverride", { width: 1280, height: 900, deviceScaleFactor: 1, mobile: false });
  await go("/");
  await evaluate(`localStorage.setItem("obtv-theme","light")`);

  await step("login links to forgot password", async () => {
    await go("/");
    await click("link-forgot-password");
    await waitFor("input-forgot-email");
  });

  await step("forgot: real mock reports mail unavailable (503)", async () => {
    await go("/forgot-password");
    await type("input-forgot-email", "someone@example.org");
    await click("button-forgot-submit");
    await waitFor("text-forgot-error");
    assert.match(await text("text-forgot-error"), /not configured/i);
  });

  await step("forgot: intercepted success shows generic message for unknown address", async () => {
    intercepts.set("/auth/password/forgot", () => ({ status: 200, body: { message: "server wording ignored" } }));
    await go("/forgot-password");
    await type("input-forgot-email", "nobody-here@example.org");
    await click("button-forgot-submit");
    await waitFor("text-forgot-sent");
    const t = await text("text-forgot-sent");
    assert.match(t, /If an account uses that email/);
    assert(!t.includes("server wording ignored"));
    intercepts.delete("/auth/password/forgot");
  });

  await step("accept invite: valid token while signed in -> exact payload, fragment cleared, signed out", async () => {
    await login();
    intercepts.set("/auth/invite/inspect", () => ({ status: 200, body: { email: "new.person@example.org", role: "viewer", expires_at: "2031-03-04T10:00:00Z" } }));
    intercepts.set("/auth/invite/accept", () => ({ status: 200, body: { message: "Account created" } }));
    captured.length = 0;
    await go("/accept-invite#token=inv-tok_123.ABC");
    await waitFor("input-invite-username");
    assert.equal(await evaluate("location.hash"), "", "fragment not stripped");
    assert.equal(await text("text-invite-email"), "new.person@example.org");
    assert.equal(await text("text-invite-role"), "View only");
    await type("input-invite-username", "short pw");
    await type("input-invite-password", "\u{1F600}".repeat(11));
    await type("input-invite-confirm", "\u{1F600}".repeat(11));
    await click("button-invite-submit");
    await waitFor("error-invite-username");
    await waitFor("error-invite-password");
    assert(!captured.some((c) => c.path.endsWith("/accept")), "submitted invalid form");
    await type("input-invite-username", "new.person");
    await type("input-invite-display-name", "New Person");
    await type("input-invite-password", "correct horse battery");
    await type("input-invite-confirm", "correct horse battery");
    await click("button-invite-submit");
    await waitFor("input-username", 8000);
    const inspect = captured.find((c) => c.path.endsWith("/invite/inspect"));
    assert.deepEqual(JSON.parse(inspect.body), { token: "inv-tok_123.ABC" });
    const acc = captured.find((c) => c.path.endsWith("/invite/accept"));
    assert.deepEqual(JSON.parse(acc.body), { token: "inv-tok_123.ABC", username: "new.person", password: "correct horse battery", display_name: "New Person" });
    assert.equal(await meStatus(), 401, "session still active after accept");
    assert.equal(await evaluate(`Object.keys(localStorage).some(k=>localStorage.getItem(k).includes("inv-tok"))`), false);
    intercepts.clear();
  });

  await step("accept invite: real mock rejects token (expired/used message)", async () => {
    await go("/accept-invite#token=whatever");
    await waitFor("text-invite-invalid");
    assert.match(await text("text-invite-invalid"), /invalid or has expired/i);
  });

  await step("reset password: valid while signed in -> signed out at login", async () => {
    await login();
    intercepts.set("/auth/password/reset", () => ({ status: 200, body: { message: "ok" } }));
    captured.length = 0;
    await go("/reset-password#token=rst-1");
    await waitFor("input-reset-new");
    assert.equal(await evaluate("location.hash"), "");
    await type("input-reset-new", "a-brand-new-pass");
    await type("input-reset-confirm", "a-brand-new-pass");
    await click("button-reset-submit");
    await waitFor("input-username", 8000);
    assert.deepEqual(JSON.parse(captured.find((c) => c.path.endsWith("/reset")).body), { token: "rst-1", password: "a-brand-new-pass" });
    assert.equal(await meStatus(), 401);
  });

  await step("reset password: replayed token shows error (anonymous)", async () => {
    intercepts.set("/auth/password/reset", () => ({ status: 400, body: { detail: "This reset link was already used." } }));
    await go("/reset-password#token=rst-1");
    await type("input-reset-new", "a-brand-new-pass");
    await type("input-reset-confirm", "a-brand-new-pass");
    await click("button-reset-submit");
    await waitFor("text-reset-error");
    assert.match(await text("text-reset-error"), /already used/);
    intercepts.clear();
  });

  await step("admin: mail status, email save, invite unavailable", async () => {
    await login();
    await go("/users");
    await waitFor("text-mail-configured");
    assert.match(await text("text-mail-configured"), /not configured/);
    // Mock state is in-memory per server process; a previous run may have saved one.
    await waitFor("button-edit-email-editor");
    const fresh = `editor+${Date.now()}@example.org`;
    await click("button-edit-email-editor");
    await type("input-email-editor", fresh);
    await click("button-save-email-editor");
    await waitFor("text-email-editor");
    for (let i = 0; i < 40 && (await text("text-email-editor")) !== fresh; i++) await delay(100);
    assert.equal(await text("text-email-editor"), fresh);
    await type("input-invite-email", "fresh@example.org");
    await click("button-send-invite");
    await waitFor("text-invite-form-error");
    assert.match(await text("text-invite-form-error"), /not configured/i);
    await waitFor("status-invitations-empty");
    assert.equal(await evaluate(`/token=/i.test(document.body.innerText)`), false, "token text in admin UI");
    await shot("users-light");
  });

  await step("admin (intercepted): configured mail, create/resend/revoke, disabled terminal states", async () => {
    const iso = (d) => new Date(Date.UTC(2031, 0, d)).toISOString();
    let invs = [
      { id: "inv-pend", email: "pending@example.org", role: "user", status: "pending", created_at: iso(1), expires_at: iso(8) },
      { id: "inv-used", email: "used@example.org", role: "viewer", status: "used", created_at: iso(2), expires_at: iso(9) },
      { id: "inv-rev", email: "revoked@example.org", role: "admin", status: "revoked", created_at: iso(3), expires_at: iso(10) },
    ];
    let n = 0; let listGets = 0;
    intercepts.set("/users/mail-status", (_b, m) => m === "GET" ? { status: 200, body: { configured: true, sender: "OBTV <no-reply@obtv.example>", app_url: "https://obtv.example" } } : null);
    intercepts.set("/users/invitations", (b, m) => {
      if (m === "GET") { listGets++; return { status: 200, body: invs }; }
      if (m === "POST") { const d = JSON.parse(b); const inv = { id: `inv-new${++n}`, email: d.email, role: d.role, status: "pending", created_at: iso(4), expires_at: iso(11) }; invs = [...invs, inv]; return { status: 201, body: inv }; }
      return null;
    });
    intercepts.set("/resend", (_b, m, p) => {
      if (m !== "POST") return null;
      const oldId = p.split("/").at(-2); const old = invs.find((i) => i.id === oldId);
      const fresh = { ...old, id: `inv-re${++n}`, status: "active", created_at: iso(5), expires_at: iso(12) };
      invs = [...invs.map((i) => i.id === oldId ? { ...i, status: "revoked" } : i), fresh];
      return { status: 200, body: fresh };
    });
    for (const id of ["inv-pend", "inv-used", "inv-rev", "inv-new1", "inv-re2"]) {
      intercepts.set(`/users/invitations/${id}`, (_b, m) => {
        if (m !== "DELETE") return null;
        invs = invs.map((i) => i.id === id ? { ...i, status: "revoked" } : i); return { status: 204 };
      });
    }
    const disabled = (tid) => evaluate(`document.querySelector(${JSON.stringify(sel(tid))}).disabled`);
    const waitText = async (tid, re) => { for (let i = 0; i < 60; i++) { if (re.test((await text(tid)) ?? "")) return; await delay(100); } throw new Error(`${tid} never matched ${re}: ${await text(tid)}`); };
    await login();
    await go("/users");
    await waitFor("text-mail-sender");
    assert.match(await text("text-mail-configured"), /is configured/);
    assert.equal(await text("text-mail-sender"), "OBTV <no-reply@obtv.example>");
    assert.match(await text("status-mail"), /isn't confirmed/);
    await waitFor("row-invitation-inv-pend");
    assert.equal(await disabled("button-resend-invitation-inv-used"), true);
    assert.equal(await disabled("button-revoke-invitation-inv-used"), true);
    assert.equal(await disabled("button-resend-invitation-inv-rev"), true);
    assert.equal(await disabled("button-revoke-invitation-inv-rev"), true);
    assert.equal(await disabled("button-resend-invitation-inv-pend"), false);
    assert.equal(await disabled("button-revoke-invitation-inv-pend"), false);
    // create -> appears via invalidate/refetch
    const before = listGets; captured.length = 0;
    await type("input-invite-email", "brand.new@example.org");
    await click("button-send-invite");
    await waitFor("row-invitation-inv-new1");
    assert(listGets > before, "list not refetched after create");
    assert.deepEqual(JSON.parse(captured.find((c) => c.method === "POST" && c.path.endsWith("/users/invitations")).body), { email: "brand.new@example.org", role: "user" });
    assert.equal(await text("status-invitation-inv-new1"), "pending");
    assert.equal(await evaluate(`document.querySelector('[data-testid="input-invite-email"]').value`), "");
    // resend -> old revoked, fresh active row
    await click("button-resend-invitation-inv-pend");
    await waitFor("row-invitation-inv-re2");
    assert.equal(await text("status-invitation-inv-re2"), "active");
    await waitText("status-invitation-inv-pend", /^revoked$/);
    assert.equal(await disabled("button-resend-invitation-inv-pend"), true);
    // revoke with confirmation
    // Toasts from resend can overlap the row; dismiss them before a real mouse click.
    await evaluate(`document.querySelectorAll('[toast-close]').forEach(b=>b.click())`);
    await delay(400);
    await click("button-revoke-invitation-inv-new1");
    await waitFor("button-confirm-revoke");
    await click("button-confirm-revoke");
    await waitText("status-invitation-inv-new1", /^revoked$/);
    assert(captured.some((c) => c.method === "DELETE" && c.path.endsWith("/users/invitations/inv-new1")));
    for (let i = 0; i < 30 && await evaluate(`!!document.querySelector('[data-testid="button-confirm-revoke"]')`); i++) await delay(100);
    assert.equal(await evaluate(`!!document.querySelector('[data-testid="button-confirm-revoke"]')`), false, "dialog stayed open");
    assert.equal(await disabled("button-revoke-invitation-inv-new1"), true);
    assert.equal(await evaluate(`/token=/i.test(document.body.innerText)`), false);
    await shot("users-intercepted");
    intercepts.clear();
  });

  await step("theme: public pages follow light and dark tokens", async () => {
    const bgs = {};
    for (const mode of ["light", "dark"]) {
      await evaluate(`localStorage.setItem("obtv-theme",${JSON.stringify(mode)})`);
      await go("/forgot-password");
      assert.equal(await evaluate(`document.documentElement.classList.contains("dark")`), mode === "dark");
      bgs[mode] = await evaluate(`getComputedStyle(document.querySelector("[data-testid=text-auth-title]").closest(".bg-card")).backgroundColor`);
      await shot(`forgot-${mode}`);
    }
    assert.notEqual(bgs.light, bgs.dark, "card background identical in both themes");
  });

  await step("Campaigns hidden and bookmarked routes redirect", async () => {
    await login();
    for (const path of ["/campaigns", "/campaigns/example-campaign"]) {
      await go(path);
      for (let i=0;i<40;i++) {
        if(await evaluate(`location.pathname === "/" && !!document.querySelector('a[href="/library"]')`))break;
        await delay(100);
      }
      assert.equal(await evaluate(`location.pathname`),"/");
      assert.equal(await evaluate(`document.querySelector('a[href="/campaigns"]')`),null);
      assert(await evaluate(`!!document.querySelector('a[href="/library"]')`));
    }
    await shot("campaigns-hidden");
  });
  assert.deepEqual(errors, [], "uncaught page errors: " + errors.join("\n"));
} finally {
  socket?.close(); browser.kill(); await fs.rm(profile, { recursive: true, force: true }).catch(() => {});
}
const failed = results.filter(([s]) => s === "FAIL").length;
console.log(`\n${results.length - failed}/${results.length} account browser checks passed`);
process.exit(failed ? 1 : 0);
