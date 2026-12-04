import { useEffect, useRef } from "react";
import { ArchiveVideo } from "@/components/archive-video";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Loader2, Play } from "lucide-react";

export function formatTimecode(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds || 0));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const rem = s % 60;
  if (h > 0) return `${h}:${String(m).padStart(2, "0")}:${String(rem).padStart(2, "0")}`;
  return `${m}:${String(rem).padStart(2, "0")}`;
}

export function formatDurationCompact(seconds?: number | null): string {
  if (!seconds || seconds <= 0) return "0:00";
  const s = Math.round(seconds);
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const rem = s % 60;
  if (h > 0) return `${h}h ${m}m ${rem}s`;
  if (m > 0) return `${m}m ${rem}s`;
  return `${rem}s`;
}

/** Standard status colors: success=green, running=blue, failed=red, warning=amber. */
export function statusBadgeClass(status: string): string {
  const s = (status || "").toLowerCase();
  if (s === "success" || s === "ready" || s === "completed" || s === "pass" || s === "fixed") {
    return "bg-emerald-500/15 text-emerald-600 dark:text-emerald-400 border-emerald-500/30";
  }
  if (s === "running" || s === "pending" || s === "queued" || s === "processing") {
    return "bg-blue-500/15 text-blue-600 dark:text-blue-400 border-blue-500/30";
  }
  if (s === "error" || s === "failed" || s === "missing") {
    return "bg-red-500/15 text-red-600 dark:text-red-400 border-red-500/30";
  }
  if (s === "warning" || s === "needs_review" || s === "cancelled" || s === "degraded") {
    return "bg-amber-500/15 text-amber-600 dark:text-amber-400 border-amber-500/30";
  }
  return "bg-muted text-muted-foreground border-border";
}

export function StatusPill({ status, label }: { status: string; label?: string }) {
  const s = (status || "").toLowerCase();
  const isRunning = s === "running" || s === "processing" || s === "pending" || s === "queued";
  return (
    <Badge variant="outline" className={`gap-1 text-[11px] font-medium ${statusBadgeClass(s)}`}>
      {isRunning && <Loader2 className="h-3 w-3 animate-spin" />}
      {label ?? status}
    </Badge>
  );
}

/** Shared inline preview player for two-column context panels (Search, QC, Jobs). */
export function AssetContextPlayer({
  mediaId,
  time,
  endTime,
  title,
  subtitle,
  emptyLabel = "Select an item on the left to preview it here.",
}: {
  mediaId: string;
  time: number | null;
  endTime?: number | null;
  title?: string | null;
  subtitle?: string | null;
  emptyLabel?: string;
}) {
  const videoRef = useRef<HTMLVideoElement | null>(null);

  useEffect(() => {
    const v = videoRef.current;
    if (!v || time == null) return;
    const seek = () => {
      try {
        v.currentTime = Math.max(0, time);
        v.play().catch(() => {});
      } catch {
        // ignore seek errors before metadata
      }
    };
    if (v.readyState >= 1) {
      seek();
      return;
    }
    v.addEventListener("loadedmetadata", seek, { once: true });
    return () => v.removeEventListener("loadedmetadata", seek);
  }, [time, mediaId]);

  if (time == null) {
    return (
      <div className="rounded-lg border border-dashed border-border bg-muted/20 p-6 flex flex-col items-center justify-center text-center gap-2 min-h-[240px]">
        <Play className="h-8 w-8 text-muted-foreground/50" />
        <p className="text-xs text-muted-foreground max-w-[240px]">{emptyLabel}</p>
      </div>
    );
  }

  return (
    <div className="rounded-lg border border-border bg-card overflow-hidden">
      <div className="bg-black aspect-video w-full">
        <ArchiveVideo
          ref={videoRef}
          src={`/api/media/${mediaId}/stream`}
          controls
          playsInline
          className="w-full h-full object-contain bg-black"
        />
      </div>
      <div className="p-3 space-y-1 border-t border-border">
        <div className="flex items-center justify-between gap-2">
          <span className="text-xs font-semibold truncate">{title || "Preview"}</span>
          <span className="text-[11px] font-mono text-primary shrink-0">
            {formatTimecode(time)}
            {endTime != null && endTime > time ? `–${formatTimecode(endTime)}` : ""}
          </span>
        </div>
        {subtitle && <p className="text-xs text-muted-foreground leading-relaxed">{subtitle}</p>}
      </div>
    </div>
  );
}

/** Reusable confirmation dialog for destructive or rerun actions. */
export function ConfirmActionDialog({
  open,
  onOpenChange,
  title,
  description,
  confirmLabel = "Confirm",
  destructive = false,
  pending = false,
  onConfirm,
}: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
  title: string;
  description: React.ReactNode;
  confirmLabel?: string;
  destructive?: boolean;
  pending?: boolean;
  onConfirm: () => void;
}) {
  return (
    <AlertDialog open={open} onOpenChange={onOpenChange}>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle>{title}</AlertDialogTitle>
          <AlertDialogDescription asChild>
            <div className="text-sm text-muted-foreground">{description}</div>
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel disabled={pending}>Cancel</AlertDialogCancel>
          <AlertDialogAction
            disabled={pending}
            className={destructive ? "bg-destructive text-destructive-foreground hover:bg-destructive/90" : ""}
            onClick={(e) => {
              e.preventDefault();
              onConfirm();
            }}
          >
            {pending && <Loader2 className="h-3.5 w-3.5 mr-1.5 animate-spin" />}
            {confirmLabel}
          </AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}

export const PIPELINE_STAGE_ORDER = [
  "ingest",
  "proxy",
  "audio_extract",
  "qc",
  "scene_detect",
  "transcribe",
  "sprite",
  "visual_embed",
  "florence_caption",
  "face_detect",
  "diarize",
  "index",
  "analyze",
  "identify",
  "creative",
  "sentiment",
  "active_speaker",
  "qc_editorial",
  "social",
] as const;

export const PIPELINE_STAGE_LABELS: Record<string, string> = {
  ingest: "Ingest",
  proxy: "Proxy",
  audio_extract: "Extract audio",
  qc: "Technical QC",
  scene_detect: "Scene detection",
  transcribe: "Transcribe",
  sprite: "Sprite sheet",
  visual_embed: "Visual embeddings",
  florence_caption: "Scene captions (Florence-2)",
  face_detect: "Face detection",
  diarize: "Speaker diarization",
  index: "Search index",
  analyze: "Analyze & synopsis",
  identify: "Identify people",
  creative: "Creative pass",
  sentiment: "Sentiment / emotions",
  active_speaker: "Active speaker",
  qc_editorial: "Editorial QC",
  social: "Social plan",
};

/** Stages that automatically or logically depend on a given stage being re-run. */
export const PIPELINE_STAGE_DOWNSTREAM: Record<string, string[]> = {
  ingest: ["proxy", "audio_extract", "qc", "scene_detect", "transcribe", "index", "analyze"],
  proxy: ["sprite", "scene_detect"],
  audio_extract: ["transcribe", "diarize", "qc"],
  scene_detect: ["visual_embed", "florence_caption", "face_detect", "qc_editorial"],
  transcribe: ["index", "analyze", "sentiment", "creative", "social"],
  diarize: ["identify", "active_speaker"],
  face_detect: ["identify", "active_speaker"],
  visual_embed: ["qc_editorial"],
};

export const PIPELINE_STAGE_DEPTH: Record<string, number> = {
  ingest: 0,
  proxy: 1,
  audio_extract: 1,
  qc: 2,
  scene_detect: 1,
  transcribe: 2,
  sprite: 2,
  visual_embed: 2,
  florence_caption: 2,
  face_detect: 2,
  diarize: 2,
  index: 3,
  analyze: 3,
  identify: 3,
  creative: 3,
  sentiment: 3,
  active_speaker: 3,
  qc_editorial: 3,
  social: 3,
};
