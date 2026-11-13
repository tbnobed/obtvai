import { useMemo, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import {
  getGetCuratorIngestOverviewQueryKey,
  useListCuratorFolders, getListCuratorFoldersQueryKey, useSelectCuratorFolder,
} from "@workspace/api-client-react";
import type { CuratorFolderOut } from "@workspace/api-client-react";
import { useToast } from "@/hooks/use-toast";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { ChevronLeft, ChevronRight, Folder, Loader2, RefreshCw, Search } from "lucide-react";
import { errText } from "./utils";

const PAGE = 40;
export function FoldersTab() {
  const client = useQueryClient();
  const { toast } = useToast();
  const { data, isLoading, isError, error, refetch, isFetching } =
    useListCuratorFolders({ query: { queryKey: getListCuratorFoldersQueryKey(), staleTime: 5 * 60_000, retry: false, refetchOnWindowFocus: false } });
  const select = useSelectCuratorFolder();
  const [path, setPath] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const [onlySel, setOnlySel] = useState(false);
  const [page, setPage] = useState(0);
  const [busy, setBusy] = useState<string | null>(null);
  const items = data?.items ?? [];
  const selectedCount = useMemo(() => items.filter(i => i.selected).length, [items]);
  const rows = useMemo(() => {
    const s = search.trim().toLowerCase();
    let r = s ? items.filter(i => i.path.toLowerCase().includes(s)) : items.filter(i => (i.parent ?? null) === path);
    if (onlySel) r = (s ? r : items).filter(i => i.selected);
    return r;
  }, [items, path, search, onlySel]);
  const childCount = useMemo(() => {
    const m = new Map<string, number>();
    items.forEach(i => { if (i.parent) m.set(i.parent, (m.get(i.parent) ?? 0) + 1); });
    return m;
  }, [items]);
  const crumbs = useMemo(() => {
    const out: CuratorFolderOut[] = [];
    let p = path;
    while (p) { const n = items.find(i => i.path === p); if (!n) break; out.unshift(n); p = n.parent ?? null; }
    return out;
  }, [items, path]);
  const pages = Math.max(1, Math.ceil(rows.length / PAGE));
  const view = rows.slice(page * PAGE, page * PAGE + PAGE);
  const go = (p: string | null) => { setPath(p); setSearch(""); setOnlySel(false); setPage(0); };
  const toggle = (c: CuratorFolderOut) => {
    if (busy) return;
    const msg = c.selected
      ? `Deselect "${c.path}"? Future files there stop importing; existing media stays.`
      : `Select "${c.path}" for ingest? The folder watcher may import clips from it. This does not change the managed runner scope.`;
    if (!window.confirm(msg)) return;
    setBusy(c.path);
    select.mutate({ data: { path: c.path, selected: !c.selected } }, {
      onSuccess: () => {
        toast({ title: c.selected ? "Folder deselected" : "Folder selected" });
        void client.invalidateQueries({ queryKey: getListCuratorFoldersQueryKey() });
        void client.invalidateQueries({ queryKey: getGetCuratorIngestOverviewQueryKey() });
      },
      onError: (e) => toast({ title: "Could not update folder", description: errText(e), variant: "destructive" }),
      onSettled: () => setBusy(null),
    });
  };
  return (
    <div className="space-y-3">
      <p className="text-xs text-muted-foreground">
        Folder selection is a separate watch-folder setting. It does not define the managed runner scope, and a selected folder is not evidence that media is ingesting. Check Overview for actual jobs and linked media.
        {data && ` ${selectedCount} selected.`}
      </p>
      <div className="flex flex-wrap items-center gap-2">
        <div className="relative flex-1 min-w-[200px]">
          <Search className="h-4 w-4 absolute left-2.5 top-1/2 -translate-y-1/2 text-muted-foreground" />
          <Input aria-label="Search folder paths" placeholder="Search all folder paths..." value={search} data-testid="input-folder-search"
            onChange={e => { setSearch(e.target.value); setPage(0); }} className="pl-8 h-8" />
        </div>
        <label className="flex items-center gap-2 text-xs text-muted-foreground cursor-pointer">
          <input type="checkbox" className="h-4 w-4 accent-primary" checked={onlySel} data-testid="checkbox-selected-only"
            onChange={e => { setOnlySel(e.target.checked); setPage(0); }} />Selected only
        </label>
        <Button size="sm" variant="outline" disabled={isFetching} data-testid="button-rescan" onClick={() => refetch()}>
          <RefreshCw className={`h-3.5 w-3.5 mr-1.5 ${isFetching ? "animate-spin" : ""}`} />Rescan share
        </Button>
      </div>
      {!search && !onlySel && (
        <nav aria-label="Folder path" className="flex flex-wrap items-center gap-1 text-xs">
          <button className="hover:underline text-muted-foreground" aria-label="Back to share root" data-testid="button-folder-root" onClick={() => go(null)}>Share root</button>
          {crumbs.map(c => (
            <span key={c.path} className="flex items-center gap-1"><ChevronRight className="h-3 w-3 text-muted-foreground" />
              <button className="hover:underline break-all" aria-label={`Go to folder ${c.path}`} onClick={() => go(c.path)}>{c.name}</button></span>
          ))}
        </nav>
      )}
      <div className="rounded-md border border-border bg-card divide-y divide-border/60">
        {isLoading ? Array.from({ length: 6 }).map((_, i) => <div key={i} className="p-3"><Skeleton className="h-4 w-1/2" /></div>)
          : isError ? <div className="p-4 text-sm flex items-center gap-3"><span className="text-destructive">Curator share not available: {errText(error)}</span>
              <Button size="sm" variant="outline" onClick={() => refetch()}>Retry</Button></div>
          : view.length === 0 ? <p className="p-6 text-sm text-muted-foreground">No folders here.</p>
          : view.map(c => {
            const kids = childCount.get(c.path) ?? 0;
            return (
              <div key={c.path} className="flex items-center gap-2 px-3 h-10 text-sm" data-testid={`row-folder-${c.path}`}>
                <Folder className="h-4 w-4 shrink-0 text-muted-foreground" />
                <button disabled={!kids} aria-label={kids ? `Open folder ${c.path}` : undefined} onClick={() => go(c.path)} className="flex-1 min-w-0 text-left truncate enabled:hover:underline disabled:cursor-default" title={c.path}>
                  {search || onlySel ? c.path : c.name}
                </button>
                {c.selected && <span className="text-[10px] uppercase tracking-wide rounded-sm px-1.5 py-0.5 bg-primary/15 text-primary">Selected</span>}
                <span className="text-xs text-muted-foreground font-mono tabular-nums w-24 text-right hidden sm:inline">
                  {c.clip_count ? `${c.clip_count} clips` : ""}{kids ? ` ${kids} sub` : ""}
                </span>
                <Button size="sm" variant={c.selected ? "ghost" : "outline"} className="h-7 text-xs" disabled={!!busy}
                  data-testid={`button-toggle-folder-${c.path}`} onClick={() => toggle(c)}>
                  {busy === c.path ? <Loader2 className="h-3 w-3 animate-spin" /> : c.selected ? "Deselect" : "Select"}
                </Button>
              </div>
            );
          })}
      </div>
      <div className="flex items-center gap-2 text-xs text-muted-foreground">
        <Button size="sm" variant="outline" disabled={page === 0} aria-label="Previous folder page" data-testid="button-folder-prev" onClick={() => setPage(p => p - 1)}><ChevronLeft className="h-3.5 w-3.5" /></Button>
        <span aria-live="polite">Page {page + 1} of {pages} · {rows.length} folders</span>
        <Button size="sm" variant="outline" disabled={page + 1 >= pages} aria-label="Next folder page" data-testid="button-folder-next" onClick={() => setPage(p => p + 1)}><ChevronRight className="h-3.5 w-3.5" /></Button>
        {data?.truncated && <span className="ml-2">Share listing truncated by server.</span>}
      </div>
    </div>
  );
}

