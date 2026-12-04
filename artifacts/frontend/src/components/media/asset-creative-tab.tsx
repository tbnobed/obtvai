import { Fragment, useEffect, useMemo, useRef, useState } from "react";
import type { CreativeAnalysis } from "@workspace/api-client-react";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from "@/components/ui/tooltip";
import { ArchiveVideo } from "@/components/archive-video";
import { Clapperboard, Loader2, Play, Share2, Wand2, Check, X } from "lucide-react";
import { useToast } from "@/hooks/use-toast";
import { ConfirmActionDialog } from "./asset-ux-helpers";
import type { SocialClip } from "./social-clips-section";
import {
  BEAT_KIND_LABEL,
  BEAT_PILL_CLASS,
  PlatformIcon,
  extractTimecodeSpan,
  formatTc,
  formatTcRange,
  normalizeBeatKind,
  scorePillClass,
} from "./platform-icons";
import { StoryTimelineStrip } from "./story-timeline-strip";

const NOTE_LABELS: Record<string, string> = {
  pacing: "Pacing",
  structure: "Structure",
  audio: "Audio",
  visual: "Visual",
  delivery: "Delivery",
  music: "Music",
  graphics: "Graphics",
};

function parseTimestamp(tc: string): number {
  const parts = tc.split(":").map((n) => Number(n));
  if (parts.length === 3) return parts[0] * 3600 + parts[1] * 60 + parts[2];
  if (parts.length === 2) return parts[0] * 60 + parts[1];
  return 0;
}

/** Turn inline timecodes like 1:23 or 01:23–01:45 in text into clickable monospace seek links. */
function TextWithTimestamps({ text, onSeek }: { text: string; onSeek: (t: number) => void }) {
  const regex = /(\b\d{1,2}:\d{2}(?::\d{2})?(?:\s*[\u2013-]\s*\d{1,2}:\d{2}(?::\d{2})?)?\b)/g;
  const parts = text.split(regex);
  return (
    <>
      {parts.map((part, idx) => {
        if (/^\d{1,2}:\d{2}/.test(part)) {
          const first = part.split(/[\u2013-]/)[0].trim();
          const normalized = part.replace(/\s*-\s*/, "\u2013");
          return (
            <button
              key={idx}
              type="button"
              onClick={(e) => {
                e.stopPropagation();
                onSeek(parseTimestamp(first));
              }}
              className="font-mono text-primary hover:underline mx-0.5"
            >
              {normalized}
            </button>
          );
        }
        return <Fragment key={idx}>{part}</Fragment>;
      })}
    </>
  );
}

type CreativeClip = CreativeAnalysis["clip_suggestions"][number];

interface IndexedClip {
  idx: number;
  key: string;
  clip: CreativeClip;
}

export function AssetCreativeTab({
  mediaId,
  duration = 0,
  posterThumbUrl,
  creative,
  socialClips,
  busy,
  progress,
  error,
  onRun,
  onSeek,
  onRefreshAsset,
}: {
  mediaId: string;
  duration?: number;
  posterThumbUrl?: string | null;
  creative: (CreativeAnalysis & { note_states?: Record<string, "done" | "dismissed"> }) | null | undefined;
  socialClips: SocialClip[];
  busy: boolean;
  progress: number | null;
  error: boolean;
  onRun: () => void;
  onSeek: (time: number) => void;
  onRefreshAsset: () => void;
}) {
  const { toast } = useToast();
  const [confirmRerun, setConfirmRerun] = useState(false);
  const [localNoteStates, setLocalNoteStates] = useState<Record<string, "done" | "dismissed" | null>>({});
  const [selectedClipIdxs, setSelectedClipIdxs] = useState<number[]>([]);
  const [sendingBatch, setSendingBatch] = useState(false);
  const [sentKeys, setSentKeys] = useState<Record<string, boolean>>({});
  const [playerActive, setPlayerActive] = useState(false);
  const [playerSeek, setPlayerSeek] = useState<{ start: number; end?: number | null; seq: number } | null>(null);
  const videoRef = useRef<HTMLVideoElement | null>(null);

  useEffect(() => {
    if (!playerSeek || !playerActive) return;
    const v = videoRef.current;
    if (!v) return;
    const apply = () => {
      try {
        v.currentTime = Math.max(0, playerSeek.start);
        v.play().catch(() => {});
      } catch {
        // ignore seek before ready
      }
    };
    if (v.readyState >= 1) {
      apply();
      return;
    }
    v.addEventListener("loadedmetadata", apply, { once: true });
    return () => v.removeEventListener("loadedmetadata", apply);
  }, [playerSeek, playerActive]);

  const seekBoth = (start: number, end?: number | null) => {
    setPlayerActive(true);
    setPlayerSeek((prev) => ({ start, end: end ?? null, seq: (prev?.seq ?? 0) + 1 }));
    onSeek(start);
  };

  const scrollToElement = (elId: string) => {
    const el = document.getElementById(elId);
    if (el) {
      el.scrollIntoView({ behavior: "smooth", block: "center" });
    }
  };

  const noteStateFor = (idx: number): "done" | "dismissed" | null => {
    const k = String(idx);
    if (k in localNoteStates) return localNoteStates[k];
    return creative?.note_states?.[k] ?? null;
  };

  const setNoteState = async (idx: number, next: "done" | "dismissed" | null) => {
    const k = String(idx);
    setLocalNoteStates((prev) => ({ ...prev, [k]: next }));
    try {
      const resp = await fetch(`/api/media/${mediaId}/creative-notes`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        credentials: "include",
        body: JSON.stringify({ note_states: { [k]: next } }),
      });
      if (!resp.ok) throw new Error("Failed to save note state");
      onRefreshAsset();
    } catch {
      toast({ variant: "destructive", description: "Could not save note status." });
    }
  };

  const isInSocialPlan = (start: number, end: number, key: string) =>
    Boolean(sentKeys[key]) ||
    socialClips.some((c) => Math.abs(c.start_time - start) < 1.0 && Math.abs(c.end_time - end) < 1.0);

  const toggleClipSelect = (idx: number) => {
    setSelectedClipIdxs((prev) =>
      prev.includes(idx) ? prev.filter((x) => x !== idx) : [...prev, idx],
    );
  };

  const sendSelectedToSocialPlan = async () => {
    if (!creative || selectedClipIdxs.length === 0) return;
    setSendingBatch(true);
    let sentCount = 0;
    let failedCount = 0;
    const newlySent: Record<string, boolean> = {};
    for (const idx of selectedClipIdxs) {
      const clip = creative.clip_suggestions[idx];
      if (!clip) continue;
      const key = `${clip.start}-${clip.end}`;
      try {
        const resp = await fetch(`/api/media/${mediaId}/social-clips`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          credentials: "include",
          body: JSON.stringify({
            title: clip.title,
            start_time: clip.start,
            end_time: clip.end,
            hook: clip.quote || clip.reason || "",
            platforms: clip.platforms ?? ["youtube", "instagram"],
          }),
        });
        if (!resp.ok) throw new Error("Failed");
        newlySent[key] = true;
        sentCount += 1;
      } catch {
        failedCount += 1;
      }
    }
    setSentKeys((prev) => ({ ...prev, ...newlySent }));
    setSendingBatch(false);
    if (sentCount > 0) {
      onRefreshAsset();
      setSelectedClipIdxs([]);
      toast({
        description:
          failedCount > 0
            ? `Sent ${sentCount} clip${sentCount === 1 ? "" : "s"} to Social Plan (${failedCount} failed).`
            : `Sent ${sentCount} clip${sentCount === 1 ? "" : "s"} to Social Plan.`,
      });
    } else if (failedCount > 0) {
      toast({ variant: "destructive", description: "Could not send selected clips to Social Plan." });
    }
  };

  // Match clips to beats by maximum time overlap; tie-break by nearest beat start time.
  const { beatGroups, otherClips } = useMemo(() => {
    const beats = creative?.story_beats ?? [];
    const clips: IndexedClip[] = (creative?.clip_suggestions ?? []).map((clip, idx) => ({
      idx,
      key: `${clip.start}-${clip.end}-${idx}`,
      clip,
    }));

    const totalDur = Math.max(
      duration || 0,
      ...beats.map((b) => b.time),
      ...clips.map((c) => c.clip.end),
      1,
    );

    const indexedBeats = beats
      .map((beat, origIdx) => ({ beat, origIdx }))
      .sort((a, b) => a.beat.time - b.beat.time);

    const spans = indexedBeats.map((b, i) => ({
      ...b,
      start: b.beat.time,
      end: i < indexedBeats.length - 1 ? indexedBeats[i + 1].beat.time : totalDur,
      clips: [] as IndexedClip[],
    }));

    const unmatched: IndexedClip[] = [];

    for (const item of clips) {
      let bestSpanIdx = -1;
      let bestOverlap = 0;
      let bestDist = Infinity;
      for (let i = 0; i < spans.length; i++) {
        const sp = spans[i];
        const overlap = Math.max(0, Math.min(item.clip.end, sp.end) - Math.max(item.clip.start, sp.start));
        const dist = Math.abs(item.clip.start - sp.start);
        if (overlap > bestOverlap || (overlap > 0 && overlap === bestOverlap && dist < bestDist)) {
          bestOverlap = overlap;
          bestDist = dist;
          bestSpanIdx = i;
        }
      }
      if (bestSpanIdx >= 0) {
        spans[bestSpanIdx].clips.push(item);
      } else {
        unmatched.push(item);
      }
    }

    return { beatGroups: spans, otherClips: unmatched };
  }, [creative, duration]);

  if (!creative || busy) {
    return (
      <div className="py-10 flex flex-col items-center text-center gap-3">
        <Clapperboard className="h-10 w-10 text-muted-foreground" />
        <Button className="gap-2" onClick={onRun} disabled={busy}>
          {busy ? (
            <>
              <Loader2 className="h-4 w-4 animate-spin" />
              Reviewing footage{progress ? ` \u2014 ${Math.round(progress)}%` : "..."}
            </>
          ) : (
            <>
              <Wand2 className="h-4 w-4" />
              Run Creative Pass
            </>
          )}
        </Button>
        <p className="text-xs text-muted-foreground max-w-sm">
          The AI reviews the footage like a story editor: maps the narrative arc, pulls the
          strongest soundbites as ready-to-cut clips, and writes actionable editing notes.
        </p>
        {error && <p className="text-xs text-destructive">Failed to start creative pass. Check Pipeline Jobs.</p>}
      </div>
    );
  }

  const totalBeats = creative.story_beats.length;
  const totalClips = creative.clip_suggestions.length;
  const totalNotes = creative.editorial_notes.length;
  const doneNotes = creative.editorial_notes.filter((_, i) => noteStateFor(i) === "done").length;

  const selectedClips = selectedClipIdxs
    .map((idx) => creative.clip_suggestions[idx])
    .filter((c): c is CreativeClip => Boolean(c));

  const renderNestedClip = (item: IndexedClip) => {
    const { clip, idx, key } = item;
    const isSelected = selectedClipIdxs.includes(idx);
    const alreadySent = isInSocialPlan(clip.start, clip.end, `${clip.start}-${clip.end}`);
    const dur = Math.max(0, Math.round(clip.end - clip.start));

    return (
      <div
        key={key}
        id={`creative-clip-${key}`}
        className={`rounded-md border p-3 transition-colors space-y-2 ${
          isSelected
            ? "border-selected-border bg-primary/5"
            : "border-border/70 bg-muted/30 hover:bg-muted/50"
        }`}
      >
        <div className="flex items-start gap-3">
          <label className="flex items-center justify-center min-h-[44px] min-w-[44px] -m-2.5 sm:min-h-0 sm:min-w-0 sm:m-0 sm:pt-0.5 cursor-pointer shrink-0">
            <Checkbox
              checked={isSelected}
              onCheckedChange={() => toggleClipSelect(idx)}
              aria-label={`Select clip ${clip.title}`}
            />
          </label>
          <div className="min-w-0 flex-1 space-y-1.5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-2 min-w-0">
                <span className="text-sm font-medium text-foreground">{clip.title}</span>
                {alreadySent && (
                  <span className="inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-medium bg-score-high-tint text-score-high-fg">
                    <Check className="h-3 w-3" />
                    In Social Plan
                  </span>
                )}
              </div>
              <div className="flex items-center gap-2 shrink-0">
                <button
                  type="button"
                  onClick={() => seekBoth(clip.start, clip.end)}
                  className="text-xs font-mono text-primary hover:underline"
                >
                  {formatTcRange(clip.start, clip.end)}
                  <span className="ml-1 text-muted-foreground">({dur}s)</span>
                </button>
                {clip.strength != null && (
                  <Tooltip>
                    <TooltipTrigger asChild>
                      <span
                        tabIndex={0}
                        className={`inline-flex items-center rounded-full px-2 py-0.5 text-[11px] font-semibold tabular-nums cursor-help ${scorePillClass(clip.strength)}`}
                      >
                        Hook {Math.round(clip.strength)}
                      </span>
                    </TooltipTrigger>
                    <TooltipContent side="top" className="max-w-[240px] text-xs">
                      Hook score (0–100): measures hook clarity, emotional resonance, and standalone pacing.
                    </TooltipContent>
                  </Tooltip>
                )}
              </div>
            </div>

            {clip.quote && (
              <p className="text-sm text-foreground/90 italic leading-relaxed">“{clip.quote}”</p>
            )}
            {clip.reason && (
              <p className="text-xs text-muted-foreground leading-relaxed">
                <TextWithTimestamps text={clip.reason} onSeek={(t) => seekBoth(t)} />
              </p>
            )}

            <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
              <div className="flex items-center gap-2">
                {(clip.platforms ?? []).map((p) => (
                  <PlatformIcon key={p} platform={p} className="h-4 w-4" />
                ))}
              </div>
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="min-h-[44px] sm:min-h-0 h-8 gap-1.5 text-xs"
                onClick={() => seekBoth(clip.start, clip.end)}
              >
                <Play className="h-3.5 w-3.5" />
                Preview
              </Button>
            </div>
          </div>
        </div>
      </div>
    );
  };

  return (
    <TooltipProvider delayDuration={150}>
      <div className={`space-y-5 ${selectedClips.length > 0 ? "pb-20" : "pb-4"}`}>
        {/* 1. Header card */}
        <div className="rounded-lg border border-border bg-card p-4 shadow-xs dark:shadow-none">
          <div className="flex flex-col md:flex-row gap-4 items-start">
            {/* Left: thumbnail / inline player */}
            <div className="w-full md:w-64 lg:w-72 shrink-0">
              {playerActive ? (
                <div className="rounded-md overflow-hidden border border-border bg-black aspect-video">
                  <ArchiveVideo
                    ref={videoRef}
                    src={`/api/media/${mediaId}/stream`}
                    controls
                    playsInline
                    className="w-full h-full object-contain"
                  />
                </div>
              ) : (
                <button
                  type="button"
                  onClick={() => seekBoth(0)}
                  aria-label="Play video preview"
                  className="group relative w-full aspect-video rounded-md overflow-hidden border border-border bg-muted flex items-center justify-center focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                >
                  {posterThumbUrl ? (
                    <img
                      src={posterThumbUrl}
                      alt="Asset preview thumbnail"
                      className="w-full h-full object-cover group-hover:scale-[1.02] transition-transform"
                    />
                  ) : (
                    <Clapperboard className="h-8 w-8 text-muted-foreground" />
                  )}
                  <span className="absolute inset-0 bg-background/20 group-hover:bg-background/30 transition-colors flex items-center justify-center">
                    <span className="h-10 w-10 rounded-full bg-primary text-primary-foreground flex items-center justify-center shadow-md">
                      <Play className="h-4 w-4 ml-0.5" />
                    </span>
                  </span>
                </button>
              )}
            </div>

            {/* Right: Logline, generated date, counts line, and top-right Re-run button */}
            <div className="flex-1 min-w-0 flex flex-col gap-2 w-full">
              <div className="flex items-start justify-between gap-3">
                <div className="space-y-1 min-w-0">
                  <span className="text-[11px] font-medium uppercase tracking-wide text-muted-foreground">
                    Logline
                  </span>
                  <p className="text-base sm:text-lg font-medium leading-relaxed text-foreground">
                    {creative.logline || "Creative Pass overview"}
                  </p>
                </div>
                <Button
                  variant="outline"
                  size="sm"
                  className="gap-1.5 shrink-0 min-h-[44px] sm:min-h-0"
                  onClick={() => setConfirmRerun(true)}
                >
                  <Wand2 className="h-3.5 w-3.5" />
                  Re-run Creative Pass
                </Button>
              </div>

              <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground pt-1">
                {creative.generated_at && (
                  <span>Generated {new Date(creative.generated_at).toLocaleString()}</span>
                )}
                <span aria-hidden="true">·</span>
                <span className="font-medium text-foreground/85">
                  {totalBeats} {totalBeats === 1 ? "beat" : "beats"} · {totalClips}{" "}
                  {totalClips === 1 ? "clip" : "clips"} · {totalNotes}{" "}
                  {totalNotes === 1 ? "note" : "notes"} · {doneNotes} done
                </span>
              </div>
            </div>
          </div>
        </div>

        {/* 2. Shared story timeline strip */}
        <StoryTimelineStrip
          duration={duration}
          beats={creative.story_beats.map((b, i) => ({
            index: i,
            time: b.time,
            title: b.title,
            beat: b.beat,
          }))}
          clips={creative.clip_suggestions.map((c, idx) => ({
            key: `${c.start}-${c.end}-${idx}`,
            title: c.title,
            start: c.start,
            end: c.end,
          }))}
          notes={creative.editorial_notes.map((n, i) => ({
            index: i,
            time: null,
            category: n.category,
            text: n.note,
          }))}
          onSelectBeat={(b) => {
            scrollToElement(`creative-beat-${b.index}`);
            seekBoth(b.time);
          }}
          onSelectClip={(c) => {
            scrollToElement(`creative-clip-${c.key}`);
            seekBoth(c.start, c.end);
          }}
          onSelectNote={(n, t) => {
            scrollToElement(`creative-note-${n.index}`);
            seekBoth(t);
          }}
        />

        {/* 3. Two columns below (stack under 1100px) */}
        <div className="grid grid-cols-1 min-[1100px]:grid-cols-[minmax(0,1fr)_356px] gap-6 items-start">
          {/* Left: Beats & suggested clips */}
          <section className="space-y-4 min-w-0">
            <h3 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
              Beats &amp; suggested clips
            </h3>

            {beatGroups.length > 0 && (
              <div className="space-y-3">
                {beatGroups.map((group) => {
                  const kind = normalizeBeatKind(group.beat.beat);
                  const hasSelectedClip = group.clips.some((c) => selectedClipIdxs.includes(c.idx));
                  return (
                    <article
                      key={group.origIdx}
                      id={`creative-beat-${group.origIdx}`}
                      className={`rounded-lg border bg-card p-4 space-y-3 transition-colors ${
                        hasSelectedClip
                          ? "border-selected-border ring-1 ring-selected-border/25"
                          : "border-border"
                      }`}
                    >
                      <div className="flex flex-wrap items-baseline gap-2">
                        <button
                          type="button"
                          onClick={() => seekBoth(group.beat.time)}
                          className="text-xs font-mono font-medium text-primary hover:underline shrink-0"
                        >
                          {formatTc(group.beat.time)}
                        </button>
                        <h4 className="text-sm font-semibold text-foreground">{group.beat.title}</h4>
                        <span
                          className={`inline-flex items-center rounded-full px-2 py-0.5 text-[11px] font-medium ${BEAT_PILL_CLASS[kind]}`}
                        >
                          {BEAT_KIND_LABEL[kind]}
                        </span>
                        {group.beat.emotion && (
                          <span className="text-xs text-muted-foreground">{group.beat.emotion}</span>
                        )}
                      </div>

                      {group.beat.description && (
                        <p className="text-xs text-muted-foreground leading-relaxed">
                          <TextWithTimestamps text={group.beat.description} onSeek={(t) => seekBoth(t)} />
                        </p>
                      )}

                      {group.clips.length > 0 && (
                        <div className="space-y-2 pt-1">
                          {group.clips.map(renderNestedClip)}
                        </div>
                      )}
                    </article>
                  );
                })}
              </div>
            )}

            {otherClips.length > 0 && (
              <div className="space-y-3 pt-2">
                <h4 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                  Other clips
                </h4>
                <div className="space-y-2">
                  {otherClips.map(renderNestedClip)}
                </div>
              </div>
            )}
          </section>

          {/* Right: Editorial notes (320-380px) */}
          <aside className="space-y-3 min-w-0">
            <div className="flex items-center justify-between gap-2">
              <h3 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                Editorial notes
              </h3>
              <span className="text-xs font-medium text-muted-foreground tabular-nums">
                {doneNotes} of {totalNotes} done
              </span>
            </div>

            {creative.editorial_notes.length === 0 ? (
              <p className="text-xs text-muted-foreground">No editorial notes for this asset.</p>
            ) : (
              <div className="divide-y divide-border/70 rounded-lg border border-border bg-card">
                {creative.editorial_notes.map((note, i) => {
                  const st = noteStateFor(i);
                  const done = st === "done";
                  const dismissed = st === "dismissed";
                  const span = extractTimecodeSpan(note.note);
                  return (
                    <div
                      key={i}
                      id={`creative-note-${i}`}
                      className={`flex gap-2.5 items-start p-3 transition-opacity ${
                        done || dismissed ? "opacity-55 bg-muted/20" : ""
                      }`}
                    >
                      <label className="flex items-center justify-center min-h-[44px] min-w-[44px] -m-2.5 sm:min-h-0 sm:min-w-0 sm:m-0 sm:pt-0.5 cursor-pointer shrink-0">
                        <Checkbox
                          checked={done}
                          onCheckedChange={(v) => setNoteState(i, v ? "done" : null)}
                          aria-label={`Mark editorial note ${i + 1} done`}
                        />
                      </label>
                      <div className="min-w-0 flex-1 space-y-1">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <span className="inline-flex items-center rounded-full px-2 py-0.5 text-[11px] font-medium bg-secondary text-secondary-foreground">
                            {NOTE_LABELS[note.category] ?? note.category}
                          </span>
                          {span && (
                            <button
                              type="button"
                              onClick={() => seekBoth(span.start, span.end)}
                              className="text-[11px] font-mono text-primary hover:underline"
                            >
                              {span.end != null ? formatTcRange(span.start, span.end) : formatTc(span.start)}
                            </button>
                          )}
                        </div>
                        <p className={`text-xs text-foreground/90 leading-relaxed ${done || dismissed ? "line-through text-muted-foreground" : ""}`}>
                          <TextWithTimestamps text={note.note} onSeek={(t) => seekBoth(t)} />
                        </p>
                      </div>
                      <Button
                        type="button"
                        size="icon"
                        variant="ghost"
                        className="h-8 w-8 sm:h-7 sm:w-7 shrink-0 text-muted-foreground hover:text-foreground"
                        aria-label={dismissed ? `Restore editorial note ${i + 1}` : `Dismiss editorial note ${i + 1}`}
                        title={dismissed ? "Restore note" : "Dismiss note"}
                        onClick={() => setNoteState(i, dismissed ? null : "dismissed")}
                      >
                        <X className="h-3.5 w-3.5" />
                      </Button>
                    </div>
                  );
                })}
              </div>
            )}
          </aside>
        </div>

        {/* 4. Sticky bottom bar — shown ONLY when at least one clip is selected */}
        {selectedClips.length > 0 && (
          <div className="sticky bottom-3 z-20 rounded-lg border border-border bg-card/95 backdrop-blur px-4 py-3 shadow-lg dark:shadow-none flex flex-wrap items-center justify-between gap-3">
            <div className="text-sm min-w-0 flex-1 truncate">
              <span className="font-semibold text-foreground">
                {selectedClips.length} {selectedClips.length === 1 ? "clip" : "clips"} selected
              </span>
              <span className="text-muted-foreground">
                {" · "}
                {selectedClips.map((c) => c.title).join(", ")}
              </span>
            </div>
            <div className="flex items-center gap-2 shrink-0">
              <Button
                type="button"
                variant="ghost"
                size="sm"
                className="min-h-[44px] sm:min-h-0"
                disabled={sendingBatch}
                onClick={() => setSelectedClipIdxs([])}
              >
                Clear
              </Button>
              <Button
                type="button"
                size="sm"
                className="gap-1.5 min-h-[44px] sm:min-h-0"
                disabled={sendingBatch}
                onClick={sendSelectedToSocialPlan}
              >
                {sendingBatch ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Share2 className="h-3.5 w-3.5" />
                )}
                Send {selectedClips.length} to Social Plan
              </Button>
            </div>
          </div>
        )}

        <ConfirmActionDialog
          open={confirmRerun}
          onOpenChange={setConfirmRerun}
          title="Re-run Creative Pass?"
          description="This will replace the current creative notes."
          confirmLabel="Re-run"
          onConfirm={() => {
            setConfirmRerun(false);
            onRun();
          }}
        />
      </div>
    </TooltipProvider>
  );
}
