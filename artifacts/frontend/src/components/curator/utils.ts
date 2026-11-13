export type Tab = "overview" | "review" | "folders" | "advanced";

export function errText(e: unknown): string {
  if (e && typeof e === "object") {
    const d = (e as { data?: { detail?: unknown } }).data?.detail;
    if (typeof d === "string") return d;
    if (e instanceof Error) return e.message;
  }
  return "Request failed";
}
export function when(v?: string | null): string { return v ? new Date(v).toLocaleString() : "never"; }
export function ago(v?: string | null, now = Date.now()): string {
  if (!v) return "never";
  const s = Math.max(0, Math.round((now - new Date(v).getTime()) / 1000));
  if (s < 60) return `${s}s ago`;
  if (s < 3600) return `${Math.round(s / 60)}m ago`;
  if (s < 86400) return `${Math.round(s / 3600)}h ago`;
  return `${Math.round(s / 86400)}d ago`;
}
export const sum = (r: Record<string, number>) => Object.values(r).reduce((a, b) => a + b, 0);
export const BAD = /fail|error|quarant|cancel/i;
export const GOOD = /ready|complete|done|success|linked/i;
export const ACTIVE = /run|process|queue|pending|admit|inflight/i;
export function tone(k: string) {
  if (BAD.test(k)) return "bg-destructive";
  if (GOOD.test(k)) return "bg-chart-2";
  if (ACTIVE.test(k)) return "bg-primary";
  return "bg-muted-foreground/50";
}

