import { useEffect, useState } from "react";
import { Play, Scissors, Loader2, CheckSquare, Square, Info } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Checkbox } from "@/components/ui/checkbox";
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from "@/components/ui/tooltip";
import { ArchiveVideo } from "@/components/archive-video";
import { useIsAdmin } from "@/lib/auth";

export interface SocialClip {
  id: string;
  title: string;
  hook?: string;
  start_block?: number;
  end_block?: number;
  short_end_block?: number | null;
  start_time: number;
  end_time: number;
  short_end_time?: number | null;
  platforms: string[];
  platform_ranges?: Record<string, { start_time: number; end_time: number }>;
  source?: string;
}

export interface SocialAnalysisMeta {
  version?: string;
  transcript_hash?: string;
  provider?: string;
  model?: string;
  analyzed_at?: string;
  usage?: {
    input_tokens?: number;
    output_tokens?: number;
    cache_creation_input_tokens?: number;
    cache_read_input_tokens?: number;
    estimated_cost_usd?: number | null;
  };
  clips?: SocialClip[];
}

function fmtTime(sec: number): string {
  const s = Math.max(0, Math.floor(sec));
  const m = Math.floor(s / 60);
  const r = s % 60;
  return `${m}:${String(r).padStart(2, "0")}`;
}

const PLATFORM_LABELS: Record<string, string> = {
  youtube: "YouTube",
  instagram: "Instagram",
  x: "X",
  facebook: "Facebook",
  tiktok: "TikTok",
};

export function SocialClipsSection({
  mediaId,
  analysis,
  rendering,
  selectedIds,
  onSelectedIdsChange,
  onRenderSelected,
}: {
  mediaId: string;
  analysis: SocialAnalysisMeta | null | undefined;
  rendering: boolean;
  selectedIds?: string[];
  onSelectedIdsChange?: (ids: string[]) => void;
  onRenderSelected: (clipIds: string[]) => void;
}) {
  const isAdmin = useIsAdmin();
  const clips = analysis?.clips ?? [];
  const [internalSelected, setInternalSelected] = useState<string[]>([]);
  const [previewClip, setPreviewClip] = useState<SocialClip | null>(null);

  const controlled = selectedIds !== undefined && onSelectedIdsChange !== undefined;
  const selected = controlled ? selectedIds! : internalSelected;
  const setSelected = (next: string[] | ((prev: string[]) => string[])) => {
    const resolved = typeof next === "function" ? next(selected) : next;
    if (controlled) onSelectedIdsChange!(resolved);
    else setInternalSelected(resolved);
  };

  useEffect(() => {
    if (!controlled) {
      setInternalSelected(clips.map((c) => c.id));
    }
  }, [analysis?.analyzed_at, clips.length, controlled]);

  if (!clips.length) return null;

  const toggle = (cid: string) => {
    setSelected((prev) =>
      prev.includes(cid) ? prev.filter((x) => x !== cid) : [...prev, cid],
    );
  };

  const allSelected = selected.length === clips.length;
  const usage = analysis?.usage;

  return (
    <TooltipProvider delayDuration={150}>
      <div className="border border-border rounded-lg p-4 space-y-3 bg-card/40">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-1.5">
            <h3 className="text-sm font-semibold">Suggested Clips ({clips.length})</h3>
            {isAdmin && analysis?.model && (
              <Tooltip>
                <TooltipTrigger asChild>
                  <button
                    type="button"
                    aria-label="Model and token usage info"
                    className="text-muted-foreground hover:text-foreground inline-flex items-center"
                  >
                    <Info className="h-3.5 w-3.5" />
                  </button>
                </TooltipTrigger>
                <TooltipContent side="right" className="text-xs font-mono">
                  {analysis.model}
                  {usage?.input_tokens != null && (
                    <>
                      {" · "}
                      {usage.input_tokens.toLocaleString()} in / {(usage.output_tokens ?? 0).toLocaleString()} out
                      {(usage.cache_read_input_tokens ?? 0) > 0 && ` (${usage.cache_read_input_tokens?.toLocaleString()} cached)`}
                      {usage.estimated_cost_usd != null && ` · ~$${usage.estimated_cost_usd.toFixed(4)}`}
                    </>
                  )}
                </TooltipContent>
              </Tooltip>
            )}
          </div>
          <div className="flex items-center gap-2">
            <Button
              variant="ghost"
              size="sm"
              className="h-8 text-xs gap-1.5"
              onClick={() => setSelected(allSelected ? [] : clips.map((c) => c.id))}
            >
              {allSelected ? <CheckSquare className="h-3.5 w-3.5" /> : <Square className="h-3.5 w-3.5" />}
              {allSelected ? "Clear all" : "Select all"}
            </Button>
            <Button
              size="sm"
              className="h-8 gap-1.5"
              disabled={rendering || selected.length === 0}
              onClick={() => onRenderSelected(selected)}
            >
              {rendering ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Scissors className="h-3.5 w-3.5" />}
              Render selected ({selected.length})
            </Button>
          </div>
        </div>

        <div className="divide-y divide-border/60">
          {clips.map((clip) => {
            const checked = selected.includes(clip.id);
            const dur = Math.max(0, Math.round(clip.end_time - clip.start_time));
            const shortDur =
              clip.short_end_time != null && clip.short_end_time < clip.end_time
                ? Math.max(0, Math.round(clip.short_end_time - clip.start_time))
                : null;
            return (
              <div key={clip.id} className="py-3 first:pt-1 last:pb-1 flex items-start gap-3">
                <Checkbox
                  checked={checked}
                  onCheckedChange={() => toggle(clip.id)}
                  className="mt-1"
                  aria-label={`Select ${clip.title}`}
                />
                <div className="flex-1 min-w-0 space-y-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-sm font-medium">{clip.title}</span>
                    <button
                      type="button"
                      onClick={() => setPreviewClip(clip)}
                      className="text-xs font-mono text-primary hover:underline"
                    >
                      {fmtTime(clip.start_time)}–{fmtTime(clip.end_time)} ({dur}s)
                      {shortDur != null && ` · short cut ${shortDur}s`}
                    </button>
                  </div>
                  {clip.hook && (
                    <p className="text-xs text-muted-foreground">{clip.hook}</p>
                  )}
                  <div className="flex flex-wrap gap-1.5 pt-0.5">
                    {clip.platforms.map((p) => (
                      <Badge key={p} variant="secondary" className="text-[10px]">
                        {PLATFORM_LABELS[p] ?? p}
                      </Badge>
                    ))}
                  </div>
                </div>
                <Button
                  variant="outline"
                  size="sm"
                  className="h-8 gap-1.5 shrink-0"
                  onClick={() => setPreviewClip(clip)}
                >
                  <Play className="h-3.5 w-3.5" />
                  Preview
                </Button>
              </div>
            );
          })}
        </div>

        <Dialog open={previewClip != null} onOpenChange={(o) => { if (!o) setPreviewClip(null); }}>
          <DialogContent className="max-w-4xl p-3">
            <DialogHeader>
              <DialogTitle className="text-sm flex items-center justify-between pr-6">
                <span className="truncate">{previewClip?.title}</span>
                {previewClip && (
                  <span className="text-xs font-mono text-muted-foreground shrink-0 ml-2">
                    {fmtTime(previewClip.start_time)}–{fmtTime(previewClip.end_time)}
                  </span>
                )}
              </DialogTitle>
            </DialogHeader>
            {previewClip && (
              <ArchiveVideo
                key={`${previewClip.id}-${previewClip.start_time}-${previewClip.end_time}`}
                src={`/api/media/${mediaId}/stream#t=${previewClip.start_time},${previewClip.end_time}`}
                controls
                autoPlay
                className="w-full max-h-[70vh] rounded bg-black object-contain"
              />
            )}
          </DialogContent>
        </Dialog>
      </div>
    </TooltipProvider>
  );
}
