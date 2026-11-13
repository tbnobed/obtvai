import assert from "node:assert/strict";
import { test } from "node:test";
import {
  canResumeReview, hasReadyPreview, isDraftDirty, isDraftStale, needsPolling, resolveMediaUrl, validateDraft,
} from "./dub-review.ts";

const p = { key: "a", state: "blocked", text: "Hola", start: 1, end: 2, min_start: 0.5, max_end: 3, revision: 2 };

test("dirty and stale drafts", () => {
  assert.equal(isDraftDirty(p, undefined), false);
  assert.equal(isDraftDirty(p, { text: "Hola", start: "1", end: "2", baseRevision: 2 }), false);
  assert.equal(isDraftDirty(p, { text: "Hola!", start: "1", end: "2", baseRevision: 2 }), true);
  assert.equal(isDraftStale(p, { text: "x", start: "1", end: "2", baseRevision: 1 }), true);
});

test("window constraints", () => {
  assert.equal(validateDraft(p, { text: "x", start: "0.6", end: "2.9", baseRevision: 2 }), null);
  assert.match(validateDraft(p, { text: "x", start: "0.1", end: "2", baseRevision: 2 }) ?? "", /earlier/);
  assert.match(validateDraft(p, { text: "x", start: "1", end: "3.5", baseRevision: 2 }) ?? "", /later/);
  assert.match(validateDraft(p, { text: "x", start: "2", end: "1", baseRevision: 2 }) ?? "", /after/);
  assert.match(validateDraft(p, { text: " ", start: "1", end: "2", baseRevision: 2 }) ?? "", /empty/);
});

test("preview, polling and resume gates", () => {
  assert.equal(hasReadyPreview({ state: "preview_ready", preview_url: null }), false);
  assert.equal(hasReadyPreview({ state: "preview_ready", preview_url: "/api/x.wav" }), true);
  assert.equal(needsPolling({ status: "needs_review", passages: [{ state: "preview_pending" }] }, false), true);
  assert.equal(needsPolling({ status: "needs_review", passages: [{ state: "blocked" }] }, true), false);
  assert.equal(needsPolling({ status: "running", passages: [] }, false), true);
  const r = { can_resume: true, job_id: "j", passages: [{ state: "approved" }] };
  assert.equal(canResumeReview(r, false), true);
  assert.equal(canResumeReview(r, true), false);
  assert.equal(canResumeReview({ ...r, passages: [{ state: "approved" }, { state: "blocked" }] }, false), false);
});

test("base path resolution", () => {
  assert.equal(resolveMediaUrl("/api/a.wav", "/"), "/api/a.wav");
  assert.equal(resolveMediaUrl("/api/a.wav", "/app/"), "/app/api/a.wav");
  assert.equal(resolveMediaUrl("/app/api/a.wav", "/app/"), "/app/api/a.wav");
  assert.equal(resolveMediaUrl("https://x/a.wav", "/app/"), "https://x/a.wav");
});
