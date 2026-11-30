import { useCallback, useEffect, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";

export type AssistantProvider = "claude" | "legacy";

/** Which Studio assistant the server runs. Name only — the server never sends config. */
export function useAssistantProvider() {
  return useQuery({
    queryKey: ["studio-assistant-provider"],
    queryFn: async (): Promise<AssistantProvider> => {
      const r = await fetch("/api/studio/assistant/provider", { credentials: "include" });
      if (!r.ok) throw new Error(`Provider lookup failed (${r.status})`);
      const body = (await r.json()) as { provider?: string };
      return body.provider === "claude" ? "claude" : "legacy";
    },
    staleTime: 5 * 60_000,
  });
}

export type StreamHandlers = {
  onStatus: (label: string) => void;
  onCut: (version: number) => void;
  onMessage: (text: string, version: number | null) => void;
  onError: (message: string) => void;
};

/** Parse one SSE block ("event: x\ndata: {...}") into its name and JSON payload. */
function parseBlock(block: string): { event: string; data: Record<string, unknown> } | null {
  let event = "message";
  const data: string[] = [];
  for (const line of block.split("\n")) {
    if (line.startsWith("event:")) event = line.slice(6).trim();
    else if (line.startsWith("data:")) data.push(line.slice(5).replace(/^ /, ""));
  }
  if (!data.length) return null;
  try {
    return { event, data: JSON.parse(data.join("\n")) as Record<string, unknown> };
  } catch {
    return null;
  }
}

/**
 * POST a message to the Claude assistant and read the response body as an SSE
 * stream (fetch, not EventSource — the endpoint is a POST). Resolves when the
 * stream ends; aborting the signal stops reading and closes the connection.
 */
export async function streamAssistantTurn(
  projectId: string, message: string, signal: AbortSignal, h: StreamHandlers,
): Promise<void> {
  const r = await fetch(`/api/studio/projects/${encodeURIComponent(projectId)}/assistant`, {
    method: "POST",
    credentials: "include",
    headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
    body: JSON.stringify({ message }),
    signal,
  });
  if (!r.ok || !r.body) {
    let detail = `The assistant request failed (${r.status}).`;
    try {
      const body = (await r.json()) as { detail?: unknown };
      if (typeof body.detail === "string") detail = body.detail;
    } catch { /* non-JSON error body */ }
    h.onError(detail);
    return;
  }
  const reader = r.body.getReader();
  const decoder = new TextDecoder();
  let buf = "";
  let ended = false;
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buf += decoder.decode(value, { stream: true }).replace(/\r\n/g, "\n");
    let idx: number;
    while ((idx = buf.indexOf("\n\n")) >= 0) {
      const ev = parseBlock(buf.slice(0, idx));
      buf = buf.slice(idx + 2);
      if (!ev) continue;
      if (ev.event === "status") h.onStatus(String(ev.data.label ?? ev.data.tool ?? "Working…"));
      else if (ev.event === "cut" && typeof ev.data.version === "number") h.onCut(ev.data.version);
      else if (ev.event === "message") {
        ended = true;
        h.onMessage(String(ev.data.text ?? ""), typeof ev.data.version === "number" ? ev.data.version : null);
      } else if (ev.event === "error") {
        ended = true;
        h.onError(String(ev.data.message ?? "Something went wrong."));
      }
    }
  }
  if (!ended) {
    h.onError("The connection closed before the assistant finished. Any version it already saved is kept.");
  }
}

type Local = {
  /** Text of the message being sent (shown until the server copy loads). */
  pending: string | null;
  status: string | null;
  error: string | null;
  /** Message ids present before this send, to hide the in-flight server rows. */
  snapshot: Set<string> | null;
};

const IDLE: Local = { pending: null, status: null, error: null, snapshot: null };

/** Client state for one streamed Claude turn: status row, errors, stop. */
export function useClaudeTurn(opts: {
  projectId: string;
  currentIds: () => string[];
  refreshMessages: () => Promise<string[]>;
  onCut: (version: number) => void;
  onDone: () => void;
}) {
  const [local, setLocal] = useState<Local>(IDLE);
  const [streaming, setStreaming] = useState(false);
  const lastSent = useRef<string | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const optsRef = useRef(opts);
  optsRef.current = opts;

  useEffect(() => () => abortRef.current?.abort(), []);

  const settle = useCallback(async (error: string | null) => {
    const o = optsRef.current;
    let ids: string[] = [];
    try { ids = await o.refreshMessages(); } catch { /* keep local state */ }
    setLocal((prev) => {
      const persisted = !!prev.snapshot && ids.some((id) => !prev.snapshot!.has(id));
      return {
        pending: persisted ? null : prev.pending,
        status: null,
        // A persisted error row carries its own retry button; otherwise keep a local bubble.
        error: persisted ? null : error,
        snapshot: null,
      };
    });
    o.onDone();
  }, []);

  const send = useCallback(async (text: string) => {
    if (abortRef.current) return;
    const o = optsRef.current;
    lastSent.current = text;
    const controller = new AbortController();
    abortRef.current = controller;
    setStreaming(true);
    setLocal({ pending: text, status: null, error: null, snapshot: new Set(o.currentIds()) });
    let error: string | null = null;
    try {
      await streamAssistantTurn(o.projectId, text, controller.signal, {
        onStatus: (label) => setLocal((p) => ({ ...p, status: label })),
        onCut: (version) => optsRef.current.onCut(version),
        onMessage: () => { error = null; },
        onError: (message) => { error = message; },
      });
    } catch (e) {
      if (!controller.signal.aborted) {
        error = e instanceof Error && e.message ? `Couldn't reach the assistant: ${e.message}` : "Couldn't reach the assistant.";
      }
    } finally {
      abortRef.current = null;
      setStreaming(false);
    }
    await settle(error);
  }, [settle]);

  const stop = useCallback(() => { abortRef.current?.abort(); }, []);
  /** Resend the last message (or the given one, e.g. from history after a reload). */
  const retry = useCallback((text?: string | null) => {
    const t = text ?? lastSent.current;
    if (t) void send(t);
  }, [send]);
  const dismissError = useCallback(() => setLocal((p) => ({ ...p, error: null, pending: null })), []);

  return { local, streaming, send, stop, retry, lastSent, dismissError };
}
