import { useState, type ReactNode } from "react";
import { Link, useLocation } from "wouter";
import { useQueryClient } from "@tanstack/react-query";
import {
  useGetInstagramTrends,
  getGetInstagramTrendsQueryKey,
  getListInstagramTrendAccountsQueryKey,
  useRefreshInstagramTrends,
  useListInstagramTrendAccounts,
  useAddInstagramTrendAccount,
  useUpdateInstagramTrendAccount,
  useUpdateInstagramTrendOpportunity,
  useSendInstagramTrendToStudio,
  type IgTrendOpportunity,
  type IgTrendAccount,
  type IgTrendPost,
  type GetInstagramTrendsStatus,
} from "@workspace/api-client-react";
import {
  Instagram, RefreshCw, TrendingUp, TrendingDown, Minus, Hourglass, Send, Bookmark,
  X, Undo2, ExternalLink, History, AlertTriangle, Film, Users, ChevronDown, ChevronUp, Plus,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
import { Switch } from "@/components/ui/switch";
import { Label } from "@/components/ui/label";
import { Dialog, DialogContent, DialogTitle, DialogDescription } from "@/components/ui/dialog";
import { useToast } from "@/hooks/use-toast";
import { useCanEdit } from "@/lib/auth";
import { apiError } from "@/lib/account-links";
import { formatTimecode, momentHref } from "@/lib/ai-citations";
import {
  momentumShortLabel, withinWindow, TIME_FILTERS, type TimeFilter, sortByTrending, momentumLabel, relativeTime, compact, broadcastText, matchCountLabel, unmatchedReasonLabel, unmatchedReasonDetail, STATUS_TABS,
} from "@/lib/ig-trends";

const STATE_STYLE: Record<string, { icon: typeof TrendingUp; cls: string }> = {
  rising: { icon: TrendingUp, cls: "bg-emerald-500/15 text-emerald-600 dark:text-emerald-400 border-emerald-500/30" },
  steady: { icon: Minus, cls: "bg-muted text-muted-foreground border-border" },
  cooling: { icon: TrendingDown, cls: "bg-amber-500/10 text-amber-600 dark:text-amber-400 border-amber-500/30" },
  older: { icon: History, cls: "bg-muted text-muted-foreground border-border" },
  measuring: { icon: Hourglass, cls: "bg-sky-500/10 text-sky-600 dark:text-sky-400 border-sky-500/30" },
};

function useInvalidate() {
  const qc = useQueryClient();
  return () => qc.invalidateQueries({ queryKey: ["/api/trends/instagram"] });
}

type TileProps = {
  testId: string;
  thumbnailUrl?: string | null;
  username: string;
  postedAt?: string | null;
  summary: string;
  matchLabel: string;
  hasMatches: boolean;
  status: ReactNode;
  views?: number | null;
  likes?: number | null;
  comments?: number | null;
  onOpen: () => void;
};

function PostTile(p: TileProps) {
  return (
    <button type="button" onClick={p.onOpen} data-testid={`post-tile-${p.testId}`}
            className="group min-w-0 text-left border border-border rounded-2xl bg-card shadow-sm overflow-hidden flex flex-col hover:border-primary/60 hover:shadow-md transition focus:outline-none focus-visible:ring-2 focus-visible:ring-ring">
      <div className="relative aspect-square bg-muted">
        {!p.thumbnailUrl && (
          <div className="absolute inset-0 flex items-center justify-center"><Instagram className="h-8 w-8 text-muted-foreground" /></div>
        )}
        {p.thumbnailUrl && (
          <img src={p.thumbnailUrl} alt="" loading="lazy" className="absolute inset-0 h-full w-full object-cover"
               onError={(e) => { (e.target as HTMLImageElement).style.display = "none"; }} />
        )}
        <span className={`absolute top-2 left-2 inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-medium shadow-sm backdrop-blur ${p.hasMatches ? "bg-primary text-primary-foreground" : "bg-background/90 text-muted-foreground"}`}
              data-testid={`match-count-${p.testId}`}>
          <Film className="h-3 w-3" /> {p.matchLabel}
        </span>
      </div>
      <div className="p-3 space-y-2 flex-1 flex flex-col">
        <div className="flex items-center gap-2 min-w-0">
          <span className="font-semibold text-sm truncate">@{p.username}</span>
          <span className="ml-auto text-xs text-muted-foreground shrink-0">{relativeTime(p.postedAt)}</span>
        </div>
        <p className="text-xs leading-relaxed line-clamp-2 text-muted-foreground">{p.summary}</p>
        <div className="mt-auto flex items-center gap-2 flex-wrap">
          {p.status}
          <span className="text-[11px] text-muted-foreground"><b className="text-foreground">{compact(p.views)} views</b> · {compact(p.likes)} likes</span>
        </div>
      </div>
    </button>
  );
}

function OpportunityTile({ opp, onOpen }: { opp: IgTrendOpportunity; onOpen: () => void }) {
  const style = STATE_STYLE[opp.momentum_state] ?? STATE_STYLE.steady;
  const StateIcon = style.icon;
  return (
    <PostTile testId={opp.id} thumbnailUrl={opp.thumbnail_url} username={opp.account_username} postedAt={opp.posted_at}
              summary={opp.theme || opp.caption || "No caption"} views={opp.views} likes={opp.likes} comments={opp.comments}
              matchLabel={matchCountLabel(opp.matches.length, !!opp.matched_at)} hasMatches={opp.matches.length > 0}
              onOpen={onOpen}
              status={
                <Badge variant="outline" className={`gap-1 text-[11px] max-w-full min-w-0 ${style.cls}`} title={momentumLabel(opp)}>
                  <StateIcon className="h-3 w-3 shrink-0" /> <span className="truncate">{momentumShortLabel(opp)}</span>
                </Badge>
              } />
  );
}

function OtherPostTile({ post, onOpen }: { post: IgTrendPost; onOpen: () => void }) {
  return (
    <PostTile testId={post.post_id} thumbnailUrl={post.thumbnail_url} username={post.account_username} postedAt={post.posted_at}
              summary={post.theme || post.caption || "No caption"} views={post.views} likes={post.likes} comments={post.comments}
              matchLabel={matchCountLabel(0, true)} hasMatches={false} onOpen={onOpen}
              status={<Badge variant="outline" className="text-[11px] text-muted-foreground">{unmatchedReasonLabel(post.unmatched_reason)}</Badge>} />
  );
}

function OtherPostDetail({ post }: { post: IgTrendPost }) {
  return (
    <article className="grid lg:grid-cols-[minmax(0,5fr)_minmax(0,7fr)]" data-testid={`other-post-${post.post_id}`}>
      <div className="p-5 border-b lg:border-b-0 lg:border-r border-border space-y-3">
        <div className="flex items-center gap-3 min-w-0">
          {post.account_picture_url ? (
            <img src={post.account_picture_url} alt="" className="h-9 w-9 rounded-full object-cover border border-border"
                 onError={(e) => { (e.target as HTMLImageElement).style.visibility = "hidden"; }} />
          ) : (
            <div className="h-9 w-9 rounded-full bg-muted flex items-center justify-center"><Instagram className="h-4 w-4" /></div>
          )}
          <div className="min-w-0">
            <a href={`https://www.instagram.com/${post.account_username}/`} target="_blank" rel="noreferrer"
               className="font-semibold text-sm hover:underline truncate block">@{post.account_username}</a>
            <p className="text-xs text-muted-foreground truncate">
              {post.account_name ?? ""}{post.account_followers != null ? ` · ${compact(post.account_followers)} followers` : ""}
            </p>
          </div>
          <span className="ml-auto text-xs text-muted-foreground shrink-0">{relativeTime(post.posted_at)}</span>
        </div>
        <div className="flex gap-3">
          {post.thumbnail_url && (
            <a href={post.permalink ?? undefined} target="_blank" rel="noreferrer" className="shrink-0">
              <img src={post.thumbnail_url} alt="" loading="lazy" className="h-40 w-32 object-cover rounded-lg border border-border bg-muted"
                   onError={(e) => { (e.target as HTMLImageElement).style.display = "none"; }} />
            </a>
          )}
          <p className="text-sm leading-relaxed line-clamp-6 whitespace-pre-line">{post.caption || "No caption"}</p>
        </div>
        <div className="flex flex-wrap gap-2 items-center">
          <span className="text-xs text-muted-foreground">{compact(post.views)} views · {compact(post.likes)} likes · {compact(post.comments)} comments</span>
          {post.permalink && (
            <a href={post.permalink} target="_blank" rel="noreferrer" className="text-xs inline-flex items-center gap-1 text-primary hover:underline">
              Open post <ExternalLink className="h-3 w-3" />
            </a>
          )}
        </div>
      </div>
      <div className="p-5 space-y-3">
        <h3 className="text-xs font-bold uppercase tracking-widest text-muted-foreground flex items-center gap-2">
          <Film className="h-3.5 w-3.5" /> Matching finished episodes
        </h3>
        <p className="text-sm text-muted-foreground">{unmatchedReasonDetail(post.unmatched_reason, post.relevance)}</p>
        {post.relevance_reason && <p className="text-xs text-muted-foreground"><span className="font-semibold">AI judgement:</span> {post.relevance_reason}</p>}
      </div>
    </article>
  );
}

function OpportunityDetail({ opp, canEdit }: { opp: IgTrendOpportunity; canEdit: boolean }) {
  const { toast } = useToast();
  const [, navigate] = useLocation();
  const invalidate = useInvalidate();
  const update = useUpdateInstagramTrendOpportunity();
  const send = useSendInstagramTrendToStudio();
  const style = STATE_STYLE[opp.momentum_state] ?? STATE_STYLE.steady;
  const StateIcon = style.icon;
  const busy = update.isPending || send.isPending;

  const setStatus = (status: "new" | "saved" | "dismissed") =>
    update.mutate({ id: opp.id, data: { status } }, {
      onSuccess: () => invalidate(),
      onError: (e) => toast({ title: "Could not update", description: apiError(e), variant: "destructive" }),
    });

  const toStudio = () =>
    send.mutate({ id: opp.id, data: {} }, {
      onSuccess: (res) => { invalidate(); navigate(`/studio/${res.project_id}`); },
      onError: (e) => toast({ title: "Could not send to Studio", description: apiError(e), variant: "destructive" }),
    });

  return (
    <article className="overflow-hidden" data-testid={`opportunity-${opp.id}`}>
      <div className="grid lg:grid-cols-[minmax(0,5fr)_minmax(0,7fr)]">
        {/* Instagram side */}
        <div className="p-5 border-b lg:border-b-0 lg:border-r border-border space-y-3">
          <div className="flex items-center gap-3 min-w-0">
            {opp.account_picture_url ? (
              <img src={opp.account_picture_url} alt="" className="h-9 w-9 rounded-full object-cover border border-border"
                   onError={(e) => { (e.target as HTMLImageElement).style.visibility = "hidden"; }} />
            ) : (
              <div className="h-9 w-9 rounded-full bg-muted flex items-center justify-center"><Instagram className="h-4 w-4" /></div>
            )}
            <div className="min-w-0">
              <a href={`https://www.instagram.com/${opp.account_username}/`} target="_blank" rel="noreferrer"
                 className="font-semibold text-sm hover:underline truncate block">@{opp.account_username}</a>
              <p className="text-xs text-muted-foreground truncate">
                {opp.account_name ?? ""}{opp.account_followers != null ? ` · ${compact(opp.account_followers)} followers` : ""}
              </p>
            </div>
            <span className="ml-auto text-xs text-muted-foreground shrink-0">{relativeTime(opp.posted_at)}</span>
          </div>

          <div className="flex gap-3">
            {opp.thumbnail_url && (
              <a href={opp.permalink ?? undefined} target="_blank" rel="noreferrer" className="shrink-0">
                <img src={opp.thumbnail_url} alt="" loading="lazy"
                     className="h-40 w-32 object-cover rounded-lg border border-border bg-muted"
                     onError={(e) => { (e.target as HTMLImageElement).style.display = "none"; }} />
              </a>
            )}
            <p className="text-sm leading-relaxed line-clamp-6 whitespace-pre-line">{opp.caption || "No caption"}</p>
          </div>

          <div className="flex flex-wrap gap-2 items-center">
            <Badge variant="outline" className={`gap-1 ${style.cls}`} title="Measured from repeated view-count snapshots of this post">
              <StateIcon className="h-3.5 w-3.5" /> {momentumLabel(opp)}
            </Badge>
            {opp.relevance != null && (
              <Badge variant="outline" title="AI judgement of fit with Christian values and entertainment">
                Fit {Math.round(opp.relevance)}/100
              </Badge>
            )}
            <span className="text-xs text-muted-foreground">
              {compact(opp.views)} views · {compact(opp.likes)} likes · {compact(opp.comments)} comments
            </span>
            {opp.permalink && (
              <a href={opp.permalink} target="_blank" rel="noreferrer" className="text-xs inline-flex items-center gap-1 text-primary hover:underline">
                Open post <ExternalLink className="h-3 w-3" />
              </a>
            )}
          </div>
          {opp.theme && <p className="text-xs"><span className="font-semibold">Theme:</span> {opp.theme}</p>}
          {opp.relevance_reason && <p className="text-xs text-muted-foreground"><span className="font-semibold">Why it fits:</span> {opp.relevance_reason}</p>}
        </div>

        {/* Library side */}
        <div className="p-5 space-y-3 flex flex-col">
          <h3 className="text-xs font-bold uppercase tracking-widest text-muted-foreground flex items-center gap-2">
            <Film className="h-3.5 w-3.5" /> Matching finished episodes
          </h3>
          {opp.matches.length === 0 ? (
            <p className="text-sm text-muted-foreground">
              {opp.matched_at ? "No finished episode discusses this closely enough." : "Matching against the library on the next run."}
            </p>
          ) : (
            <ul className="space-y-3">
              {opp.matches.map((m) => (
                <li key={m.media_id} className="flex gap-3">
                  <Link href={momentHref(m.media_id, m.start_time)} className="shrink-0">
                    {m.thumbnail_url ? (
                      <img src={`/api/thumbnails/${m.thumbnail_url}`} alt="" className="h-16 w-28 rounded-md object-cover border border-border" />
                    ) : (
                      <div className="h-16 w-28 rounded-md bg-muted border border-border flex items-center justify-center text-[10px] text-muted-foreground">No preview</div>
                    )}
                  </Link>
                  <div className="min-w-0 space-y-1">
                    <Link href={momentHref(m.media_id, m.start_time)} className="text-sm font-semibold hover:underline truncate block">
                      {m.title ?? m.media_id}
                    </Link>
                    <p className="text-xs text-muted-foreground">
                      {formatTimecode(m.start_time)}–{formatTimecode(m.end_time)} · {broadcastText(m.broadcast_status, m.air_date)} · match {Math.round(m.score * 100)}%
                    </p>
                    <p className="text-xs leading-relaxed line-clamp-3">“{m.text}”</p>
                  </div>
                </li>
              ))}
            </ul>
          )}

          {canEdit && (
            <div className="flex flex-wrap gap-2 pt-2 mt-auto">
              {opp.status === "sent" ? (
                opp.project_id && (
                  <Button size="sm" variant="secondary" onClick={() => navigate(`/studio/${opp.project_id}`)}>
                    <Send className="h-4 w-4 mr-1" /> Open in Studio
                  </Button>
                )
              ) : (
                <>
                  <Button size="sm" onClick={toStudio} disabled={busy || opp.matches.length === 0} data-testid={`send-studio-${opp.id}`}>
                    <Send className="h-4 w-4 mr-1" /> Send to Studio
                  </Button>
                  {opp.status !== "saved" && (
                    <Button size="sm" variant="outline" onClick={() => setStatus("saved")} disabled={busy}>
                      <Bookmark className="h-4 w-4 mr-1" /> Save
                    </Button>
                  )}
                  {opp.status === "dismissed" || opp.status === "saved" ? (
                    <Button size="sm" variant="ghost" onClick={() => setStatus("new")} disabled={busy}>
                      <Undo2 className="h-4 w-4 mr-1" /> {opp.status === "saved" ? "Unsave" : "Restore"}
                    </Button>
                  ) : null}
                  {opp.status !== "dismissed" && (
                    <Button size="sm" variant="ghost" onClick={() => setStatus("dismissed")} disabled={busy}>
                      <X className="h-4 w-4 mr-1" /> Dismiss
                    </Button>
                  )}
                </>
              )}
            </div>
          )}
        </div>
      </div>
    </article>
  );
}

function AccountsPanel({ canEdit }: { canEdit: boolean }) {
  const { toast } = useToast();
  const invalidate = useInvalidate();
  const [open, setOpen] = useState(false);
  const [username, setUsername] = useState("");
  const { data: accounts, refetch } = useListInstagramTrendAccounts(undefined, {
    query: { enabled: open, queryKey: getListInstagramTrendAccountsQueryKey() },
  });
  const add = useAddInstagramTrendAccount();
  const update = useUpdateInstagramTrendAccount();

  const done = () => { refetch(); invalidate(); };
  const setStatus = (a: IgTrendAccount, status: "tracked" | "excluded") =>
    update.mutate({ id: a.id, data: { status } }, {
      onSuccess: done,
      onError: (e) => toast({ title: "Could not update account", description: apiError(e), variant: "destructive" }),
    });

  const order = ["tracked", "candidate", "unavailable", "rejected", "excluded"];
  const sorted = [...(accounts ?? [])].sort((a, b) => order.indexOf(a.status) - order.indexOf(b.status));

  return (
    <section className="border border-border rounded-2xl bg-card">
      <button type="button" onClick={() => setOpen((o) => !o)} className="w-full flex items-center gap-2 px-5 py-4 text-left">
        <Users className="h-4 w-4" />
        <span className="font-semibold">Discovered accounts</span>
        <span className="text-xs text-muted-foreground">Found automatically; adding or excluding is optional</span>
        {open ? <ChevronUp className="h-4 w-4 ml-auto" /> : <ChevronDown className="h-4 w-4 ml-auto" />}
      </button>
      {open && (
        <div className="border-t border-border p-5 space-y-4">
          {canEdit && (
            <form className="flex gap-2 max-w-md" onSubmit={(e) => {
              e.preventDefault();
              if (!username.trim()) return;
              add.mutate({ data: { username } }, {
                onSuccess: () => { setUsername(""); done(); toast({ title: "Account queued for verification" }); },
                onError: (err) => toast({ title: "Could not add account", description: apiError(err), variant: "destructive" }),
              });
            }}>
              <Input value={username} onChange={(e) => setUsername(e.target.value)} placeholder="@username or profile link" />
              <Button type="submit" variant="outline" disabled={add.isPending}><Plus className="h-4 w-4 mr-1" /> Add</Button>
            </form>
          )}
          {!sorted.length ? (
            <p className="text-sm text-muted-foreground">No accounts discovered yet.</p>
          ) : (
            <div className="divide-y divide-border/60 max-h-[28rem] overflow-y-auto">
              {sorted.map((a) => (
                <div key={a.id} className="py-2.5 flex items-start gap-3 text-sm">
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-2 flex-wrap">
                      <a href={`https://www.instagram.com/${a.username}/`} target="_blank" rel="noreferrer" className="font-semibold hover:underline">@{a.username}</a>
                      <Badge variant="outline" className="text-[10px] capitalize">{a.status}</Badge>
                      {a.relevance != null && <span className="text-xs text-muted-foreground">fit {Math.round(a.relevance)}</span>}
                      {a.followers != null && <span className="text-xs text-muted-foreground">{compact(a.followers)} followers</span>}
                    </div>
                    <p className="text-xs text-muted-foreground truncate">
                      {a.relevance_reason || a.last_error || a.discovered_via || ""}
                    </p>
                  </div>
                  {canEdit && (
                    a.status === "excluded" ? null : (
                      <div className="flex gap-1 shrink-0">
                        {a.status === "rejected" && (
                          <Button size="sm" variant="ghost" onClick={() => setStatus(a, "tracked")}>Track</Button>
                        )}
                        <Button size="sm" variant="ghost" onClick={() => setStatus(a, "excluded")}>Exclude</Button>
                      </div>
                    )
                  )}
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </section>
  );
}

export default function TrendsPage() {
  const canEdit = useCanEdit();
  const { toast } = useToast();
  const invalidate = useInvalidate();
  const [status, setStatus] = useState<GetInstagramTrendsStatus>("active");
  const [airedOnly, setAiredOnly] = useState(false);
  const [timeWindow, setTimeWindow] = useState<TimeFilter>("all");
  const [openId, setOpenId] = useState<string | null>(null);
  const [openPostId, setOpenPostId] = useState<string | null>(null);
  const params = { status, aired_only: airedOnly, limit: 1000 };
  const { data, isLoading, error } = useGetInstagramTrends(params, {
    query: {
      queryKey: getGetInstagramTrendsQueryKey(params),
      refetchInterval: (q) => (["pending", "running"].includes(q.state.data?.last_run?.status ?? "") ? 5000 : 60000),
    },
  });
  const refresh = useRefreshInstagramTrends();
  const run = data?.last_run;
  const running = run && ["pending", "running"].includes(run.status);
  const openOpp = data?.opportunities.find((o) => o.id === openId) ?? null;
  const otherPosts = data?.other_posts ?? [];
  const openPost = otherPosts.find((p) => p.post_id === openPostId) ?? null;
  const totalPosts = (data?.opportunities.length ?? 0) + otherPosts.length;
  const tiles = sortByTrending(withinWindow([
    ...(data?.opportunities ?? []).map((o) => ({ ...o, key: `o-${o.id}`, opp: o, post: null })),
    ...otherPosts.map((p) => ({ ...p, momentum_state: undefined, velocity_per_hour: null, key: `p-${p.post_id}`, opp: null, post: p })),
  ], timeWindow));
  const shownMatched = tiles.filter((t) => t.opp).length;

  return (
    <div className="flex-1 min-h-0 min-w-0 overflow-y-auto overflow-x-hidden">
    <div className="p-6 md:p-8 space-y-6 w-full">
      <header className="flex flex-wrap items-start gap-4">
        <div>
          <h1 className="text-2xl font-bold flex items-center gap-2"><Instagram className="h-6 w-6 text-pink-500" /> Instagram Trends</h1>
          <p className="text-sm text-muted-foreground mt-1 max-w-2xl">
            Christian values and entertainment. Accounts are discovered automatically, posts are measured over time to spot what is
            rising, and relevant posts are matched to OBTV’s finished episodes for clips.
          </p>
        </div>
        {canEdit && (
          <Button className="ml-auto" variant="outline" disabled={!!running || refresh.isPending}
                  onClick={() => refresh.mutate(undefined, {
                    onSuccess: () => invalidate(),
                    onError: (e) => toast({ title: "Could not start a run", description: apiError(e), variant: "destructive" }),
                  })}>
            <RefreshCw className={`h-4 w-4 mr-2 ${running ? "animate-spin" : ""}`} /> {running ? `Running ${Math.round(run?.progress ?? 0)}%` : "Run now"}
          </Button>
        )}
      </header>

      {data && !data.instagram_configured && (
        <div className="flex gap-3 rounded-xl border border-amber-500/40 bg-amber-500/10 p-4 text-sm">
          <AlertTriangle className="h-5 w-5 text-amber-500 shrink-0" />
          <div>
            <p className="font-semibold">Instagram access is not connected on this server</p>
            <p className="text-muted-foreground">
              Discovery is collecting candidate accounts from web search, but they cannot be verified or measured until the server has a
              Meta access token and the Instagram business account ID it belongs to (META_ACCESS_TOKEN, META_IG_USER_ID).
              No Instagram data is shown until then.
            </p>
          </div>
        </div>
      )}
      {data && !data.llm_configured && (
        <div className="flex gap-3 rounded-xl border border-amber-500/40 bg-amber-500/10 p-4 text-sm">
          <AlertTriangle className="h-5 w-5 text-amber-500 shrink-0" />
          <p>The self-hosted language model is not configured, so accounts and posts cannot be judged for relevance.</p>
        </div>
      )}

      {data && (
        <div className="flex flex-wrap gap-x-6 gap-y-2 text-sm text-muted-foreground">
          <span><b className="text-foreground">{data.accounts.tracked}</b> tracked accounts</span>
          <span><b className="text-foreground">{data.accounts.candidate}</b> awaiting verification</span>
          <span>{data.accounts.rejected} off-niche · {data.accounts.unavailable} unavailable</span>
          {run && (
            <span className={run.status === "error" ? "text-destructive" : ""} title={run.logs.join("\n")}>
              Last run {relativeTime(run.finished_at ?? run.started_at ?? run.created_at)}: {run.status}
              {run.error_message ? ` — ${run.error_message}` : ""}
            </span>
          )}
        </div>
      )}

      <div className="flex flex-wrap items-center gap-3">
        <div className="inline-flex rounded-lg border border-border p-0.5 bg-muted/40">
          {STATUS_TABS.map((t) => (
            <button key={t.value} type="button" onClick={() => setStatus(t.value)}
                    className={`px-3 py-1.5 text-sm rounded-md ${status === t.value ? "bg-background shadow-sm font-semibold" : "text-muted-foreground"}`}>
              {t.label}
            </button>
          ))}
        </div>
        <div className="inline-flex flex-wrap rounded-lg border border-border p-0.5 bg-muted/40" role="group" aria-label="Posted within">
          {TIME_FILTERS.map((f) => (
            <button key={f.value} type="button" onClick={() => setTimeWindow(f.value)} data-testid={`time-filter-${f.value}`}
                    className={`px-3 py-1.5 text-sm rounded-md ${timeWindow === f.value ? "bg-background shadow-sm font-semibold" : "text-muted-foreground"}`}>
              {f.label}
            </button>
          ))}
        </div>
        <div className="flex items-center gap-2 ml-auto">
          <Switch id="aired-only" checked={airedOnly} onCheckedChange={setAiredOnly} />
          <Label htmlFor="aired-only" className="text-sm">Aired episodes only</Label>
        </div>
      </div>

      {isLoading ? (
        <p className="text-sm text-muted-foreground">Loading…</p>
      ) : error ? (
        <p className="text-sm text-destructive">Could not load trends: {apiError(error)}</p>
      ) : !totalPosts ? (
        <div className="rounded-2xl border border-dashed border-border p-10 text-center text-sm text-muted-foreground">
          {status === "active"
            ? `No viral videos yet. Only Instagram videos with ${compact(data?.min_views)}+ views are shown; they appear after tracked accounts are polled.`
            : "Nothing here."}
        </div>
      ) : !tiles.length ? (
        <div className="rounded-2xl border border-dashed border-border p-10 text-center text-sm text-muted-foreground">
          No viral videos posted in the {TIME_FILTERS.find((f) => f.value === timeWindow)?.label.toLowerCase()}. Try a longer time range.
        </div>
      ) : (
        <>
          <p className="text-xs text-muted-foreground">
            {tiles.length} viral videos ({compact(data?.min_views)}+ views){timeWindow !== "all" ? ` posted in the ${TIME_FILTERS.find((f) => f.value === timeWindow)?.label.toLowerCase()}` : ""} · {shownMatched} with matching episodes · highest trending first (views per hour) · click a video to see details
          </p>
          <div className="grid gap-4 grid-cols-[repeat(auto-fill,minmax(200px,1fr))]">
            {tiles.map((t) => t.opp
              ? <OpportunityTile key={t.key} opp={t.opp} onOpen={() => setOpenId(t.opp.id)} />
              : <OtherPostTile key={t.key} post={t.post!} onOpen={() => setOpenPostId(t.post!.post_id)} />)}
          </div>
        </>
      )}

      <AccountsPanel canEdit={canEdit} />
    </div>
    <Dialog open={!!openOpp} onOpenChange={(o) => { if (!o) setOpenId(null); }}>
      <DialogContent className="max-w-5xl w-[calc(100vw-2rem)] max-h-[90vh] overflow-y-auto p-0">
        {openOpp && (
          <>
            <DialogTitle className="sr-only">Instagram post by @{openOpp.account_username}</DialogTitle>
            <DialogDescription className="sr-only">Post details and matching finished episodes</DialogDescription>
            <OpportunityDetail opp={openOpp} canEdit={canEdit} />
          </>
        )}
      </DialogContent>
    </Dialog>
    <Dialog open={!!openPost} onOpenChange={(o) => { if (!o) setOpenPostId(null); }}>
      <DialogContent className="max-w-5xl w-[calc(100vw-2rem)] max-h-[90vh] overflow-y-auto p-0">
        {openPost && (
          <>
            <DialogTitle className="sr-only">Instagram post by @{openPost.account_username}</DialogTitle>
            <DialogDescription className="sr-only">Post details; no matching finished episodes</DialogDescription>
            <OtherPostDetail post={openPost} />
          </>
        )}
      </DialogContent>
    </Dialog>
    </div>
  );
}
