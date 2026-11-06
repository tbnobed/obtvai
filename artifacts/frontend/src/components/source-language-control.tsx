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

const languages = [
  ["en", "English"], ["es", "Spanish"], ["fr", "French"], ["de", "German"],
  ["pt", "Portuguese"], ["it", "Italian"], ["nl", "Dutch"], ["ru", "Russian"],
  ["ja", "Japanese"], ["ko", "Korean"], ["zh", "Chinese"], ["ar", "Arabic"],
  ["hi", "Hindi"], ["ms", "Malay"], ["id", "Indonesian"],
];
const name = (code?: string | null) => languages.find(([c]) => c === code)?.[1] ?? code?.toUpperCase() ?? "Not recorded";

export function SourceLanguageControl({ asset, jobs = [] }: { asset: MediaAsset; jobs?: ProcessingJob[] }) {
  const canEdit = useCanEdit(), queryClient = useQueryClient();
  const [source, setSource] = useState(asset.source_language_override ?? "auto");
  const mutation = useSetSourceLanguage();
  useEffect(() => setSource(asset.source_language_override ?? "auto"), [asset.id, asset.source_language_override]);
  const transcribing = jobs.some(j => j.job_type === "transcribe" && ["pending", "running"].includes(j.status));
  const fingerprint = jobs.filter(j => ["transcribe", "index", "analyze"].includes(j.job_type))
    .map(j => `${j.id}:${j.status}`).sort().join("|");
  useEffect(() => {
    queryClient.invalidateQueries({ queryKey: getGetMediaQueryKey(asset.id) });
    queryClient.invalidateQueries({ queryKey: getGetMediaTranscriptQueryKey(asset.id) });
    queryClient.invalidateQueries({ queryKey: getListMediaQueryKey() });
  }, [asset.id, fingerprint, queryClient]);
  const needsReview = asset.language_detection?.status === "needs_review";
  return <section className="px-3 pt-2 space-y-1" aria-label="Source speech settings">
    <p className="text-[10px] text-muted-foreground">
      Original keeps the source transcript. Translation is separate from source speech detection.
    </p>
    <label className="block text-[10px] font-medium" htmlFor="source-speech-language">Source speech</label>
    <Select value={source} onValueChange={setSource} disabled={!canEdit || transcribing || mutation.isPending}>
      <SelectTrigger id="source-speech-language" className="h-8 text-xs" aria-label="Source speech language">
        <SelectValue />
      </SelectTrigger>
      <SelectContent>
        <SelectItem value="auto">Detect automatically</SelectItem>
        {languages.map(([code, label]) => <SelectItem key={code} value={code}>{label}</SelectItem>)}
        {source !== "auto" && !languages.some(([c]) => c === source) &&
          <SelectItem value={source}>{name(source)}</SelectItem>}
      </SelectContent>
    </Select>
    <p className={`text-[10px] ${needsReview ? "text-destructive" : "text-muted-foreground"}`} role={needsReview ? "alert" : undefined}>
      {needsReview ? "Automatic detection was ambiguous. Confirm the source language to continue." :
        `Transcript language: ${name(asset.detected_language)}${asset.source_language_override ? " · manual source setting" : ""}`}
    </p>
    {canEdit && <Button size="sm" variant="outline" className="h-7 text-[10px] w-full"
      disabled={transcribing || mutation.isPending}
      onClick={() => mutation.mutate({ id: asset.id, data: { language: source === "auto" ? null : source, reprocess: true } }, {
        onSuccess: updated => {
          queryClient.setQueryData(getGetMediaQueryKey(asset.id), updated);
          queryClient.invalidateQueries({ queryKey: getListJobsQueryKey({ media_id: asset.id }) });
          queryClient.invalidateQueries({ queryKey: getListMediaQueryKey() });
        },
      })}>
      {transcribing || mutation.isPending ? "Re-transcribing…" : "Apply and re-transcribe"}
    </Button>}
    {mutation.isError && <p className="text-[10px] text-destructive" role="alert">{mutation.error.message}</p>}
    <p className="text-[10px] text-muted-foreground">Re-transcription refreshes source text and analysis. Saved drafts keep their clips.</p>
  </section>;
}
