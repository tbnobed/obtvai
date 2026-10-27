import assert from "node:assert/strict";
import { test } from "node:test";
import { parsePlaybackSourceError, parseSourcesUnavailable, availabilityIdsParam, isSourceProblem } from "./source-availability.ts";

test("legacy Not Found keeps fallback", () => {
  assert.equal(parsePlaybackSourceError({ detail: "Not Found" }), null);
  assert.equal(parsePlaybackSourceError(null), null);
  assert.equal(parsePlaybackSourceError({ detail: "Media not found" }), null);
});
test("known source-missing detail is recognised", () => {
  assert.equal(parsePlaybackSourceError({ detail: { code: "source_missing", message: "gone" } })?.status, "missing");
  assert.equal(parsePlaybackSourceError({ detail: { status: "temporarily_unreachable" } })?.status, "temporarily_unreachable");
  assert.equal(parsePlaybackSourceError({ detail: "Source file missing" })?.status, "missing");
});
test("409 sources_unavailable parse", () => {
  const err = { status: 409, data: { detail: { code: "sources_unavailable", message: "m", assets: [{ media_id: "a", filename: "a.mov", status: "missing", reason: null }] } } };
  assert.equal(parseSourcesUnavailable(err)?.assets[0].filename, "a.mov");
  assert.equal(parseSourcesUnavailable({ status: 409, data: { detail: "conflict" } }), null);
});
test("ids param + status", () => {
  assert.equal(availabilityIdsParam(["b", "a", "b", null]), "a,b");
  assert.ok(isSourceProblem("missing") && !isSourceProblem("unknown"));
});
test("mount/storage 503 texts map to unreachable", () => {
  assert.equal(parsePlaybackSourceError({ detail: "Archive mount unavailable or unreadable" })?.status, "temporarily_unreachable");
  assert.equal(parsePlaybackSourceError({ detail: "Archive source unavailable" })?.status, "missing");
});
