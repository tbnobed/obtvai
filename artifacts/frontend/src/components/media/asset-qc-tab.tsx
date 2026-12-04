import { useEffect, useMemo, useState } from "react";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { AlertTriangle, ArrowUpDown, BookPlus, Check, Info, Loader2, RefreshCw, Wrench } from "lucide-react";
import { useToast } from "@/hooks/use-toast";
import { AssetContextPlayer, ConfirmActionDialog, formatTimecode } from "./asset-ux-helpers";

export type QcIssueStatus = "open" | "fixed" | "intentional" | "false_positive";

export type QcData = {
  flags?: string[];
  flash_frames?: { start: number; end: number; frames: number }[];
  short_shots?: { start: number; end: number; frames: number }[];
  typos?: { time: number; word: string; suggestion?: string; context?: string }[];
  similar_shots?: { a_start: number; b_start: number; a_scene_id: string; b_scene_id: string; similarity: number }[];
  editorial_notes?: string[];
  editorial_checked_at?: string;
  black_segments?: { start: number; end: number; duration: number }[];
  max_volume_db?: number | null;
  mean_volume_db?: number | null;
  issue_statuses?: Record<string, QcIssueStatus>;
};

const QC_FLAG_LABELS: Record<string, string> = {
  flash_frames: "Flash frames",
  short_shots: "Short shots",
  typos: "Typos",
  similar_shots: "Similar shots",
  audio_clipping: "Audio clipping",
  audio_silent: "Silent audio",
  audio_low: "Low audio",
  no_audio: "No audio",
  black_frames: "Black frames",
  mostly_black: "Mostly black",
};

const SEVERITY_STYLE = {
  error: {
    badge: "bg-red-500/15 text-red-600 dark:text-red-400 border-red-500/30",
    dot: "bg-red-500",
    label: "Error",
    explain: "Broadcast defect likely visible to viewers (≤2-frame flash cuts or on-screen typos).",
  },
  warning: {
    badge: "bg-amber-500/15 text-amber-600 dark:text-amber-400 border-amber-500/30",
    dot: "bg-amber-500",
    label: "Warning",
    explain: "Review recommended — short shots (<2s), 3–4f cuts, or technical audio/black flags.",
  },
  info: {
    badge: "bg-blue-500/15 text-blue-600 dark:text-blue-400 border-blue-500/30",
    dot: "bg-blue-500",
    label: "Info",
    explain: "Editorial heads-up — adjacent shots with very similar framing.",
  },
} as const;

const STATUS_LABELS: Record<QcIssueStatus, string> = {
  open: "Open",
  fixed: "Fixed",
  intentional: "Intentional",
  false_positive: "False positive",
};

function findSceneThumb(
  scenes: { id: string; start_time: number; end_time: number; thumbnail_url?: string | null }[] | undefined,
  t: number,
): string | null {
  if (!scenes?.length) return null;
  const hit = scenes.find((s) => t >= s.start_time && t <= s.end_time) ?? scenes[0];
  return hit?.thumbnail_url ?? null;
}

function MiniClusterTimeline({
  duration,
  marks,
  colorClass,
  onSelectMark,
}: {
  duration: number;
  marks: { id: string; time: number }[];
  colorClass: string;
  onSelectMark: (id: string, time: number) => void;
}) {
  if (!marks.length || duration <= 0) return null;
  return (
    <div className="space-y-1">
      <div className="relative h-5 rounded bg-muted/70 border border-border/60 overflow-hidden">
        {marks.map((m) => {
          const left = `${Math.min(99, Math.max(0, (m.time / duration) * 100))}%`;
          return (
            <button
              key={m.id}
              type="button"
              onClick={() => onSelectMark(m.id, m.time)}
              style={{ left }}
              title={`Jump to ${formatTimecode(m.time)}`}
              className={`absolute top-0.5 bottom-0.5 w-1.5 -ml-[3px] rounded-sm ${colorClass} opacity-80 hover:opacity-100 hover:scale-y-110 transition-all`}
            />
          );
        })}
      </div>
      <div className="flex justify-between text-[10px] font-mono text-muted-foreground">
        <span>0:00</span>
        <span>{formatTimecode(duration / 2)}</span>
        <span>{formatTimecode(duration)}</span>
      </div>
    </div>
  );
}

export function AssetQcTab({
  mediaId,
  duration,
  qc,
  scenes,
  focusSection,
  onRun,
  running,
  runError,
  onRefreshAsset,
  onRefreshJobs,
}: {
  mediaId: string;
  duration: number;
  qc: QcData | null;
  scenes: { id: string; start_time: number; end_time: number; thumbnail_url?: string | null }[] | undefined;
  focusSection?: string | null;
  onRun: () => void;
  running: boolean;
  runError: string | null;
  onRefreshAsset: () => void;
  onRefreshJobs: () => void;
}) {
  const { toast } = useToast();
  const [localStatuses, setLocalStatuses] = useState<Record<string, QcIssueStatus>>({});
  const [selectedPreview, setSelectedPreview] = useState<{ time: number; title: string; subtitle?: string } | null>(null);
  const [flashSort, setFlashSort] = useState<"time" | "frames" | "status">("time");
  const [shortSort, setShortSort] = useState<"time" | "duration" | "status">("time");
  const [confirmRun, setConfirmRun] = useState(false);
  const [confirmFixEmbed, setConfirmFixEmbed] = useState(false);
  const [fixingEmbed, setFixingEmbed] = useState(false);
  const [dictBusy, setDictBusy] = useState<string | null>(null);

  useEffect(() => {
    if (!focusSection) return;
    const el = document.getElementById(`qc-section-${focusSection}`);
    if (el) el.scrollIntoView({ behavior: "smooth", block: "start" });
  }, [focusSection]);

  const statusOf = (key: string): QcIssueStatus => localStatuses[key] ?? qc?.issue_statuses?.[key] ?? "open";

  const saveStatuses = async (patch: Record<string, QcIssueStatus>) => {
    setLocalStatuses((prev) => ({ ...prev, ...patch }));
    try {
      const resp = await fetch(`/api/media/${mediaId}/qc-state`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        credentials: "include",
        body: JSON.stringify({ issue_statuses: patch }),
      });
      if (!resp.ok) throw new Error("Failed");
      onRefreshAsset();
    } catch {
      toast({ variant: "destructive", description: "Could not save QC status." });
    }
  };

  const addToDictionary = async (word: string) => {
    setDictBusy(word);
    try {
      const resp = await fetch(`/api/media/${mediaId}/qc-dictionary`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        credentials: "include",
        body: JSON.stringify({ word }),
      });
      if (!resp.ok) throw new Error("Failed");
      const data = await resp.json();
      if (data.issue_statuses) setLocalStatuses((prev) => ({ ...prev, ...data.issue_statuses }));
      onRefreshAsset();
      toast({ description: `Added “${word}” to this show's QC dictionary.` });
    } catch {
      toast({ variant: "destructive", description: "Could not update QC dictionary." });
    } finally {
      setDictBusy(null);
    }
  };

  const fixEmbeddings = async () => {
    setFixingEmbed(true);
    try {
      const resp = await fetch(`/api/media/${mediaId}/qc-fix-embeddings`, {
        method: "POST",
        credentials: "include",
      });
      if (!resp.ok) throw new Error("Failed");
      setConfirmFixEmbed(false);
      onRefreshJobs();
      toast({ description: "Queued Visual Embed followed by Editorial QC." });
    } catch {
      toast({ variant: "destructive", description: "Could not queue Visual Embed + QC." });
    } finally {
      setFixingEmbed(false);
    }
  };

  // Deduplicate exact timestamps in flash_frames and short_shots.
  const flashRows = useMemo(() => {
    const map = new Map<string, { key: string; start: number; end: number; frames: number; count: number }>();
    for (const f of qc?.flash_frames ?? []) {
      const ts = Number(f.start).toFixed(2);
      const key = `flash:${ts}`;
      const existing = map.get(key);
      if (existing) {
        existing.count += 1;
        existing.frames = Math.min(existing.frames, f.frames);
      } else {
        map.set(key, { key, start: f.start, end: f.end, frames: f.frames, count: 1 });
      }
    }
    const list = Array.from(map.values());
    list.sort((a, b) => {
      if (flashSort === "frames") return a.frames - b.frames;
      if (flashSort === "status") return statusOf(a.key).localeCompare(statusOf(b.key));
      return a.start - b.start;
    });
    return list;
  }, [qc?.flash_frames, flashSort, localStatuses, qc?.issue_statuses]);

  const shortRows = useMemo(() => {
    const map = new Map<string, { key: string; start: number; end: number; dur: number; count: number }>();
    for (const s of qc?.short_shots ?? []) {
      const ts = Number(s.start).toFixed(2);
      const key = `short:${ts}`;
      const dur = Math.max(0, s.end - s.start);
      const existing = map.get(key);
      if (existing) {
        existing.count += 1;
      } else {
        map.set(key, { key, start: s.start, end: s.end, dur, count: 1 });
      }
    }
    const list = Array.from(map.values());
    list.sort((a, b) => {
      if (shortSort === "duration") return a.dur - b.dur;
      if (shortSort === "status") return statusOf(a.key).localeCompare(statusOf(b.key));
      return a.start - b.start;
    });
    return list;
  }, [qc?.short_shots, shortSort, localStatuses, qc?.issue_statuses]);

  const typoRows = useMemo(
    () =>
      (qc?.typos ?? []).map((t) => ({
        ...t,
        key: `typo:${Number(t.time).toFixed(2)}:${t.word.toLowerCase()}`,
      })),
    [qc?.typos],
  );

  const similarRows = useMemo(
    () =>
      (qc?.similar_shots ?? []).map((p) => ({
        ...p,
        key: `sim:${Number(p.a_start).toFixed(2)}:${Number(p.b_start).toFixed(2)}`,
      })),
    [qc?.similar_shots],
  );

  const allKeys = useMemo(
    () => [
      ...flashRows.map((r) => r.key),
      ...shortRows.map((r) => r.key),
      ...typoRows.map((r) => r.key),
      ...similarRows.map((r) => r.key),
    ],
    [flashRows, shortRows, typoRows, similarRows],
  );
  const reviewedCount = useMemo(
    () => allKeys.filter((k) => statusOf(k) !== "open").length,
    [allKeys, localStatuses, qc?.issue_statuses],
  );

  const thumbById = useMemo(() => new Map((scenes ?? []).map((s) => [s.id, s.thumbnail_url])), [scenes]);
  const techFlags = (qc?.flags ?? []).filter((f) => !["flash_frames", "short_shots", "typos", "similar_shots"].includes(f));
  const checked = !!qc?.editorial_checked_at;
  const hasSevereFlash = flashRows.some((r) => r.frames <= 2);

  const bulkMark = (keys: string[], status: QcIssueStatus) => {
    const patch: Record<string, QcIssueStatus> = {};
    for (const k of keys) patch[k] = status;
    saveStatuses(patch);
  };

  return (
    <div className="grid grid-cols-1 lg:grid-cols-12 gap-5 items-start">
      <div className="lg:col-span-7 space-y-4 min-w-0">
        {/* Top bar + review progress */}
        <div className="flex flex-wrap items-center justify-between gap-2 pb-3 border-b border-border">
          <div className="flex flex-wrap items-center gap-2">
            <Button size="sm" variant="outline" disabled={running} onClick={() => setConfirmRun(true)} data-testid="button-run-qc">
              {running ? <Loader2 className="w-3.5 h-3.5 animate-spin mr-1.5" /> : <RefreshCw className="w-3.5 h-3.5 mr-1.5" />}
              {running ? "QC running…" : "Run QC checks"}
            </Button>
            {qc?.editorial_checked_at && (
              <span className="text-xs text-muted-foreground">
                Last checked {new Date(qc.editorial_checked_at).toLocaleString()}
              </span>
            )}
            {runError && <span className="text-xs text-destructive">{runError}</span>}
          </div>
          {allKeys.length > 0 && (
            <Badge variant="outline" className="text-xs font-mono">
              {reviewedCount} of {allKeys.length} reviewed
            </Badge>
          )}
        </div>

        {/* Severity legend */}
        <div className="grid grid-cols-1 sm:grid-cols-3 gap-2 text-[11px]">
          {(["error", "warning", "info"] as const).map((lvl) => (
            <div key={lvl} className="rounded-md border border-border/70 bg-card/40 px-2.5 py-2 space-y-0.5">
              <Badge variant="outline" className={`text-[10px] ${SEVERITY_STYLE[lvl].badge}`}>
                {SEVERITY_STYLE[lvl].label}
              </Badge>
              <p className="text-muted-foreground leading-snug">{SEVERITY_STYLE[lvl].explain}</p>
            </div>
          ))}
        </div>

        {/* Editorial notes (including missing visual embeddings warning with Fix & re-run) */}
        {(qc?.editorial_notes ?? []).map((n, i) => {
          const isMissingEmbed = /visual embedding/i.test(n);
          return (
            <div key={i} className="rounded-md border border-amber-500/30 bg-amber-500/10 px-3 py-2 flex items-center justify-between gap-3">
              <p className="text-xs text-amber-600 dark:text-amber-300 flex items-center gap-1.5">
                <AlertTriangle className="w-3.5 h-3.5 shrink-0" /> {n}
              </p>
              {isMissingEmbed && (
                <Button size="sm" variant="outline" className="h-7 text-xs gap-1.5 shrink-0" onClick={() => setConfirmFixEmbed(true)} disabled={fixingEmbed}>
                  <Wrench className="h-3 w-3" />
                  Fix &amp; re-run
                </Button>
              )}
            </div>
          );
        })}

        {/* Flash frames */}
        <section id="qc-section-flash_frames" className="rounded-lg border border-border bg-card/40 p-3.5 space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <span className="text-sm font-semibold">Flash frames</span>
              <Badge variant="outline" className={`text-[10px] ${flashRows.length ? (hasSevereFlash ? SEVERITY_STYLE.error.badge : SEVERITY_STYLE.warning.badge) : "bg-emerald-500/15 text-emerald-600 dark:text-emerald-400 border-emerald-500/30"}`}>
                {checked ? (flashRows.length > 0 ? `${hasSevereFlash ? "Error" : "Warning"} · ${flashRows.length}` : "Pass") : "—"}
              </Badge>
            </div>
            {flashRows.length > 0 && (
              <div className="flex items-center gap-1.5">
                <Button size="sm" variant="ghost" className="h-7 text-[11px]" onClick={() => bulkMark(flashRows.map((r) => r.key), "intentional")}>
                  Mark all intentional
                </Button>
                <Button size="sm" variant="ghost" className="h-7 text-[11px]" onClick={() => bulkMark(flashRows.map((r) => r.key), "false_positive")}>
                  All false positive
                </Button>
              </div>
            )}
          </div>
          {flashRows.length > 0 && (
            <>
              <MiniClusterTimeline
                duration={duration}
                marks={flashRows.map((r) => ({ id: r.key, time: r.start }))}
                colorClass={hasSevereFlash ? "bg-red-500" : "bg-amber-500"}
                onSelectMark={(k, t) => {
                  setSelectedPreview({ time: Math.max(0, t - 0.5), title: "Flash frame", subtitle: `At ${formatTimecode(t)}` });
                  document.getElementById(`qc-row-${k}`)?.scrollIntoView({ behavior: "smooth", block: "center" });
                }}
              />
              <div className="max-h-72 overflow-y-auto rounded border border-border/70">
                <table className="w-full text-xs">
                  <thead className="bg-muted/50 sticky top-0 text-[11px] text-muted-foreground">
                    <tr>
                      <th className="text-left p-2 w-20">Frame</th>
                      <th className="text-left p-2">
                        <button type="button" className="inline-flex items-center gap-1 hover:text-foreground" onClick={() => setFlashSort("time")}>
                          Timestamp <ArrowUpDown className="h-3 w-3" />
                        </button>
                      </th>
                      <th className="text-left p-2">
                        <button type="button" className="inline-flex items-center gap-1 hover:text-foreground" onClick={() => setFlashSort("frames")}>
                          Frames <ArrowUpDown className="h-3 w-3" />
                        </button>
                      </th>
                      <th className="text-left p-2">
                        <button type="button" className="inline-flex items-center gap-1 hover:text-foreground" onClick={() => setFlashSort("status")}>
                          Status <ArrowUpDown className="h-3 w-3" />
                        </button>
                      </th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-border/50">
                    {flashRows.map((r) => {
                      const thumb = findSceneThumb(scenes, r.start);
                      const st = statusOf(r.key);
                      return (
                        <tr id={`qc-row-${r.key}`} key={r.key} className="hover:bg-muted/30">
                          <td className="p-1.5">
                            <button
                              type="button"
                              onClick={() => setSelectedPreview({ time: Math.max(0, r.start - 0.5), title: `Flash frame (${r.frames}f)`, subtitle: `Cut at ${formatTimecode(r.start)}` })}
                              className="w-16 aspect-video rounded bg-muted overflow-hidden block"
                            >
                              {thumb && <img src={`/api/thumbnails/${thumb}`} alt="" className="w-full h-full object-cover" />}
                            </button>
                          </td>
                          <td className="p-2 font-mono">
                            <button
                              type="button"
                              onClick={() => setSelectedPreview({ time: Math.max(0, r.start - 0.5), title: `Flash frame (${r.frames}f)`, subtitle: `Cut at ${formatTimecode(r.start)}` })}
                              className="text-primary hover:underline"
                            >
                              {formatTimecode(r.start)}
                            </button>
                            {r.count > 1 && <span className="ml-1 text-[10px] text-muted-foreground">×{r.count}</span>}
                          </td>
                          <td className="p-2">
                            <Badge variant="outline" className={`text-[10px] ${r.frames <= 2 ? SEVERITY_STYLE.error.badge : SEVERITY_STYLE.warning.badge}`}>
                              {r.frames}f
                            </Badge>
                          </td>
                          <td className="p-2">
                            <Select value={st} onValueChange={(v) => saveStatuses({ [r.key]: v as QcIssueStatus })}>
                              <SelectTrigger className="h-7 w-32 text-[11px]"><SelectValue /></SelectTrigger>
                              <SelectContent>
                                {(Object.keys(STATUS_LABELS) as QcIssueStatus[]).map((k) => (
                                  <SelectItem key={k} value={k}>{STATUS_LABELS[k]}</SelectItem>
                                ))}
                              </SelectContent>
                            </Select>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </>
          )}
        </section>

        {/* Short shots */}
        <section id="qc-section-short_shots" className="rounded-lg border border-border bg-card/40 p-3.5 space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <span className="text-sm font-semibold">Short shots</span>
              <Badge variant="outline" className={`text-[10px] ${shortRows.length ? SEVERITY_STYLE.warning.badge : "bg-emerald-500/15 text-emerald-600 dark:text-emerald-400 border-emerald-500/30"}`}>
                {checked ? (shortRows.length > 0 ? `Warning · ${shortRows.length}` : "Pass") : "—"}
              </Badge>
            </div>
            {shortRows.length > 0 && (
              <div className="flex items-center gap-1.5">
                <Button size="sm" variant="ghost" className="h-7 text-[11px]" onClick={() => bulkMark(shortRows.map((r) => r.key), "intentional")}>
                  Mark all intentional
                </Button>
              </div>
            )}
          </div>
          {shortRows.length > 0 && (
            <>
              <MiniClusterTimeline
                duration={duration}
                marks={shortRows.map((r) => ({ id: r.key, time: r.start }))}
                colorClass="bg-amber-500"
                onSelectMark={(k, t) => {
                  setSelectedPreview({ time: Math.max(0, t - 0.5), title: "Short shot", subtitle: `At ${formatTimecode(t)}` });
                  document.getElementById(`qc-row-${k}`)?.scrollIntoView({ behavior: "smooth", block: "center" });
                }}
              />
              <div className="max-h-72 overflow-y-auto rounded border border-border/70">
                <table className="w-full text-xs">
                  <thead className="bg-muted/50 sticky top-0 text-[11px] text-muted-foreground">
                    <tr>
                      <th className="text-left p-2 w-20">Frame</th>
                      <th className="text-left p-2">
                        <button type="button" className="inline-flex items-center gap-1 hover:text-foreground" onClick={() => setShortSort("time")}>
                          Timestamp <ArrowUpDown className="h-3 w-3" />
                        </button>
                      </th>
                      <th className="text-left p-2">
                        <button type="button" className="inline-flex items-center gap-1 hover:text-foreground" onClick={() => setShortSort("duration")}>
                          Duration <ArrowUpDown className="h-3 w-3" />
                        </button>
                      </th>
                      <th className="text-left p-2">
                        <button type="button" className="inline-flex items-center gap-1 hover:text-foreground" onClick={() => setShortSort("status")}>
                          Status <ArrowUpDown className="h-3 w-3" />
                        </button>
                      </th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-border/50">
                    {shortRows.map((r) => {
                      const thumb = findSceneThumb(scenes, r.start);
                      const st = statusOf(r.key);
                      return (
                        <tr id={`qc-row-${r.key}`} key={r.key} className="hover:bg-muted/30">
                          <td className="p-1.5">
                            <button
                              type="button"
                              onClick={() => setSelectedPreview({ time: Math.max(0, r.start - 0.5), title: `Short shot (${r.dur.toFixed(2)}s)`, subtitle: `At ${formatTimecode(r.start)}` })}
                              className="w-16 aspect-video rounded bg-muted overflow-hidden block"
                            >
                              {thumb && <img src={`/api/thumbnails/${thumb}`} alt="" className="w-full h-full object-cover" />}
                            </button>
                          </td>
                          <td className="p-2 font-mono">
                            <button
                              type="button"
                              onClick={() => setSelectedPreview({ time: Math.max(0, r.start - 0.5), title: `Short shot (${r.dur.toFixed(2)}s)`, subtitle: `At ${formatTimecode(r.start)}` })}
                              className="text-primary hover:underline"
                            >
                              {formatTimecode(r.start)}
                            </button>
                            {r.count > 1 && <span className="ml-1 text-[10px] text-muted-foreground">×{r.count}</span>}
                          </td>
                          <td className="p-2 font-mono">{r.dur.toFixed(2)}s</td>
                          <td className="p-2">
                            <Select value={st} onValueChange={(v) => saveStatuses({ [r.key]: v as QcIssueStatus })}>
                              <SelectTrigger className="h-7 w-32 text-[11px]"><SelectValue /></SelectTrigger>
                              <SelectContent>
                                {(Object.keys(STATUS_LABELS) as QcIssueStatus[]).map((k) => (
                                  <SelectItem key={k} value={k}>{STATUS_LABELS[k]}</SelectItem>
                                ))}
                              </SelectContent>
                            </Select>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </>
          )}
        </section>

        {/* Typos */}
        <section id="qc-section-typos" className="rounded-lg border border-border bg-card/40 p-3.5 space-y-2.5">
          <div className="flex items-center gap-2">
            <span className="text-sm font-semibold">Typos</span>
            <Badge variant="outline" className={`text-[10px] ${typoRows.length ? SEVERITY_STYLE.error.badge : "bg-emerald-500/15 text-emerald-600 dark:text-emerald-400 border-emerald-500/30"}`}>
              {checked ? (typoRows.length > 0 ? `Error · ${typoRows.length}` : "Pass") : "—"}
            </Badge>
          </div>
          {typoRows.length > 0 && (
            <div className="divide-y divide-border/50">
              {typoRows.map((t) => {
                const st = statusOf(t.key);
                return (
                  <div key={t.key} className={`py-2.5 flex flex-wrap items-start justify-between gap-2 ${st !== "open" ? "opacity-60" : ""}`}>
                    <div className="flex items-start gap-2 text-xs min-w-0">
                      <button
                        type="button"
                        onClick={() => setSelectedPreview({ time: t.time, title: `Typo: “${t.word}”`, subtitle: t.context })}
                        className="font-mono text-primary hover:underline shrink-0"
                      >
                        {formatTimecode(t.time)}
                      </button>
                      <div className="min-w-0">
                        <span className="text-red-600 dark:text-red-400 font-medium">{t.word}</span>
                        {t.suggestion && <span className="text-muted-foreground"> → {t.suggestion}</span>}
                        {t.context && <p className="text-muted-foreground truncate max-w-md">“{t.context}”</p>}
                      </div>
                    </div>
                    <div className="flex items-center gap-1 shrink-0">
                      <Button size="sm" variant="ghost" className="h-6 px-2 text-[11px]" onClick={() => saveStatuses({ [t.key]: "intentional" })}>
                        Ignore
                      </Button>
                      <Button size="sm" variant="ghost" className="h-6 px-2 text-[11px]" onClick={() => saveStatuses({ [t.key]: "false_positive" })}>
                        Mark false positive
                      </Button>
                      <Button
                        size="sm"
                        variant="outline"
                        className="h-6 px-2 text-[11px] gap-1"
                        disabled={dictBusy === t.word}
                        onClick={() => addToDictionary(t.word)}
                        title="Skip this word in future QC runs for this show"
                      >
                        {dictBusy === t.word ? <Loader2 className="h-3 w-3 animate-spin" /> : <BookPlus className="h-3 w-3" />}
                        Add to dictionary
                      </Button>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </section>

        {/* Similar adjacent shots */}
        <section id="qc-section-similar_shots" className="rounded-lg border border-border bg-card/40 p-3.5 space-y-2.5">
          <div className="flex items-center gap-2">
            <span className="text-sm font-semibold">Similar adjacent shots</span>
            <Badge variant="outline" className={`text-[10px] ${similarRows.length ? SEVERITY_STYLE.info.badge : "bg-emerald-500/15 text-emerald-600 dark:text-emerald-400 border-emerald-500/30"}`}>
              {checked ? (similarRows.length > 0 ? `Info · ${similarRows.length}` : "Pass") : "—"}
            </Badge>
          </div>
          {similarRows.length > 0 && (
            <div className="space-y-2">
              {similarRows.map((p) => {
                const st = statusOf(p.key);
                return (
                  <div key={p.key} className="flex flex-wrap items-center justify-between gap-2 rounded border border-border/60 p-2">
                    <div className="flex items-center gap-2">
                      {[{ id: p.a_scene_id, t: p.a_start }, { id: p.b_scene_id, t: p.b_start }].map((sc, j) => (
                        <button
                          key={j}
                          type="button"
                          onClick={() => setSelectedPreview({ time: sc.t, title: `Similar shot (${Math.round(p.similarity * 100)}%)`, subtitle: `At ${formatTimecode(sc.t)}` })}
                          className="relative w-24 aspect-video bg-muted rounded overflow-hidden shrink-0"
                        >
                          {thumbById.get(sc.id) && (
                            <img src={`/api/thumbnails/${thumbById.get(sc.id)}`} alt="" className="w-full h-full object-cover" />
                          )}
                          <span className="absolute bottom-0.5 right-0.5 bg-black/80 px-1 rounded text-[10px] text-white font-mono">
                            {formatTimecode(sc.t)}
                          </span>
                        </button>
                      ))}
                      <span className="text-xs text-muted-foreground">{Math.round(p.similarity * 100)}% similar</span>
                    </div>
                    <Select value={st} onValueChange={(v) => saveStatuses({ [p.key]: v as QcIssueStatus })}>
                      <SelectTrigger className="h-7 w-32 text-[11px]"><SelectValue /></SelectTrigger>
                      <SelectContent>
                        {(Object.keys(STATUS_LABELS) as QcIssueStatus[]).map((k) => (
                          <SelectItem key={k} value={k}>{STATUS_LABELS[k]}</SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  </div>
                );
              })}
            </div>
          )}
        </section>

        {/* Technical checks (black frames, audio) */}
        <section id="qc-section-black_frames" className="rounded-lg border border-border bg-card/40 p-3.5 space-y-2">
          <div className="flex items-center gap-2">
            <span className="text-sm font-semibold">Technical checks</span>
            <Badge variant="outline" className={`text-[10px] ${techFlags.length ? SEVERITY_STYLE.warning.badge : "bg-emerald-500/15 text-emerald-600 dark:text-emerald-400 border-emerald-500/30"}`}>
              {techFlags.length > 0 ? `Warning · ${techFlags.length}` : "Pass"}
            </Badge>
          </div>
          {techFlags.length > 0 && (
            <div className="flex flex-wrap gap-1.5">
              {techFlags.map((f) => (
                <Badge key={f} variant="outline" className={SEVERITY_STYLE.warning.badge}>
                  {QC_FLAG_LABELS[f] ?? f}
                </Badge>
              ))}
            </div>
          )}
          {(qc?.black_segments?.length ?? 0) > 0 && (
            <div className="flex flex-wrap gap-1.5 pt-1">
              {qc!.black_segments!.map((b, i) => (
                <button
                  key={i}
                  type="button"
                  onClick={() => setSelectedPreview({ time: b.start, title: `Black segment (${b.duration.toFixed(1)}s)`, subtitle: `${formatTimecode(b.start)}–${formatTimecode(b.end)}` })}
                  className="text-xs font-mono px-2 py-0.5 rounded bg-muted hover:bg-accent text-primary"
                >
                  {formatTimecode(b.start)} · {b.duration.toFixed(1)}s
                </button>
              ))}
            </div>
          )}
        </section>
      </div>

      {/* Right-side context preview panel */}
      <div className="lg:col-span-5 lg:sticky lg:top-4 space-y-3">
        <AssetContextPlayer
          mediaId={mediaId}
          time={selectedPreview?.time ?? null}
          title={selectedPreview?.title}
          subtitle={selectedPreview?.subtitle}
          emptyLabel="Click any QC timestamp or thumbnail on the left to inspect it inline."
        />
      </div>

      <ConfirmActionDialog
        open={confirmRun}
        onOpenChange={setConfirmRun}
        title="Run Editorial QC checks?"
        description="This will re-scan flash frames, short shots, on-screen typos, and similar adjacent shots."
        confirmLabel="Run QC"
        onConfirm={() => {
          setConfirmRun(false);
          onRun();
        }}
      />

      <ConfirmActionDialog
        open={confirmFixEmbed}
        onOpenChange={setConfirmFixEmbed}
        title="Fix missing embeddings & re-run QC?"
        description="This will queue Visual Embeddings for missing scenes and then re-run Editorial QC."
        confirmLabel="Fix & re-run"
        pending={fixingEmbed}
        onConfirm={fixEmbeddings}
      />
    </div>
  );
}
