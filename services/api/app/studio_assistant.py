"""
Claude as the Studio "Editorial assistant" in OBTV.AI.

SCOPED CLOUD EXCEPTION TO THE LOCAL-INFERENCE RULE (approved by the project owner)
---------------------------------------------------------------------------------
All AI inference in OBTV.AI is local. The single exception is THIS module:
  - It applies only to the Studio editorial assistant, and only while
    STUDIO_ASSISTANT_PROVIDER=claude (the default). With
    STUDIO_ASSISTANT_PROVIDER=legacy nothing here calls Anthropic and the
    local assistant (routers/project_chat.py) is used unchanged.
  - Only TEXT is sent to Anthropic: transcript lines, media pool / cut
    metadata (ids, titles, timecodes, editorial rules), and the user's chat
    messages. No video, audio, frames or thumbnails ever leave the network.
  - Every other AI feature (including the editorial-brief resolution this
    module reuses) stays on local models.

Drop-in replacement for the current assistant backend. Per project:
  - Claude sees the media pool (with trim regions), the target duration, the current draft cut,
    and the full transcripts of every pool asset (cached), so it reviews the whole source every time.
  - It edits the cut only through `save_cut`, which validates the cut server-side and rejects bad
    cuts with specific reasons. Claude reads the error and fixes the cut itself instead of failing.
    A valid save becomes a new version (v5, v6...); earlier versions are never touched.
  - Progress streams to the chat panel as Server-Sent Events.

Env: ANTHROPIC_API_KEY, optional STUDIO_MODEL (default claude-opus-5-5),
     STUDIO_ASSISTANT_PROVIDER=claude|legacy (default claude)
"""
import asyncio
import json
import logging
import os
import re
import time
import uuid
from dataclasses import dataclass, field
from typing import AsyncIterator

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy import desc, func, select, update

from .audit import record_audit_bg
from .auth import current_user
from .database import AsyncSessionLocal
from .models import (
    MediaAsset, Person, PersonAppearance, Project as ProjectRow, ProjectChatMessage,
    TranscriptSegment,
)

logger = logging.getLogger("obtv.studio_assistant")

MODEL = os.getenv("STUDIO_MODEL", "claude-opus-5-5")
MAX_STEPS = 20
DURATION_TOLERANCE = 0.05  # cut must land within ±5% of target (min ±2s)
INLINE_TRANSCRIPT_CHAR_LIMIT = 400_000  # above this, Claude reads transcripts via tool instead
HISTORY_TURNS = 20
LOCK_TOLERANCE = 0.05  # seconds; a locked clip must come back with the same in/out
SOURCE_CHECK_BUDGET = 20.0  # seconds spent probing pool sources before a turn

_client = None


def _anthropic():
    """Created lazily: the API must boot without a key when the provider is legacy."""
    global _client
    if _client is None:
        from anthropic import AsyncAnthropic
        _client = AsyncAnthropic()
    return _client


def provider() -> str:
    value = (os.getenv("STUDIO_ASSISTANT_PROVIDER") or "claude").strip().lower()
    if value not in ("claude", "legacy"):
        # Unknown values fail safe to the local-only assistant.
        logger.error("Unknown STUDIO_ASSISTANT_PROVIDER %r; using the local assistant", value)
        return "legacy"
    return value


# ---------- Data shapes (map OBTV.AI models onto these) ----------

@dataclass
class Line:
    start: float
    end: float
    speaker: str
    text: str
    emotion: str = ""


@dataclass
class PoolAsset:
    id: str                 # e.g. HD-TI-JPD00426
    title: str
    duration: float
    trim_in: float          # usable region; full asset = 0..duration
    trim_out: float
    lines: list[Line]


@dataclass
class Clip:
    asset_id: str
    in_s: float
    out_s: float
    note: str = ""
    locked: bool = False


@dataclass
class Project:
    id: str
    name: str
    target_s: float | None          # None: no length given -> any runtime is acceptable
    pool: list[PoolAsset]
    cut: list[Clip] = field(default_factory=list)
    cut_version: int = 0
    # Editorial rules, derived exactly as the local assistant derives them.
    locked: list[tuple[int, Clip]] = field(default_factory=list)       # (1-based position, clip)
    downvoted: dict[str, list[tuple[float, float]]] = field(default_factory=dict)
    requirements: list[str] = field(default_factory=list)              # air-date / exclusion text
    ineligible: dict[str, str] = field(default_factory=dict)           # asset id -> reason
    unreadable: dict[str, str] = field(default_factory=dict)           # asset id -> reason
    # OBTV.AI identifiers behind the Claude-facing asset ids.
    media_ids: dict[str, str] = field(default_factory=dict)            # asset id -> media_id
    filenames: dict[str, str] = field(default_factory=dict)            # media_id -> filename
    locked_rows: dict[int, dict] = field(default_factory=dict)         # position -> stored clip


@dataclass
class Turn:
    """Per-request state for adapters: the turn's DB session and chat row."""
    project_id: str
    assistant_id: str
    db: object
    assets: dict[str, MediaAsset] = field(default_factory=dict)        # asset id -> row
    saved_version: int | None = None
    moments_text: str | None = None                                    # validated moments list (list_moments)


# ---------- Prompt assembly ----------

def hms(s: float) -> str:
    h, rem = divmod(int(round(max(s, 0))), 3600)
    m, sec = divmod(rem, 60)
    return f"{h}:{m:02d}:{sec:02d}"


def tc(s: float) -> str:
    h, rem = divmod(max(s, 0), 3600)
    m, sec = divmod(rem, 60)
    return f"{int(h)}:{int(m):02d}:{sec:05.2f}"


def transcript_text(a: PoolAsset, in_s: float | None = None, out_s: float | None = None) -> str:
    lo = a.trim_in if in_s is None else max(in_s, a.trim_in)
    hi = a.trim_out if out_s is None else min(out_s, a.trim_out)
    return "\n".join(
        f"[{tc(l.start)}-{tc(l.end)}] {l.speaker} ({l.emotion or 'neutral'}): {l.text}"
        for l in a.lines if l.end > lo and l.start < hi
    )


SYSTEM = """You are the editorial assistant inside OBTV.AI Studio, working for TBN editors and producers.
You build and revise draft cuts from the project's media pool, and only from the media pool.

How you work:
- Read the brief closely. Subject matter matters more than surface polish: if the brief asks for a personal testimony about belonging, find the passages where the speaker tells that story, not adjacent sermon teaching.
- Review the full usable region of every pool asset before choosing. Prefer longer complete passages over many short fragments unless the brief asks for fast pacing.
- Every clip starts and ends on a sentence boundary. Never cut mid-word or mid-thought.
- Leave out broadcast intros, paid-program slates, address/phone lower-thirds, teasers and "next time" bumpers unless asked.
- Open with the strongest hook, develop one idea, and end on a clear payoff.
- Save the cut with save_cut. If it is rejected, read the reasons, fix them, and save again. Do not give up or ask the user to fix it.
- If a revision request is ambiguous, make the most reasonable interpretation and say which one you took.

After saving, reply in two to four sentences: what the cut does, its running time, and anything the editor should check (for example, burned-in lower-thirds you could not avoid). Do not list every clip; the timeline shows them."""

NO_TARGET_SYSTEM = """You are the editorial assistant inside OBTV.AI Studio, working for TBN editors and producers.
This project has no target runtime and the request gives no length. There is NO length requirement: never ask
for a length, never tell the editor to set a target runtime, and never refuse because a length is missing.

Choose the tool from what the editor asks for:
- Asked to find, list, pick or suggest moments (and not to put them in a cut): submit them with list_moments.
  The cut is not changed.
- Asked to make, build, place, assemble or edit a cut: build it with save_cut. Any total running time is accepted;
  let the material decide the length. If the editor asks to put moments you listed earlier into a cut, use exactly
  those moments (same sources and timecodes, same order unless they say otherwise).

How you work:
- Read the request closely and review the full usable region of every pool asset (and use search_pool) before choosing.
- Pick complete passages that work on their own: each starts and ends on a sentence boundary and is not mid-thought.
- Leave out broadcast intros, paid-program slates, address/phone lower-thirds, teasers and "next time" bumpers unless asked.
- Follow the editorial rules: never use unusable sources, ineligible sources, or downvoted spans; keep locked clips.
- For a moments list, choose 5 to 12 moments, strongest first, spread across sources where the material supports it,
  each with a short, specific reason it works for the request.
- If a tool rejects your submission, read the reasons, fix them, and submit again. Do not give up or ask the editor to fix it.

After list_moments succeeds, reply in one or two sentences: what you looked for. Do not repeat the list; it is shown already.
After save_cut succeeds, reply in two to four sentences: what the cut does, its running time, and anything to check."""


def editorial_rules(p: Project) -> str:
    """The safeguards save_cut enforces, stated up front so the first save can pass."""
    rows = []
    if p.locked:
        rows.append("Locked clips (keep each one unchanged, same asset and in/out, at exactly this position in the cut):")
        rows += [f"  position {pos}: {c.asset_id} {tc(c.in_s)}-{tc(c.out_s)}" for pos, c in p.locked]
    else:
        rows.append("Locked clips: none.")
    if p.downvoted:
        rows.append("Downvoted spans (the editor rejected this footage; no clip may overlap them):")
        rows += [f"  {aid}: " + ", ".join(f"{tc(a)}-{tc(b)}" for a, b in spans)
                 for aid, spans in p.downvoted.items()]
    else:
        rows.append("Downvoted spans: none.")
    if p.requirements:
        rows.append("Original-air-date and exclusion requirements from the brief:")
        rows += [f"  {r}" for r in p.requirements]
    else:
        rows.append("Original-air-date and exclusion requirements: none.")
    unusable = {**p.ineligible, **p.unreadable}
    if unusable:
        rows.append("Unusable sources (do not use any part of these):")
        rows += [f"  {aid}: {reason}" for aid, reason in unusable.items()]
    else:
        rows.append("Unusable sources: none.")
    return "Editorial rules (save_cut rejects any cut that breaks them):\n" + "\n".join(rows)


def project_context(p: Project, inline: bool) -> list[dict]:
    pool_lines = "\n".join(
        f"- {a.id} \"{a.title}\": duration {tc(a.duration)}, usable {tc(a.trim_in)}-{tc(a.trim_out)}"
        for a in p.pool
    )
    target = tc(p.target_s) if p.target_s else "none set (no length requirement; any running time is accepted)"
    parts = [f"Project: {p.name}\nTarget duration: {target}\n\nMedia pool:\n{pool_lines}",
             editorial_rules(p)]
    if inline:
        for a in p.pool:
            parts.append(f"Transcript of {a.id} (usable region, speaker, emotion):\n{transcript_text(a)}")
    else:
        parts.append("Transcripts are large; use read_transcript to review each asset in ranges.")
    # Cache the stable project context so every turn in the conversation reads it at cache rates.
    return [{"type": "text", "text": "\n\n".join(parts), "cache_control": {"type": "ephemeral"}}]


def cut_state(p: Project) -> str:
    if not p.cut:
        return "Current draft cut: empty."
    total = sum(c.out_s - c.in_s for c in p.cut)
    rows = "\n".join(f"{i+1}. {c.asset_id} {tc(c.in_s)}-{tc(c.out_s)} ({c.out_s - c.in_s:.1f}s) {c.note}"
                     for i, c in enumerate(p.cut))
    return f"Current draft cut v{p.cut_version} ({total:.1f}s):\n{rows}"


# ---------- Tools ----------

TOOLS = [
    {
        "name": "read_transcript",
        "description": "Read a pool asset's transcript, optionally limited to a time range in seconds.",
        "input_schema": {"type": "object", "properties": {
            "asset_id": {"type": "string"}, "in_s": {"type": "number"}, "out_s": {"type": "number"}},
            "required": ["asset_id"]},
    },
    {
        "name": "search_pool",
        "description": "Semantic search over the media pool (spoken words and visual scenes). Returns timecoded hits.",
        "input_schema": {"type": "object", "properties": {
            "query": {"type": "string"}, "limit": {"type": "integer"}}, "required": ["query"]},
    },
    {
        "name": "save_cut",
        "description": "Replace the draft cut with this ordered clip list. Validated server-side; on success it becomes a new version.",
        "input_schema": {"type": "object", "properties": {
            "clips": {"type": "array", "items": {"type": "object", "properties": {
                "asset_id": {"type": "string"},
                "in_s": {"type": "number"},
                "out_s": {"type": "number"},
                "note": {"type": "string", "description": "Short reason for this clip"}},
                "required": ["asset_id", "in_s", "out_s"]}},
            "summary": {"type": "string", "description": "One line describing this version"}},
            "required": ["clips", "summary"]},
    },
]

MOMENTS_TOOL = {
    "name": "list_moments",
    "description": "Submit the moments you found, strongest first. Validated server-side and shown to the editor; the cut is not changed.",
    "input_schema": {"type": "object", "properties": {
        "moments": {"type": "array", "items": {"type": "object", "properties": {
            "asset_id": {"type": "string"},
            "in_s": {"type": "number"},
            "out_s": {"type": "number"},
            "why": {"type": "string", "description": "One sentence: why this moment works for the request"}},
            "required": ["asset_id", "in_s", "out_s", "why"]}}},
        "required": ["moments"]},
}
NO_TARGET_TOOLS = TOOLS + [MOMENTS_TOOL]


def snap_to_sentences(c: Clip, a: PoolAsset) -> Clip:
    starts = [l.start for l in a.lines if a.trim_in <= l.start < a.trim_out]
    ends = [l.end for l in a.lines if a.trim_in < l.end <= a.trim_out]
    if starts:
        c.in_s = min(starts, key=lambda s: abs(s - c.in_s))
    if ends:
        c.out_s = min(ends, key=lambda e: abs(e - c.out_s))
    return c


def _same_span(a: Clip, asset_id: str, in_s: float, out_s: float) -> bool:
    return (a.asset_id == asset_id and abs(a.in_s - in_s) <= LOCK_TOLERANCE
            and abs(a.out_s - out_s) <= LOCK_TOLERANCE)


def validate_cut(p: Project, raw: list[dict]) -> tuple[list[Clip], list[str]]:
    pool = {a.id: a for a in p.pool}
    locked_at = dict(p.locked)
    clips, errors = [], []
    if not raw:
        return [], ["The cut is empty. Choose clips from the pool."]
    for i, r in enumerate(raw, 1):
        a = pool.get(r["asset_id"])
        if not a:
            errors.append(f"Clip {i}: {r['asset_id']} is not in the media pool.")
            continue
        lk = locked_at.get(i)
        if lk is not None and _same_span(lk, r["asset_id"], float(r["in_s"]), float(r["out_s"])):
            # A locked clip is kept exactly as the editor locked it (no re-snapping).
            c = Clip(lk.asset_id, lk.in_s, lk.out_s, r.get("note", ""), locked=True)
        else:
            c = snap_to_sentences(Clip(r["asset_id"], float(r["in_s"]), float(r["out_s"]), r.get("note", "")), a)
        if c.in_s < a.trim_in or c.out_s > a.trim_out:
            errors.append(f"Clip {i}: outside the usable region {tc(a.trim_in)}-{tc(a.trim_out)}.")
        if c.out_s - c.in_s < 1.0:
            errors.append(f"Clip {i}: shorter than 1 second after snapping to sentence boundaries.")
        clips.append(c)
    total = sum(c.out_s - c.in_s for c in clips)
    tol = max(2.0, p.target_s * DURATION_TOLERANCE) if p.target_s else None
    if tol is not None and abs(total - p.target_s) > tol:
        errors.append(f"Total is {total:.1f}s; target is {p.target_s:.1f}s (±{tol:.1f}s). "
                      f"{'Add' if total < p.target_s else 'Remove'} about {abs(total - p.target_s):.1f}s.")
    errors += safeguard_errors(p, raw, clips)
    return clips, errors


def validate_moments(p: Project, raw: list[dict]) -> tuple[list[tuple[Clip, str]], list[str]]:
    """Same source rules as a cut (pool, usable region, sentence boundaries, downvotes,
    eligibility, readability) — but no runtime target and no locked-clip positions."""
    pool = {a.id: a for a in p.pool}
    out, errors = [], []
    if not raw:
        return [], ["No moments submitted."]
    for i, r in enumerate(raw, 1):
        a = pool.get(r.get("asset_id", ""))
        if not a:
            errors.append(f"Moment {i}: {r.get('asset_id')} is not in the media pool.")
            continue
        c = snap_to_sentences(Clip(a.id, float(r["in_s"]), float(r["out_s"])), a)
        where = f"Moment {i} ({a.id} {tc(c.in_s)}-{tc(c.out_s)})"
        if c.in_s < a.trim_in or c.out_s > a.trim_out:
            errors.append(f"{where}: outside the usable region {tc(a.trim_in)}-{tc(a.trim_out)}.")
        elif c.out_s - c.in_s < 1.0:
            errors.append(f"{where}: shorter than 1 second after snapping to sentence boundaries.")
        elif any(c.in_s < b and c.out_s > x for x, b in p.downvoted.get(a.id, [])):
            errors.append(f"{where}: overlaps a downvoted span. Choose material outside it.")
        elif a.id in p.ineligible:
            errors.append(f"{where}: source does not meet the brief's requirements ({p.ineligible[a.id]}).")
        elif a.id in p.unreadable:
            errors.append(f"{where}: source is unreadable ({p.unreadable[a.id]}).")
        else:
            out.append((c, (r.get("why") or "").strip()))
    return out, errors


def format_moments(p: Project, moments: list[tuple[Clip, str]]) -> str:
    pool = {a.id: a for a in p.pool}
    rows = []
    for n, (c, why) in enumerate(moments, 1):
        said = " ".join(l.text for l in pool[c.asset_id].lines if l.end > c.in_s and l.start < c.out_s)
        if len(said) > 220:
            said = said[:217].rsplit(" ", 1)[0] + "…"
        row = f"{n}. **{c.asset_id}** {hms(c.in_s)}–{hms(c.out_s)} ({c.out_s - c.in_s:.0f}s)"
        if said:
            row += f"\n   \"{said}\""
        if why:
            row += f"\n   {why}"
        rows.append(row)
    return "\n".join(rows)


def safeguard_errors(p: Project, raw: list[dict], clips: list[Clip]) -> list[str]:
    """Additional rejections: locked clips, downvoted spans, brief requirements, readable sources."""
    errors = []
    # Locked clips: present, unchanged and at their locked positions.
    for pos, lk in p.locked:
        where = f"{lk.asset_id} {tc(lk.in_s)}-{tc(lk.out_s)}"
        r = raw[pos - 1] if pos <= len(raw) else None
        if r is not None and _same_span(lk, r.get("asset_id", ""), float(r["in_s"]), float(r["out_s"])):
            continue
        moved = next((i for i, x in enumerate(raw, 1)
                      if _same_span(lk, x.get("asset_id", ""), float(x["in_s"]), float(x["out_s"]))), None)
        if moved is not None:
            errors.append(f"Locked clip {where} must stay at position {pos}; it is at position {moved}. "
                          f"Put it back at position {pos}.")
        elif any(x.get("asset_id") == lk.asset_id and float(x["in_s"]) < lk.out_s and float(x["out_s"]) > lk.in_s
                 for x in raw):
            errors.append(f"Locked clip {where} was changed. Keep its in/out exactly as locked, at position {pos}.")
        else:
            errors.append(f"Locked clip {where} is missing. Include it unchanged at position {pos}.")
    for i, c in enumerate(clips, 1):
        # Downvoted spans; a locked clip is the editor's explicit choice.
        if not c.locked:
            for a, b in p.downvoted.get(c.asset_id, []):
                if c.in_s < b and c.out_s > a:
                    errors.append(f"Clip {i}: {c.asset_id} {tc(c.in_s)}-{tc(c.out_s)} overlaps the downvoted span "
                                  f"{tc(a)}-{tc(b)}. Choose material outside it.")
                    break
        if c.asset_id in p.ineligible:
            errors.append(f"Clip {i}: {c.asset_id} does not meet the brief's requirements "
                          f"({p.ineligible[c.asset_id]}). Use an eligible source.")
        if c.asset_id in p.unreadable:
            errors.append(f"Clip {i}: source {c.asset_id} is unreadable ({p.unreadable[c.asset_id]}). "
                          f"Use a different source.")
    return errors


async def run_tool(t: Turn, p: Project, name: str, args: dict) -> tuple[str, bool]:
    """Returns (content, is_error)."""
    if name == "read_transcript":
        a = next((x for x in p.pool if x.id == args["asset_id"]), None)
        if not a:
            return f"{args['asset_id']} is not in the media pool.", True
        text = transcript_text(a, args.get("in_s"), args.get("out_s"))
        return text[:200_000] or "No dialogue in that range.", False
    if name == "search_pool":
        try:
            hits = await search_pool_adapter(t, p, args["query"], args.get("limit", 20))
        except HTTPException as e:
            return f"Search failed: {e.detail}. Retry, or review transcripts with read_transcript.", True
        return json.dumps(hits)[:50_000], False
    if name == "list_moments":
        raw = args.get("moments") or []
        await refresh_sources_adapter(t, p, {r.get("asset_id") for r in raw})
        moments, errors = validate_moments(p, raw)
        if errors:
            return ("Moments rejected, nothing shown:\n" + "\n".join(errors)
                    + "\nFix or drop these moments and submit the full list again."), True
        t.moments_text = format_moments(p, moments)
        return f"Shown to the editor: {len(moments)} moments.", False
    if name == "save_cut":
        await refresh_sources_adapter(t, p, {r.get("asset_id") for r in args.get("clips") or []})
        clips, errors = validate_cut(p, args["clips"])
        if errors:
            return "Cut rejected, nothing saved:\n" + "\n".join(errors), True
        p.cut, p.cut_version = clips, await save_cut_version_adapter(t, p, clips, args.get("summary", ""))
        total = sum(c.out_s - c.in_s for c in clips)
        return f"Saved as v{p.cut_version}: {len(clips)} clips, {total:.1f}s.", False
    return f"Unknown tool {name}.", True


# ---------- Agent loop, streamed as SSE ----------

def sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"


class TurnRejected(Exception):
    """A user-facing reason the turn could not start or continue; nothing was changed."""


async def run_turn(project_id: str, user_message: str, user) -> AsyncIterator[str]:
    from .routers.project_chat import _turn_locks, _lock_project_writes
    from .services.studio_lifecycle import (
        own_turn, fail_turn, recover_orphaned_turns, TURN_TIMEOUT_SECONDS,
    )

    # Same per-project turn lock as the local assistant (in-process), plus the
    # persisted running status below (cross-process).
    lock = _turn_locks.setdefault(project_id, asyncio.Lock())
    if lock.locked():
        yield sse("error", {"message": "The assistant is still working on the previous message for this project. "
                                       "Wait for it to finish, then send again."})
        return
    await lock.acquire()
    produced: int | None = None
    outcome = 200
    try:
        async with AsyncSessionLocal() as db:
            if await db.get(ProjectRow, project_id) is None:
                outcome = 404
                yield sse("error", {"message": "Project not found."})
                return
            if not os.getenv("ANTHROPIC_API_KEY"):
                outcome = 503
                yield sse("error", {"message": "Claude is not configured on this server (ANTHROPIC_API_KEY is not set). Nothing was changed."})
                return
            await recover_orphaned_turns(db, project_id)
            await _lock_project_writes(db, project_id)
            running = (await db.execute(select(func.count()).select_from(ProjectChatMessage).where(
                ProjectChatMessage.project_id == project_id,
                ProjectChatMessage.status == "running",
            ))).scalar_one()
            if running:
                await db.rollback()
                outcome = 409
                yield sse("error", {"message": "The assistant is still working on the previous message for this project. "
                                               "Wait for it to finish, then send again."})
                return
            history = await load_history_adapter(db, project_id)
            assistant_id = await save_history_adapter(db, project_id, user_message, getattr(user, "id", None))

        async with own_turn(assistant_id) as acquired:
            if not acquired:
                outcome = 409
                await fail_turn(assistant_id, "This review could not start. Nothing was changed; send your request again.")
                yield sse("error", {"message": "This review could not start. Nothing was changed; send your request again."})
                return
            finished = False
            async with AsyncSessionLocal() as db:
                t = Turn(project_id, assistant_id, db)
                try:
                    deadline = time.monotonic() + TURN_TIMEOUT_SECONDS
                    async for event in _steps(t, user_message, history, deadline):
                        yield event
                    produced = t.saved_version
                    finished = True
                except TurnRejected as e:
                    produced = t.saved_version
                    outcome = 422
                    await _close(t, str(e))
                    finished = True
                    yield sse("error", {"message": str(e)})
                except Exception as e:  # noqa: BLE001 — every failure must close the turn
                    produced = t.saved_version
                    outcome = 500
                    logger.exception("Claude Studio turn failed for project %s", project_id)
                    message = _kept(t, "Something went wrong while working on that.")
                    if isinstance(e, ClaudeError):
                        message = _kept(t, str(e))
                    await _close(t, message)
                    finished = True
                    yield sse("error", {"message": message})
                finally:
                    if not finished:
                        # Client disconnected (stop button / dropped stream): saved
                        # versions stay; the turn is closed cleanly.
                        produced = t.saved_version
                        outcome = 499
                        await asyncio.shield(_close(t, _kept(t, "Stopped before finishing.")))
    finally:
        lock.release()
        record_audit_bg(
            user=user, method="POST",
            path=f"/api/studio/projects/{project_id}/assistant?cut_version="
                 + (str(produced) if produced is not None else "none"),
            status_code=outcome,
        )


class ClaudeError(Exception):
    pass


def _kept(t: Turn, prefix: str) -> str:
    if t.saved_version is not None:
        return f"{prefix} The last saved version is v{t.saved_version}; it is intact."
    return f"{prefix} The draft cut is unchanged."


async def _close(t: Turn, reason: str) -> None:
    """End a running turn with an error status, keeping any version it produced."""
    from .services.studio_lifecycle import fail_turn
    try:
        await t.db.rollback()
    except Exception:  # noqa: BLE001
        pass
    await fail_turn(t.assistant_id, reason)
    if t.saved_version is not None:
        async with AsyncSessionLocal() as db:
            await db.execute(update(ProjectChatMessage).where(
                ProjectChatMessage.id == t.assistant_id,
            ).values(cut_version=t.saved_version))
            await db.commit()


async def _steps(t: Turn, user_message: str, history: list[dict], deadline: float) -> AsyncIterator[str]:
    from .routers.project_chat import _finish

    p = await load_project_adapter(t, user_message)
    inline = sum(len(transcript_text(a)) for a in p.pool) <= INLINE_TRANSCRIPT_CHAR_LIMIT

    messages = _alternate(history + [{"role": "user", "content": [
        {"type": "text", "text": cut_state(p)},
        {"type": "text", "text": user_message},
    ]}])

    no_target = not p.target_s
    system = NO_TARGET_SYSTEM if no_target else SYSTEM
    tools = NO_TARGET_TOOLS if no_target else TOOLS
    nudged = False

    for _ in range(MAX_STEPS):
        if time.monotonic() > deadline:
            raise TurnRejected(_kept(t, "This review reached the 45-minute processing limit and was stopped."))
        try:
            resp = await _anthropic().messages.create(
                model=MODEL,
                max_tokens=8000,
                system=[{"type": "text", "text": system}] + project_context(p, inline),
                tools=tools,
                messages=messages,
            )
        except Exception as e:  # noqa: BLE001
            raise ClaudeError(f"Claude request failed: {e}") from e

        messages.append({"role": "assistant", "content": resp.content})
        results = []
        for b in resp.content:
            if b.type == "tool_use":
                yield sse("status", {"tool": b.name, "label": {
                    "read_transcript": f"Reading {b.input.get('asset_id', '')}",
                    "search_pool": f"Searching: {b.input.get('query', '')}",
                    "save_cut": "Saving cut",
                    "list_moments": "Checking moments",
                }.get(b.name, b.name)})
                content, is_err = await run_tool(t, p, b.name, b.input)
                if b.name == "save_cut" and not is_err:
                    yield sse("cut", {"version": p.cut_version, "clips": [c.__dict__ for c in p.cut]})
                results.append({"type": "tool_result", "tool_use_id": b.id, "content": content, "is_error": is_err})

        if not results:  # final answer
            reply = "".join(b.text for b in resp.content if b.type == "text").strip()
            if no_target and not t.moments_text and t.saved_version is None and not nudged:
                # One reminder: no length is required, so a refusal over length is never a valid answer.
                nudged = True
                messages.append({"role": "user", "content": [{"type": "text", "text":
                    "No length is required. Do what I asked: use list_moments for moments, or save_cut "
                    "for a cut of any length. Then reply."}]})
                continue
            if t.moments_text:
                tail = None if t.saved_version is not None else "The cut was not changed."
                reply = "\n\n".join(x for x in (reply, t.moments_text, tail) if x)
            await _finish(t.db, t.assistant_id, reply, t.saved_version)
            yield sse("message", {"text": reply, "version": p.cut_version})
            return
        messages.append({"role": "user", "content": results})

    raise TurnRejected("Stopped after too many steps without finishing. The last saved version is intact.")


def _alternate(messages: list[dict]) -> list[dict]:
    """Anthropic requires user/assistant alternation starting with user; merge neighbours."""
    def blocks(content):
        return [{"type": "text", "text": content}] if isinstance(content, str) else list(content)
    out: list[dict] = []
    for m in messages:
        if not out and m["role"] != "user":
            continue
        if out and out[-1]["role"] == m["role"]:
            out[-1] = {"role": m["role"], "content": blocks(out[-1]["content"]) + blocks(m["content"])}
        else:
            out.append(dict(m))
    return out


router = APIRouter(prefix="/studio", tags=["studio"])


class ChatReq(BaseModel):
    message: str


@router.get("/assistant/provider")
async def assistant_provider():
    """Read-only: which assistant the Studio panel should use. Name only, never config."""
    return {"provider": provider()}


@router.post("/projects/{project_id}/assistant")
async def assistant(project_id: str, req: ChatReq, request: Request):
    user = current_user(request)
    if provider() != "claude":
        raise HTTPException(status_code=409, detail="The Claude editorial assistant is turned off on this server.")
    message = req.message.strip()
    if not message:
        raise HTTPException(status_code=400, detail="Message is empty")
    return StreamingResponse(
        run_turn(project_id, message, user), media_type="text/event-stream",
        # nginx must flush each event instead of buffering the stream.
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# ---------- Adapters: wired to OBTV.AI ----------

def _asset_label(filename: str) -> str:
    return re.sub(r"\.[A-Za-z0-9]{1,5}$", "", (filename or "").strip()) or "asset"


async def _generate_structured(*args, **kwargs):
    # Same local, JSON-constrained call the local assistant uses for brief resolution.
    from .services.llm import generate_response
    kwargs.setdefault("response_format", {"type": "json_object"})
    return await generate_response(*args, **kwargs)


async def load_project_adapter(t: Turn, user_message: str) -> Project:
    """Load project, target duration, media pool (with trims + transcript lines), latest cut
    version, and the editorial rules (locks, downvotes, brief requirements, readable sources)."""
    from .routers.project_chat import (
        _latest_revision, _sanitize_clips, _feedback_context, _eligible_sources_query,
    )
    from .services.editorial_brief import resolve_brief
    from . import source_availability

    db = t.db
    row = await db.get(ProjectRow, t.project_id)
    if row is None:
        raise TurnRejected("Project not found.")
    media_ids = [str(m) for m in (row.media_ids or []) if m]
    if not media_ids:
        raise TurnRejected("This project's media pool is empty. Add the programs to use in the Media Pool tab, "
                           "then send your request again. Nothing was changed.")

    # Editorial brief (original air date, exclusions, runtime) — resolved locally,
    # exactly as the local assistant does.
    user_rows = (await db.execute(
        select(ProjectChatMessage.content)
        .where(ProjectChatMessage.project_id == t.project_id, ProjectChatMessage.role == "user",
               ProjectChatMessage.id != t.assistant_id)
        .order_by(ProjectChatMessage.created_at)
    )).scalars().all()
    try:
        brief = await resolve_brief([u for u in user_rows if u], _generate_structured, scoped=True)
    except ValueError as e:
        raise TurnRejected(f"{e}. The draft cut is unchanged.")
    except Exception as e:  # noqa: BLE001 — local model unavailable
        logger.exception("brief resolution failed")
        raise TurnRejected("The editorial brief (air-date and exclusion requirements) could not be resolved "
                           f"by the local model: {e}. The draft cut is unchanged.")

    # No length anywhere: the turn lists moments and never edits the cut.
    # Only persist a new target when the CURRENT user message explicitly asks
    # for one (or no project target is set yet); never let an older chat
    # message clobber a manual Target edit made in the UI.
    from .services.editorial_brief import resolve_target_runtime
    current_msg = next((u for u in reversed(user_rows) if u), "")
    target, persist_target = resolve_target_runtime(
        row.target_runtime_seconds,
        brief.get("target_seconds"),
        current_msg,
    )
    if persist_target and target is not None:
        row.target_runtime_seconds = int(round(target))
        await db.commit()

    assets = (await db.execute(select(MediaAsset).where(MediaAsset.id.in_(media_ids)))).scalars().all()
    by_id = {a.id: a for a in assets}
    ordered = [by_id[m] for m in media_ids if m in by_id]
    labels: dict[str, str] = {}
    used: set[str] = set()
    for a in ordered:
        base = _asset_label(a.filename)
        label, n = base, 2
        while label in used:
            label, n = f"{base}#{n}", n + 1
        used.add(label)
        labels[a.id] = label

    seg_rows = (await db.execute(
        select(TranscriptSegment).where(TranscriptSegment.media_id.in_(list(by_id)))
        .order_by(TranscriptSegment.media_id, TranscriptSegment.start_time)
    )).scalars().all()
    # Same speaker resolution as the timeline's transcript (diarization label -> person).
    names: dict[tuple[str, str], str] = {}
    for mid, label, pid, name in (await db.execute(
        select(PersonAppearance.media_id, PersonAppearance.speaker_label, Person.id, Person.display_name)
        .join(Person, Person.id == PersonAppearance.person_id)
        .where(PersonAppearance.media_id.in_(list(by_id)), PersonAppearance.speaker_label.is_not(None))
    )).all():
        names[(mid, label)] = name or pid
    lines_by: dict[str, list[Line]] = {}
    for s in seg_rows:
        if not s.text:
            continue
        speaker = names.get((s.media_id, s.speaker or ""), s.speaker or "Unknown")
        lines_by.setdefault(s.media_id, []).append(Line(
            float(s.start_time), float(s.end_time or s.start_time), speaker,
            re.sub(r"\s+", " ", s.text).strip(), s.emotion or "",
        ))

    ranges = row.media_ranges or {}
    pool: list[PoolAsset] = []
    for a in ordered:
        lines = lines_by.get(a.id, [])
        duration = float(a.duration_seconds or (lines[-1].end if lines else 0.0))
        r = ranges.get(a.id) if isinstance(ranges, dict) else None
        trim_in, trim_out = 0.0, duration
        if isinstance(r, dict) and r.get("out") is not None:
            trim_in, trim_out = max(0.0, float(r.get("in") or 0)), min(duration, float(r["out"])) if duration else float(r["out"])
        pool.append(PoolAsset(labels[a.id], a.filename, duration, trim_in, trim_out, lines))

    p = Project(t.project_id, row.name, float(target) if target else None, pool)
    p.media_ids = {labels[m]: m for m in labels}
    p.filenames = {a.id: a.filename for a in ordered}
    t.assets = {labels[a.id]: a for a in ordered}

    # Latest cut and its locked clips.
    latest = await _latest_revision(db, t.project_id)
    if latest is not None:
        p.cut_version = latest.version
        stored = _sanitize_clips(latest.clips)
        extra = {c["media_id"] for c in stored} - set(labels)
        for c in stored:
            if c["media_id"] in extra:
                labels.setdefault(c["media_id"], _asset_label(c.get("filename") or c["media_id"]))
        for pos, c in enumerate(stored, 1):
            clip = Clip(labels[c["media_id"]], c["start_time"], c["end_time"], c.get("snippet") or "",
                        locked=bool(c.get("locked")))
            p.cut.append(clip)
            if clip.locked:
                p.locked.append((pos, clip))
                p.locked_rows[pos] = c

    # Downvoted spans (clip feedback), as the local assistant loads them.
    try:
        spans, _ = await _feedback_context(t.project_id, db)
    except Exception:  # noqa: BLE001 — same tolerance as the local assistant
        logger.exception("failed to load clip feedback — proceeding without it")
        spans = {}
    for mid, ss in spans.items():
        if mid in labels and mid in by_id:
            p.downvoted[labels[mid]] = sorted((float(a), float(b)) for a, b in ss)

    # Original-air-date and exclusion requirements (the local assistant's eligibility rules).
    year = brief.get("air_year")
    people = list(brief.get("excluded_people", []))
    sources = list(brief.get("excluded_sources", []))
    if year:
        p.requirements.append(f"Original air date must be in {year}.")
    if people:
        p.requirements.append("Exclude every source featuring: " + ", ".join(people) + ".")
    if sources:
        p.requirements.append("Exclude these sources: " + ", ".join(sources) + ".")
    if year or people or sources:
        eligible = set((await db.execute(_eligible_sources_query(media_ids, year, people + sources))).scalars().all())
        per_term: dict[str, set[str]] = {}
        for term in people + sources:
            per_term[term] = set((await db.execute(_eligible_sources_query(media_ids, None, [term]))).scalars().all())
        for a in ordered:
            if a.id in eligible:
                continue
            if a.status != "ready":
                reason = "analysis is not complete (not ready)"
            elif year and not (a.curator_original_air_date and a.curator_original_air_date.year == year):
                aired = a.curator_original_air_date.date().isoformat() if a.curator_original_air_date else "unknown"
                reason = f"original air date {aired} is not in {year}"
            else:
                hit = next((term for term, ok in per_term.items() if a.id not in ok), None)
                reason = f"matches the exclusion \"{hit}\"" if hit else "does not meet the brief's requirements"
            p.ineligible[labels[a.id]] = reason

    # Readable sources (bounded, cached probes — the existing source-availability checks).
    started = time.monotonic()
    for a in ordered:
        if time.monotonic() - started > SOURCE_CHECK_BUDGET:
            break  # the rest are verified at save time for the sources a cut actually uses
        state = await source_availability.check(db, a)
        if state["status"] != "available":
            p.unreadable[labels[a.id]] = state["reason"] or state["status"].replace("_", " ")
    await db.commit()
    return p


async def refresh_sources_adapter(t: Turn, p: Project, asset_ids: set) -> None:
    """Confirm readability of every source a proposed cut uses before validating it."""
    from . import source_availability
    for aid in asset_ids:
        asset = t.assets.get(aid)
        if asset is None:
            continue
        state = await source_availability.check(t.db, asset)
        if state["status"] == "available":
            p.unreadable.pop(aid, None)
        else:
            p.unreadable[aid] = state["reason"] or state["status"].replace("_", " ")
    await t.db.commit()


async def search_pool_adapter(t: Turn, p: Project, query: str, limit: int) -> list[dict]:
    """Call the existing semantic/visual search, filtered to p.pool asset ids and trim regions."""
    from .routers.search import semantic_search
    from .schemas import SearchQuery

    limit = max(1, min(int(limit or 20), 50))
    by_media = {p.media_ids[a.id]: a for a in p.pool}
    res = await semantic_search(
        SearchQuery(query=query, media_ids=list(by_media), search_type="combined", limit=min(limit * 3, 150)),
        db=t.db, request=None,
    )
    hits = []
    for r in res.results:
        a = by_media.get(r.media_id)
        if a is None:
            continue
        lo, hi = max(r.start_time, a.trim_in), min(r.end_time, a.trim_out)
        if hi <= lo:
            continue
        hits.append({
            "asset_id": a.id, "in_s": round(lo, 2), "out_s": round(hi, 2),
            "snippet": (r.snippet or "")[:400],
            "kind": "visual" if r.match_type == "visual" else "speech",
            "score": round(float(r.score), 3),
        })
        if len(hits) >= limit:
            break
    return hits


async def save_cut_version_adapter(t: Turn, p: Project, clips: list[Clip], summary: str) -> int:
    """Insert a new cut version row; return its version number. Earlier versions are never touched."""
    from .routers.project_chat import _lock_project_writes, _save_revision, _sanitize_clips
    from .routers.projects import touch_project
    from .routers.reels import _attach_thumbnails

    pool = {a.id: a for a in p.pool}
    rows: list[dict] = []
    fresh: list[dict] = []
    for pos, c in enumerate(clips, 1):
        if c.locked and pos in p.locked_rows:
            rows.append(dict(p.locked_rows[pos]))
            continue
        mid = p.media_ids[c.asset_id]
        excerpt = " ".join(l.text for l in pool[c.asset_id].lines if l.end > c.in_s and l.start < c.out_s)
        d = {
            "media_id": mid, "filename": p.filenames[mid],
            "start_time": round(c.in_s, 3), "end_time": round(c.out_s, 3),
            "snippet": excerpt[:200] or c.note or None, "thumbnail_url": None, "locked": False,
        }
        rows.append(d)
        fresh.append(d)
    await _attach_thumbnails(fresh, t.db)
    await _lock_project_writes(t.db, t.project_id)
    try:
        rev = await _save_revision(t.db, t.project_id, _sanitize_clips(rows), (summary or "").strip()[:500] or None,
                                   "assistant", assistant_id=t.assistant_id)
    except ValueError as e:
        await t.db.rollback()
        raise TurnRejected(str(e))
    await touch_project(t.db, t.project_id)
    await t.db.commit()
    t.saved_version = rev.version
    return rev.version


async def load_history_adapter(db, project_id: str) -> list[dict]:
    """Return prior turns as [{'role': 'user'|'assistant', 'content': str}, ...], last ~20 turns."""
    rows = (await db.execute(
        select(ProjectChatMessage)
        .where(ProjectChatMessage.project_id == project_id, ProjectChatMessage.status == "ready",
               ProjectChatMessage.content.is_not(None))
        .order_by(desc(ProjectChatMessage.created_at))
        .limit(HISTORY_TURNS * 2)
    )).scalars().all()
    return [{"role": m.role, "content": m.content} for m in reversed(rows) if m.content and m.content.strip()]


async def save_history_adapter(db, project_id: str, user_msg: str, user_id: str | None) -> str:
    """Persist the user's message and a running assistant row (the turn's status);
    the reply and its cut_version are written to that row when the turn finishes."""
    from .routers.projects import touch_project
    user_row = ProjectChatMessage(id=str(uuid.uuid4()), project_id=project_id, role="user",
                                  content=user_msg, status="ready", user_id=user_id)
    assistant_row = ProjectChatMessage(id=str(uuid.uuid4()), project_id=project_id, role="assistant",
                                       content=None, status="running", user_id=user_id)
    db.add(user_row)
    await db.flush()
    db.add(assistant_row)
    await touch_project(db, project_id)
    await db.commit()
    return assistant_row.id
