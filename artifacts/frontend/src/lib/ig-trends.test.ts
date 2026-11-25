import assert from "node:assert/strict";
import { test } from "node:test";
import { momentumShortLabel, withinWindow, sortByTrending, trendScore, momentumLabel, relativeTime, broadcastText, matchCountLabel, unmatchedReasonLabel, unmatchedReasonDetail } from "./ig-trends.ts";

test("momentum wording requires measurement", () => {
  assert.equal(momentumLabel({ momentum_state: "measuring", snapshot_count: 1 }), "Measuring · 1 observation so far");
  assert.match(momentumLabel({ momentum_state: "rising", momentum: 2.34, velocity_per_hour: 150, snapshot_count: 3 }), /^Rising 2\.3× usual pace · 150 views\/h$/);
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

test("unmatched posts explain why they have no episodes", () => {
  assert.equal(unmatchedReasonLabel("no_caption"), "No caption");
  assert.equal(unmatchedReasonLabel("pending"), "Scoring pending");
  assert.equal(unmatchedReasonLabel("off_topic"), "Off-topic");
  assert.match(unmatchedReasonDetail("off_topic", 42.4), /fit 42\/100/);
});

test("older posts never claim to be measuring", () => {
  assert.equal(momentumLabel({ momentum_state: "older", snapshot_count: 0 }), "Older than 7 days · momentum not tracked");
});

test("trending sort uses measured pace, else views per hour since posting", () => {
  const now = Date.parse("2026-11-24T12:00:00Z");
  const ago = (h: number) => new Date(now - h * 3_600_000).toISOString();
  const big_old = { id: "a", momentum_state: "older", views: 5_000_000, posted_at: ago(500) }; // 10K/h
  const fresh = { id: "b", momentum_state: "measuring", views: 400_000, posted_at: ago(10) }; // 40K/h
  const rising = { id: "c", momentum_state: "rising", velocity_per_hour: 60_000, views: 300_000, posted_at: ago(100) };
  const unknown = { id: "d", momentum_state: "measuring", views: null, posted_at: ago(1) };
  assert.deepEqual(sortByTrending([unknown, big_old, fresh, rising], now).map((x) => x.id), ["c", "b", "a", "d"]);
  assert.equal(trendScore(fresh, now), 40_000);
});

test("time filter keeps posts inside the window; undated only in all time", () => {
  const now = Date.parse("2026-11-24T12:00:00Z");
  const ago = (h: number) => new Date(now - h * 3_600_000).toISOString();
  const items = [{ id: "a", posted_at: ago(5) }, { id: "b", posted_at: ago(30) }, { id: "c", posted_at: ago(24 * 20) }, { id: "d", posted_at: null }];
  assert.deepEqual(withinWindow(items, "24h", now).map((x) => x.id), ["a"]);
  assert.deepEqual(withinWindow(items, "7d", now).map((x) => x.id), ["a", "b"]);
  assert.deepEqual(withinWindow(items, "30d", now).map((x) => x.id), ["a", "b", "c"]);
  assert.equal(withinWindow(items, "all", now).length, 4);
});

test("tile momentum label stays short", () => {
  assert.equal(momentumShortLabel({ momentum_state: "rising", momentum: 2.54, velocity_per_hour: 35_600, snapshot_count: 3 }), "Rising 2.5× · 35.6K/h");
  assert.equal(momentumShortLabel({ momentum_state: "measuring", snapshot_count: 1 }), "Measuring");
});
