import { useState } from "react";
import { Link } from "wouter";
import { useQueryClient } from "@tanstack/react-query";
import {
  useApplyPeopleMaintenanceReport,
  getGetPeopleMaintenanceReportQueryKey,
  getListPeopleMaintenanceReportsQueryKey,
  getGetSamePersonQueueQueryKey,
  getListPeopleQueryKey,
  useUndoNameRemoval,
} from "@workspace/api-client-react";
import { ChevronDown, ChevronRight, User } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";

type Member = {
  id: string;
  display_name: string;
  name_source: string | null;
  anchor: boolean;
  asset_count: number;
  action: "merge" | "unname" | "queue" | "list";
  reason: string;
  face_min: number | null;
  face_max: number | null;
  clips: { thumbnail_url: string | null; media_title: string | null; face_similarity: number }[];
};
type Brief = { id: string; display_name: string; asset_count: number } | null;
type Group = { id: string; name: string; spellings: string[]; target: Brief; target_reason: string; members: Member[] };
type Variant = {
  id: string; spellings: string[]; canonical_name: string | null; target: Brief; target_reason: string;
  approvable: boolean; members: Member[];
};

const ACTION_LABEL: Record<Member["action"], string> = {
  merge: "Merge",
  unname: "Remove name",
  queue: "Same person? queue",
  list: "No change",
};

const errDetail = (e: unknown, fallback: string) =>
  (e as { data?: { detail?: string } })?.data?.detail ?? fallback;

function MemberRow({ m, done }: { m: Member; done: boolean }) {
  return (
    <li className="py-1.5 flex items-center gap-3 text-sm">
      <div className="flex gap-1 shrink-0">
        {m.clips.slice(0, 4).map((c, i) => (
          <div key={i} className="h-8 w-8 rounded overflow-hidden bg-muted" title={`${c.media_title ?? ""} · face ${c.face_similarity}`}>
            {c.thumbnail_url ? <img src={`/api/thumbnails/${c.thumbnail_url}`} className="h-full w-full object-cover" /> : <User className="h-4 w-4 m-auto mt-2 text-muted-foreground/50" />}
          </div>
        ))}
      </div>
      <Link href={`/people/${m.id}`} className="truncate hover:text-primary">{m.display_name}</Link>
      <span className="text-xs text-muted-foreground truncate flex-1">
        {m.asset_count} videos · {m.reason}
        {m.face_min != null && ` · face ${m.face_min === m.face_max ? m.face_min : `${m.face_min}–${m.face_max}`}`}
      </span>
      <Badge variant={m.action === "list" ? "secondary" : "outline"} className="shrink-0">
        {done ? "done" : ACTION_LABEL[m.action]}
      </Badge>
    </li>
  );
}

type GroupAction = {
  pending: boolean;
  reportOpen: boolean;
  rejected: { group_id: string; name: string; batch_id: string; removed: number }[];
  onReject: (g: Group, autoCount: number) => void;
  onUndo: (batchId: string, name: string) => void;
};

function NoneOfThese({ g, applied, act }: { g: Group; applied: Set<string>; act: GroupAction }) {
  const auto = g.members.filter((m) => m.name_source === "auto" && !m.anchor);
  const kept = g.members.length - auto.length + (g.target ? 1 : 0);
  const done = act.rejected.find((r) => r.group_id === g.id);
  if (applied.has(`reject:${g.id}`)) {
    return (
      <div className="flex items-center gap-2 mt-2 text-xs">
        <Badge variant="outline">none of these · name rejected</Badge>
        {done && (
          <Button size="sm" variant="ghost" className="h-6 text-xs" disabled={act.pending} onClick={() => act.onUndo(done.batch_id, g.name)}>
            Undo
          </Button>
        )}
      </div>
    );
  }
  if (!act.reportOpen || !auto.length) return null;
  return (
    <div className="flex items-center gap-2 mt-2">
      <Button size="sm" variant="outline" className="h-7 text-xs" disabled={act.pending} onClick={() => act.onReject(g, auto.length)}>
        None of these are this person ({auto.length})
      </Button>
      {kept > 0 && <span className="text-xs text-muted-foreground">{kept} named or confirmed by hand keep the name</span>}
    </div>
  );
}

function GroupCard({ g, applied, prefix, act }: { g: Group | Variant; applied: Set<string>; prefix?: string; act?: GroupAction }) {
  const [open, setOpen] = useState(false);
  const counts = (["merge", "unname", "queue", "list"] as const)
    .map((a) => [a, g.members.filter((m) => m.action === a).length] as const)
    .filter(([, n]) => n > 0)
    .map(([a, n]) => `${n} ${ACTION_LABEL[a].toLowerCase()}`)
    .join(" · ");
  const title = "name" in g ? g.name : g.spellings.join(" / ");
  return (
    <div className="rounded-xl border border-border/50">
      <button className="w-full p-2.5 flex items-center gap-2 text-left" onClick={() => setOpen(!open)}>
        {open ? <ChevronDown className="h-4 w-4 shrink-0" /> : <ChevronRight className="h-4 w-4 shrink-0" />}
        <span className="font-semibold truncate">{title}</span>
        <span className="text-xs text-muted-foreground ml-auto shrink-0">{counts}</span>
      </button>
      {open && (
        <div className="px-3 pb-3">
          <p className="text-xs text-muted-foreground mb-1">
            {g.target ? (
              <>Confirmed person: <Link href={`/people/${g.target.id}`} className="text-primary">{g.target.display_name}</Link> ({g.target.asset_count} videos)</>
            ) : (
              <span className="text-amber-500">Nothing changes: {g.target_reason}.</span>
            )}
          </p>
          <ul className="divide-y divide-border/40">
            {g.members.map((m) => (
              <MemberRow key={m.id} m={m} done={applied.has(`${prefix ? prefix + "#" : ""}${m.action}:${m.id}`)} />
            ))}
          </ul>
          {act && "name" in g && <NoneOfThese g={g} applied={applied} act={act} />}
        </div>
      )}
    </div>
  );
}

export default function DuplicateNamesReport({ report }: { report: { id: string; status: string; report: any; result: any } }) {
  const qc = useQueryClient();
  const apply = useApplyPeopleMaintenanceReport();
  const [msg, setMsg] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const r = report.report ?? {};
  const counts = r.counts ?? {};
  const groups: Group[] = r.groups ?? [];
  const variants: Variant[] = r.variants ?? [];
  const machine: any[] = r.machine_labels ?? [];
  const legacy: any[] = r.legacy ?? [];
  const applied = new Set<string>(report.result?.applied_ids ?? []);
  const open = report.status === "ready";

  const run = (items: string[], question: string) => {
    if (!window.confirm(question)) return;
    setError(null);
    setMsg(null);
    apply.mutate(
      { reportId: report.id, data: { confirm_report_id: report.id, item_ids: items } },
      {
        onSuccess: (res: any) => {
          const skipped = res?.skipped?.length ?? 0;
          setMsg(`Applied ${res?.applied ?? 0}${skipped ? `, skipped ${skipped} that changed since the report` : ""}.`);
          qc.invalidateQueries({ queryKey: getGetPeopleMaintenanceReportQueryKey(report.id) });
          qc.invalidateQueries({ queryKey: getListPeopleMaintenanceReportsQueryKey() });
          qc.invalidateQueries({ queryKey: getListPeopleQueryKey() });
          qc.invalidateQueries({ queryKey: getGetSamePersonQueueQueryKey() });
        },
        onError: (e) => setError(errDetail(e, "Apply failed")),
      },
    );
  };

  const SectionButton = ({ items, label, question, n }: { items: string[]; label: string; question: string; n: number }) =>
    open && n > 0 ? (
      <Button size="sm" variant="outline" disabled={apply.isPending} onClick={() => run(items, question)}>
        {label} ({n})
      </Button>
    ) : null;

  const undo = useUndoNameRemoval();
  const groupAction: GroupAction = {
    pending: apply.isPending || undo.isPending,
    reportOpen: open,
    rejected: report.result?.rejected_names ?? [],
    onReject: (g, n) =>
      run([`reject:${g.id}`],
        `None of these are ${g.name}? The name is removed from the ${n} automatically named ${n === 1 ? "person" : "people"} in this group ` +
        `(they move to Unidentified; the old name stays only as a legacy transcript guess), and "${g.name}" is recorded as rejected so ` +
        `identification never gives it to anyone from a transcript again. People named or confirmed by hand keep the name. ` +
        `Recorded in the Audit Log; can be undone here.`),
    onUndo: (batchId, name) => {
      if (!window.confirm(`Undo "None of these" for ${name}? The names come back and the rejection is lifted.`)) return;
      setError(null);
      setMsg(null);
      undo.mutate({ batchId }, {
        onSuccess: (r) => {
          setMsg(`Restored ${r.restored} name${r.restored === 1 ? "" : "s"}${r.skipped ? `, ${r.skipped} renamed or merged since were left as they are` : ""}${r.rejections_lifted?.length ? `; ${r.rejections_lifted.join(", ")} is no longer rejected` : ""}.`);
          qc.invalidateQueries({ queryKey: getListPeopleQueryKey() });
        },
        onError: (e) => setError(errDetail(e, "Undo failed")),
      });
    },
  };

  const legacyMovable = legacy.filter((p) => !p.anchor && !p.review_required && !applied.has(`legacy:${p.id}`)).length;

  return (
    <div className="flex flex-col gap-5">
      {error && <p className="text-sm text-destructive">{error}</p>}
      {msg && <p className="text-sm text-primary">{msg}</p>}

      <section className="flex flex-col gap-2">
        <div className="flex items-center justify-between gap-2 flex-wrap">
          <h3 className="text-sm font-semibold">Same name, several people · {counts.names ?? 0} names</h3>
          <div className="flex gap-2 flex-wrap">
            <SectionButton n={counts.merge ?? 0} items={["merge:*"]} label="Merge matching faces"
              question="Merge every person whose face matches the confirmed person in all clips? Merged clips are not confirmed. Each merge can be undone from the person's page." />
            <SectionButton n={counts.unname ?? 0} items={["unname:*"]} label="Remove names"
              question="Remove the name from every person whose face is clearly someone else in all clips? They move to Unidentified; the old name is kept as a legacy transcript guess." />
            <SectionButton n={counts.queue ?? 0} items={["queue:*"]} label="Send voice-only to Same person?"
              question="Add every voice-only person to the Same person? queue next to the confirmed person? Nothing merges until you answer each pair." />
          </div>
        </div>
        <p className="text-xs text-muted-foreground">
          {counts.merge ?? 0} merge · {counts.unname ?? 0} remove name · {counts.queue ?? 0} voice only · {counts.listed ?? 0} no change
        </p>
        <div className="flex flex-col gap-1.5">
          {groups.map((g) => <GroupCard key={g.id} g={g} applied={applied} act={groupAction} />)}
          {!groups.length && <p className="text-sm text-muted-foreground">No duplicate names.</p>}
        </div>
      </section>

      <section className="flex flex-col gap-2">
        <h3 className="text-sm font-semibold">Spelling variants · {variants.length} groups</h3>
        <p className="text-xs text-muted-foreground">
          Approving a group records that the spellings are one name (the confirmed person's spelling is kept), then applies the
          same face rules as above. Nobody is renamed to the other spelling.
        </p>
        <div className="flex flex-col gap-1.5">
          {variants.map((v) => (
            <div key={v.id} className="flex items-start gap-2">
              <div className="flex-1 min-w-0"><GroupCard g={v} applied={applied} prefix={v.id} /></div>
              {open && v.approvable && !applied.has(v.id) && (
                <Button size="sm" variant="outline" className="mt-1.5 shrink-0" disabled={apply.isPending}
                  onClick={() => run([v.id], `Treat ${v.spellings.join(" / ")} as one name (${v.canonical_name})? Matching faces merge, clearly different faces lose the name, voice-only people go to Same person?.`)}>
                  Approve
                </Button>
              )}
              {applied.has(v.id) && <Badge variant="outline" className="mt-2.5 shrink-0">approved</Badge>}
            </div>
          ))}
          {!variants.length && <p className="text-sm text-muted-foreground">No spelling variants.</p>}
        </div>
      </section>

      <section className="flex flex-col gap-2">
        <div className="flex items-center justify-between gap-2">
          <h3 className="text-sm font-semibold">Machine labels used as names · {machine.length}</h3>
          <SectionButton n={machine.filter((m) => !applied.has(`machine:${m.id}`)).length} items={["machine:*"]} label="Remove names"
            question="Remove these machine labels (like SPEAKER_03) as names? The people move to Unidentified." />
        </div>
        {machine.length > 0 && (
          <p className="text-xs text-muted-foreground">{machine.slice(0, 30).map((m) => m.display_name).join(", ")}{machine.length > 30 && ` and ${machine.length - 30} more`}</p>
        )}
      </section>

      <section className="flex flex-col gap-2">
        <div className="flex items-center justify-between gap-2">
          <h3 className="text-sm font-semibold">Named by the old transcript guess · {legacy.length}</h3>
          <SectionButton n={legacyMovable} items={["legacy:*"]} label="Move to Not reviewed"
            question="Move every unconfirmed person named by the old transcript guess to Not reviewed? Names stay; they leave the Named tab until someone confirms or renames them." />
        </div>
        <div className="max-h-48 overflow-y-auto">
          <ul className="text-xs text-muted-foreground columns-2 sm:columns-3">
            {legacy.map((p) => (
              <li key={p.id} className="truncate">
                <Link href={`/people/${p.id}`} className="hover:text-primary">{p.display_name}</Link> · {p.asset_count}
                {(p.anchor || p.review_required || applied.has(`legacy:${p.id}`)) && " ✓"}
              </li>
            ))}
          </ul>
        </div>
      </section>
    </div>
  );
}
