import { useState } from "react";
import { useGetCuratorIngestOverview, getGetCuratorIngestOverviewQueryKey } from "@workspace/api-client-react";
import { useIsAdmin } from "@/lib/auth";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { CuratorCatalogPanel } from "@/components/curator-catalog-panel";
import { OverviewTab } from "@/components/curator/overview";
import { ReviewTab } from "@/components/curator/review";
import { FoldersTab } from "@/components/curator/folders";
import { ago, errText, type Tab } from "@/components/curator/utils";
import { AlertTriangle, HardDrive, RefreshCw } from "lucide-react";

/** Curator ingest operations (admins only). */
export default function CuratorPage() {
  const isAdmin = useIsAdmin();
  const [tab, setTab] = useState<Tab>("overview");
  const ov = useGetCuratorIngestOverview({
    query: { queryKey: getGetCuratorIngestOverviewQueryKey(), refetchInterval: 15_000, retry: false, enabled: isAdmin },
  });
  if (!isAdmin) return null;
  const o = ov.data;
  const TABS: [Tab, string][] = [["overview", "Overview"], ["review", "Review queue"], ["folders", "Folders"], ["advanced", "Manual batch"]];
  return (
    <div className="flex flex-col h-full overflow-hidden">
      <div className="shrink-0 border-b border-border flex flex-wrap items-center gap-x-3 gap-y-1 px-4 md:px-6 py-3">
        <HardDrive className="h-5 w-5 text-muted-foreground" />
        <h1 className="text-lg font-semibold">Curator ingest</h1>
        {o && !o.heartbeat_fresh && (
          <span className="inline-flex items-center gap-1 text-xs text-destructive"><AlertTriangle className="h-3.5 w-3.5" />Heartbeat stale</span>
        )}
        <span className="flex-1" />
        {o && <span className="text-xs text-muted-foreground" data-testid="text-observed">Observed {ago(o.observed_at)} · polls every 15s</span>}
        <Button size="sm" variant="ghost" disabled={ov.isFetching} aria-label="Refresh overview" data-testid="button-refresh-overview" onClick={() => ov.refetch()}>
          <RefreshCw aria-hidden className={`h-3.5 w-3.5 ${ov.isFetching ? "animate-spin" : ""}`} />
        </Button>
      </div>
      <div role="tablist" aria-label="Curator sections" className="shrink-0 border-b border-border px-4 md:px-6 flex gap-1 overflow-x-auto no-scrollbar">
        {TABS.map(([k, l]) => (
          <button key={k} role="tab" aria-selected={tab === k} data-testid={`tab-${k}`} onClick={() => setTab(k)}
            className={`px-3 py-2 text-sm whitespace-nowrap border-b-2 -mb-px ${tab === k ? "border-primary text-foreground font-medium" : "border-transparent text-muted-foreground hover:text-foreground"}`}>
            {l}
          </button>
        ))}
      </div>
      <div className="flex-1 min-h-0 overflow-y-auto">
        <div className="max-w-6xl mx-auto p-4 md:p-6">
          {tab === "overview" && (
            ov.isLoading ? (
              <div className="space-y-3"><Skeleton className="h-28 w-full" /><div className="grid gap-3 md:grid-cols-3">{[0, 1, 2].map(i => <Skeleton key={i} className="h-36" />)}</div><Skeleton className="h-48 w-full" /></div>
            ) : ov.isError || !o ? (
              <Alert variant="destructive"><AlertDescription className="flex items-center gap-3">
                Could not load ingest overview: {errText(ov.error)}
                <Button size="sm" variant="outline" onClick={() => ov.refetch()}>Retry</Button>
              </AlertDescription></Alert>
            ) : <OverviewTab o={o} />
          )}
          {tab === "review" && <ReviewTab />}
          {tab === "folders" && <FoldersTab />}
          {tab === "advanced" && <CuratorCatalogPanel managedRunner={!o || ov.isError || o.runner_state !== "not_registered"} />}
        </div>
      </div>
    </div>
  );
}
