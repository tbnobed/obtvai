import { useState } from "react";
import { Link } from "wouter";
import { useQueryClient } from "@tanstack/react-query";
import {
  useListIdentifyRuns,
  useGetIdentifyRun,
  useStartIdentifyRun,
  usePauseIdentifyRun,
  useResumeIdentifyRun,
  useUndoIdentifyRun,
  useListPeople,
  getListIdentifyRunsQueryKey,
  getGetIdentifyRunQueryKey,
  getListPeopleQueryKey,
} from "@workspace/api-client-react";
import { ChevronLeft, Pause, Play, Undo2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { Progress } from "@/components/ui/progress";
import { Checkbox } from "@/components/ui/checkbox";

type Scope = "assets" | "person" | "library";

const errDetail = (e: unknown, fallback: string) =>
  (e as { data?: { detail?: string } })?.data?.detail ?? fallback;

const scopeLabel = (r: { scope_kind: string; scope: Record<string, any>; total: number }) =>
  r.scope_kind === "person"
    ? `Assets with ${r.scope.person_name ?? "a person"}`
    : r.scope_kind === "library"
      ? "Whole library"
      : `${r.total} listed asset${r.total === 1 ? "" : "s"}`;

const TOTAL_LABELS: [string, string][] = [
  ["changed_assets", "assets changed"],
  ["linked", "voices linked to their lip-synced face"],
  ["made_off_camera", "voices made off-camera narration"],
  ["detached_faces", "faces no longer tied to a voice"],
  ["folded_face_rows", "face-only clips folded into the speaking person"],
  ["kept_confirmed", "voices left as confirmed by an editor"],
  ["conflicts", "lip-sync links blocked by an editor's confirmation"],
  ["speakers_without_person", "lip-synced voices with no person on the asset (left as is)"],
  ["ambiguous_speakers", "voices on more than one person (left as is)"],
];

const SECOND_LABELS: [string, string][] = [
  ["attached_voices", "lip-synced voices attached to a person"],
  ["attached_faces", "detached faces attached to a person"],
  ["new_people", "new unnamed people created"],
  ["voice_disagreed", "face matched but the voice clearly disagreed (new person instead)"],
  ["skipped", "leftovers not attached (too brief, held for review, or conflicting)"],
];

const UNDO_KIND: Record<string, string> = { update: "re-linked clip", delete: "folded clip", insert: "second-pass clip" };

function ClipList({ title, rows }: { title: string; rows: any[] }) {
  if (!rows?.length) return null;
  return (
    <div className="text-xs">
      <span className="text-muted-foreground">{title}: </span>
      {rows.map((r, i) => (
        <span key={i}>
          {i > 0 && ", "}
          {r.person_name ?? r.person_id}
          {r.speaker_label ? ` (${r.speaker_label})` : ""}
        </span>
      ))}
    </div>
  );
}

function RunView({ id, onBack }: { id: string; onBack: () => void }) {
  const qc = useQueryClient();
  const { data } = useGetIdentifyRun(id, {
    query: {
      queryKey: getGetIdentifyRunQueryKey(id),
      refetchInterval: (q) => (q.state.data?.status === "running" || q.state.data?.status === "undoing" ? 5000 : false),
    },
  });
  const pause = usePauseIdentifyRun();
  const resume = useResumeIdentifyRun();
  const undo = useUndoIdentifyRun();
  const [error, setError] = useState<string | null>(null);
  const refresh = () => {
    qc.invalidateQueries({ queryKey: getGetIdentifyRunQueryKey(id) });
    qc.invalidateQueries({ queryKey: getListIdentifyRunsQueryKey() });
  };
  const act = (which: "pause" | "resume") => {
    setError(null);
    (which === "pause" ? pause : resume).mutate(
      { runId: id },
      { onSuccess: refresh, onError: (e) => setError(errDetail(e, `Could not ${which}`)) },
    );
  };
  const onUndo = () => {
    if (!window.confirm(
      "Undo this run? The clips it changed get their earlier voice-to-face links back. Clips changed since the run are left as they are. " +
      "A Person N the second pass created is deleted only if nobody touched it. You can't undo the undo.",
    )) return;
    setError(null);
    undo.mutate({ runId: id }, { onSuccess: refresh, onError: (e) => setError(errDetail(e, "Could not undo")) });
  };
  const c = (data?.counts ?? {}) as Record<string, number>;
  const undoing = data?.status === "undoing" || data?.status === "undone";
  const undoTotal = (c.undo_pending ?? 0) + (c.undo_queued ?? 0) + (c.undone ?? 0) + (c.undo_error ?? 0);
  const finished = undoing
    ? (c.undone ?? 0) + (c.undo_error ?? 0)
    : (c.done ?? 0) + (c.skipped ?? 0) + (c.error ?? 0) + undoTotal;
  const progressTotal = undoing ? undoTotal : (data?.total ?? 0);
  const report = (data?.report ?? {}) as Record<string, any>;
  const undoRep = report.undo as Record<string, any> | null | undefined;
  const orphans: any[] = report.people_without_clips ?? [];
  return (
    <div className="flex flex-col gap-3 min-h-0">
      <button className="text-xs text-muted-foreground hover:text-foreground flex items-center gap-1 self-start" onClick={onBack}>
        <ChevronLeft className="h-3 w-3" /> Identify-only runs
      </button>
      {!data ? (
        <p className="text-sm text-muted-foreground">Loading…</p>
      ) : (
        <>
          <div className="flex items-center justify-between gap-2">
            <div className="text-sm">
              <span className="font-semibold">{scopeLabel(data)}</span>
              <span className="text-muted-foreground"> · {new Date(data.created_at).toLocaleString()} · {data.created_by}</span>
            </div>
            <div className="flex items-center gap-2">
              <Badge variant="outline">{data.status}</Badge>
              {data.status === "running" && (
                <Button size="sm" variant="outline" onClick={() => act("pause")} disabled={pause.isPending}>
                  <Pause className="h-3.5 w-3.5 mr-1" /> Pause
                </Button>
              )}
              {data.status === "paused" && (
                <Button size="sm" variant="outline" onClick={() => act("resume")} disabled={resume.isPending}>
                  <Play className="h-3.5 w-3.5 mr-1" /> Resume
                </Button>
              )}
              {(data.status === "completed" || data.status === "paused") && (
                <Button size="sm" variant="outline" className="text-destructive" onClick={onUndo} disabled={undo.isPending}>
                  <Undo2 className="h-3.5 w-3.5 mr-1" /> Undo run
                </Button>
              )}
            </div>
          </div>
          <div className="flex flex-col gap-1">
            <Progress value={progressTotal ? (100 * finished) / progressTotal : 0} />
            {undoing ? (
              <p className="text-xs text-muted-foreground">
                Undo: {finished} of {undoTotal} changed assets · {c.undone ?? 0} restored · {c.undo_error ?? 0} failed
              </p>
            ) : (
              <p className="text-xs text-muted-foreground">
                {finished} of {data.total} assets · {(c.done ?? 0) + undoTotal} checked · {c.skipped ?? 0} skipped · {c.error ?? 0} failed
                {c.queued ? ` · ${c.queued} on the worker queue` : ""}
                {data.status === "paused" && c.queued ? " (they finish; nothing new is sent)" : ""}
              </p>
            )}
            <p className="text-xs text-muted-foreground">
              Second pass {report.second_pass_enabled ? "on" : "off"}
            </p>
          </div>
          {error && <p className="text-sm text-destructive">{error}</p>}
          <div className="flex-1 overflow-y-auto max-h-[55vh] pr-1 flex flex-col gap-4">
            <ul className="text-sm grid gap-1">
              {TOTAL_LABELS.map(([k, label]) => (
                <li key={k} className="flex justify-between gap-3">
                  <span className="text-muted-foreground">{label}</span>
                  <span className="font-medium tabular-nums">{report.totals?.[k] ?? 0}</span>
                </li>
              ))}
              {Object.entries(report.skipped ?? {}).map(([reason, n]) => (
                <li key={reason} className="flex justify-between gap-3">
                  <span className="text-muted-foreground">skipped: {reason}</span>
                  <span className="font-medium tabular-nums">{String(n)}</span>
                </li>
              ))}
            </ul>
            {report.second_pass_enabled && (
              <div>
                <div className="text-xs uppercase tracking-wider text-muted-foreground mb-1">Second pass</div>
                <ul className="text-sm grid gap-1">
                  {SECOND_LABELS.map(([k, label]) => (
                    <li key={k} className="flex justify-between gap-3">
                      <span className="text-muted-foreground">{label}</span>
                      <span className="font-medium tabular-nums">{report.second_pass_totals?.[k] ?? 0}</span>
                    </li>
                  ))}
                </ul>
              </div>
            )}
            {undoRep && (
              <div>
                <div className="text-xs uppercase tracking-wider text-muted-foreground mb-1">Undo</div>
                <ul className="text-sm grid gap-1">
                  <li className="flex justify-between gap-3"><span className="text-muted-foreground">clips restored</span><span className="font-medium tabular-nums">{undoRep.restored}</span></li>
                  <li className="flex justify-between gap-3"><span className="text-muted-foreground">second-pass clips removed</span><span className="font-medium tabular-nums">{undoRep.removed}</span></li>
                  <li className="flex justify-between gap-3"><span className="text-muted-foreground">left alone (changed since the run)</span><span className="font-medium tabular-nums">{undoRep.skipped.length + (undoRep.skipped_truncated ?? 0)}</span></li>
                  {undoRep.pending > 0 && <li className="flex justify-between gap-3"><span className="text-muted-foreground">not undone yet</span><span className="font-medium tabular-nums">{undoRep.pending}</span></li>}
                </ul>
                {undoRep.people_deleted.length > 0 && (
                  <p className="text-xs mt-2"><span className="text-muted-foreground">Deleted (created by the second pass, untouched): </span>
                    {undoRep.people_deleted.map((p: any) => p.display_name ?? p.id).join(", ")}</p>
                )}
                {undoRep.people_kept.length > 0 && (
                  <ul className="text-xs mt-2 flex flex-col gap-0.5">
                    <li className="text-muted-foreground">Kept (created by the second pass, touched since):</li>
                    {undoRep.people_kept.map((p: any) => (
                      <li key={p.id}><Link href={`/people/${p.id}`} className="hover:text-primary">{p.display_name ?? p.id}</Link>: {p.reason}</li>
                    ))}
                  </ul>
                )}
                {undoRep.skipped.length > 0 && (
                  <ul className="text-xs mt-2 flex flex-col gap-0.5">
                    {undoRep.skipped.map((s: any, i: number) => (
                      <li key={i}>
                        <span className="font-medium">{s.title ?? s.media_id}</span> · {s.person_name ?? s.person_id} · {UNDO_KIND[s.kind] ?? s.kind}: {s.reason}
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            )}
            <div>
              <div className="text-xs uppercase tracking-wider text-muted-foreground mb-1">
                People left with no clips ({orphans.length})
              </div>
              {!orphans.length ? (
                <p className="text-sm text-muted-foreground">None. Nobody was deleted; people with no clips would be listed here.</p>
              ) : (
                <>
                  <p className="text-xs text-muted-foreground mb-1">Not deleted. Review them on their pages.</p>
                  <ul className="divide-y divide-border/50 text-sm">
                    {orphans.map((p) => (
                      <li key={p.id} className="py-1.5 flex justify-between gap-3">
                        <Link href={`/people/${p.id}`} className="hover:text-primary truncate">{p.display_name}</Link>
                        <span className="text-xs text-muted-foreground shrink-0">
                          {p.anchor ? "confirmed · " : ""}{p.name_source === "manual" ? "named by hand · " : ""}{p.status}
                        </span>
                      </li>
                    ))}
                  </ul>
                </>
              )}
            </div>
            {(report.changed_assets ?? []).length > 0 && (
              <div>
                <div className="text-xs uppercase tracking-wider text-muted-foreground mb-1">Changed assets</div>
                <ul className="divide-y divide-border/50">
                  {report.changed_assets.map((a: any) => (
                    <li key={a.media_id} className="py-2 flex flex-col gap-0.5">
                      <Link href={`/library/${a.media_id}`} className="text-sm font-medium hover:text-primary truncate">{a.title ?? a.media_id}</Link>
                      <ClipList title="Linked to lip-synced face" rows={a.linked} />
                      <ClipList title="Now off-camera" rows={a.made_off_camera} />
                      <ClipList title="Face no longer tied to voice of" rows={a.detached_faces} />
                      <ClipList title="Face-only clip folded in, was on" rows={a.folded_face_rows} />
                      <ClipList title="Blocked by confirmation" rows={a.conflicts} />
                      {a.second_pass && (
                        <>
                          <ClipList title="Second pass: voice attached to" rows={a.second_pass.attached_voices} />
                          <ClipList title="Second pass: face attached to" rows={a.second_pass.attached_faces} />
                          <ClipList title="Second pass: new" rows={a.second_pass.new_people} />
                          {(a.second_pass.voice_disagreed ?? []).map((v: any, i: number) => (
                            <div key={i} className="text-xs">
                              <span className="text-muted-foreground">Voice disagreed: </span>
                              {v.speaker_label} looked like {v.face_person_name ?? v.face_person_id} (voice similarity {v.voice_similarity}); new {v.person_name ?? v.person_id}
                            </div>
                          ))}
                          {(a.second_pass.skipped ?? []).map((v: any, i: number) => (
                            <div key={`s${i}`} className="text-xs text-muted-foreground">
                              Second pass skipped {v.speaker_label ?? "a face"}: {v.reason}
                            </div>
                          ))}
                        </>
                      )}
                    </li>
                  ))}
                </ul>
                {report.changed_assets_truncated > 0 && (
                  <p className="text-xs text-muted-foreground mt-1">and {report.changed_assets_truncated} more assets</p>
                )}
              </div>
            )}
            {(report.errors ?? []).length > 0 && (
              <div>
                <div className="text-xs uppercase tracking-wider text-muted-foreground mb-1">Failed assets</div>
                <ul className="text-xs flex flex-col gap-1">
                  {report.errors.map((e: any) => (
                    <li key={e.media_id}><span className="font-medium">{e.title ?? e.media_id}</span>: {e.error}</li>
                  ))}
                </ul>
              </div>
            )}
          </div>
        </>
      )}
    </div>
  );
}

function PersonPicker({ value, onChange }: { value: { id: string; name: string } | null; onChange: (v: { id: string; name: string } | null) => void }) {
  const [q, setQ] = useState("");
  const { data } = useListPeople({ q, limit: 8 }, {
    query: { enabled: q.trim().length >= 2, queryKey: [...getListPeopleQueryKey({ q, limit: 8 })] },
  });
  if (value) {
    return (
      <div className="flex items-center gap-2 text-sm">
        <span className="font-medium">{value.name}</span>
        <button className="text-xs text-muted-foreground hover:text-foreground" onClick={() => onChange(null)}>change</button>
      </div>
    );
  }
  return (
    <div className="flex flex-col gap-1">
      <Input placeholder="Search a person by name" value={q} onChange={(e) => setQ(e.target.value)} />
      {q.trim().length >= 2 && (
        <ul className="rounded-md border border-border/50 divide-y divide-border/50 max-h-48 overflow-y-auto">
          {(data?.items ?? []).map((p) => (
            <li key={p.id}>
              <button className="w-full text-left px-2 py-1.5 text-sm hover:bg-muted flex justify-between"
                onClick={() => onChange({ id: p.id, name: p.display_name })}>
                <span>{p.display_name}</span>
                <span className="text-xs text-muted-foreground">{p.asset_count ?? 0} assets</span>
              </button>
            </li>
          ))}
          {data && !data.items.length && <li className="px-2 py-1.5 text-sm text-muted-foreground">No match</li>}
        </ul>
      )}
    </div>
  );
}

export default function IdentifyRunPanel({ onBack }: { onBack: () => void }) {
  const qc = useQueryClient();
  const [viewing, setViewing] = useState<string | null>(null);
  const [scope, setScope] = useState<Scope>("person");
  const [ids, setIds] = useState("");
  const [person, setPerson] = useState<{ id: string; name: string } | null>(null);
  const [secondPass, setSecondPass] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const { data } = useListIdentifyRuns({
    query: { queryKey: getListIdentifyRunsQueryKey(), refetchInterval: 10000 },
  });
  const start = useStartIdentifyRun();
  const unfinished = data?.items.find((r) => r.status === "running" || r.status === "paused" || r.status === "undoing");

  if (viewing) return <RunView id={viewing} onBack={() => setViewing(null)} />;

  const mediaIds = ids.split(/[\s,]+/).map((s) => s.trim()).filter(Boolean);
  const ready = scope === "library" || (scope === "person" ? !!person : mediaIds.length > 0);
  const onStart = () => {
    const what = scope === "library" ? "every asset in the library" : scope === "person" ? `every asset ${person?.name} appears in` : `${mediaIds.length} asset(s)`;
    const tail = secondPass
      ? " The second pass then matches faces it detached and lip-synced voices with no person to existing people by face print, or creates unnamed Person N."
      : " Nobody is created, deleted, renamed, unnamed or merged.";
    if (!window.confirm(`Start an identify-only run on ${what}? It re-links voices and faces from the lip-sync results.${tail} The run can be undone.`)) return;
    setError(null);
    start.mutate(
      { data: { scope, media_ids: scope === "assets" ? mediaIds : null, person_id: scope === "person" ? person?.id : null, second_pass: secondPass } },
      {
        onSuccess: (r) => {
          qc.invalidateQueries({ queryKey: getListIdentifyRunsQueryKey() });
          setViewing(r.id);
        },
        onError: (e) => setError(errDetail(e, "Could not start the run")),
      },
    );
  };

  return (
    <div className="flex flex-col gap-4 min-h-0">
      <button className="text-xs text-muted-foreground hover:text-foreground flex items-center gap-1 self-start" onClick={onBack}>
        <ChevronLeft className="h-3 w-3" /> All maintenance jobs
      </button>
      <p className="text-sm text-muted-foreground">
        For each asset, replaces voice-to-face links made before lip-sync detection with links from the lip-sync result.
        A voice with no lip-synced face becomes off-camera narration and its face is no longer tied to it. Uses the people
        already on each asset. Never deletes, renames, unnames or merges anyone (only the optional second pass creates
        unnamed people); people left with no clips are listed in the report. Runs behind new ingest, can be paused, and
        can be undone from its report.
      </p>
      <div className="rounded-xl border border-border/50 p-3 flex flex-col gap-3">
        <div className="flex gap-1">
          {(["person", "assets", "library"] as Scope[]).map((s) => (
            <Button key={s} size="sm" variant={scope === s ? "default" : "outline"} onClick={() => setScope(s)}>
              {s === "person" ? "A person's assets" : s === "assets" ? "Asset IDs" : "Whole library"}
            </Button>
          ))}
        </div>
        {scope === "person" && <PersonPicker value={person} onChange={setPerson} />}
        {scope === "assets" && (
          <Textarea rows={4} placeholder="Asset IDs, one per line or separated by commas" value={ids} onChange={(e) => setIds(e.target.value)} />
        )}
        {scope === "library" && <p className="text-xs text-muted-foreground">Every asset that has people attached.</p>}
        <label className="flex items-start gap-2 text-sm">
          <Checkbox checked={secondPass} onCheckedChange={(v) => setSecondPass(v === true)} className="mt-0.5" />
          <span>
            Second pass
            <span className="block text-xs text-muted-foreground">
              Faces detached from a voice and lip-synced voices with no person go through matching: the synced face's print
              decides; a voice alone never attaches; if the voice clearly disagrees, an unnamed Person N is created instead.
              Nobody's print is changed and no names come from transcripts.
            </span>
          </span>
        </label>
        {unfinished && (
          <p className="text-xs text-amber-500">
            A run is still {unfinished.status}. Finish or resume it before starting another.
          </p>
        )}
        {error && <p className="text-sm text-destructive">{error}</p>}
        <Button className="self-end" onClick={onStart} disabled={!ready || !!unfinished || start.isPending}>
          {start.isPending ? "Starting…" : "Start run"}
        </Button>
      </div>
      <div className="overflow-y-auto max-h-[30vh]">
        <div className="text-xs uppercase tracking-wider text-muted-foreground mb-2">Runs</div>
        {!data?.items.length ? (
          <p className="text-sm text-muted-foreground">No runs yet.</p>
        ) : (
          <ul className="divide-y divide-border/50">
            {data.items.map((r) => {
              const c = r.counts as Record<string, number>;
              const finished = (c.done ?? 0) + (c.skipped ?? 0) + (c.error ?? 0) + (c.undo_pending ?? 0)
                + (c.undo_queued ?? 0) + (c.undone ?? 0) + (c.undo_error ?? 0);
              return (
                <li key={r.id}>
                  <button className="w-full py-2 flex items-center justify-between text-sm hover:text-primary" onClick={() => setViewing(r.id)}>
                    <span>{scopeLabel(r)}</span>
                    <span className="text-xs text-muted-foreground flex items-center gap-2">
                      {finished}/{r.total}
                      <Badge variant="outline">{r.status}</Badge>
                      {new Date(r.created_at).toLocaleDateString()}
                    </span>
                  </button>
                </li>
              );
            })}
          </ul>
        )}
      </div>
    </div>
  );
}
