import { useMemo, useState } from "react";
import type { ProcessingJob, RunStageInputJobType } from "@workspace/api-client-react";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { AlertTriangle, ChevronDown, ChevronRight, MoreHorizontal, RefreshCw, ArrowDown } from "lucide-react";
import {
  ConfirmActionDialog,
  PIPELINE_STAGE_DEPTH,
  PIPELINE_STAGE_DOWNSTREAM,
  PIPELINE_STAGE_LABELS,
  PIPELINE_STAGE_ORDER,
  StatusPill,
} from "./asset-ux-helpers";

function fmtDuration(start?: string | null, end?: string | null): string {
  if (!start) return "—";
  const s = new Date(start).getTime();
  const e = end ? new Date(end).getTime() : Date.now();
  const sec = Math.max(0, Math.round((e - s) / 1000));
  if (sec < 60) return `${sec}s`;
  const m = Math.floor(sec / 60);
  const r = sec % 60;
  return `${m}m ${r}s`;
}

export function AssetJobsTab({
  jobs,
  onRunStage,
  onRetryJob,
  busyStage,
}: {
  jobs: ProcessingJob[] | undefined;
  onRunStage: (stage: RunStageInputJobType) => void;
  onRetryJob: (jobId: string) => void;
  busyStage: string | null;
}) {
  const [selectedStage, setSelectedStage] = useState<string | null>(null);
  const [expandedHistory, setExpandedHistory] = useState<Record<string, boolean>>({});
  const [expandedErrors, setExpandedErrors] = useState<Record<string, boolean>>({});
  const [confirmRerun, setConfirmRerun] = useState<{ stage: string; jobId?: string } | null>(null);

  // Group jobs by stage, newest first.
  const grouped = useMemo(() => {
    const map = new Map<string, ProcessingJob[]>();
    for (const j of jobs ?? []) {
      const list = map.get(j.job_type) ?? [];
      list.push(j);
      map.set(j.job_type, list);
    }
    for (const list of map.values()) {
      list.sort((a, b) => new Date(b.created_at).getTime() - new Date(a.created_at).getTime());
    }
    return map;
  }, [jobs]);

  const orderedStages = useMemo(() => {
    const known = new Set<string>(PIPELINE_STAGE_ORDER);
    const extras = Array.from(grouped.keys()).filter((k) => !known.has(k));
    const all = [...PIPELINE_STAGE_ORDER, ...extras];
    // Pin failed stages to the top while preserving pipeline order within each group.
    const failed: string[] = [];
    const rest: string[] = [];
    for (const stage of all) {
      const latest = grouped.get(stage)?.[0];
      if (latest && (latest.status === "error" || latest.status === "failed")) {
        failed.push(stage);
      } else {
        rest.push(stage);
      }
    }
    return { failed, rest };
  }, [grouped]);

  const selectedRuns = selectedStage ? (grouped.get(selectedStage) ?? []) : [];
  const selectedLatest = selectedRuns[0] ?? null;

  const renderStageRow = (stage: string, idx: number, isPinnedFailed: boolean) => {
    const runs = grouped.get(stage) ?? [];
    const latest = runs[0] ?? null;
    const history = runs.slice(1);
    const depth = isPinnedFailed ? 0 : (PIPELINE_STAGE_DEPTH[stage] ?? 0);
    const isFailed = latest?.status === "error" || latest?.status === "failed";
    const isSelected = selectedStage === stage;
    const label = PIPELINE_STAGE_LABELS[stage] ?? stage;

    return (
      <div key={stage} className="space-y-1">
        {!isPinnedFailed && idx > 0 && (
          <div className="pl-3 flex items-center text-muted-foreground/40">
            <ArrowDown className="h-3 w-3" />
          </div>
        )}
        <div
          style={{ marginLeft: `${depth * 14}px` }}
          onClick={() => setSelectedStage(stage)}
          className={`rounded-lg border p-3 cursor-pointer transition-colors ${
            isFailed
              ? "border-red-500/40 bg-red-500/5 hover:bg-red-500/10"
              : isSelected
                ? "border-primary bg-primary/5"
                : "border-border bg-card/40 hover:bg-muted/30"
          }`}
        >
          <div className="flex items-center justify-between gap-2">
            <div className="min-w-0 flex items-center gap-2">
              <span className="text-sm font-medium truncate">{label}</span>
              <span className="text-[10px] font-mono text-muted-foreground">{stage}</span>
            </div>
            <div className="flex items-center gap-2 shrink-0">
              {latest ? (
                <StatusPill
                  status={latest.status}
                  label={latest.status === "needs_review" ? "Needs review" : latest.status}
                />
              ) : (
                <Badge variant="outline" className="text-[10px] text-muted-foreground">Not run</Badge>
              )}
              <DropdownMenu>
                <DropdownMenuTrigger asChild>
                  <Button
                    type="button"
                    size="icon"
                    variant="ghost"
                    className="h-7 w-7"
                    aria-label={`Actions for ${label}`}
                    onClick={(e) => e.stopPropagation()}
                  >
                    <MoreHorizontal className="h-4 w-4" />
                  </Button>
                </DropdownMenuTrigger>
                <DropdownMenuContent align="end">
                  <DropdownMenuItem
                    disabled={busyStage === stage}
                    onSelect={(e) => {
                      e.stopPropagation();
                      setConfirmRerun({ stage, jobId: latest?.id });
                    }}
                  >
                    <RefreshCw className="h-3.5 w-3.5 mr-2" />
                    {latest ? "Rerun stage" : "Run stage"}
                  </DropdownMenuItem>
                </DropdownMenuContent>
              </DropdownMenu>
            </div>
          </div>

          {latest && (
            <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-0.5 text-[11px] text-muted-foreground">
              <span>Started {new Date(latest.started_at || latest.created_at).toLocaleString()}</span>
              <span>Duration: {fmtDuration(latest.started_at || latest.created_at, latest.finished_at)}</span>
              {history.length > 0 && (
                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation();
                    setExpandedHistory((p) => ({ ...p, [stage]: !p[stage] }));
                  }}
                  className="inline-flex items-center gap-0.5 text-primary hover:underline"
                >
                  {expandedHistory[stage] ? <ChevronDown className="h-3 w-3" /> : <ChevronRight className="h-3 w-3" />}
                  History ({history.length})
                </button>
              )}
            </div>
          )}

          {isFailed && latest?.error_message && (
            <div className="mt-2">
              <button
                type="button"
                onClick={(e) => {
                  e.stopPropagation();
                  setExpandedErrors((p) => ({ ...p, [stage]: !p[stage] }));
                }}
                className="inline-flex items-center gap-1 text-xs text-red-600 dark:text-red-400 hover:underline"
              >
                <AlertTriangle className="h-3.5 w-3.5" />
                {expandedErrors[stage] ? "Hide error log" : "Show error log"}
              </button>
              {expandedErrors[stage] && (
                <pre className="mt-1.5 rounded bg-black/80 text-red-200 p-2 text-[11px] font-mono whitespace-pre-wrap break-all max-h-40 overflow-y-auto">
                  {latest.error_message}
                </pre>
              )}
            </div>
          )}

          {expandedHistory[stage] && history.length > 0 && (
            <div className="mt-2 pt-2 border-t border-border/60 space-y-1">
              {history.map((h) => (
                <div key={h.id} className="flex items-center justify-between text-[11px] text-muted-foreground">
                  <span>{new Date(h.created_at).toLocaleString()} · {fmtDuration(h.started_at || h.created_at, h.finished_at)}</span>
                  <StatusPill status={h.status} />
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    );
  };

  const downstreamForConfirm = confirmRerun ? (PIPELINE_STAGE_DOWNSTREAM[confirmRerun.stage] ?? []) : [];

  return (
    <div className="grid grid-cols-1 lg:grid-cols-12 gap-5 items-start">
      <div className="lg:col-span-7 space-y-3 min-w-0">
        {orderedStages.failed.length > 0 && (
          <div className="space-y-2 pb-3 border-b border-red-500/30">
            <h3 className="text-xs font-semibold uppercase tracking-wide text-red-600 dark:text-red-400 flex items-center gap-1.5">
              <AlertTriangle className="h-3.5 w-3.5" />
              Failed stages ({orderedStages.failed.length})
            </h3>
            {orderedStages.failed.map((s, i) => renderStageRow(s, i, true))}
          </div>
        )}

        <div className="space-y-1">
          {orderedStages.rest.map((s, i) => renderStageRow(s, i, false))}
        </div>
      </div>

      {/* Right-side stage detail / logs context panel */}
      <div className="lg:col-span-5 lg:sticky lg:top-4">
        <div className="rounded-lg border border-border bg-card/50 p-4 space-y-3">
          {selectedStage ? (
            <>
              <div className="flex items-center justify-between gap-2">
                <div>
                  <h3 className="text-sm font-semibold">{PIPELINE_STAGE_LABELS[selectedStage] ?? selectedStage}</h3>
                  <p className="text-[11px] font-mono text-muted-foreground">{selectedStage}</p>
                </div>
                {selectedLatest && <StatusPill status={selectedLatest.status} />}
              </div>
              {(PIPELINE_STAGE_DOWNSTREAM[selectedStage]?.length ?? 0) > 0 && (
                <div className="text-xs text-muted-foreground">
                  <span className="font-medium text-foreground">Downstream stages: </span>
                  {PIPELINE_STAGE_DOWNSTREAM[selectedStage].join(", ")}
                </div>
              )}
              {selectedLatest ? (
                <div className="space-y-2 text-xs">
                  <div className="grid grid-cols-2 gap-2 text-muted-foreground">
                    <div>Created: <span className="text-foreground">{new Date(selectedLatest.created_at).toLocaleString()}</span></div>
                    <div>Duration: <span className="text-foreground">{fmtDuration(selectedLatest.started_at || selectedLatest.created_at, selectedLatest.finished_at)}</span></div>
                  </div>
                  {selectedLatest.error_message && (
                    <pre className="rounded bg-black/80 text-red-200 p-2.5 text-[11px] font-mono whitespace-pre-wrap break-all max-h-48 overflow-y-auto">
                      {selectedLatest.error_message}
                    </pre>
                  )}
                  {(selectedLatest.logs?.length ?? 0) > 0 && (
                    <div className="space-y-1">
                      <span className="text-[11px] font-medium text-muted-foreground">Stage logs</span>
                      <pre className="rounded bg-muted/60 p-2.5 text-[11px] font-mono whitespace-pre-wrap max-h-64 overflow-y-auto">
                        {selectedLatest.logs!.join("\n")}
                      </pre>
                    </div>
                  )}
                </div>
              ) : (
                <p className="text-xs text-muted-foreground">This stage has not run on this asset yet. Use its ⋯ menu to run it.</p>
              )}
            </>
          ) : (
            <p className="text-xs text-muted-foreground py-8 text-center">
              Select any pipeline stage on the left to inspect its run details, dependencies, and logs.
            </p>
          )}
        </div>
      </div>

      <ConfirmActionDialog
        open={confirmRerun !== null}
        onOpenChange={(o) => { if (!o) setConfirmRerun(null); }}
        title={`Rerun ${confirmRerun ? (PIPELINE_STAGE_LABELS[confirmRerun.stage] ?? confirmRerun.stage) : ""}?`}
        description={
          <div className="space-y-2">
            <p>This will re-run the selected stage on this asset.</p>
            {downstreamForConfirm.length > 0 && (
              <p className="text-amber-600 dark:text-amber-400 font-medium">
                This will also re-run: {downstreamForConfirm.join(", ")}.
              </p>
            )}
          </div>
        }
        confirmLabel="Rerun"
        onConfirm={() => {
          if (!confirmRerun) return;
          const { stage, jobId } = confirmRerun;
          setConfirmRerun(null);
          if (jobId) {
            onRetryJob(jobId);
          } else {
            onRunStage(stage as RunStageInputJobType);
          }
        }}
      />
    </div>
  );
}
