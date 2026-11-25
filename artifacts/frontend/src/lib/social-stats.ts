/** Formatting and roll-ups for Socials channel stats. Unknown values stay unknown ("—"), never 0. */

export type StatsLike = {
  posts_30d: number;
  views_30d?: number | null;
  likes_30d?: number | null;
  comments_30d?: number | null;
  followers_change_7d?: number | null;
};

export function compactNumber(v: number | null | undefined): string {
  if (v == null) return "—";
  return new Intl.NumberFormat("en", { notation: "compact", maximumFractionDigits: 1 }).format(v);
}

export function signedCompact(v: number | null | undefined): string {
  if (v == null) return "—";
  if (v === 0) return "±0";
  return `${v > 0 ? "+" : "−"}${compactNumber(Math.abs(v))}`;
}

export function percent(rate: number | null | undefined): string {
  if (rate == null) return "—";
  const pct = rate * 100;
  return `${pct >= 10 ? pct.toFixed(0) : pct.toFixed(pct >= 1 ? 1 : 2)}%`;
}

export function perWeek(v: number | null | undefined): string {
  if (v == null) return "—";
  return v >= 10 ? v.toFixed(0) : v.toFixed(1).replace(/\.0$/, "");
}

/** Sum known values; null when no channel reported the metric. */
function sumKnown(values: (number | null | undefined)[]): number | null {
  const known = values.filter((v): v is number => v != null);
  return known.length ? known.reduce((a, b) => a + b, 0) : null;
}

export function rollup(stats: StatsLike[]) {
  const views = sumKnown(stats.map((s) => s.views_30d));
  const withViews = stats.filter((s) => s.views_30d);
  const engagement = withViews.length
    ? withViews.reduce((a, s) => a + (s.likes_30d ?? 0) + (s.comments_30d ?? 0), 0) /
      withViews.reduce((a, s) => a + (s.views_30d ?? 0), 0)
    : null;
  return {
    posts30d: stats.reduce((a, s) => a + s.posts_30d, 0),
    views30d: views,
    followersChange7d: sumKnown(stats.map((s) => s.followers_change_7d)),
    engagementRate: engagement,
  };
}
