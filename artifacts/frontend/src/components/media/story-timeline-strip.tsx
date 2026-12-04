import { useMemo } from "react";
import {
  BEAT_KIND_LABEL,
  BEAT_SEGMENT_CLASS,
  extractFirstTimecode,
  formatTc,
  formatTcRange,
  normalizeBeatKind,
  type BeatKind,
} from "./platform-icons";

export interface TimelineBeatItem {
  index: number;
  time: number;
  title: string;
  beat: string;
}

export interface TimelineClipItem {
  key: string;
  title: string;
  start: number;
  end: number;
}

export interface TimelineNoteItem {
  index: number;
  time: number | null;
  category: string;
  text: string;
}

export function StoryTimelineStrip({
  duration,
  beats = [],
  clips = [],
  notes = [],
  onSelectBeat,
  onSelectClip,
  onSelectNote,
}: {
  duration: number;
  beats?: TimelineBeatItem[];
  clips?: TimelineClipItem[];
  notes?: TimelineNoteItem[];
  onSelectBeat?: (beat: TimelineBeatItem) => void;
  onSelectClip?: (clip: TimelineClipItem) => void;
  onSelectNote?: (note: TimelineNoteItem, resolvedTime: number) => void;
}) {
  const totalDuration = useMemo(() => {
    let maxT = duration || 0;
    for (const b of beats) maxT = Math.max(maxT, b.time);
    for (const c of clips) maxT = Math.max(maxT, c.end, c.start);
    for (const n of notes) {
      const t = n.time ?? extractFirstTimecode(n.text);
      if (t != null) maxT = Math.max(maxT, t);
    }
    return Math.max(1, maxT);
  }, [duration, beats, clips, notes]);

  const sortedBeats = useMemo(
    () => [...beats].sort((a, b) => a.time - b.time),
    [beats],
  );

  const beatSegments = useMemo(() => {
    return sortedBeats.map((beat, idx) => {
      const start = Math.max(0, Math.min(totalDuration, beat.time));
      const nextStart =
        idx < sortedBeats.length - 1
          ? Math.max(start, Math.min(totalDuration, sortedBeats[idx + 1].time))
          : totalDuration;
      const leftPct = (start / totalDuration) * 100;
      const widthPct = Math.max(0.8, ((nextStart - start) / totalDuration) * 100);
      return {
        beat,
        kind: normalizeBeatKind(beat.beat),
        start,
        end: nextStart,
        leftPct,
        widthPct,
      };
    });
  }, [sortedBeats, totalDuration]);

  const resolvedNotes = useMemo(() => {
    return notes
      .map((n) => {
        const t = n.time ?? extractFirstTimecode(n.text);
        return t != null ? { note: n, time: Math.max(0, Math.min(totalDuration, t)) } : null;
      })
      .filter((x): x is { note: TimelineNoteItem; time: number } => x !== null);
  }, [notes, totalDuration]);

  const ticks = [0, 0.25, 0.5, 0.75, 1];
  const legendKinds: BeatKind[] = ["setup", "development", "climax", "resolution"];

  return (
    <div className="rounded-lg border border-border bg-card px-4 py-3 space-y-2.5 shadow-xs dark:shadow-none">
      {/* Suggested clips track (thin bars above the beat track, using foreground color) */}
      <div className="space-y-1.5">
        <div className="relative h-3 w-full" aria-label="Suggested clips on timeline">
          {clips.map((clip) => {
            const start = Math.max(0, Math.min(totalDuration, clip.start));
            const end = Math.max(start, Math.min(totalDuration, clip.end));
            const leftPct = (start / totalDuration) * 100;
            const widthPct = Math.max(1.2, ((end - start) / totalDuration) * 100);
            return (
              <button
                key={clip.key}
                type="button"
                onClick={() => onSelectClip?.(clip)}
                title={`${clip.title} (${formatTcRange(clip.start, clip.end)})`}
                aria-label={`Jump to clip ${clip.title} at ${formatTcRange(clip.start, clip.end)}`}
                style={{ left: `${leftPct}%`, width: `${widthPct}%` }}
                className="absolute top-0.5 h-2 rounded-full bg-foreground/80 hover:bg-primary transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              />
            );
          })}
        </div>

        {/* Story arc beat segments + editorial note dots */}
        <div className="relative h-4 w-full rounded-full bg-muted overflow-visible" aria-label="Story arc beats timeline">
          <div className="absolute inset-0 rounded-full overflow-hidden">
            {beatSegments.length > 0 ? (
              beatSegments.map((seg, i) => (
                <button
                  key={`${seg.beat.index}-${i}`}
                  type="button"
                  onClick={() => onSelectBeat?.(seg.beat)}
                  title={`${seg.beat.title} (${BEAT_KIND_LABEL[seg.kind]} · ${formatTcRange(seg.start, seg.end)})`}
                  aria-label={`Jump to ${BEAT_KIND_LABEL[seg.kind]} beat ${seg.beat.title} at ${formatTc(seg.start)}`}
                  style={{ left: `${seg.leftPct}%`, width: `${seg.widthPct}%` }}
                  className={`absolute inset-y-0 ${BEAT_SEGMENT_CLASS[seg.kind]} hover:brightness-110 transition-all border-r border-background/60 last:border-r-0 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring`}
                />
              ))
            ) : (
              <div className="h-full w-full bg-muted" />
            )}
          </div>

          {/* Editorial note yellow dots */}
          {resolvedNotes.map(({ note, time }) => {
            const leftPct = (time / totalDuration) * 100;
            return (
              <button
                key={`note-${note.index}`}
                type="button"
                onClick={() => onSelectNote?.(note, time)}
                title={`Editorial note (${note.category} · ${formatTc(time)}): ${note.text}`}
                aria-label={`Jump to editorial note at ${formatTc(time)}`}
                style={{ left: `${leftPct}%` }}
                className="absolute top-1/2 -translate-x-1/2 -translate-y-1/2 h-3 w-3 rounded-full bg-note-dot ring-2 ring-card hover:scale-125 transition-transform focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              />
            );
          })}
        </div>

        {/* Time labels at 0, 25%, 50%, 75%, end */}
        <div className="flex items-center justify-between text-[11px] font-mono text-muted-foreground select-none pt-0.5">
          {ticks.map((pct, i) => (
            <span key={i}>{formatTc(totalDuration * pct)}</span>
          ))}
        </div>
      </div>

      {/* Small legend */}
      <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5 text-[11px] text-muted-foreground pt-0.5">
        {legendKinds.map((kind) => (
          <span key={kind} className="inline-flex items-center gap-1.5">
            <span className={`h-2.5 w-2.5 rounded-xs ${BEAT_SEGMENT_CLASS[kind]}`} />
            <span>{BEAT_KIND_LABEL[kind]}</span>
          </span>
        ))}
        <span className="inline-flex items-center gap-1.5">
          <span className="h-1.5 w-4 rounded-full bg-foreground/80" />
          <span>Clips</span>
        </span>
        <span className="inline-flex items-center gap-1.5">
          <span className="h-2.5 w-2.5 rounded-full bg-note-dot ring-1 ring-border" />
          <span>Notes</span>
        </span>
      </div>
    </div>
  );
}
