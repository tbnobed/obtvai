import { useMemo, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import {
  useGetDubReview, getGetDubReviewQueryKey, getListJobsQueryKey,
  useUpdateDubPassage, usePreviewDubPassage, useApproveDubPassage, useResumeDubReview, useCancelJob,
} from "@workspace/api-client-react";
import type { DubPassage, DubReview } from "@workspace/api-client-react";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { AlertTriangle, CheckCircle2, ChevronDown, Headphones, Loader2, PauseCircle, PlayCircle, RefreshCw, Save, Undo2 } from "lucide-react";
import {
  type PassageDraft, MAX_TEXT, canResumeReview, errorMessage, hasReadyPreview, isApproved, isConflict,
  isDraftDirty, isDraftStale, isPreviewBusy, needsPolling, resolveMediaUrl, validateDraft,
} from "@/lib/dub-review";

const fmt = (s: number) => `${s.toFixed(2)}s`;

function stateLabel(p: DubPassage): { text: string; tone: string } {
  if (isApproved(p)) return { text: "Approved", tone: "text-emerald-500 border-emerald-500/40 bg-emerald-500/10" };
  if (isPreviewBusy(p)) return { text: "Rendering preview", tone: "text-sky-500 border-sky-500/40 bg-sky-500/10" };
  if (hasReadyPreview(p)) return { text: "Preview ready", tone: "text-sky-500 border-sky-500/40 bg-sky-500/10" };
  if (p.error || p.state.includes("error") || p.state.includes("fail")) return { text: "Preview failed", tone: "text-red-500 border-red-500/40 bg-red-500/10" };
  return { text: "Blocked", tone: "text-amber-500 border-amber-500/40 bg-amber-500/10" };
}

interface Props { mediaId: string; language: string }

export function DubPassageReview({ mediaId, language }: Props) {
  const queryClient = useQueryClient();
  const params = useMemo(() => ({ language }), [language]);
  const reviewKey = getGetDubReviewQueryKey(mediaId, params);
  const [resumed, setResumed] = useState(false);
  const [drafts, setDrafts] = useState<Record<string, PassageDraft>>({});
  const [confirmed, setConfirmed] = useState<Record<string, boolean>>({});
  const [actionError, setActionError] = useState<Record<string, string>>({});
  const [open, setOpen] = useState<Record<string, boolean>>({});

  const review = useGetDubReview(mediaId, params, {
    query: {
      enabled: !!mediaId && !!language,
      queryKey: reviewKey,
      refetchInterval: (q) => (needsPolling(q.state.data as DubReview | undefined, resumed) ? 3000 : false),
    },
  });

  const update = useUpdateDubPassage();
  const preview = usePreviewDubPassage();
  const approve = useApproveDubPassage();
  const resume = useResumeDubReview();
  const cancel = useCancelJob();

  const invalidate = () => {
    queryClient.invalidateQueries({ queryKey: reviewKey });
    queryClient.invalidateQueries({ queryKey: getListJobsQueryKey({ media_id: mediaId }) });
  };
  const setErr = (key: string, msg: string | null) =>
    setActionError((prev) => { const n = { ...prev }; if (msg) n[key] = msg; else delete n[key]; return n; });
  const onActionError = (key: string, fallback: string) => (err: unknown) => {
    setErr(key, isConflict(err)
      ? "This passage changed on the server. The latest revision has been loaded; re-check before continuing."
      : errorMessage(err, fallback));
    invalidate();
  };

  if (review.isLoading) {
    return (
      <div data-testid="dub-review-loading" className="mt-3 rounded-md border border-border bg-card/60 p-3 space-y-2" aria-busy="true">
        <div className="h-3 w-32 rounded bg-muted animate-pulse" />
        <div className="h-12 rounded bg-muted/70 animate-pulse" />
      </div>
    );
  }

  if (review.isError) {
    return (
      <div data-testid="dub-review-error" role="alert" className="mt-3 rounded-md border border-destructive/40 bg-destructive/5 p-3 text-xs">
        <p className="flex items-center gap-1.5 font-medium text-destructive">
          <AlertTriangle className="h-3.5 w-3.5" /> Could not load dub review
        </p>
        <p className="mt-1 text-muted-foreground break-words">{errorMessage(review.error, "The request failed.")}</p>
        <Button size="sm" variant="outline" className="mt-2 h-7 gap-1.5" onClick={() => review.refetch()} disabled={review.isFetching} data-testid="button-retry-dub-review">
          <RefreshCw className={`h-3.5 w-3.5 ${review.isFetching ? "animate-spin" : ""}`} /> Retry
        </Button>
      </div>
    );
  }

  const data = review.data;
  // Pending/running jobs keep polling (see needsPolling) but render nothing until a
  // passage is blocked; legacy finished/failed jobs without passages stay hidden.
  if (!data || data.passages.length === 0) return null;

  const passages = data.passages;
  const dirtyKeys = passages.filter((p) => isDraftDirty(p, drafts[p.key])).map((p) => p.key);
  const anyDirty = dirtyKeys.length > 0;
  const approvedCount = passages.filter(isApproved).length;
  const paused = data.status === "needs_review";
  const resumable = canResumeReview(data, anyDirty);
  const jobId = data.job_id;

  const draftFor = (p: DubPassage): PassageDraft =>
    drafts[p.key] ?? { text: p.text, start: String(p.start), end: String(p.end), baseRevision: p.revision };
  const editDraft = (p: DubPassage, patch: Partial<PassageDraft>) =>
    setDrafts((prev) => ({ ...prev, [p.key]: { ...draftFor(p), ...patch } }));
  const discard = (key: string) => setDrafts((prev) => { const n = { ...prev }; delete n[key]; return n; });

  const save = (p: DubPassage) => {
    const d = draftFor(p);
    if (!jobId || validateDraft(p, d)) return;
    setErr(p.key, null);
    update.mutate(
      { id: mediaId, key: p.key, data: { job_id: jobId, revision: d.baseRevision, text: d.text.trim(), start: Number(d.start), end: Number(d.end) } },
      { onSuccess: () => { discard(p.key); setConfirmed((c) => ({ ...c, [p.key]: false })); invalidate(); }, onError: onActionError(p.key, "Could not save the draft.") },
    );
  };
  const runPreview = (p: DubPassage) => {
    if (!jobId) return;
    setErr(p.key, null);
    preview.mutate(
      { id: mediaId, key: p.key, data: { job_id: jobId, revision: p.revision } },
      { onSuccess: () => { setConfirmed((c) => ({ ...c, [p.key]: false })); invalidate(); }, onError: onActionError(p.key, "Could not render a preview.") },
    );
  };
  const runApprove = (p: DubPassage) => {
    if (!jobId) return;
    setErr(p.key, null);
    approve.mutate(
      { id: mediaId, key: p.key, data: { job_id: jobId, revision: p.revision } },
      { onSuccess: invalidate, onError: onActionError(p.key, "Could not approve this passage.") },
    );
  };
  const runResume = () => {
    if (!jobId) return;
    setErr("__resume", null);
    resume.mutate(
      { id: mediaId, data: { job_id: jobId } },
      { onSuccess: () => { setResumed(true); invalidate(); }, onError: onActionError("__resume", "Could not resume dubbing.") },
    );
  };

  const resumeBlocker = !jobId
    ? "No dub job is attached to this review."
    : anyDirty
      ? `Save or discard ${dirtyKeys.length} unsaved draft${dirtyKeys.length > 1 ? "s" : ""} first.`
      : approvedCount < passages.length
        ? `${passages.length - approvedCount} passage${passages.length - approvedCount > 1 ? "s" : ""} still need approval.`
        : !data.can_resume ? "The server is not ready to resume this job yet." : null;

  return (
    <section data-testid="dub-review" aria-label="Dub passage review" className="mt-3 rounded-md border border-amber-500/35 bg-card overflow-hidden">
      <header className="px-3 py-2.5 border-b border-border bg-amber-500/[0.06]">
        <div className="flex items-center gap-2">
          {paused ? <PauseCircle className="h-4 w-4 text-amber-500 shrink-0" /> : <Loader2 className={`h-4 w-4 text-sky-500 shrink-0 ${needsPolling(data, resumed) ? "animate-spin" : ""}`} />}
          <h3 className="text-xs font-semibold tracking-wide uppercase">Dub review</h3>
          <span data-testid="status-dub-review" className="ml-auto text-[10px] font-mono uppercase tracking-wider text-muted-foreground">
            {paused ? "Paused" : data.status.replace(/_/g, " ")}
          </span>
        </div>
        <p className="mt-1 text-[11px] text-muted-foreground leading-snug">
          {paused
            ? "Dubbing is paused. These passages did not fit their timing window and need a human pass before the job continues."
            : "Dubbing is not waiting on review right now."}
        </p>
        <div className="mt-2 flex items-center gap-2">
          <div className="h-1 flex-1 rounded-full bg-muted overflow-hidden">
            <div className="h-full bg-emerald-500 transition-transform origin-left" style={{ transform: `scaleX(${passages.length ? approvedCount / passages.length : 0})` }} />
          </div>
          <span data-testid="text-dub-review-progress" className="text-[10px] font-mono text-muted-foreground">{approvedCount}/{passages.length} approved</span>
        </div>
      </header>

      <ol className="divide-y divide-border">
        {passages.map((p, i) => {
          const d = draftFor(p);
          const dirty = isDraftDirty(p, drafts[p.key]);
          const stale = dirty && isDraftStale(p, drafts[p.key]);
          const invalid = dirty ? validateDraft(p, d) : null;
          const label = stateLabel(p);
          const ready = hasReadyPreview(p);
          const busy = isPreviewBusy(p);
          const approved = isApproved(p);
          const expanded = open[p.key] ?? !approved;
          const savingThis = update.isPending && update.variables?.key === p.key;
          const previewingThis = preview.isPending && preview.variables?.key === p.key;
          const approvingThis = approve.isPending && approve.variables?.key === p.key;
          const audioSrc = p.preview_url ? resolveMediaUrl(p.preview_url, import.meta.env.BASE_URL) : null;
          const fid = `dub-${p.key}`;
          return (
            <li key={p.key} data-testid={`card-dub-passage-${p.key}`} className="px-3 py-2.5">
              <button
                type="button"
                className="w-full flex items-center gap-2 text-left"
                onClick={() => setOpen((o) => ({ ...o, [p.key]: !expanded }))}
                aria-expanded={expanded}
                data-testid={`button-toggle-passage-${p.key}`}
              >
                <span className="text-[10px] font-mono text-muted-foreground w-5">{String(i + 1).padStart(2, "0")}</span>
                <span className="text-[11px] font-mono text-primary">{fmt(p.start)}–{fmt(p.end)}</span>
                <span data-testid={`status-passage-${p.key}`} className={`ml-auto rounded border px-1.5 py-0.5 text-[10px] font-medium ${label.tone}`}>{label.text}</span>
                {dirty && <span className="rounded border border-primary/40 px-1.5 py-0.5 text-[10px] text-primary">Unsaved</span>}
                <ChevronDown className={`h-3.5 w-3.5 text-muted-foreground transition-transform ${expanded ? "rotate-180" : ""}`} />
              </button>

              {expanded && (
                <div className="mt-2 space-y-2.5">
                  <dl className="grid gap-1.5 text-[11px]">
                    <div className="rounded bg-muted/50 px-2 py-1.5">
                      <dt className="text-[10px] uppercase tracking-wide text-muted-foreground">Source</dt>
                      <dd data-testid={`text-source-${p.key}`} className="leading-snug">{p.source_text}</dd>
                    </div>
                    <div className="rounded bg-muted/50 px-2 py-1.5">
                      <dt className="text-[10px] uppercase tracking-wide text-muted-foreground">Original translation</dt>
                      <dd data-testid={`text-original-${p.key}`} className="leading-snug">{p.original_text}</dd>
                    </div>
                  </dl>

                  <div>
                    <Label htmlFor={`${fid}-text`} className="text-[11px]">Dub text</Label>
                    <Textarea
                      id={`${fid}-text`}
                      data-testid={`input-text-${p.key}`}
                      value={d.text}
                      maxLength={MAX_TEXT}
                      disabled={!paused || savingThis}
                      onChange={(e) => editDraft(p, { text: e.target.value })}
                      className="mt-1 min-h-[64px] text-xs"
                    />
                    <p className="mt-0.5 text-right text-[10px] text-muted-foreground font-mono">{d.text.length}/{MAX_TEXT}</p>
                  </div>

                  <div className="grid grid-cols-2 gap-2">
                    {(["start", "end"] as const).map((f) => (
                      <div key={f}>
                        <Label htmlFor={`${fid}-${f}`} className="text-[11px] capitalize">{f} (s)</Label>
                        <Input
                          id={`${fid}-${f}`}
                          data-testid={`input-${f}-${p.key}`}
                          type="number"
                          inputMode="decimal"
                          step="0.01"
                          min={p.min_start}
                          max={p.max_end}
                          value={d[f]}
                          disabled={!paused || savingThis}
                          onChange={(e) => editDraft(p, { [f]: e.target.value })}
                          className="mt-1 h-8 text-xs font-mono"
                        />
                      </div>
                    ))}
                  </div>
                  <p data-testid={`text-window-${p.key}`} className="text-[10px] text-muted-foreground font-mono">
                    Available window {fmt(p.min_start)}–{fmt(p.max_end)} ({fmt(p.max_end - p.min_start)})
                    {p.preview_duration != null ? ` · preview ${fmt(p.preview_duration)}` : ""}
                  </p>

                  {invalid && <p role="alert" className="text-[11px] text-destructive">{invalid}</p>}
                  {stale && (
                    <p role="alert" className="text-[11px] text-amber-500">
                      A newer revision was saved since you started editing. Saving will be rejected; discard to load it.
                    </p>
                  )}
                  {p.error && <p className="text-[11px] text-destructive break-words">{p.error}</p>}
                  {actionError[p.key] && <p role="alert" data-testid={`error-passage-${p.key}`} className="text-[11px] text-destructive break-words">{actionError[p.key]}</p>}

                  {paused && (
                    <div className="flex flex-wrap gap-1.5">
                      <Button size="sm" className="h-7 gap-1.5" disabled={!dirty || !!invalid || savingThis || !jobId} onClick={() => save(p)} data-testid={`button-save-${p.key}`}>
                        {savingThis ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Save className="h-3.5 w-3.5" />} Save draft
                      </Button>
                      {dirty && (
                        <Button size="sm" variant="ghost" className="h-7 gap-1.5" onClick={() => discard(p.key)} data-testid={`button-discard-${p.key}`}>
                          <Undo2 className="h-3.5 w-3.5" /> Discard
                        </Button>
                      )}
                      <Button size="sm" variant="outline" className="h-7 gap-1.5" disabled={dirty || busy || previewingThis || !jobId} onClick={() => runPreview(p)} data-testid={`button-preview-${p.key}`}>
                        {busy || previewingThis ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <PlayCircle className="h-3.5 w-3.5" />}
                        {ready ? "Re-render preview" : "Render preview"}
                      </Button>
                    </div>
                  )}
                  {dirty && paused && (
                    <p className="text-[10px] text-muted-foreground">Preview and approval use the saved revision {p.revision}. Save or discard your edits first.</p>
                  )}

                  {ready && audioSrc && !dirty && (
                    <div className="rounded border border-border p-2 space-y-2">
                      <p className="flex items-center gap-1.5 text-[11px] font-medium"><Headphones className="h-3.5 w-3.5" /> Preview, revision {p.revision}</p>
                      <audio key={`${p.key}-${p.revision}-${audioSrc}`} controls preload="metadata" src={audioSrc} className="w-full h-8" data-testid={`audio-preview-${p.key}`} />
                      <p className="text-[10px] text-muted-foreground">Preview audio is available for 24 hours. Re-render it if it expires.</p>
                      {!approved && (
                        <>
                          <label className="flex items-start gap-2 text-[11px] leading-snug cursor-pointer">
                            <Checkbox
                              checked={confirmed[p.key] === true}
                              onCheckedChange={(v) => setConfirmed((c) => ({ ...c, [p.key]: v === true }))}
                              data-testid={`checkbox-confirm-${p.key}`}
                              className="mt-0.5"
                            />
                            I listened to this preview and checked that it keeps the meaning of the source.
                          </label>
                          <Button size="sm" className="h-7 w-full gap-1.5 bg-emerald-600 text-white hover:bg-emerald-600/90" disabled={!paused || !confirmed[p.key] || approvingThis} onClick={() => runApprove(p)} data-testid={`button-approve-${p.key}`}>
                            {approvingThis ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <CheckCircle2 className="h-3.5 w-3.5" />} Approve passage
                          </Button>
                        </>
                      )}
                    </div>
                  )}
                  {!approved && !ready && !busy && !dirty && (
                    <p className="text-[10px] text-muted-foreground">Render a preview of the saved text to listen before approving.</p>
                  )}
                </div>
              )}
            </li>
          );
        })}
      </ol>

      <footer className="px-3 py-2.5 border-t border-border bg-muted/30 space-y-1.5">
        <Button size="sm" className="w-full h-8 gap-1.5" disabled={!resumable || resume.isPending} onClick={runResume} data-testid="button-resume-dub">
          {resume.isPending ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <PlayCircle className="h-3.5 w-3.5" />} Resume dubbing
        </Button>
        {resumeBlocker && paused && <p data-testid="text-resume-blocker" className="text-[10px] text-muted-foreground text-center">{resumeBlocker}</p>}
        {paused && <Button size="sm" variant="ghost" className="w-full text-muted-foreground"
          disabled={cancel.isPending || resume.isPending}
          onClick={() => {
            if (jobId && window.confirm("Cancel this paused dub? Your original media and transcript will not change. You can start a new dub afterward.")) {
              cancel.mutate({ id: jobId }, { onSuccess: invalidate, onError: onActionError("__resume", "Could not cancel this dub.") });
            }
          }}>Cancel this dub</Button>}
        {actionError.__resume && <p role="alert" className="text-[11px] text-destructive break-words">{actionError.__resume}</p>}
      </footer>
    </section>
  );
}
