/** Display helpers for Instagram trend opportunities. */

export const STATUS_TABS = [
  { value: "active", label: "Open" },
  { value: "saved", label: "Saved" },
  { value: "sent", label: "Sent to Studio" },
  { value: "dismissed", label: "Dismissed" },
] as const;

type MomentumLike = {
  momentum_state: string;
  momentum?: number | null;
  velocity_per_hour?: number | null;
  snapshot_count: number;
};

/** Momentum wording never implies "trending" without measured growth. */
export function momentumLabel(o: MomentumLike): string {
  const pace = o.velocity_per_hour != null ? `${compact(Math.round(o.velocity_per_hour))} views/h` : null;
  switch (o.momentum_state) {
    case "rising":
      return o.momentum != null ? `Rising ${o.momentum.toFixed(1)}× usual pace${pace ? ` · ${pace}` : ""}` : `Rising, accelerating${pace ? ` · ${pace}` : ""}`;
    case "cooling":
      return `Cooling${pace ? ` · ${pace}` : ""}`;
    case "older":
      return "Older than 7 days · momentum not tracked";
    case "steady":
      return `Steady${pace ? ` · ${pace}` : ""}`;
    default:
      return o.snapshot_count <= 1 ? "Measuring · 1 observation so far" : "Measuring · needs a longer interval";
  }
}

export const TIME_FILTERS = [
  { value: "24h", label: "Past 24 hours", hours: 24 },
  { value: "7d", label: "Past 7 days", hours: 24 * 7 },
  { value: "30d", label: "Past month", hours: 24 * 30 },
  { value: "90d", label: "Past 3 months", hours: 24 * 90 },
  { value: "all", label: "All time", hours: null },
] as const;
export type TimeFilter = (typeof TIME_FILTERS)[number]["value"];

/** Keeps videos posted within the window; undated posts only appear in "All time". */
export function withinWindow<T extends { posted_at?: string | null }>(items: T[], filter: TimeFilter, now: number = Date.now()): T[] {
  const hours = TIME_FILTERS.find((f) => f.value === filter)?.hours ?? null;
  if (hours == null) return items;
  const since = now - hours * 3_600_000;
  return items.filter((o) => !!o.posted_at && new Date(o.posted_at).getTime() >= since);
}

type TrendLike = {
  momentum_state?: string;
  velocity_per_hour?: number | null;
  views?: number | null;
  posted_at?: string | null;
};

/** Current views per hour: the measured recent pace when snapshots exist,
 *  otherwise the average since posting. Unknown views rank last. */
export function trendScore(o: TrendLike, now: number = Date.now()): number {
  if (o.velocity_per_hour != null && o.momentum_state && o.momentum_state !== "measuring" && o.momentum_state !== "older") {
    return o.velocity_per_hour;
  }
  if (o.views == null || !o.posted_at) return -1;
  const hours = Math.max(1, (now - new Date(o.posted_at).getTime()) / 3_600_000);
  return o.views / hours;
}

/** Highest trending first; ties by total views. */
export function sortByTrending<T extends TrendLike>(items: T[], now: number = Date.now()): T[] {
  return [...items].sort((a, b) => trendScore(b, now) - trendScore(a, now) || (b.views ?? 0) - (a.views ?? 0));
}

/** Short momentum wording for grid tiles; the dialog keeps the full sentence. */
export function momentumShortLabel(o: MomentumLike): string {
  const pace = o.velocity_per_hour != null ? `${compact(Math.round(o.velocity_per_hour))}/h` : null;
  switch (o.momentum_state) {
    case "rising":
      return `Rising${o.momentum != null ? ` ${o.momentum.toFixed(1)}×` : ""}${pace ? ` · ${pace}` : ""}`;
    case "cooling":
      return `Cooling${pace ? ` · ${pace}` : ""}`;
    case "steady":
      return `Steady${pace ? ` · ${pace}` : ""}`;
    case "older":
      return "Older than 7 days";
    default:
      return "Measuring";
  }
}

export function compact(v: number | null | undefined): string {
  if (v == null) return "—";
  return new Intl.NumberFormat("en", { notation: "compact", maximumFractionDigits: 1 }).format(v);
}

export function relativeTime(iso: string | null | undefined, now: number = Date.now()): string {
  if (!iso) return "—";
  const t = new Date(iso.endsWith("Z") || /[+-]\d\d:?\d\d$/.test(iso) ? iso : `${iso}Z`).getTime();
  if (Number.isNaN(t)) return "—";
  const mins = Math.round((now - t) / 60000);
  if (mins < 1) return "just now";
  if (mins < 60) return `${mins}m ago`;
  const hours = Math.round(mins / 60);
  if (hours < 48) return `${hours}h ago`;
  return `${Math.round(hours / 24)}d ago`;
}

export function broadcastText(status: string, airDate: string | null | undefined): string {
  const date = airDate ? new Date(airDate).toLocaleDateString("en", { year: "numeric", month: "short", day: "numeric" }) : null;
  if (status === "aired") return date ? `Aired ${date}` : "Aired";
  if (status === "scheduled") return date ? `Airs ${date}` : "Scheduled";
  if (status === "not_aired") return "Not aired";
  return date ? `Air date ${date}` : "Air status unknown";
}

/** Count-only summary shown on a post tile; episodes stay hidden until opened. */
export function matchCountLabel(count: number, matched: boolean): string {
  if (!matched) return "Matching pending";
  if (count === 0) return "No matching episodes";
  return `${count} matching episode${count === 1 ? "" : "s"}`;
}

/** Why a tracked account's post has no episode matches. */
export function unmatchedReasonLabel(reason: string): string {
  if (reason === "pending") return "Scoring pending";
  if (reason === "no_caption") return "No caption";
  return "Off-topic";
}

export function unmatchedReasonDetail(reason: string, relevance?: number | null): string {
  if (reason === "pending")
    return "Not matched yet: this post will be scored for relevance on an upcoming run, then matched if it fits.";
  if (reason === "no_caption")
    return "Not matched: the post has no caption, so there is nothing to judge or match against the library.";
  return `Not matched: judged off-topic for Christian values and entertainment${relevance != null ? ` (fit ${Math.round(relevance)}/100)` : ""}.`;
}
