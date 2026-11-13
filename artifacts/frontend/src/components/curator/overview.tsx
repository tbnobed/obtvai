import { useRef } from "react";
import { useQueryClient } from "@tanstack/react-query";
import {
  getGetCuratorIngestOverviewQueryKey, usePauseCuratorRunner, useResumeCuratorRunner,
} from "@workspace/api-client-react";
import type { CuratorIngestOverview } from "@workspace/api-client-react";
import { useToast } from "@/hooks/use-toast";
import { Button } from "@/components/ui/button";
import { Loader2, Pause, Play } from "lucide-react";
import { ago, errText, sum, tone, when } from "./utils";

/* ---------- Runner state banner ---------- */
function RunnerBanner({ o }: { o: CuratorIngestOverview }) {
  const client = useQueryClient();
  const { toast } = useToast();
  const lock = useRef(false);
  const inv = () => client.invalidateQueries({ queryKey: getGetCuratorIngestOverviewQueryKey() });
  const opts = (verb: string) => ({
    mutation: {
      onSuccess: (r: { note: string }) => { toast({ title: `Runner ${verb}`, description: r.note }); void inv(); },
      onError: (e: unknown) => toast({ title: `Could not ${verb === "paused" ? "pause" : "resume"} runner`, description: errText(e), variant: "destructive" }),
      onSettled: () => { lock.current = false; },
    },
  });
  const pause = usePauseCuratorRunner(opts("paused"));
  const resume = useResumeCuratorRunner(opts("resumed"));
  const busy = pause.isPending || resume.isPending;
  const act = (kind: "pause" | "resume") => {
    if (lock.current || busy) return;
    const msg = kind === "pause"
      ? "Pause admission? No new assets will be admitted. Tasks already queued or running will continue to drain."
      : "Resume admission? This clears the pause flag only. It does not start a stopped runner service.";
    if (!window.confirm(msg)) return;
    lock.current = true;
    (kind === "pause" ? pause : resume).mutate();
  };

  const stale = !o.heartbeat_fresh;
  const label = stale ? "Heartbeat stale" : o.paused ? "Paused" : o.runner_state;
  const cls = stale ? "border-destructive/60 bg-destructive/10" : o.paused ? "border-chart-3/60 bg-chart-3/10" : "border-border bg-card";
  return (
    <section className={`rounded-md border ${cls} p-4`} data-testid="status-runner">
      <div className="flex flex-wrap items-start gap-4">
        <div className="flex-1 min-w-[220px]">
          <div className="flex items-center gap-2">
            <span className={`h-2.5 w-2.5 rounded-full ${stale ? "bg-destructive" : o.paused ? "bg-chart-3" : "bg-chart-2"}`} />
            <span className="text-xs uppercase tracking-wider text-muted-foreground">Managed runner</span>
          </div>
          <div className={`text-xl font-semibold mt-1 ${stale ? "text-destructive" : ""}`} data-testid="text-runner-state">{label}</div>
          <p className="text-xs text-muted-foreground mt-1">
            {stale
              ? `No fresh heartbeat (last ${ago(o.heartbeat_at)}). The service may be stopped; reported state "${o.runner_state}" is not current.`
              : `Last heartbeat ${ago(o.heartbeat_at)} · reported state "${o.runner_state}"`}
            {o.max_inflight != null && ` · max inflight ${o.max_inflight}`}
          </p>
        </div>
        <div className="flex gap-2">
          {o.paused ? (
            <Button size="sm" data-testid="button-resume-runner" disabled={busy} onClick={() => act("resume")}>
              {resume.isPending ? <Loader2 className="h-3.5 w-3.5 mr-1.5 animate-spin" /> : <Play className="h-3.5 w-3.5 mr-1.5" />}Resume admission
            </Button>
          ) : (
            <Button size="sm" variant="outline" data-testid="button-pause-runner" disabled={busy} onClick={() => act("pause")}>
              {pause.isPending ? <Loader2 className="h-3.5 w-3.5 mr-1.5 animate-spin" /> : <Pause className="h-3.5 w-3.5 mr-1.5" />}Pause admission
            </Button>
          )}
        </div>
      </div>
      {o.error && <p role="alert" className="mt-3 text-xs text-destructive font-mono break-words">Runner error: {o.error}</p>}
      <p className="mt-2 text-[11px] text-muted-foreground">
        Pause stops new admission only; queued and running tasks drain. Resume does not start a stopped service.
      </p>
    </section>
  );
}

/* ---------- Count breakdown ---------- */
function Breakdown({ title, note, data, testid }: { title: string; note: string; data: Record<string, number>; testid: string }) {
  const entries = Object.entries(data).sort((a, b) => b[1] - a[1]);
  const total = sum(data);
  return (
    <section className="rounded-md border border-border bg-card p-4" data-testid={testid}>
      <div className="flex items-baseline justify-between gap-2">
        <h3 className="text-sm font-semibold">{title}</h3>
        <span className="font-mono text-sm tabular-nums">{total.toLocaleString()}</span>
      </div>
      <p className="text-[11px] text-muted-foreground mb-3">{note}</p>
      {total > 0 && (
        <div className="flex h-1.5 rounded-full overflow-hidden bg-muted mb-3">
          {entries.map(([k, v]) => <div key={k} className={tone(k)} style={{ width: `${(v / total) * 100}%` }} title={`${k}: ${v}`} />)}
        </div>
      )}
      {entries.length === 0 ? <p className="text-xs text-muted-foreground">None recorded.</p> : (
        <dl className="grid grid-cols-2 gap-x-4 gap-y-1 text-xs">
          {entries.map(([k, v]) => (
            <div key={k} className="flex items-center justify-between gap-2">
              <dt className="flex items-center gap-1.5 text-muted-foreground truncate"><span className={`h-1.5 w-1.5 rounded-full ${tone(k)}`} />{k.replaceAll("_", " ")}</dt>
              <dd className="font-mono tabular-nums">{v.toLocaleString()}</dd>
            </div>
          ))}
        </dl>
      )}
    </section>
  );
}

export function OverviewTab({ o }: { o: CuratorIngestOverview }) {
  return (
    <div className="space-y-4">
      <RunnerBanner o={o} />
      <section className="rounded-md border border-border bg-card px-4 py-3 text-xs space-y-1" data-testid="text-scope">
        <div className="flex flex-wrap items-center gap-2">
          <span className="font-medium text-foreground">Runner scope</span>
          {!o.scope.configured && (
            <span className="rounded-sm px-1.5 py-0.5 bg-chart-3/15 text-[10px] uppercase tracking-wide">Not verifiable from API</span>
          )}
          {o.scope.total != null && <span className="font-mono tabular-nums text-muted-foreground">{o.scope.total.toLocaleString()} assets in manifest</span>}
        </div>
        <p className="text-muted-foreground">{o.scope.description}</p>
        {!o.scope.configured && (
          <p className="text-muted-foreground">The API process cannot read the runner manifest, so the scope total is unknown here. This does not mean the runner is unscoped.</p>
        )}
        <p className="text-muted-foreground">Counts below are tracked catalog records, not a total for the archive or any air year. "Eligible" and "excluded" are catalog states, not progress toward a target.</p>
      </section>
      <div className="grid gap-3 md:grid-cols-3">
        <Breakdown testid="counts-catalog" title="Catalog records" note="Admission state. Complete here does not mean media is ready." data={o.counts} />
        <Breakdown testid="counts-media" title="Linked media" note="Actual library assets created from catalog records." data={o.media_counts} />
        <Breakdown testid="counts-tasks" title="Pipeline jobs" note="Job states as recorded in the database." data={o.task_counts} />
      </div>
      <section className="rounded-md border border-border bg-card">
        <div className="flex items-baseline justify-between px-4 py-3 border-b border-border">
          <h3 className="text-sm font-semibold">Pending and running jobs</h3>
          <span className="text-[11px] text-muted-foreground">DB-reported, up to 20. Not proof of worker liveness.</span>
        </div>
        {o.tasks.length === 0 ? (
          <p className="px-4 py-6 text-sm text-muted-foreground">No pending or running Curator jobs in the database.</p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-xs">
              <thead className="text-muted-foreground text-left">
                <tr className="border-b border-border">
                  <th className="px-4 py-2 font-medium">File</th><th className="px-2 py-2 font-medium">Stage</th>
                  <th className="px-2 py-2 font-medium">Status</th><th className="px-2 py-2 font-medium w-32">Progress</th>
                  <th className="px-4 py-2 font-medium">Started</th>
                </tr>
              </thead>
              <tbody>
                {o.tasks.map(t => (
                  <tr key={t.job_id} className="border-b border-border/60 last:border-0 align-top" data-testid={`row-task-${t.job_id}`}>
                    <td className="px-4 py-2 max-w-[280px]">
                      {t.media_id ? <a className="hover:underline break-all" href={`${import.meta.env.BASE_URL.replace(/\/$/, "")}/library/${t.media_id}`}>{t.filename}</a> : <span className="break-all">{t.filename}</span>}
                      {t.error && <div className="text-destructive font-mono mt-0.5 break-words">{t.error}</div>}
                    </td>
                    <td className="px-2 py-2 font-mono">{t.job_type}</td>
                    <td className="px-2 py-2"><span className="inline-flex items-center gap-1.5"><span className={`h-1.5 w-1.5 rounded-full ${tone(t.status)}`} />{t.status}</span></td>
                    <td className="px-2 py-2">
                      {t.progress == null ? <span className="text-muted-foreground">not reported</span> : (
                        <div className="flex items-center gap-2">
                          <div className="h-1.5 flex-1 rounded-full bg-muted overflow-hidden"><div className="h-full bg-primary" style={{ width: `${Math.min(100, Math.max(0, t.progress))}%` }} /></div>
                          <span className="font-mono tabular-nums">{Math.round(t.progress)}%</span>
                        </div>
                      )}
                    </td>
                    <td className="px-4 py-2 text-muted-foreground whitespace-nowrap">{ago(t.started_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
      <section className="rounded-md border border-border bg-card">
        <h3 className="text-sm font-semibold px-4 py-3 border-b border-border">Recent batches</h3>
        {o.runs.length === 0 ? <p className="px-4 py-6 text-sm text-muted-foreground">No batches recorded yet.</p> : (
          <ul className="divide-y divide-border/60">
            {o.runs.map(r => (
              <li key={r.id} className="px-4 py-2 text-xs" data-testid={`row-run-${r.id}`}>
                <div className="flex flex-wrap gap-x-3 gap-y-0.5">
                  <span className={`font-medium ${r.error ? "text-destructive" : ""}`}>{r.dry_run ? "Preview" : "Batch"}</span>
                  <span className="text-muted-foreground">{when(r.started_at)}</span>
                  <span className="text-muted-foreground">{r.finished_at ? `finished ${ago(r.finished_at)}` : "not finished"}</span>
                </div>
                <div className="font-mono text-muted-foreground mt-0.5 break-words">
                  {Object.entries(r.stats).map(([k, v]) => `${k.replaceAll("_", " ")} ${String(v)}`).join(" · ") || "no stats"}
                </div>
                {r.error && <div className="text-destructive font-mono break-words">{r.error}</div>}
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}

