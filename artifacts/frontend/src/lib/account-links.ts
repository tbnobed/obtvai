export const USERNAME_RE = /^[A-Za-z0-9._-]{3,64}$/;
export const PASSWORD_MIN = 12;
export const PASSWORD_MAX_BYTES = 72;

export function utf8Bytes(s: string): number {
  return new TextEncoder().encode(s).length;
}

export function usernameError(u: string): string | null {
  if (!u) return "Choose a username";
  if (!USERNAME_RE.test(u)) return "3–64 characters: letters, numbers, dot, underscore or hyphen";
  return null;
}

export function passwordError(p: string, confirm: string): string | null {
  // Code points, matching Python len(); not UTF-16 units.
  if ([...p].length < PASSWORD_MIN) return `Use at least ${PASSWORD_MIN} characters`;
  if (utf8Bytes(p) > PASSWORD_MAX_BYTES) return `Too long — maximum ${PASSWORD_MAX_BYTES} bytes`;
  if (p !== confirm) return "Passwords don't match";
  return null;
}

export function isValidEmail(e: string): boolean {
  return /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(e.trim());
}

/** Reads `token` from a `#token=...` fragment. */
export function tokenFromHash(hash: string): string | null {
  const h = hash.startsWith("#") ? hash.slice(1) : hash;
  const t = new URLSearchParams(h).get("token");
  return t && t.trim() ? t.trim() : null;
}

/** URL without its fragment, for history.replaceState. */
export function stripHash(href: string): string {
  const i = href.indexOf("#");
  return i === -1 ? href : href.slice(0, i);
}

export function apiError(err: unknown, fallback = "Something went wrong — try again"): string {
  const e = err as { status?: number; data?: { detail?: unknown } } | null;
  const d = e?.data?.detail;
  if (typeof d === "string" && d) return d;
  if (e?.status === 410) return "This link has expired or was already used. Ask for a new one.";
  if (e?.status === 503) return "Email delivery isn't configured — no message was sent.";
  return fallback;
}

export function invitationActions(status: string) {
  const open = status === "pending" || status === "active";
  return { canResend: open || status === "failed" || status === "expired" /* never used/revoked */, canRevoke: open || status === "failed" || status === "expired" };
}

