import assert from "node:assert/strict";
import { test } from "node:test";
import { momentumLabel, relativeTime, broadcastText, matchCountLabel } from "./ig-trends.ts";

test("momentum wording requires measurement", () => {
  assert.equal(momentumLabel({ momentum_state: "measuring", snapshot_count: 1 }), "Measuring · 1 observation so far");
  assert.match(momentumLabel({ momentum_state: "rising", momentum: 2.34, velocity_per_hour: 150, snapshot_count: 3 }), /^Rising 2\.3× usual pace · 150\/h$/);
  assert.match(momentumLabel({ momentum_state: "rising", momentum: null, velocity_per_hour: 12, snapshot_count: 3 }), /accelerating/);
});

test("relative time treats naive server timestamps as UTC", () => {
  const now = Date.parse("2026-11-24T12:00:00Z");
  assert.equal(relativeTime("2026-11-24T10:00:00", now), "2h ago");
  assert.equal(relativeTime(null, now), "—");
});

test("broadcast wording", () => {
  assert.equal(broadcastText("unknown", null), "Air status unknown");
  assert.equal(broadcastText("not_aired", null), "Not aired");
  assert.match(broadcastText("aired", "2025-03-01T00:00:00"), /^Aired /);
});

test("match count label never reveals episodes, only the count", () => {
  assert.equal(matchCountLabel(3, true), "3 matching episodes");
  assert.equal(matchCountLabel(1, true), "1 matching episode");
  assert.equal(matchCountLabel(0, true), "No matching episodes");
  assert.equal(matchCountLabel(0, false), "Matching pending");
});
