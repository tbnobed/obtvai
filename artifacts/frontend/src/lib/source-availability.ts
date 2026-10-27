/** Stage-one missing-source helpers. Analysis readiness (asset.status) is
 * independent of whether the original file can currently be read. */
export type SourceStatus = "available" | "temporarily_unreachable" | "missing" | "unknown";
export interface SourceAvailabilityInfo {
  media_id: string;
  status: SourceStatus;
  checked_at: string | null;
  last_available_at: string | null;
  reason: string | null;
}
export interface UnavailableSourceAsset { media_id: string; filename: string; status: string; reason?: string | null }
export interface SourcesUnavailable { code: "sources_unavailable"; message: string; assets: UnavailableSourceAsset[] }

export const SOURCE_EVENT = "archive-source-error";
export const AVAILABILITY_STALE_MS = 30_000;

export function isSourceProblem(status?: string | null): status is "temporarily_unreachable" | "missing" {
  return status === "missing" || status === "temporarily_unreachable";
}

export function sourceStatusLabel(status?: string | null): string {
  if (status === "missing") return "Source missing";
  if (status === "temporarily_unreachable") return "Source unreachable";
  if (status === "available") return "Source available";
  return "Source unchecked";
}

/** Parse a playback 404 body. Only an explicit source-availability detail
 * counts; FastAPI's plain {"detail":"Not Found"} means a legacy backend
 * without /playback, which keeps the native-stream fallback. */
export function parsePlaybackSourceError(body: unknown): { status: SourceStatus; message: string } | null {
  if (!body || typeof body !== "object") return null;
  const detail = (body as { detail?: unknown }).detail;
  if (detail == null || detail === "Not Found") return null;
  if (typeof detail === "object") {
    const d = detail as { code?: string; status?: string; message?: string; reason?: string };
    const status: SourceStatus = d.status === "temporarily_unreachable" || d.code === "source_unreachable"
      ? "temporarily_unreachable" : "missing";
    if (!d.code && !d.status) return null;
    return { status, message: d.message || d.reason || sourceStatusLabel(status) };
  }
  // Backend texts: "Archive source unavailable", "Archive mount unavailable or unreadable".
  if (typeof detail === "string" && /source|original|unreachable|missing|mount|unreadable/i.test(detail)) {
    return { status: /unreachable|temporar|mount|unreadable/i.test(detail) ? "temporarily_unreachable" : "missing", message: detail };
  }
  return null;
}

/** Extract an HTTP 409 sources_unavailable payload from an ApiError (or its body). */
export function parseSourcesUnavailable(err: unknown): SourcesUnavailable | null {
  const e = err as { status?: number; data?: unknown } | null;
  const body = e && typeof e === "object" && "data" in e ? e.data : err;
  const detail = body && typeof body === "object" ? (body as { detail?: unknown }).detail ?? body : null;
  if (!detail || typeof detail !== "object") return null;
  const d = detail as Partial<SourcesUnavailable>;
  if (d.code !== "sources_unavailable" || !Array.isArray(d.assets)) return null;
  return { code: d.code, message: d.message || "Some source files are unavailable.", assets: d.assets };
}

export function describeSourcesUnavailable(info: SourcesUnavailable): string {
  const names = info.assets.map((a) => `${a.filename || a.media_id} (${sourceStatusLabel(a.status).toLowerCase()})`);
  return `${info.message} ${names.join(", ")}`.trim();
}

/** Stable, sorted, de-duplicated id list → one batched cached lookup. */
export function availabilityIdsParam(ids: readonly (string | null | undefined)[]): string {
  return [...new Set(ids.filter((x): x is string => !!x))].sort().join(",");
}

export function emitSourceError(mediaId: string) {
  if (typeof window === "undefined") return;
  // Use the window's own constructor (realm-safe); notification is best-effort.
  try {
    const Ctor = (window as unknown as { CustomEvent: typeof CustomEvent }).CustomEvent;
    window.dispatchEvent(new Ctor(SOURCE_EVENT, { detail: { mediaId } }));
  } catch { /* ignore */ }
}
