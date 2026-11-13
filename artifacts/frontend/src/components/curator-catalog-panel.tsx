import { useRef, useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { getGetCuratorIngestOverviewQueryKey } from "@workspace/api-client-react";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { useIsAdmin } from "@/lib/auth";
import { Loader2 } from "lucide-react";

type Stats = Record<string, unknown>;
type RunResult = { run_id: string; stats: Stats; error: string | null };

const CONFIRM = "QUEUE_BOUNDED_CATALOG";
const GIB = 1024 ** 3;

async function runRequest(body: unknown): Promise<RunResult> {
  const response = await fetch(`/api/curator/catalog/run`, {
    method: "POST",
    credentials: "include",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!response.ok) {
    const json: unknown = await response.json().catch(() => null);
    const detail = json && typeof json === "object" && "detail" in json ? (json as { detail: unknown }).detail : null;
    const text = typeof detail === "string" ? detail :
      Array.isArray(detail) ? detail.map((e: { msg?: string }) => e.msg ?? "Invalid option").join("; ") : response.statusText;
    throw new Error(`HTTP ${response.status}: ${text || "Batch request failed"}`);
  }
  return response.json() as Promise<RunResult>;
}

function summary(stats: Stats): string {
  return Object.entries(stats).map(([k, v]) => `${k.replaceAll("_", " ")}: ${String(v)}`).join(" · ");
}

/** Admin-only advanced manual batch settings (preview / queue one bounded batch). */
export function CuratorCatalogPanel({ managedRunner = true }: { managedRunner?: boolean }) {
  const isAdmin = useIsAdmin();
  const client = useQueryClient();
  const submitting = useRef(false);
  const [pages, setPages] = useState(1);
  const [assets, setAssets] = useState(1);
  const [inflight, setInflight] = useState(1);
  const [paths, setPaths] = useState("/artifacts/audio\n/artifacts/thumbnails");
  const [minFree, setMinFree] = useState(20);
  const [reserve, setReserve] = useState(1);
  const [confirm, setConfirm] = useState("");
  const [result, setResult] = useState<RunResult | null>(null);
  const [actionError, setActionError] = useState("");
  const storagePaths = paths.split(/\r?\n/).map(p => p.trim()).filter(Boolean);
  const run = useMutation({
    mutationFn: (apply: boolean) => runRequest({
      dry_run: !apply, max_pages: pages, max_assets: assets, max_inflight: inflight,
      storage_paths: storagePaths, min_free_bytes: minFree * GIB, reserve_per_asset_bytes: reserve * GIB,
      confirm: apply ? CONFIRM : "",
    }),
    onSuccess: (data) => {
      setResult(data);
      setConfirm("");
      void client.invalidateQueries({ queryKey: getGetCuratorIngestOverviewQueryKey() });
      void client.invalidateQueries({ queryKey: ["/api/curator/catalog/assets"] });
    },
    onError: (e) => setActionError(e instanceof Error ? e.message : "Batch request failed"),
    onSettled: () => { submitting.current = false; },
  });

  if (!isAdmin) return null;
  const optionsValid = Number.isInteger(pages) && pages >= 1 && pages <= 5 &&
    Number.isInteger(assets) && assets >= 1 && assets <= 10 &&
    Number.isInteger(inflight) && inflight >= 1 && inflight <= 10 &&
    Number.isFinite(minFree) && minFree >= 1 && Number.isFinite(reserve) && reserve >= 0.1;
  const applyValid = optionsValid && storagePaths.length > 0 && storagePaths.every(p => p.startsWith("/")) && confirm === CONFIRM;
  const submit = (apply: boolean) => {
    if (submitting.current || run.isPending || (apply ? (managedRunner || !applyValid) : !optionsValid)) return;
    if (apply && !window.confirm(`Queue up to ${assets} asset(s) now? Jobs will be admitted to the pipeline.`)) return;
    submitting.current = true;
    setActionError("");
    setResult(null);
    run.mutate(apply);
  };

  return (
    <section className="rounded-md border border-border bg-card p-4 space-y-4" aria-label="Manual bounded batch">
      <div>
        <h2 className="text-sm font-semibold">Manual bounded batch</h2>
        <p className="text-xs text-muted-foreground mt-0.5">
          One-off admission outside the managed runner. Preview records a catalog page and queues nothing.
          Queueing requires confirmed limits and storage headroom. Neither action enables automatic discovery.
        </p>
      </div>
      <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-5 gap-3">
        {([
          ["Max pages (1-5)", pages, setPages, 1, 5],
          ["Max assets (1-10)", assets, setAssets, 1, 10],
          ["Max inflight (1-10)", inflight, setInflight, 1, 10],
          ["Min free / volume (GiB)", minFree, setMinFree, 1, 100000],
          ["Reserve / asset (GiB)", reserve, setReserve, 0.1, 100000],
        ] as const).map(([label, value, setter, min, max]) => (
          <label key={label} className="text-xs text-muted-foreground space-y-1">
            <span>{label}</span>
            <Input type="number" min={min} max={max} step={min === 0.1 ? 0.1 : 1} value={value}
              data-testid={`input-batch-${label.split(" ")[1]}`}
              disabled={run.isPending} onChange={e => setter(Number(e.target.value))} className="h-8 font-mono" />
          </label>
        ))}
      </div>
      <label className="block text-xs text-muted-foreground space-y-1">
        <span>Storage watermark paths (one absolute server directory per line)</span>
        <textarea className="w-full rounded-md border border-input bg-background px-3 py-2 text-sm font-mono" rows={2}
          data-testid="input-batch-paths" disabled={run.isPending} value={paths} onChange={e => setPaths(e.target.value)} />
      </label>
      <div className="flex flex-wrap gap-2 items-end">
        <Button variant="outline" size="sm" data-testid="button-batch-preview" disabled={run.isPending || !optionsValid} onClick={() => submit(false)}>
          {run.isPending && <Loader2 className="h-3.5 w-3.5 mr-1.5 animate-spin" />} Preview next batch
        </Button>
        {!managedRunner && (<>
        <label className="text-xs text-muted-foreground">
            <span className="block mb-1">Type <code className="font-mono">{CONFIRM}</code> to allow queueing</span>
            <Input value={confirm} disabled={run.isPending} onChange={e => setConfirm(e.target.value)}
              data-testid="input-batch-confirm" className="h-8 w-64 font-mono" autoComplete="off" />
          </label>
          <Button size="sm" data-testid="button-batch-queue" disabled={run.isPending || !applyValid} onClick={() => submit(true)}>Queue bounded batch</Button>
          </>)}
      </div>
      {managedRunner && (
        <Alert data-testid="text-managed-runner-note"><AlertDescription className="text-xs">
          Queueing is disabled because a managed runner is registered (or its registration could not be confirmed).
          The runner owns scoped admission from its audited manifest, and this API may not have that manifest, so a manual
          queue here could admit assets outside scope. Preview still works. To control intake, use Pause or Resume admission
          on the Overview tab, and use Retry on failed records in the Review queue to reset them for the runner's next bounded run.
        </AlertDescription></Alert>
      )}
      {actionError && <Alert variant="destructive"><AlertDescription>{actionError}</AlertDescription></Alert>}
      {result && <Alert variant={result.error ? "destructive" : "default"}><AlertDescription className="text-xs font-mono break-words">
        Run {result.run_id}: {summary(result.stats)}{result.error && ` · Error: ${result.error}`}
      </AlertDescription></Alert>}
    </section>
  );
}
