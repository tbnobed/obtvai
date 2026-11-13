import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import {
  getGetCuratorIngestOverviewQueryKey, useRetryCuratorCatalogAsset,
  useGetCuratorCatalogAssets, getGetCuratorCatalogAssetsQueryKey,
} from "@workspace/api-client-react";
import { useToast } from "@/hooks/use-toast";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { ChevronLeft, ChevronRight, Loader2, RotateCcw } from "lucide-react";
import { ago, errText } from "./utils";

const STATUSES: [string, string][] = [["failed", "Failed"], ["retry", "Awaiting retry"], ["review", "Metadata review"]];
export function ReviewTab() {
  const client = useQueryClient();
  const { toast } = useToast();
  const [status, setStatus] = useState("failed");
  const [cursors, setCursors] = useState<string[]>([""]);
  const after = cursors[cursors.length - 1];
  const params = { status, after: after || undefined, limit: 25 };
  const q = useGetCuratorCatalogAssets(params, { query: { queryKey: getGetCuratorCatalogAssetsQueryKey(params), retry: false } });
  const [pendingId, setPendingId] = useState<string | null>(null);
  const retry = useRetryCuratorCatalogAsset({
    mutation: {
      onSuccess: (r) => {
        toast({ title: "Reset for next bounded run", description: r.note });
        void client.invalidateQueries({ queryKey: ["/api/curator/catalog/assets"] });
        void client.invalidateQueries({ queryKey: getGetCuratorIngestOverviewQueryKey() });
      },
      onError: (e) => toast({ title: "Retry failed", description: errText(e), variant: "destructive" }),
      onSettled: () => setPendingId(null),
    },
  });
  const doRetry = (id: string, name: string) => {
    if (pendingId) return;
    if (!window.confirm(`Reset "${name}" for the next bounded run? It is not dispatched immediately.`)) return;
    setPendingId(id);
    retry.mutate({ assetId: id });
  };
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap gap-1.5">
        {STATUSES.map(([v, l]) => (
          <Button key={v} size="sm" variant={status === v ? "secondary" : "ghost"} data-testid={`button-review-${v}`}
            onClick={() => { setStatus(v); setCursors([""]); }}>{l}</Button>
        ))}
      </div>
      <div className="rounded-md border border-border bg-card divide-y divide-border/60">
        {q.isLoading ? Array.from({ length: 5 }).map((_, i) => <div key={i} className="p-3"><Skeleton className="h-4 w-2/3" /></div>)
          : q.isError ? (
            <div className="p-4 text-sm flex items-center gap-3"><span className="text-destructive">{errText(q.error)}</span>
              <Button size="sm" variant="outline" onClick={() => q.refetch()}>Retry</Button></div>
          ) : !q.data?.items.length ? <p className="p-6 text-sm text-muted-foreground">No catalog records in this state.</p>
          : q.data.items.map(it => {
            const name = String(it.metadata_snapshot?.Name ?? it.asset_id);
            return (
              <div key={it.asset_id} className="p-3 flex gap-3 items-start text-xs" data-testid={`row-asset-${it.asset_id}`}>
                <div className="flex-1 min-w-0">
                  <div className="font-medium text-sm break-all">{name}</div>
                  <div className="text-muted-foreground font-mono mt-0.5 break-all">
                    {it.asset_type} · attempts {it.attempts} · updated {ago(it.updated_at)} · {it.asset_id}
                  </div>
                  {it.error && <div className="text-destructive font-mono mt-1 break-words">{it.error}</div>}
                </div>
                {status === "failed" && (
                  <Button size="sm" variant="outline" data-testid={`button-retry-${it.asset_id}`} disabled={!!pendingId} onClick={() => doRetry(it.asset_id, name)}>
                    {pendingId === it.asset_id ? <Loader2 className="h-3.5 w-3.5 mr-1.5 animate-spin" /> : <RotateCcw className="h-3.5 w-3.5 mr-1.5" />}Retry<span className="sr-only"> {name}</span>
                  </Button>
                )}
              </div>
            );
          })}
      </div>
      <div className="flex items-center gap-2 text-xs text-muted-foreground">
        <Button size="sm" variant="outline" disabled={cursors.length < 2} aria-label="Previous review page" data-testid="button-review-prev" onClick={() => setCursors(c => c.slice(0, -1))}><ChevronLeft className="h-3.5 w-3.5" /></Button>
        <span aria-live="polite">Page {cursors.length}</span>
        <Button size="sm" variant="outline" disabled={!q.data?.next} aria-label="Next review page" data-testid="button-review-next" onClick={() => q.data?.next && setCursors(c => [...c, q.data!.next!])}><ChevronRight className="h-3.5 w-3.5" /></Button>
        {status === "failed" && <span className="ml-2">Retry resets a record for the next bounded run; it does not dispatch a job.</span>}
      </div>
    </div>
  );
}

