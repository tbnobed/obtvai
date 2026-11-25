import assert from "node:assert/strict";
import { test } from "node:test";
import { percent, rollup, signedCompact, perWeek } from "./social-stats.ts";

test("formatting keeps unknown values distinct from zero", () => {
  assert.equal(percent(null), "—");
  assert.equal(percent(0.0456), "4.6%");
  assert.equal(percent(0.004), "0.40%");
  assert.equal(signedCompact(1500), "+1.5K");
  assert.equal(signedCompact(-200), "−200");
  assert.equal(signedCompact(0), "±0");
  assert.equal(perWeek(3), "3");
  assert.equal(perWeek(2.33), "2.3");
});

test("rollup sums known values and weights engagement by views", () => {
  const r = rollup([
    { posts_30d: 4, views_30d: 1000, likes_30d: 90, comments_30d: 10, followers_change_7d: 50 },
    { posts_30d: 2, views_30d: 3000, likes_30d: 100, comments_30d: 0, followers_change_7d: null },
    { posts_30d: 1, views_30d: null, likes_30d: 500, comments_30d: 5, followers_change_7d: -10 },
  ]);
  assert.equal(r.posts30d, 7);
  assert.equal(r.views30d, 4000);
  assert.equal(r.followersChange7d, 40);
  assert.equal(r.engagementRate, 200 / 4000);
  assert.equal(rollup([{ posts_30d: 0 }]).views30d, null);
});
