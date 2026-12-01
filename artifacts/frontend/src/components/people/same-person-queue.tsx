import { useState } from "react";
import { Link } from "wouter";
import { useQueryClient } from "@tanstack/react-query";
import {
  useGetSamePersonQueue,
  useDecideSamePerson,
  getGetSamePersonQueueQueryKey,
  getListPeopleQueryKey,
  type PersonBrief,
  type SamePersonPair,
} from "@workspace/api-client-react";
import { Check, X, User, Film, GitMerge } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";

function Face({ p, keep, onKeep }: { p: PersonBrief; keep: boolean; onKeep: () => void }) {
  return (
    <div className={`flex flex-col items-center gap-2 p-3 rounded-xl border transition-colors ${keep ? "border-primary/60 bg-primary/5" : "border-border/50"}`}>
      <Link href={`/people/${p.id}`} className="block h-28 w-28 rounded-lg overflow-hidden bg-muted">
        {p.thumbnail_url ? (
          <img src={`/api/thumbnails/${p.thumbnail_url}`} className="h-full w-full object-cover" />
        ) : (
          <User className="h-10 w-10 text-muted-foreground/50 m-auto mt-9" />
        )}
      </Link>
      <div className="text-sm font-semibold text-center truncate max-w-[9rem]" title={p.display_name}>{p.display_name}</div>
      <div className="text-[11px] text-muted-foreground flex items-center gap-1">
        <Film className="h-3 w-3" /> {p.asset_count ?? 0} videos
        {p.anchor && <Badge variant="outline" className="ml-1 h-4 px-1 text-[9px]">confirmed</Badge>}
      </div>
      <button
        className={`text-[11px] ${keep ? "text-primary font-medium" : "text-muted-foreground hover:text-foreground"}`}
        onClick={onKeep}
      >
        {keep ? "Keeps this name" : "Keep this name"}
      </button>
    </div>
  );
}

function PairCard({ pair }: { pair: SamePersonPair }) {
  const qc = useQueryClient();
  const decide = useDecideSamePerson();
  const defaultKeep =
    pair.b.anchor && !pair.a.anchor ? pair.b.id
    : pair.b.name_source === "manual" && pair.a.name_source !== "manual" ? pair.b.id
    : pair.a.id;
  const [keep, setKeep] = useState(defaultKeep);
  const [error, setError] = useState<string | null>(null);
  const answer = (same: boolean) => {
    setError(null);
    decide.mutate(
      { data: { person_a: pair.a.id, person_b: pair.b.id, same, keep: same ? keep : null } },
      {
        onSuccess: () => {
          qc.invalidateQueries({ queryKey: getGetSamePersonQueueQueryKey() });
          qc.invalidateQueries({ queryKey: getListPeopleQueryKey() });
        },
        onError: (e: any) => setError(e?.data?.detail ?? "Could not save the answer"),
      },
    );
  };
  return (
    <div className="rounded-2xl border border-border/50 bg-card/40 p-4 flex flex-col gap-3">
      <div className="flex items-center justify-between text-xs text-muted-foreground">
        <span>{pair.reason}</span>
        <Badge variant="outline" className="capitalize">{pair.confidence_label}</Badge>
      </div>
      <div className="flex items-center justify-center gap-4">
        <Face p={pair.a} keep={keep === pair.a.id} onKeep={() => setKeep(pair.a.id)} />
        <GitMerge className="h-5 w-5 text-muted-foreground shrink-0" />
        <Face p={pair.b} keep={keep === pair.b.id} onKeep={() => setKeep(pair.b.id)} />
      </div>
      {error && <p className="text-xs text-destructive">{error}</p>}
      <div className="flex gap-2 justify-center">
        <Button size="sm" onClick={() => answer(true)} disabled={decide.isPending}>
          <Check className="h-4 w-4 mr-1" /> Same person
        </Button>
        <Button size="sm" variant="outline" onClick={() => answer(false)} disabled={decide.isPending}>
          <X className="h-4 w-4 mr-1" /> Different people
        </Button>
      </div>
    </div>
  );
}

export default function SamePersonQueue() {
  const { data, isLoading } = useGetSamePersonQueue({ limit: 24 });
  if (isLoading) return <p className="text-sm text-muted-foreground py-10 text-center">Loading…</p>;
  if (!data?.report_id) {
    return (
      <p className="text-sm text-muted-foreground py-16 text-center max-w-md mx-auto">
        No questions yet. Questions come from a merge dry run, which an admin starts from
        People maintenance. Nothing is merged until you answer.
      </p>
    );
  }
  if (!data.items.length) {
    return <p className="text-sm text-muted-foreground py-16 text-center">Every pair from the latest merge dry run has been answered.</p>;
  }
  return (
    <div className="flex flex-col gap-4">
      <p className="text-sm text-muted-foreground">
        "Same person" merges the two and counts their faces as confirmed. "Different people" is remembered, so the pair is never suggested again.
        Merges can be undone from the person's page.
      </p>
      <div className="grid gap-4 grid-cols-1 lg:grid-cols-2 2xl:grid-cols-3">
        {data.items.map((pair) => (
          <PairCard key={`${pair.a.id}-${pair.b.id}`} pair={pair} />
        ))}
      </div>
    </div>
  );
}
