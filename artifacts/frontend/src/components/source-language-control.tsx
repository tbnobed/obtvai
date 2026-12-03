import { useEffect, useState } from "react";
import {
  useSetSourceLanguage, getGetMediaQueryKey, getGetMediaTranscriptQueryKey,
  getListMediaQueryKey, getListJobsQueryKey,
} from "@workspace/api-client-react";
import type { MediaAsset, ProcessingJob } from "@workspace/api-client-react";
import { useQueryClient } from "@tanstack/react-query";
import { useCanEdit } from "@/lib/auth";
import { Button } from "@/components/ui/button";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { ChevronDown, ChevronRight, Loader2 } from "lucide-react";

const languages = [
  ["en", "English"], ["es", "Spanish"], ["fr", "French"], ["de", "German"],
  ["pt", "Portuguese"], ["it", "Italian"], ["nl", "Dutch"], ["ru", "Russian"],
  ["ja", "Japanese"], ["ko", "Korean"], ["zh", "Chinese"], ["ar", "Arabic"],
  ["hi", "Hindi"], ["ms", "Malay"], ["id", "Indonesian"],
];
export const languageDisplayName = (code?: string | null) =>
  languages.find(([c]) => c === code)?.[1] ?? (code ? code.toUpperCase() : null);

export function SourceLanguageControl({ asset, jobs = [] }: { asset: MediaAsset; jobs?: ProcessingJob[] }) {
  const canEdit = useCanEdit(), queryClient = useQueryClient();
  const [source, setSource] = useState(asset.source_language_override ?? "auto");
  const mutation = useSetSourceLanguage();
  const needsReview = asset.language_detection?.status === "needs_review";
  const transcribing = jobs.some(j => j.job_type === "transcribe" && ["pending", "running"].includes(j.status));
  const [open, setOpen] = useState(needsReview || transcribing);

  useEffect(() => {
    setSource(asset.source_language_override ?? "auto");
    setOpen(asset.language_detection?.status === "needs_review");
  }, [asset.id, asset.source_language_override, asset.language_detection?.status]);

  const fingerprint = jobs.filter(j => ["transcribe", "index", "analyze"].includes(j.job_type))
    .map(j => `${j.id}:${j.status}`).sort().join("|");
  useEffect(() => {
    queryClient.invalidateQueries({ queryKey: getGetMediaQueryKey(asset.id) });
    queryClient.invalidateQueries({ queryKey: getGetMediaTranscriptQueryKey(asset.id) });
    queryClient.invalidateQueries({ queryKey: getListMediaQueryKey() });
  }, [asset.id, fingerprint, queryClient]);

  const detectedLabel = languageDisplayName(asset.detected_language);

  return (
    <section className="px-3 pt-1.5 shrink-0" aria-label="Source speech settings">
      <button
        type="button"
        onClick={() => setOpen(v => !v)}
        className={`flex items-center gap-1 text-[11px] hover:text-foreground transition-colors ${
          needsReview ? "text-destructive font-medium" : "text-muted-foreground"
        }`}
      >
        {open ? <ChevronDown className="h-3 w-3 shrink-0" /> : <ChevronRight className="h-3 w-3 shrink-0" />}
        <span>
          {transcribing
            ? "Re-transcribing…"
            : needsReview
              ? "Confirm source language"
              : detectedLabel
                ? `Source language: ${detectedLabel}`
                : "Source language…"}
        </span>
        {transcribing && <Loader2 className="h-3 w-3 animate-spin ml-0.5" />}
      </button>

      {open && (
        <div className="mt-1.5 rounded-md border border-border/70 bg-muted/20 p-2 space-y-1.5">
          {needsReview && (
            <p className="text-[11px] text-destructive" role="alert">
              Automatic detection was ambiguous. Pick the spoken language and re-transcribe.
            </p>
          )}
          <div className="flex items-center gap-1.5">
            <Select value={source} onValueChange={setSource} disabled={!canEdit || transcribing || mutation.isPending}>
              <SelectTrigger id="source-speech-language" className="h-7 text-xs flex-1" aria-label="Source speech language">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="auto">Detect automatically</SelectItem>
                {languages.map(([code, label]) => <SelectItem key={code} value={code}>{label}</SelectItem>)}
                {source !== "auto" && !languages.some(([c]) => c === source) &&
                  <SelectItem value={source}>{languageDisplayName(source) ?? source}</SelectItem>}
              </SelectContent>
            </Select>
            {canEdit && (
              <Button
                size="sm"
                variant="outline"
                className="h-7 text-xs shrink-0"
                disabled={transcribing || mutation.isPending}
                onClick={() => mutation.mutate(
                  { id: asset.id, data: { language: source === "auto" ? null : source, reprocess: true } },
                  {
                    onSuccess: updated => {
                      queryClient.setQueryData(getGetMediaQueryKey(asset.id), updated);
                      queryClient.invalidateQueries({ queryKey: getListJobsQueryKey({ media_id: asset.id }) });
                      queryClient.invalidateQueries({ queryKey: getListMediaQueryKey() });
                    },
                  },
                )}
              >
                {transcribing || mutation.isPending ? "Working…" : "Re-transcribe"}
              </Button>
            )}
          </div>
          {mutation.isError && <p className="text-[11px] text-destructive" role="alert">{mutation.error.message}</p>}
        </div>
      )}
    </section>
  );
}
