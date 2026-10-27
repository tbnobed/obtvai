import { CloudOff, FileX2 } from "lucide-react";
import { isSourceProblem, sourceStatusLabel, type SourceAvailabilityInfo, type SourcesUnavailable } from "@/lib/source-availability";

/** Renders only for known missing/unreachable sources. */
export function SourceAvailabilityBadge({ info, compact = false, className = "" }: {
  info?: Pick<SourceAvailabilityInfo, "status" | "reason" | "media_id"> | null; compact?: boolean; className?: string;
}) {
  if (!info || !isSourceProblem(info.status)) return null;
  const missing = info.status === "missing";
  const Icon = missing ? FileX2 : CloudOff;
  return (
    <span
      data-testid={`badge-source-${info.status}-${info.media_id}`}
      title={info.reason || sourceStatusLabel(info.status)}
      className={`inline-flex items-center gap-1 rounded-full border px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide ${missing
        ? "border-red-600/40 bg-red-50 text-red-700 dark:border-red-400/40 dark:bg-red-950/70 dark:text-red-300"
        : "border-amber-600/40 bg-amber-50 text-amber-800 dark:border-amber-400/40 dark:bg-amber-950/70 dark:text-amber-300"} ${className}`}
    >
      <Icon className="h-3 w-3" />{compact ? (missing ? "Missing" : "Offline") : sourceStatusLabel(info.status)}
    </span>
  );
}

export function SourcesUnavailableList({ info }: { info: SourcesUnavailable }) {
  return (
    <div data-testid="error-sources-unavailable" className="space-y-1">
      <p>{info.message}</p>
      <ul className="list-disc pl-4 text-xs">
        {info.assets.map((a) => (
          <li key={a.media_id} data-testid={`text-unavailable-source-${a.media_id}`}>
            <span className="font-medium">{a.filename || a.media_id}</span> — {sourceStatusLabel(a.status).toLowerCase()}
            {a.reason ? `: ${a.reason}` : ""}
          </li>
        ))}
      </ul>
      <p className="text-xs opacity-80">Nothing was substituted. Restore or reconnect these files, then try again.</p>
    </div>
  );
}
