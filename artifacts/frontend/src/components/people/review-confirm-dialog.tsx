import { useEffect, useMemo, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import {
  useGetPersonReviewGrid,
  useConfirmPerson,
  getGetPersonReviewGridQueryKey,
  getGetPersonQueryKey,
  getListPeopleQueryKey,
  type ReviewGridItem,
} from "@workspace/api-client-react";
import { Check, User, Mic } from "lucide-react";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";

const key = (i: ReviewGridItem) => i.appearance_id;

/**
 * "Review and confirm": every face currently called this person, the ones
 * least like the rest first. Everything starts selected; the reviewer
 * deselects the wrong faces. Selected faces become confirmed samples, and
 * deselected faces are taken off this person.
 */
export default function ReviewConfirmDialog({
  personId,
  personName,
  open,
  onOpenChange,
}: {
  personId: string;
  personName: string;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const qc = useQueryClient();
  const { data, isLoading } = useGetPersonReviewGrid(personId, {
    query: { enabled: open, queryKey: getGetPersonReviewGridQueryKey(personId) },
  });
  const confirm = useConfirmPerson();
  const [deselected, setDeselected] = useState<Set<string>>(new Set());
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (open) {
      setDeselected(new Set());
      setError(null);
    }
  }, [open, personId]);

  const items = data?.items ?? [];
  const pending = useMemo(() => items.filter((i) => !i.confirmed), [items]);
  const keepCount = items.length - deselected.size;

  const toggle = (i: ReviewGridItem) =>
    setDeselected((prev) => {
      const next = new Set(prev);
      if (next.has(key(i))) next.delete(key(i));
      else next.add(key(i));
      return next;
    });

  const save = () => {
    setError(null);
    const ref = (i: ReviewGridItem) => ({
      media_id: i.media_id,
      speaker_label: i.speaker_label ?? null,
      face_cluster_id: i.face_cluster_id,
    });
    const samples = pending.filter((i) => !deselected.has(key(i))).map(ref);
    const remove = items.filter((i) => deselected.has(key(i))).map(ref);
    if (!samples.length && !remove.length) {
      onOpenChange(false);
      return;
    }
    confirm.mutate(
      { id: personId, data: { samples, remove } },
      {
        onSuccess: () => {
          qc.invalidateQueries({ queryKey: getGetPersonReviewGridQueryKey(personId) });
          qc.invalidateQueries({ queryKey: getGetPersonQueryKey(personId) });
          qc.invalidateQueries({ queryKey: getListPeopleQueryKey() });
          onOpenChange(false);
        },
        onError: (e) => setError((e as { data?: { detail?: string } })?.data?.detail ?? "Could not save the review"),
      },
    );
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-5xl max-h-[90vh] flex flex-col">
        <DialogHeader>
          <DialogTitle>Review and confirm: {personName}</DialogTitle>
          <DialogDescription>
            Deselect any face that is not {personName}. The faces least like the others are shown first.
            Selected faces count as confirmed. Deselected faces are taken off {personName}, but the voice
            on that clip stays.
          </DialogDescription>
        </DialogHeader>
        <div className="flex-1 overflow-y-auto -mx-1 px-1">
          {isLoading ? (
            <p className="text-sm text-muted-foreground py-10 text-center">Loading faces…</p>
          ) : !items.length ? (
            <p className="text-sm text-muted-foreground py-10 text-center">
              No faces are linked to {personName}.
              {data?.voice_only_count ? ` ${data.voice_only_count} voice-only clip(s) are not shown.` : ""}
            </p>
          ) : (
            <div className="grid gap-2 grid-cols-4 sm:grid-cols-6 md:grid-cols-8">
              {items.map((i) => {
                const off = deselected.has(key(i));
                return (
                  <button
                    key={key(i)}
                    type="button"
                    onClick={() => toggle(i)}
                    title={`${i.media_filename ?? i.media_id}${i.distance != null ? ` · distance ${i.distance.toFixed(2)}` : ""}`}
                    className={`relative aspect-square rounded-lg overflow-hidden border-2 transition-all ${
                      off ? "border-destructive/70 opacity-40 grayscale" : "border-primary/60"
                    }`}
                  >
                    {i.thumbnail_url ? (
                      <img src={`/api/thumbnails/${i.thumbnail_url}`} className="h-full w-full object-cover" />
                    ) : (
                      <User className="h-8 w-8 text-muted-foreground/50 m-auto" />
                    )}
                    <span
                      className={`absolute top-1 right-1 h-5 w-5 rounded-full flex items-center justify-center text-white ${
                        off ? "bg-black/60" : "bg-primary"
                      }`}
                    >
                      {!off && <Check className="h-3 w-3" />}
                    </span>
                    {i.speaker_label && (
                      <span className="absolute bottom-1 left-1 rounded bg-black/60 px-1 text-[9px] text-white flex items-center gap-0.5">
                        <Mic className="h-2.5 w-2.5" /> voice
                      </span>
                    )}
                    {i.confirmed && !off && (
                      <span className="absolute bottom-1 right-1 rounded bg-primary/80 px-1 text-[9px] text-white">confirmed</span>
                    )}
                  </button>
                );
              })}
            </div>
          )}
        </div>
        {error && <p className="text-sm text-destructive">{error}</p>}
        <DialogFooter className="items-center gap-2 sm:justify-between">
          <span className="text-xs text-muted-foreground">
            {keepCount} selected · {deselected.size} to remove
            {data?.voice_only_count ? ` · ${data.voice_only_count} voice-only clip(s) not shown` : ""}
          </span>
          <div className="flex gap-2">
            <Button variant="outline" onClick={() => onOpenChange(false)}>Later</Button>
            <Button onClick={save} disabled={confirm.isPending || isLoading || !items.length}>
              {confirm.isPending ? "Saving…" : "Confirm selected"}
            </Button>
          </div>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
