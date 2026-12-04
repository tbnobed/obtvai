import type { ComponentType } from "react";
import { Facebook, Instagram, Share2, Youtube } from "lucide-react";

export type PlatformId = "youtube" | "instagram" | "x" | "facebook" | "tiktok";

export function XBrandIcon({ className }: { className?: string }) {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="currentColor"
      aria-hidden="true"
      className={className}
    >
      <path d="M18.244 2.25h3.308l-7.227 8.26 8.502 11.24H16.17l-5.214-6.817L4.99 21.75H1.68l7.73-8.835L1.254 2.25H8.08l4.713 6.231zm-1.161 17.52h1.833L7.084 4.126H5.117z" />
    </svg>
  );
}

export function TikTokBrandIcon({ className }: { className?: string }) {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="currentColor"
      aria-hidden="true"
      className={className}
    >
      <path d="M19.59 6.69a4.83 4.83 0 0 1-3.77-4.25V2h-3.45v13.67a2.89 2.89 0 0 1-2.88 2.5 2.89 2.89 0 0 1-2.89-2.89 2.89 2.89 0 0 1 2.89-2.89c.28 0 .54.04.79.1V9.01a6.33 6.33 0 0 0-.79-.05 6.34 6.34 0 0 0-6.34 6.34 6.34 6.34 0 0 0 6.34 6.34 6.34 6.34 0 0 0 6.33-6.34V8.69a8.18 8.18 0 0 0 4.78 1.52V6.76a4.85 4.85 0 0 1-1.01-.07z" />
    </svg>
  );
}

export interface PlatformInfo {
  id: PlatformId;
  label: string;
  Icon: ComponentType<{ className?: string }>;
  colorClass: string;
}

export const PLATFORM_INFO: Record<string, PlatformInfo> = {
  youtube: { id: "youtube", label: "YouTube", Icon: Youtube, colorClass: "text-platform-youtube" },
  instagram: { id: "instagram", label: "Instagram", Icon: Instagram, colorClass: "text-platform-instagram" },
  x: { id: "x", label: "X", Icon: XBrandIcon, colorClass: "text-foreground" },
  facebook: { id: "facebook", label: "Facebook", Icon: Facebook, colorClass: "text-platform-facebook" },
  tiktok: { id: "tiktok", label: "TikTok", Icon: TikTokBrandIcon, colorClass: "text-foreground" },
};

export function getPlatformInfo(platform: string): PlatformInfo {
  const key = platform.toLowerCase();
  return (
    PLATFORM_INFO[key] ?? {
      id: "youtube",
      label: platform,
      Icon: Share2,
      colorClass: "text-foreground",
    }
  );
}

export function PlatformIcon({
  platform,
  className = "h-4 w-4",
  showTitle = true,
}: {
  platform: string;
  className?: string;
  showTitle?: boolean;
}) {
  const info = getPlatformInfo(platform);
  const Icon = info.Icon;
  return (
    <span
      className="inline-flex items-center justify-center shrink-0"
      title={showTitle ? info.label : undefined}
      aria-label={showTitle ? info.label : undefined}
    >
      <Icon className={`${className} ${info.colorClass}`} />
    </span>
  );
}

export type BeatKind = "setup" | "development" | "climax" | "resolution";

export function normalizeBeatKind(raw: string | null | undefined): BeatKind {
  const v = (raw ?? "").toLowerCase().trim();
  if (v === "setup" || v === "hook" || v === "intro" || v === "opening") return "setup";
  if (v === "climax" || v === "peak") return "climax";
  if (v === "resolution" || v === "outro" || v === "conclusion" || v === "closing") return "resolution";
  return "development";
}

export const BEAT_KIND_LABEL: Record<BeatKind, string> = {
  setup: "Setup",
  development: "Development",
  climax: "Climax",
  resolution: "Resolution",
};

export const BEAT_SEGMENT_CLASS: Record<BeatKind, string> = {
  setup: "bg-beat-setup",
  development: "bg-beat-development",
  climax: "bg-beat-climax",
  resolution: "bg-beat-resolution",
};

export const BEAT_PILL_CLASS: Record<BeatKind, string> = {
  setup: "bg-beat-setup-tint text-beat-setup-fg",
  development: "bg-beat-development-tint text-beat-development-fg",
  climax: "bg-beat-climax-tint text-beat-climax-fg",
  resolution: "bg-beat-resolution-tint text-beat-resolution-fg",
};

/** Same >= 75 green / < 75 amber threshold used across both Creative Hook and Social Plan Fit. */
export function isHighScore(score: number): boolean {
  return score >= 75;
}

export function scoreTextClass(score: number): string {
  return isHighScore(score) ? "text-score-high-fg" : "text-score-mid-fg";
}

export function scoreBarClass(score: number): string {
  return isHighScore(score) ? "bg-score-high" : "bg-score-mid";
}

export function scorePillClass(score: number): string {
  return isHighScore(score)
    ? "bg-score-high-tint text-score-high-fg"
    : "bg-score-mid-tint text-score-mid-fg";
}

/** Consistent m:ss or h:mm:ss timecode formatter. */
export function formatTc(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds || 0));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const sec = s % 60;
  if (h > 0) {
    return `${h}:${String(m).padStart(2, "0")}:${String(sec).padStart(2, "0")}`;
  }
  return `${m}:${String(sec).padStart(2, "0")}`;
}

/** Consistent m:ss–m:ss range with en dash. */
export function formatTcRange(start: number, end: number): string {
  return `${formatTc(start)}\u2013${formatTc(end)}`;
}

/** Parse first timecode like 1:23 or 01:02:03 from a string, returning seconds or null. */
export function extractFirstTimecode(text: string | null | undefined): number | null {
  if (!text) return null;
  const m = text.match(/\b(\d{1,2}):(\d{2})(?::(\d{2}))?\b/);
  if (!m) return null;
  if (m[3] != null) return Number(m[1]) * 3600 + Number(m[2]) * 60 + Number(m[3]);
  return Number(m[1]) * 60 + Number(m[2]);
}

/** Extract leading/first timecode range string like "2:03–2:15" from note text if present. */
export function extractTimecodeSpan(text: string | null | undefined): { start: number; end: number | null; raw: string } | null {
  if (!text) return null;
  const m = text.match(/\b(\d{1,2}:\d{2}(?::\d{2})?)(?:\s*[\u2013-]\s*(\d{1,2}:\d{2}(?::\d{2})?))?\b/);
  if (!m) return null;
  const parse = (tc: string) => {
    const parts = tc.split(":").map(Number);
    return parts.length === 3 ? parts[0] * 3600 + parts[1] * 60 + parts[2] : parts[0] * 60 + parts[1];
  };
  return {
    start: parse(m[1]),
    end: m[2] ? parse(m[2]) : null,
    raw: m[0],
  };
}
