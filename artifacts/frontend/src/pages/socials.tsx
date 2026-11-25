import { useEffect, useRef, useState } from "react";
import {
  useGetSocialsOverview,
  getGetSocialsOverviewQueryKey,
  useGetSocialChannelHistory,
  useListSocialChannelPosts,
  useCreateSocialProgram,
  useUpdateSocialProgram,
  useDeleteSocialProgram,
  useCreateSocialChannel,
  useUpdateSocialChannel,
  useDeleteSocialChannel,
  useRefreshSocials,
  useGenerateSocialsInsights,
  useGetSocialsInsights,
  getGetSocialsInsightsQueryKey,
  useListJobs,
  getListJobsQueryKey,
  type SocialChannelOverview,
  type SocialChannelInputPlatform,
} from "@workspace/api-client-react";
import { useQueryClient } from "@tanstack/react-query";
import {
  Share2,
  RefreshCw,
  Plus,
  Pencil,
  Trash2,
  ExternalLink,
  Youtube,
  Instagram,
  Facebook,
  Music2,
  AlertTriangle,
  Sparkles,
  ChevronDown,
  ChevronUp,
  CheckCircle2,
  XCircle,
  Lightbulb,
} from "lucide-react";
import {
  ResponsiveContainer,
  AreaChart,
  Area,
  XAxis,
  YAxis,
  Tooltip as ChartTooltip,
  CartesianGrid,
} from "recharts";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Dialog, DialogContent, DialogHeader, DialogTitle, DialogFooter,
} from "@/components/ui/dialog";
import {
  Select, SelectContent, SelectItem, SelectTrigger, SelectValue,
} from "@/components/ui/select";
import { useToast } from "@/hooks/use-toast";
import { useCanEdit } from "@/lib/auth";
import { ChannelAnalysis } from "@/components/social-channel-analysis";
import { percent, perWeek, rollup, signedCompact } from "@/lib/social-stats";

const PLATFORM_META: Record<string, { label: string; icon: typeof Youtube; color: string }> = {
  youtube: { label: "YouTube", icon: Youtube, color: "text-red-500" },
  instagram: { label: "Instagram", icon: Instagram, color: "text-pink-500" },
  facebook: { label: "Facebook", icon: Facebook, color: "text-blue-500" },
  tiktok: { label: "TikTok", icon: Music2, color: "text-teal-400" },
};

function fmt(v: number | null | undefined): string {
  if (v == null) return "—";
  return new Intl.NumberFormat("en", { notation: "compact", maximumFractionDigits: 1 }).format(v);
}

/** Ease-out count-up for hero/vital numbers. */
function useCountUp(target: number, duration = 900): number {
  const [value, setValue] = useState(0);
  const started = useRef<number | null>(null);
  useEffect(() => {
    let raf = 0;
    started.current = null;
    const step = (t: number) => {
      if (started.current === null) started.current = t;
      const p = Math.min(1, (t - started.current) / duration);
      setValue(target * (1 - Math.pow(1 - p, 3)));
      if (p < 1) raf = requestAnimationFrame(step);
    };
    raf = requestAnimationFrame(step);
    return () => cancelAnimationFrame(raf);
  }, [target, duration]);
  return value;
}

function Delta({ value, suffix }: { value: number | null | undefined; suffix: string }) {
  if (value == null) return <span className="text-muted-foreground">— {suffix}</span>;
  const cls = value > 0 ? "text-emerald-400" : value < 0 ? "text-red-400" : "text-muted-foreground";
  return <span className={cls}>{signedCompact(value)} {suffix}</span>;
}

/** Compact metric for the channel row. */
function RowStat({ value, label, sub, className }: { value: string; label: string; sub?: React.ReactNode; className?: string }) {
  return (
    <div className={`text-left md:text-right min-w-[5.5rem] ${className ?? ""}`}>
      <div className="text-2xl font-bold tabular-nums tracking-tight">{value}</div>
      <div className="text-[11px] font-bold uppercase tracking-widest text-muted-foreground mt-1 whitespace-nowrap">{label}</div>
      {sub && <div className="text-[11px] font-semibold tabular-nums mt-0.5 whitespace-nowrap">{sub}</div>}
    </div>
  );
}

function StatCard({ label, value, hint }: { label: string; value: React.ReactNode; hint?: string }) {
  return (
    <div className="rounded-xl border border-border bg-card px-4 py-3 shadow-sm min-w-0">
      <div className="text-[11px] font-bold uppercase tracking-widest text-muted-foreground truncate">{label}</div>
      <div className="text-xl font-bold tabular-nums tracking-tight mt-1 truncate">{value}</div>
      {hint && <div className="text-[11px] text-muted-foreground mt-0.5 truncate">{hint}</div>}
    </div>
  );
}

function ChannelStatsGrid({ channel }: { channel: SocialChannelOverview }) {
  const st = channel.stats;
  const lastPost = st.last_post_at ? new Date(st.last_post_at).toLocaleDateString(undefined, { month: "short", day: "numeric" }) : "—";
  return (
    <div className="space-y-4">
      <div className="grid gap-3 grid-cols-2 sm:grid-cols-3 lg:grid-cols-6">
        <StatCard label="Followers · 7 days" value={<Delta value={st.followers_change_7d} suffix="" />} />
        <StatCard label="Followers · 30 days" value={<Delta value={st.followers_change_30d} suffix="" />} />
        <StatCard label="Posts · 30 days" value={st.posts_30d} hint={`${perWeek(st.posts_per_week)} per week · last ${lastPost}`} />
        <StatCard label="Views · 30-day posts" value={fmt(st.views_30d)} hint={`avg ${fmt(st.avg_views_per_post)} per post`} />
        <StatCard label="Avg likes / post" value={fmt(st.avg_likes_per_post)} hint={`${fmt(st.likes_30d)} total`} />
        <StatCard label="Avg comments / post" value={fmt(st.avg_comments_per_post)} hint={`${fmt(st.comments_30d)} total`} />
        <StatCard label="Engagement rate" value={percent(st.engagement_rate)} hint="likes + comments ÷ views" />
        <StatCard label="Lifetime views" value={fmt(channel.latest?.total_views)} hint={channel.latest?.total_views == null ? "not reported by platform" : undefined} />
        <StatCard label="Total posts" value={fmt(channel.latest?.posts_count)} />
      </div>
      {st.top_post && (
        <a href={st.top_post.url ?? undefined} target="_blank" rel="noreferrer"
           className="flex items-center gap-4 rounded-xl border border-border bg-card px-4 py-3 shadow-sm hover:border-primary/50 transition-colors min-w-0">
          {st.top_post.thumbnail_url && (
            <img src={st.top_post.thumbnail_url} alt="" loading="lazy" className="h-12 w-20 rounded-lg object-cover shrink-0 border border-border/50"
                 onError={(e) => { (e.target as HTMLImageElement).style.visibility = "hidden"; }} />
          )}
          <div className="min-w-0 flex-1">
            <div className="text-[11px] font-bold uppercase tracking-widest text-muted-foreground">Top post · last 30 days</div>
            <div className="font-semibold truncate">{st.top_post.title ?? "Untitled"}</div>
          </div>
          <div className="text-right shrink-0">
            <div className="text-lg font-bold tabular-nums">{fmt(st.top_post.views)}</div>
            <div className="text-[11px] font-bold uppercase tracking-widest text-muted-foreground">views</div>
          </div>
        </a>
      )}
    </div>
  );
}

type PostSortKey = "views" | "likes" | "comments" | "published_at";

function ChannelDetail({ channel }: { channel: SocialChannelOverview }) {
  const { data: history } = useGetSocialChannelHistory(channel.id, { days: 90 });
  const { data: posts } = useListSocialChannelPosts(channel.id, { limit: 50 });
  const meta = PLATFORM_META[channel.platform] ?? PLATFORM_META.youtube;
  const [sortKey, setSortKey] = useState<PostSortKey>("published_at");
  const [sortDesc, setSortDesc] = useState(true);

  const toggleSort = (key: PostSortKey) => {
    if (key === sortKey) setSortDesc((d) => !d);
    else { setSortKey(key); setSortDesc(true); }
  };

  const sortedPosts = [...(posts ?? [])].sort((a, b) => {
    const va = sortKey === "published_at"
      ? (a.published_at ? new Date(a.published_at).getTime() : -Infinity)
      : (a[sortKey] ?? -Infinity);
    const vb = sortKey === "published_at"
      ? (b.published_at ? new Date(b.published_at).getTime() : -Infinity)
      : (b[sortKey] ?? -Infinity);
    return sortDesc ? (vb as number) - (va as number) : (va as number) - (vb as number);
  });

  const SortHeader = ({ label, k, className }: { label: string; k: PostSortKey; className?: string }) => (
    <th className={`font-bold tracking-wide px-5 py-3 ${className ?? ""}`}>
      <button
        type="button"
        onClick={() => toggleSort(k)}
        className={`inline-flex items-center gap-1 hover:text-foreground transition-colors ${sortKey === k ? "text-foreground" : ""}`}
        data-testid={`sort-posts-${k}`}
      >
        {label}
        {sortKey === k && (sortDesc ? <ChevronDown className="w-3.5 h-3.5" /> : <ChevronUp className="w-3.5 h-3.5" />)}
      </button>
    </th>
  );

  const chartData = (history ?? []).map((s) => ({
    date: new Date(s.fetched_at).toLocaleDateString("en", { month: "short", day: "numeric" }),
    followers: s.followers ?? 0,
  }));

  return (
    <div className="space-y-8">
      <ChannelStatsGrid channel={channel} />
      {channel.platform === "youtube" && <ChannelAnalysis channel={channel} />}
      
      {chartData.length > 1 && (
        <div className="h-64 border border-border rounded-2xl bg-card p-4 shadow-sm">
          <ResponsiveContainer width="100%" height="100%">
            <AreaChart data={chartData} margin={{ top: 8, right: 8, bottom: 0, left: 0 }}>
              <defs>
                <linearGradient id={`grad-${channel.id}`} x1="0" y1="0" x2="0" y2="1">
                  <stop offset="0%" stopColor="hsl(var(--primary))" stopOpacity={0.4} />
                  <stop offset="100%" stopColor="hsl(var(--primary))" stopOpacity={0} />
                </linearGradient>
              </defs>
              <CartesianGrid strokeDasharray="3 3" stroke="hsl(var(--border))" vertical={false} />
              <XAxis dataKey="date" tick={{ fontSize: 11, fill: "hsl(var(--muted-foreground))", fontWeight: 600 }} tickLine={false} axisLine={false} minTickGap={40} />
              <YAxis tick={{ fontSize: 11, fill: "hsl(var(--muted-foreground))", fontWeight: 600 }} tickLine={false} axisLine={false} tickFormatter={(v: number) => fmt(v)} width={48} domain={["auto", "auto"]} />
              <ChartTooltip
                contentStyle={{ background: "hsl(var(--popover))", border: "1px solid hsl(var(--border))", borderRadius: 8, fontSize: 12, fontWeight: 600 }}
                formatter={(v: number) => [new Intl.NumberFormat().format(v), "Followers"]}
              />
              <Area type="monotone" dataKey="followers" stroke="hsl(var(--primary))" strokeWidth={2.5} fill={`url(#grad-${channel.id})`} />
            </AreaChart>
          </ResponsiveContainer>
        </div>
      )}

      <div>
        <h4 className="text-lg font-bold mb-4 flex items-center gap-2">
          <meta.icon className={`w-5 h-5 ${meta.color}`} /> Recent posts
        </h4>
        {!posts?.length ? (
          <p className="text-sm text-muted-foreground font-medium">No post data yet — sync to fetch recent posts.</p>
        ) : (
          <div className="border border-border rounded-2xl overflow-hidden bg-card shadow-sm">
            <table className="w-full text-sm">
              <thead className="bg-muted/30 text-muted-foreground text-[11px] uppercase tracking-widest">
                <tr>
                  <th className="text-left font-bold px-5 py-3">Post</th>
                  <SortHeader label="Views" k="views" className="text-right w-24" />
                  <SortHeader label="Likes" k="likes" className="text-right w-24" />
                  <SortHeader label="Comments" k="comments" className="text-right w-28 hidden sm:table-cell" />
                  <SortHeader label="Published" k="published_at" className="text-right w-32" />
                </tr>
              </thead>
              <tbody className="divide-y divide-border/50">
                {sortedPosts.map((p) => (
                  <tr key={p.id} className="hover:bg-muted/20 transition-colors group">
                    <td className="px-5 py-3 max-w-0">
                      <div className="flex items-center gap-4 min-w-0">
                        {p.thumbnail_url ? (
                          <div className="relative h-12 w-20 shrink-0 rounded-lg overflow-hidden border border-border/50">
                            <img
                              src={p.thumbnail_url}
                              alt=""
                              loading="lazy"
                              className="w-full h-full object-cover transition-transform duration-500 group-hover:scale-105"
                              onError={(e) => { (e.target as HTMLImageElement).style.visibility = "hidden"; }}
                            />
                          </div>
                        ) : (
                          <div className="w-20 h-12 rounded-lg bg-muted/60 flex items-center justify-center shrink-0 border border-border/50">
                            <meta.icon className={`w-5 h-5 opacity-50 ${meta.color}`} />
                          </div>
                        )}
                        <div className="truncate font-semibold group-hover:text-primary transition-colors pr-2">
                          {p.title ?? p.external_id}
                        </div>
                        {p.url && (
                          <a href={p.url} target="_blank" rel="noreferrer" className="text-muted-foreground hover:text-primary shrink-0 opacity-0 group-hover:opacity-100 transition-all ml-auto">
                            <ExternalLink className="w-4 h-4" />
                          </a>
                        )}
                      </div>
                    </td>
                    <td className="px-5 py-3 text-right font-bold tabular-nums">{fmt(p.views)}</td>
                    <td className="px-5 py-3 text-right font-bold tabular-nums">{fmt(p.likes)}</td>
                    <td className="px-5 py-3 text-right font-bold tabular-nums hidden sm:table-cell">{fmt(p.comments)}</td>
                    <td className="px-5 py-3 text-right text-muted-foreground whitespace-nowrap text-xs font-bold tracking-wide">
                      {p.published_at ? new Date(p.published_at).toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: 'numeric' }) : "—"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}

export default function Socials() {
  const { toast } = useToast();
  const queryClient = useQueryClient();
  const canEdit = useCanEdit();

  const { data: overview, isLoading } = useGetSocialsOverview();

  const { data: jobs } = useListJobs(
    { limit: 25 },
    { query: { queryKey: getListJobsQueryKey({ limit: 25 }), refetchInterval: (q) => {
      const j = q.state.data?.find((x) => x.job_type === "social_sync");
      return j && (j.status === "pending" || j.status === "running") ? 3000 : false;
    } } },
  );
  const syncJob = jobs?.find((j) => j.job_type === "social_sync");
  const activeSync = syncJob && (syncJob.status === "pending" || syncJob.status === "running");

  const invalidate = () => {
    queryClient.invalidateQueries({ queryKey: getGetSocialsOverviewQueryKey() });
    queryClient.invalidateQueries({ queryKey: [`/api/socials`], exact: false });
  };

  const wasSyncing = useRef(false);
  useEffect(() => {
    if (wasSyncing.current && !activeSync) invalidate();
    wasSyncing.current = !!activeSync;
  }, [activeSync]); // eslint-disable-line react-hooks/exhaustive-deps

  const refresh = useRefreshSocials({
    mutation: {
      onSuccess: () => {
        toast({ title: "Sync started", description: "Fetching latest channel and post metrics." });
        queryClient.invalidateQueries({ queryKey: [`/api/jobs`], exact: false });
      },
      onError: () => toast({ title: "Could not start sync", variant: "destructive" }),
    },
  });

  const createProgram = useCreateSocialProgram({ mutation: { onSuccess: invalidate } });
  const updateProgram = useUpdateSocialProgram({ mutation: { onSuccess: invalidate } });
  const deleteProgram = useDeleteSocialProgram({ mutation: { onSuccess: invalidate } });
  const createChannel = useCreateSocialChannel({
    mutation: {
      onSuccess: () => { invalidate(); setChannelDialog(null); },
      onError: () => toast({ title: "Could not add channel", variant: "destructive" }),
    },
  });
  const updateChannel = useUpdateSocialChannel({
    mutation: { onSuccess: () => { invalidate(); setChannelDialog(null); } },
  });
  const deleteChannel = useDeleteSocialChannel({ mutation: { onSuccess: invalidate } });

  const pollTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const [insightsPolling, setInsightsPolling] = useState(false);
  const insights = useGenerateSocialsInsights({
    mutation: {
      onSuccess: (data) => {
        if (data.status === "running") {
          setInsightsPolling(true);
          pollTimer.current = setTimeout(() => insights.mutate(), 5000);
        } else {
          setInsightsPolling(false);
          queryClient.invalidateQueries({ queryKey: getGetSocialsInsightsQueryKey() });
        }
      },
      onError: () => {
        if (pollTimer.current) clearTimeout(pollTimer.current);
        setInsightsPolling(false);
        toast({ title: "Could not generate insights", variant: "destructive" });
      },
    },
  });
  useEffect(() => () => { if (pollTimer.current) clearTimeout(pollTimer.current); }, []);
  const savedInsights = useGetSocialsInsights({
    query: {
      queryKey: getGetSocialsInsightsQueryKey(),
      retry: false,
      refetchOnWindowFocus: false,
    },
  });
  const insightsBusy = insights.isPending || insightsPolling;
  const insightsReady =
    (!insightsPolling && insights.data?.status === "ready" ? insights.data : null)
    ?? (savedInsights.data?.status === "ready" ? savedInsights.data : null);

  const [programDialog, setProgramDialog] = useState<{ id?: string; name: string } | null>(null);
  const [channelDialog, setChannelDialog] = useState<{
    id?: string; program_id: string; platform: SocialChannelInputPlatform; handle: string; url: string;
  } | null>(null);
  const [expanded, setExpanded] = useState<string | null>(null);

  const configWarnings: string[] = [];
  if (overview && !overview.youtube_configured) configWarnings.push("YouTube (YOUTUBE_API_KEY)");
  if (overview && !overview.meta_configured) configWarnings.push("Instagram/Facebook (META_ACCESS_TOKEN)");
  if (overview && !overview.tiktok_configured) configWarnings.push("TikTok (TIKTOK_ACCESS_TOKEN)");

  const totalFollowers = overview?.programs.reduce((sum, p) => 
    sum + p.channels.reduce((cs, c) => cs + (c.latest?.followers ?? 0), 0)
  , 0) ?? 0;
  
  const totalViews = overview?.programs.reduce((sum, p) => 
    sum + p.channels.reduce((cs, c) => cs + (c.latest?.total_views ?? 0), 0)
  , 0) ?? 0;

  const allStats = overview?.programs.flatMap((p) => p.channels.map((c) => c.stats)) ?? [];
  const totals = rollup(allStats);

  const animFollowers = useCountUp(totalFollowers);
  const animViews = useCountUp(totalViews);

  return (
    <div className="flex-1 overflow-y-auto">
      <div className="relative border-b border-border bg-gradient-to-b from-primary/10 via-background to-background overflow-hidden">
        <div
          className="absolute inset-0 opacity-[0.35] pointer-events-none"
          style={{
            backgroundImage:
              "radial-gradient(circle at 20% 0%, hsl(var(--primary) / 0.25), transparent 45%), radial-gradient(circle at 80% 10%, hsl(280 80% 60% / 0.15), transparent 40%)",
          }}
        />
        <div className="relative max-w-7xl mx-auto px-8 pt-16 pb-12 flex flex-col md:flex-row md:items-end justify-between gap-6">
          <div>
            <h1 className="text-4xl font-bold tracking-tight flex items-center gap-3">
              <Share2 className="w-8 h-8 text-primary" /> Socials
            </h1>
            <p className="mt-3 text-muted-foreground text-lg font-medium" data-testid="text-hero-stats">
              <strong className="text-foreground tabular-nums">{fmt(animFollowers)}</strong> total audience · <strong className="text-foreground tabular-nums">{fmt(animViews)}</strong> total views
            </p>
            {overview && (
              <div className="mt-5 flex flex-wrap gap-x-8 gap-y-3" data-testid="hero-stat-strip">
                {[
                  { label: "Followers · 7 days", value: <Delta value={totals.followersChange7d} suffix="" /> },
                  { label: "Views · 30-day posts", value: fmt(totals.views30d) },
                  { label: "Posts · 30 days", value: totals.posts30d },
                  { label: "Engagement rate", value: percent(totals.engagementRate) },
                ].map((x) => (
                  <div key={x.label}>
                    <div className="text-xl font-bold tabular-nums">{x.value}</div>
                    <div className="text-[11px] font-bold uppercase tracking-widest text-muted-foreground">{x.label}</div>
                  </div>
                ))}
              </div>
            )}
            {overview?.last_synced_at && (
              <p className="text-[11px] font-bold tracking-widest uppercase text-muted-foreground mt-3">
                Last synced {new Date(overview.last_synced_at).toLocaleString()}
              </p>
            )}
          </div>
          <div className="flex items-center gap-3">
            <Button
              variant="outline"
              className="h-10 rounded-xl font-bold tracking-wide"
              onClick={() => insights.mutate()}
              disabled={insightsBusy}
              data-testid="button-ai-insights"
            >
              <Sparkles className={`w-4 h-4 mr-2 text-primary ${insightsBusy ? "animate-pulse" : ""}`} />
              {insightsBusy ? "Analyzing…" : "AI Insights"}
            </Button>
            {canEdit && (
              <Button variant="outline" className="h-10 rounded-xl font-bold tracking-wide" onClick={() => setProgramDialog({ name: "" })} data-testid="button-add-program">
                <Plus className="w-4 h-4 mr-2" /> Program
              </Button>
            )}
            {canEdit && (
              <Button
                className="h-10 rounded-xl font-bold tracking-wide"
                onClick={() => refresh.mutate()}
                disabled={refresh.isPending || !!activeSync}
                data-testid="button-refresh-socials"
              >
                <RefreshCw className={`w-4 h-4 mr-2 ${activeSync ? "animate-spin" : ""}`} />
                {activeSync ? "Syncing…" : "Refresh"}
              </Button>
            )}
          </div>
        </div>
      </div>

      <div className="p-8 max-w-7xl mx-auto space-y-12">
        {configWarnings.length > 0 && (
          <div className="flex items-start gap-3 text-sm text-amber-400/90 bg-amber-400/10 border border-amber-400/20 rounded-xl px-5 py-4 font-medium">
            <AlertTriangle className="w-5 h-5 mt-0.5 shrink-0" />
            <span className="leading-relaxed">Not configured: {configWarnings.join(", ")} — those channels won't sync until the credentials are set on the server.</span>
          </div>
        )}

        {insightsReady && (
          <section>
            <div className="flex items-center justify-between mb-5">
              <h2 className="text-2xl font-bold tracking-tight flex items-center gap-2">
                <Sparkles className="h-6 w-6 text-primary/70" />
                AI Insights
              </h2>
              <span className="text-[11px] font-bold uppercase tracking-widest text-muted-foreground">
                {insightsReady.model_used ? "AI analysis" : "Metrics analysis (AI model unavailable)"} · {new Date(insightsReady.generated_at).toLocaleDateString()}
              </span>
            </div>
            <div className="grid gap-4 md:grid-cols-3 auto-rows-fr">
              <div className="h-full rounded-2xl border border-border bg-gradient-to-br from-emerald-500/10 to-teal-600/5 hover:border-emerald-500/30 transition-all hover:shadow-lg p-6 flex flex-col">
                <h3 className="text-sm font-bold uppercase tracking-widest mb-4 flex items-center gap-2 text-emerald-400">
                  <CheckCircle2 className="w-5 h-5" /> What's working
                </h3>
                {insightsReady.working.length ? (
                  <ul className="space-y-3 text-sm text-foreground/90 font-medium flex-1">
                    {insightsReady.working.map((s, i) => (
                      <li key={i} className="flex gap-3 leading-relaxed">
                        <span className="text-emerald-400 mt-0.5 shrink-0 text-[10px]">❖</span>
                        <span>{s}</span>
                      </li>
                    ))}
                  </ul>
                ) : (
                  <p className="text-sm text-muted-foreground font-medium">Nothing stands out yet.</p>
                )}
              </div>

              <div className="h-full rounded-2xl border border-border bg-gradient-to-br from-red-500/10 to-rose-600/5 hover:border-red-500/30 transition-all hover:shadow-lg p-6 flex flex-col">
                <h3 className="text-sm font-bold uppercase tracking-widest mb-4 flex items-center gap-2 text-red-400">
                  <XCircle className="w-5 h-5" /> What's not working
                </h3>
                {insightsReady.not_working.length ? (
                  <ul className="space-y-3 text-sm text-foreground/90 font-medium flex-1">
                    {insightsReady.not_working.map((s, i) => (
                      <li key={i} className="flex gap-3 leading-relaxed">
                        <span className="text-red-400 mt-0.5 shrink-0 text-[10px]">❖</span>
                        <span>{s}</span>
                      </li>
                    ))}
                  </ul>
                ) : (
                  <p className="text-sm text-muted-foreground font-medium">No problems detected.</p>
                )}
              </div>

              <div className="h-full rounded-2xl border border-border bg-gradient-to-br from-amber-500/10 to-orange-600/5 hover:border-amber-500/30 transition-all hover:shadow-lg p-6 flex flex-col">
                <h3 className="text-sm font-bold uppercase tracking-widest mb-4 flex items-center gap-2 text-amber-400">
                  <Lightbulb className="w-5 h-5" /> Recommendations
                </h3>
                {insightsReady.recommendations.length ? (
                  <ul className="space-y-3 text-sm text-foreground/90 font-medium flex-1">
                    {insightsReady.recommendations.map((s, i) => (
                      <li key={i} className="flex gap-3 leading-relaxed">
                        <span className="text-amber-400 mt-0.5 shrink-0 text-[10px]">❖</span>
                        <span>{s}</span>
                      </li>
                    ))}
                  </ul>
                ) : (
                  <p className="text-sm text-muted-foreground font-medium">Keep up the good work.</p>
                )}
              </div>
            </div>
          </section>
        )}

        <section className="space-y-10">
          {isLoading ? (
            <div className="space-y-6">
              <div className="h-40 rounded-2xl bg-muted/30 animate-pulse border border-border" />
              <div className="h-40 rounded-2xl bg-muted/30 animate-pulse border border-border" />
            </div>
          ) : overview?.programs.length === 0 ? (
            <div className="text-center py-20 border border-dashed border-border rounded-2xl bg-card/30">
              <Share2 className="w-16 h-16 text-muted-foreground/50 mx-auto mb-5" />
              <p className="text-muted-foreground font-medium text-lg">No social programs configured.</p>
              {canEdit && (
                <Button variant="outline" className="mt-6 font-bold tracking-wide" onClick={() => setProgramDialog({ name: "" })}>
                  <Plus className="w-4 h-4 mr-2" /> Add your first program
                </Button>
              )}
            </div>
          ) : (
            overview?.programs.map((program) => (
              <div key={program.id} data-testid={`program-${program.id}`}>
                <div className="flex items-center justify-between mb-5">
                  <div className="flex items-center gap-4">
                    <h2 className="text-2xl font-bold tracking-tight">{program.name}</h2>
                    <Badge variant="outline" className="bg-primary/10 text-primary border-primary/20 rounded-full px-3 font-bold tracking-wide">
                      {program.channels.length} channel{program.channels.length === 1 ? "" : "s"}
                    </Badge>
                    {(() => {
                      const r = rollup(program.channels.map((c) => c.stats));
                      const followers = program.channels.reduce((a, c) => a + (c.latest?.followers ?? 0), 0);
                      return (
                        <span className="hidden md:inline text-sm font-medium text-muted-foreground tabular-nums">
                          {fmt(followers)} followers · <Delta value={r.followersChange7d} suffix="this week" /> · {fmt(r.views30d)} views on {r.posts30d} posts (30d)
                        </span>
                      );
                    })()}
                  </div>
                  <div className="flex items-center gap-2">
                    {canEdit && (
                      <Button variant="outline" size="sm" className="font-bold tracking-wide rounded-lg" onClick={() => setChannelDialog({ program_id: program.id, platform: "youtube", handle: "", url: "" })} data-testid={`button-add-channel-${program.id}`}>
                        <Plus className="w-4 h-4 mr-1.5" /> Channel
                      </Button>
                    )}
                    {canEdit && (
                      <Button variant="ghost" size="icon" className="h-9 w-9 rounded-lg text-muted-foreground hover:text-foreground" onClick={() => setProgramDialog({ id: program.id, name: program.name })} data-testid={`button-edit-program-${program.id}`}>
                        <Pencil className="w-4 h-4" />
                      </Button>
                    )}
                    {canEdit && (
                      <Button variant="ghost" size="icon" className="h-9 w-9 rounded-lg text-muted-foreground hover:text-red-400" onClick={() => { if (confirm("Delete program?")) deleteProgram.mutate({ id: program.id }); }} data-testid={`button-delete-program-${program.id}`}>
                        <Trash2 className="w-4 h-4" />
                      </Button>
                    )}
                  </div>
                </div>

                {program.channels.length === 0 ? (
                  <div className="border border-dashed border-border rounded-2xl p-8 text-center bg-card/30">
                    <p className="text-sm font-medium text-muted-foreground">No channels in this program.</p>
                  </div>
                ) : (
                  <div className="grid gap-4">
                    {program.channels.map((channel) => {
                      const isExpanded = expanded === channel.id;
                      const meta = PLATFORM_META[channel.platform] ?? PLATFORM_META.youtube;
                      
                      const baselineViews = 100000;
                      const viewFrac = Math.min(1, (channel.latest?.total_views ?? 0) / baselineViews);
                      const ringDeg = viewFrac * 360;
                      
                      return (
                        <div key={channel.id} className="relative border border-border rounded-2xl bg-card hover:border-primary/50 transition-colors overflow-hidden shadow-sm group/channel">
                          <div className="flex flex-col md:flex-row md:items-center justify-between px-6 py-5 gap-6">
                            <div className="flex items-center gap-5 cursor-pointer flex-1" onClick={() => setExpanded(x => x === channel.id ? null : channel.id)} data-testid={`trigger-channel-${channel.id}`}>
                              <div
                                className="rounded-full p-[3px] shrink-0 transition-transform duration-500"
                                style={{ background: `conic-gradient(hsl(var(--primary)) ${ringDeg}deg, hsl(var(--muted)) ${ringDeg}deg)` }}
                              >
                                <div className="rounded-full overflow-hidden bg-muted w-14 h-14 border-[3px] border-background flex items-center justify-center">
                                  <meta.icon className={`w-6 h-6 ${meta.color}`} />
                                </div>
                              </div>
                              <div>
                                <div className="font-bold text-xl tracking-tight">{channel.handle}</div>
                                <div className="text-[11px] font-bold uppercase tracking-widest text-muted-foreground flex items-center gap-1.5 mt-1">
                                  <meta.icon className={`w-3.5 h-3.5 ${meta.color}`} />
                                  {meta.label}
                                </div>
                              </div>
                            </div>

                            <div className="flex flex-wrap items-center gap-x-8 gap-y-4 xl:gap-x-10 pl-[84px] md:pl-0">
                              <RowStat value={fmt(channel.latest?.followers)} label="followers"
                                       sub={<Delta value={channel.stats.followers_change_7d} suffix="7d" />} />
                              <RowStat value={fmt(channel.stats.views_30d)} label="views · 30d posts"
                                       sub={<span className="text-muted-foreground">{channel.stats.posts_30d} posts</span>} className="hidden sm:block" />
                              <RowStat value={fmt(channel.stats.avg_views_per_post)} label="avg views/post" className="hidden lg:block" />
                              <RowStat value={percent(channel.stats.engagement_rate)} label="engagement" className="hidden lg:block" />
                              <RowStat value={fmt(channel.latest?.total_views)} label="lifetime views" className="hidden xl:block" />
                              
                              <div className="flex items-center gap-3 ml-auto md:ml-0">
                                {canEdit && (
                                  <div className="flex items-center gap-1 mr-2 opacity-0 group-hover/channel:opacity-100 transition-opacity md:opacity-100">
                                    <Button variant="ghost" size="icon" className="h-9 w-9 rounded-full text-muted-foreground hover:bg-muted hover:text-foreground" onClick={(e) => { e.stopPropagation(); setChannelDialog({ id: channel.id, program_id: program.id, platform: channel.platform as any, handle: channel.handle, url: channel.url ?? "" }); }} data-testid={`button-edit-channel-${channel.id}`}>
                                      <Pencil className="w-4 h-4" />
                                    </Button>
                                    <Button variant="ghost" size="icon" className="h-9 w-9 rounded-full text-muted-foreground hover:bg-red-500/10 hover:text-red-400" onClick={(e) => { e.stopPropagation(); if (confirm("Delete channel?")) deleteChannel.mutate({ id: channel.id }); }} data-testid={`button-delete-channel-${channel.id}`}>
                                      <Trash2 className="w-4 h-4" />
                                    </Button>
                                  </div>
                                )}
                                <button className="p-2.5 -mr-2 rounded-full hover:bg-muted transition-colors" onClick={() => setExpanded(x => x === channel.id ? null : channel.id)}>
                                  <ChevronDown className={`w-5 h-5 text-muted-foreground transition-transform ${isExpanded ? "rotate-180" : ""}`} />
                                </button>
                              </div>
                            </div>
                          </div>

                          {isExpanded && (
                            <div className="px-6 pb-6 pt-3 border-t border-border/50 bg-background/30">
                              <ChannelDetail channel={channel} />
                            </div>
                          )}
                        </div>
                      );
                    })}
                  </div>
                )}
              </div>
            ))
          )}
        </section>
      </div>

      {/* Modals */}
      <Dialog open={!!programDialog} onOpenChange={(o) => !o && setProgramDialog(null)}>
        <DialogContent className="sm:max-w-[425px]">
          <DialogHeader>
            <DialogTitle>{programDialog?.id ? "Edit Program" : "Add Program"}</DialogTitle>
          </DialogHeader>
          <div className="space-y-4 py-4">
            <div className="space-y-2">
              <Label className="font-bold tracking-wide">Name</Label>
              <Input
                value={programDialog?.name ?? ""}
                onChange={(e) => setProgramDialog((p) => p ? { ...p, name: e.target.value } : null)}
                placeholder="e.g. Main Channel, Clips Network"
                data-testid="input-program-name"
                className="font-medium"
              />
            </div>
          </div>
          <DialogFooter>
            <Button
              className="font-bold tracking-wide"
              disabled={!programDialog?.name.trim() || createProgram.isPending || updateProgram.isPending}
              onClick={() => {
                if (!programDialog?.name.trim()) return;
                if (programDialog.id) updateProgram.mutate({ id: programDialog.id, data: { name: programDialog.name.trim() } });
                else createProgram.mutate({ data: { name: programDialog.name.trim() } });
              }}
              data-testid="button-save-program"
            >
              {createProgram.isPending || updateProgram.isPending ? "Saving…" : "Save"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog open={!!channelDialog} onOpenChange={(o) => !o && setChannelDialog(null)}>
        <DialogContent className="sm:max-w-[425px]">
          <DialogHeader>
            <DialogTitle>{channelDialog?.id ? "Edit Channel" : "Add Channel"}</DialogTitle>
          </DialogHeader>
          <div className="space-y-5 py-4">
            <div className="space-y-2">
              <Label className="font-bold tracking-wide">Platform</Label>
              <Select
                value={channelDialog?.platform}
                onValueChange={(v: any) => setChannelDialog((c) => c ? { ...c, platform: v } : null)}
                disabled={!!channelDialog?.id}
              >
                <SelectTrigger data-testid="select-platform" className="font-medium">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="youtube" className="font-medium"><span className="flex items-center gap-2"><Youtube className="w-4 h-4 text-red-500" /> YouTube</span></SelectItem>
                  <SelectItem value="instagram" className="font-medium"><span className="flex items-center gap-2"><Instagram className="w-4 h-4 text-pink-500" /> Instagram</span></SelectItem>
                  <SelectItem value="facebook" className="font-medium"><span className="flex items-center gap-2"><Facebook className="w-4 h-4 text-blue-500" /> Facebook</span></SelectItem>
                  <SelectItem value="tiktok" className="font-medium"><span className="flex items-center gap-2"><Music2 className="w-4 h-4 text-teal-400" /> TikTok</span></SelectItem>
                </SelectContent>
              </Select>
            </div>
            <div className="space-y-2">
              <Label className="font-bold tracking-wide">Handle / Name</Label>
              <Input
                value={channelDialog?.handle ?? ""}
                onChange={(e) => setChannelDialog((c) => c ? { ...c, handle: e.target.value } : null)}
                placeholder="@channel"
                data-testid="input-channel-handle"
                className="font-medium"
              />
            </div>
            <div className="space-y-2">
              <Label className="font-bold tracking-wide">Profile URL <span className="text-muted-foreground font-normal">(Optional)</span></Label>
              <Input
                value={channelDialog?.url ?? ""}
                onChange={(e) => setChannelDialog((c) => c ? { ...c, url: e.target.value } : null)}
                placeholder="https://..."
                data-testid="input-channel-url"
                className="font-medium"
              />
            </div>
          </div>
          <DialogFooter>
            <Button
              className="font-bold tracking-wide"
              disabled={!channelDialog?.handle.trim() || createChannel.isPending || updateChannel.isPending}
              onClick={() => {
                if (!channelDialog) return;
                const data = {
                  program_id: channelDialog.program_id,
                  platform: channelDialog.platform,
                  handle: channelDialog.handle.trim(),
                  url: channelDialog.url.trim() || undefined,
                };
                if (channelDialog.id) updateChannel.mutate({ id: channelDialog.id, data });
                else createChannel.mutate({ data });
              }}
              data-testid="button-save-channel"
            >
              {createChannel.isPending || updateChannel.isPending ? "Saving…" : "Save"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
