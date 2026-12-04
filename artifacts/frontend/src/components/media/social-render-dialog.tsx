import { useEffect, useMemo, useState } from "react";
import { Loader2, Scissors, CopyCheck, Minus, Plus, Check } from "lucide-react";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Badge } from "@/components/ui/badge";
import { Checkbox } from "@/components/ui/checkbox";
import { Switch } from "@/components/ui/switch";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import type { SocialCutItemInput, TranscriptSegment } from "@workspace/api-client-react";
import type { SocialClip } from "./social-clips-section";

export type AspectOption = "9:16" | "4:5" | "1:1" | "16:9";
export type FramingOption = "follow_speaker" | "fit_blur" | "center_crop";
export type CaptionStyleOption = "bold_outline" | "boxed" | "clean";
export type CaptionPositionOption = "lower" | "middle" | "upper";

export interface RenderDialogEntry {
  key: string;
  clipId: string;
  platform: "youtube" | "instagram" | "x" | "facebook" | "tiktok" | null;
  enabled: boolean;
  title: string;
  baseStart: number;
  baseEnd: number;
  startNudge: number;
  endNudge: number;
  aspect: AspectOption;
  framing: FramingOption;
  burnCaptions: boolean;
  captionStyle: CaptionStyleOption;
  captionPosition: CaptionPositionOption;
}

const PREFS_KEY = "obtv_social_render_prefs_v1";

interface SavedPrefs {
  framing?: FramingOption;
  aspectByPlatform?: Record<string, AspectOption>;
  burnCaptions?: boolean;
  captionStyle?: CaptionStyleOption;
  captionPosition?: CaptionPositionOption;
  selectedPlatforms?: string[];
}

const PLATFORM_DEFAULT_ASPECT: Record<string, AspectOption> = {
  tiktok: "9:16",
  instagram: "9:16",
  facebook: "4:5",
  x: "1:1",
  youtube: "16:9",
};

const PLATFORM_LABELS: Record<string, string> = {
  youtube: "YouTube",
  instagram: "Instagram",
  x: "X",
  facebook: "Facebook",
  tiktok: "TikTok",
};

function loadPrefs(): SavedPrefs {
  try {
    const raw = localStorage.getItem(PREFS_KEY);
    if (!raw) return {};
    const parsed = JSON.parse(raw);
    return typeof parsed === "object" && parsed ? parsed : {};
  } catch {
    return {};
  }
}

function savePrefs(entries: RenderDialogEntry[], savePlatforms: boolean) {
  const enabled = entries.filter((e) => e.enabled);
  if (!enabled.length) return;
  const prev = loadPrefs();
  const aspectByPlatform = { ...(prev.aspectByPlatform ?? {}) };
  for (const e of enabled) {
    if (e.platform) aspectByPlatform[e.platform] = e.aspect;
  }
  const first = enabled[0];
  const next: SavedPrefs = {
    framing: first.framing,
    aspectByPlatform,
    burnCaptions: first.burnCaptions,
    captionStyle: first.captionStyle,
    captionPosition: first.captionPosition,
    selectedPlatforms: savePlatforms
      ? Array.from(new Set(enabled.map((e) => e.platform).filter((p): p is NonNullable<typeof p> => Boolean(p))))
      : prev.selectedPlatforms,
  };
  try {
    localStorage.setItem(PREFS_KEY, JSON.stringify(next));
  } catch {
    // ignore storage quota errors
  }
}

function fmtTime(sec: number): string {
  const s = Math.max(0, Math.floor(sec));
  const m = Math.floor(s / 60);
  const r = s % 60;
  return `${m}:${String(r).padStart(2, "0")}`;
}

function clamp(v: number, lo: number, hi: number): number {
  return Math.max(lo, Math.min(hi, v));
}

function wrapTwoLines(text: string, maxCharsPerLine: number): string {
  const words = text.trim().split(/\s+/).filter(Boolean);
  if (!words.length) return "Sample caption line";
  const taken: string[] = [];
  for (const w of words) {
    if ([...taken, w].join(" ").length > maxCharsPerLine * 2) break;
    taken.push(w);
  }
  const full = taken.join(" ") || words[0];
  if (full.length <= maxCharsPerLine) return full;
  let best = 1;
  let bestDiff = 1e9;
  for (let i = 1; i < taken.length; i++) {
    const l1 = taken.slice(0, i).join(" ");
    const l2 = taken.slice(i).join(" ");
    if (l1.length <= maxCharsPerLine && l2.length <= maxCharsPerLine) {
      const diff = Math.abs(l1.length - l2.length);
      if (diff < bestDiff) {
        bestDiff = diff;
        best = i;
      }
    }
  }
  return taken.slice(0, best).join(" ") + "\n" + taken.slice(best).join(" ");
}

function ClipFramePreview({
  mediaId,
  entry,
  sampleTime,
  sampleCaption,
}: {
  mediaId: string;
  entry: RenderDialogEntry;
  sampleTime: number;
  sampleCaption: string;
}) {
  const frameUrl = `/api/media/${mediaId}/frame?t=${sampleTime.toFixed(1)}`;
  const aspectCss =
    entry.aspect === "9:16"
      ? "aspect-[9/16] w-[140px]"
      : entry.aspect === "4:5"
        ? "aspect-[4/5] w-[160px]"
        : entry.aspect === "1:1"
          ? "aspect-square w-[176px]"
          : "aspect-video w-[240px]";

  const isVertical = entry.aspect === "9:16" || entry.aspect === "4:5";
  const maxChars = entry.aspect === "9:16" ? 22 : entry.aspect === "16:9" ? 38 : 28;
  const captionText = wrapTwoLines(sampleCaption, maxChars);

  // Safe area positioning inside preview container
  const posStyle =
    entry.captionPosition === "upper"
      ? isVertical
        ? "top-[13%]"
        : "top-[9%]"
      : entry.captionPosition === "middle"
        ? "top-1/2 -translate-y-1/2"
        : entry.platform === "tiktok" && isVertical
          ? "bottom-[22%]"
          : isVertical
            ? "bottom-[19%]"
            : "bottom-[10%]";

  const rightPad =
    (entry.platform === "tiktok" || entry.platform === "instagram") && isVertical
      ? "pl-2 pr-5"
      : "px-2.5";

  const captionClasses =
    entry.captionStyle === "boxed"
      ? "bg-black/75 text-white font-bold px-1.5 py-0.5 rounded-[3px]"
      : entry.captionStyle === "clean"
        ? "text-white font-medium [text-shadow:0_1px_2px_rgba(0,0,0,0.9)]"
        : "text-white font-extrabold [text-shadow:0_1px_3px_#000,0_0_2px_#000,1px_1px_0_#000,-1px_-1px_0_#000]";

  return (
    <div className="flex flex-col items-center gap-1 shrink-0">
      <div
        className={`relative overflow-hidden rounded-md border border-border bg-black select-none ${aspectCss}`}
      >
        {entry.framing === "fit_blur" ? (
          <>
            <img
              src={frameUrl}
              alt=""
              className="absolute inset-0 w-full h-full object-cover scale-110 blur-md opacity-70"
            />
            <img
              src={frameUrl}
              alt={entry.title}
              className="relative w-full h-full object-contain"
            />
          </>
        ) : (
          <img
            src={frameUrl}
            alt={entry.title}
            className="w-full h-full object-cover object-center"
          />
        )}

        {entry.framing === "follow_speaker" && entry.aspect !== "16:9" && (
          <div
            className="pointer-events-none absolute inset-x-0 top-[32%] border-t border-dashed border-sky-400/60"
            title="Upper-third face headroom target"
          />
        )}

        {entry.burnCaptions && (
          <div className={`pointer-events-none absolute inset-x-0 ${posStyle} ${rightPad} flex justify-center`}>
            <div
              className={`text-center whitespace-pre-line leading-tight ${
                entry.aspect === "16:9" ? "text-[10px]" : "text-[9px]"
              } ${captionClasses}`}
            >
              {captionText}
            </div>
          </div>
        )}

        <div className="absolute top-1 left-1 rounded bg-black/70 px-1 py-0.5 text-[9px] font-mono text-white/90">
          {entry.aspect}
        </div>
      </div>
      <span className="text-[10px] text-muted-foreground">
        {entry.framing === "follow_speaker" && entry.aspect !== "16:9"
          ? "Follow speaker (GPU)"
          : entry.framing === "fit_blur"
            ? "Fit + blur"
            : "Center crop"}
      </span>
    </div>
  );
}

export function buildInitialEntries(
  clips: SocialClip[],
  platformFilter: "youtube" | "instagram" | "x" | "facebook" | "tiktok" | null,
  respectClipPlatforms = false,
): RenderDialogEntry[] {
  const prefs = loadPrefs();
  const out: RenderDialogEntry[] = [];
  const validPlatforms = new Set(["youtube", "instagram", "x", "facebook", "tiktok"]);

  for (const clip of clips) {
    const clipPlatforms = (clip.platforms ?? []).filter((p) => validPlatforms.has(p));
    const targets: Array<"youtube" | "instagram" | "x" | "facebook" | "tiktok"> = platformFilter
      ? [platformFilter]
      : (clipPlatforms.length
          ? (clipPlatforms as Array<"youtube" | "instagram" | "x" | "facebook" | "tiktok">)
          : ["instagram"]);

    for (const p of targets) {
      const rng = clip.platform_ranges?.[p];
      const baseStart = Number(rng?.start_time ?? clip.start_time);
      const baseEnd = Number(rng?.end_time ?? clip.end_time);
      const defaultAspect = PLATFORM_DEFAULT_ASPECT[p] ?? "9:16";
      const aspect = prefs.aspectByPlatform?.[p] ?? defaultAspect;
      const framing: FramingOption =
        prefs.framing ?? (aspect === "16:9" ? "fit_blur" : "follow_speaker");
      const burnCaptions = prefs.burnCaptions ?? (p !== "youtube");
      const captionStyle: CaptionStyleOption = prefs.captionStyle ?? "bold_outline";
      const captionPosition: CaptionPositionOption = prefs.captionPosition ?? "lower";

      out.push({
        key: `${clip.id}::${p}`,
        clipId: clip.id,
        platform: p,
        enabled: true,
        title: clip.title || "Clip",
        baseStart,
        baseEnd,
        startNudge: 0,
        endNudge: 0,
        aspect,
        framing,
        burnCaptions,
        captionStyle,
        captionPosition,
      });
    }
  }
  if (!respectClipPlatforms && !platformFilter && Array.isArray(prefs.selectedPlatforms) && prefs.selectedPlatforms.length > 0) {
    const savedSet = new Set(prefs.selectedPlatforms);
    const anyMatch = out.some((e) => e.platform && savedSet.has(e.platform));
    if (anyMatch) {
      for (const e of out) {
        e.enabled = Boolean(e.platform && savedSet.has(e.platform));
      }
    }
  }
  return out;
}

export function SocialRenderDialog({
  open,
  onOpenChange,
  mediaId,
  assetDuration,
  clips,
  platformFilter,
  respectClipPlatforms = false,
  transcript,
  submitting,
  onConfirm,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  mediaId: string;
  assetDuration: number;
  clips: SocialClip[];
  platformFilter: "youtube" | "instagram" | "x" | "facebook" | "tiktok" | null;
  respectClipPlatforms?: boolean;
  transcript?: TranscriptSegment[];
  submitting: boolean;
  onConfirm: (items: SocialCutItemInput[]) => void;
}) {
  const [entries, setEntries] = useState<RenderDialogEntry[]>([]);

  useEffect(() => {
    if (open) {
      setEntries(buildInitialEntries(clips, platformFilter, respectClipPlatforms));
    }
  }, [open, clips, platformFilter, respectClipPlatforms]);

  const updateEntry = (key: string, patch: Partial<RenderDialogEntry>) => {
    setEntries((prev) => prev.map((e) => (e.key === key ? { ...e, ...patch } : e)));
  };

  const availablePlatforms = useMemo(() => {
    const order = ["youtube", "instagram", "x", "facebook", "tiktok"];
    const present = new Set(entries.map((e) => e.platform).filter((p): p is NonNullable<typeof p> => Boolean(p)));
    return order.filter((p) => present.has(p as any)) as Array<"youtube" | "instagram" | "x" | "facebook" | "tiktok">;
  }, [entries]);

  const activePlatforms = useMemo(() => {
    const s = new Set<string>();
    for (const e of entries) {
      if (e.enabled && e.platform) s.add(e.platform);
    }
    return s;
  }, [entries]);

  const togglePlatform = (p: string) => {
    const turnOn = !activePlatforms.has(p);
    setEntries((prev) => prev.map((e) => (e.platform === p ? { ...e, enabled: turnOn } : e)));
  };

  const setAllPlatforms = (on: boolean) => {
    setEntries((prev) => prev.map((e) => ({ ...e, enabled: on })));
  };

  const enabledEntries = useMemo(() => entries.filter((e) => e.enabled), [entries]);
  const visibleEntries = useMemo(
    () => (availablePlatforms.length > 1 ? entries.filter((e) => !e.platform || activePlatforms.has(e.platform)) : entries),
    [entries, availablePlatforms.length, activePlatforms],
  );

  const applyStyleToAll = (src: RenderDialogEntry) => {
    setEntries((prev) =>
      prev.map((e) =>
        e.enabled
          ? {
              ...e,
              aspect: src.aspect,
              framing: src.framing,
              burnCaptions: src.burnCaptions,
              captionStyle: src.captionStyle,
              captionPosition: src.captionPosition,
            }
          : e
      )
    );
  };

  const captionSamples = useMemo(() => {
    const map: Record<string, string> = {};
    for (const e of entries) {
      const start = Math.max(0, e.baseStart + e.startNudge);
      const end = assetDuration > 0 ? Math.min(assetDuration, e.baseEnd + e.endNudge) : e.baseEnd + e.endNudge;
      const seg = transcript?.find((t) => t.end_time > start && t.start_time < end && t.text?.trim());
      map[e.key] = seg?.text?.trim() || e.title;
    }
    return map;
  }, [entries, transcript, assetDuration]);

  const handleSubmit = () => {
    savePrefs(entries, !platformFilter);
    const items: SocialCutItemInput[] = enabledEntries
      .map((e) => {
        const start = Math.max(0, e.baseStart + e.startNudge);
        const rawEnd = e.baseEnd + e.endNudge;
        const end = assetDuration > 0 ? Math.min(assetDuration, rawEnd) : rawEnd;
        return {
          clip_id: e.clipId,
          platform: e.platform,
          title: e.title.trim() || "Clip",
          start_time: Number(start.toFixed(3)),
          end_time: Number(end.toFixed(3)),
          aspect: e.aspect,
          framing: e.framing,
          burn_captions: e.burnCaptions,
          caption_style: e.captionStyle,
          caption_position: e.captionPosition,
        };
      })
      .filter((it) => it.end_time - it.start_time >= 2);

    if (items.length) {
      onConfirm(items);
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-4xl max-h-[88vh] flex flex-col">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2 text-base">
            <Scissors className="h-4 w-4" />
            Render Options ({enabledEntries.length} cut{enabledEntries.length === 1 ? "" : "s"})
          </DialogTitle>
        </DialogHeader>

        {availablePlatforms.length > 1 && (
          <div className="flex flex-wrap items-center justify-between gap-2 pb-2 border-b border-border">
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="text-xs text-muted-foreground mr-1">Platforms:</span>
              {availablePlatforms.map((p) => {
                const on = activePlatforms.has(p);
                return (
                  <button
                    key={p}
                    type="button"
                    onClick={() => togglePlatform(p)}
                    className={`inline-flex items-center gap-1.5 rounded-md border px-2.5 py-1 text-xs font-medium transition-colors ${
                      on
                        ? "border-primary bg-primary text-primary-foreground"
                        : "border-border bg-background text-muted-foreground hover:text-foreground hover:bg-muted/50"
                    }`}
                  >
                    {on && <Check className="h-3 w-3" />}
                    {PLATFORM_LABELS[p] ?? p}
                  </button>
                );
              })}
            </div>
            <div className="flex items-center gap-1">
              <Button
                type="button"
                variant="ghost"
                size="sm"
                className="h-7 text-xs px-2"
                onClick={() => setAllPlatforms(activePlatforms.size < availablePlatforms.length)}
              >
                {activePlatforms.size < availablePlatforms.length ? "Select all" : "Clear all"}
              </Button>
            </div>
          </div>
        )}

        <div className="flex-1 overflow-y-auto space-y-4 pr-1 py-1">
          {visibleEntries.length === 0 ? (
            <div className="py-10 text-center text-sm text-muted-foreground">
              Select at least one platform above to configure cuts.
            </div>
          ) : (
          visibleEntries.map((entry, idx) => {
            const start = Math.max(0, entry.baseStart + entry.startNudge);
            const rawEnd = entry.baseEnd + entry.endNudge;
            const end = assetDuration > 0 ? Math.min(assetDuration, rawEnd) : rawEnd;
            const dur = Math.max(0, Math.round(end - start));
            const sampleTime = start + Math.min(2.0, Math.max(0.2, (end - start) * 0.25));

            return (
              <div
                key={entry.key}
                className={`border border-border rounded-lg p-3.5 bg-card/50 flex flex-col sm:flex-row gap-4 transition-opacity ${
                  entry.enabled ? "" : "opacity-50"
                }`}
              >
                <ClipFramePreview
                  mediaId={mediaId}
                  entry={entry}
                  sampleTime={sampleTime}
                  sampleCaption={captionSamples[entry.key] || entry.title}
                />

                <div className="flex-1 min-w-0 space-y-3">
                  <div className="flex items-center gap-2">
                    <Checkbox
                      checked={entry.enabled}
                      onCheckedChange={(v) => updateEntry(entry.key, { enabled: Boolean(v) })}
                      aria-label={`Include ${entry.platform ?? ""} ${entry.title}`}
                    />
                    {entry.platform && (
                      <Badge variant="secondary" className="text-[11px] shrink-0">
                        {PLATFORM_LABELS[entry.platform] ?? entry.platform}
                      </Badge>
                    )}
                    <Input
                      value={entry.title}
                      onChange={(ev) => updateEntry(entry.key, { title: ev.target.value })}
                      className="h-8 text-sm font-medium"
                      aria-label="Clip title"
                    />
                    {enabledEntries.length > 1 && idx === 0 && (
                      <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        className="h-8 text-xs gap-1 shrink-0"
                        onClick={() => applyStyleToAll(entry)}
                        title="Copy aspect, framing, and caption settings to all selected cuts"
                      >
                        <CopyCheck className="h-3.5 w-3.5" />
                        Apply to all
                      </Button>
                    )}
                  </div>

                  {/* Start / End nudge (±5s) */}
                  <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5 text-xs">
                    <div className="flex items-center justify-between gap-2 rounded border border-border/70 px-2.5 py-1.5">
                      <div>
                        <span className="text-muted-foreground">Start: </span>
                        <span className="font-mono font-medium">{fmtTime(start)}</span>
                        {entry.startNudge !== 0 && (
                          <span className="ml-1 font-mono text-sky-400">
                            ({entry.startNudge > 0 ? `+${entry.startNudge}s` : `${entry.startNudge}s`})
                          </span>
                        )}
                      </div>
                      <div className="flex items-center gap-1">
                        <Button
                          type="button"
                          variant="outline"
                          size="icon"
                          className="h-6 w-6"
                          disabled={entry.startNudge <= -5}
                          onClick={() => updateEntry(entry.key, { startNudge: clamp(entry.startNudge - 1, -5, 5) })}
                          aria-label="Nudge start earlier 1s"
                        >
                          <Minus className="h-3 w-3" />
                        </Button>
                        <Button
                          type="button"
                          variant="outline"
                          size="icon"
                          className="h-6 w-6"
                          disabled={entry.startNudge >= 5 || start + 1 >= end - 2}
                          onClick={() => updateEntry(entry.key, { startNudge: clamp(entry.startNudge + 1, -5, 5) })}
                          aria-label="Nudge start later 1s"
                        >
                          <Plus className="h-3 w-3" />
                        </Button>
                      </div>
                    </div>

                    <div className="flex items-center justify-between gap-2 rounded border border-border/70 px-2.5 py-1.5">
                      <div>
                        <span className="text-muted-foreground">End: </span>
                        <span className="font-mono font-medium">{fmtTime(end)}</span>
                        <span className="text-muted-foreground ml-1">({dur}s)</span>
                        {entry.endNudge !== 0 && (
                          <span className="ml-1 font-mono text-sky-400">
                            ({entry.endNudge > 0 ? `+${entry.endNudge}s` : `${entry.endNudge}s`})
                          </span>
                        )}
                      </div>
                      <div className="flex items-center gap-1">
                        <Button
                          type="button"
                          variant="outline"
                          size="icon"
                          className="h-6 w-6"
                          disabled={entry.endNudge <= -5 || end - 1 <= start + 2}
                          onClick={() => updateEntry(entry.key, { endNudge: clamp(entry.endNudge - 1, -5, 5) })}
                          aria-label="Nudge end earlier 1s"
                        >
                          <Minus className="h-3 w-3" />
                        </Button>
                        <Button
                          type="button"
                          variant="outline"
                          size="icon"
                          className="h-6 w-6"
                          disabled={entry.endNudge >= 5}
                          onClick={() => updateEntry(entry.key, { endNudge: clamp(entry.endNudge + 1, -5, 5) })}
                          aria-label="Nudge end later 1s"
                        >
                          <Plus className="h-3 w-3" />
                        </Button>
                      </div>
                    </div>
                  </div>

                  {/* Aspect + Framing */}
                  <div className="grid grid-cols-2 gap-2.5">
                    <div className="space-y-1">
                      <Label className="text-[11px] text-muted-foreground">Aspect</Label>
                      <Select
                        value={entry.aspect}
                        onValueChange={(v) => updateEntry(entry.key, { aspect: v as AspectOption })}
                      >
                        <SelectTrigger className="h-8 text-xs">
                          <SelectValue />
                        </SelectTrigger>
                        <SelectContent>
                          <SelectItem value="9:16">9:16 (Vertical)</SelectItem>
                          <SelectItem value="4:5">4:5 (Portrait)</SelectItem>
                          <SelectItem value="1:1">1:1 (Square)</SelectItem>
                          <SelectItem value="16:9">16:9 (Landscape)</SelectItem>
                        </SelectContent>
                      </Select>
                    </div>

                    <div className="space-y-1">
                      <Label className="text-[11px] text-muted-foreground">Framing</Label>
                      <Select
                        value={entry.framing}
                        onValueChange={(v) => updateEntry(entry.key, { framing: v as FramingOption })}
                      >
                        <SelectTrigger className="h-8 text-xs">
                          <SelectValue />
                        </SelectTrigger>
                        <SelectContent>
                          <SelectItem value="follow_speaker">Follow speaker</SelectItem>
                          <SelectItem value="fit_blur">Fit with blurred background</SelectItem>
                          <SelectItem value="center_crop">Center crop</SelectItem>
                        </SelectContent>
                      </Select>
                    </div>
                  </div>

                  {/* Captions: toggle + style + position */}
                  <div className="flex flex-wrap items-end gap-2.5 pt-0.5">
                    <div className="flex items-center gap-2 h-8 pr-1">
                      <Switch
                        id={`cap-${entry.key}`}
                        checked={entry.burnCaptions}
                        onCheckedChange={(checked) => updateEntry(entry.key, { burnCaptions: checked })}
                      />
                      <Label htmlFor={`cap-${entry.key}`} className="text-xs cursor-pointer">
                        Captions
                      </Label>
                    </div>

                    {entry.burnCaptions && (
                      <>
                        <div className="space-y-1 min-w-[130px] flex-1">
                          <Label className="text-[11px] text-muted-foreground">Style</Label>
                          <Select
                            value={entry.captionStyle}
                            onValueChange={(v) => updateEntry(entry.key, { captionStyle: v as CaptionStyleOption })}
                          >
                            <SelectTrigger className="h-8 text-xs">
                              <SelectValue />
                            </SelectTrigger>
                            <SelectContent>
                              <SelectItem value="bold_outline">Bold Outline</SelectItem>
                              <SelectItem value="boxed">Boxed</SelectItem>
                              <SelectItem value="clean">Clean</SelectItem>
                            </SelectContent>
                          </Select>
                        </div>

                        <div className="space-y-1 min-w-[110px] flex-1">
                          <Label className="text-[11px] text-muted-foreground">Position</Label>
                          <Select
                            value={entry.captionPosition}
                            onValueChange={(v) => updateEntry(entry.key, { captionPosition: v as CaptionPositionOption })}
                          >
                            <SelectTrigger className="h-8 text-xs">
                              <SelectValue />
                            </SelectTrigger>
                            <SelectContent>
                              <SelectItem value="lower">Lower</SelectItem>
                              <SelectItem value="middle">Middle</SelectItem>
                              <SelectItem value="upper">Upper</SelectItem>
                            </SelectContent>
                          </Select>
                        </div>
                      </>
                    )}
                  </div>
                </div>
              </div>
            );
          })
          )}
        </div>

        <DialogFooter className="pt-2 border-t border-border">
          <Button variant="outline" onClick={() => onOpenChange(false)} disabled={submitting}>
            Cancel
          </Button>
          <Button onClick={handleSubmit} disabled={submitting || enabledEntries.length === 0} className="gap-2">
            {submitting ? <Loader2 className="h-4 w-4 animate-spin" /> : <Scissors className="h-4 w-4" />}
            Start Render ({enabledEntries.length})
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
