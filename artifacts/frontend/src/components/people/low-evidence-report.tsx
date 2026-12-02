import { useState } from "react";
import { Link } from "wouter";
import { useQueryClient } from "@tanstack/react-query";
import {
  useApplyPeopleMaintenanceReport,
  useUndoPeopleMaintenanceReportSection,
  useRunPeopleMaintenanceDryRun,
  getListPeopleMaintenanceReportsQueryKey,
  getGetPeopleMaintenanceReportQueryKey,
  getListPeopleQueryKey,
} from "@workspace/api-client-react";
import { User, ExternalLink } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";

type Section = "faces" | "voice";

type Row = {
  id: string;
  display_name: string;
  thumbnail_url?: string | null;
  face_thumbnail_url?: string | null;
  media_id?: string | null;
  media_title?: string | null;
  speaking_seconds: number;
  on_screen_seconds: number | null;
  sharpness?: number;
};

type SectionState = {
  applied_ids: string[];
  skipped: { id: string; reason: string }[];
  applied_at: string;
  applied_by?: string | null;
  undone_at?: string;
  restored?: number;
  left_unchanged?: number;
};

const PAGE = 200;

const errDetail = (e: unknown, fallback: string) =>
  (e as { data?: { detail?: string } })?.data?.detail ?? fallback;

const secs = (s: number) => (s < 60 ? `${Math.round(s)}s` : `${Math.floor(s / 60)}m ${Math.round(s % 60)}s`);

export function ThresholdField({ value, onChange }: { value: string; onChange: (v: string) => void }) {
  return (
    <label className="flex items-center gap-2 text-xs text-muted-foreground">
      Face sharpness under
      <Input
        type="number"
        min={1}
        step={1}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        className="h-7 w-20 text-xs px-2"
      />
    </label>
  );
}

export const parseThreshold = (v: string): number | null => {
  const n = Number(v);
  return Number.isFinite(n) && n > 0 ? n : null;
};

function PersonRow({ r, section }: { r: Row; section: Section }) {
  const thumb = r.face_thumbnail_url ?? r.thumbnail_url;
  return (
    <li className="py-2 flex items-center gap-3">
      <div className="h-12 w-12 rounded-md overflow-hidden bg-muted shrink-0">
        {thumb ? (
          <img src={`/api/thumbnails/${thumb}`} loading="lazy" className="h-full w-full object-cover" />
        ) : (
          <User className="h-5 w-5 m-auto mt-3.5 text-muted-foreground/50" />
        )}
      </div>
      <div className="flex-1 min-w-0">
        <Link href={`/people/${r.id}`} className="text-sm font-medium hover:text-primary inline-flex items-center gap-1">
          {r.display_name} <ExternalLink className="h-3 w-3" />
        </Link>
        <div className="text-[11px] text-muted-foreground font-mono truncate select-all">{r.id}</div>
        {r.media_title && <div className="text-[11px] text-muted-foreground truncate">{r.media_title}</div>}
      </div>
      <div className="text-xs text-muted-foreground text-right shrink-0 tabular-nums">
        {section === "faces" && <div className="text-foreground font-medium">sharpness {r.sharpness}</div>}
        <div>speaking {secs(r.speaking_seconds)}</div>
        {r.on_screen_seconds != null && <div>on screen {secs(r.on_screen_seconds)}</div>}
      </div>
    </li>
  );
}

function SectionBlock({
  reportId, section, title, rows, state, open,
}: {
  reportId: string; section: Section; title: string; rows: Row[]; state?: SectionState; open: boolean;
}) {
  const qc = useQueryClient();
  const apply = useApplyPeopleMaintenanceReport();
  const undo = useUndoPeopleMaintenanceReportSection();
  const [shown, setShown] = useState(PAGE);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const refresh = () => {
    qc.invalidateQueries({ queryKey: getGetPeopleMaintenanceReportQueryKey(reportId) });
    qc.invalidateQueries({ queryKey: getListPeopleMaintenanceReportsQueryKey() });
    qc.invalidateQueries({ queryKey: getListPeopleQueryKey() });
  };
  const onApply = () => {
    if (!window.confirm(`Archive the ${rows.length} people in "${title}"? Nothing is deleted, and you can undo this section from this report.`)) return;
    setError(null);
    apply.mutate(
      { reportId, data: { confirm_report_id: reportId, item_ids: [`${section}:*`] } },
      {
        onSuccess: (r: any) => { setDone(`Archived ${r?.applied ?? 0}, skipped ${r?.skipped?.length ?? 0} (changed since the report).`); refresh(); },
        onError: (e) => setError(errDetail(e, "Apply failed")),
      },
    );
  };
  const onUndo = () => {
    if (!window.confirm(`Restore the people "${title}" archived? People changed since then are left as they are.`)) return;
    setError(null);
    undo.mutate(
      { reportId, data: { section } },
      {
        onSuccess: (r: any) => { setDone(`Restored ${r?.restored ?? 0}${r?.left_unchanged ? `, ${r.left_unchanged} changed since and left as they are` : ""}.`); refresh(); },
        onError: (e) => setError(errDetail(e, "Undo failed")),
      },
    );
  };
  return (
    <div className="rounded-xl border border-border/50 p-3 flex flex-col gap-2">
      <div className="flex items-center justify-between gap-2">
        <span className="font-semibold text-sm">{title} · {rows.length.toLocaleString()}</span>
        {!state && open && rows.length > 0 && (
          <Button size="sm" onClick={onApply} disabled={apply.isPending}>
            {apply.isPending ? "Applying…" : `Apply: archive ${rows.length.toLocaleString()}`}
          </Button>
        )}
        {state && !state.undone_at && (
          <Button size="sm" variant="outline" onClick={onUndo} disabled={undo.isPending}>
            {undo.isPending ? "Undoing…" : "Undo this section"}
          </Button>
        )}
      </div>
      {state && (
        <p className="text-xs text-muted-foreground">
          Applied {new Date(state.applied_at + "Z").toLocaleString()}{state.applied_by ? ` by ${state.applied_by}` : ""}: archived {state.applied_ids.length}
          {state.skipped.length ? `, skipped ${state.skipped.length}` : ""}.
          {state.undone_at && ` Undone ${new Date(state.undone_at + "Z").toLocaleString()}: restored ${state.restored ?? 0}${state.left_unchanged ? `, ${state.left_unchanged} left as they are` : ""}.`}
        </p>
      )}
      {error && <p className="text-xs text-destructive">{error}</p>}
      {done && <p className="text-xs text-primary">{done}</p>}
      {rows.length === 0 ? (
        <p className="text-xs text-muted-foreground">Nobody matches.</p>
      ) : (
        <>
          <ul className="divide-y divide-border/50">
            {rows.slice(0, shown).map((r) => <PersonRow key={r.id} r={r} section={section} />)}
          </ul>
          {shown < rows.length && (
            <Button size="sm" variant="ghost" className="self-center" onClick={() => setShown((n) => n + PAGE)}>
              Show {Math.min(PAGE, rows.length - shown)} more of {(rows.length - shown).toLocaleString()}
            </Button>
          )}
        </>
      )}
    </div>
  );
}

export default function LowEvidenceReport({
  report, onOpenReport,
}: {
  report: { id: string; status: string; report?: Record<string, any> | null; result?: Record<string, any> | null; params?: Record<string, any> | null };
  onOpenReport: (id: string) => void;
}) {
  const qc = useQueryClient();
  const body = report.report ?? {};
  const dryRun = useRunPeopleMaintenanceDryRun();
  const [threshold, setThreshold] = useState(String(body.threshold ?? 100));
  const [error, setError] = useState<string | null>(null);
  if (!body.sections) {
    return <p className="text-sm text-muted-foreground">This report was made with the old rule. Run a new dry run.</p>;
  }
  const counts = body.counts ?? {};
  const states: Record<string, SectionState> = report.result?.sections ?? {};
  const rerun = () => {
    const t = parseThreshold(threshold);
    if (t == null) { setError("Enter a threshold above 0"); return; }
    setError(null);
    dryRun.mutate(
      { kind: "cleanup", params: { sharpness_threshold: t } },
      {
        onSuccess: (r) => { qc.invalidateQueries({ queryKey: getListPeopleMaintenanceReportsQueryKey() }); onOpenReport(r.id); },
        onError: (e) => setError(errDetail(e, "Dry run failed")),
      },
    );
  };
  const excluded = [
    ["confirmed", counts.excluded_confirmed],
    ["held", counts.excluded_held],
    ["waiting in Same person?", counts.excluded_same_person_queue],
    ["edited by hand", counts.excluded_edited_by_hand],
  ].filter(([, n]) => n);
  return (
    <div className="flex flex-col gap-3">
      <div className="rounded-xl bg-muted/30 p-3 text-xs flex flex-col gap-1.5">
        <p><span className="font-semibold">Rule:</span> {body.rule}</p>
        <p><span className="font-semibold">Face sharpness:</span> {body.score_explanation}</p>
        <p className="text-muted-foreground">
          Threshold {body.threshold}. Faces at or above it: {(counts.faces_sharp_enough ?? 0).toLocaleString()} (not listed).
          {counts.faces_unreadable ? ` Face crop could not be read: ${counts.faces_unreadable} (not listed).` : ""}
          {excluded.length ? ` Left out: ${excluded.map(([k, n]) => `${n} ${k}`).join(", ")}.` : ""}
        </p>
        <div className="flex items-center gap-2 pt-1">
          <ThresholdField value={threshold} onChange={setThreshold} />
          <Button size="sm" variant="outline" className="h-7" onClick={rerun} disabled={dryRun.isPending}>
            {dryRun.isPending ? "Running…" : "New dry run"}
          </Button>
          {error && <span className="text-destructive">{error}</span>}
        </div>
      </div>
      <SectionBlock reportId={report.id} section="faces" title="Faces (lowest sharpness first)" rows={body.sections.faces ?? []} state={states.faces} open={report.status === "ready"} />
      <SectionBlock reportId={report.id} section="voice" title="Voice only (no face)" rows={body.sections.voice ?? []} state={states.voice} open={report.status === "ready"} />
    </div>
  );
}
