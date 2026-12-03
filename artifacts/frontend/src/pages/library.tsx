import { useEffect, useRef, useState } from "react";
import {
  useListMedia, getListMediaQueryKey, useIngestMedia, useImportMediaFromLink,
  useListFolders, getListFoldersQueryKey, useCreateFolder, useUpdateFolder, useDeleteFolder,
  useMoveMedia, useListProjects, getListProjectsQueryKey, useUpdateProject, getGetProjectQueryKey,
  useCreateProject,
  useDeleteMedia,
  useListCuratorFolders, getListCuratorFoldersQueryKey, useSelectCuratorFolder,
  useCreateMediaReport, useGetMediaReport, getDownloadMediaReportUrl, getGetMediaReportQueryKey,
} from "@workspace/api-client-react";
import type { MediaAsset, MediaFolder, CuratorFolderOut, Collection } from "@workspace/api-client-react";
import { broadcastLabel, roleLabels } from "@/lib/broadcast-label";
import type { AssetEditorialRole } from "@workspace/api-client-react";
import { useIsAdmin } from "@/lib/auth";
import { ArchiveChatPanel, type ArchiveAnswerState } from "@/components/ai/archive-chat-panel";
import { ArchiveChatDock } from "@/components/ai/archive-chat-dock";
import type { SearchResult } from "@workspace/api-client-react";
import { useLibrarySearch } from "@/hooks/use-library-search";
import { answerSourceResults } from "@/lib/ai-citations";
import { readLibrarySearch, withLibrarySearch, momentKey, SEARCH_SCOPES, MIN_QUERY, type SearchScope } from "@/lib/library-search";
import { LibrarySearchResults } from "@/components/library-search/search-results";
import { SearchSelectionBar } from "@/components/library-search/search-selection-bar";
import { SearchShelf, SaveSearchButton } from "@/components/library-search/search-shelf";
import { ClipPlayerDialog, type PlayerClip } from "@/components/project/clip-player-dialog";
import { ScopeBar, CollectionSelects } from "@/components/editorial/scope-bar";
import { AddToCollectionMenu } from "@/components/editorial/add-to-collection";
import { CollectionDialog } from "@/components/editorial/editorial-dialogs";
import { useEditorialState, useEditorialActions, collectionInput } from "@/hooks/use-editorial";
import { readScope, withScope, containsItem } from "@/lib/editorial";

type LibSpriteMeta = {
  interval: number;
  tile_width: number;
  tile_height: number;
  cols: number;
  rows: number;
  count: number;
};

/** Library card thumbnail with YouTube-style hover scrubbing: moving the
 * mouse across the image previews frames from the asset's sprite sheet. */
function HoverScrubThumb({ asset }: { asset: MediaAsset }) {
  const [frac, setFrac] = useState<number | null>(null);
  const meta = (asset.sprite_meta ?? null) as LibSpriteMeta | null;
  const duration = asset.duration_seconds ?? 0;
  const canScrub = !!(asset.sprite_url && meta && meta.count > 1 && duration > 0);

  if (!asset.thumbnail_url && !canScrub) {
    return (
      <div className="absolute inset-0 flex items-center justify-center">
        <Film className="h-8 w-8 text-muted-foreground/50" />
      </div>
    );
  }

  let overlay = null;
  if (canScrub && frac !== null) {
    const t = frac * duration;
    const idx = Math.min(meta!.count - 1, Math.max(0, Math.floor(t / meta!.interval)));
    const c = idx % meta!.cols;
    const r = Math.floor(idx / meta!.cols);
    overlay = (
      <>
        <div
          className="absolute inset-0"
          style={{
            backgroundImage: `url(/api/thumbnails/${asset.sprite_url})`,
            backgroundSize: `${meta!.cols * 100}% ${meta!.rows * 100}%`,
            backgroundPosition: `${meta!.cols > 1 ? (c / (meta!.cols - 1)) * 100 : 0}% ${meta!.rows > 1 ? (r / (meta!.rows - 1)) * 100 : 0}%`,
          }}
        />
        <div className="absolute bottom-1 left-1 text-[10px] font-mono px-1 py-0.5 rounded bg-black/70 text-white pointer-events-none">
          {Math.floor(t / 60)}:{String(Math.floor(t % 60)).padStart(2, "0")}
        </div>
        <div
          className="absolute bottom-0 left-0 h-0.5 bg-primary pointer-events-none"
          style={{ width: `${frac * 100}%` }}
        />
      </>
    );
  }

  return (
    <div
      className="absolute inset-0"
      onMouseMove={canScrub ? (e) => {
        const rect = e.currentTarget.getBoundingClientRect();
        setFrac(Math.min(1, Math.max(0, (e.clientX - rect.left) / rect.width)));
      } : undefined}
      onMouseLeave={canScrub ? () => setFrac(null) : undefined}
    >
      {asset.thumbnail_url ? (
        <img src={`/api/thumbnails/${asset.thumbnail_url}`} alt={asset.filename} className="w-full h-full object-cover" draggable={false} />
      ) : (
        <div className="absolute inset-0 flex items-center justify-center">
          <Film className="h-8 w-8 text-muted-foreground/50" />
        </div>
      )}
      {overlay}
    </div>
  );
}
import { Link, useLocation, useSearch } from "wouter";
import { Input } from "@/components/ui/input";
import { VoiceInput } from "@/components/voice-input";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { Progress } from "@/components/ui/progress";
import {
  ContextMenu, ContextMenuTrigger, ContextMenuContent, ContextMenuItem,
  ContextMenuSeparator, ContextMenuSub, ContextMenuSubTrigger, ContextMenuSubContent,
} from "@/components/ui/context-menu";
import { Film, Upload, Plus, Search, LayoutGrid, List, ChevronLeft, ChevronRight, ChevronDown, ChevronUp, X, Link2, Folder, FolderOpen, FolderPlus, FolderInput, Clapperboard, Layers, Pencil, Trash2, CheckSquare, Library as LibraryIcon, Inbox, Download, HardDrive, Loader2, RefreshCw, Maximize2, Sparkles, SlidersHorizontal, PanelLeftClose, PanelLeftOpen } from "lucide-react";
import { useQueryClient } from "@tanstack/react-query";
import { useBatchSourceAvailability } from "@/hooks/use-source-availability";
import { SourceAvailabilityBadge } from "@/components/source-availability-badge";
import { Badge } from "@/components/ui/badge";
import { useToast } from "@/hooks/use-toast";

const ASSET_DRAG_TYPE = "application/x-obtv-asset-ids";
const FOLDER_DRAG_TYPE = "application/x-obtv-folder-id";
const ACTIVE_MEDIA_REPORT_KEY = "active-media-report-id";

// fetch() cannot report upload progress — use XHR so large uploads show a
// real progress bar instead of an indefinite "uploading..." state.
function uploadFileWithProgress(
  file: File,
  title: string | undefined,
  onProgress: (percent: number) => void,
): { promise: Promise<void>; abort: () => void } {
  const xhr = new XMLHttpRequest();
  const promise = new Promise<void>((resolve, reject) => {
    const formData = new FormData();
    formData.append("file", file);
    if (title) formData.append("title", title);

    xhr.upload.addEventListener("progress", (e) => {
      if (e.lengthComputable) onProgress(Math.round((e.loaded / e.total) * 100));
    });
    xhr.addEventListener("load", () => {
      if (xhr.status >= 200 && xhr.status < 300) resolve();
      else reject(new Error(`HTTP ${xhr.status}`));
    });
    xhr.addEventListener("error", () => reject(new Error("Network error during upload")));
    xhr.addEventListener("abort", () => reject(new Error("Upload cancelled")));

    xhr.open("POST", "/api/media/upload");
    xhr.send(formData);
  });
  return { promise, abort: () => xhr.abort() };
}

const PAGE_SIZE = 60;

function readLibraryPreference<T extends string>(key: string, values: readonly T[], fallback: T): T {
  try {
    const value = localStorage.getItem(key);
    return values.includes(value as T) ? value as T : fallback;
  } catch { return fallback; }
}

function saveLibraryPreference(key: string, value: string) {
  try { localStorage.setItem(key, value); } catch { /* Storage may be unavailable. */ }
}

export default function Library() {
  const [mediaType, setMediaType] = useState<"all" | "hide_images" | "images">(
    () => readLibraryPreference("library-media-type", ["all", "hide_images", "images"], "all"));
  const [cardSize, setCardSize] = useState<"small" | "medium" | "large">(
    () => readLibraryPreference("library-card-size", ["small", "medium", "large"], "medium"));
  const [foldersVisible, setFoldersVisible] = useState(
    () => readLibraryPreference("library-folders-visible", ["true", "false"], "true") === "true");
  const toggleFolders = () => setFoldersVisible(visible => {
    saveLibraryPreference("library-folders-visible", String(!visible));
    return !visible;
  });
  const gridClass = cardSize === "small"
    ? "grid gap-2 grid-cols-[repeat(auto-fill,minmax(min(100%,140px),1fr))]"
    : cardSize === "large"
      ? "grid gap-4 grid-cols-[repeat(auto-fill,minmax(min(100%,280px),1fr))]"
      : "grid gap-4 grid-cols-[repeat(auto-fill,minmax(min(100%,200px),1fr))]";
  const [role, setRole] = useState<AssetEditorialRole | "">("");
  const [statusFilter, setStatusFilter] = useState<string>("");
  const [sort, setSort] = useState<string>("air_date_desc");
  const [view, setView] = useState<"grid" | "list">(() => {
    const fromUrl = new URLSearchParams(window.location.search).get("view");
    if (fromUrl === "list" || fromUrl === "grid") return fromUrl;
    return (localStorage.getItem("library-view") as "grid" | "list") || "grid";
  });
  const [page, setPage] = useState(0);
  const [selected, setSelected] = useState<Set<string>>(new Set());

  // Person/topic filters arrive via URL from the Insights page ("find view").
  const searchString = useSearch();
  const urlParams = new URLSearchParams(searchString);
  const askOpen = urlParams.get("ask") === "1";
  const askConversation = urlParams.get("conv") || null;
  const askHandoff = urlParams.get("q") || null;
  const personFilter = urlParams.get("person") || "";
  const personName = urlParams.get("person_name") || "";
  const topicFilter = urlParams.get("topic") || "";
  const topicLabel = urlParams.get("topic_label") || topicFilter;
  // Folder selection lives in the URL so browser back/forward returns to the
  // folder you were browsing. "" = all media, "root" = unfiled, else folder id.
  const folderFilter = urlParams.get("folder") || "";
  const setFolderFilter = (id: string) => {
    const next = new URLSearchParams(searchString);
    if (id) next.set("folder", id);
    else next.delete("folder");
    const qs = next.toString();
    navigate(`/library${qs ? `?${qs}` : ""}`);
  };

  // ── Editorial scope (workspace / collection) ───────────────────────────
  // URL wins (?ws=all | ?ws=<id>&col=<id>); otherwise the remembered workspace.
  const editorial = useEditorialState();
  const editorialActions = useEditorialActions();
  const rawScope = readScope(searchString, editorial.data?.me.workspace_id);
  // A deleted/hidden workspace or collection must never strand the view:
  // once state has loaded, unknown ids fall back (collection → workspace → All Library).
  const known = editorial.data;
  const scope = known ? {
    ...rawScope,
    workspaceId: rawScope.workspaceId && known.workspaces.some(w => w.id === rawScope.workspaceId) ? rawScope.workspaceId : null,
    collectionId: rawScope.collectionId && known.collections.some(c => c.id === rawScope.collectionId) ? rawScope.collectionId : null,
  } : rawScope;
  const scopeDropped = !!known && (rawScope.workspaceId !== scope.workspaceId || rawScope.collectionId !== scope.collectionId);
  // Fail closed: if workspaces can't load we don't know the user's scope, so
  // nothing is listed/searched unless they explicitly chose All Library.
  const explicitAll = rawScope.explicit && !rawScope.workspaceId && !rawScope.collectionId;
  const scopeBlocked = editorial.isError && !explicitAll && !known;
  const scopeReady = !scopeBlocked && (explicitAll || !!known);
  const scopeWorkspace = editorial.data?.workspaces.find(w => w.id === scope.workspaceId) ?? null;
  const scopeCollection = editorial.data?.collections.find(c => c.id === scope.collectionId) ?? null;
  const scoped = !!(scope.workspaceId || scope.collectionId);
  const scopeLabel = scopeCollection?.name ?? scopeWorkspace?.name ?? "this scope";
  const setScope = (workspaceId: string | null, collectionId: string | null) => {
    const qs = withScope(window.location.search, workspaceId, collectionId);
    const params = new URLSearchParams(qs);
    params.delete("conv"); params.delete("q");
    setArchiveAnswer(null);
    navigate(`/library${params.size ? `?${params}` : ""}`);
    editorialActions.rememberWorkspace(workspaceId);
  };

  useEffect(() => { setPage(0); }, [personFilter, topicFilter, folderFilter, scope.workspaceId, scope.collectionId]);

  // ── Unified search ─────────────────────────────────────────────────────
  // The committed query lives in the URL (search_q/scope; `q` belongs to the
  // assistant). Typing only edits a draft; Enter/Search commits, so the GPU
  // embeds one query per submission. Clearing returns to browsing at once.
  const { query: searchQuery, scope: searchScope } = readLibrarySearch(searchString);
  const [searchInput, setSearchInput] = useState(searchQuery);
  useEffect(() => { setSearchInput(searchQuery); }, [searchQuery]);
  const [draftScope, setDraftScope] = useState<SearchScope>(searchScope);
  const [archiveAnswer, setArchiveAnswer] = useState<ArchiveAnswerState | null>(null);
  const [dismissedAnswer, setDismissedAnswer] = useState<{ conversationId: string | null; key: string | null } | null>(null);
  const dismissSources = () => setDismissedAnswer({ conversationId: askConversation, key: archiveAnswer?.key ?? null });
  useEffect(() => { setDraftScope(searchScope); }, [searchScope]);
  const pickScope = (scope: SearchScope) => {
    setDraftScope(scope);
    const q = searchQuery || (searchInput.trim().length >= MIN_QUERY ? searchInput.trim() : "");
    if (q) commitSearch(q, scope, !!searchQuery);
  };
  const clearUrlParams = (...keys: string[]) => {
    const next = new URLSearchParams(window.location.search);
    keys.forEach(k => next.delete(k));
    const qs = next.toString();
    navigate(`/library${qs ? `?${qs}` : ""}`);
  };
  const commitSearch = (query: string, scope: SearchScope = draftScope, replace = false) => {
    if (!query.trim()) dismissSources();
    const qs = withLibrarySearch(window.location.search, query, scope);
    const url = `/library${qs ? `?${qs}` : ""}`;
    if (url !== window.location.pathname + window.location.search) navigate(url, { replace });
  };
  const librarySearch = useLibrarySearch(searchQuery, searchScope, {
    editorial_role: role || undefined, media_type: mediaType, status: statusFilter, folder: folderFilter, person: personFilter, topic: topicFilter,
    workspace_id: scope.workspaceId, collection_id: scope.collectionId,
  }, scopeReady);
  const searching = librarySearch.active;
  const currentAnswer = archiveAnswer?.conversationId === askConversation ? archiveAnswer : null;
  // Never ask before collection membership and permissions have resolved.
  const assistantLocked = !scopeReady;
  const showSources = askOpen && !assistantLocked && !searching && !!currentAnswer &&
    !!(currentAnswer.key || currentAnswer.loading || currentAnswer.error) &&
    !(dismissedAnswer?.conversationId === askConversation && dismissedAnswer.key === currentAnswer.key);
  const sourceResults = currentAnswer?.message ? answerSourceResults(currentAnswer.message.citations) : [];
  const resultAssetIds = searching ? (librarySearch.data?.results ?? []).map(r => r.media_id) : showSources ? sourceResults.map(r => r.media_id) : [];
  const draftDiffers = searchInput.trim() !== searchQuery;
  const [selectedMoments, setSelectedMoments] = useState<Record<string, SearchResult>>({});
  const [playerClip, setPlayerClip] = useState<PlayerClip | null>(null);
  const toggleMoment = (r: SearchResult) => setSelectedMoments(cur => {
    const next = { ...cur }; const k = momentKey(r);
    if (next[k]) delete next[k]; else next[k] = r;
    return next;
  });
  const searchAssetIds = Array.from(new Set(resultAssetIds));

  const listParams = {
    editorial_role: role || undefined,
    media_type: mediaType,
    status: statusFilter || undefined,
    sort: (sort as any) || undefined,
    person: personFilter || undefined,
    topic: topicFilter || undefined,
    folder: folderFilter || undefined,
    workspace_id: scope.workspaceId || undefined,
    collection_id: scope.collectionId || undefined,
    limit: PAGE_SIZE,
    offset: page * PAGE_SIZE,
  };
  const { data, isLoading, isFetching, isError, refetch } = useListMedia(listParams, {
    query: { queryKey: getListMediaQueryKey(listParams), retry: false, enabled: !searching && !showSources && scopeReady },
  });
  // One batched, cache-only lookup for the visible page — never per card.
  const sourceStatus = useBatchSourceAvailability((data?.items ?? []).map((a) => a.id));
  const total = data?.total ?? 0;
  const pageCount = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const activeFilterCount = (sort !== "air_date_desc" && !searching ? 1 : 0) + (role ? 1 : 0) + (statusFilter ? 1 : 0) + (mediaType !== "all" ? 1 : 0);

  const setViewPersist = (v: "grid" | "list") => {
    setView(v);
    localStorage.setItem("library-view", v);
  };

  const [, navigate] = useLocation();

  // ── Archive assistant (docked beside browsing) ─────────────────────────
  // Open state + conversation live in the URL so reloads, back/forward and
  // returning from the asset player restore the same thread.
  const updateAskParams = (mutate: (p: URLSearchParams) => void) => {
    const next = new URLSearchParams(window.location.search);
    mutate(next);
    const qs = next.toString();
    navigate(`/library${qs ? `?${qs}` : ""}`, { replace: true });
  };
  const setAskOpen = (open: boolean) => updateAskParams(p => { if (open) p.set("ask", "1"); else p.delete("ask"); });
  const setAskConversation = (id: string | null) => {
    if (id !== askConversation) setDismissedAnswer(null);
    updateAskParams(p => { p.set("ask", "1"); if (id) p.set("conv", id); else p.delete("conv"); });
  };
  const backToArchive = () => {
    dismissSources();
    setSearchInput("");
    setStatusFilter(""); setRole("");
    setMediaType("all");
    saveLibraryPreference("library-media-type", "all");
    setSort("air_date_desc");
    setPage(0);
    setSelected(new Set());
    setSelectedMoments({});
    clearUrlParams("search_q", "scope", "folder", "person", "person_name", "topic", "topic_label");
  };

  const formatDuration = (s?: number | null) =>
    s == null ? "—" : `${Math.floor(s / 60)}m ${Math.floor(s % 60)}s`;
  
  const queryClient = useQueryClient();
  const { toast } = useToast();

  // ── Folders / selection / projects ─────────────────────────────────────
  const { data: folders } = useListFolders();
  const { data: projects } = useListProjects();
  const createFolder = useCreateFolder();
  const updateFolder = useUpdateFolder();
  const deleteFolder = useDeleteFolder();
  const moveMedia = useMoveMedia();
  const updateProject = useUpdateProject();
  const deleteMedia = useDeleteMedia();
  const createMediaReport = useCreateMediaReport();
  const [mediaReportId, setMediaReportId] = useState<string | null>(
    () => localStorage.getItem(ACTIVE_MEDIA_REPORT_KEY),
  );
  const reportedCompletionRef = useRef<string | null>(
    localStorage.getItem(ACTIVE_MEDIA_REPORT_KEY),
  );
  const {
    data: mediaReport,
    isError: mediaReportLoadError,
  } = useGetMediaReport(mediaReportId ?? "", {
    query: {
      enabled: !!mediaReportId,
      queryKey: getGetMediaReportQueryKey(mediaReportId ?? ""),
      refetchInterval: (query) => {
        const status = query.state.data?.status;
        return status === "pending" || status === "running" ? 1500 : false;
      },
    },
  });

  const [newFolderOpen, setNewFolderOpen] = useState(false);
  const [newFolderName, setNewFolderName] = useState("");
  const [newFolderParent, setNewFolderParent] = useState<{ id: string; name: string } | null>(null);
  const [renameTarget, setRenameTarget] = useState<{ id: string; name: string } | null>(null);
  const [dropTarget, setDropTarget] = useState<string | null>(null);
  const [expanded, setExpanded] = useState<Set<string>>(() => {
    try {
      return new Set(JSON.parse(localStorage.getItem("library-folders-expanded") || "[]"));
    } catch {
      return new Set();
    }
  });

  const toggleExpanded = (id: string) => {
    setExpanded(prev => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      localStorage.setItem("library-folders-expanded", JSON.stringify(Array.from(next)));
      return next;
    });
  };

  const isAdmin = useIsAdmin();

  // Folder tree helpers — folders are flat rows with parent_id; build a tree.
  const childrenOf = (parentId: string | null) =>
    (folders ?? [])
      .filter(f => (f.parent_id ?? null) === parentId)
      .sort((a, b) => a.name.localeCompare(b.name, undefined, { sensitivity: "base" }));

  const isDescendantOf = (candidateId: string, ancestorId: string): boolean => {
    let cur: string | null | undefined = candidateId;
    const seen = new Set<string>();
    while (cur) {
      if (cur === ancestorId) return true;
      if (seen.has(cur)) return false;
      seen.add(cur);
      cur = (folders ?? []).find(f => f.id === cur)?.parent_id ?? null;
    }
    return false;
  };

  // Total asset count for a folder including everything nested under it.
  // Visited set guards against runaway recursion if legacy data ever holds a cycle.
  const deepCount = (folderId: string, visited: Set<string> = new Set()): number => {
    if (visited.has(folderId)) return 0;
    visited.add(folderId);
    return (
      ((folders ?? []).find(f => f.id === folderId)?.asset_count ?? 0) +
      childrenOf(folderId).reduce((sum, c) => sum + deepCount(c.id, visited), 0)
    );
  };

  const invalidateLibrary = () => {
    queryClient.invalidateQueries({ queryKey: getListMediaQueryKey() });
    queryClient.invalidateQueries({ queryKey: getListFoldersQueryKey() });
  };

  useEffect(() => { setSelected(new Set()); setSelectedMoments({}); }, [folderFilter, page, role, statusFilter, searchQuery, searchScope, mediaType, personFilter, topicFilter, askConversation, currentAnswer?.key]);

  const toggleSelected = (id: string) => {
    setSelected(prev => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  // Drag payload: if the dragged asset is part of the selection, move the
  // whole selection; otherwise just the dragged asset.
  const dragIds = (assetId: string) =>
    selected.has(assetId) ? Array.from(selected) : [assetId];

  const downloadMediaReport = (reportId: string) => {
    const link = document.createElement("a");
    link.href = getDownloadMediaReportUrl(reportId);
    link.download = "reair-report.csv";
    document.body.appendChild(link);
    link.click();
    link.remove();
  };

  const dismissMediaReport = () => {
    localStorage.removeItem(ACTIVE_MEDIA_REPORT_KEY);
    setMediaReportId(null);
  };

  const runMediaReport = (assetId: string) => {
    const mediaIds = dragIds(assetId);
    reportedCompletionRef.current = null;
    createMediaReport.mutate(
      { data: { media_ids: mediaIds } },
      {
        onSuccess: (report) => {
          setMediaReportId(report.id);
          localStorage.setItem(ACTIVE_MEDIA_REPORT_KEY, report.id);
          toast({
            description: `Report queued for ${report.total_assets} media ${report.total_assets === 1 ? "item" : "items"}.`,
          });
        },
        onError: (error) => {
          toast({
            variant: "destructive",
            title: "Couldn't start Re-Air Report",
            description: error instanceof Error ? error.message : "The Re-Air Report could not be queued.",
          });
        },
      },
    );
  };

  useEffect(() => {
    if (!mediaReport) return;
    if (mediaReport.status === "cancelled") {
      reportedCompletionRef.current = mediaReport.id;
      localStorage.removeItem(ACTIVE_MEDIA_REPORT_KEY);
      setMediaReportId(null);
      return;
    }
    if (reportedCompletionRef.current === mediaReport.id) return;
    if (mediaReport.status === "success") {
      reportedCompletionRef.current = mediaReport.id;
      toast({
        title: "Re-Air Report ready",
        description: mediaReport.publish_status === "success"
          ? `${mediaReport.processed_assets} rows posted to re-air management.`
          : mediaReport.publish_status === "error"
            ? "The CSV is ready, but automatic posting failed."
            : mediaReport.failed_assets
              ? `${mediaReport.processed_assets} rows exported; ${mediaReport.failed_assets} use available metadata only.`
              : `${mediaReport.processed_assets} report rows are ready to download.`,
      });
    } else if (mediaReport.status === "error") {
      reportedCompletionRef.current = mediaReport.id;
      toast({
        variant: "destructive",
        title: "Re-Air Report didn't finish",
        description: mediaReport.error_message || "Try running the report again.",
      });
    }
  }, [mediaReport, toast]);

  const handleAssetDragStart = (e: React.DragEvent, assetId: string) => {
    const ids = dragIds(assetId);
    e.dataTransfer.setData(ASSET_DRAG_TYPE, JSON.stringify(ids));
    e.dataTransfer.effectAllowed = "move";
    if (ids.length > 1) {
      // Custom drag preview: badge showing how many files are being moved.
      const ghost = document.createElement("div");
      ghost.textContent = `${ids.length} files`;
      ghost.style.cssText =
        "position:fixed;top:-100px;left:-100px;padding:6px 12px;border-radius:6px;" +
        "background:hsl(217 91% 60%);color:white;font-size:13px;font-weight:600;" +
        "box-shadow:0 4px 12px rgba(0,0,0,.4);pointer-events:none;";
      document.body.appendChild(ghost);
      e.dataTransfer.setDragImage(ghost, 20, 15);
      setTimeout(() => ghost.remove(), 0);
    }
  };

  // Shift-click selects the range between the last clicked asset and this one;
  // ctrl/cmd-click toggles a single asset.
  const lastClickedRef = useRef<string | null>(null);
  const handleSelectClick = (e: React.MouseEvent, assetId: string) => {
    const items = data?.items ?? [];
    if (e.shiftKey && lastClickedRef.current && lastClickedRef.current !== assetId) {
      const a = items.findIndex(x => x.id === lastClickedRef.current);
      const b = items.findIndex(x => x.id === assetId);
      if (a !== -1 && b !== -1) {
        const [lo, hi] = a < b ? [a, b] : [b, a];
        const range = items.slice(lo, hi + 1).map(x => x.id);
        setSelected(prev => new Set([...Array.from(prev), ...range]));
        return;
      }
    }
    toggleSelected(assetId);
    lastClickedRef.current = assetId;
  };

  const readDraggedIds = (e: React.DragEvent): string[] => {
    try {
      const raw = e.dataTransfer.getData(ASSET_DRAG_TYPE);
      const ids = raw ? JSON.parse(raw) : [];
      return Array.isArray(ids) ? ids.map(String) : [];
    } catch {
      return [];
    }
  };

  const doMove = (ids: string[], folderId: string | null, folderName: string) => {
    if (!ids.length) return;
    moveMedia.mutate({ data: { media_ids: ids, folder_id: folderId } }, {
      onSuccess: (res) => {
        invalidateLibrary();
        setSelected(new Set());
        toast({ description: `Moved ${res.moved} file${res.moved === 1 ? "" : "s"} to ${folderName}` });
      },
      onError: () => toast({ variant: "destructive", description: "Move failed" }),
    });
  };

  const handleFolderDrop = (e: React.DragEvent, folderId: string | null, folderName: string) => {
    e.preventDefault();
    e.stopPropagation();
    setDropTarget(null);
    // A folder is being dragged — reparent it instead of moving assets.
    const draggedFolder = e.dataTransfer.getData(FOLDER_DRAG_TYPE);
    if (draggedFolder) {
      if (draggedFolder === folderId) return;
      if (folderId && isDescendantOf(folderId, draggedFolder)) {
        toast({ variant: "destructive", description: "Can't move a folder into its own subfolder" });
        return;
      }
      updateFolder.mutate({ id: draggedFolder, data: { parent_id: folderId } }, {
        onSuccess: () => {
          if (folderId) setExpanded(prev => new Set(prev).add(folderId));
          queryClient.invalidateQueries({ queryKey: getListFoldersQueryKey() });
        },
        onError: () => toast({ variant: "destructive", description: "Move failed" }),
      });
      return;
    }
    doMove(readDraggedIds(e), folderId, folderName);
  };

  const handleCreateFolder = (e: React.FormEvent) => {
    e.preventDefault();
    const name = newFolderName.trim();
    if (!name) return;
    createFolder.mutate({ data: { name, parent_id: newFolderParent?.id ?? null } }, {
      onSuccess: () => {
        if (newFolderParent) setExpanded(prev => new Set(prev).add(newFolderParent.id));
        setNewFolderOpen(false);
        setNewFolderName("");
        setNewFolderParent(null);
        queryClient.invalidateQueries({ queryKey: getListFoldersQueryKey() });
      },
      onError: () => toast({ variant: "destructive", description: "Could not create folder" }),
    });
  };

  const handleRenameFolder = (e: React.FormEvent) => {
    e.preventDefault();
    if (!renameTarget) return;
    const name = renameTarget.name.trim();
    if (!name) return;
    updateFolder.mutate({ id: renameTarget.id, data: { name } }, {
      onSuccess: () => {
        setRenameTarget(null);
        queryClient.invalidateQueries({ queryKey: getListFoldersQueryKey() });
      },
      onError: () => toast({ variant: "destructive", description: "Rename failed" }),
    });
  };

  const handleDeleteFolder = (id: string) => {
    deleteFolder.mutate({ id }, {
      onSuccess: () => {
        if (folderFilter === id) setFolderFilter("");
        invalidateLibrary();
      },
      onError: () => toast({ variant: "destructive", description: "Delete failed" }),
    });
  };

  // ── Folder tree (file-browser sidebar) ─────────────────────────────────
  const folderDragProps = (folderId: string | null, folderName: string, key: string) => ({
    onDragOver: (e: React.DragEvent) => {
      if (e.dataTransfer.types.includes(ASSET_DRAG_TYPE) || e.dataTransfer.types.includes(FOLDER_DRAG_TYPE)) {
        e.preventDefault();
        e.stopPropagation();
        setDropTarget(key);
      }
    },
    onDragLeave: () => setDropTarget(prev => (prev === key ? null : prev)),
    onDrop: (e: React.DragEvent) => handleFolderDrop(e, folderId, folderName),
  });

  const renderFolderNode = (f: MediaFolder, depth: number): React.ReactElement => {
    const kids = childrenOf(f.id);
    const isOpen = expanded.has(f.id);
    const active = folderFilter === f.id;
    const count = deepCount(f.id);
    return (
      <div key={f.id}>
        <ContextMenu>
          <ContextMenuTrigger asChild>
            <div
              draggable
              onDragStart={(e) => {
                e.dataTransfer.setData(FOLDER_DRAG_TYPE, f.id);
                e.dataTransfer.effectAllowed = "move";
              }}
              onClick={() => { setFolderFilter(f.id); setPage(0); }}
              style={{ paddingLeft: `${depth * 14 + 6}px` }}
              className={`group/node flex items-center gap-1 h-7 pr-2 rounded-md text-sm cursor-pointer select-none transition-colors ${active ? "bg-secondary text-foreground" : "text-muted-foreground hover:text-foreground hover:bg-muted/50"} ${dropTarget === f.id ? "ring-1 ring-primary bg-primary/10" : ""}`}
              {...folderDragProps(f.id, f.name, f.id)}
            >
              <button
                type="button"
                className={`h-4 w-4 shrink-0 flex items-center justify-center rounded hover:bg-muted ${kids.length ? "" : "invisible"}`}
                onClick={(e) => { e.stopPropagation(); toggleExpanded(f.id); }}
              >
                {isOpen ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}
              </button>
              {active || isOpen ? <FolderOpen className="h-4 w-4 shrink-0 text-primary/80" /> : <Folder className="h-4 w-4 shrink-0" />}
              <span className="truncate flex-1">{f.name}</span>
              {count > 0 && <span className="text-[11px] text-muted-foreground tabular-nums">{count}</span>}
            </div>
          </ContextMenuTrigger>
          <ContextMenuContent>
            <ContextMenuItem onSelect={() => { setNewFolderParent({ id: f.id, name: f.name }); setNewFolderOpen(true); }}>
              <FolderPlus className="h-4 w-4 mr-2" />
              New subfolder
            </ContextMenuItem>
            <ContextMenuItem onSelect={() => setRenameTarget({ id: f.id, name: f.name })}>
              <Pencil className="h-4 w-4 mr-2" />
              Rename
            </ContextMenuItem>
            <ContextMenuSeparator />
            <ContextMenuItem className="text-destructive focus:text-destructive" onSelect={() => handleDeleteFolder(f.id)}>
              <Trash2 className="h-4 w-4 mr-2" />
              Delete folder
            </ContextMenuItem>
          </ContextMenuContent>
        </ContextMenu>
        {isOpen && kids.map(k => renderFolderNode(k, depth + 1))}
      </div>
    );
  };

  // Flattened tree for the "Move to folder" context submenu.
  const flatTree = (parentId: string | null = null, depth = 0): { f: MediaFolder; depth: number }[] =>
    childrenOf(parentId).flatMap(f => [{ f, depth }, ...flatTree(f.id, depth + 1)]);

  const [deleteTarget, setDeleteTarget] = useState<string[] | null>(null);

  // Sequential anchor clicks with a small gap — browsers block a burst of
  // programmatic downloads fired in the same tick.
  const downloadAssets = (ids: string[]) => {
    ids.forEach((id, i) => {
      setTimeout(() => {
        const a = document.createElement("a");
        a.href = `/api/media/${id}/download`;
        a.download = "";
        document.body.appendChild(a);
        a.click();
        a.remove();
      }, i * 400);
    });
    if (ids.length > 1) toast({ description: `Downloading ${ids.length} files...` });
  };

  const confirmDelete = async () => {
    const ids = deleteTarget ?? [];
    setDeleteTarget(null);
    let deleted = 0;
    let failed = 0;
    for (const id of ids) {
      try {
        await deleteMedia.mutateAsync({ id });
        deleted += 1;
      } catch {
        failed += 1;
      }
    }
    invalidateLibrary();
    setSelected(new Set());
    if (failed) toast({ variant: "destructive", description: `Deleted ${deleted}, failed ${failed}` });
    else toast({ description: `Deleted ${deleted} file${deleted === 1 ? "" : "s"}` });
  };

  const addToProject = (assetId: string, projectId: string) => {
    const ids = selected.has(assetId) ? Array.from(selected) : [assetId];
    const project = (projects ?? []).find(p => p.id === projectId);
    if (!project) return;
    const merged = Array.from(new Set([...(project.media_ids ?? []), ...ids]));
    updateProject.mutate({ id: projectId, data: { name: project.name, media_ids: merged } }, {
      onSuccess: () => {
        queryClient.invalidateQueries({ queryKey: getListProjectsQueryKey() });
        queryClient.invalidateQueries({ queryKey: getGetProjectQueryKey(projectId) });
        setSelected(new Set());
        toast({ description: `Added ${ids.length} file${ids.length === 1 ? "" : "s"} to ${project.name}` });
      },
      onError: () => toast({ variant: "destructive", description: "Could not add to project" }),
    });
  };

  const createProject = useCreateProject();
  const [newProjectIds, setNewProjectIds] = useState<string[] | null>(null);
  const [newProjectName, setNewProjectName] = useState("");
  const submitNewProject = (e: React.FormEvent) => {
    e.preventDefault();
    if (!newProjectName.trim() || !newProjectIds?.length) return;
    createProject.mutate({ data: { name: newProjectName.trim(), media_ids: newProjectIds } }, {
      onSuccess: (p) => {
        queryClient.invalidateQueries({ queryKey: getListProjectsQueryKey() });
        const n = newProjectIds.length;
        setNewProjectIds(null);
        setNewProjectName("");
        setSelected(new Set());
        toast({ description: `Created project ${p.name} with ${n} file${n === 1 ? "" : "s"}` });
        navigate(`/studio/${p.id}`);
      },
      onError: () => toast({ variant: "destructive", description: "Could not create project" }),
    });
  };

  const [newCollectionDraft, setNewCollectionDraft] = useState<Collection | null>(null);
  const manualCollections = (editorial.data?.collections ?? [])
    .filter((c) => c.kind === "manual")
    .sort((a, b) => a.name.localeCompare(b.name, undefined, { sensitivity: "base" }));

  const addToCollection = (assetId: string, col: Collection) => {
    const ids = dragIds(assetId);
    const fresh = ids.filter((id) => !containsItem(col.items, id, null, null));
    if (!fresh.length) {
      toast({ description: `Already in “${col.name}”.` });
      return;
    }
    const added = fresh.map((id) => ({ id: crypto.randomUUID(), media_id: id, start: null, end: null, note: "" }));
    editorialActions.saveCollection(
      col.id,
      collectionInput(col, { items: [...col.items, ...added] }),
      () => {
        setSelected(new Set());
        toast({ description: `Added ${fresh.length} item${fresh.length === 1 ? "" : "s"} to “${col.name}”.` });
      },
      `Couldn't add to “${col.name}”`,
    );
  };

  const openNewCollectionWith = (ids: string[]) => {
    setNewCollectionDraft({
      id: "",
      name: "",
      description: "",
      workspace_id: scopeWorkspace?.id ?? editorial.data?.me.workspace_id ?? null,
      kind: "manual",
      visibility: "team",
      rules: {},
      items: ids.map((id) => ({ id: crypto.randomUUID(), media_id: id, start: null, end: null, note: "" })),
      created_by: null,
    });
  };

  // Rubber-band (marquee) selection: click-drag on empty grid space selects
  // every card the rectangle touches. Shift/Ctrl keeps the existing selection.
  const gridRef = useRef<HTMLDivElement>(null);
  const [marquee, setMarquee] = useState<{ x1: number; y1: number; x2: number; y2: number } | null>(null);
  const onGridMouseDown = (e: React.MouseEvent) => {
    if (e.button !== 0) return;
    const t = e.target as HTMLElement;
    // Don't hijack clicks on cards (draggable), form controls, or menus.
    if (t.closest("[data-asset-id], button, input, select, a, textarea, [role='menu'], [role='menuitem'], th")) return;
    e.preventDefault();
    const scroller = gridRef.current;
    if (!scroller) return;
    const startX = e.clientX + scroller.scrollLeft;
    const startY = e.clientY + scroller.scrollTop;
    let lastClientX = e.clientX;
    let lastClientY = e.clientY;
    const base = e.shiftKey || e.ctrlKey || e.metaKey ? new Set(selected) : new Set<string>();
    let active = false;
    const updateSelection = (clientX: number, clientY: number) => {
      const currentX = clientX + scroller.scrollLeft;
      const currentY = clientY + scroller.scrollTop;
      if (!active && Math.abs(currentX - startX) + Math.abs(currentY - startY) < 5) return;
      active = true;
      const rect = {
        x1: Math.min(startX, currentX), y1: Math.min(startY, currentY),
        x2: Math.max(startX, currentX), y2: Math.max(startY, currentY),
      };
      const viewport = scroller.getBoundingClientRect();
      setMarquee({
        x1: Math.max(viewport.left, rect.x1 - scroller.scrollLeft),
        y1: Math.max(viewport.top, rect.y1 - scroller.scrollTop),
        x2: Math.min(viewport.right, rect.x2 - scroller.scrollLeft),
        y2: Math.min(viewport.bottom, rect.y2 - scroller.scrollTop),
      });
      const next = new Set(base);
      scroller.querySelectorAll<HTMLElement>("[data-asset-id]").forEach(el => {
        const r = el.getBoundingClientRect();
        const left = r.left + scroller.scrollLeft;
        const right = r.right + scroller.scrollLeft;
        const top = r.top + scroller.scrollTop;
        const bottom = r.bottom + scroller.scrollTop;
        if (left < rect.x2 && right > rect.x1 && top < rect.y2 && bottom > rect.y1) {
          next.add(el.dataset.assetId!);
        }
      });
      setSelected(next);
    };
    const onMove = (ev: MouseEvent) => {
      lastClientX = ev.clientX;
      lastClientY = ev.clientY;
      updateSelection(lastClientX, lastClientY);
    };
    const onScroll = () => updateSelection(lastClientX, lastClientY);
    const onUp = () => {
      window.removeEventListener("mousemove", onMove);
      window.removeEventListener("mouseup", onUp);
      scroller.removeEventListener("scroll", onScroll);
      setMarquee(null);
    };
    window.addEventListener("mousemove", onMove);
    window.addEventListener("mouseup", onUp);
    scroller.addEventListener("scroll", onScroll);
  };

  // Clickable column headers for the list view — first click applies the
  // column's natural direction, second click flips it.
  const sortHeader = (label: string, key: string, firstDir: "asc" | "desc") => {
    const active = sort === `${key}_asc` || sort === `${key}_desc`;
    const dir = sort === `${key}_asc` ? "asc" : "desc";
    const next = active ? (dir === "asc" ? `${key}_desc` : `${key}_asc`) : `${key}_${firstDir}`;
    return (
      <button
        type="button"
        className={`flex items-center gap-1 hover:text-foreground transition-colors ${active ? "text-foreground" : ""}`}
        onClick={() => { setSort(next); setPage(0); }}
      >
        {label}
        {active && (dir === "asc" ? <ChevronUp className="h-3 w-3" /> : <ChevronDown className="h-3 w-3" />)}
      </button>
    );
  };

  // Shared right-click menu content for an asset (grid card or list row).
  const assetMenu = (asset: MediaAsset) => {
    const count = selected.has(asset.id) ? selected.size : 1;
    return (
      <ContextMenuContent className="w-56">
        <ContextMenuItem onSelect={() => navigate(`/library/${asset.id}`)}>
          Open
        </ContextMenuItem>
        <ContextMenuItem onSelect={() => toggleSelected(asset.id)}>
          <CheckSquare className="h-4 w-4 mr-2" />
          {selected.has(asset.id) ? "Deselect" : "Select"}
        </ContextMenuItem>
        <ContextMenuSeparator />
        <ContextMenuSub>
          <ContextMenuSubTrigger>
            <Clapperboard className="h-4 w-4 mr-2" />
            Add to project{count > 1 ? ` (${count})` : ""}
          </ContextMenuSubTrigger>
          <ContextMenuSubContent className="w-56 max-h-72 overflow-y-auto">
            {(projects ?? []).filter(p => p.status !== "archived").length ? (
              (projects ?? []).filter(p => p.status !== "archived").map(p => (
                <ContextMenuItem key={p.id} onSelect={() => addToProject(asset.id, p.id)}>
                  {p.name}
                </ContextMenuItem>
              ))
            ) : (
              <ContextMenuItem disabled>No projects yet</ContextMenuItem>
            )}
          </ContextMenuSubContent>
        </ContextMenuSub>
        <ContextMenuItem onSelect={() => { setNewProjectName(""); setNewProjectIds(dragIds(asset.id)); }}>
          <Plus className="h-4 w-4 mr-2" />
          New project with selected{count > 1 ? ` (${count})` : ""}
        </ContextMenuItem>
        <ContextMenuSub>
          <ContextMenuSubTrigger>
            <Layers className="h-4 w-4 mr-2" />
            Add to collection{count > 1 ? ` (${count})` : ""}
          </ContextMenuSubTrigger>
          <ContextMenuSubContent className="w-56 max-h-72 overflow-y-auto">
            {manualCollections.length ? (
              manualCollections.map((c) => (
                <ContextMenuItem key={c.id} onSelect={() => addToCollection(asset.id, c)}>
                  <span className="truncate flex-1">{c.name}</span>
                  <span className="text-[10px] text-muted-foreground tabular-nums ml-2">{c.items.length}</span>
                </ContextMenuItem>
              ))
            ) : (
              <ContextMenuItem disabled>No manual collections yet</ContextMenuItem>
            )}
          </ContextMenuSubContent>
        </ContextMenuSub>
        <ContextMenuItem onSelect={() => openNewCollectionWith(dragIds(asset.id))}>
          <Plus className="h-4 w-4 mr-2" />
          New collection with selected{count > 1 ? ` (${count})` : ""}
        </ContextMenuItem>
        <ContextMenuSub>
          <ContextMenuSubTrigger>
            <FolderInput className="h-4 w-4 mr-2" />
            Move to folder{count > 1 ? ` (${count})` : ""}
          </ContextMenuSubTrigger>
          <ContextMenuSubContent className="w-56 max-h-72 overflow-y-auto">
            <ContextMenuItem onSelect={() => doMove(dragIds(asset.id), null, "the library root")}>
              Library root
            </ContextMenuItem>
            {flatTree().map(({ f, depth }) => (
              <ContextMenuItem key={f.id} onSelect={() => doMove(dragIds(asset.id), f.id, f.name)}>
                <span style={{ width: `${depth * 12}px` }} className="shrink-0" />
                <Folder className="h-4 w-4 mr-2" />
                <span className="truncate">{f.name}</span>
              </ContextMenuItem>
            ))}
          </ContextMenuSubContent>
        </ContextMenuSub>
        <ContextMenuSeparator />
        <ContextMenuItem
          disabled={createMediaReport.isPending}
          onSelect={() => runMediaReport(asset.id)}
        >
          <RefreshCw className="h-4 w-4 mr-2" />
          {createMediaReport.isPending
            ? "Queuing report..."
            : `Generate Re-Air Report${count > 1 ? ` (${count})` : ""}`}
        </ContextMenuItem>
        <ContextMenuItem onSelect={() => downloadAssets(dragIds(asset.id))}>
          <Download className="h-4 w-4 mr-2" />
          Download{count > 1 ? ` (${count})` : ""}
        </ContextMenuItem>
        <ContextMenuItem
          className="text-destructive focus:text-destructive"
          onSelect={() => setDeleteTarget(dragIds(asset.id))}
        >
          <Trash2 className="h-4 w-4 mr-2" />
          Delete{count > 1 ? ` (${count})` : ""}
        </ContextMenuItem>
      </ContextMenuContent>
    );
  };

  const ingest = useIngestMedia();
  const [ingestPath, setIngestPath] = useState("");
  const [ingestTitle, setIngestTitle] = useState("");
  const [ingestOpen, setIngestOpen] = useState(false);

  const handleIngest = (e: React.FormEvent) => {
    e.preventDefault();
    if (!ingestPath) return;
    ingest.mutate({ data: { file_path: ingestPath, title: ingestTitle || undefined } }, {
      onSuccess: () => {
        setIngestOpen(false);
        setIngestPath("");
        setIngestTitle("");
        queryClient.invalidateQueries({ queryKey: getListMediaQueryKey() });
      }
    });
  };

  const [uploadOpen, setUploadOpen] = useState(false);
  const [uploadFile, setUploadFile] = useState<File | null>(null);
  const [uploadTitle, setUploadTitle] = useState("");
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [dragActive, setDragActive] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [uploadProgress, setUploadProgress] = useState(0);
  const abortUploadRef = useRef<(() => void) | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const VIDEO_EXTENSIONS = [".mp4", ".mov", ".mkv", ".avi", ".mxf", ".ts", ".m2ts", ".wmv", ".flv", ".webm"];

  const pickFile = (file: File | undefined | null) => {
    if (!file) return;
    const ext = file.name.slice(file.name.lastIndexOf(".")).toLowerCase();
    if (!VIDEO_EXTENSIONS.includes(ext)) {
      setUploadError(`Unsupported file type: ${ext || "unknown"}`);
      setUploadFile(null);
      return;
    }
    setUploadError(null);
    setUploadFile(file);
  };

  const resetUpload = () => {
    abortUploadRef.current?.();
    abortUploadRef.current = null;
    setUploadFile(null);
    setUploadTitle("");
    setUploadError(null);
    setDragActive(false);
    setUploading(false);
    setUploadProgress(0);
  };

  const handleUpload = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!uploadFile || uploading) return;
    setUploadError(null);
    setUploading(true);
    setUploadProgress(0);
    const { promise, abort } = uploadFileWithProgress(uploadFile, uploadTitle || undefined, setUploadProgress);
    abortUploadRef.current = abort;
    try {
      await promise;
      abortUploadRef.current = null;
      setUploadOpen(false);
      resetUpload();
      queryClient.invalidateQueries({ queryKey: getListMediaQueryKey() });
    } catch (err) {
      abortUploadRef.current = null;
      setUploading(false);
      if (err instanceof Error && err.message === "Upload cancelled") return;
      setUploadError("Upload failed. Check the file and try again.");
    }
  };

  const [linkOpen, setLinkOpen] = useState(false);
  const [linkUrl, setLinkUrl] = useState("");
  const [linkTitle, setLinkTitle] = useState("");
  const [linkError, setLinkError] = useState<string | null>(null);
  const importLink = useImportMediaFromLink();

  const handleLinkImport = (e: React.FormEvent) => {
    e.preventDefault();
    const url = linkUrl.trim();
    if (!url) return;
    if (!/^https?:\/\/\S+$/.test(url)) {
      setLinkError("Enter a valid http(s) link.");
      return;
    }
    setLinkError(null);
    importLink.mutate({ data: { url, title: linkTitle || undefined } }, {
      onSuccess: () => {
        setLinkOpen(false);
        setLinkUrl("");
        setLinkTitle("");
        queryClient.invalidateQueries({ queryKey: getListMediaQueryKey() });
      },
      onError: () => setLinkError("Import failed — make sure the link is public and points to a video or folder."),
    });
  };

  const formatSize = (bytes: number) => {
    if (bytes >= 1024 ** 3) return `${(bytes / 1024 ** 3).toFixed(2)} GB`;
    if (bytes >= 1024 ** 2) return `${(bytes / 1024 ** 2).toFixed(1)} MB`;
    return `${(bytes / 1024).toFixed(0)} KB`;
  };

  return (
    <div className="flex-1 flex flex-col md:flex-row overflow-hidden relative">
      {/* ── Folder browser sidebar ── */}
      {foldersVisible && <aside id="library-folders" className="w-full max-h-44 md:max-h-none md:w-60 shrink-0 border-b md:border-b-0 md:border-r border-border flex flex-col overflow-hidden">
        <div className="flex items-center justify-between px-3 h-12 border-b border-border shrink-0">
          <span className="text-xs font-semibold uppercase tracking-wider text-muted-foreground">Folders</span>
          <div className="flex items-center gap-1">
          <button type="button" onClick={toggleFolders}
            className="h-6 px-1.5 flex items-center gap-1 rounded text-xs text-muted-foreground hover:text-foreground hover:bg-muted"
            aria-label="Hide folders" title="Hide folders" aria-controls="library-folders" aria-expanded={foldersVisible}
            data-testid="button-hide-folders">
            <PanelLeftClose className="h-4 w-4" /> Hide folders
          </button>
          <button
            type="button"
            onClick={() => { setNewFolderParent(null); setNewFolderOpen(true); }}
            className="h-6 w-6 flex items-center justify-center rounded text-muted-foreground hover:text-foreground hover:bg-muted"
            title="New folder"
          >
            <FolderPlus className="h-4 w-4" />
          </button>
          </div>
        </div>
        <div className="library-scroll flex-1 overflow-y-auto p-2 space-y-0.5">
          <div
            onClick={() => { setFolderFilter(""); setPage(0); }}
            className={`flex items-center gap-1.5 h-7 px-1.5 rounded-md text-sm cursor-pointer select-none transition-colors ${folderFilter === "" ? "bg-secondary text-foreground" : "text-muted-foreground hover:text-foreground hover:bg-muted/50"} ${dropTarget === "all" ? "ring-1 ring-primary bg-primary/10" : ""}`}
            {...folderDragProps(null, "the library root", "all")}
          >
            <LibraryIcon className="h-4 w-4 shrink-0" />
            <span className="flex-1">All Media</span>
            <span className="text-[11px] text-muted-foreground tabular-nums">{folderFilter === "" && !librarySearch.active ? total : ""}</span>
          </div>
          <div
            onClick={() => { setFolderFilter("root"); setPage(0); }}
            className={`flex items-center gap-1.5 h-7 px-1.5 rounded-md text-sm cursor-pointer select-none transition-colors ${folderFilter === "root" ? "bg-secondary text-foreground" : "text-muted-foreground hover:text-foreground hover:bg-muted/50"} ${dropTarget === "root" ? "ring-1 ring-primary bg-primary/10" : ""}`}
            {...folderDragProps(null, "the library root", "root")}
          >
            <Inbox className="h-4 w-4 shrink-0" />
            <span className="flex-1">Unfiled</span>
          </div>
          <div className="pt-2 mt-1 border-t border-border/60">
            {childrenOf(null).map(f => renderFolderNode(f, 0))}
            {!childrenOf(null).length && (
              <p className="text-xs text-muted-foreground px-1.5 py-2">No folders yet — create one, then drag files onto it.</p>
            )}
          </div>
        </div>
        {selected.size > 0 && (
          <div className="border-t border-border p-2 flex items-center justify-between shrink-0">
            <span className="text-xs text-muted-foreground">{selected.size} selected</span>
            <Button variant="ghost" size="sm" className="h-6 px-2 text-xs" onClick={() => setSelected(new Set())}>
              Clear
            </Button>
          </div>
        )}
      </aside>}

      <div ref={gridRef} onMouseDown={onGridMouseDown} data-testid="library-scroll" className="library-scroll @container flex-1 px-4 py-5 sm:px-6 lg:px-8 lg:py-7 overflow-y-auto overflow-x-hidden flex flex-col min-w-0">
      <div className="mb-6 flex flex-col gap-3" data-testid="library-toolbar">
        <ScopeBar workspace={scopeWorkspace} collection={scopeCollection}
          workspaceId={scope.workspaceId} collectionId={scope.collectionId} onChange={setScope} explicitAllHint={explicitAll}
          scopedCount={scoped && !searching && !showSources && data ? total : null} />
        {scopeDropped && (
          <p className="text-[11px] text-amber-300 -mt-1" data-testid="text-scope-dropped">
            The selected {rawScope.collectionId && !scope.collectionId ? "collection" : "workspace"} no longer exists or isn't shared with you — showing {scope.workspaceId ? scopeWorkspace?.name : "All Library"}.
          </p>
        )}
        <div className="flex items-center justify-between gap-3 min-w-0">
          <div className="min-w-0 flex items-center gap-2">
            {!foldersVisible && <Button variant="outline" size="sm" className="h-9 gap-1.5 shrink-0"
              onClick={toggleFolders} aria-label="Show folders" aria-controls="library-folders"
              aria-expanded={foldersVisible} data-testid="button-show-folders">
              <PanelLeftOpen className="h-4 w-4" /> <span className="hidden sm:inline">Show folders</span>
            </Button>}
            <div className="min-w-0">
            <h1 className="text-2xl @3xl:text-3xl font-bold tracking-tight truncate">Media Library</h1>
            <p className="text-xs text-muted-foreground tabular-nums mt-0.5">
              {searching
                ? <>Searching for <span className="text-foreground" data-testid="text-applied-search">&ldquo;{searchQuery}&rdquo;</span> in {SEARCH_SCOPES.find(s => s.value === searchScope)?.label.toLowerCase()}{scoped ? <> within {scopeCollection?.kind === "manual" ? "assets in " : ""}<span className="text-foreground">{scopeLabel}</span></> : null}{folderFilter || personFilter || topicFilter || role || statusFilter || mediaType !== "all" ? " · filtered" : ""}</>
                : showSources ? "Latest assistant answer · sources from the entire archive"
                : isLoading || !scopeReady ? "Loading..." : `${total.toLocaleString()} item${total === 1 ? "" : "s"}${scoped ? ` in ${scopeLabel}` : ""}`}
              {selected.size > 0 && <span className="text-primary"> · {selected.size} selected</span>}
            </p>
            </div>
          </div>
          <div className="flex items-center gap-2 shrink-0">
            {(selected.size > 0 || Object.keys(selectedMoments).length > 0) && (
              <AddToCollectionMenu label="Collect" className="h-9" getEntries={() => [
                ...Array.from(selected).map(id => ({ media_id: id, start: null, end: null })),
                ...Object.values(selectedMoments).map(r => ({ media_id: r.media_id, start: r.start_time, end: r.end_time, note: r.snippet ?? "" })),
              ]} />
            )}
            <Button
              variant={askOpen ? "secondary" : "outline"}
              size="sm"
              className={`h-9 gap-2 ${askOpen ? "" : "border-primary/40 text-primary hover:bg-primary/10"}`}
              onClick={() => setAskOpen(!askOpen)}
              title="Ask questions across your whole archive"
              aria-label={askOpen ? "Hide assistant" : "Ask the archive"}
              data-testid="button-toggle-ask-archive"
            >
              <Sparkles className="h-4 w-4" />
              <span className="hidden @xl:inline">{askOpen ? "Hide assistant" : "Ask the archive"}</span>
            </Button>
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button size="sm" className="h-9 gap-1.5" data-testid="button-add-media" aria-label="Add media">
                  <Plus className="h-4 w-4" />
                  <span className="hidden @xl:inline">Add media</span>
                  <ChevronDown className="h-3.5 w-3.5 opacity-70" />
                </Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end" className="w-56">
                <DropdownMenuItem data-testid="menu-upload-file" onSelect={() => setUploadOpen(true)}>
                  <Upload className="h-4 w-4 mr-2" />
                  <div className="flex flex-col"><span>Upload file</span><span className="text-[11px] text-muted-foreground">From this computer</span></div>
                </DropdownMenuItem>
                <DropdownMenuItem data-testid="menu-import-link" onSelect={() => setLinkOpen(true)}>
                  <Link2 className="h-4 w-4 mr-2" />
                  <div className="flex flex-col"><span>Import link</span><span className="text-[11px] text-muted-foreground">Dropbox file or folder</span></div>
                </DropdownMenuItem>
                <DropdownMenuItem data-testid="menu-ingest-file" onSelect={() => setIngestOpen(true)}>
                  <HardDrive className="h-4 w-4 mr-2" />
                  <div className="flex flex-col"><span>Ingest file</span><span className="text-[11px] text-muted-foreground">Server file path</span></div>
                </DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2 min-w-0">
          <div className="relative w-full min-w-0 @3xl:w-auto @3xl:flex-1">
            <Search className="h-4 w-4 absolute left-3 top-1/2 -translate-y-1/2 text-muted-foreground z-10 pointer-events-none" />
            <VoiceInput
              wrapperClassName="w-full"
              value={searchInput}
              onChange={e => {
                setSearchInput(e.target.value);
                if (!e.target.value.trim() && searchQuery) commitSearch("", searchScope, true);
              }}
              onKeyDown={e => {
                if (e.key === "Enter") { e.preventDefault(); if (searchInput.trim().length >= MIN_QUERY) commitSearch(searchInput); }
                if (e.key === "Escape" && searchInput) { setSearchInput(""); commitSearch(""); }
              }}
              placeholder='Search filenames, what was said, what is on screen, who appears. Enter to search'
              aria-label="Search the library"
              className="h-9 w-full pl-9 bg-card/60"
              data-testid="input-library-search"
            />
          </div>
          {(searchInput || searchQuery) && (
            <Button variant="ghost" size="icon" className="h-9 w-9 shrink-0" aria-label="Clear search" title="Clear search and return to browsing"
              data-testid="button-clear-search" onClick={() => { setSearchInput(""); commitSearch(""); }}>
              <X className="h-4 w-4" />
            </Button>
          )}
          <Button size="sm" className="h-9 shrink-0" data-testid="button-run-search"
            disabled={searchInput.trim().length < MIN_QUERY || (!draftDiffers && librarySearch.loading)}
            onClick={() => (draftDiffers ? commitSearch(searchInput) : librarySearch.retry())}
            title={draftDiffers ? "Run this search" : "Search again"}>
            {librarySearch.loading && !draftDiffers ? <Loader2 className="h-4 w-4 animate-spin" /> : "Search"}
          </Button>
          {searching && <SaveSearchButton query={searchQuery} scope={searchScope} />}
          <Popover>
            <PopoverTrigger asChild>
              <Button variant="outline" size="sm" className="h-9 gap-2 shrink-0 bg-card/60 border-border hover:border-muted-foreground/40" data-testid="button-library-filters" aria-label="Sort and filter">
                <SlidersHorizontal className="h-4 w-4" />
                <span className="hidden @2xl:inline">Filters</span>
                {activeFilterCount > 0 && (
                  <span className="h-4 min-w-4 px-1 rounded-full bg-primary text-primary-foreground text-[10px] leading-4 tabular-nums">{activeFilterCount}</span>
                )}
              </Button>
            </PopoverTrigger>
            <PopoverContent align="end" className="w-64 p-3 space-y-3">
              {searching ? (
                <p className="text-[11px] text-muted-foreground" data-testid="text-search-ranked">Search results are ranked by relevance. Sorting returns when you clear the search.</p>
              ) : <label className="block space-y-1">
                <span className="text-[11px] font-medium uppercase tracking-wider text-muted-foreground">Sort</span>
                <select
                  aria-label="Sort"
                  data-testid="select-sort"
                  value={sort}
                  onChange={e => { setSort(e.target.value); setPage(0); }}
                  className="h-8 w-full px-2 rounded-md border border-input bg-background text-sm"
                >
                  <option value="air_date_desc">Newest air date first</option>
                  <option value="air_date_asc">Oldest air date first</option>
                  <option value="aired_first">Aired first</option>
                  <option value="not_aired_first">Not aired first</option>
                  <option value="name_asc">Name A–Z</option>
                  <option value="name_desc">Name Z–A</option>
                  <option value="duration_desc">Longest first</option>
                  <option value="duration_asc">Shortest first</option>
                  <option value="size_desc">Largest first</option>
                  <option value="size_asc">Smallest first</option>
                </select>
                <span className="block text-xs text-muted-foreground">Newest and oldest use original air date. Not aired first prioritizes scheduled or confirmed unaired episodes, not missing dates.</span>
              </label>}
              <label className="block space-y-1">
                <span className="text-[11px] font-medium uppercase tracking-wider text-muted-foreground">Editorial role</span>
                <select aria-label="Editorial role" data-testid="select-editorial-role" value={role} onChange={e => { setRole(e.target.value as typeof role); setPage(0); }} className="h-8 w-full px-2 rounded-md border border-input bg-background text-sm">
                  <option value="">All assets</option>
                  {Object.entries(roleLabels).map(([value,label]) => <option key={value} value={value}>{label}</option>)}
                </select>
              </label>
              <label className="block space-y-1">
                <span className="text-[11px] font-medium uppercase tracking-wider text-muted-foreground">Status</span>
                <select
                  aria-label="Status"
                  data-testid="select-status"
                  value={statusFilter}
                  onChange={e => { setStatusFilter(e.target.value); setPage(0); }}
                  className="h-8 w-full px-2 rounded-md border border-input bg-background text-sm"
                >
                  <option value="">All statuses</option>
                  <option value="ready">Ready</option>
                  <option value="processing">Processing</option>
                  <option value="pending">Pending</option>
                  <option value="error">Error</option>
                </select>
              </label>
              <label className="block space-y-1">
                <span className="text-[11px] font-medium uppercase tracking-wider text-muted-foreground">Media type</span>
                <select
                  aria-label="Media type"
                  data-testid="select-media-type"
                  value={mediaType}
                  onChange={e => {
                    const value = e.target.value as typeof mediaType;
                    setMediaType(value); setPage(0); setSelected(new Set());
                    saveLibraryPreference("library-media-type", value);
                  }}
                  className="h-8 w-full px-2 rounded-md border border-input bg-background text-sm"
                >
                  <option value="all">All media</option>
                  <option value="hide_images">Hide images</option>
                  <option value="images">Images only</option>
                </select>
              </label>
              {activeFilterCount > 0 && (
                <Button
                  variant="ghost" size="sm" className="w-full h-8 text-muted-foreground"
                  data-testid="button-reset-filters"
                  onClick={() => {
                    setSort("air_date_desc"); setStatusFilter(""); setRole(""); setMediaType("all"); setPage(0);
                    saveLibraryPreference("library-media-type", "all");
                  }}
                >
                  Reset
                </Button>
              )}
            </PopoverContent>
          </Popover>
          <Popover>
            <PopoverTrigger asChild>
              <Button variant="outline" size="sm" className="h-9 gap-2 shrink-0 bg-card/60 border-border hover:border-muted-foreground/40" data-testid="button-library-view" aria-label="View options">
                {view === "grid" ? <LayoutGrid className="h-4 w-4" /> : <List className="h-4 w-4" />}
                <span className="hidden @2xl:inline">View</span>
              </Button>
            </PopoverTrigger>
            <PopoverContent align="end" className="w-56 p-3 space-y-3">
              <div className="space-y-1">
                <span className="text-[11px] font-medium uppercase tracking-wider text-muted-foreground">Layout</span>
                <div className="grid grid-cols-2 rounded-md border border-input overflow-hidden">
                  <button
                    type="button"
                    onClick={() => setViewPersist("grid")}
                    data-testid="button-view-grid"
                    aria-pressed={view === "grid"}
                    className={`h-8 flex items-center justify-center gap-1.5 text-sm ${view === "grid" ? "bg-secondary text-foreground" : "text-muted-foreground hover:text-foreground"}`}
                    title="Grid view"
                  >
                    <LayoutGrid className="h-4 w-4" /> Grid
                  </button>
                  <button
                    type="button"
                    onClick={() => setViewPersist("list")}
                    data-testid="button-view-list"
                    aria-pressed={view === "list"}
                    className={`h-8 flex items-center justify-center gap-1.5 text-sm border-l border-input ${view === "list" ? "bg-secondary text-foreground" : "text-muted-foreground hover:text-foreground"}`}
                    title="List view"
                  >
                    <List className="h-4 w-4" /> List
                  </button>
                </div>
              </div>
              {view === "grid" && (
                <div className="space-y-1">
                  <span className="text-[11px] font-medium uppercase tracking-wider text-muted-foreground">Card size</span>
                  <div className="grid grid-cols-3 rounded-md border border-input overflow-hidden" role="group" aria-label="Card size">
                    {(["small", "medium", "large"] as const).map((sz, i) => (
                      <button
                        key={sz}
                        type="button"
                        data-testid={`button-card-size-${sz}`}
                        aria-pressed={cardSize === sz}
                        onClick={() => { setCardSize(sz); saveLibraryPreference("library-card-size", sz); }}
                        className={`h-8 text-xs capitalize ${i ? "border-l border-input" : ""} ${cardSize === sz ? "bg-secondary text-foreground" : "text-muted-foreground hover:text-foreground"}`}
                      >
                        {sz === "small" ? "S" : sz === "medium" ? "M" : "L"}
                      </button>
                    ))}
                  </div>
                </div>
              )}
            </PopoverContent>
          </Popover>
          <Button
            type="button"
            variant="outline"
            size="sm"
            className="h-9 gap-2 shrink-0 bg-card/60 border-border hover:border-muted-foreground/40"
            disabled={searching || showSources ? !searchAssetIds.length : !data?.items.length}
            data-testid="button-select-page"
            aria-label={searching || showSources ? `Select results (${searchAssetIds.length})` : `Select page (${data?.items.length ?? 0})`}
            title={searching || showSources ? `Select all ${searchAssetIds.length} matching assets` : `Select all ${data?.items.length ?? 0} on this page`}
            onClick={() => setSelected(new Set(searching || showSources ? searchAssetIds : data?.items.map(asset => asset.id) ?? []))}
          >
            <CheckSquare className="h-4 w-4" />
            <span className="hidden @3xl:inline">{searching || showSources ? `Select results (${searchAssetIds.length})` : `Select page (${data?.items.length ?? 0})`}</span>
          </Button>
          <Dialog open={uploadOpen} onOpenChange={(open) => { setUploadOpen(open); if (!open) resetUpload(); }}>
            <DialogContent>
              <DialogHeader>
                <DialogTitle>Upload Media</DialogTitle>
              </DialogHeader>
              <form onSubmit={handleUpload} className="space-y-4 pt-4">
                <div
                  className={`border-2 border-dashed rounded-md p-8 text-center cursor-pointer transition-colors ${dragActive ? "border-primary bg-primary/5" : "border-border hover:border-primary/50"}`}
                  onClick={() => fileInputRef.current?.click()}
                  onDragOver={(e) => { e.preventDefault(); setDragActive(true); }}
                  onDragLeave={() => setDragActive(false)}
                  onDrop={(e) => { e.preventDefault(); setDragActive(false); pickFile(e.dataTransfer.files?.[0]); }}
                >
                  <input
                    ref={fileInputRef}
                    type="file"
                    accept={VIDEO_EXTENSIONS.join(",")}
                    className="hidden"
                    onChange={(e) => pickFile(e.target.files?.[0])}
                  />
                  {uploadFile ? (
                    <div className="space-y-1">
                      <Film className="h-8 w-8 mx-auto text-primary" />
                      <p className="text-sm font-medium break-all">{uploadFile.name}</p>
                      <p className="text-xs text-muted-foreground">{formatSize(uploadFile.size)}</p>
                    </div>
                  ) : (
                    <div className="space-y-1">
                      <Upload className="h-8 w-8 mx-auto text-muted-foreground" />
                      <p className="text-sm">Drag & drop a video file here, or click to browse</p>
                      <p className="text-xs text-muted-foreground">MP4, MOV, MKV, AVI, MXF and more</p>
                    </div>
                  )}
                </div>
                <div className="space-y-2">
                  <label className="text-sm font-medium">Title (Optional)</label>
                  <Input
                    value={uploadTitle}
                    onChange={e => setUploadTitle(e.target.value)}
                    placeholder="Interview setup"
                  />
                </div>
                {uploadError && <p className="text-sm text-destructive">{uploadError}</p>}
                {uploading && (
                  <div className="space-y-1.5">
                    <Progress value={uploadProgress} />
                    <div className="flex justify-between text-xs text-muted-foreground">
                      <span>
                        {uploadProgress < 100
                          ? `Uploading... ${uploadFile ? formatSize(uploadFile.size * uploadProgress / 100) : ""} of ${uploadFile ? formatSize(uploadFile.size) : ""}`
                          : "Processing upload on server..."}
                      </span>
                      <span className="tabular-nums font-medium">{uploadProgress}%</span>
                    </div>
                  </div>
                )}
                <Button type="submit" className="w-full" disabled={!uploadFile || uploading}>
                  {uploading ? (uploadProgress < 100 ? `Uploading... ${uploadProgress}%` : "Finalizing...") : "Upload & Process"}
                </Button>
              </form>
            </DialogContent>
          </Dialog>
          <Dialog open={linkOpen} onOpenChange={(open) => { setLinkOpen(open); if (!open) { setLinkUrl(""); setLinkTitle(""); setLinkError(null); } }}>
            <DialogContent>
              <DialogHeader>
                <DialogTitle>Import from Link</DialogTitle>
              </DialogHeader>
              <form onSubmit={handleLinkImport} className="space-y-4 pt-4">
                <div className="space-y-2">
                  <label className="text-sm font-medium">Shared Link</label>
                  <Input
                    value={linkUrl}
                    onChange={e => setLinkUrl(e.target.value)}
                    placeholder="https://www.dropbox.com/scl/fi/..."
                    required
                  />
                  <p className="text-xs text-muted-foreground">
                    Paste a public Dropbox link to a video file or a folder of videos — the server downloads it in the background and processes it like any other upload. Folder links import every video inside.
                  </p>
                </div>
                <div className="space-y-2">
                  <label className="text-sm font-medium">Title (Optional)</label>
                  <Input
                    value={linkTitle}
                    onChange={e => setLinkTitle(e.target.value)}
                    placeholder="Interview setup"
                  />
                </div>
                {linkError && <p className="text-sm text-destructive">{linkError}</p>}
                <Button type="submit" className="w-full" disabled={!linkUrl.trim() || importLink.isPending}>
                  {importLink.isPending ? "Queuing download..." : "Import & Process"}
                </Button>
              </form>
            </DialogContent>
          </Dialog>
          <Dialog open={ingestOpen} onOpenChange={setIngestOpen}>
            <DialogContent>
              <DialogHeader>
                <DialogTitle>Ingest Media</DialogTitle>
              </DialogHeader>
              <form onSubmit={handleIngest} className="space-y-4 pt-4">
                <div className="space-y-2">
                  <label className="text-sm font-medium">Absolute File Path</label>
                  <Input 
                    value={ingestPath} 
                    onChange={e => setIngestPath(e.target.value)}
                    placeholder="/data/media/video.mp4"
                    required
                  />
                </div>
                <div className="space-y-2">
                  <label className="text-sm font-medium">Title (Optional)</label>
                  <Input 
                    value={ingestTitle} 
                    onChange={e => setIngestTitle(e.target.value)}
                    placeholder="Interview setup"
                  />
                </div>
                <Button type="submit" className="w-full" disabled={ingest.isPending}>
                  {ingest.isPending ? "Ingesting..." : "Start Ingest"}
                </Button>
              </form>
            </DialogContent>
          </Dialog>
        </div>
      </div>

      {mediaReportId && mediaReport && (
        <div
          data-testid="media-report-banner"
          className={`mb-5 rounded-md border p-4 ${
            mediaReport.status === "error" || mediaReport.status === "cancelled"
              ? "border-destructive/50 bg-destructive/5"
              : "border-primary/30 bg-primary/5"
          }`}
          role="status"
          aria-live="polite"
        >
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="min-w-0">
              <div className="flex items-center gap-2 text-sm font-medium">
                {mediaReport.status === "pending" || mediaReport.status === "running" ? (
                  <Loader2 className="h-4 w-4 animate-spin text-primary" />
                ) : (
                  <RefreshCw className="h-4 w-4 text-primary" />
                )}
                {mediaReport.publish_status === "posting"
                  ? "Posting Re-Air Report"
                  : mediaReport.status === "success"
                  ? "Re-Air Report ready"
                  : mediaReport.status === "error" || mediaReport.status === "cancelled"
                    ? "Re-Air Report didn't finish"
                    : "Generating Re-Air Report"}
              </div>
              <p className="mt-1 text-xs text-muted-foreground">
                {mediaReport.status === "success"
                  ? mediaReport.failed_assets
                    ? `${mediaReport.processed_assets} of ${mediaReport.total_assets} rows exported; ${mediaReport.failed_assets} use available metadata because transcript analysis was unavailable.`
                    : `${mediaReport.processed_assets} of ${mediaReport.total_assets} rows are ready.`
                  : mediaReport.status === "error" || mediaReport.status === "cancelled"
                    ? mediaReport.error_message || "No CSV was created."
                    : `${mediaReport.processed_assets} of ${mediaReport.total_assets} media items completed.`}
              </p>
              {mediaReport.publish_status === "success" && (
                <p className="mt-1 text-xs text-emerald-500">
                  Posted to re-air management
                  {mediaReport.published_name ? ` as ${mediaReport.published_name}` : ""}
                  {mediaReport.published_clip_count != null ? ` (${mediaReport.published_clip_count} clips)` : ""}.
                </p>
              )}
              {mediaReport.publish_status === "error" && (
                <p className="mt-1 text-xs text-destructive">
                  Automatic post failed: {mediaReport.publish_error || "Unknown error"}. The CSV remains available below.
                </p>
              )}
              {mediaReport.publish_status === "posting" && (
                <p className="mt-1 text-xs text-muted-foreground">
                  Sending the completed CSV to re-air management.
                </p>
              )}
            </div>
            <div className="flex items-center gap-2">
            {mediaReport.status === "success" && mediaReport.download_url && (
              <Button size="sm" onClick={() => downloadMediaReport(mediaReport.id)} className="gap-2">
                <Download className="h-4 w-4" />
                Download CSV
              </Button>
            )}
              <Button variant="ghost" size="icon" className="h-8 w-8 shrink-0"
                onClick={dismissMediaReport} aria-label="Dismiss report notification"
                title="Dismiss notification (does not cancel or delete the report)"
                data-testid="button-dismiss-media-report">
                <X className="h-4 w-4" />
              </Button>
            </div>
          </div>
          {(mediaReport.status === "pending" || mediaReport.status === "running") && (
            <div className="mt-3 space-y-1.5">
              <Progress value={mediaReport.progress} />
              <div className="flex justify-between text-xs text-muted-foreground">
                <span>Transcript-backed analysis in progress</span>
                <span className="tabular-nums">{Math.round(mediaReport.progress)}%</span>
              </div>
            </div>
          )}
        </div>
      )}
      {mediaReportId && mediaReportLoadError && !mediaReport && (
        <div className="mb-5 flex items-center justify-between gap-3 text-sm text-destructive">
          <p>The report status could not be loaded.</p>
          <Button variant="ghost" size="icon" onClick={dismissMediaReport}
            aria-label="Dismiss report notification" data-testid="button-dismiss-media-report">
            <X className="h-4 w-4" />
          </Button>
        </div>
      )}

      <Dialog open={newFolderOpen} onOpenChange={(open) => { setNewFolderOpen(open); if (!open) { setNewFolderName(""); setNewFolderParent(null); } }}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{newFolderParent ? `New subfolder in ${newFolderParent.name}` : "New Folder"}</DialogTitle>
          </DialogHeader>
          <form onSubmit={handleCreateFolder} className="space-y-4 pt-4">
            <Input
              value={newFolderName}
              onChange={e => setNewFolderName(e.target.value)}
              placeholder="Folder name"
              autoFocus
              maxLength={120}
            />
            <Button type="submit" className="w-full" disabled={!newFolderName.trim() || createFolder.isPending}>
              {createFolder.isPending ? "Creating..." : "Create Folder"}
            </Button>
          </form>
        </DialogContent>
      </Dialog>

      <Dialog open={!!renameTarget} onOpenChange={(open) => { if (!open) setRenameTarget(null); }}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Rename Folder</DialogTitle>
          </DialogHeader>
          <form onSubmit={handleRenameFolder} className="space-y-4 pt-4">
            <Input
              value={renameTarget?.name ?? ""}
              onChange={e => setRenameTarget(t => (t ? { ...t, name: e.target.value } : t))}
              placeholder="Folder name"
              autoFocus
              maxLength={120}
            />
            <Button type="submit" className="w-full" disabled={!renameTarget?.name.trim() || updateFolder.isPending}>
              {updateFolder.isPending ? "Renaming..." : "Rename"}
            </Button>
          </form>
        </DialogContent>
      </Dialog>

      <Dialog open={!!deleteTarget} onOpenChange={(open) => { if (!open) setDeleteTarget(null); }}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Delete {deleteTarget?.length === 1 ? "this file" : `${deleteTarget?.length ?? 0} files`}?</DialogTitle>
          </DialogHeader>
          <p className="text-sm text-muted-foreground">
            This removes the {deleteTarget?.length === 1 ? "file" : "files"} from the library along with transcripts, scenes, and search index entries. Uploaded files are deleted from disk; watched-folder source files are never touched.
          </p>
          <div className="flex justify-end gap-2 pt-2">
            <Button variant="outline" onClick={() => setDeleteTarget(null)}>Cancel</Button>
            <Button variant="destructive" onClick={confirmDelete} disabled={deleteMedia.isPending}>
              {deleteMedia.isPending ? "Deleting..." : "Delete"}
            </Button>
          </div>
        </DialogContent>
      </Dialog>

      <div className="mb-3 -mt-3 flex flex-col gap-2 min-w-0">
        <div role="radiogroup" aria-label="Search in" data-testid="search-scope-tabs"
          className="flex items-center gap-1 overflow-x-auto no-scrollbar min-w-0 -mx-1 px-1 py-0.5">
          <span className="text-[11px] uppercase tracking-wider text-muted-foreground mr-1 shrink-0">Search in</span>
          {SEARCH_SCOPES.map(sc => {
            const on = draftScope === sc.value;
            return (
              <button key={sc.value} type="button" role="radio" aria-checked={on} title={sc.hint}
                data-testid={`scope-tab-${sc.value}`} onClick={() => pickScope(sc.value)}
                className={`h-7 px-2.5 rounded-full text-xs shrink-0 border transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring ${on ? "bg-primary text-primary-foreground border-primary" : "border-border text-muted-foreground hover:text-foreground hover:border-muted-foreground/50"}`}>
                {sc.label}
              </button>
            );
          })}
        </div>
        {(role || statusFilter || mediaType !== "all" || folderFilter || personFilter || topicFilter) && (
          <div className="flex items-center gap-1.5 flex-wrap text-xs" data-testid="active-filters">
            <span className="text-[11px] uppercase tracking-wider text-muted-foreground mr-0.5">Filtered by</span>
            {([
              folderFilter && { k: "folder", label: `Folder: ${folderFilter === "root" ? "Unfiled" : (folders ?? []).find(f => f.id === folderFilter)?.name ?? "folder"}`, clear: () => setFolderFilter("") },
              personFilter && { k: "person", label: `Person: ${personName || "selected"}`, clear: () => clearUrlParams("person", "person_name") },
              topicFilter && { k: "topic", label: `Topic: ${topicLabel}`, clear: () => clearUrlParams("topic", "topic_label") },
              role && { k: "role", label: roleLabels[role], clear: () => { setRole(""); setPage(0); } },
              statusFilter && { k: "status", label: `Status: ${statusFilter}`, clear: () => { setStatusFilter(""); setPage(0); } },
              mediaType !== "all" && { k: "media", label: mediaType === "images" ? "Images only" : "Hide images", clear: () => { setMediaType("all"); saveLibraryPreference("library-media-type", "all"); setPage(0); } },
            ].filter(Boolean) as { k: string; label: string; clear: () => void }[]).map(f => (
              <span key={f.k} className="inline-flex items-center gap-1 h-6 pl-2 pr-1 rounded-full border border-primary/40 bg-primary/5 max-w-[16rem]" data-testid={`chip-filter-${f.k}`}>
                <span className="truncate">{f.label}</span>
                <button type="button" onClick={f.clear} aria-label={`Remove filter ${f.label}`} className="rounded-full p-0.5 hover:text-destructive"><X className="h-3 w-3" /></button>
              </span>
            ))}
            <button type="button" data-testid="button-clear-all-filters" className="text-muted-foreground hover:text-foreground underline underline-offset-2 ml-1"
              onClick={() => {
                setStatusFilter(""); setRole(""); setMediaType("all"); saveLibraryPreference("library-media-type", "all"); setPage(0);
                clearUrlParams("folder", "person", "person_name", "topic", "topic_label");
              }}>Clear all</button>
          </div>
        )}
      </div>
      {scopeCollection && !searching && !showSources && (
        <CollectionSelects collection={scopeCollection}
          onPlay={(it, filename) => setPlayerClip({ media_id: it.media_id, start_time: it.start ?? 0, end_time: it.end ?? 0, label: it.note || undefined, filename })} />
      )}
      <div className="mb-4">
        <SearchShelf onRun={(q, sc) => { setSearchInput(q); commitSearch(q, sc); }} onPlay={setPlayerClip} />
      </div>
      {scopeBlocked ? (
        <div className="rounded-lg border border-destructive/40 bg-destructive/5 px-5 py-8 text-center space-y-3" data-testid="library-scope-blocked">
          <p className="text-sm font-medium">Your workspace scope couldn't be loaded.</p>
          <p className="text-xs text-muted-foreground">Nothing is shown until it resolves, so you don't mistake the full archive for your workspace.</p>
          <div className="flex justify-center gap-2">
            <Button size="sm" variant="outline" onClick={() => editorial.refetch()} data-testid="button-scope-retry"><RefreshCw className="h-3.5 w-3.5 mr-1.5" /> Retry</Button>
            <Button size="sm" onClick={() => setScope(null, null)} data-testid="button-scope-all-library"><LibraryIcon className="h-3.5 w-3.5 mr-1.5" /> Browse All Library</Button>
          </div>
        </div>
      ) : searching ? (
        <>
          {draftDiffers && searchInput.trim() && (
            <p className="text-xs text-muted-foreground mb-2" data-testid="text-draft-pending">
              Showing results for &ldquo;{searchQuery}&rdquo;. Press Enter to search &ldquo;{searchInput.trim()}&rdquo;.
            </p>
          )}
          <LibrarySearchResults
            data={librarySearch.data}
            loading={librarySearch.loading}
            error={librarySearch.error}
            onRetry={librarySearch.retry}
            view={view}
            selectedAssets={selected}
            onToggleAsset={toggleSelected}
            selectedMoments={selectedMoments}
            onToggleMoment={toggleMoment}
            onPlay={r => setPlayerClip({ media_id: r.media_id, start_time: r.start_time, end_time: r.end_time, label: r.snippet || undefined, filename: r.filename })}
            onClearSearch={() => { setSearchInput(""); commitSearch(""); }}
          />
          <SearchSelectionBar
            assetIds={Array.from(selected)}
            moments={Object.values(selectedMoments)}
            defaultProjectName={searchQuery}
            onClear={() => { setSelected(new Set()); setSelectedMoments({}); }}
          />
        </>
      ) : showSources ? (
        <section data-testid="assistant-library-results" aria-label="Assistant sources">
          <div className="flex items-center justify-between gap-3 mb-4 rounded-lg border border-primary/30 bg-primary/5 px-4 py-3">
            <div className="min-w-0">
              <h2 className="font-semibold text-sm flex items-center gap-2"><Sparkles className="h-4 w-4 text-primary" /> Sources from the latest answer</h2>
              <p className="text-xs text-muted-foreground mt-0.5">Cited moments in the archive, independent of library filters.</p>
            </div>
            <Button variant="outline" size="sm" className="shrink-0" onClick={backToArchive} data-testid="button-back-to-archive">
              <ChevronLeft className="h-4 w-4 mr-1" /> Back to entire archive
            </Button>
          </div>
          {currentAnswer.error && (
            <div role="alert" data-testid="assistant-sources-error" className="flex items-center justify-between gap-3 rounded-md border border-destructive/40 p-4">
              <p className="text-sm">{currentAnswer.error}</p>
              <Button variant="outline" onClick={currentAnswer.retry}>Retry</Button>
            </div>
          )}
          {currentAnswer.loading && (
            <p role="status" data-testid="assistant-sources-loading" className="text-sm text-muted-foreground mb-3">
              Thinking…
            </p>
          )}
          {currentAnswer.message ? (
            <>
              <LibrarySearchResults data={{ query: "", took_ms: 0, results: sourceResults }} loading={false} error={false}
                onRetry={currentAnswer.retry} view={view} selectedAssets={selected} onToggleAsset={toggleSelected}
                selectedMoments={selectedMoments} onToggleMoment={toggleMoment}
                onPlay={r => setPlayerClip({ media_id: r.media_id, start_time: r.start_time, end_time: r.end_time, label: r.snippet || undefined, filename: r.filename })}
                onClearSearch={backToArchive} sourceMode />
              <SearchSelectionBar assetIds={Array.from(selected)} moments={Object.values(selectedMoments)}
                defaultProjectName="Archive sources" onClear={() => { setSelected(new Set()); setSelectedMoments({}); }} />
            </>
          ) : currentAnswer.loading ? (
            <>
              <LibrarySearchResults data={null} loading error={false} onRetry={currentAnswer.retry}
                view={view} selectedAssets={selected} onToggleAsset={toggleSelected}
                selectedMoments={selectedMoments} onToggleMoment={toggleMoment}
                onPlay={() => {}} onClearSearch={backToArchive} sourceMode />
            </>
          ) : !currentAnswer.error ? (
            <p className="text-sm text-muted-foreground py-12 text-center" data-testid="assistant-sources-empty">Ask the archive a question to see its sources here.</p>
          ) : null}
        </section>
      ) : (
      <>
      {isFetching && (
        <p role="status" className="text-sm text-muted-foreground mb-3">
          {isLoading ? "Loading media…" : "Updating media…"}
        </p>
      )}
      {isError && (
        <div role="alert" className="flex items-center justify-between gap-3 rounded-md border border-destructive/40 p-4 mb-4">
          <p className="text-sm">Could not load media. Your filters are unchanged. Please try again.</p>
          <Button variant="outline" disabled={isFetching} onClick={() => void refetch()}>Retry</Button>
        </div>
      )}
      {isLoading ? (
        <div className={gridClass}>
          {[...Array(10)].map((_, i) => (
            <div key={i} className="animate-pulse bg-muted aspect-video rounded-md" />
          ))}
        </div>
      ) : isError && !data ? null : data?.items.length ? (
        view === "grid" ? (
          <div className={gridClass}>
            {data.items.map(asset => (
              <ContextMenu key={asset.id}>
                <ContextMenuTrigger asChild>
                  <div
                    data-asset-id={asset.id}
                    draggable
                    onDragStart={(e) => handleAssetDragStart(e, asset.id)}
                    onClick={(e) => {
                      if (e.ctrlKey || e.metaKey || e.shiftKey) {
                        e.preventDefault();
                        handleSelectClick(e, asset.id);
                        return;
                      }
                      navigate(`/library/${asset.id}`);
                    }}
                    className={`group border bg-card rounded-md overflow-hidden cursor-pointer transition-colors flex flex-col h-full ${selected.has(asset.id) ? "border-primary ring-1 ring-primary" : "border-border hover:border-primary"}`}
                  >
                    <div className="aspect-video bg-muted relative">
                      <HoverScrubThumb asset={asset} />
                      <button
                        type="button"
                        onClick={(e) => { e.stopPropagation(); handleSelectClick(e, asset.id); }}
                        className={`absolute top-2 left-2 h-5 w-5 rounded border flex items-center justify-center transition-opacity ${selected.has(asset.id) ? "bg-primary border-primary text-primary-foreground opacity-100" : "bg-background/80 border-border opacity-0 group-hover:opacity-100"}`}
                        title={selected.has(asset.id) ? "Deselect" : "Select"}
                      >
                        {selected.has(asset.id) && <CheckSquare className="h-3.5 w-3.5" />}
                      </button>
                      <div className="absolute bottom-2 right-2 flex items-center gap-1">
                        <SourceAvailabilityBadge info={sourceStatus.get(asset.id)} compact />
                        <Badge variant={asset.status === 'ready' ? 'default' : asset.status === 'error' ? 'destructive' : 'secondary'} className="text-xs">
                          {asset.status}
                        </Badge>
                      </div>
                    </div>
                    <div className="p-3 flex-1">
                      <p className="text-sm font-medium truncate" title={asset.filename}>{asset.filename}</p>
                      <p className="text-xs text-muted-foreground mt-1">{broadcastLabel(asset)}</p>
                      {asset.duration_seconds ? (
                        <p className="text-xs text-muted-foreground mt-1">{formatDuration(asset.duration_seconds)}</p>
                      ) : null}
                    </div>
                  </div>
                </ContextMenuTrigger>
                {assetMenu(asset)}
              </ContextMenu>
            ))}
          </div>
        ) : (
          <div className="border border-border rounded-md overflow-hidden shrink-0">
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b border-border bg-muted/40 text-left text-xs text-muted-foreground">
                  <th className="px-3 py-2 font-medium w-16"></th>
                  <th className="px-3 py-2 font-medium">{sortHeader("Name", "name", "asc")}</th>
                  <th className="px-3 py-2 font-medium w-24">{sortHeader("Duration", "duration", "desc")}</th>
                  <th className="px-3 py-2 font-medium w-24">{sortHeader("Size", "size", "desc")}</th>
                  <th className="px-3 py-2 font-medium w-24">{sortHeader("Codec", "codec", "asc")}</th>
                  <th className="px-3 py-2 font-medium w-28">{sortHeader("Role / air date", "air_date", "desc")}</th>
                  <th className="px-3 py-2 font-medium w-28">{sortHeader("Status", "status", "asc")}</th>
                </tr>
              </thead>
              <tbody>
                {data.items.map(asset => (
                  <ContextMenu key={asset.id}>
                    <ContextMenuTrigger asChild>
                  <tr
                    data-asset-id={asset.id}
                    draggable
                    onDragStart={(e) => handleAssetDragStart(e, asset.id)}
                    className={`border-b border-border last:border-b-0 cursor-pointer ${selected.has(asset.id) ? "bg-primary/10" : "hover:bg-muted/30"}`}
                    onClick={(e) => {
                      if (e.ctrlKey || e.metaKey || e.shiftKey) {
                        e.preventDefault();
                        handleSelectClick(e, asset.id);
                        return;
                      }
                      navigate(`/library/${asset.id}`);
                    }}
                  >
                    <td className="px-3 py-1.5">
                      <Link href={`/library/${asset.id}`}>
                        <div className="w-12 h-7 bg-muted rounded overflow-hidden flex items-center justify-center">
                          {asset.thumbnail_url ? (
                            <img src={`/api/thumbnails/${asset.thumbnail_url}`} alt="" className="w-full h-full object-cover" />
                          ) : (
                            <Film className="h-3.5 w-3.5 text-muted-foreground/50" />
                          )}
                        </div>
                      </Link>
                    </td>
                    <td className="px-3 py-1.5 max-w-0 w-full">
                      <Link href={`/library/${asset.id}`} className="block truncate font-medium hover:text-primary" title={asset.filename}>
                        {asset.filename}
                      </Link>
                    </td>
                    <td className="px-3 py-1.5 text-muted-foreground tabular-nums">{formatDuration(asset.duration_seconds)}</td>
                    <td className="px-3 py-1.5 text-muted-foreground tabular-nums">{asset.file_size_bytes ? formatSize(asset.file_size_bytes) : "—"}</td>
                    <td className="px-3 py-1.5 text-muted-foreground">{asset.codec || "—"}</td>
                    <td className="px-3 py-1.5 text-muted-foreground whitespace-nowrap">{broadcastLabel(asset)}</td>
                    <td className="px-3 py-1.5">
                      <Badge variant={asset.status === 'ready' ? 'default' : asset.status === 'error' ? 'destructive' : 'secondary'} className="text-xs">
                        {asset.status}
                      </Badge>
                    </td>
                  </tr>
                    </ContextMenuTrigger>
                    {assetMenu(asset)}
                  </ContextMenu>
                ))}
              </tbody>
            </table>
          </div>
        )
      ) : (
        <div className="flex-1 flex flex-col items-center justify-center text-muted-foreground">
          <Upload className="h-12 w-12 mb-4 opacity-50" />
          <p>{role || statusFilter || personFilter || topicFilter || mediaType !== "all" ? "No media matches your filters." : "No media assets found."}</p>
        </div>
      )}

      {total > PAGE_SIZE && (
        <div className="flex items-center justify-between mt-6">
          <p className="text-xs text-muted-foreground">
            Showing {page * PAGE_SIZE + 1}–{Math.min((page + 1) * PAGE_SIZE, total)} of {total}
          </p>
          <div className="flex items-center gap-2">
            <Button variant="outline" size="sm" disabled={page === 0} onClick={() => setPage(p => p - 1)}>
              <ChevronLeft className="h-4 w-4" /> Prev
            </Button>
            <span className="text-xs text-muted-foreground tabular-nums">{page + 1} / {pageCount}</span>
            <Button variant="outline" size="sm" disabled={page + 1 >= pageCount} onClick={() => setPage(p => p + 1)}>
              Next <ChevronRight className="h-4 w-4" />
            </Button>
          </div>
        </div>
      )}
      </>
      )}
      <ClipPlayerDialog clip={playerClip} onClose={() => setPlayerClip(null)} />
      </div>

      {marquee && (
        <div
          className="fixed z-50 pointer-events-none border border-primary bg-primary/10"
          style={{ left: marquee.x1, top: marquee.y1, width: marquee.x2 - marquee.x1, height: marquee.y2 - marquee.y1 }}
        />
      )}

      <Dialog open={newProjectIds !== null} onOpenChange={(open) => { if (!open) setNewProjectIds(null); }}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>
              New project with {newProjectIds?.length ?? 0} file{(newProjectIds?.length ?? 0) === 1 ? "" : "s"}
            </DialogTitle>
          </DialogHeader>
          <form onSubmit={submitNewProject} className="space-y-4 pt-2">
            <div className="space-y-2">
              <label className="text-sm font-medium">Project name</label>
              <Input
                value={newProjectName}
                onChange={e => setNewProjectName(e.target.value)}
                placeholder="Dailies review"
                autoFocus
              />
            </div>
            <Button type="submit" className="w-full" disabled={!newProjectName.trim() || createProject.isPending}>
              {createProject.isPending ? "Creating..." : "Create project"}
            </Button>
          </form>
        </DialogContent>
      </Dialog>
      {newCollectionDraft && (
        <CollectionDialog
          open
          onOpenChange={(open) => { if (!open) setNewCollectionDraft(null); }}
          collection={newCollectionDraft}
          draft
          defaultWorkspaceId={newCollectionDraft.workspace_id ?? null}
          onSaved={(c) => {
            setNewCollectionDraft(null);
            setSelected(new Set());
            toast({ description: `Created collection “${c.name}” with ${c.items.length} item${c.items.length === 1 ? "" : "s"}.` });
          }}
        />
      )}
    {askOpen && (
        <ArchiveChatDock onClose={() => setAskOpen(false)}>
          {assistantLocked ? (
            <div className="flex flex-col items-start gap-3 p-5 text-sm" data-testid="notice-assistant-scope">
              <div className="flex items-center justify-between w-full">
                <span className="font-semibold flex items-center gap-2"><Sparkles className="h-4 w-4 text-muted-foreground" /> Assistant unavailable</span>
                <button aria-label="Close assistant" className="text-muted-foreground hover:text-foreground" onClick={() => setAskOpen(false)} data-testid="button-close-locked-assistant"><X className="h-4 w-4" /></button>
              </div>
              <p className="text-xs text-muted-foreground leading-relaxed">
                {scopeBlocked || !scopeReady
                  ? "Your library scope hasn't resolved, so the assistant is paused."
                  : <>Resolving <span className="text-foreground">{scopeLabel}</span> before searching.</>}
              </p>
              <Button size="sm" className="h-8 gap-1.5" onClick={() => setScope(null, null)} data-testid="button-assistant-all-library">
                <LibraryIcon className="h-3.5 w-3.5" /> Switch to All Library
              </Button>
            </div>
          ) : <ArchiveChatPanel
            key={`${scope.workspaceId || ""}:${scope.collectionId || ""}`}
            scope={{workspace_id: scope.workspaceId, collection_id: scope.collectionId}}
            scopeLabel={scoped ? scopeLabel : undefined}
            conversationId={askConversation}
            onConversationChange={setAskConversation}
            onClose={() => setAskOpen(false)}
            onAnswerChange={setArchiveAnswer}
            initialQuestion={askHandoff}
            onInitialQuestionConsumed={() => updateAskParams(p => { p.delete("q"); p.delete("conv"); })}
          />}
        </ArchiveChatDock>
      )}
    </div>
  );
}
