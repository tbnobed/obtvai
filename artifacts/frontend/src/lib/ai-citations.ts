// Pure helpers for AI archive answers — no React, no aliases, so node:test can run them.
import type { SearchResult } from "@workspace/api-client-react";

export type CitationLike = {
  media_id: string;
  filename: string;
  start_time: number;
  end_time: number;
  snippet?: string | null;
  thumbnail_url?: string | null;
};

export type ChatMessage = {
  role: string;
  content: string;
  citations?: CitationLike[] | null;
  project_id?: string | null;
  project_name?: string | null;
};

/** A conversational reply has null citations and leaves the last search intact.
 * An empty array is a completed search with zero matches and must replace it. */
export function latestSourceAnswer<T extends ChatMessage>(messages: T[]): { index: number; message: T } | null {
  for (let i = messages.length - 1; i >= 0; i--) {
    const message = messages[i];
    if (message.role === "assistant" && message.citations != null) return { index: i, message };
  }
  return null;
}

export type CitationGroup = {
  mediaId: string;
  filename: string;
  /** 1-based source numbers in the order the answer cited them */
  moments: (CitationLike & { index: number })[];
};

export function formatTimecode(seconds: number): string {
  const total = Math.max(0, Math.floor(Number.isFinite(seconds) ? seconds : 0));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  return h > 0
    ? `${h}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`
    : `${m}:${String(s).padStart(2, "0")}`;
}

/** Link into the existing asset player at a moment. */
export function momentHref(mediaId: string, startTime: number): string {
  const t = Math.max(0, Math.floor(Number.isFinite(startTime) ? startTime : 0));
  return `/library/${encodeURIComponent(mediaId)}?t=${t}`;
}

/** Asset-level (metadata) citations carry 0-0 / empty ranges: they point at the asset, not a moment. */
export function isAssetLevelCitation(c: { start_time: number; end_time: number }): boolean {
  const st = Number(c.start_time) || 0, en = Number(c.end_time) || 0;
  return st <= 0 && en <= st;
}

/** Link for a citation: asset-level ones open the asset without a misleading t=0. */
export function citationHref(mediaId: string, c: { start_time: number; end_time: number }): string {
  return isAssetLevelCitation(c) ? `/library/${encodeURIComponent(mediaId)}` : momentHref(mediaId, c.start_time);
}

/** Classify a media lookup error: 404/410 means gone; anything else is transient. */
export function mediaLookupState(error: unknown): "missing" | "transient" {
  const status = (error as { status?: number } | null)?.status;
  return status === 404 || status === 410 ? "missing" : "transient";
}

/** Group citations by media, preserving first-cited order; moments sorted by time, exact duplicates dropped. */
export function groupCitations(citations: CitationLike[] | null | undefined): CitationGroup[] {
  const groups = new Map<string, CitationGroup>();
  (citations ?? []).forEach((c, i) => {
    if (!c || !c.media_id) return;
    let g = groups.get(c.media_id);
    if (!g) {
      g = { mediaId: c.media_id, filename: c.filename, moments: [] };
      groups.set(c.media_id, g);
    }
    const dup = g.moments.some(m => Math.floor(m.start_time) === Math.floor(c.start_time));
    if (!dup) g.moments.push({ ...c, index: i + 1 });
  });
  for (const g of groups.values()) g.moments.sort((a, b) => a.start_time - b.start_time);
  return Array.from(groups.values());
}

/** Adapt cited sources for Library cards without performing another search.
 * Asset-level citations are metadata sources, not filename or timed matches. */
export function answerSourceResults(citations: CitationLike[] | null | undefined): SearchResult[] {
  return groupCitations(citations).flatMap(g => g.moments.map(m => ({
    media_id: g.mediaId,
    filename: g.filename,
    start_time: m.start_time,
    end_time: m.end_time,
    score: 1,
    match_type: isAssetLevelCitation(m) ? "metadata" : "source",
    snippet: m.snippet ?? null,
    thumbnail_url: m.thumbnail_url ?? null,
  })));
}

/**
 * Merge persisted messages with optimistic ones. Each saved message "consumes"
 * one matching pending message (multiset match on role+content), so an
 * optimistic reply is shown until its persisted copy actually exists.
 */
export function mergeMessages<S extends ChatMessage, P extends ChatMessage>(saved: S[], pending: P[], baseline = 0): (S | P)[] {
  // Only persisted messages newer than the history seen when the ask began can
  // stand in for optimistic ones — older identical turns must not hide them.
  const counts = new Map<string, number>();
  for (const m of saved.slice(Math.max(0, baseline))) {
    const k = `${m.role}\u0000${m.content}`;
    counts.set(k, (counts.get(k) ?? 0) + 1);
  }
  const rest = pending.filter(m => {
    const k = `${m.role}\u0000${m.content}`;
    const n = counts.get(k) ?? 0;
    if (n > 0) { counts.set(k, n - 1); return false; }
    return true;
  });
  return [...saved, ...rest];
}

/** True once every pending message has a persisted counterpart. */
export function pendingPersisted(saved: ChatMessage[], pending: ChatMessage[], baseline = 0): boolean {
  return mergeMessages(saved, pending, baseline).length === saved.length;
}

/** Link only verified citations from this saved answer; never resolve by global filename search. */
export function inlineClipLinks(text: string, citations?: CitationLike[] | null): { text: string; href?: string }[] {
  const byName = new Map<string, CitationLike[]>();
  for (const c of citations ?? []) if (c?.filename && c.media_id) {
    const rows = byName.get(c.filename) ?? []; rows.push(c); byName.set(c.filename, rows);
  }
  if (!byName.size) return [{ text }];
  const names = [...byName.keys()].sort((a,b) => b.length-a.length).map(n => n.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|');
  const namePattern = new RegExp(`(?<![\\w.\\-])(?:${names})(?![\\w\\-]|\\.[\\w])`, 'gu');
  const spans: {start:number;end:number;href:string}[] = [];
  // Search within one reference at a time; an unknown filename on another line cannot inherit a source.
  for (const lineMatch of text.matchAll(/[^\n]+/g)) {
    const line=lineMatch[0], offset=lineMatch.index!, refs=[...line.matchAll(namePattern)];
    refs.forEach((ref,i) => {
      const rows=byName.get(ref[0])!;
      if (new Set(rows.map(c=>c.media_id)).size!==1) return;
      const a=ref.index!, b=a+ref[0].length, tail=line.slice(b, refs[i+1]?.index ?? line.length);
      const times=[...tail.matchAll(/(?<![\w:])(?:\d+:)?\d+:[0-5]\d(?:\s*[-–—]\s*(?:\d+:)?\d+:[0-5]\d)?(?![\w:])/g)];
      const links: typeof spans=[];
      for(const time of times){
        const [start,end]=time[0].split(/\s*[-–—]\s*/).map(tc=>tc.split(':').reduce((n,p)=>n*60+Number(p),0));
        const c=rows.find(r=>!isAssetLevelCitation(r) && Math.floor(r.start_time)===start && (end===undefined || Math.floor(r.end_time)===end));
        if(c) links.push({start:offset+b+time.index!,end:offset+b+time.index!+time[0].length,href:citationHref(c.media_id,c)});
      }
      const asset=rows[0];
      // If the answer cites an unverified time, don't suggest a different moment.
      if(links.length || !times.length) spans.push({start:offset+a,end:offset+b,href:links[0]?.href ?? (rows.length===1 ? citationHref(asset.media_id,asset) : `/library/${encodeURIComponent(asset.media_id)}`)});
      spans.push(...links);
    });
  }
  let at=0; const parts:{text:string;href?:string}[]=[];
  for(const s of spans){ if(at<s.start) parts.push({text:text.slice(at,s.start)});parts.push({text:text.slice(s.start,s.end),href:s.href});at=s.end; }
  if(at<text.length) parts.push({text:text.slice(at)}); return parts;
}
