import { Fragment, useState } from "react";
import type { CreativeAnalysis } from "@workspace/api-client-react";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Checkbox } from "@/components/ui/checkbox";
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from "@/components/ui/tooltip";
import { Clapperboard, Loader2, Scissors, Share2, Wand2, Check, X } from "lucide-react";
import { useToast } from "@/hooks/use-toast";
import { ConfirmActionDialog, formatTimecode } from "./asset-ux-helpers";
import type { SocialClip } from "./social-clips-section";

const BEAT_COLORS: Record<string, string> = {
  hook: "bg-amber-500",
  setup: "bg-blue-500",
  turning_point: "bg-purple-500",
  climax: "bg-rose-500",
  resolution: "bg-emerald-500",
};

const NOTE_LABELS: Record<string, string> = {
  pacing: "Pacing",
  structure: "Structure",
  audio: "Audio",
  visual: "Visual",
  delivery: "Delivery",
  music: "Music",
  graphics: "Graphics",
};

function scoreColor(score: number): string {
  if (score >= 75) return "text-emerald-600 dark:text-emerald-400";
  if (score >= 50) return "text-amber-600 dark:text-amber-400";
  return "text-red-600 dark:text-red-400";
}

function parseTimestamp(tc: string): number {
  const parts = tc.split(":").map((n) => Number(n));
  if (parts.length === 3) return parts[0] * 3600 + parts[1] * 60 + parts[2];
  if (parts.length === 2) return parts[0] * 60 + parts[1];
  return 0;
}

/** Turn inline timecodes like 1:23 or 01:23–01:45 in editorial notes into clickable seek links. */
function NoteTextWithTimestamps({ text, onSeek }: { text: string; onSeek: (t: number) => void }) {
  const regex = /(\b\d{1,2}:\d{2}(?::\d{2})?(?:\s*[–-]\s*\d{1,2}:\d{2}(?::\d{2})?)?\b)/g;
  const parts = text.split(regex);
  return (
    <>
      {parts.map((part, idx) => {
        if (/^\d{1,2}:\d{2}/.test(part)) {
          const first = part.split(/[–-]/)[0].trim();
          return (
            <button
              key={idx}
              type="button"
              onClick={() => onSeek(parseTimestamp(first))}
              className="font-mono text-primary hover:underline mx-0.5"
            >
              {part}
            </button>
          );
        }
        return <Fragment key={idx}>{part}</Fragment>;
      })}
    </>
  );
}

export function AssetCreativeTab({
  mediaId,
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
  const [sendingClipIdx, setSendingClipIdx] = useState<number | null>(null);
  const [sentKeys, setSentKeys] = useState<Record<string, boolean>>({});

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

  const sendToSocialPlan = async (
    clip: { title: string; start: number; end: number; quote?: string | null; reason?: string | null; platforms?: string[] | null },
    idx: number,
  ) => {
    const key = `${clip.start}-${clip.end}`;
    setSendingClipIdx(idx);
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
      if (!resp.ok) throw new Error("Failed to add clip");
      setSentKeys((prev) => ({ ...prev, [key]: true }));
      onRefreshAsset();
      toast({ description: `Sent “${clip.title}” to Social Plan.` });
    } catch {
      toast({ variant: "destructive", description: "Could not send clip to Social Plan." });
    } finally {
      setSendingClipIdx(null);
    }
  };

  if (!creative || busy) {
    return (
      <div className="py-10 flex flex-col items-center text-center gap-3">
        <Clapperboard className="h-10 w-10 text-muted-foreground" />
        <Button className="gap-2" onClick={onRun} disabled={busy}>
          {busy ? (
            <>
              <Loader2 className="h-4 w-4 animate-spin" />
              Reviewing footage{progress ? ` — ${Math.round(progress)}%` : "..."}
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

  return (
    <TooltipProvider delayDuration={150}>
      <div className="space-y-6">
        <div className="flex flex-wrap items-center justify-between gap-2 pb-2 border-b border-border">
          <div className="text-xs text-muted-foreground">
            {creative.generated_at ? `Generated ${new Date(creative.generated_at).toLocaleString()}` : "Creative Pass"}
          </div>
          <Button variant="outline" size="sm" className="gap-2" onClick={() => setConfirmRerun(true)}>
            <Wand2 className="h-4 w-4" />
            Re-run Creative Pass
          </Button>
        </div>

        {creative.logline && (
          <div className="border-l-2 border-primary pl-4">
            <h3 className="text-xs font-medium uppercase tracking-wide text-muted-foreground mb-1">Logline</h3>
            <p className="text-sm leading-relaxed italic">{creative.logline}</p>
          </div>
        )}

        <div className="grid gap-8 lg:grid-cols-2">
          <div className="space-y-8">
            {creative.story_beats.length > 0 && (
              <div>
                <h3 className="text-xs font-medium uppercase tracking-wide text-muted-foreground mb-3">Story Arc</h3>
                <div className="space-y-1">
                  {creative.story_beats.map((beat, i) => (
                    <div
                      key={i}
                      className="flex gap-3 items-baseline p-2 -mx-2 rounded cursor-pointer hover:bg-muted transition-colors"
                      onClick={() => onSeek(beat.time)}
                    >
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation();
                          onSeek(beat.time);
                        }}
                        className="text-xs font-mono text-primary hover:underline shrink-0 w-14 text-right"
                      >
                        {formatTimecode(beat.time)}
                      </button>
                      <span className={`shrink-0 mt-1 h-2 w-2 rounded-full ${BEAT_COLORS[beat.beat] ?? "bg-muted-foreground"}`} />
                      <div className="min-w-0">
                        <div className="flex items-center gap-2 flex-wrap">
                          <span className="text-sm font-medium">{beat.title}</span>
                          <Badge variant="outline" className="text-[10px] uppercase tracking-wide">{beat.beat}</Badge>
                          {beat.emotion && <span className="text-[11px] text-muted-foreground">{beat.emotion}</span>}
                        </div>
                        {beat.description && (
                          <div className="text-xs text-muted-foreground">
                            <NoteTextWithTimestamps text={beat.description} onSeek={onSeek} />
                          </div>
                        )}
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            )}

            {creative.editorial_notes.length > 0 && (
              <div>
                <h3 className="text-xs font-medium uppercase tracking-wide text-muted-foreground mb-3">
                  Editorial Notes
                </h3>
                <div className="space-y-2">
                  {creative.editorial_notes.map((note, i) => {
                    const st = noteStateFor(i);
                    const done = st === "done";
                    const dismissed = st === "dismissed";
                    return (
                      <div
                        key={i}
                        className={`flex gap-2.5 items-start rounded-md border border-border/60 p-2.5 transition-opacity ${
                          done || dismissed ? "opacity-55 bg-muted/20" : "bg-card/40"
                        }`}
                      >
                        <Checkbox
                          checked={done}
                          onCheckedChange={(v) => setNoteState(i, v ? "done" : null)}
                          className="mt-1"
                          aria-label={`Mark editorial note ${i + 1} done`}
                        />
                        <Badge variant="secondary" className="text-[10px] uppercase tracking-wide shrink-0 mt-0.5 w-20 justify-center">
                          {NOTE_LABELS[note.category] ?? note.category}
                        </Badge>
                        <p className={`text-sm text-muted-foreground leading-relaxed flex-1 ${done || dismissed ? "line-through" : ""}`}>
                          <NoteTextWithTimestamps text={note.note} onSeek={onSeek} />
                        </p>
                        <Button
                          type="button"
                          size="icon"
                          variant="ghost"
                          className="h-6 w-6 shrink-0 text-muted-foreground hover:text-foreground"
                          title={dismissed ? "Restore note" : "Dismiss note"}
                          onClick={() => setNoteState(i, dismissed ? null : "dismissed")}
                        >
                          <X className="h-3.5 w-3.5" />
                        </Button>
                      </div>
                    );
                  })}
                </div>
              </div>
            )}
          </div>

          {creative.clip_suggestions.length > 0 && (
            <div>
              <h3 className="text-xs font-medium uppercase tracking-wide text-muted-foreground mb-3">
                Suggested Clips
              </h3>
              <div className="space-y-3">
                {creative.clip_suggestions.map((clip, i) => {
                  const clipKey = `${clip.start}-${clip.end}`;
                  const alreadySent = isInSocialPlan(clip.start, clip.end, clipKey);
                  return (
                    <div
                      key={i}
                      className="border border-border rounded-lg p-3 hover:bg-muted/30 transition-colors space-y-2"
                    >
                      <div className="flex items-center justify-between gap-3">
                        <button
                          type="button"
                          onClick={() => onSeek(clip.start)}
                          className="flex items-center gap-2 min-w-0 text-left hover:text-primary"
                        >
                          <Scissors className="h-3.5 w-3.5 text-primary shrink-0" />
                          <span className="text-sm font-medium truncate">{clip.title}</span>
                        </button>
                        <div className="flex items-center gap-2 shrink-0">
                          <button
                            type="button"
                            onClick={() => onSeek(clip.start)}
                            className="text-xs font-mono text-primary hover:underline"
                          >
                            {formatTimecode(clip.start)}–{formatTimecode(clip.end)}
                            <span className="ml-1 text-muted-foreground">({Math.round(clip.end - clip.start)}s)</span>
                          </button>
                          {clip.strength != null && (
                            <Tooltip>
                              <TooltipTrigger asChild>
                                <span
                                  tabIndex={0}
                                  className={`text-xs font-semibold tabular-nums cursor-help underline decoration-dotted ${scoreColor(clip.strength)}`}
                                >
                                  {clip.strength}
                                </span>
                              </TooltipTrigger>
                              <TooltipContent side="top" className="max-w-[240px] text-xs">
                                Clip strength score (0–100): measures hook clarity, emotional resonance, and standalone pacing.
                              </TooltipContent>
                            </Tooltip>
                          )}
                        </div>
                      </div>
                      {clip.quote && (
                        <p className="text-sm text-muted-foreground italic">“{clip.quote}”</p>
                      )}
                      {clip.reason && (
                        <p className="text-xs text-muted-foreground">
                          <NoteTextWithTimestamps text={clip.reason} onSeek={onSeek} />
                        </p>
                      )}
                      <div className="flex items-center justify-between gap-2 pt-1">
                        <div className="flex flex-wrap gap-1">
                          {(clip.platforms ?? []).map((p) => (
                            <Badge key={p} variant="secondary" className="text-[10px] capitalize">{p}</Badge>
                          ))}
                        </div>
                        <Button
                          type="button"
                          size="sm"
                          variant={alreadySent ? "secondary" : "outline"}
                          className="h-7 text-xs gap-1.5"
                          disabled={alreadySent || sendingClipIdx === i}
                          onClick={() => sendToSocialPlan(clip, i)}
                        >
                          {sendingClipIdx === i ? (
                            <Loader2 className="h-3 w-3 animate-spin" />
                          ) : alreadySent ? (
                            <Check className="h-3 w-3 text-emerald-500" />
                          ) : (
                            <Share2 className="h-3 w-3" />
                          )}
                          {alreadySent ? "In Social Plan" : "Send to Social Plan"}
                        </Button>
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          )}
        </div>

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
