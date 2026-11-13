// Pure helpers for the dubbing passage review panel (unit-tested).

export interface PassageLike {
  key: string;
  state: string;
  text: string;
  start: number;
  end: number;
  min_start: number;
  max_end: number;
  revision: number;
  preview_url?: string | null;
}

export interface PassageDraft {
  text: string;
  start: string;
  end: string;
  /** Server revision the draft was started from. */
  baseRevision: number;
}

export const MAX_TEXT = 600;

export function isApproved(p: Pick<PassageLike, "state">): boolean {
  return p.state === "approved";
}

export function isPreviewBusy(p: Pick<PassageLike, "state">): boolean {
  const s = p.state.toLowerCase();
  return s.includes("pending") || s.includes("running") || s === "previewing";
}

/** A preview is approvable only when it is ready, has audio and belongs to the current revision. */
export function hasReadyPreview(p: Pick<PassageLike, "state" | "preview_url">): boolean {
  const s = p.state.toLowerCase();
  return Boolean(p.preview_url) && (s === "preview_ready" || s === "ready" || s === "previewed");
}

export function isDraftDirty(p: PassageLike, d: PassageDraft | undefined): boolean {
  if (!d) return false;
  return d.text !== p.text || Number(d.start) !== p.start || Number(d.end) !== p.end;
}

/** Server persisted a newer revision while the user had unsaved edits. */
export function isDraftStale(p: PassageLike, d: PassageDraft | undefined): boolean {
  return Boolean(d) && d!.baseRevision !== p.revision;
}

export function validateDraft(p: PassageLike, d: PassageDraft): string | null {
  const text = d.text.trim();
  if (!text) return "Text cannot be empty.";
  if (text.length > MAX_TEXT) return `Text is limited to ${MAX_TEXT} characters.`;
  const start = Number(d.start);
  const end = Number(d.end);
  if (d.start.trim() === "" || !Number.isFinite(start)) return "Start must be a number.";
  if (d.end.trim() === "" || !Number.isFinite(end)) return "End must be a number.";
  if (start < p.min_start) return `Start cannot be earlier than ${p.min_start.toFixed(2)}s.`;
  if (end > p.max_end) return `End cannot be later than ${p.max_end.toFixed(2)}s.`;
  if (end <= start) return "End must be after start.";
  return null;
}

export function needsPolling(
  review: { status: string; passages: Pick<PassageLike, "state">[] } | undefined,
  resumed: boolean,
): boolean {
  if (!review) return false;
  if (review.passages.some(isPreviewBusy)) return true;
  const s = review.status.toLowerCase();
  if (s === "needs_review") return false;
  return resumed || s === "pending" || s === "running" || s === "resumed" || s === "resuming";
}

export function canResumeReview(
  review: { can_resume: boolean; job_id: string | null; passages: Pick<PassageLike, "state">[] },
  anyDirty: boolean,
): boolean {
  return Boolean(review.job_id) && review.can_resume && !anyDirty && review.passages.every(isApproved);
}

/** Resolve API-relative media URLs against the app base path (like the router base). */
export function resolveMediaUrl(url: string, baseUrl: string): string {
  if (!url.startsWith("/") || url.startsWith("//")) return url;
  const base = baseUrl.replace(/\/$/, "");
  if (!base || url === base || url.startsWith(`${base}/`)) return url;
  return `${base}${url}`;
}

export function errorMessage(err: unknown, fallback: string): string {
  const e = err as { status?: number; data?: { detail?: unknown; error?: unknown } | null; message?: string } | null;
  const detail = e?.data?.detail ?? e?.data?.error;
  if (typeof detail === "string" && detail) return detail;
  if (e?.message) return e.message;
  return fallback;
}

export function isConflict(err: unknown): boolean {
  return (err as { status?: number } | null)?.status === 409;
}
