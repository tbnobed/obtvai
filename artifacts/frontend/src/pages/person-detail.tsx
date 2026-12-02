import { useEffect, useMemo, useRef, useState } from "react";
import { ArchiveVideo } from "@/components/archive-video";
import { useRoute, Link } from "wouter";
import {
  useGetPerson,
  useRestorePersonName,
  getGetPersonQueryKey,
  getListPeopleQueryKey,
  useUpdatePerson,
  useMergePerson,
  useSplitPerson,
  useUnmergePerson,
  useListPeople,
  useGetVoiceProfile,
  getGetVoiceProfileQueryKey,
  useAddVoiceSample,
  useUploadVoiceSample,
  useDeleteVoiceSample,
  useCreateVoiceGeneration,
  useListVoiceGenerations,
  getListVoiceGenerationsQueryKey,
  useDeleteVoiceGeneration,
  useCreateLipsyncVideo,
  useUploadLipsyncReference,
  useDeleteLipsyncReference,
  useTuneVoice,
  useSetVoicePreset,
  useSetVoiceSettings,
  useGetPersonAssetMoments,
  getGetPersonAssetMomentsQueryKey,
  useReprofilePerson,
  useFaceSearchPerson,
  useClearFaceSearch,
  useUpdatePersonPhoto,
  useDeletePersonPhoto,
  useConfirmPerson,
  useMarkPersonReviewPrompted,
  getGetPersonReviewGridQueryKey,
} from "@workspace/api-client-react";
import ReviewConfirmDialog from "@/components/people/review-confirm-dialog";
import type { FaceSearchResult, PersonAppearance, VoiceGeneration, VoiceSettings, VoiceSettingsEngine } from "@workspace/api-client-react";
import { useQueryClient } from "@tanstack/react-query";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { VoiceInput, VoiceTextarea } from "@/components/voice-input";
import { Badge } from "@/components/ui/badge";
import { Slider } from "@/components/ui/slider";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogFooter,
  DialogTrigger,
} from "@/components/ui/dialog";
import {
  Select, SelectContent, SelectItem, SelectTrigger, SelectValue,
} from "@/components/ui/select";
import {
  ArrowLeft, User, Pencil, Merge, Film, Mic, MessageSquareQuote, Scissors,
  AudioWaveform, Upload, Trash2, Loader2, Play, Download, Plus, Sparkles,
  SlidersHorizontal, ChevronDown, ChevronUp, Eye, Undo2, Check, Search,
  RefreshCw, Globe, ScanSearch, ExternalLink, AlertTriangle,
  LayoutGrid, List, ChevronLeft, ChevronRight, Clapperboard, BadgeCheck, MicOff,
} from "lucide-react";

const PLACEHOLDER_NAME = /^(person ?[0-9]+|speaker[_ -]*[0-9]+|vo ?[0-9]*|unknown.*|unidentified.*)$/i;
import { useLocation } from "wouter";

const XTTS_LANGUAGES: { code: string; label: string }[] = [
  { code: "en", label: "English" },
  { code: "es", label: "Spanish" },
  { code: "fr", label: "French" },
  { code: "de", label: "German" },
  { code: "it", label: "Italian" },
  { code: "pt", label: "Portuguese" },
  { code: "pl", label: "Polish" },
  { code: "tr", label: "Turkish" },
  { code: "ru", label: "Russian" },
  { code: "nl", label: "Dutch" },
  { code: "cs", label: "Czech" },
  { code: "ar", label: "Arabic" },
  { code: "zh-cn", label: "Chinese" },
  { code: "ja", label: "Japanese" },
  { code: "hu", label: "Hungarian" },
  { code: "ko", label: "Korean" },
  { code: "hi", label: "Hindi" },
];

// A pending face search older than 10 minutes is treated as stuck (worker died,
// queue unavailable) so the button re-enables and polling stops.
function faceSearchActive(fs?: FaceSearchResult | null): boolean {
  if (fs?.status !== "pending") return false;
  if (!fs.queued_at) return true;
  return Date.now() - Date.parse(fs.queued_at) <= 10 * 60 * 1000;
}

function parseTimecode(v: string): number | null {
  const t = v.trim();
  if (!t) return null;
  if (/^\d+(\.\d+)?$/.test(t)) return parseFloat(t);
  const parts = t.split(":").map((p) => p.trim());
  if (parts.some((p) => p === "" || !/^\d+(\.\d+)?$/.test(p))) return null;
  const nums = parts.map(parseFloat);
  if (nums.length === 2) return nums[0] * 60 + nums[1];
  if (nums.length === 3) return nums[0] * 3600 + nums[1] * 60 + nums[2];
  return null;
}

const PRESET_LABELS: Record<string, string> = {
  natural: "Natural",
  expressive: "Expressive",
  steady: "Steady",
  warm: "Warm",
};

// XTTS stock defaults — sliders start here.
const DEFAULT_TUNE = { speed: 1.0, temperature: 0.65, top_p: 0.85, repetition_penalty: 2.0 };

const TUNE_SLIDERS: {
  key: keyof typeof DEFAULT_TUNE;
  label: string;
  hint: string;
  min: number;
  max: number;
  step: number;
}[] = [
  { key: "speed", label: "Speed", hint: "pace of delivery", min: 0.7, max: 1.3, step: 0.05 },
  { key: "temperature", label: "Expressiveness", hint: "higher = livelier, less stable", min: 0.2, max: 1.2, step: 0.05 },
  { key: "top_p", label: "Stability", hint: "lower = safer, flatter", min: 0.3, max: 1.0, step: 0.05 },
  { key: "repetition_penalty", label: "Clarity", hint: "higher = crisper, can clip words", min: 1.5, max: 12, step: 0.5 },
];

function VoiceSection({
  personId,
  personName,
  appearances,
  voicePreset,
  voiceSettings,
}: {
  personId: string;
  personName: string;
  appearances: PersonAppearance[];
  voicePreset: string | null | undefined;
  voiceSettings: VoiceSettings | null | undefined;
}) {
  const queryClient = useQueryClient();
  const { data: profile } = useGetVoiceProfile(personId, {
    query: {
      queryKey: getGetVoiceProfileQueryKey(personId),
      enabled: !!personId,
      refetchInterval: (q) =>
        q.state.data?.samples?.some((s) => s.status === "pending") ? 2500 : false,
    },
  });
  const { data: generations } = useListVoiceGenerations(personId, {
    query: {
      queryKey: getListVoiceGenerationsQueryKey(personId),
      enabled: !!personId,
      refetchInterval: (q) =>
        q.state.data?.some((g) =>
          g.status === "pending" || g.status === "running" ||
          g.video_status === "pending" || g.video_status === "running") ? 2000 : false,
    },
  });

  const addSample = useAddVoiceSample();
  const uploadSample = useUploadVoiceSample();
  const deleteSample = useDeleteVoiceSample();
  const createGen = useCreateVoiceGeneration();
  const deleteGen = useDeleteVoiceGeneration();
  const lipsync = useCreateLipsyncVideo();
  const uploadRef = useUploadLipsyncReference();
  const deleteRef = useDeleteLipsyncReference();
  const tuneVoice = useTuneVoice();
  const setPreset = useSetVoicePreset();
  const saveSettings = useSetVoiceSettings();

  const invalidateProfile = () =>
    queryClient.invalidateQueries({ queryKey: getGetVoiceProfileQueryKey(personId) });
  const invalidateGens = () =>
    queryClient.invalidateQueries({ queryKey: getListVoiceGenerationsQueryKey(personId) });

  const [addOpen, setAddOpen] = useState(false);
  const [sampleMedia, setSampleMedia] = useState("");
  const [sampleStart, setSampleStart] = useState("");
  const [sampleEnd, setSampleEnd] = useState("");
  const [rangeError, setRangeError] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const refVideoInputRef = useRef<HTMLInputElement>(null);

  const handleReferenceUpload = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    uploadRef.mutate({ id: personId, data: { file } }, { onSuccess: invalidateProfile });
    e.target.value = "";
  };

  const [genText, setGenText] = useState("");
  const [genLang, setGenLang] = useState("en");
  const [genSpeed, setGenSpeed] = useState(1.0);
  const [genEngine, setGenEngine] = useState<VoiceSettingsEngine | "auto">("auto");
  const [genTarget, setGenTarget] = useState("");
  const [tuneOpen, setTuneOpen] = useState(false);
  const [tune, setTune] = useState<typeof DEFAULT_TUNE>({
    ...DEFAULT_TUNE,
    ...(voiceSettings
      ? Object.fromEntries(Object.entries(voiceSettings).filter(([, v]) => typeof v === "number"))
      : {}),
  });

  // A person can match several diarized speakers in one asset, giving multiple
  // speaking appearances with the same media_id — dedupe to one dropdown entry
  // per asset, keeping the earliest first-spoken time.
  const speakingAppearances = (() => {
    const byMedia = new Map<string, PersonAppearance>();
    for (const a of appearances) {
      if (!a.speaker_label) continue;
      const prev = byMedia.get(a.media_id);
      if (!prev || (a.first_spoken_at ?? Infinity) < (prev.first_spoken_at ?? Infinity)) {
        byMedia.set(a.media_id, a);
      }
    }
    return Array.from(byMedia.values());
  })();

  const submitSample = () => {
    setRangeError(null);
    const start = parseTimecode(sampleStart);
    const end = parseTimecode(sampleEnd);
    if (!sampleMedia || start == null || end == null) {
      setRangeError("Enter start and end as seconds or hh:mm:ss.");
      return;
    }
    if (end <= start) { setRangeError("End must be after start."); return; }
    if (end - start > 60) { setRangeError("Keep samples under 60 seconds."); return; }
    addSample.mutate(
      { id: personId, data: { media_id: sampleMedia, start_time: start, end_time: end } },
      {
        onSuccess: () => {
          setAddOpen(false);
          setSampleStart("");
          setSampleEnd("");
          invalidateProfile();
        },
        onError: () => setRangeError("Could not add the sample — check the time range."),
      },
    );
  };

  const handleUpload = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    uploadSample.mutate(
      { id: personId, data: { file } },
      { onSuccess: invalidateProfile },
    );
    e.target.value = "";
  };

  const tuneChanged = TUNE_SLIDERS.some((s) => tune[s.key] !== DEFAULT_TUNE[s.key]);

  const submitGeneration = () => {
    if (!genText.trim()) return;
    const target = parseFloat(genTarget);
    createGen.mutate(
      {
        id: personId,
        data: {
          text: genText.trim(),
          language: genLang,
          ...(tuneOpen && tuneChanged
            ? { settings: { ...tune, ...(genEngine !== "auto" ? { engine: genEngine } : {}) } }
            : genEngine !== "auto"
              ? { settings: { engine: genEngine } }
              : {}),
          ...(genSpeed !== 1.0 ? { speed: genSpeed } : {}),
          ...(Number.isFinite(target) && target >= 1 ? { target_seconds: target } : {}),
        },
      },
      { onSuccess: () => { setGenText(""); invalidateGens(); } },
    );
  };

  const saveTuneAsDefault = () => {
    saveSettings.mutate(
      { id: personId, data: tuneChanged ? tune : {} },
      {
        onSuccess: () =>
          queryClient.invalidateQueries({ queryKey: getGetPersonQueryKey(personId) }),
      },
    );
  };

  const submitTune = () => {
    const text = genText.trim();
    if (!text) return;
    tuneVoice.mutate(
      { id: personId, data: { text: text.slice(0, 400), language: genLang } },
      { onSuccess: () => { setGenText(""); invalidateGens(); } },
    );
  };

  const choosePreset = (preset: string) => {
    setPreset.mutate(
      { id: personId, data: { preset } },
      {
        onSuccess: () =>
          queryClient.invalidateQueries({ queryKey: getGetPersonQueryKey(personId) }),
      },
    );
  };

  const readySeconds = profile?.total_sample_seconds ?? 0;
  const minSeconds = profile?.min_sample_seconds ?? 10;

  return (
    <div className="mb-4">
      <div className="flex items-center gap-3 mb-3 flex-wrap">
        <h2 className="text-lg font-semibold flex items-center gap-2">
          <AudioWaveform className="h-5 w-5 text-primary" /> Voice Clone
        </h2>
        {profile?.ready ? (
          <Badge className="bg-green-500/15 text-green-400 border-green-500/30">ready</Badge>
        ) : (
          <Badge variant="outline">
            {Math.round(readySeconds)}s / {minSeconds}s of clean audio
          </Badge>
        )}
      </div>

      <div className="grid gap-3 lg:grid-cols-2 items-start">
        <div className="space-y-3">
        <div className="border border-border bg-card rounded-md p-3 space-y-3">
          <div className="flex items-center justify-between gap-2 flex-wrap">
            <h3 className="text-sm font-semibold">Clean Samples</h3>
            <div className="flex gap-2">
              <Dialog open={addOpen} onOpenChange={setAddOpen}>
                <DialogTrigger asChild>
                  <Button size="sm" variant="outline" className="gap-1.5" disabled={!speakingAppearances.length}>
                    <Plus className="h-3.5 w-3.5" /> From footage
                  </Button>
                </DialogTrigger>
                <DialogContent className="w-[calc(100vw-2rem)] max-w-lg grid-cols-[minmax(0,1fr)] max-h-[90dvh] overflow-y-auto">
                  <DialogHeader>
                    <DialogTitle>Add a Voice Sample from Footage</DialogTitle>
                  </DialogHeader>
                  <div className="min-w-0 space-y-4 pt-2">
                    <p className="text-sm text-muted-foreground">
                      Pick a stretch where only {personName} speaks — no music, no crosstalk. 10–30 seconds is ideal.
                    </p>
                    <div className="space-y-2 min-w-0">
                      <Label>Asset</Label>
                      <Select value={sampleMedia} onValueChange={setSampleMedia}>
                        <SelectTrigger className="min-w-0 max-w-full [&>span]:min-w-0 [&>span]:flex-1 [&>span]:text-left [&>span]:truncate [&>svg]:shrink-0">
                          <SelectValue placeholder="Choose an asset they speak in" />
                        </SelectTrigger>
                        <SelectContent className="max-w-[min(90vw,28rem)]">
                          {speakingAppearances.map((a) => (
                            <SelectItem key={a.media_id} value={a.media_id}>
                              <span className="block truncate" title={a.filename ?? undefined}>
                                {a.filename}
                                {a.first_spoken_at != null ? ` — first speaks at ${formatTimecode(a.first_spoken_at)}` : ""}
                              </span>
                            </SelectItem>
                          ))}
                        </SelectContent>
                      </Select>
                    </div>
                    <div className="grid grid-cols-2 gap-3">
                      <div className="min-w-0 space-y-2">
                        <Label>Start</Label>
                        <Input value={sampleStart} onChange={(e) => setSampleStart(e.target.value)} placeholder="e.g. 2:05 or 125" />
                      </div>
                      <div className="min-w-0 space-y-2">
                        <Label>End</Label>
                        <Input value={sampleEnd} onChange={(e) => setSampleEnd(e.target.value)} placeholder="e.g. 2:28 or 148" />
                      </div>
                    </div>
                    {rangeError && <p className="text-sm text-red-400">{rangeError}</p>}
                  </div>
                  <DialogFooter>
                    <Button variant="outline" onClick={() => setAddOpen(false)}>Cancel</Button>
                    <Button onClick={submitSample} disabled={addSample.isPending}>
                      {addSample.isPending ? "Adding..." : "Add Sample"}
                    </Button>
                  </DialogFooter>
                </DialogContent>
              </Dialog>
              <input
                ref={fileInputRef}
                type="file"
                accept=".wav,.mp3,.m4a,.flac,.ogg,audio/*"
                className="hidden"
                onChange={handleUpload}
              />
              <Button size="sm" variant="outline" className="gap-1.5"
                onClick={() => fileInputRef.current?.click()} disabled={uploadSample.isPending}>
                {uploadSample.isPending ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Upload className="h-3.5 w-3.5" />}
                Upload
              </Button>
            </div>
          </div>
          {uploadSample.isError && (
            <p className="text-xs text-red-400">
              Upload failed —{" "}
              {(uploadSample.error as { data?: { detail?: string } } | null)?.data?.detail ??
                "use wav, mp3, m4a, flac, or ogg."}
            </p>
          )}
          {profile?.samples?.length ? (
            <div className="space-y-2">
              {profile.samples.map((s) => (
                <div key={s.id} className="flex items-center gap-3 bg-muted/50 rounded p-2 text-sm">
                  <div className="flex-1 min-w-0">
                    <p className="truncate">
                      {s.filename || (s.source === "upload" ? "Uploaded audio" : "Clip")}
                      {s.start_time != null && s.end_time != null
                        ? ` · ${formatTimecode(s.start_time)}–${formatTimecode(s.end_time)}`
                        : ""}
                    </p>
                    <p className="text-xs text-muted-foreground">
                      {s.status === "ready"
                        ? `${(s.duration_seconds ?? 0).toFixed(1)}s`
                        : s.status === "error"
                          ? s.error_message || "Failed"
                          : "Processing..."}
                      {" · "}{s.source === "upload" ? "uploaded" : "from footage"}
                    </p>
                  </div>
                  {s.status === "pending" && <Loader2 className="h-4 w-4 animate-spin text-muted-foreground shrink-0" />}
                  {s.status === "error" && <Badge variant="outline" className="bg-red-500/15 text-red-400 shrink-0">error</Badge>}
                  {s.status === "ready" && (
                    <audio controls preload="none" src={`/api/voice/samples/${s.id}/audio`} className="h-8 w-44 shrink-0" />
                  )}
                  <Button
                    size="icon"
                    variant="ghost"
                    className="h-7 w-7 text-muted-foreground hover:text-red-400 shrink-0"
                    onClick={() => deleteSample.mutate({ id: s.id }, { onSuccess: invalidateProfile })}
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </Button>
                </div>
              ))}
            </div>
          ) : (
            <p className="text-sm text-muted-foreground">
              No samples yet. Add clean stretches of {personName} speaking — at least {minSeconds} seconds total unlocks cloning and dubbing in their own voice.
            </p>
          )}
        </div>

        <div className="border border-border bg-card rounded-md p-3 space-y-3">
          <div className="flex items-center gap-2 flex-wrap">
            <h3 className="text-sm font-semibold">Voice Generator</h3>
            {voiceSettings ? (
              <Badge className="bg-primary/15 text-primary border-primary/30 text-[10px]">
                style: Custom
              </Badge>
            ) : voicePreset ? (
              <Badge className="bg-primary/15 text-primary border-primary/30 text-[10px]">
                style: {PRESET_LABELS[voicePreset] ?? voicePreset}
              </Badge>
            ) : null}
            {profile?.ready ? (
              <Button
                size="sm"
                variant="ghost"
                className="ml-auto h-7 gap-1.5 text-xs text-muted-foreground"
                onClick={() => setTuneOpen((v) => !v)}
              >
                <SlidersHorizontal className="h-3.5 w-3.5" /> Fine-tune
              </Button>
            ) : null}
          </div>
          <div className="flex items-center gap-2 flex-wrap rounded border border-border/60 bg-muted/30 px-2.5 py-1.5">
            <Clapperboard className="h-3.5 w-3.5 text-muted-foreground shrink-0" />
            <span className="text-xs text-muted-foreground">
              Lipsync reference:{" "}
              {profile?.has_lipsync_reference
                ? "uploaded video"
                : "none — lipsync uses library footage of this person"}
            </span>
            {profile?.has_lipsync_reference ? (
              <a
                href={`/api/people/${personId}/lipsync/reference`}
                target="_blank"
                rel="noreferrer"
                className="text-xs text-primary hover:underline"
                data-testid="link-lipsync-reference"
              >
                view
              </a>
            ) : null}
            <input
              ref={refVideoInputRef}
              type="file"
              accept=".mp4,.mov,.m4v,.webm,.mkv,video/*"
              className="hidden"
              onChange={handleReferenceUpload}
            />
            <Button
              size="sm"
              variant="outline"
              className="ml-auto h-6 gap-1 text-[11px]"
              disabled={uploadRef.isPending}
              title="Upload a short video of this person's face (2–30s, front-facing) to use as the lipsync reference"
              data-testid="button-upload-lipsync-reference"
              onClick={() => refVideoInputRef.current?.click()}
            >
              {uploadRef.isPending ? <Loader2 className="h-3 w-3 animate-spin" /> : <Upload className="h-3 w-3" />}
              {profile?.has_lipsync_reference ? "Replace" : "Upload video"}
            </Button>
            {profile?.has_lipsync_reference ? (
              <Button
                size="icon"
                variant="ghost"
                className="h-6 w-6 text-muted-foreground hover:text-red-400"
                disabled={deleteRef.isPending}
                title="Remove the uploaded reference video"
                data-testid="button-delete-lipsync-reference"
                onClick={() => deleteRef.mutate({ id: personId }, { onSuccess: invalidateProfile })}
              >
                <Trash2 className="h-3 w-3" />
              </Button>
            ) : null}
          </div>
          {uploadRef.isError ? (
            <p className="text-xs text-red-400">
              Upload failed — use mp4, mov, m4v, webm, or mkv (500 MB max).
            </p>
          ) : null}
          {tuneOpen && profile?.ready ? (
            <div className="rounded border border-border/60 bg-muted/30 p-3 space-y-3">
              {TUNE_SLIDERS.map((s) => (
                <div key={s.key} className="space-y-1">
                  <div className="flex items-center justify-between text-xs">
                    <span className="font-medium">{s.label}</span>
                    <span className="text-muted-foreground">
                      {tune[s.key].toFixed(2)} <span className="hidden sm:inline">— {s.hint}</span>
                    </span>
                  </div>
                  <Slider
                    min={s.min}
                    max={s.max}
                    step={s.step}
                    value={[tune[s.key]]}
                    onValueChange={([v]) => setTune((t) => ({ ...t, [s.key]: v }))}
                  />
                </div>
              ))}
              <div className="flex items-center gap-2 pt-1">
                <p className="text-[11px] text-muted-foreground flex-1">
                  Speed changes the most. Generate below to hear these settings.
                </p>
                <Button size="sm" variant="ghost" className="h-7 text-xs"
                  onClick={() => setTune({ ...DEFAULT_TUNE })}>
                  Reset
                </Button>
                <Button size="sm" variant="outline" className="h-7 text-xs"
                  disabled={saveSettings.isPending}
                  onClick={saveTuneAsDefault}>
                  {saveSettings.isPending ? "Saving…" : "Save as default"}
                </Button>
              </div>
            </div>
          ) : null}
          {profile?.ready ? (
            <>
              <VoiceTextarea
                wrapperClassName="w-full"
                rows={3}
                value={genText}
                onChange={(e) => setGenText(e.target.value)}
                placeholder={`Type anything — hear it in ${personName}'s voice`}
                maxLength={2000}
              />
              <div className="flex items-center gap-4 flex-wrap">
                <div className="flex items-center gap-2 min-w-52 flex-1">
                  <span className="text-xs text-muted-foreground shrink-0">Speed</span>
                  <Slider
                    min={0.5}
                    max={2.0}
                    step={0.05}
                    value={[genSpeed]}
                    onValueChange={([v]) => setGenSpeed(v)}
                    className="flex-1"
                    data-testid="slider-gen-speed"
                  />
                  <span className="text-xs font-mono w-10 text-right">{genSpeed.toFixed(2)}x</span>
                </div>
                <div className="flex items-center gap-2">
                  <span className="text-xs text-muted-foreground shrink-0" title="Time-stretches the finished audio (pitch-preserving) to hit an exact total runtime">Match runtime</span>
                  <Input
                    type="number"
                    min={1}
                    max={3600}
                    step="any"
                    value={genTarget}
                    onChange={(e) => setGenTarget(e.target.value)}
                    placeholder="sec"
                    className="w-20 h-8 text-xs"
                    data-testid="input-gen-target-seconds"
                  />
                </div>
              </div>
              <div className="flex items-center gap-2">
                <Select value={genLang} onValueChange={setGenLang}>
                  <SelectTrigger className="w-36 h-9"><SelectValue /></SelectTrigger>
                  <SelectContent>
                    {XTTS_LANGUAGES.map((l) => (
                      <SelectItem key={l.code} value={l.code}>{l.label}</SelectItem>
                    ))}
                  </SelectContent>
                </Select>
                <Select
                  value={genEngine ?? "auto"}
                  onValueChange={(value) => setGenEngine(value as VoiceSettingsEngine | "auto")}
                >
                  <SelectTrigger className="w-40 h-9" data-testid="select-gen-engine"><SelectValue /></SelectTrigger>
                  <SelectContent>
                    <SelectItem value="auto">Engine: Auto</SelectItem>
                    <SelectItem value="qwen3">Qwen3-TTS</SelectItem>
                    <SelectItem value="chatterbox">Chatterbox</SelectItem>
                    <SelectItem value="turbo">Chatterbox Turbo</SelectItem>
                    <SelectItem value="xtts">XTTS</SelectItem>
                  </SelectContent>
                </Select>
                <Button variant="outline" className="ml-auto gap-2" onClick={submitTune}
                  disabled={!genText.trim() || tuneVoice.isPending}
                  title="Generate the same line in 4 synthesis styles, then pick the one that sounds best">
                  {tuneVoice.isPending
                    ? <><Loader2 className="h-4 w-4 animate-spin" /> Queuing...</>
                    : <><Sparkles className="h-4 w-4" /> Compare styles</>}
                </Button>
                <Button className="gap-2" onClick={submitGeneration}
                  disabled={!genText.trim() || createGen.isPending}>
                  {createGen.isPending
                    ? <><Loader2 className="h-4 w-4 animate-spin" /> Queuing...</>
                    : <><Play className="h-4 w-4" /> Generate</>}
                </Button>
              </div>
              {(createGen.isError || tuneVoice.isError) && (
                <p className="text-sm text-red-400">Generation failed to start — is the pipeline running?</p>
              )}
            </>
          ) : (
            <p className="text-sm text-muted-foreground">
              Locked until the voice profile is ready — add {Math.max(0, Math.ceil(minSeconds - readySeconds))} more seconds of clean samples.
            </p>
          )}
        </div>
        </div>

        <div className="border border-border bg-card rounded-md p-3 space-y-3">
          <h3 className="text-sm font-semibold">Generated Results</h3>
          {generations?.length ? (
            <div className="space-y-2 pt-1 max-h-[36rem] overflow-y-auto pr-1">
              {generations.map((g: VoiceGeneration) => (
                <div key={g.id} className="bg-muted/50 rounded p-2 text-sm space-y-1.5">
                  <div className="flex items-start gap-2">
                    <p className="flex-1 min-w-0 text-xs leading-relaxed line-clamp-1" title={g.text}>&ldquo;{g.text}&rdquo;</p>
                    <Button
                      size="icon"
                      variant="ghost"
                      className="h-6 w-6 text-muted-foreground hover:text-red-400 shrink-0"
                      onClick={() => deleteGen.mutate({ id: g.id }, { onSuccess: invalidateGens })}
                    >
                      <Trash2 className="h-3 w-3" />
                    </Button>
                  </div>
                  <div className="flex items-center gap-2">
                    <Badge variant="outline" className="text-[10px]">
                      {XTTS_LANGUAGES.find((l) => l.code === g.language)?.label ?? g.language}
                    </Badge>
                    {g.preset ? (
                      <Badge className="bg-primary/15 text-primary border-primary/30 text-[10px]">
                        {PRESET_LABELS[g.preset] ?? g.preset}
                      </Badge>
                    ) : null}
                    {g.status === "success" ? (
                      <>
                        <audio controls preload="none" src={`/api/voice/generations/${g.id}/audio`} className="h-8 flex-1 min-w-0" />
                        {g.preset ? (
                          g.preset === voicePreset ? (
                            <Badge className="bg-green-500/15 text-green-400 border-green-500/30 text-[10px] shrink-0">in use</Badge>
                          ) : (
                            <Button size="sm" variant="outline" className="h-7 text-xs shrink-0"
                              disabled={setPreset.isPending}
                              onClick={() => choosePreset(g.preset!)}>
                              Use this style
                            </Button>
                          )
                        ) : null}
                        <a href={`/api/voice/generations/${g.id}/audio`} download className="shrink-0">
                          <Button size="icon" variant="ghost" className="h-7 w-7"><Download className="h-3.5 w-3.5" /></Button>
                        </a>
                        {!g.video_status || g.video_status === "error" ? (
                          <Button size="sm" variant="outline" className="h-7 text-xs shrink-0 gap-1"
                            disabled={lipsync.isPending}
                            title="Render a lipsynced video of this person speaking this audio (runs locally on the GPU workers)"
                            data-testid={`button-lipsync-${g.id}`}
                            onClick={() => lipsync.mutate({ id: g.id }, { onSuccess: invalidateGens })}>
                            <Clapperboard className="h-3 w-3" /> Lipsync
                          </Button>
                        ) : null}
                      </>
                    ) : g.status === "error" ? (
                      <span className="text-xs text-red-400 truncate">{g.error_message || "Generation failed"}</span>
                    ) : (
                      <span className="text-xs text-muted-foreground flex items-center gap-1.5">
                        <Loader2 className="h-3 w-3 animate-spin" /> Generating… {Math.round(g.progress ?? 0)}%
                      </span>
                    )}
                  </div>
                  {g.video_status === "pending" || g.video_status === "running" ? (
                    <p className="text-xs text-muted-foreground flex items-center gap-1.5">
                      <Loader2 className="h-3 w-3 animate-spin" /> Rendering lipsync video on the GPU workers — this can take several minutes…
                    </p>
                  ) : g.video_status === "error" ? (
                    <p className="text-xs text-red-400 truncate" title={g.video_error ?? undefined}>
                      Lipsync failed: {g.video_error || "unknown error"}
                    </p>
                  ) : g.video_status === "success" ? (
                    <div className="flex items-center gap-2">
                      <video controls preload="metadata" src={`/api/voice/generations/${g.id}/video`}
                        className="h-40 rounded bg-black" data-testid={`video-lipsync-${g.id}`} />
                      <a href={`/api/voice/generations/${g.id}/video`} download className="shrink-0">
                        <Button size="icon" variant="ghost" className="h-7 w-7"><Download className="h-3.5 w-3.5" /></Button>
                      </a>
                    </div>
                  ) : null}
                </div>
              ))}
            </div>
          ) : (
            <p className="text-sm text-muted-foreground">Nothing generated yet — type a prompt on the left and hit Generate.</p>
          )}
        </div>
      </div>
    </div>
  );
}

function formatDuration(seconds: number | null | undefined) {
  if (!seconds) return "—";
  const m = Math.floor(seconds / 60);
  const s = Math.floor(seconds % 60);
  if (m >= 60) return `${Math.floor(m / 60)}h ${m % 60}m`;
  return `${m}m ${s}s`;
}

function formatTimecode(seconds: number | null | undefined) {
  if (seconds == null) return null;
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  const s = Math.floor(seconds % 60);
  return `${String(h).padStart(2, "0")}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
}

function MomentPlayerDialog({
  mediaId,
  filename,
  startTime,
  onClose,
}: {
  mediaId: string;
  filename: string;
  startTime: number | null;
  onClose: () => void;
}) {
  const videoRef = useRef<HTMLVideoElement | null>(null);
  return (
    <Dialog open={startTime != null} onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-w-4xl p-4">
        <DialogHeader>
          <DialogTitle className="text-sm font-medium flex items-center justify-between gap-3 pr-6">
            <span className="truncate">{filename}</span>
            <Link
              href={`/library/${mediaId}${startTime != null ? `?t=${Math.floor(startTime)}` : ""}`}
              className="text-xs text-primary hover:underline shrink-0 flex items-center gap-1"
            >
              <ExternalLink className="h-3 w-3" /> Open full player
            </Link>
          </DialogTitle>
        </DialogHeader>
        {startTime != null && (
          <ArchiveVideo
            ref={videoRef}
            src={`/api/media/${mediaId}/stream`}
            controls
            autoPlay
            className="w-full max-h-[70vh] object-contain bg-black rounded"
            onLoadedMetadata={() => {
              if (videoRef.current) videoRef.current.currentTime = startTime;
            }}
          />
        )}
      </DialogContent>
    </Dialog>
  );
}

function AppearanceMoments({
  personId,
  mediaId,
  filename,
}: {
  personId: string;
  mediaId: string;
  filename: string;
}) {
  const [playAt, setPlayAt] = useState<number | null>(null);
  const { data, isLoading, isError } = useGetPersonAssetMoments(personId, mediaId, {
    query: { queryKey: getGetPersonAssetMomentsQueryKey(personId, mediaId) },
  });

  if (isLoading) {
    return (
      <div className="px-4 pb-4 pt-1 text-xs text-muted-foreground flex items-center gap-1.5">
        <Loader2 className="h-3 w-3 animate-spin" /> Loading moments…
      </div>
    );
  }
  if (isError) {
    return (
      <p className="px-4 pb-4 pt-1 text-xs text-red-400">
        Could not load moments for this asset — try again.
      </p>
    );
  }
  if (!data || (!data.speaking?.length && !data.on_camera?.length)) {
    return (
      <p className="px-4 pb-4 pt-1 text-xs text-muted-foreground">
        No timecoded moments recorded for this asset.
      </p>
    );
  }
  return (
    <div className="px-4 pb-4 pt-1 space-y-3 border-t border-border/60 mt-3">
      {data.on_camera?.length ? (
        <div className="pt-3">
          <p className="text-xs font-semibold text-muted-foreground mb-1.5 flex items-center gap-1.5">
            <Eye className="h-3.5 w-3.5" /> On camera
          </p>
          <div className="flex flex-wrap gap-1.5">
            {data.on_camera.map((r, i) => (
              <button key={i} type="button" onClick={() => setPlayAt(r.start_time)}>
                <Badge
                  variant="outline"
                  className="text-xs font-mono cursor-pointer hover:border-primary hover:text-primary transition-colors"
                >
                  {formatTimecode(r.start_time)}–{formatTimecode(r.end_time)}
                </Badge>
              </button>
            ))}
          </div>
        </div>
      ) : null}
      {data.speaking?.length ? (
        <div className={data.on_camera?.length ? "" : "pt-3"}>
          <p className="text-xs font-semibold text-muted-foreground mb-1.5 flex items-center gap-1.5">
            <Mic className="h-3.5 w-3.5" /> Speaking ({data.speaking.length})
          </p>
          <div className="space-y-0.5 max-h-80 overflow-y-auto pr-1">
            {data.speaking.map((s, i) => (
              <button
                key={i}
                type="button"
                onClick={() => setPlayAt(s.start_time)}
                className="w-full text-left flex items-start gap-3 rounded px-2 py-1.5 hover:bg-muted/60 group"
              >
                <span className="text-xs font-mono text-primary shrink-0 mt-0.5">
                  {formatTimecode(s.start_time)}
                </span>
                <span className="text-xs text-muted-foreground group-hover:text-foreground leading-relaxed min-w-0">
                  {s.text}
                </span>
              </button>
            ))}
          </div>
        </div>
      ) : null}
      <MomentPlayerDialog
        mediaId={mediaId}
        filename={filename}
        startTime={playAt}
        onClose={() => setPlayAt(null)}
      />
    </div>
  );
}

export default function PersonDetail() {
  const [, params] = useRoute("/people/:id");
  const id = params?.id ?? "";
  const queryClient = useQueryClient();
  const restoreName = useRestorePersonName();
  const { data: person, isLoading } = useGetPerson(id, {
    query: {
      queryKey: getGetPersonQueryKey(id),
      enabled: !!id,
      refetchInterval: (query) =>
        faceSearchActive(query.state.data?.face_search) ? 4000 : false,
    },
  });
  const [reviewOpen, setReviewOpen] = useState(false);
  const markPrompted = useMarkPersonReviewPrompted();
  const confirmClip = useConfirmPerson();
  const autoPrompted = useRef<string | null>(null);
  // Open "Review and confirm" once, on the first visit to a named person
  // whose faces have never been reviewed.
  useEffect(() => {
    if (!person || person.id !== id || autoPrompted.current === id) return;
    autoPrompted.current = id;
    const named = !!person.name_source && !PLACEHOLDER_NAME.test(person.display_name.trim());
    if (named && !person.review_prompted && !person.anchor) {
      setReviewOpen(true);
      markPrompted.mutate({ id }, {
        onSuccess: () => queryClient.invalidateQueries({ queryKey: getListPeopleQueryKey() }),
      });
    }
  }, [person, id]);
  const handleConfirmClip = (a: PersonAppearance) => {
    confirmClip.mutate(
      { id, data: { samples: [{ media_id: a.media_id, speaker_label: a.speaker_label ?? null, face_cluster_id: a.face_cluster_id ?? null }] } },
      {
        onSuccess: () => {
          queryClient.invalidateQueries({ queryKey: getGetPersonQueryKey(id) });
          queryClient.invalidateQueries({ queryKey: getGetPersonReviewGridQueryKey(id) });
          queryClient.invalidateQueries({ queryKey: getListPeopleQueryKey() });
        },
        onError: (e) => window.alert((e as { data?: { detail?: string } })?.data?.detail ?? "Confirm failed"),
      },
    );
  };

  const [mergeOpen, setMergeOpen] = useState(false);
  const [mergeSearch, setMergeSearch] = useState("");
  const [mergeSource, setMergeSource] = useState<{
    id: string;
    display_name: string;
    thumbnail_url?: string | null;
    asset_count?: number;
  } | null>(null);
  const [mergeSearchDebounced, setMergeSearchDebounced] = useState("");
  useEffect(() => {
    const t = setTimeout(() => setMergeSearchDebounced(mergeSearch.trim()), 300);
    return () => clearTimeout(t);
  }, [mergeSearch]);
  const mergeParams = useMemo(
    () => ({ ...(mergeSearchDebounced ? { q: mergeSearchDebounced } : {}), limit: 100 }),
    [mergeSearchDebounced]
  );
  const { data: mergePeoplePage, isLoading: mergePeopleLoading } = useListPeople(
    mergeParams,
    {
      query: {
        queryKey: getListPeopleQueryKey(mergeParams),
        enabled: mergeOpen,
        placeholderData: (p) => p,
      },
    }
  );

  const updatePerson = useUpdatePerson();
  const reprofilePerson = useReprofilePerson();
  const faceSearchPerson = useFaceSearchPerson();
  const clearFaceSearch = useClearFaceSearch();
  const updatePersonPhoto = useUpdatePersonPhoto();
  const deletePersonPhoto = useDeletePersonPhoto();
  const [photoError, setPhotoError] = useState<string | null>(null);
  const photoInputRef = useRef<HTMLInputElement>(null);
  const [reprofileQueued, setReprofileQueued] = useState(false);
  const mergePerson = useMergePerson();
  const splitPerson = useSplitPerson();
  const unmergePerson = useUnmergePerson();
  const [, navigate] = useLocation();

  const [renameOpen, setRenameOpen] = useState(false);
  const [newName, setNewName] = useState("");
  const [openMoments, setOpenMoments] = useState<Record<string, boolean>>({});
  const [appearView, setAppearView] = useState<"card" | "list">(
    () => (localStorage.getItem("person-appearances-view") === "list" ? "list" : "card"),
  );
  const [mainTab, setMainTab] = useState<"voice" | "appearances">(
    () => (localStorage.getItem("person-main-tab") === "appearances" ? "appearances" : "voice"),
  );
  const setAppearanceView = (v: "card" | "list") => {
    setAppearView(v);
    localStorage.setItem("person-appearances-view", v);
  };
  const [appearPage, setAppearPage] = useState(0);
  const APPEAR_PAGE_SIZE = 24;
  const totalAppearPages = Math.max(1, Math.ceil((person?.appearances?.length ?? 0) / APPEAR_PAGE_SIZE));
  const safeAppearPage = Math.min(appearPage, totalAppearPages - 1);
  const pagedAppearances = (person?.appearances ?? []).slice(
    safeAppearPage * APPEAR_PAGE_SIZE,
    (safeAppearPage + 1) * APPEAR_PAGE_SIZE,
  );
  const [editingBio, setEditingBio] = useState(false);
  const [bioDraft, setBioDraft] = useState("");

  const invalidate = () => {
    queryClient.invalidateQueries({ queryKey: getGetPersonQueryKey(id) });
    queryClient.invalidateQueries({ queryKey: getListPeopleQueryKey() });
  };

  const handleRename = (e: React.FormEvent) => {
    e.preventDefault();
    if (!newName.trim()) return;
    updatePerson.mutate(
      { id, data: { display_name: newName.trim() } },
      {
        onSuccess: () => {
          setRenameOpen(false);
          setNewName("");
          invalidate();
        },
      }
    );
  };

  const handleSplit = (
    e: React.MouseEvent,
    a: { media_id: string; speaker_label?: string | null; face_cluster_id?: string | null }
  ) => {
    e.preventDefault();
    e.stopPropagation();
    if (splitPerson.isPending) return;
    if (
      !window.confirm(
        "Split this appearance out into a new, separate person? Use this to undo a merge that combined two different people."
      )
    )
      return;
    splitPerson.mutate(
      {
        id,
        data: {
          media_id: a.media_id,
          speaker_label: a.speaker_label ?? null,
          face_cluster_id: a.face_cluster_id ?? null,
        },
      },
      {
        onSuccess: (newPerson) => {
          invalidate();
          navigate(`/people/${newPerson.id}`);
        },
        onError: (err: unknown) => {
          const e = err as { data?: { detail?: string; error?: string }; message?: string };
          window.alert(e?.data?.detail || e?.data?.error || e?.message || "Split failed");
        },
      }
    );
  };

  const handleUnmerge = (fromId: string, name: string, count: number) => {
    if (unmergePerson.isPending) return;
    if (
      !window.confirm(
        `Undo the merge with "${name}"? All ${count} appearance${count === 1 ? "" : "s"} that came from them will move back out into a restored "${name}".`
      )
    )
      return;
    unmergePerson.mutate(
      { id, data: { merged_from_person_id: fromId } },
      {
        onSuccess: (restored) => {
          invalidate();
          navigate(`/people/${restored.id}`);
        },
        onError: (err: unknown) => {
          const e = err as { data?: { detail?: string; error?: string }; message?: string };
          window.alert(e?.data?.detail || e?.data?.error || e?.message || "Unmerge failed");
        },
      }
    );
  };

  const handleMerge = (e: React.FormEvent) => {
    e.preventDefault();
    if (!mergeSource) return;
    mergePerson.mutate(
      { id, data: { source_person_id: mergeSource.id } },
      {
        onSuccess: () => {
          setMergeOpen(false);
          setMergeSource(null);
          setMergeSearch("");
          invalidate();
        },
        onError: (err: unknown) => {
          const e = err as { data?: { detail?: string; error?: string }; message?: string };
          window.alert(e?.data?.detail || e?.data?.error || e?.message || "Merge failed");
        },
      }
    );
  };

  if (isLoading) {
    return (
      <div className="flex-1 p-8 overflow-y-auto">
        <div className="animate-pulse space-y-4">
          <div className="h-8 w-64 bg-muted rounded" />
          <div className="h-40 bg-muted rounded" />
        </div>
      </div>
    );
  }

  if (!person) {
    return (
      <div className="flex-1 flex flex-col items-center justify-center text-muted-foreground">
        <User className="h-12 w-12 mb-4 opacity-50" />
        <p>Person not found.</p>
        <Link href="/people" className="text-primary text-sm mt-2 hover:underline">
          Back to People
        </Link>
      </div>
    );
  }

  const mergeCandidates = (mergePeoplePage?.items ?? []).filter((p) => p.id !== id);

  const mergedGroups: { person_id: string; display_name: string; count: number }[] = [];
  for (const a of person.appearances ?? []) {
    const mf = a.merged_from as { person_id?: string; display_name?: string } | null | undefined;
    if (!mf?.person_id) continue;
    const existing = mergedGroups.find((g) => g.person_id === mf.person_id);
    if (existing) existing.count += 1;
    else mergedGroups.push({ person_id: mf.person_id, display_name: mf.display_name ?? "Unknown", count: 1 });
  }

  return (
    <div className="flex-1 p-6 overflow-y-auto">
      <Link href="/people" className="inline-flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground mb-4">
        <ArrowLeft className="h-4 w-4" />
        People
      </Link>

      <div className="flex flex-col md:flex-row gap-5 mb-6">
        <div className="flex-shrink-0">
          <input
            ref={photoInputRef}
            type="file"
            accept="image/*"
            className="hidden"
            onChange={(e) => {
              const file = e.target.files?.[0];
              e.target.value = "";
              if (!file) return;
              setPhotoError(null);
              updatePersonPhoto.mutate(
                { id, data: { photo: file } },
                {
                  onSuccess: invalidate,
                  onError: (err: any) => {
                    const detail = err?.detail || err?.error || err?.message;
                    setPhotoError(
                      typeof detail === "string" && detail
                        ? detail
                        : "Photo update failed."
                    );
                  },
                }
              );
            }}
          />
          <button
            type="button"
            className="group relative w-28 h-28 rounded-md bg-muted overflow-hidden block"
            title="Upload a new picture for this person"
            disabled={updatePersonPhoto.isPending}
            onClick={() => photoInputRef.current?.click()}
          >
            {person.thumbnail_url ? (
              <img
                src={`/api/thumbnails/${person.thumbnail_url}`}
                alt={person.display_name}
                className="w-full h-full object-cover"
              />
            ) : (
              <div className="w-full h-full flex items-center justify-center">
                <User className="h-16 w-16 text-muted-foreground/50" />
              </div>
            )}
            <div
              className={`absolute inset-0 flex flex-col items-center justify-center gap-1 bg-black/60 text-white text-xs font-medium transition-opacity ${
                updatePersonPhoto.isPending ? "opacity-100" : "opacity-0 group-hover:opacity-100"
              }`}
            >
              {updatePersonPhoto.isPending ? (
                <Loader2 className="h-5 w-5 animate-spin" />
              ) : (
                <>
                  <Upload className="h-5 w-5" />
                  Change photo
                </>
              )}
            </div>
          </button>
          {person.thumbnail_url && (
            <button
              type="button"
              className="mt-1.5 w-28 text-xs text-muted-foreground hover:text-destructive text-center transition-colors disabled:opacity-50"
              disabled={deletePersonPhoto.isPending}
              onClick={() => {
                setPhotoError(null);
                deletePersonPhoto.mutate(
                  { id },
                  {
                    onSuccess: invalidate,
                    onError: (err: any) => {
                      const detail = err?.detail || err?.error || err?.message;
                      setPhotoError(
                        typeof detail === "string" && detail ? detail : "Could not remove the photo."
                      );
                    },
                  }
                );
              }}
            >
              {deletePersonPhoto.isPending ? "Removing…" : "Remove photo"}
            </button>
          )}
          {photoError && (
            <p className="mt-2 w-40 text-xs text-destructive">{photoError}</p>
          )}
        </div>
        <div className="flex-1 min-w-0">
          <div className="flex items-center gap-3 flex-wrap">
            <h1 className="text-3xl font-bold tracking-tight">{person.display_name}</h1>
            {person.name_source && (
              <Badge variant={person.name_source === "manual" ? "default" : "secondary"} className="text-xs">
                {person.name_source === "manual" ? "manually named" : "auto-identified"}
              </Badge>
            )}
            {person.anchor && (
              <Badge variant="outline" className="text-xs gap-1" title="Confirmed samples: identification prefers this person and never blends new clips into its prints">
                <BadgeCheck className="h-3 w-3 text-primary" /> {person.confirmed_sample_count ?? 0} confirmed
              </Badge>
            )}
            {person.status && person.status !== "active" && (
              <Badge variant="secondary" className="text-xs" title={person.held_reason ?? undefined}>
                {{ held: "held", archived: "archived", rejected: "not a person" }[person.status] ?? person.status}
              </Badge>
            )}
            {person.name_hint && person.name_hint !== person.display_name && (
              <Badge variant="outline" className="text-xs" title={person.name_hint_source === "legacy_transcript_guess"
                ? "Removed name from the old transcript guess — never applied automatically and never used for matching"
                : "Name suggested from transcripts — not applied automatically"}>
                {person.name_hint_source === "legacy_transcript_guess" ? "legacy transcript guess" : "suggested"}: {person.name_hint}
              </Badge>
            )}
            {person.name_hint_source === "legacy_transcript_guess" && person.name_source == null && (
              <Button size="sm" variant="ghost" className="h-7 gap-1.5 text-xs" disabled={restoreName.isPending}
                title="Undo Remove name: give this person their old name back"
                onClick={() => {
                  if (!window.confirm(`Give this person their old name "${person.name_hint}" back?`)) return;
                  restoreName.mutate({ id }, {
                    onSuccess: () => {
                      queryClient.invalidateQueries({ queryKey: getGetPersonQueryKey(id) });
                      queryClient.invalidateQueries({ queryKey: getListPeopleQueryKey() });
                    },
                    onError: (e) => window.alert((e as { data?: { detail?: string } })?.data?.detail ?? "Restore failed"),
                  });
                }}>
                <Undo2 className="h-3.5 w-3.5" /> Restore name
              </Button>
            )}
            <Button size="sm" variant="outline" className="h-7 gap-1.5" onClick={() => setReviewOpen(true)}>
              <BadgeCheck className="h-3.5 w-3.5" /> Review and confirm
            </Button>
          </div>
          <ReviewConfirmDialog personId={id} personName={person.display_name} open={reviewOpen} onOpenChange={setReviewOpen} />
          <div className="flex items-center gap-4 mt-2 text-sm text-muted-foreground">
            <span className="flex items-center gap-1">
              <Film className="h-4 w-4" />
              {person.asset_count} {person.asset_count === 1 ? "asset" : "assets"}
            </span>
            <span className="flex items-center gap-1">
              <Mic className="h-4 w-4" />
              {formatDuration(person.total_speaking_seconds)} speaking
            </span>
            <span>{person.segment_count} segments</span>
          </div>
          {editingBio ? (
            <div className="mt-3 max-w-3xl space-y-2">
              <VoiceTextarea
                wrapperClassName="w-full"
                value={bioDraft}
                onChange={(e) => setBioDraft(e.target.value)}
                rows={4}
                maxLength={2000}
                placeholder="Write a short bio for this person…"
                autoFocus
              />
              <div className="flex gap-2">
                <Button
                  size="sm"
                  disabled={updatePerson.isPending}
                  onClick={() =>
                    updatePerson.mutate(
                      { id, data: { summary: bioDraft } },
                      {
                        onSuccess: () => {
                          setEditingBio(false);
                          invalidate();
                        },
                      }
                    )
                  }
                >
                  {updatePerson.isPending ? "Saving..." : "Save Bio"}
                </Button>
                <Button size="sm" variant="ghost" onClick={() => setEditingBio(false)}>
                  Cancel
                </Button>
              </div>
            </div>
          ) : (
            <div className="mt-3 max-w-3xl flex items-start gap-2 group">
              <p className="text-sm">
                {person.summary || <span className="text-muted-foreground italic">No bio yet.</span>}
              </p>
              <button
                type="button"
                className="shrink-0 mt-0.5 text-muted-foreground/50 hover:text-foreground transition-colors"
                title="Edit bio"
                onClick={() => {
                  setBioDraft(person.summary ?? "");
                  setEditingBio(true);
                }}
              >
                <Pencil className="h-3.5 w-3.5" />
              </button>
            </div>
          )}
          <div className="flex gap-2 mt-4">
            <Dialog open={renameOpen} onOpenChange={setRenameOpen}>
              <DialogTrigger asChild>
                <Button variant="secondary" size="sm" className="gap-2">
                  <Pencil className="h-3.5 w-3.5" />
                  Rename
                </Button>
              </DialogTrigger>
              <DialogContent>
                <DialogHeader>
                  <DialogTitle>Rename Person</DialogTitle>
                </DialogHeader>
                <form onSubmit={handleRename} className="space-y-4 pt-4">
                  <Input
                    value={newName}
                    onChange={(e) => setNewName(e.target.value)}
                    placeholder={person.display_name}
                    autoFocus
                  />
                  <Button type="submit" className="w-full" disabled={!newName.trim() || updatePerson.isPending}>
                    {updatePerson.isPending ? "Saving..." : "Save Name"}
                  </Button>
                </form>
              </DialogContent>
            </Dialog>
            <Dialog
              open={mergeOpen}
              onOpenChange={(open) => {
                setMergeOpen(open);
                if (!open) {
                  setMergeSource(null);
                  setMergeSearch("");
                }
              }}
            >
              <DialogTrigger asChild>
                <Button variant="secondary" size="sm" className="gap-2">
                  <Merge className="h-3.5 w-3.5" />
                  Merge Into This Person
                </Button>
              </DialogTrigger>
              <DialogContent className="max-w-lg">
                <DialogHeader>
                  <DialogTitle>Merge a Duplicate Into {person.display_name}</DialogTitle>
                </DialogHeader>
                <form onSubmit={handleMerge} className="space-y-3 pt-2">
                  <p className="text-sm text-muted-foreground">
                    The selected person's appearances will be moved into {person.display_name}, and the duplicate will be removed.
                  </p>
                  <div className="relative">
                    <Search className="absolute left-2.5 top-1/2 -translate-y-1/2 h-4 w-4 text-muted-foreground pointer-events-none" />
                    <VoiceInput
                      wrapperClassName="w-full"
                      autoFocus
                      placeholder="Search people by name..."
                      value={mergeSearch}
                      onChange={(e) => setMergeSearch(e.target.value)}
                      className="pl-8"
                    />
                  </div>
                  <div className="max-h-[40vh] overflow-y-auto border border-border rounded-md divide-y divide-border bg-background">
                    {mergePeopleLoading ? (
                      <div className="flex items-center justify-center gap-2 py-8 text-sm text-muted-foreground">
                        <Loader2 className="h-4 w-4 animate-spin" /> Loading people...
                      </div>
                    ) : mergeCandidates.length === 0 ? (
                      <div className="py-8 text-center text-sm text-muted-foreground">
                        {mergeSearch.trim() ? `No people match "${mergeSearch.trim()}"` : "No other people in the library"}
                      </div>
                    ) : (
                      mergeCandidates.map((p) => {
                        const selected = mergeSource?.id === p.id;
                        return (
                          <button
                            type="button"
                            key={p.id}
                            onClick={() => setMergeSource(selected ? null : p)}
                            className={`w-full flex items-center gap-3 px-3 py-2 text-left transition-colors ${
                              selected ? "bg-primary/15" : "hover:bg-muted/50"
                            }`}
                          >
                            <div className="h-12 w-12 rounded bg-muted overflow-hidden shrink-0 flex items-center justify-center">
                              {p.thumbnail_url ? (
                                <img
                                  src={`/api/thumbnails/${p.thumbnail_url}`}
                                  alt={p.display_name}
                                  className="w-full h-full object-cover"
                                  loading="lazy"
                                />
                              ) : (
                                <User className="h-5 w-5 text-muted-foreground/50" />
                              )}
                            </div>
                            <div className="flex-1 min-w-0">
                              <div className="text-sm font-medium truncate">{p.display_name}</div>
                              <div className="text-xs text-muted-foreground">
                                {p.asset_count} {p.asset_count === 1 ? "video" : "videos"}
                              </div>
                            </div>
                            {selected && <Check className="h-4 w-4 text-primary shrink-0" />}
                          </button>
                        );
                      })
                    )}
                  </div>
                  {mergeSource && (
                    <div className="flex items-center gap-2 text-sm border border-border rounded-md px-3 py-2 bg-muted/40">
                      <div className="h-8 w-8 rounded bg-muted overflow-hidden shrink-0 flex items-center justify-center">
                        {mergeSource.thumbnail_url ? (
                          <img
                            src={`/api/thumbnails/${mergeSource.thumbnail_url}`}
                            alt={mergeSource.display_name}
                            className="w-full h-full object-cover"
                          />
                        ) : (
                          <User className="h-4 w-4 text-muted-foreground/50" />
                        )}
                      </div>
                      <span className="min-w-0 truncate">
                        <span className="font-medium">{mergeSource.display_name}</span>
                        {" "}will be merged into{" "}
                        <span className="font-medium">{person.display_name}</span> and removed. This can be undone later from this page.
                      </span>
                    </div>
                  )}
                  <Button type="submit" className="w-full" disabled={!mergeSource || mergePerson.isPending}>
                    {mergePerson.isPending
                      ? "Merging..."
                      : mergeSource
                        ? `Merge ${mergeSource.display_name} into ${person.display_name}`
                        : "Merge"}
                  </Button>
                </form>
              </DialogContent>
            </Dialog>
            <Button
              variant="secondary"
              size="sm"
              className="gap-2"
              disabled={reprofilePerson.isPending || reprofileQueued}
              onClick={() =>
                reprofilePerson.mutate(
                  { id },
                  {
                    onSuccess: () => {
                      setReprofileQueued(true);
                      setTimeout(() => {
                        setReprofileQueued(false);
                        invalidate();
                      }, 60_000);
                    },
                  }
                )
              }
            >
              <RefreshCw className={`h-3.5 w-3.5 ${reprofilePerson.isPending ? "animate-spin" : ""}`} />
              {reprofileQueued ? "Profile Queued" : "Regenerate Profile"}
            </Button>
            <Button
              variant="secondary"
              size="sm"
              className="gap-2"
              disabled={reprofilePerson.isPending || reprofileQueued}
              title="Regenerate the profile using a web search (self-hosted SearXNG) for this person's name"
              onClick={() =>
                reprofilePerson.mutate(
                  { id, data: { use_web: true } },
                  {
                    onSuccess: () => {
                      setReprofileQueued(true);
                      setTimeout(() => {
                        setReprofileQueued(false);
                        invalidate();
                      }, 60_000);
                    },
                  }
                )
              }
            >
              <Globe className="h-3.5 w-3.5" />
              {reprofileQueued ? "Profile Queued" : "Regenerate with Web Search"}
            </Button>
            <Button
              variant="secondary"
              size="sm"
              className="gap-2"
              disabled={faceSearchPerson.isPending || faceSearchActive(person.face_search)}
              title="Search the web for this face (Google Lens). The face thumbnail is uploaded to a temporary public host for one hour so Google can fetch it."
              onClick={() => faceSearchPerson.mutate({ id }, { onSuccess: invalidate })}
            >
              {faceSearchActive(person.face_search) ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <ScanSearch className="h-3.5 w-3.5" />
              )}
              {faceSearchActive(person.face_search) ? "Searching Web..." : "Web Face Search"}
            </Button>
          </div>
        </div>
      </div>

      {(person.speech_style || person.key_topics?.length) ? (
        <div className="grid gap-3 md:grid-cols-2 mb-4">
          {person.speech_style && (
            <div className="border border-border bg-card rounded-md p-4">
              <h2 className="text-sm font-semibold flex items-center gap-2 mb-2">
                <MessageSquareQuote className="h-4 w-4 text-primary" />
                Speech Style
              </h2>
              <p className="text-sm text-muted-foreground">{person.speech_style}</p>
            </div>
          )}
          {person.key_topics?.length ? (
            <div className="border border-border bg-card rounded-md p-4">
              <h2 className="text-sm font-semibold mb-2">Key Topics</h2>
              <div className="flex flex-wrap gap-1.5">
                {person.key_topics.map((t) => (
                  <Badge key={t} variant="outline" className="text-xs">
                    {t}
                  </Badge>
                ))}
              </div>
            </div>
          ) : null}
        </div>
      ) : null}

      <div className="flex items-center gap-1 border-b border-border mb-5">
        <button
          type="button"
          className={`px-4 py-2 text-sm font-medium border-b-2 -mb-px transition-colors ${
            mainTab === "voice"
              ? "border-primary text-foreground"
              : "border-transparent text-muted-foreground hover:text-foreground"
          }`}
          onClick={() => { setMainTab("voice"); localStorage.setItem("person-main-tab", "voice"); }}
        >
          Voice
        </button>
        <button
          type="button"
          className={`px-4 py-2 text-sm font-medium border-b-2 -mb-px transition-colors ${
            mainTab === "appearances"
              ? "border-primary text-foreground"
              : "border-transparent text-muted-foreground hover:text-foreground"
          }`}
          onClick={() => { setMainTab("appearances"); localStorage.setItem("person-main-tab", "appearances"); }}
        >
          Appearances
          {(person.appearances?.length ?? 0) > 0 && (
            <span className="ml-1.5 text-xs text-muted-foreground">{person.appearances!.length}</span>
          )}
        </button>
      </div>

      <div className={mainTab === "voice" ? "" : "hidden"}>
        <VoiceSection personId={id} personName={person.display_name} appearances={person.appearances ?? []} voicePreset={person.voice_preset} voiceSettings={person.voice_settings} />
      </div>

      <div className={mainTab === "appearances" ? "" : "hidden"}>
      {person.face_search && (
        <div className="border border-border bg-card rounded-md p-4 mb-4">
          <h2 className="text-sm font-semibold flex items-center gap-2 mb-1">
            <ScanSearch className="h-4 w-4 text-primary" />
            Web Face Search
            {person.face_search.searched_at && (
              <span className="text-xs font-normal text-muted-foreground">
                {new Date(person.face_search.searched_at).toLocaleString()}
              </span>
            )}
            <Button
              size="sm"
              variant="ghost"
              className="ml-auto h-6 px-2 gap-1.5 text-xs text-muted-foreground hover:text-destructive"
              disabled={clearFaceSearch.isPending || faceSearchActive(person.face_search)}
              onClick={() => clearFaceSearch.mutate({ id }, { onSuccess: invalidate })}
            >
              <Trash2 className="h-3 w-3" /> Clear
            </Button>
          </h2>
          {person.face_search.status === "pending" && (
            faceSearchActive(person.face_search) ? (
              <p className="text-sm text-muted-foreground flex items-center gap-2">
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
                Searching the web for this face... this usually takes under a minute.
              </p>
            ) : (
              <p className="text-sm text-muted-foreground flex items-center gap-2">
                <AlertTriangle className="h-3.5 w-3.5" />
                This search appears to be stuck — you can try again.
              </p>
            )
          )}
          {person.face_search.status === "error" && (
            <p className="text-sm text-destructive flex items-center gap-2">
              <AlertTriangle className="h-3.5 w-3.5" />
              {person.face_search.error || "Face search failed"}
            </p>
          )}
          {person.face_search.status === "done" && (
            person.face_search.candidates?.length ? (
              <>
                <p className="text-xs text-muted-foreground mb-3">
                  Possible web matches for this face — review before trusting; visual matches can be wrong. Nothing is renamed automatically.
                </p>
                <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
                  {person.face_search.candidates.map((c, i) => (
                    <a
                      key={i}
                      href={c.link}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="flex items-start gap-3 border border-border rounded-md p-2.5 hover:bg-accent/50 transition-colors"
                    >
                      {c.thumbnail ? (
                        <img
                          src={c.thumbnail}
                          alt=""
                          loading="lazy"
                          referrerPolicy="no-referrer"
                          className="h-14 w-14 rounded object-cover bg-muted shrink-0"
                          onError={(e) => { e.currentTarget.style.display = "none"; }}
                        />
                      ) : (
                        <div className="h-14 w-14 rounded bg-muted flex items-center justify-center shrink-0">
                          <User className="h-5 w-5 text-muted-foreground" />
                        </div>
                      )}
                      <div className="min-w-0">
                        <div className="text-sm font-medium leading-snug line-clamp-2">{c.title}</div>
                        <div className="text-xs text-muted-foreground mt-0.5 flex items-center gap-1 truncate">
                          <ExternalLink className="h-3 w-3 shrink-0" />
                          <span className="truncate">{c.source || new URL(c.link).hostname}</span>
                        </div>
                      </div>
                    </a>
                  ))}
                </div>
              </>
            ) : (
              <p className="text-sm text-muted-foreground">No visual matches found on the web.</p>
            )
          )}
        </div>
      )}
      <div className="flex items-center justify-between mb-4">
        <h2 className="text-lg font-semibold">
          Appearances
          {(person.appearances?.length ?? 0) > 0 && (
            <span className="ml-2 text-sm font-normal text-muted-foreground">{person.appearances!.length}</span>
          )}
        </h2>
        <div className="flex items-center gap-1">
          <Button
            variant={appearView === "card" ? "secondary" : "ghost"}
            size="sm"
            className="h-7 px-2.5 gap-1.5 text-xs"
            onClick={() => setAppearanceView("card")}
            title="Card view"
          >
            <LayoutGrid className="h-3.5 w-3.5" /> Cards
          </Button>
          <Button
            variant={appearView === "list" ? "secondary" : "ghost"}
            size="sm"
            className="h-7 px-2.5 gap-1.5 text-xs"
            onClick={() => setAppearanceView("list")}
            title="List view"
          >
            <List className="h-3.5 w-3.5" /> List
          </Button>
        </div>
      </div>
      {mergedGroups.length > 0 && (
        <div className="border border-border bg-card rounded-md p-3 mb-3">
          <p className="text-sm font-medium mb-1">Merged people</p>
          <p className="text-xs text-muted-foreground mb-3">
            These people were merged into {person.display_name}. Undo a merge to move their appearances back out into a restored person.
          </p>
          <div className="flex flex-wrap gap-2">
            {mergedGroups.map((g) => (
              <Button
                key={g.person_id}
                variant="outline"
                size="sm"
                className="gap-1.5"
                disabled={unmergePerson.isPending}
                onClick={() => handleUnmerge(g.person_id, g.display_name, g.count)}
              >
                <Undo2 className="h-3.5 w-3.5" />
                Unmerge {g.display_name} ({g.count} video{g.count === 1 ? "" : "s"})
              </Button>
            ))}
          </div>
        </div>
      )}
      {person.appearances?.length ? (appearView === "card" ? (
        <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5 2xl:grid-cols-6 gap-2">
          {pagedAppearances.map((a) => {
            const momentsKey = `${a.media_id}-${a.speaker_label ?? ""}-${a.face_cluster_id ?? ""}`;
            const isOpen = !!openMoments[momentsKey];
            return (
              <div
                key={momentsKey}
                className={`border border-border bg-card rounded-md overflow-hidden hover:border-primary transition-colors flex flex-col ${isOpen ? "col-span-2 sm:col-span-3 lg:col-span-4 xl:col-span-5 2xl:col-span-6" : ""}`}
              >
                <Link
                  href={`/library/${a.media_id}${a.first_spoken_at != null ? `?t=${Math.floor(a.first_spoken_at)}` : ""}`}
                  className="block cursor-pointer"
                >
                  <div className="relative aspect-video bg-muted">
                    {a.thumbnail_url ? (
                      <img src={`/api/thumbnails/${a.thumbnail_url}`} alt={a.filename} className="w-full h-full object-cover" />
                    ) : (
                      <div className="w-full h-full flex items-center justify-center">
                        <Film className="h-6 w-6 text-muted-foreground/50" />
                      </div>
                    )}
                    <span className="absolute bottom-1 right-1 text-[10px] px-1 py-0.5 rounded bg-black/70 text-white">
                      {formatDuration(a.duration_seconds)}
                    </span>
                  </div>
                </Link>
                <div className="p-2 flex-1 flex flex-col gap-0.5 min-w-0">
                  <p className="text-xs font-medium truncate" title={a.filename}>{a.filename}</p>
                  <p className="text-[11px] text-muted-foreground">
                    {a.speaker_label ? `${a.speaker_label} · ` : ""}
                    {formatDuration(a.speaking_seconds)} speaking · {a.segment_count ?? 0} segments
                    {a.first_spoken_at != null ? ` · first speaks at ${formatTimecode(a.first_spoken_at)}` : ""}
                  </p>
                  {(a.merged_from as { display_name?: string } | null | undefined)?.display_name && (
                    <Badge variant="secondary" className="w-fit text-[10px] font-normal">
                      merged from {(a.merged_from as { display_name?: string }).display_name}
                    </Badge>
                  )}
                  <ClipFlags a={a} onConfirm={() => handleConfirmClip(a)} busy={confirmClip.isPending} />
                  <div className="mt-auto pt-1.5 flex items-center justify-between gap-2">
                    <button
                      type="button"
                      className="flex items-center gap-1 text-xs text-muted-foreground hover:text-foreground transition-colors"
                      onClick={() => setOpenMoments((m) => ({ ...m, [momentsKey]: !m[momentsKey] }))}
                    >
                      {isOpen ? <ChevronUp className="h-3.5 w-3.5" /> : <ChevronDown className="h-3.5 w-3.5" />}
                      {isOpen ? "Hide moments" : "Moments"}
                    </button>
                    {(person.appearances?.length ?? 0) > 1 && (
                      <Button
                        variant="ghost"
                        size="sm"
                        className="h-6 px-2 gap-1 text-[11px] text-muted-foreground hover:text-foreground"
                        disabled={splitPerson.isPending}
                        onClick={(e) => handleSplit(e, a)}
                        title="Split this appearance into a new person (undo a bad merge)"
                      >
                        <Scissors className="h-3 w-3" /> Split out
                      </Button>
                    )}
                  </div>
                </div>
                {isOpen && <AppearanceMoments personId={id} mediaId={a.media_id} filename={a.filename} />}
              </div>
            );
          })}
        </div>
      ) : (
        <div className="space-y-2">
          {pagedAppearances.map((a) => {
            const momentsKey = `${a.media_id}-${a.speaker_label ?? ""}-${a.face_cluster_id ?? ""}`;
            const isOpen = !!openMoments[momentsKey];
            return (
              <div
                key={momentsKey}
                className="border border-border bg-card rounded-md hover:border-primary transition-colors"
              >
                <div className="p-4 pb-0 flex items-center gap-4">
                  <Link
                    href={`/library/${a.media_id}${a.first_spoken_at != null ? `?t=${Math.floor(a.first_spoken_at)}` : ""}`}
                    className="flex items-center gap-4 flex-1 min-w-0 cursor-pointer"
                  >
                    <div className="w-24 h-14 bg-muted rounded flex-shrink-0 overflow-hidden">
                      {a.thumbnail_url ? (
                        <img src={`/api/thumbnails/${a.thumbnail_url}`} alt={a.filename} className="w-full h-full object-cover" />
                      ) : (
                        <div className="w-full h-full flex items-center justify-center">
                          <Film className="h-5 w-5 text-muted-foreground/50" />
                        </div>
                      )}
                    </div>
                    <div className="flex-1 min-w-0">
                      <p className="text-sm font-medium truncate">{a.filename}</p>
                      <p className="text-xs text-muted-foreground mt-0.5">
                        {a.speaker_label ? `${a.speaker_label} · ` : ""}
                        {formatDuration(a.speaking_seconds)} speaking · {a.segment_count ?? 0} segments
                        {a.first_spoken_at != null ? ` · first speaks at ${formatTimecode(a.first_spoken_at)}` : ""}
                      </p>
                      {(a.merged_from as { display_name?: string } | null | undefined)?.display_name && (
                        <Badge variant="secondary" className="mt-1.5 text-[10px] font-normal">
                          merged from {(a.merged_from as { display_name?: string }).display_name}
                        </Badge>
                      )}
                      <ClipFlags a={a} onConfirm={() => handleConfirmClip(a)} busy={confirmClip.isPending} />
                    </div>
                    <span className="text-xs text-muted-foreground flex-shrink-0">
                      {formatDuration(a.duration_seconds)}
                    </span>
                  </Link>
                  {(person.appearances?.length ?? 0) > 1 && (
                    <Button
                      variant="ghost"
                      size="sm"
                      className="gap-1.5 flex-shrink-0 text-muted-foreground hover:text-foreground"
                      disabled={splitPerson.isPending}
                      onClick={(e) => handleSplit(e, a)}
                      title="Split this appearance into a new person (undo a bad merge)"
                    >
                      <Scissors className="h-3.5 w-3.5" />
                      Split out
                    </Button>
                  )}
                </div>
                <button
                  type="button"
                  className="w-full flex items-center gap-1.5 px-4 py-2.5 text-xs text-muted-foreground hover:text-foreground transition-colors"
                  onClick={() =>
                    setOpenMoments((m) => ({ ...m, [momentsKey]: !m[momentsKey] }))
                  }
                >
                  {isOpen ? <ChevronUp className="h-3.5 w-3.5" /> : <ChevronDown className="h-3.5 w-3.5" />}
                  {isOpen ? "Hide moments" : "Show every moment in this asset"}
                </button>
                {isOpen && <AppearanceMoments personId={id} mediaId={a.media_id} filename={a.filename} />}
              </div>
            );
          })}
        </div>
      )) : (
        <p className="text-sm text-muted-foreground">No appearances recorded.</p>
      )}
      {totalAppearPages > 1 && (
        <div className="flex items-center justify-center gap-3 mt-4">
          <Button
            variant="outline"
            size="sm"
            className="h-7 px-2.5 gap-1 text-xs"
            disabled={safeAppearPage === 0}
            onClick={() => setAppearPage(safeAppearPage - 1)}
          >
            <ChevronLeft className="h-3.5 w-3.5" /> Prev
          </Button>
          <span className="text-xs text-muted-foreground">
            Page {safeAppearPage + 1} of {totalAppearPages} · {person.appearances?.length ?? 0} appearances
          </span>
          <Button
            variant="outline"
            size="sm"
            className="h-7 px-2.5 gap-1 text-xs"
            disabled={safeAppearPage >= totalAppearPages - 1}
            onClick={() => setAppearPage(safeAppearPage + 1)}
          >
            Next <ChevronRight className="h-3.5 w-3.5" />
          </Button>
        </div>
      )}
      </div>
    </div>
  );
}

function ClipFlags({ a, onConfirm, busy }: { a: PersonAppearance; onConfirm: () => void; busy: boolean }) {
  return (
    <div className="flex flex-wrap items-center gap-1 mt-1">
      {a.off_camera && (
        <Badge variant="outline" className="w-fit text-[10px] font-normal gap-1" title="Voice heard, but no on-screen face was speaking it (narration or voiceover)">
          <MicOff className="h-3 w-3" /> off camera
        </Badge>
      )}
      {a.confirmed ? (
        <Badge variant="outline" className="w-fit text-[10px] font-normal gap-1 border-primary/40 text-primary">
          <BadgeCheck className="h-3 w-3" /> confirmed
        </Badge>
      ) : (
        <button
          type="button"
          className="text-[10px] text-muted-foreground hover:text-primary flex items-center gap-1"
          disabled={busy}
          onClick={(e) => { e.preventDefault(); e.stopPropagation(); onConfirm(); }}
          title="Confirm this clip really is this person"
        >
          <BadgeCheck className="h-3 w-3" /> Confirm
        </button>
      )}
    </div>
  );
}
