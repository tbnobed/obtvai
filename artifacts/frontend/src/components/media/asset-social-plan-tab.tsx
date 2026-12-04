import { useEffect, useMemo, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import {
  getListRendersQueryKey,
  useDeleteRender,
  useListRenders,
  type CreativeAnalysis,
  type RenderJob,
  type SocialScore,
} from "@workspace/api-client-react";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Textarea } from "@/components/ui/textarea";
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from "@/components/ui/tooltip";
import { ArchiveVideo } from "@/components/archive-video";
import { useIsAdmin } from "@/lib/auth";
import { useToast } from "@/hooks/use-toast";
import {
  AlertTriangle,
  Check,
  ChevronDown,
  ChevronRight,
  Clapperboard,
  Copy,
  Download,
  Hash,
  Info,
  Loader2,
  Pencil,
  Play,
  Scissors,
  Share2,
  ThumbsDown,
  ThumbsUp,
  Trash2,
  TrendingUp,
} from "lucide-react";
import { ConfirmActionDialog, StatusPill } from "./asset-ux-helpers";
import type { SocialAnalysisMeta, SocialClip } from "./social-clips-section";
import {
  PlatformIcon,
  formatTcRange,
  getPlatformInfo,
  scoreBarClass,
  scorePillClass,
  scoreTextClass,
} from "./platform-icons";
import { StoryTimelineStrip } from "./story-timeline-strip";

const SOCIAL_CUT_LABEL = /^(youtube|instagram|x|facebook|tiktok):\s*/i;

function parseRenderPlatform(label: string | null | undefined): { platform: string | null; title: string } {
  const raw = label || "";
  const m = raw.match(SOCIAL_CUT_LABEL);
  if (!m) return { platform: null, title: raw };
  return {
    platform: m[1].toLowerCase(),
    title: raw.slice(m[0].length).trim() || raw,
  };
}

function formatAspectLabel(preset: string | null | undefined): string {
  if (!preset) return "16:9";
  const p = preset.toLowerCase();
  if (p.includes("9:16") || p === "vertical") return "9:16";
  if (p.includes("4:5")) return "4:5";
  if (p.includes("1:1") || p === "square") return "1:1";
  if (p.includes("16:9") || p === "landscape" || p === "source") return "16:9";
  return preset;
}

export function AssetSocialPlanTab({
  mediaId,
  duration = 0,
  creative,
  socialScores,
  socialAnalysis,
  socialBusy,
  socialProgress,
  socialFailureReason,
  cutsPending,
  cutsError,
  cutsCreated,
  onAnalyze,
  onOpenRenderWithClips,
  onSeek,
}: {
  mediaId: string;
  duration?: number;
  creative?: CreativeAnalysis | null;
  socialScores: SocialScore[] | null | undefined;
  socialAnalysis: SocialAnalysisMeta | null | undefined;
  socialBusy: boolean;
  socialProgress: number | null;
  socialFailureReason: string | null;
  cutsPending: boolean;
  cutsError: string | null;
  cutsCreated: number | null;
  onAnalyze: (force: boolean) => void;
  onOpenRenderWithClips: (clipsWithPlatforms: SocialClip[]) => void;
  onSeek?: (t: number) => void;
}) {
  const isAdmin = useIsAdmin();
  const { toast } = useToast();
  const queryClient = useQueryClient();

  const listParams = { media_id: mediaId };
  const deleteRenderMutation = useDeleteRender();
  const { data: allRenders } = useListRenders(listParams, {
    query: {
      queryKey: getListRendersQueryKey(listParams),
      refetchInterval: (q) =>
        q.state.data?.some((r) => r.status === "pending" || r.status === "running") ? 3000 : false,
    },
  });

  const socialRenders = useMemo(
    () => (allRenders ?? []).filter((r) => SOCIAL_CUT_LABEL.test(r.label ?? "")),
    [allRenders],
  );
  const readyRendersCount = useMemo(
    () => socialRenders.filter((r) => r.status === "success").length,
    [socialRenders],
  );

  // Unified clip pool (AI picks + clips sent from Creative tab)
  const clips: SocialClip[] = useMemo(() => socialAnalysis?.clips ?? [], [socialAnalysis]);

  // Platforms sorted by fit score descending
  const sortedPlatforms = useMemo(() => {
    const scores = [...(socialScores ?? [])];
    scores.sort((a, b) => (b.score ?? 0) - (a.score ?? 0));
    return scores;
  }, [socialScores]);

  const platformOrder = useMemo(
    () => sortedPlatforms.map((s) => s.platform),
    [sortedPlatforms],
  );

  const [selectedPlatform, setSelectedPlatform] = useState<string | null>(null);
  const [includedClipIds, setIncludedClipIds] = useState<Record<string, boolean>>({});
  const [matrix, setMatrix] = useState<Record<string, Record<string, boolean>>>({});
  const [previewClip, setPreviewClip] = useState<SocialClip | null>(null);
  const [previewRenderId, setPreviewRenderId] = useState<string | null>(null);
  const [confirmDeleteRender, setConfirmDeleteRender] = useState<RenderJob | null>(null);
  const [confirmReanalyze, setConfirmReanalyze] = useState(false);

  // Platform details panel interactive state (per-platform caption drafts & expander)
  const [captionDrafts, setCaptionDrafts] = useState<Record<string, string>>({});
  const [editingCaptionFor, setEditingCaptionFor] = useState<string | null>(null);
  const [expandedAnalysisFor, setExpandedAnalysisFor] = useState<Record<string, boolean>>({});
  const [copiedKey, setCopiedKey] = useState<string | null>(null);

  // Sync selectedPlatform when sortedPlatforms arrives
  useEffect(() => {
    if (!sortedPlatforms.length) return;
    if (!selectedPlatform || !sortedPlatforms.some((p) => p.platform === selectedPlatform)) {
      setSelectedPlatform(sortedPlatforms[0].platform);
    }
  }, [sortedPlatforms, selectedPlatform]);

  // Initialize / merge clip inclusion & platform matrix whenever new clips arrive
  useEffect(() => {
    setIncludedClipIds((prev) => {
      const next: Record<string, boolean> = {};
      for (const c of clips) {
        next[c.id] = c.id in prev ? prev[c.id] : true;
      }
      return next;
    });
    setMatrix((prev) => {
      const next: Record<string, Record<string, boolean>> = {};
      for (const c of clips) {
        if (prev[c.id]) {
          next[c.id] = prev[c.id];
        } else {
          const row: Record<string, boolean> = {};
          const set = new Set((c.platforms ?? []).map((p) => p.toLowerCase()));
          for (const p of platformOrder) {
            row[p] = set.has(p.toLowerCase());
          }
          next[c.id] = row;
        }
      }
      return next;
    });
  }, [clips, platformOrder, socialAnalysis?.analyzed_at]);

  const toggleIncludeClip = (clipId: string) => {
    setIncludedClipIds((prev) => ({ ...prev, [clipId]: !prev[clipId] }));
  };

  const toggleMatrixCell = (clipId: string, platform: string) => {
    setMatrix((prev) => {
      const row = { ...(prev[clipId] ?? {}) };
      row[platform] = !row[platform];
      return { ...prev, [clipId]: row };
    });
  };

  const clearAllSelections = () => {
    const nextIncluded: Record<string, boolean> = {};
    for (const c of clips) nextIncluded[c.id] = false;
    setIncludedClipIds(nextIncluded);
  };

  const includedClips = useMemo(
    () => clips.filter((c) => includedClipIds[c.id]),
    [clips, includedClipIds],
  );

  // Count enabled cells per platform for included rows (for footer & sticky bar)
  const cutsPerPlatform = useMemo(() => {
    const counts: Record<string, number> = {};
    for (const p of platformOrder) counts[p] = 0;
    for (const c of includedClips) {
      const row = matrix[c.id] ?? {};
      for (const p of platformOrder) {
        if (row[p]) counts[p] = (counts[p] ?? 0) + 1;
      }
    }
    return counts;
  }, [includedClips, matrix, platformOrder]);

  // Count clips matched per platform across the whole pool (for platform fit tiles)
  const matchedClipsPerPlatform = useMemo(() => {
    const counts: Record<string, number> = {};
    for (const p of platformOrder) counts[p] = 0;
    for (const c of clips) {
      const row = matrix[c.id] ?? {};
      for (const p of platformOrder) {
        if (row[p]) counts[p] = (counts[p] ?? 0) + 1;
      }
    }
    return counts;
  }, [clips, matrix, platformOrder]);

  const totalCuts = useMemo(
    () => Object.values(cutsPerPlatform).reduce((sum, n) => sum + n, 0),
    [cutsPerPlatform],
  );

  const activePlatformNames = useMemo(
    () =>
      platformOrder
        .filter((p) => (cutsPerPlatform[p] ?? 0) > 0)
        .map((p) => getPlatformInfo(p).label),
    [platformOrder, cutsPerPlatform],
  );

  const includedWithAnyCutCount = useMemo(
    () =>
      includedClips.filter((c) => {
        const row = matrix[c.id] ?? {};
        return platformOrder.some((p) => row[p]);
      }).length,
    [includedClips, matrix, platformOrder],
  );

  const handleRenderCuts = () => {
    const payload: SocialClip[] = [];
    for (const c of includedClips) {
      const row = matrix[c.id] ?? {};
      const enabledPlatforms = platformOrder.filter((p) => row[p]);
      if (enabledPlatforms.length > 0) {
        payload.push({ ...c, platforms: enabledPlatforms });
      }
    }
    if (!payload.length) return;
    onOpenRenderWithClips(payload);
  };

  const copyText = async (text: string, key: string, label: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedKey(key);
      setTimeout(() => setCopiedKey((cur) => (cur === key ? null : cur)), 1500);
      toast({ description: `${label} copied.` });
    } catch {
      toast({ variant: "destructive", description: "Clipboard copy failed." });
    }
  };

  const scrollToRow = (elId: string) => {
    const el = document.getElementById(elId);
    if (el) el.scrollIntoView({ behavior: "smooth", block: "center" });
  };

  const renderRenderedCutsSection = () => {
    if (socialRenders.length === 0) return null;
    return (
      <section className="space-y-3 pt-2">
        <div className="flex items-center justify-between gap-2">
          <h3 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground flex items-center gap-1.5">
            <Clapperboard className="h-3.5 w-3.5" />
            Rendered cuts ({socialRenders.length})
          </h3>
          <span className="text-xs text-muted-foreground">
            {readyRendersCount} ready to download
          </span>
        </div>

        <div className="divide-y divide-border/70 rounded-lg border border-border bg-card">
          {socialRenders.map((r: RenderJob) => {
            const parsed = parseRenderPlatform(r.label || r.filename || r.media_id);
            const thumbSec = Math.max(0, Math.floor(r.start_time ?? 0));
            const aspect = formatAspectLabel(r.preset);
            return (
              <div key={r.id} className="p-3 space-y-2.5">
                <div className="flex flex-wrap sm:flex-nowrap items-center gap-3">
                  {/* Thumbnail */}
                  <div className="h-12 w-20 rounded border border-border bg-muted overflow-hidden shrink-0">
                    <img
                      src={`/api/media/${mediaId}/frame?t=${thumbSec}`}
                      alt=""
                      loading="lazy"
                      className="h-full w-full object-cover"
                    />
                  </div>

                  {/* Platform icon + title + time range + aspect */}
                  <div className="min-w-0 flex-1 space-y-0.5">
                    <div className="flex items-center gap-2 min-w-0">
                      {parsed.platform && <PlatformIcon platform={parsed.platform} className="h-4 w-4" />}
                      <span className="text-sm font-medium text-foreground truncate">{parsed.title}</span>
                    </div>
                    <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
                      <span className="font-mono">{formatTcRange(r.start_time ?? 0, r.end_time ?? 0)}</span>
                      <span aria-hidden="true">·</span>
                      <span className="font-mono">{aspect}</span>
                      {r.status === "running" && r.progress != null && (
                        <>
                          <span aria-hidden="true">·</span>
                          <span className="tabular-nums">{Math.round(r.progress)}%</span>
                        </>
                      )}
                    </div>
                  </div>

                  {/* Status + Preview + Download MP4 + Delete */}
                  <div className="flex items-center gap-2 shrink-0">
                    <StatusPill status={r.status} />
                    {r.status === "success" && (
                      <>
                        <Button
                          type="button"
                          size="sm"
                          variant="outline"
                          className="min-h-[44px] sm:min-h-0 h-8 text-xs gap-1.5"
                          onClick={() => setPreviewRenderId(previewRenderId === r.id ? null : r.id)}
                          data-testid={`button-preview-render-${r.id}`}
                        >
                          <Play className="h-3.5 w-3.5" />
                          {previewRenderId === r.id ? "Close" : "Preview"}
                        </Button>
                        <Button
                          size="sm"
                          variant="outline"
                          className="min-h-[44px] sm:min-h-0 h-8 text-xs gap-1.5"
                          asChild
                        >
                          <a href={`/api/renders/${r.id}/download`} download>
                            <Download className="h-3.5 w-3.5" />
                            Download MP4
                          </a>
                        </Button>
                      </>
                    )}
                    <Button
                      type="button"
                      size="icon"
                      variant="ghost"
                      className="h-9 w-9 sm:h-8 sm:w-8 text-muted-foreground hover:text-destructive"
                      aria-label={`Delete rendered cut ${parsed.title}`}
                      title="Delete this render and its file"
                      disabled={deleteRenderMutation.isPending}
                      onClick={() => setConfirmDeleteRender(r)}
                    >
                      <Trash2 className="h-4 w-4" />
                    </Button>
                  </div>
                </div>

                {previewRenderId === r.id && r.status === "success" && (
                  <video
                    key={r.id}
                    src={`/api/renders/${r.id}/download`}
                    controls
                    autoPlay
                    playsInline
                    className={
                      aspect === "9:16"
                        ? "w-auto mx-auto max-h-[70vh] aspect-[9/16] rounded bg-black"
                        : "w-full max-h-[70vh] rounded bg-black"
                    }
                  />
                )}
              </div>
            );
          })}
        </div>
      </section>
    );
  };

  // Empty / analyzing state
  if (!sortedPlatforms.length || socialBusy) {
    return (
      <div className="space-y-6">
        <div className="py-10 flex flex-col items-center text-center gap-3">
          <TrendingUp className="h-10 w-10 text-muted-foreground" />
          <Button className="gap-2" onClick={() => onAnalyze(false)} disabled={socialBusy}>
            {socialBusy ? (
              <>
                <Loader2 className="h-4 w-4 animate-spin" />
                Analyzing{socialProgress ? ` \u2014 ${Math.round(socialProgress)}%` : "..."}
              </>
            ) : (
              <>
                <Share2 className="h-4 w-4" />
                Analyze Social Potential
              </>
            )}
          </Button>
          <p className="text-xs text-muted-foreground max-w-sm">
            Scores how this content would perform on YouTube, Instagram, X, Facebook, and
            TikTok — with strengths, weaknesses, captions, and hashtags per platform.
          </p>
          {socialFailureReason && (
            <div className="border border-destructive/40 bg-destructive/10 rounded-md px-3 py-2 max-w-md flex items-start gap-2 text-left">
              <AlertTriangle className="h-4 w-4 text-destructive shrink-0 mt-0.5" />
              <p className="text-xs text-destructive">Social analysis failed: {socialFailureReason}</p>
            </div>
          )}
        </div>
        {renderRenderedCutsSection()}
      </div>
    );
  }

  const activePlatformObj =
    sortedPlatforms.find((s) => s.platform === selectedPlatform) ?? sortedPlatforms[0];
  const activePlatformInfo = getPlatformInfo(activePlatformObj.platform);
  const activePlatformScore = Math.round(activePlatformObj.score);
  const activeCaption =
    activePlatformObj.platform in captionDrafts
      ? captionDrafts[activePlatformObj.platform]
      : activePlatformObj.suggested_caption ?? "";
  const activeHasFullAnalysis =
    (activePlatformObj.strengths?.length ?? 0) > 0 || (activePlatformObj.weaknesses?.length ?? 0) > 0;
  const activeAnalysisOpen = Boolean(expandedAnalysisFor[activePlatformObj.platform]);

  const step12Active = includedClips.length > 0 && totalCuts > 0;
  const step3Active = readyRendersCount > 0;
  const usage = socialAnalysis?.usage;

  return (
    <TooltipProvider delayDuration={150}>
      <div className="space-y-5 pb-20">
        {/* Shared story timeline strip */}
        <StoryTimelineStrip
          duration={duration}
          beats={(creative?.story_beats ?? []).map((b, i) => ({
            index: i,
            time: b.time,
            title: b.title,
            beat: b.beat,
          }))}
          clips={clips.map((c) => ({
            key: c.id,
            title: c.title,
            start: c.start_time,
            end: c.end_time,
          }))}
          notes={(creative?.editorial_notes ?? []).map((n, i) => ({
            index: i,
            time: null,
            category: n.category,
            text: n.note,
          }))}
          onSelectBeat={(b) => onSeek?.(b.time)}
          onSelectClip={(c) => {
            scrollToRow(`social-clip-row-${c.key}`);
            const found = clips.find((x) => x.id === c.key);
            if (found) setPreviewClip(found);
            onSeek?.(c.start);
          }}
          onSelectNote={(_n, t) => onSeek?.(t)}
        />

        {/* 1. Step indicator row + Re-analyze */}
        <div className="flex flex-wrap items-center justify-between gap-3">
          <ol className="flex flex-wrap items-center gap-2 text-xs">
            <li
              className={`inline-flex items-center gap-1.5 rounded-full px-3 py-1.5 font-medium border transition-colors ${
                step12Active
                  ? "border-selected-border bg-primary/10 text-primary"
                  : "border-border bg-card text-muted-foreground"
              }`}
            >
              <span>1 Pick clips</span>
              <span aria-hidden="true">·</span>
              <span className="tabular-nums">
                {includedClips.length} of {clips.length}
              </span>
            </li>
            <li
              className={`inline-flex items-center gap-1.5 rounded-full px-3 py-1.5 font-medium border transition-colors ${
                step12Active
                  ? "border-selected-border bg-primary/10 text-primary"
                  : "border-border bg-card text-muted-foreground"
              }`}
            >
              <span>2 Match platforms</span>
              <span aria-hidden="true">·</span>
              <span className="tabular-nums">
                {totalCuts} {totalCuts === 1 ? "cut" : "cuts"}
              </span>
            </li>
            <li
              className={`inline-flex items-center gap-1.5 rounded-full px-3 py-1.5 font-medium border transition-colors ${
                step3Active
                  ? "border-score-high bg-score-high-tint text-score-high-fg"
                  : "border-border bg-card text-muted-foreground"
              }`}
            >
              <span>3 Render &amp; download</span>
              <span aria-hidden="true">·</span>
              <span className="tabular-nums">{readyRendersCount} ready</span>
            </li>
          </ol>

          <div className="flex items-center gap-2 shrink-0">
            {isAdmin && socialAnalysis?.model && (
              <Tooltip>
                <TooltipTrigger asChild>
                  <button
                    type="button"
                    aria-label="Model and token usage info"
                    className="h-9 w-9 sm:h-8 sm:w-8 inline-flex items-center justify-center rounded-md text-muted-foreground hover:text-foreground hover:bg-muted transition-colors"
                  >
                    <Info className="h-4 w-4" />
                  </button>
                </TooltipTrigger>
                <TooltipContent side="left" className="text-xs font-mono">
                  {socialAnalysis.model}
                  {usage?.input_tokens != null && (
                    <>
                      {" · "}
                      {usage.input_tokens.toLocaleString()} in / {(usage.output_tokens ?? 0).toLocaleString()} out
                      {(usage.cache_read_input_tokens ?? 0) > 0 &&
                        ` (${usage.cache_read_input_tokens?.toLocaleString()} cached)`}
                      {usage.estimated_cost_usd != null && ` · ~$${usage.estimated_cost_usd.toFixed(4)}`}
                    </>
                  )}
                </TooltipContent>
              </Tooltip>
            )}
            <Button
              variant="outline"
              size="sm"
              className="gap-1.5 min-h-[44px] sm:min-h-0"
              onClick={() => setConfirmReanalyze(true)}
            >
              <Share2 className="h-3.5 w-3.5" />
              Re-analyze
            </Button>
          </div>
        </div>

        {/* Status banners */}
        {socialFailureReason && (
          <div className="border border-destructive/40 bg-destructive/10 rounded-md px-3 py-2 flex items-start gap-2">
            <AlertTriangle className="h-4 w-4 text-destructive shrink-0 mt-0.5" />
            <p className="text-xs text-destructive">Last analysis failed: {socialFailureReason}</p>
          </div>
        )}
        {cutsError && <p className="text-xs text-destructive">{cutsError}</p>}
        {cutsCreated !== null && (
          <div className="rounded-md border border-score-high/40 bg-score-high-tint px-3 py-2">
            <p className="text-xs text-score-high-fg">
              {cutsCreated} cut{cutsCreated === 1 ? "" : "s"} queued — rendering in Rendered cuts below, download when ready.
            </p>
          </div>
        )}

        {/* 2. Platform fit row (sorted by fit score descending) */}
        <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-5 gap-3">
          {sortedPlatforms.map((item) => {
            const info = getPlatformInfo(item.platform);
            const score = Math.round(item.score);
            const matched = matchedClipsPerPlatform[item.platform] ?? 0;
            const isSelected = activePlatformObj.platform === item.platform;
            return (
              <button
                key={item.platform}
                type="button"
                onClick={() => setSelectedPlatform(item.platform)}
                aria-pressed={isSelected}
                className={`text-left rounded-lg border bg-card p-3 space-y-2 transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring ${
                  isSelected
                    ? "border-selected-border ring-1 ring-selected-border/30"
                    : "border-border hover:border-foreground/30"
                }`}
              >
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2 min-w-0">
                    <PlatformIcon platform={item.platform} className="h-4 w-4" showTitle={false} />
                    <span className="text-sm font-medium text-foreground truncate">{info.label}</span>
                  </div>
                  <span className={`text-xl font-bold font-mono tabular-nums leading-none ${scoreTextClass(score)}`}>
                    {score}
                  </span>
                </div>
                <div className="h-1.5 w-full rounded-full bg-muted overflow-hidden">
                  <div
                    className={`h-full rounded-full ${scoreBarClass(score)}`}
                    style={{ width: `${Math.max(0, Math.min(100, score))}%` }}
                  />
                </div>
                <div className="text-[11px] text-muted-foreground">
                  Fit score · {matched} {matched === 1 ? "clip" : "clips"} matched
                </div>
              </button>
            );
          })}
        </div>

        {/* 3 & 4. Clips x platforms grid + Platform details panel */}
        <div className="grid grid-cols-1 xl:grid-cols-[minmax(0,1fr)_370px] gap-6 items-start">
          {/* 3. Clips x platforms grid */}
          <section className="space-y-2.5 min-w-0">
            <h3 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
              Clips &times; platforms ({clips.length})
            </h3>

            {clips.length === 0 ? (
              <div className="rounded-lg border border-border bg-card p-6 text-center space-y-2">
                <p className="text-sm text-muted-foreground">
                  No clips in the Social Plan pool yet. Run Re-analyze or send clips from the Creative tab.
                </p>
                <Button variant="outline" size="sm" className="gap-1.5" onClick={() => setConfirmReanalyze(true)}>
                  <Share2 className="h-3.5 w-3.5" />
                  Re-analyze
                </Button>
              </div>
            ) : (
              <div className="rounded-lg border border-border bg-card overflow-x-auto">
                <table className="w-full border-collapse text-left">
                  <thead>
                    <tr className="border-b border-border bg-muted/40 text-xs text-muted-foreground">
                      <th className="py-2.5 pl-3 pr-2 font-medium">Clip</th>
                      {sortedPlatforms.map((p) => {
                        const info = getPlatformInfo(p.platform);
                        return (
                          <th key={p.platform} className="py-2.5 px-2 text-center font-medium w-12">
                            <button
                              type="button"
                              onClick={() => setSelectedPlatform(p.platform)}
                              title={`Inspect ${info.label}`}
                              aria-label={`Inspect ${info.label} details`}
                              className="inline-flex items-center justify-center p-1 rounded hover:bg-muted transition-colors"
                            >
                              <PlatformIcon platform={p.platform} className="h-4 w-4" showTitle={false} />
                            </button>
                          </th>
                        );
                      })}
                      <th className="py-2.5 pl-2 pr-3 text-right font-medium w-24">Preview</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-border/70">
                    {clips.map((clip) => {
                      const included = Boolean(includedClipIds[clip.id]);
                      const dur = Math.max(0, Math.round(clip.end_time - clip.start_time));
                      const shortDur =
                        clip.short_end_time != null && clip.short_end_time < clip.end_time
                          ? Math.max(0, Math.round(clip.short_end_time - clip.start_time))
                          : null;
                      const isFromCreative = clip.source === "creative";
                      const rowMatrix = matrix[clip.id] ?? {};

                      return (
                        <tr
                          key={clip.id}
                          id={`social-clip-row-${clip.id}`}
                          className={`transition-opacity ${included ? "" : "opacity-55"}`}
                        >
                          <td className="py-3 pl-3 pr-3 align-top min-w-[260px]">
                            <div className="flex items-start gap-2.5">
                              <label className="flex items-center justify-center min-h-[44px] min-w-[44px] -m-2.5 sm:min-h-0 sm:min-w-0 sm:m-0 sm:pt-0.5 cursor-pointer shrink-0">
                                <Checkbox
                                  checked={included}
                                  onCheckedChange={() => toggleIncludeClip(clip.id)}
                                  aria-label={`Include ${clip.title}`}
                                />
                              </label>
                              <div className="min-w-0 flex-1 space-y-1">
                                <div className="flex flex-wrap items-center gap-1.5">
                                  <span className="text-sm font-medium text-foreground">{clip.title}</span>
                                  <span
                                    className={`inline-flex items-center rounded-full px-2 py-0.5 text-[11px] font-medium ${
                                      isFromCreative
                                        ? "bg-source-creative-tint text-source-creative-fg"
                                        : "bg-secondary text-secondary-foreground"
                                    }`}
                                  >
                                    {isFromCreative ? "From Creative" : "AI pick"}
                                  </span>
                                </div>
                                <div className="text-xs font-mono text-muted-foreground">
                                  {formatTcRange(clip.start_time, clip.end_time)} ({dur}s)
                                  {shortDur != null && ` · short cut ${shortDur}s`}
                                </div>
                                {clip.hook && (
                                  <p className="text-xs text-muted-foreground line-clamp-1">{clip.hook}</p>
                                )}
                              </div>
                            </div>
                          </td>

                          {sortedPlatforms.map((p) => {
                            const info = getPlatformInfo(p.platform);
                            const on = Boolean(rowMatrix[p.platform]);
                            return (
                              <td key={p.platform} className="py-3 px-1.5 text-center align-middle">
                                <div className="inline-flex items-center justify-center min-h-[44px] min-w-[44px] sm:min-h-0 sm:min-w-0">
                                  <button
                                    type="button"
                                    aria-pressed={on}
                                    aria-label={`${info.label} for ${clip.title}`}
                                    onClick={() => toggleMatrixCell(clip.id, p.platform)}
                                    className={`h-7 w-7 rounded-md inline-flex items-center justify-center transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring ${
                                      on
                                        ? "bg-primary text-primary-foreground border border-primary"
                                        : "bg-transparent border border-border text-transparent hover:border-foreground/50"
                                    }`}
                                  >
                                    <Check className="h-4 w-4" />
                                  </button>
                                </div>
                              </td>
                            );
                          })}

                          <td className="py-3 pl-2 pr-3 text-right align-middle">
                            <Button
                              type="button"
                              variant="outline"
                              size="sm"
                              className="min-h-[44px] sm:min-h-0 h-8 gap-1.5 text-xs"
                              onClick={() => setPreviewClip(clip)}
                            >
                              <Play className="h-3.5 w-3.5" />
                              Preview
                            </Button>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                  <tfoot>
                    <tr className="border-t border-border bg-muted/40 text-xs font-medium text-foreground">
                      <td className="py-2.5 pl-3 pr-3">Cuts per platform</td>
                      {sortedPlatforms.map((p) => (
                        <td key={p.platform} className="py-2.5 px-2 text-center font-mono tabular-nums">
                          {cutsPerPlatform[p.platform] ?? 0}
                        </td>
                      ))}
                      <td className="py-2.5 pl-2 pr-3 text-right font-mono tabular-nums text-muted-foreground">
                        {totalCuts} total
                      </td>
                    </tr>
                  </tfoot>
                </table>
              </div>
            )}
          </section>

          {/* 4. Platform details panel (340-400px right column; stacks below on narrow screens) */}
          <aside className="rounded-lg border border-border bg-card p-4 shadow-sm dark:shadow-none space-y-4 min-w-0">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2 min-w-0">
                <PlatformIcon platform={activePlatformObj.platform} className="h-5 w-5" showTitle={false} />
                <h3 className="text-base font-semibold text-foreground truncate">{activePlatformInfo.label}</h3>
              </div>
              <span
                className={`inline-flex items-center rounded-full px-2.5 py-0.5 text-xs font-semibold tabular-nums shrink-0 ${scorePillClass(activePlatformScore)}`}
              >
                Fit {activePlatformScore}
              </span>
            </div>

            {activePlatformObj.verdict && (
              <p className="text-sm text-muted-foreground leading-relaxed">{activePlatformObj.verdict}</p>
            )}

            {activePlatformObj.best_format && (
              <div className="space-y-1">
                <span className="text-[11px] font-medium uppercase tracking-wide text-muted-foreground">
                  Format recommendation
                </span>
                <div className="flex gap-2 text-xs text-foreground leading-relaxed">
                  <Clapperboard className="h-3.5 w-3.5 text-muted-foreground shrink-0 mt-0.5" />
                  <span>{activePlatformObj.best_format}</span>
                </div>
              </div>
            )}

            {(activeCaption || activePlatformObj.suggested_caption) && (
              <div className="rounded-md bg-muted/50 p-3 space-y-2">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-[11px] font-medium uppercase tracking-wide text-muted-foreground">
                    Suggested caption
                  </span>
                  <div className="flex items-center gap-1">
                    <Button
                      type="button"
                      size="sm"
                      variant="ghost"
                      className="h-7 px-2 text-xs gap-1"
                      onClick={() => copyText(activeCaption, `caption:${activePlatformObj.platform}`, "Caption")}
                    >
                      {copiedKey === `caption:${activePlatformObj.platform}` ? (
                        <Check className="h-3 w-3 text-score-high-fg" />
                      ) : (
                        <Copy className="h-3 w-3" />
                      )}
                      Copy
                    </Button>
                    <Button
                      type="button"
                      size="sm"
                      variant="ghost"
                      className="h-7 px-2 text-xs gap-1"
                      onClick={() =>
                        setEditingCaptionFor((cur) =>
                          cur === activePlatformObj.platform ? null : activePlatformObj.platform,
                        )
                      }
                    >
                      <Pencil className="h-3 w-3" />
                      {editingCaptionFor === activePlatformObj.platform ? "Done" : "Edit"}
                    </Button>
                  </div>
                </div>
                {editingCaptionFor === activePlatformObj.platform ? (
                  <Textarea
                    value={activeCaption}
                    onChange={(e) =>
                      setCaptionDrafts((prev) => ({ ...prev, [activePlatformObj.platform]: e.target.value }))
                    }
                    rows={4}
                    className="text-xs bg-background"
                  />
                ) : (
                  <p className="text-xs leading-relaxed whitespace-pre-wrap text-foreground">{activeCaption}</p>
                )}
              </div>
            )}

            {activePlatformObj.hashtags && activePlatformObj.hashtags.length > 0 && (
              <div className="space-y-2">
                <div className="flex items-center justify-between gap-2">
                  <span className="text-[11px] font-medium uppercase tracking-wide text-muted-foreground flex items-center gap-1">
                    <Hash className="h-3 w-3" />
                    Hashtags
                  </span>
                  <Button
                    type="button"
                    size="sm"
                    variant="ghost"
                    className="h-7 px-2 text-xs gap-1"
                    onClick={() =>
                      copyText(
                        activePlatformObj.hashtags!.map((h) => (h.startsWith("#") ? h : `#${h}`)).join(" "),
                        `tags:${activePlatformObj.platform}`,
                        "Hashtags",
                      )
                    }
                  >
                    {copiedKey === `tags:${activePlatformObj.platform}` ? (
                      <Check className="h-3 w-3 text-score-high-fg" />
                    ) : (
                      <Copy className="h-3 w-3" />
                    )}
                    Copy all
                  </Button>
                </div>
                <div className="flex flex-wrap gap-1.5">
                  {activePlatformObj.hashtags.map((h) => (
                    <span
                      key={h}
                      className="inline-flex items-center rounded-full px-2 py-0.5 text-[11px] font-medium bg-secondary text-secondary-foreground"
                    >
                      {h.startsWith("#") ? h : `#${h}`}
                    </span>
                  ))}
                </div>
              </div>
            )}

            {activeHasFullAnalysis && (
              <div className="pt-1 border-t border-border/70 space-y-2">
                <button
                  type="button"
                  onClick={() =>
                    setExpandedAnalysisFor((prev) => ({
                      ...prev,
                      [activePlatformObj.platform]: !prev[activePlatformObj.platform],
                    }))
                  }
                  className="inline-flex items-center gap-1 text-xs font-medium text-primary hover:underline min-h-[36px]"
                >
                  {activeAnalysisOpen ? (
                    <ChevronDown className="h-3.5 w-3.5" />
                  ) : (
                    <ChevronRight className="h-3.5 w-3.5" />
                  )}
                  {activeAnalysisOpen ? "Hide full analysis" : "Show full analysis"}
                </button>
                {activeAnalysisOpen && (
                  <div className="space-y-3 pt-1">
                    {activePlatformObj.strengths && activePlatformObj.strengths.length > 0 && (
                      <div className="space-y-1.5">
                        {activePlatformObj.strengths.map((str, i) => (
                          <div key={i} className="flex gap-2 text-xs text-muted-foreground leading-relaxed">
                            <ThumbsUp className="h-3.5 w-3.5 text-score-high-fg shrink-0 mt-0.5" />
                            <span>{str}</span>
                          </div>
                        ))}
                      </div>
                    )}
                    {activePlatformObj.weaknesses && activePlatformObj.weaknesses.length > 0 && (
                      <div className="space-y-1.5">
                        {activePlatformObj.weaknesses.map((str, i) => (
                          <div key={i} className="flex gap-2 text-xs text-muted-foreground leading-relaxed">
                            <ThumbsDown className="h-3.5 w-3.5 text-destructive shrink-0 mt-0.5" />
                            <span>{str}</span>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                )}
              </div>
            )}
          </aside>
        </div>

        {/* 5. Rendered cuts section below the grid */}
        {renderRenderedCutsSection()}

        {/* 6. Sticky bottom bar */}
        {clips.length > 0 && (
          <div className="sticky bottom-3 z-20 rounded-lg border border-border bg-card/95 backdrop-blur px-4 py-3 shadow-lg dark:shadow-none flex flex-wrap items-center justify-between gap-3">
            <div className="text-sm min-w-0 flex-1">
              <span className="font-semibold text-foreground tabular-nums">
                {includedWithAnyCutCount} {includedWithAnyCutCount === 1 ? "clip" : "clips"} · {totalCuts}{" "}
                {totalCuts === 1 ? "cut" : "cuts"}
              </span>
              {activePlatformNames.length > 0 && (
                <span className="text-muted-foreground">
                  {" across "}
                  {activePlatformNames.join(", ")}
                </span>
              )}
            </div>
            <div className="flex items-center gap-2 shrink-0">
              <Button
                type="button"
                variant="ghost"
                size="sm"
                className="min-h-[44px] sm:min-h-0"
                disabled={cutsPending || includedClips.length === 0}
                onClick={clearAllSelections}
              >
                Clear all
              </Button>
              <Button
                type="button"
                size="sm"
                className="gap-1.5 min-h-[44px] sm:min-h-0"
                disabled={cutsPending || totalCuts === 0}
                onClick={handleRenderCuts}
              >
                {cutsPending ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Scissors className="h-3.5 w-3.5" />}
                Render {totalCuts} {totalCuts === 1 ? "cut" : "cuts"}
              </Button>
            </div>
          </div>
        )}

        {/* Clip preview dialog */}
        <Dialog open={previewClip != null} onOpenChange={(o) => { if (!o) setPreviewClip(null); }}>
          <DialogContent className="max-w-4xl p-3">
            <DialogHeader>
              <DialogTitle className="text-sm flex items-center justify-between pr-6">
                <span className="truncate">{previewClip?.title}</span>
                {previewClip && (
                  <span className="text-xs font-mono text-muted-foreground shrink-0 ml-2">
                    {formatTcRange(previewClip.start_time, previewClip.end_time)}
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

        {/* Confirm delete render */}
        <ConfirmActionDialog
          open={confirmDeleteRender !== null}
          onOpenChange={(o) => { if (!o) setConfirmDeleteRender(null); }}
          title="Delete rendered cut?"
          description={`This permanently deletes "${confirmDeleteRender?.label || confirmDeleteRender?.filename || "this render"}" and its rendered MP4 file.`}
          confirmLabel="Delete"
          destructive
          pending={deleteRenderMutation.isPending}
          onConfirm={() => {
            if (!confirmDeleteRender) return;
            deleteRenderMutation.mutate(
              { id: confirmDeleteRender.id },
              {
                onSuccess: () => {
                  queryClient.invalidateQueries({ queryKey: getListRendersQueryKey(listParams) });
                  setConfirmDeleteRender(null);
                },
              },
            );
          }}
        />

        {/* Confirm re-analyze */}
        <ConfirmActionDialog
          open={confirmReanalyze}
          onOpenChange={setConfirmReanalyze}
          title="Re-analyze Social Plan?"
          description="This will replace the current platform scores, captions, and suggested social clips."
          confirmLabel="Re-analyze"
          onConfirm={() => {
            setConfirmReanalyze(false);
            onAnalyze(true);
          }}
        />
      </div>
    </TooltipProvider>
  );
}
