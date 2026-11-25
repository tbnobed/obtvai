import { useMemo, useState } from "react";
import {
  getListInstagramTrendAccountsQueryKey,
  useAddInstagramTrendAccount,
  useListInstagramTrendAccounts,
  useUpdateInstagramTrendAccount,
  type IgTrendAccount,
} from "@workspace/api-client-react";
import { Instagram, Plus, Search, ExternalLink, Film, Users } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { useToast } from "@/hooks/use-toast";
import { apiError } from "@/lib/account-links";
import { compact, relativeTime } from "@/lib/ig-trends";

export type AccountPost = {
  key: string;
  account_username: string;
  thumbnail_url?: string | null;
  permalink?: string | null;
  views?: number | null;
  posted_at?: string | null;
};

type AccountStatus = IgTrendAccount["status"];

const STATUS_FILTERS: { value: AccountStatus | "all"; label: string }[] = [
  { value: "all", label: "All" },
  { value: "tracked", label: "Tracked" },
  { value: "candidate", label: "Awaiting verification" },
  { value: "rejected", label: "Off-niche" },
  { value: "unavailable", label: "Unavailable" },
  { value: "excluded", label: "Excluded" },
];

const STATUS_STYLE: Record<AccountStatus, string> = {
  tracked: "bg-emerald-500/15 text-emerald-600 dark:text-emerald-400 border-emerald-500/30",
  candidate: "bg-sky-500/10 text-sky-600 dark:text-sky-400 border-sky-500/30",
  rejected: "bg-muted text-muted-foreground border-border",
  unavailable: "bg-amber-500/10 text-amber-600 dark:text-amber-400 border-amber-500/30",
  excluded: "bg-muted text-muted-foreground border-border",
};

const STATUS_LABEL: Record<AccountStatus, string> = {
  tracked: "Tracked",
  candidate: "Awaiting verification",
  rejected: "Off-niche",
  unavailable: "Unavailable",
  excluded: "Excluded",
};

const SORTS = [
  { value: "fit", label: "Best fit" },
  { value: "followers", label: "Most followers" },
  { value: "viral", label: "Most viral videos" },
  { value: "recent", label: "Recently found" },
] as const;
type Sort = (typeof SORTS)[number]["value"];

const STATUS_ORDER: AccountStatus[] = ["tracked", "candidate", "unavailable", "rejected", "excluded"];

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div className="min-w-0">
      <div className="text-sm font-semibold tabular-nums truncate">{value}</div>
      <div className="text-[11px] text-muted-foreground truncate">{label}</div>
    </div>
  );
}

function AccountCard({ account, posts, canEdit, busy, onStatus }: {
  account: IgTrendAccount;
  posts: AccountPost[];
  canEdit: boolean;
  busy: boolean;
  onStatus: (status: "tracked" | "excluded" | "candidate") => void;
}) {
  const totalViews = posts.reduce((sum, p) => sum + (p.views ?? 0), 0);
  const top = [...posts].sort((a, b) => (b.views ?? 0) - (a.views ?? 0)).slice(0, 3);
  const note = account.status === "tracked" || account.status === "candidate"
    ? account.relevance_reason
    : account.last_error || account.relevance_reason;
  return (
    <article className="border border-border rounded-2xl bg-card shadow-sm p-4 flex flex-col gap-3 min-w-0"
             data-testid={`account-card-${account.username}`}>
      <header className="flex items-start gap-3 min-w-0">
        {account.profile_picture_url ? (
          <img src={account.profile_picture_url} alt="" className="h-12 w-12 rounded-full object-cover border border-border shrink-0"
               onError={(e) => { (e.target as HTMLImageElement).style.visibility = "hidden"; }} />
        ) : (
          <div className="h-12 w-12 rounded-full bg-muted flex items-center justify-center shrink-0">
            <Instagram className="h-5 w-5 text-muted-foreground" />
          </div>
        )}
        <div className="min-w-0 flex-1">
          <a href={`https://www.instagram.com/${account.username}/`} target="_blank" rel="noreferrer"
             className="font-semibold text-sm hover:underline truncate flex items-center gap-1">
            @{account.username} <ExternalLink className="h-3 w-3 shrink-0 text-muted-foreground" />
          </a>
          {account.name && <p className="text-xs text-muted-foreground truncate">{account.name}</p>}
          <div className="flex flex-wrap gap-1.5 mt-1.5">
            <Badge variant="outline" className={`text-[10px] ${STATUS_STYLE[account.status]}`}>{STATUS_LABEL[account.status]}</Badge>
            {account.relevance != null && (
              <Badge variant="outline" className="text-[10px]" title="AI judgement of fit with Christian values and entertainment">
                Fit {Math.round(account.relevance)}/100
              </Badge>
            )}
          </div>
        </div>
      </header>

      <div className="grid grid-cols-4 gap-2 rounded-xl bg-muted/40 px-3 py-2">
        <Stat label="followers" value={account.followers != null ? compact(account.followers) : "—"} />
        <Stat label="posts" value={account.media_count != null ? compact(account.media_count) : "—"} />
        <Stat label="viral videos" value={String(posts.length)} />
        <Stat label="viral views" value={posts.length ? compact(totalViews) : "—"} />
      </div>

      {account.biography && (
        <p className="text-xs leading-relaxed line-clamp-3 whitespace-pre-line">{account.biography}</p>
      )}
      {note && (
        <p className="text-xs text-muted-foreground leading-relaxed line-clamp-3">
          <span className="font-semibold text-foreground">{account.last_error && note === account.last_error ? "Note:" : "Why it fits:"}</span> {note}
        </p>
      )}

      {top.length > 0 && (
        <div className="grid grid-cols-3 gap-1.5">
          {top.map((p) => (
            <a key={p.key} href={p.permalink ?? undefined} target="_blank" rel="noreferrer"
               className="relative aspect-square rounded-lg overflow-hidden bg-muted border border-border"
               title={`${compact(p.views)} views · ${relativeTime(p.posted_at)}`}>
              {p.thumbnail_url ? (
                <img src={p.thumbnail_url} alt="" loading="lazy" className="absolute inset-0 h-full w-full object-cover"
                     onError={(e) => { (e.target as HTMLImageElement).style.display = "none"; }} />
              ) : (
                <Film className="absolute inset-0 m-auto h-4 w-4 text-muted-foreground" />
              )}
              <span className="absolute bottom-1 left-1 rounded bg-background/85 px-1 text-[10px] font-medium">{compact(p.views)}</span>
            </a>
          ))}
        </div>
      )}

      <footer className="mt-auto pt-1 flex items-center gap-2 text-[11px] text-muted-foreground">
        <span className="truncate" title={account.discovered_via ?? undefined}>
          Found {relativeTime(account.first_seen_at)}
          {account.last_checked_at ? ` · checked ${relativeTime(account.last_checked_at)}` : " · not checked yet"}
        </span>
        {canEdit && (
          <div className="ml-auto flex gap-1 shrink-0">
            {account.status === "rejected" && (
              <Button size="sm" variant="outline" className="h-7 px-2 text-xs" disabled={busy} onClick={() => onStatus("tracked")}>Track</Button>
            )}
            {account.status === "excluded" ? (
              <Button size="sm" variant="ghost" className="h-7 px-2 text-xs" disabled={busy} onClick={() => onStatus("candidate")}>Restore</Button>
            ) : (
              <Button size="sm" variant="ghost" className="h-7 px-2 text-xs" disabled={busy} onClick={() => onStatus("excluded")}>Exclude</Button>
            )}
          </div>
        )}
      </footer>
    </article>
  );
}

export function AccountsView({ canEdit, posts, onChanged }: {
  canEdit: boolean;
  posts: AccountPost[];
  onChanged: () => void;
}) {
  const { toast } = useToast();
  const [username, setUsername] = useState("");
  const [filter, setFilter] = useState<AccountStatus | "all">("tracked");
  const [sort, setSort] = useState<Sort>("fit");
  const [query, setQuery] = useState("");
  const { data: accounts, isLoading, error, refetch } = useListInstagramTrendAccounts(undefined, {
    query: { queryKey: getListInstagramTrendAccountsQueryKey() },
  });
  const add = useAddInstagramTrendAccount();
  const update = useUpdateInstagramTrendAccount();
  const done = () => { refetch(); onChanged(); };

  const postsByAccount = useMemo(() => {
    const map = new Map<string, AccountPost[]>();
    for (const p of posts) {
      const k = p.account_username.toLowerCase();
      map.set(k, [...(map.get(k) ?? []), p]);
    }
    return map;
  }, [posts]);
  const postsFor = (a: IgTrendAccount) => postsByAccount.get(a.username.toLowerCase()) ?? [];

  const counts = useMemo(() => {
    const c: Record<string, number> = { all: accounts?.length ?? 0 };
    for (const a of accounts ?? []) c[a.status] = (c[a.status] ?? 0) + 1;
    return c;
  }, [accounts]);

  const q = query.trim().toLowerCase().replace(/^@/, "");
  const shown = (accounts ?? [])
    .filter((a) => filter === "all" || a.status === filter)
    .filter((a) => !q || a.username.toLowerCase().includes(q) || (a.name ?? "").toLowerCase().includes(q)
      || (a.biography ?? "").toLowerCase().includes(q))
    .sort((a, b) => {
      if (filter === "all") {
        const s = STATUS_ORDER.indexOf(a.status) - STATUS_ORDER.indexOf(b.status);
        if (s) return s;
      }
      if (sort === "followers") return (b.followers ?? -1) - (a.followers ?? -1);
      if (sort === "viral") return postsFor(b).length - postsFor(a).length || (b.relevance ?? -1) - (a.relevance ?? -1);
      if (sort === "recent") return Date.parse(b.first_seen_at) - Date.parse(a.first_seen_at);
      return (b.relevance ?? -1) - (a.relevance ?? -1) || (b.followers ?? -1) - (a.followers ?? -1);
    });

  const setStatus = (a: IgTrendAccount, status: "tracked" | "excluded" | "candidate") =>
    update.mutate({ id: a.id, data: { status } }, {
      onSuccess: done,
      onError: (e) => toast({ title: "Could not update account", description: apiError(e), variant: "destructive" }),
    });

  return (
    <div className="space-y-4" data-testid="accounts-view">
      <div className="flex flex-wrap items-center gap-3">
        <div className="inline-flex flex-wrap rounded-lg border border-border p-0.5 bg-muted/40">
          {STATUS_FILTERS.map((f) => (
            <button key={f.value} type="button" onClick={() => setFilter(f.value)} data-testid={`account-filter-${f.value}`}
                    className={`px-3 py-1.5 text-sm rounded-md ${filter === f.value ? "bg-background shadow-sm font-semibold" : "text-muted-foreground"}`}>
              {f.label} <span className="text-xs text-muted-foreground tabular-nums">{counts[f.value] ?? 0}</span>
            </button>
          ))}
        </div>
        <div className="relative w-full sm:w-56">
          <Search className="h-4 w-4 absolute left-2.5 top-1/2 -translate-y-1/2 text-muted-foreground" />
          <Input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search accounts" className="pl-8 h-9" />
        </div>
        <select value={sort} onChange={(e) => setSort(e.target.value as Sort)} aria-label="Sort accounts"
                className="h-9 rounded-md border border-input bg-background px-2 text-sm">
          {SORTS.map((s) => <option key={s.value} value={s.value}>{s.label}</option>)}
        </select>
        {canEdit && (
          <form className="flex gap-2 ml-auto w-full sm:w-auto" onSubmit={(e) => {
            e.preventDefault();
            if (!username.trim()) return;
            add.mutate({ data: { username } }, {
              onSuccess: () => { setUsername(""); done(); toast({ title: "Account queued for verification" }); },
              onError: (err) => toast({ title: "Could not add account", description: apiError(err), variant: "destructive" }),
            });
          }}>
            <Input value={username} onChange={(e) => setUsername(e.target.value)} placeholder="@username or profile link" className="h-9 sm:w-56" />
            <Button type="submit" variant="outline" size="sm" className="h-9" disabled={add.isPending}><Plus className="h-4 w-4 mr-1" /> Add</Button>
          </form>
        )}
      </div>

      {isLoading ? (
        <p className="text-sm text-muted-foreground">Loading accounts…</p>
      ) : error ? (
        <p className="text-sm text-destructive">Could not load accounts: {apiError(error)}</p>
      ) : !shown.length ? (
        <div className="rounded-2xl border border-dashed border-border p-10 text-center text-sm text-muted-foreground">
          <Users className="h-6 w-6 mx-auto mb-2" />
          {accounts?.length ? "No accounts match these filters." : "No accounts discovered yet."}
        </div>
      ) : (
        <>
          <p className="text-xs text-muted-foreground">{shown.length} account{shown.length === 1 ? "" : "s"} · viral videos count posts currently on the Videos tab</p>
          <div className="grid gap-4 grid-cols-[repeat(auto-fill,minmax(280px,1fr))]">
            {shown.map((a) => (
              <AccountCard key={a.id} account={a} posts={postsFor(a)} canEdit={canEdit}
                           busy={update.isPending && update.variables?.id === a.id}
                           onStatus={(s) => setStatus(a, s)} />
            ))}
          </div>
        </>
      )}
    </div>
  );
}
