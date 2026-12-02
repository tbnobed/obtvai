import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import {
  useGetReanalyzePreview,
  useReanalyzePeople,
  getGetReanalyzePreviewQueryKey,
  getListPeopleQueryKey,
} from "@workspace/api-client-react";
import { ChevronLeft } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";

export default function ReanalyzeLibraryPanel({ onBack }: { onBack: () => void }) {
  const qc = useQueryClient();
  const { data, isLoading, isError } = useGetReanalyzePreview({
    query: { queryKey: getGetReanalyzePreviewQueryKey(), refetchOnMount: "always" },
  });
  const reanalyze = useReanalyzePeople();
  const [typed, setTyped] = useState("");
  const [result, setResult] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const phrase = data ? `delete ${data.people_to_delete} people` : "";
  const matches = !!data && typed.trim().toLowerCase() === phrase;

  const run = () => {
    if (!matches) return;
    setError(null);
    reanalyze.mutate(undefined, {
      onSuccess: (r) => {
        setTyped("");
        setResult(
          r.assets_queued > 0
            ? `Queued ${r.jobs_created} analysis jobs across ${r.assets_queued} assets. People will appear as processing completes.`
            : "Nothing to re-analyze: all assets are already queued or processing.",
        );
        qc.invalidateQueries({ queryKey: getListPeopleQueryKey() });
        qc.invalidateQueries({ queryKey: getGetReanalyzePreviewQueryKey() });
      },
      onError: () => setError("Re-analysis request failed. Check the API server."),
    });
  };

  return (
    <div className="flex flex-col gap-4 min-h-0">
      <button className="text-xs text-muted-foreground hover:text-foreground flex items-center gap-1 self-start" onClick={onBack}>
        <ChevronLeft className="h-3 w-3" /> All maintenance jobs
      </button>
      <div className="rounded-xl border border-destructive/40 bg-destructive/5 p-4 flex flex-col gap-3">
        <span className="text-sm font-semibold">Re-analyze Library</span>
        <p className="text-sm text-muted-foreground">
          Deletes every person who was not named by hand, is not confirmed, and is not archived or marked
          Not a person, together with their clips. Then re-runs voice and face analysis on every ready asset,
          which identifies people again from scratch. Deleted people cannot be restored.
        </p>
        {isLoading ? (
          <p className="text-sm text-muted-foreground">Counting…</p>
        ) : isError || !data ? (
          <p className="text-sm text-destructive">Could not count the people it would delete.</p>
        ) : (
          <>
            <p className="text-sm">
              It will delete <span className="font-semibold text-destructive">{data.people_to_delete.toLocaleString()} people</span> and
              queue analysis for <span className="font-semibold">{data.assets.toLocaleString()} assets</span>.
            </p>
            <label className="text-xs text-muted-foreground">
              To confirm, type <span className="font-mono text-foreground">{phrase}</span>
            </label>
            <Input value={typed} onChange={(e) => setTyped(e.target.value)} placeholder={phrase} autoComplete="off" />
            <Button variant="destructive" className="self-end" onClick={run} disabled={!matches || reanalyze.isPending}>
              {reanalyze.isPending ? "Queuing…" : "Re-analyze Library"}
            </Button>
          </>
        )}
        {error && <p className="text-sm text-destructive">{error}</p>}
        {result && <p className="text-sm text-primary">{result}</p>}
      </div>
    </div>
  );
}
