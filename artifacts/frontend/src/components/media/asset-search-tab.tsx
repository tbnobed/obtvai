import { useMemo, useState } from "react";
import { useSemanticSearch } from "@workspace/api-client-react";
import type { SearchResult } from "@workspace/api-client-react";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { VoiceInput } from "@/components/voice-input";
import { Loader2, Play, Search, Sparkles, Clock, Eye, MessageSquare } from "lucide-react";
import { AssetContextPlayer, formatTimecode } from "./asset-ux-helpers";

const RECENT_KEY_PREFIX = "obtv_asset_recent_searches_v1:";

function loadRecentSearches(mediaId: string): string[] {
  try {
    const raw = localStorage.getItem(RECENT_KEY_PREFIX + mediaId);
    const arr = raw ? JSON.parse(raw) : [];
    return Array.isArray(arr) ? arr.filter((x) => typeof x === "string").slice(0, 6) : [];
  } catch {
    return [];
  }
}

function saveRecentSearch(mediaId: string, q: string) {
  const prev = loadRecentSearches(mediaId).filter((x) => x.toLowerCase() !== q.toLowerCase());
  const next = [q, ...prev].slice(0, 6);
  try {
    localStorage.setItem(RECENT_KEY_PREFIX + mediaId, JSON.stringify(next));
  } catch {
    // ignore
  }
  return next;
}

interface GroupedResult {
  primary: SearchResult;
  similar: SearchResult[];
}

/** Group near-duplicate visual frames (within 6s or same thumbnail) into one card with "+N similar". */
function groupNearDuplicates(items: SearchResult[]): GroupedResult[] {
  const sorted = [...items].sort((a, b) => (b.score ?? 0) - (a.score ?? 0));
  const groups: GroupedResult[] = [];
  for (const item of sorted) {
    if (item.match_type === "visual") {
      const match = groups.find(
        (g) =>
          g.primary.match_type === "visual" &&
          ((g.primary.thumbnail_url && item.thumbnail_url && g.primary.thumbnail_url === item.thumbnail_url) ||
            Math.abs(g.primary.start_time - item.start_time) <= 6),
      );
      if (match) {
        match.similar.push(item);
        continue;
      }
    }
    groups.push({ primary: item, similar: [] });
  }
  return groups;
}

export function AssetSearchTab({
  mediaId,
  topics,
}: {
  mediaId: string;
  topics?: string[] | null;
}) {
  const [q, setQ] = useState("");
  const [submittedQuery, setSubmittedQuery] = useState<string | null>(null);
  const [subTab, setSubTab] = useState<"all" | "transcript" | "visual">("all");
  const [showWeaker, setShowWeaker] = useState(false);
  const [expandedGroups, setExpandedGroups] = useState<Record<string, boolean>>({});
  const [recent, setRecent] = useState<string[]>(() => loadRecentSearches(mediaId));
  const [selected, setSelected] = useState<SearchResult | null>(null);

  // Fire transcript and visual searches independently so transcript results appear immediately without waiting for visual embeddings.
  const transcriptSearch = useSemanticSearch();
  const visualSearch = useSemanticSearch();

  const runSearch = (queryOverride?: string) => {
    const term = (queryOverride ?? q).trim();
    if (term.length < 2) return;
    if (queryOverride != null) setQ(term);
    setSubmittedQuery(term);
    setRecent(saveRecentSearch(mediaId, term));
    setExpandedGroups({});
    transcriptSearch.mutate({
      data: { query: term, media_id: mediaId, search_type: "transcript", limit: 250 },
    });
    visualSearch.mutate({
      data: { query: term, media_id: mediaId, search_type: "visual", limit: 250 },
    });
  };

  const exampleQueries = useMemo(() => {
    const base = (topics ?? []).filter((t) => typeof t === "string" && t.trim().length > 1).slice(0, 4);
    if (base.length >= 3) return base;
    const fallbacks = ["prayer", "testimony", "crowd cheering", "speaker on stage"];
    return [...base, ...fallbacks.filter((f) => !base.includes(f))].slice(0, 4);
  }, [topics]);

  const transcriptRaw = useMemo(
    () => [...(transcriptSearch.data?.results ?? [])].sort((a, b) => (b.score ?? 0) - (a.score ?? 0)),
    [transcriptSearch.data],
  );
  const visualRaw = useMemo(
    () => groupNearDuplicates(visualSearch.data?.results ?? []),
    [visualSearch.data],
  );

  const strongTranscript = useMemo(() => transcriptRaw.filter((r) => (r.score ?? 0) >= 0.5), [transcriptRaw]);
  const weakTranscript = useMemo(() => transcriptRaw.filter((r) => (r.score ?? 0) < 0.5), [transcriptRaw]);
  const strongVisual = useMemo(() => visualRaw.filter((g) => (g.primary.score ?? 0) >= 0.5), [visualRaw]);
  const weakVisual = useMemo(() => visualRaw.filter((g) => (g.primary.score ?? 0) < 0.5), [visualRaw]);

  const visibleTranscript = showWeaker ? transcriptRaw : strongTranscript;
  const visibleVisual = showWeaker ? visualRaw : strongVisual;
  const weakerCount = weakTranscript.length + weakVisual.length;

  const isSearchingAny = transcriptSearch.isPending || visualSearch.isPending;
  const hasSearched = submittedQuery !== null;

  const renderCard = (r: SearchResult, key: string, similar?: SearchResult[]) => {
    const active = selected === r;
    const isExpanded = !!expandedGroups[key];
    return (
      <div key={key} className="space-y-1.5">
        <button
          type="button"
          onClick={() => setSelected(r)}
          className={`w-full rounded-md border text-left overflow-hidden transition-colors flex gap-3 p-2 ${
            active ? "border-primary bg-primary/5" : "border-border bg-card/50 hover:bg-muted/40"
          }`}
        >
          <div className="relative w-28 aspect-video rounded bg-black/50 overflow-hidden shrink-0">
            {r.thumbnail_url ? (
              <img src={`/api/thumbnails/${r.thumbnail_url}`} alt="" loading="lazy" className="w-full h-full object-cover" />
            ) : (
              <div className="w-full h-full flex items-center justify-center text-muted-foreground">
                <Play className="h-4 w-4" />
              </div>
            )}
            <span className="absolute bottom-1 right-1 bg-black/80 text-white text-[10px] font-mono rounded px-1">
              {formatTimecode(r.start_time)}
            </span>
          </div>
          <div className="flex-1 min-w-0 space-y-1">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-1.5">
                <Badge variant="secondary" className="text-[10px]">
                  {r.match_type === "visual" ? "Visual" : "Transcript"}
                </Badge>
                <span className="text-[11px] font-mono text-muted-foreground">
                  {formatTimecode(r.start_time)}
                  {r.end_time != null && r.end_time > r.start_time ? `–${formatTimecode(r.end_time)}` : ""}
                </span>
              </div>
              <span className="text-[11px] font-semibold tabular-nums text-primary">
                {Math.round((r.score ?? 0) * 100)}%
              </span>
            </div>
            {r.snippet && <p className="text-xs text-foreground/90 line-clamp-2">{r.snippet}</p>}
            {similar && similar.length > 0 && (
              <div className="pt-0.5">
                <span
                  role="button"
                  tabIndex={0}
                  onClick={(e) => {
                    e.stopPropagation();
                    setExpandedGroups((prev) => ({ ...prev, [key]: !prev[key] }));
                  }}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" || e.key === " ") {
                      e.preventDefault();
                      e.stopPropagation();
                      setExpandedGroups((prev) => ({ ...prev, [key]: !prev[key] }));
                    }
                  }}
                  className="inline-flex items-center rounded bg-muted px-1.5 py-0.5 text-[10px] font-medium text-muted-foreground hover:text-foreground"
                >
                  +{similar.length} similar {isExpanded ? "▲" : "▼"}
                </span>
              </div>
            )}
          </div>
        </button>
        {similar && isExpanded && (
          <div className="pl-6 space-y-1">
            {similar.map((s, j) => (
              <button
                key={`${key}-sim-${j}`}
                type="button"
                onClick={() => setSelected(s)}
                className="w-full flex items-center justify-between gap-2 rounded border border-border/60 bg-muted/20 hover:bg-muted/50 px-2.5 py-1.5 text-xs"
              >
                <span className="font-mono text-primary">{formatTimecode(s.start_time)}</span>
                <span className="truncate flex-1 text-left text-muted-foreground">{s.snippet || "Similar frame"}</span>
                <span className="tabular-nums text-[11px] text-muted-foreground">{Math.round((s.score ?? 0) * 100)}%</span>
              </button>
            ))}
          </div>
        )}
      </div>
    );
  };

  return (
    <div className="grid grid-cols-1 lg:grid-cols-12 gap-5 items-start">
      <div className="lg:col-span-7 space-y-4 min-w-0">
        <div className="flex gap-2">
          <VoiceInput
            wrapperClassName="flex-1 min-w-0"
            value={q}
            onChange={(e) => setQ(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && runSearch()}
            placeholder="Search this asset — transcript & visuals…"
            data-testid="input-asset-search"
          />
          <Button onClick={() => runSearch()} disabled={q.trim().length < 2 || isSearchingAny} data-testid="button-asset-search">
            {isSearchingAny ? <Loader2 className="h-4 w-4 animate-spin" /> : <Search className="h-4 w-4" />}
          </Button>
        </div>

        {!hasSearched ? (
          <div className="rounded-lg border border-border bg-card/40 p-5 space-y-4">
            <div className="space-y-2">
              <div className="flex items-center gap-1.5 text-xs font-medium text-muted-foreground">
                <Sparkles className="h-3.5 w-3.5 text-primary" />
                Try searching for
              </div>
              <div className="flex flex-wrap gap-2">
                {exampleQueries.map((term) => (
                  <Button key={term} size="sm" variant="outline" className="h-7 text-xs" onClick={() => runSearch(term)}>
                    {term}
                  </Button>
                ))}
              </div>
            </div>
            {recent.length > 0 && (
              <div className="space-y-2 pt-2 border-t border-border/60">
                <div className="flex items-center gap-1.5 text-xs font-medium text-muted-foreground">
                  <Clock className="h-3.5 w-3.5" />
                  Recent searches on this asset
                </div>
                <div className="flex flex-wrap gap-2">
                  {recent.map((term) => (
                    <Button key={term} size="sm" variant="ghost" className="h-7 text-xs bg-muted/40" onClick={() => runSearch(term)}>
                      {term}
                    </Button>
                  ))}
                </div>
              </div>
            )}
          </div>
        ) : (
          <>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-1.5">
                <Button size="sm" variant={subTab === "all" ? "default" : "outline"} className="h-7 text-xs" onClick={() => setSubTab("all")}>
                  All ({visibleTranscript.length + visibleVisual.length})
                </Button>
                <Button size="sm" variant={subTab === "transcript" ? "default" : "outline"} className="h-7 text-xs gap-1" onClick={() => setSubTab("transcript")}>
                  <MessageSquare className="h-3 w-3" />
                  Transcript ({visibleTranscript.length})
                </Button>
                <Button size="sm" variant={subTab === "visual" ? "default" : "outline"} className="h-7 text-xs gap-1" onClick={() => setSubTab("visual")}>
                  <Eye className="h-3 w-3" />
                  Visual ({visibleVisual.length})
                </Button>
              </div>
              {weakerCount > 0 && (
                <Button size="sm" variant="ghost" className="h-7 text-xs text-muted-foreground" onClick={() => setShowWeaker((v) => !v)}>
                  {showWeaker ? `Hide weaker matches (${weakerCount})` : `Show weaker matches (${weakerCount} under 50%)`}
                </Button>
              )}
            </div>

            {isSearchingAny && (
              <div className="space-y-2">
                <div className="flex items-center gap-2 text-xs text-blue-600 dark:text-blue-400">
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  Searching transcript and visuals…
                </div>
                {transcriptSearch.isPending && visualSearch.isPending && (
                  <div className="space-y-2">
                    {[0, 1, 2].map((n) => (
                      <div key={n} className="h-20 rounded-md border border-border bg-muted/40 animate-pulse" />
                    ))}
                  </div>
                )}
              </div>
            )}

            {(subTab === "all" || subTab === "transcript") && (
              <div className="space-y-2">
                <h3 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground flex items-center gap-1.5">
                  <MessageSquare className="h-3.5 w-3.5" />
                  Transcript matches ({visibleTranscript.length})
                  {transcriptSearch.isPending && <Loader2 className="h-3 w-3 animate-spin" />}
                </h3>
                {visibleTranscript.length > 0 ? (
                  <div className="space-y-2">
                    {visibleTranscript.map((r, i) => renderCard(r, `tr-${r.start_time}-${i}`))}
                  </div>
                ) : !transcriptSearch.isPending ? (
                  <p className="text-xs text-muted-foreground py-2">No transcript matches{!showWeaker && weakTranscript.length ? ` ≥50% (${weakTranscript.length} weaker hidden)` : ""}.</p>
                ) : null}
              </div>
            )}

            {(subTab === "all" || subTab === "visual") && (
              <div className="space-y-2">
                <h3 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground flex items-center gap-1.5">
                  <Eye className="h-3.5 w-3.5" />
                  Visual matches ({visibleVisual.length})
                  {visualSearch.isPending && <Loader2 className="h-3 w-3 animate-spin" />}
                </h3>
                {visibleVisual.length > 0 ? (
                  <div className="space-y-2">
                    {visibleVisual.map((g, i) => renderCard(g.primary, `vis-${g.primary.start_time}-${i}`, g.similar))}
                  </div>
                ) : !visualSearch.isPending ? (
                  <p className="text-xs text-muted-foreground py-2">No visual matches{!showWeaker && weakVisual.length ? ` ≥50% (${weakVisual.length} weaker hidden)` : ""}.</p>
                ) : null}
              </div>
            )}
          </>
        )}
      </div>

      <div className="lg:col-span-5 lg:sticky lg:top-4 space-y-3">
        <AssetContextPlayer
          mediaId={mediaId}
          time={selected?.start_time ?? null}
          endTime={selected?.end_time ?? null}
          title={selected ? `${selected.match_type === "visual" ? "Visual" : "Transcript"} match (${Math.round((selected.score ?? 0) * 100)}%)` : null}
          subtitle={selected?.snippet}
          emptyLabel="Click any search result on the left to preview it inline at that timestamp."
        />
      </div>
    </div>
  );
}
