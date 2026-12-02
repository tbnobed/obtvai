import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import {
  useListPeopleMaintenanceReports,
  useGetPeopleMaintenanceReport,
  useRunPeopleMaintenanceDryRun,
  useApplyPeopleMaintenanceReport,
  getListPeopleMaintenanceReportsQueryKey,
  getGetPeopleMaintenanceReportQueryKey,
  getGetSamePersonQueueQueryKey,
  getListPeopleQueryKey,
} from "@workspace/api-client-react";
import { Wrench, ChevronLeft, User } from "lucide-react";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import DuplicateNamesReport from "./duplicate-names-report";
import IdentifyRunPanel from "./identify-run-panel";
import ReanalyzeLibraryPanel from "./reanalyze-library-panel";
import LowEvidenceReport, { ThresholdField, parseThreshold } from "./low-evidence-report";

type Kind = "merge" | "cleanup" | "face-names" | "duplicate-names";

const JOBS: { kind: Kind; title: string; text: string }[] = [
  { kind: "merge", title: "Find duplicates", text: "Lists people who look like the same person. The pairs also feed the \"Same person?\" questions." },
  { kind: "cleanup", title: "Low-evidence people", text: "Unnamed people in exactly one video with under a minute of speaking: blurry faces (sharpness under the threshold) and, separately, voices with no face. Apply each section separately; archives only, and each section can be undone." },
  { kind: "face-names", title: "Faces named by voice", text: "Lists faces that got a name only because that person's voice was heard, and whose face does not match the person's confirmed face." },
  { kind: "duplicate-names", title: "Duplicate names", text: "Checks people who share a name (or a spelling variant) against the confirmed person's face. You apply each section separately." },
];

const errDetail = (e: unknown, fallback: string) =>
  (e as { data?: { detail?: string } })?.data?.detail ?? fallback;

function ReportBody({ kind, report }: { kind: string; report: Record<string, any> }) {
  if (kind === "merge") {
    const rows: any[] = report.proposals ?? [];
    if (!rows.length) return <p className="text-sm text-muted-foreground">No duplicates found.</p>;
    return (
      <ul className="divide-y divide-border/50 text-sm">
        {rows.map((p) => (
          <li key={p.id} className="py-2 flex items-center justify-between gap-3">
            <span className="truncate">
              <span className="font-medium">{p.source?.display_name}</span> → <span className="font-medium">{p.target?.display_name}</span>
            </span>
            <span className="text-xs text-muted-foreground shrink-0">{p.reason} · {p.confidence_label}</span>
          </li>
        ))}
      </ul>
    );
  }
  const groups: any[] = report.groups ?? [];
  if (!groups.length) return <p className="text-sm text-muted-foreground">No voice-named faces to check.</p>;
  return (
    <div className="flex flex-col gap-4">
      {groups.map((g) => (
        <div key={g.name} className="rounded-xl border border-border/50 p-3">
          <div className="flex items-center justify-between mb-2">
            <span className="font-semibold">{g.name}</span>
            <span className="text-xs text-muted-foreground">
              {g.mismatched.length} faces to unname · {g.people.length} people
            </span>
          </div>
          {g.needs_anchor.length > 0 && (
            <p className="text-xs text-amber-500 mb-2">
              Not checked: {g.needs_anchor.map((n: any) => `${n.display_name} (${n.voice_named_faces} faces)`).join(", ")} have no confirmed face yet.
              Open their page and use Review and confirm first.
            </p>
          )}
          {g.mismatched.length > 0 && (
            <div className="grid gap-1.5 grid-cols-6 sm:grid-cols-10">
              {g.mismatched.map((m: any) => (
                <div key={m.id} className="aspect-square rounded overflow-hidden bg-muted" title={`${m.media_title ?? m.media_id} · similarity ${m.face_similarity}`}>
                  {m.thumbnail_url ? <img src={`/api/thumbnails/${m.thumbnail_url}`} className="h-full w-full object-cover" /> : <User className="h-5 w-5 m-auto mt-2 text-muted-foreground/50" />}
                </div>
              ))}
            </div>
          )}
        </div>
      ))}
    </div>
  );
}

function ReportView({ id, onBack, onOpenReport }: { id: string; onBack: () => void; onOpenReport: (id: string) => void }) {
  const qc = useQueryClient();
  const { data, isLoading } = useGetPeopleMaintenanceReport(id);
  const apply = useApplyPeopleMaintenanceReport();
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const onApply = () => {
    if (!data) return;
    if (!window.confirm("Apply everything listed in this report? Each change is recorded in the Audit Log and can be undone.")) return;
    setError(null);
    apply.mutate(
      { reportId: data.id, data: { confirm_report_id: data.id } },
      {
        onSuccess: (r: any) => {
          setDone(`Applied ${r?.applied ?? 0}, skipped ${r?.skipped?.length ?? 0}.`);
          qc.invalidateQueries({ queryKey: getGetPeopleMaintenanceReportQueryKey(id) });
          qc.invalidateQueries({ queryKey: getListPeopleMaintenanceReportsQueryKey() });
          qc.invalidateQueries({ queryKey: getListPeopleQueryKey() });
          qc.invalidateQueries({ queryKey: getGetSamePersonQueueQueryKey() });
        },
        onError: (e) => setError(errDetail(e, "Apply failed")),
      },
    );
  };
  return (
    <div className="flex flex-col gap-3 min-h-0">
      <button className="text-xs text-muted-foreground hover:text-foreground flex items-center gap-1 self-start" onClick={onBack}>
        <ChevronLeft className="h-3 w-3" /> All reports
      </button>
      {isLoading || !data ? (
        <p className="text-sm text-muted-foreground">Loading…</p>
      ) : (
        <>
          <div className="flex items-center justify-between gap-2">
            <div className="text-sm">
              <span className="font-semibold">{JOBS.find((j) => j.kind === data.kind)?.title ?? data.kind}</span>
              <span className="text-muted-foreground"> · {new Date(data.created_at).toLocaleString()} · {data.created_by}</span>
            </div>
            <Badge variant="outline">{data.status}</Badge>
          </div>
          {data.report?.note && <p className="text-xs text-muted-foreground">{String(data.report.note)}</p>}
          <div className="flex-1 overflow-y-auto max-h-[60vh] pr-1">
            {data.kind === "duplicate-names" ? (
              <DuplicateNamesReport report={data as any} />
            ) : data.kind === "cleanup" ? (
              <LowEvidenceReport key={data.id} report={data as any} onOpenReport={onOpenReport} />
            ) : (
              <ReportBody kind={data.kind} report={data.report ?? {}} />
            )}
          </div>
          {error && <p className="text-sm text-destructive">{error}</p>}
          {done && <p className="text-sm text-primary">{done}</p>}
          {data.status === "ready" && data.kind !== "duplicate-names" && data.kind !== "cleanup" && (
            <div className="flex justify-end">
              <Button onClick={onApply} disabled={apply.isPending}>
                {apply.isPending ? "Applying…" : "Apply this report"}
              </Button>
            </div>
          )}
        </>
      )}
    </div>
  );
}

export default function PeopleMaintenanceDialog() {
  const qc = useQueryClient();
  const [open, setOpen] = useState(false);
  const [viewing, setViewing] = useState<string | null>(null);
  const [panel, setPanel] = useState<"identify" | "reanalyze" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const { data } = useListPeopleMaintenanceReports({
    query: { enabled: open, queryKey: getListPeopleMaintenanceReportsQueryKey() },
  });
  const dryRun = useRunPeopleMaintenanceDryRun();
  const [threshold, setThreshold] = useState("100");
  const run = (kind: Kind) => {
    setError(null);
    const t = parseThreshold(threshold);
    if (kind === "cleanup" && t == null) { setError("Enter a sharpness threshold above 0"); return; }
    dryRun.mutate(
      { kind, ...(kind === "cleanup" ? { params: { sharpness_threshold: t! } } : {}) },
      {
        onSuccess: (r) => {
          qc.invalidateQueries({ queryKey: getListPeopleMaintenanceReportsQueryKey() });
          if (kind === "merge") qc.invalidateQueries({ queryKey: getGetSamePersonQueueQueryKey() });
          setViewing(r.id);
        },
        onError: (e) => setError(errDetail(e, "Dry run failed")),
      },
    );
  };
  return (
    <Dialog open={open} onOpenChange={(o) => { setOpen(o); if (!o) { setViewing(null); setPanel(null); } }}>
      <DialogTrigger asChild>
        <Button variant="outline" className="bg-background/50 backdrop-blur-sm border-primary/20 hover:border-primary/50 hover:bg-primary/10">
          <Wrench className="h-4 w-4 mr-2 text-primary/70" /> Maintenance
        </Button>
      </DialogTrigger>
      <DialogContent className="max-w-3xl max-h-[90vh] flex flex-col">
        <DialogHeader>
          <DialogTitle>People maintenance</DialogTitle>
          <DialogDescription>
            Each job first makes a report and changes nothing. Review it, then apply it.
          </DialogDescription>
        </DialogHeader>
        {panel === "identify" ? (
          <IdentifyRunPanel onBack={() => setPanel(null)} />
        ) : panel === "reanalyze" ? (
          <ReanalyzeLibraryPanel onBack={() => setPanel(null)} />
        ) : viewing ? (
          <ReportView id={viewing} onBack={() => setViewing(null)} onOpenReport={setViewing} />
        ) : (
          <div className="flex flex-col gap-4 min-h-0">
            <div className="grid gap-3 sm:grid-cols-2">
              {JOBS.map((j) => (
                <div key={j.kind} className="rounded-xl border border-border/50 p-3 flex flex-col gap-2">
                  <span className="text-sm font-semibold">{j.title}</span>
                  <span className="text-xs text-muted-foreground flex-1">{j.text}</span>
                  {j.kind === "cleanup" && <ThresholdField value={threshold} onChange={setThreshold} />}
                  <Button size="sm" variant="outline" onClick={() => run(j.kind)} disabled={dryRun.isPending}>
                    {dryRun.isPending && dryRun.variables?.kind === j.kind ? "Running…" : "Dry run"}
                  </Button>
                </div>
              ))}
              <div className="rounded-xl border border-border/50 p-3 flex flex-col gap-2">
                <span className="text-sm font-semibold">Identify-only run</span>
                <span className="text-xs text-muted-foreground flex-1">Re-links voices and faces from lip-sync results on the people already in each asset. Pick asset IDs, a person's assets or the whole library. Optional second pass for leftovers; every run can be undone.</span>
                <Button size="sm" variant="outline" onClick={() => setPanel("identify")}>Open</Button>
              </div>
              <div className="rounded-xl border border-destructive/40 p-3 flex flex-col gap-2">
                <span className="text-sm font-semibold">Re-analyze Library</span>
                <span className="text-xs text-muted-foreground flex-1">Deletes people not named or confirmed by hand and identifies everyone again from scratch. Shows how many people it deletes and asks you to type a confirmation.</span>
                <Button size="sm" variant="outline" className="text-destructive" onClick={() => setPanel("reanalyze")}>Open</Button>
              </div>
            </div>
            {error && <p className="text-sm text-destructive">{error}</p>}
            <div className="overflow-y-auto max-h-[40vh]">
              <div className="text-xs uppercase tracking-wider text-muted-foreground mb-2">Recent reports</div>
              {!data?.items.length ? (
                <p className="text-sm text-muted-foreground">No reports yet.</p>
              ) : (
                <ul className="divide-y divide-border/50">
                  {data.items.map((r) => (
                    <li key={r.id}>
                      <button className="w-full py-2 flex items-center justify-between text-sm hover:text-primary" onClick={() => setViewing(r.id)}>
                        <span>{JOBS.find((j) => j.kind === r.kind)?.title ?? r.kind}</span>
                        <span className="text-xs text-muted-foreground flex items-center gap-2">
                          {Object.entries(r.counts ?? {}).slice(0, 2).map(([k, v]) => `${v} ${k.replace(/_/g, " ")}`).join(" · ")}
                          <Badge variant="outline">{r.status}</Badge>
                          {new Date(r.created_at).toLocaleDateString()}
                        </span>
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}
