import { useMemo, useRef, useState } from "react";
import type { Scene, TranscriptSegment } from "@workspace/api-client-react";
import { useGetAssetPeople } from "@workspace/api-client-react";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
import { Checkbox } from "@/components/ui/checkbox";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { AddToCollectionMenu } from "@/components/editorial/add-to-collection";
import { Scissors, Download, AlertTriangle, X } from "lucide-react";
import { formatDurationCompact, formatTimecode } from "./asset-ux-helpers";

const SIZE_KEY = "obtv_scenes_thumb_size_v1";
type ThumbSize = "S" | "M" | "L";

function loadThumbSize(): ThumbSize {
  try {
    const v = localStorage.getItem(SIZE_KEY);
    if (v === "S" || v === "M" || v === "L") return v;
  } catch {
    // ignore
  }
  return "M";
}

function SceneHoverPreview({
  mediaId,
  start,
  end,
}: {
  mediaId: string;
  start: number;
  end: number;
}) {
  const ref = useRef<HTMLVideoElement | null>(null);
  const clipEnd = Math.min(end, start + 5);
  return (
    <video
      ref={ref}
      src={`/api/media/${mediaId}/stream#t=${start},${clipEnd}`}
      muted
      autoPlay
      loop
      playsInline
      className="absolute inset-0 w-full h-full object-cover bg-black"
    />
  );
}

export function AssetScenesTab({
  mediaId,
  filename,
  duration,
  scenes,
  transcript,
  qcFlags,
  onSeek,
  onCreateClip,
}: {
  mediaId: string;
  filename: string;
  duration: number;
  scenes: Scene[] | undefined;
  transcript: TranscriptSegment[] | undefined;
  qcFlags: Record<string, any> | null | undefined;
  onSeek: (time: number) => void;
  onCreateClip: (range: { start: number; end: number; label: string }) => void;
}) {
  const { data: people } = useGetAssetPeople(mediaId);
  const [size, setSize] = useState<ThumbSize>(loadThumbSize);
  const [personFilter, setPersonFilter] = useState<string>("all");
  const [textFilter, setTextFilter] = useState<string>("");
  const [langOverlayOnly, setLangOverlayOnly] = useState<boolean>(false);
  const [qcOnly, setQcOnly] = useState<boolean>(false);
  const [hoveredId, setHoveredId] = useState<string | null>(null);
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const lastClickedIdx = useRef<number | null>(null);

  const changeSize = (next: ThumbSize) => {
    setSize(next);
    try {
      localStorage.setItem(SIZE_KEY, next);
    } catch {
      // ignore
    }
  };

  // Precompute QC time ranges & similar scene IDs so we can flag scenes accurately.
  const qcSceneMatcher = useMemo(() => {
    const similarIds = new Set<string>();
    for (const p of (qcFlags?.similar_shots ?? []) as { a_scene_id?: string; b_scene_id?: string }[]) {
      if (p.a_scene_id) similarIds.add(p.a_scene_id);
      if (p.b_scene_id) similarIds.add(p.b_scene_id);
    }
    const ranges: Array<{ s: number; e: number }> = [];
    for (const f of (qcFlags?.flash_frames ?? []) as { start: number; end: number }[]) ranges.push({ s: f.start, e: f.end });
    for (const sh of (qcFlags?.short_shots ?? []) as { start: number; end: number }[]) ranges.push({ s: sh.start, e: sh.end });
    for (const b of (qcFlags?.black_segments ?? []) as { start: number; end: number }[]) ranges.push({ s: b.start, e: b.end });
    const typoTimes = ((qcFlags?.typos ?? []) as { time: number }[]).map((t) => t.time);
    return (scene: Scene): boolean => {
      if (similarIds.has(scene.id)) return true;
      if (ranges.some((r) => r.s <= scene.end_time && r.e >= scene.start_time)) return true;
      if (typoTimes.some((t) => t >= scene.start_time && t <= scene.end_time)) return true;
      return false;
    };
  }, [qcFlags]);

  // Enrich scenes with speaker name, people present, and transcript/caption text.
  const enriched = useMemo(() => {
    return (scenes ?? []).map((sc) => {
      const speakers = new Set<string>();
      const personIds = new Set<string>();
      for (const p of people ?? []) {
        const onCam = (p.on_camera ?? []).some((r) => r.start_time <= sc.end_time && r.end_time >= sc.start_time);
        const spk = (p.speaking ?? []).some((r) => r.start_time <= sc.end_time && r.end_time >= sc.start_time);
        if (onCam || spk) {
          speakers.add(p.display_name);
          personIds.add(p.person_id);
        }
      }
      const segs = (transcript ?? []).filter((t) => t.start_time <= sc.end_time && t.end_time >= sc.start_time);
      const emotions = Array.from(new Set(segs.map((t) => t.emotion).filter((e): e is string => Boolean(e && e !== "neutral"))));
      const captionText = ((sc as any).caption || (sc as any).description || (sc as any).ocr_text || "").toString();
      const hasNonAsciiOverlay = /[^\x00-\x7F]/.test(captionText) || /\b(spanish|french|arabic|chinese|korean|subtitle|caption|lower[- ]third)\b/i.test(captionText);
      return {
        scene: sc,
        speakers: Array.from(speakers),
        personIds,
        emotions,
        captionText,
        hasNonAsciiOverlay,
        hasQc: qcSceneMatcher(sc),
      };
    });
  }, [scenes, people, transcript, qcSceneMatcher]);

  const filtered = useMemo(() => {
    const q = textFilter.trim().toLowerCase();
    return enriched.filter((item) => {
      if (personFilter !== "all" && !item.personIds.has(personFilter)) return false;
      if (q && !item.captionText.toLowerCase().includes(q)) return false;
      if (langOverlayOnly && !item.hasNonAsciiOverlay) return false;
      if (qcOnly && !item.hasQc) return false;
      return true;
    });
  }, [enriched, personFilter, textFilter, langOverlayOnly, qcOnly]);

  const selectedSet = useMemo(() => new Set(selectedIds), [selectedIds]);
  const selectedScenes = useMemo(
    () => (scenes ?? []).filter((s) => selectedSet.has(s.id)).sort((a, b) => a.start_time - b.start_time),
    [scenes, selectedSet],
  );

  const toggleSelect = (sceneId: string, idx: number, shiftKey: boolean) => {
    if (shiftKey && lastClickedIdx.current != null) {
      const lo = Math.min(lastClickedIdx.current, idx);
      const hi = Math.max(lastClickedIdx.current, idx);
      const rangeIds = filtered.slice(lo, hi + 1).map((x) => x.scene.id);
      setSelectedIds((prev) => Array.from(new Set([...prev, ...rangeIds])));
    } else {
      setSelectedIds((prev) => (prev.includes(sceneId) ? prev.filter((x) => x !== sceneId) : [...prev, sceneId]));
    }
    lastClickedIdx.current = idx;
  };

  const exportSelected = () => {
    if (!selectedScenes.length) return;
    const payload = {
      media_id: mediaId,
      filename,
      exported_at: new Date().toISOString(),
      scenes: selectedScenes.map((s) => ({
        id: s.id,
        start_time: s.start_time,
        end_time: s.end_time,
        duration: Number((s.end_time - s.start_time).toFixed(2)),
      })),
    };
    const blob = new Blob([JSON.stringify(payload, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${filename.replace(/\.[^.]+$/, "")}_scenes.json`;
    a.click();
    URL.revokeObjectURL(url);
  };

  const gridClass =
    size === "S"
      ? "grid-cols-3 md:grid-cols-5 lg:grid-cols-7 xl:grid-cols-8 gap-2.5"
      : size === "L"
        ? "grid-cols-1 md:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-4"
        : "grid-cols-2 md:grid-cols-4 lg:grid-cols-5 xl:grid-cols-6 gap-3.5";

  const activeFilters = personFilter !== "all" || textFilter.trim() !== "" || langOverlayOnly || qcOnly;

  return (
    <div className="space-y-4">
      {/* Summary & controls bar */}
      <div className="flex flex-wrap items-center justify-between gap-3 pb-3 border-b border-border">
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-sm font-medium">
            {filtered.length}{activeFilters ? ` of ${scenes?.length ?? 0}` : ""} scenes · {formatDurationCompact(duration)}
          </span>
          {(people?.length ?? 0) > 0 && (
            <Select value={personFilter} onValueChange={setPersonFilter}>
              <SelectTrigger className="h-8 w-44 text-xs" aria-label="Filter scenes by person">
                <SelectValue placeholder="All people" />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="all">All people</SelectItem>
                {people!.map((p) => (
                  <SelectItem key={p.person_id} value={p.person_id}>{p.display_name}</SelectItem>
                ))}
              </SelectContent>
            </Select>
          )}
          <Input
            value={textFilter}
            onChange={(e) => setTextFilter(e.target.value)}
            placeholder="Filter on-screen text…"
            className="h-8 w-44 text-xs"
            aria-label="Filter by on-screen text"
          />
          <Button
            type="button"
            size="sm"
            variant={langOverlayOnly ? "default" : "outline"}
            className="h-8 text-xs"
            onClick={() => setLangOverlayOnly((v) => !v)}
          >
            Language overlay
          </Button>
          <Button
            type="button"
            size="sm"
            variant={qcOnly ? "default" : "outline"}
            className="h-8 text-xs gap-1"
            onClick={() => setQcOnly((v) => !v)}
          >
            <AlertTriangle className="h-3.5 w-3.5" />
            Has QC flag
          </Button>
          {activeFilters && (
            <Button
              type="button"
              size="sm"
              variant="ghost"
              className="h-8 text-xs text-muted-foreground"
              onClick={() => {
                setPersonFilter("all");
                setTextFilter("");
                setLangOverlayOnly(false);
                setQcOnly(false);
              }}
            >
              Reset
            </Button>
          )}
        </div>

        {/* Thumbnail size S / M / L */}
        <div className="flex items-center gap-1 rounded-md border border-border p-0.5">
          {(["S", "M", "L"] as const).map((sz) => (
            <Button
              key={sz}
              type="button"
              size="sm"
              variant={size === sz ? "secondary" : "ghost"}
              className="h-6 px-2 text-xs font-mono"
              onClick={() => changeSize(sz)}
              title={`Thumbnail size ${sz}`}
            >
              {sz}
            </Button>
          ))}
        </div>
      </div>

      {/* Multi-select toolbar */}
      {selectedScenes.length > 0 && (
        <div className="sticky top-0 z-20 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-primary/40 bg-card/95 backdrop-blur px-3 py-2 shadow-sm">
          <div className="flex items-center gap-2 text-xs font-medium">
            <span>{selectedScenes.length} scene{selectedScenes.length === 1 ? "" : "s"} selected</span>
            <span className="text-muted-foreground font-mono">
              ({formatTimecode(selectedScenes[0].start_time)}–{formatTimecode(selectedScenes[selectedScenes.length - 1].end_time)})
            </span>
          </div>
          <div className="flex items-center gap-2">
            <Button
              type="button"
              size="sm"
              variant="outline"
              className="h-8 text-xs gap-1.5"
              onClick={() => {
                const start = selectedScenes[0].start_time;
                const end = selectedScenes[selectedScenes.length - 1].end_time;
                onCreateClip({ start, end, label: `Scenes ${formatTimecode(start)}–${formatTimecode(end)}` });
              }}
            >
              <Scissors className="h-3.5 w-3.5" />
              Create clip
            </Button>
            <AddToCollectionMenu
              label="Add to collection"
              getEntries={() =>
                selectedScenes.map((s) => ({
                  media_id: mediaId,
                  start: s.start_time,
                  end: s.end_time,
                  note: `Scene ${formatTimecode(s.start_time)}–${formatTimecode(s.end_time)}`,
                }))
              }
            />
            <Button type="button" size="sm" variant="outline" className="h-8 text-xs gap-1.5" onClick={exportSelected}>
              <Download className="h-3.5 w-3.5" />
              Export
            </Button>
            <Button type="button" size="icon" variant="ghost" className="h-7 w-7" onClick={() => setSelectedIds([])} aria-label="Clear scene selection">
              <X className="h-3.5 w-3.5" />
            </Button>
          </div>
        </div>
      )}

      {/* Scene grid */}
      <div className={`grid ${gridClass}`}>
        {filtered.map((item, idx) => {
          const { scene, speakers, emotions, hasQc } = item;
          const isSelected = selectedSet.has(scene.id);
          const isHovered = hoveredId === scene.id;
          const dur = Math.max(0, scene.end_time - scene.start_time);

          return (
            <div
              key={scene.id}
              onMouseEnter={() => setHoveredId(scene.id)}
              onMouseLeave={() => setHoveredId((prev) => (prev === scene.id ? null : prev))}
              onClick={(e) => {
                if (e.shiftKey || selectedIds.length > 0) {
                  e.preventDefault();
                  toggleSelect(scene.id, idx, e.shiftKey);
                } else {
                  onSeek(scene.start_time);
                }
              }}
              className={`group cursor-pointer rounded-md border overflow-hidden transition-all ${
                isSelected ? "border-primary ring-2 ring-primary/30" : "border-border hover:border-primary/50"
              }`}
            >
              <div className="aspect-video bg-muted relative overflow-hidden">
                {scene.thumbnail_url && (
                  <img
                    src={`/api/thumbnails/${scene.thumbnail_url}`}
                    alt=""
                    loading="lazy"
                    className="w-full h-full object-cover"
                  />
                )}
                {isHovered && <SceneHoverPreview mediaId={mediaId} start={scene.start_time} end={scene.end_time} />}

                {/* Selection checkbox on hover or when selected */}
                <div
                  className={`absolute top-1.5 left-1.5 z-10 transition-opacity ${
                    isSelected || isHovered ? "opacity-100" : "opacity-0"
                  }`}
                  onClick={(e) => {
                    e.stopPropagation();
                    toggleSelect(scene.id, idx, e.shiftKey);
                  }}
                >
                  <div className="rounded bg-black/70 p-0.5 flex items-center justify-center">
                    <Checkbox checked={isSelected} aria-label={`Select scene at ${formatTimecode(scene.start_time)}`} />
                  </div>
                </div>

                {hasQc && (
                  <span className="absolute top-1.5 right-1.5 z-10 rounded bg-amber-500/90 text-black p-0.5" title="Has QC flag">
                    <AlertTriangle className="h-3 w-3" />
                  </span>
                )}

                <div className="absolute bottom-1 left-1 right-1 z-10 flex items-center justify-between gap-1 pointer-events-none">
                  <span className="bg-black/80 px-1 py-0.5 rounded text-[10px] font-mono text-white">
                    {formatTimecode(scene.start_time)}
                  </span>
                  <span className="bg-black/80 px-1 py-0.5 rounded text-[10px] font-mono text-white/90">
                    {dur.toFixed(1)}s
                  </span>
                </div>
              </div>

              {(isHovered || size === "L" || speakers.length > 0 || emotions.length > 0) && (
                <div className="px-2 py-1.5 bg-card space-y-1">
                  {speakers.length > 0 && (
                    <p className="text-[11px] font-medium truncate" title={speakers.join(", ")}>
                      {speakers.join(", ")}
                    </p>
                  )}
                  {emotions.length > 0 && (
                    <div className="flex flex-wrap gap-1">
                      {emotions.slice(0, 2).map((em) => (
                        <Badge key={em} variant="secondary" className="text-[9px] px-1 py-0">{em}</Badge>
                      ))}
                    </div>
                  )}
                </div>
              )}
            </div>
          );
        })}
      </div>

      {filtered.length === 0 && (
        <p className="text-sm text-muted-foreground text-center py-8">No scenes match the current filters.</p>
      )}
    </div>
  );
}
