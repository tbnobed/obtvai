"""Claude-powered Social Potential analysis & clip selection (text-only).

SCOPED CLOUD EXCEPTION TO THE LOCAL-INFERENCE RULE (extended by project owner):
- Applies to Analyze Social Potential when SOCIAL_ANALYSIS_PROVIDER=claude
  (default). With SOCIAL_ANALYSIS_PROVIDER=local, the existing local worker
  task (tasks.social.score_social) is used unchanged.
- Only TEXT leaves the network: filename, duration, synopsis/topics, and
  compacted transcript blocks (block number, start second, speaker label or
  confirmed person name, on-camera flag from lip-sync, emotion, clip strength).
  No video, audio, frames, or thumbnails ever leave the network.

Env:
  ANTHROPIC_API_KEY
  SOCIAL_ANALYSIS_PROVIDER=claude|local (default claude; unknown -> local)
  SOCIAL_ANALYSIS_MODEL=claude-sonnet-5-5 (default current Sonnet)
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .identity_rules import is_machine_label
from .models import (
    FaceCluster,
    MediaAsset,
    Person,
    PersonAppearance,
    ProcessingJob,
    Scene,
    TranscriptSegment,
)

logger = logging.getLogger("obtv.social_analysis")

PLATFORMS = ("youtube", "instagram", "x", "facebook", "tiktok")
DEFAULT_MODEL = "claude-sonnet-5-5"
PROMPT_VERSION = "v1"
MAX_CLIPS_CAP = 15
INPUT_TOKEN_WARNING_THRESHOLD = 60_000
CLAUDE_TIMEOUT_SECONDS = 180.0
SHOT_NUDGE_SECONDS = 1.0


def clip_count_bounds(duration_seconds: float) -> tuple[int, int]:
    """Scale target clip count with duration: 3-5 under 1h, +3 per extra hour, capped at 15."""
    extra_hours = max(0, int(max(0.0, duration_seconds) // 3600))
    max_clips = min(MAX_CLIPS_CAP, 5 + 3 * extra_hours)
    min_clips = min(max_clips - 2, 3 + 3 * extra_hours)
    return min_clips, max_clips


def max_output_tokens_for(max_clips: int) -> int:
    """Budget output tokens for adaptive thinking + structured JSON output (13000 for 5 clips up to 15000 for 15)."""
    return 12000 + max(5, max_clips) * 200

# Server-enforced clip duration limits per platform (seconds).
PLATFORM_MIN_SECONDS = 5.0
PLATFORM_MAX_SECONDS: dict[str, float] = {
    "tiktok": 60.0,
    "instagram": 90.0,
    "facebook": 90.0,
    "x": 140.0,
    "youtube": 180.0,
}
SHORT_PLATFORMS = {"tiktok", "instagram"}

# Approximate USD per 1M tokens from Anthropic docs (used for job-log cost display).
# Verified against docs.anthropic.com for claude-sonnet-5-5 ($2 in, $10 out, $2.50 5m write, $0.10 hit).
_MODEL_PRICING: dict[str, tuple[float, float, float, float]] = {
    "claude-sonnet-5-5": (2.0, 10.0, 2.50, 0.10),
    "claude-opus-5-5": (4.0, 20.0, 5.00, 0.20),
    "claude-haiku-5-5": (0.10, 0.50, 0.125, 0.01),
}

# Minimum cacheable prefix tokens per model family (verified in Anthropic prompt-caching docs).
def min_cacheable_tokens(model: str) -> int:
    m = (model or "").lower()
    if any(k in m for k in ("5-5", "5-2", "5-1", "opus-5", "sonnet-5", "fable-5", "mythos-5")):
        return 512
    if "haiku" in m:
        return 2048
    return 1024


def provider() -> str:
    value = (os.getenv("SOCIAL_ANALYSIS_PROVIDER") or "claude").strip().lower()
    if value not in ("claude", "local"):
        raise ValueError(
            f"Invalid SOCIAL_ANALYSIS_PROVIDER={value!r} (expected 'claude' or 'local')"
        )
    return value


def model_name() -> str:
    return (os.getenv("SOCIAL_ANALYSIS_MODEL") or DEFAULT_MODEL).strip() or DEFAULT_MODEL


_client = None


def _anthropic():
    global _client
    if _client is None:
        from anthropic import AsyncAnthropic
        _client = AsyncAnthropic()
    return _client


# ── Transcript hash & block compaction ────────────────────────────────────────

def compute_transcript_hash(segments: list[TranscriptSegment]) -> str:
    """Deterministic hash of the transcript content so unchanged assets reuse saved results."""
    h = hashlib.sha256()
    for seg in segments:
        h.update(f"{round(float(seg.start_time), 2)}|{round(float(seg.end_time), 2)}|{seg.speaker or ''}|{seg.text or ''}\n".encode("utf-8"))
    return h.hexdigest()[:32]


def _ranges_overlap(a_start: float, a_end: float, b_start: float, b_end: float) -> bool:
    return a_start < b_end and b_start < a_end


def _pick_emotion(emotions: list[str]) -> str | None:
    counts: dict[str, int] = {}
    for e in emotions:
        e = e.strip().lower()
        if e and e != "neutral":
            counts[e] = counts.get(e, 0) + 1
    if not counts:
        return None
    return max(counts.items(), key=lambda kv: kv[1])[0]


async def build_transcript_blocks(
    db: AsyncSession,
    asset: MediaAsset,
    segments: list[TranscriptSegment],
) -> list[dict[str, Any]]:
    """Compact consecutive same-speaker segments into numbered ~10-15s blocks
    annotated with confirmed person name (or raw speaker label), on-camera status
    from lip-sync, emotion tag, and creative clip-strength score if present."""
    # Map speaker_label -> {display_name (confirmed only), off_camera, face_ranges}
    pa_rows = (
        await db.execute(
            select(PersonAppearance, Person)
            .join(Person, Person.id == PersonAppearance.person_id)
            .where(PersonAppearance.media_id == asset.id)
        )
    ).all()

    cluster_ids = {pa.face_cluster_id for pa, _ in pa_rows if pa.face_cluster_id}
    cluster_ranges: dict[str, list[tuple[float, float]]] = {}
    if cluster_ids:
        fc_rows = (
            await db.execute(
                select(FaceCluster).where(
                    FaceCluster.media_id == asset.id,
                    FaceCluster.cluster_id.in_(cluster_ids),
                )
            )
        ).scalars().all()
        for fc in fc_rows:
            rngs = []
            for a in fc.appearances or []:
                try:
                    rngs.append((float(a["start_time"]), float(a["end_time"])))
                except (KeyError, TypeError, ValueError):
                    continue
            cluster_ranges[fc.cluster_id] = rngs

    speaker_info: dict[str, dict[str, Any]] = {}
    for pa, person in pa_rows:
        if not pa.speaker_label:
            continue
        is_confirmed = bool(person.anchor or (isinstance(person.anchor_samples, list) and len(person.anchor_samples) > 0))
        confirmed_name = (
            person.display_name
            if is_confirmed and person.display_name and not is_machine_label(person.display_name)
            else None
        )
        has_face = bool(pa.face_cluster_id) and not bool(pa.off_camera)
        ranges = cluster_ranges.get(pa.face_cluster_id, []) if has_face and pa.face_cluster_id else []
        prev = speaker_info.get(pa.speaker_label)
        if prev is None:
            speaker_info[pa.speaker_label] = {
                "name": confirmed_name,
                "has_lipsync_face": has_face,
                "off_camera": bool(pa.off_camera),
                "face_ranges": list(ranges),
            }
        else:
            if confirmed_name and not prev["name"]:
                prev["name"] = confirmed_name
            if has_face:
                prev["has_lipsync_face"] = True
                prev["off_camera"] = False
                prev["face_ranges"].extend(ranges)

    # Creative clip-strength windows (from asset.creative["clips"], if present)
    creative_clips: list[tuple[float, float, int]] = []
    if isinstance(asset.creative, dict):
        for c in asset.creative.get("clips") or []:
            if not isinstance(c, dict) or c.get("strength") is None:
                continue
            try:
                creative_clips.append((float(c["start"]), float(c["end"]), int(c["strength"])))
            except (KeyError, TypeError, ValueError):
                continue

    # Merge consecutive same-speaker segments into compact ~10-15s blocks
    MAX_BLOCK_SECS = 15.0
    MAX_BLOCK_CHARS = 420
    MAX_GAP_SECS = 2.0

    grouped: list[dict[str, Any]] = []
    for seg in segments:
        txt = (seg.text or "").strip()
        if not txt:
            continue
        spk = seg.speaker or "Speaker"
        st = float(seg.start_time)
        en = float(seg.end_time)
        if grouped:
            last = grouped[-1]
            if (
                last["raw_speaker"] == spk
                and (st - last["end"]) <= MAX_GAP_SECS
                and (en - last["start"]) <= MAX_BLOCK_SECS
                and (len(last["text"]) + len(txt) + 1) <= MAX_BLOCK_CHARS
            ):
                last["end"] = max(last["end"], en)
                last["text"] = last["text"] + " " + txt
                if seg.emotion:
                    last["emotions"].append(seg.emotion)
                continue
        grouped.append({
            "raw_speaker": spk,
            "start": st,
            "end": en,
            "text": txt,
            "emotions": [seg.emotion] if seg.emotion else [],
        })

    blocks: list[dict[str, Any]] = []
    for idx, g in enumerate(grouped, start=1):
        info = speaker_info.get(g["raw_speaker"])
        speaker_display = (info["name"] if info and info["name"] else g["raw_speaker"])
        on_camera: bool | None = None
        if info is not None:
            if info["off_camera"] or not info["has_lipsync_face"]:
                on_camera = False
            elif info["face_ranges"]:
                on_camera = any(_ranges_overlap(g["start"], g["end"], rs, re) for rs, re in info["face_ranges"])
            else:
                on_camera = True

        emotion = _pick_emotion(g["emotions"])
        strength: int | None = None
        for cs, ce, cscore in creative_clips:
            if _ranges_overlap(g["start"], g["end"], cs, ce):
                strength = cscore if strength is None else max(strength, cscore)

        blocks.append({
            "num": idx,
            "start": g["start"],
            "end": g["end"],
            "speaker": speaker_display,
            "on_camera": on_camera,
            "emotion": emotion,
            "strength": strength,
            "text": g["text"],
        })
    return blocks


def format_blocks_for_prompt(blocks: list[dict[str, Any]]) -> str:
    """Render blocks compactly: `N|start_s|speaker|cam/off[|emotion][|sNN]: text`."""
    lines: list[str] = []
    for b in blocks:
        meta = [str(b["num"]), str(int(round(b["start"]))), b["speaker"]]
        if b["on_camera"] is True:
            meta.append("cam")
        elif b["on_camera"] is False:
            meta.append("off")
        if b["emotion"]:
            meta.append(b["emotion"])
        if b["strength"] is not None:
            meta.append(f"s{b['strength']}")
        lines.append(f"{'|'.join(meta)}: {b['text']}")
    return "\n".join(lines)


# ── Claude structured-output schema & request builder (reusable for Batch API) ─

SYSTEM_PROMPT = """You are a senior social media strategist and short-form video editor for a Christian television network (OBTV / TBN).
Your job is to evaluate a video's social media potential across 5 platforms (youtube, instagram, x, facebook, tiktok) AND pick the strongest standalone clip ranges from the numbered transcript blocks (following the clip count range given in the user message).

Transcript line format:
`block_number|start_second|speaker|cam_or_off[|emotion][|sNN]: text`
- `cam` = speaker is confirmed on camera (lip-synced); `off` = off-camera voiceover/narration. Prefer `cam` moments for Reels/TikTok/Shorts unless an off-camera line has an extraordinary hook.
- `sNN` (when present) = pre-computed clip-strength score (1-100).
- Speaker names are only shown for confirmed people; others appear as speaker labels (e.g. SPEAKER_00). Do NOT invent names.

Platform guidelines, target clip lengths, and hard limits:
- youtube: watch time, searchability, teaching/testimony clarity (target 45-120s, hard max 180s)
- instagram: Reels with strong visual/emotional hook in first 3s, complete thought (target 30-60s, hard max 90s)
- x: timely, quotable, conversation-starting moments (target 30-90s, hard max 140s)
- facebook: shareable encouragement, faith/family resonance (target 30-60s, hard max 90s)
- tiktok: immediate 3s hook, tight pacing, high energy or conviction (target 20-40s, hard max 60s)

Clip selection rules:
- Return the number of distinct, non-overlapping clips requested in the user message, spread across the full video, using `start_block` and `end_block` integers (1-based block numbers from the transcript). NEVER return timestamps.
- Aim for each platform's target length range above; never exceed its hard maximum.
- Every clip must open on a clear hook and land on a complete thought (never mid-sentence).
- If a clip runs longer than TikTok's target/limit (20-40s, max 60s) or Reels/Facebook's target/limit (30-60s, max 90s) and also fits those platforms, provide `short_end_block` (an earlier block where the thought lands cleanly within the shorter platform's target/limit); otherwise set `short_end_block` to null.
- Keep verdicts to 1 blunt sentence, strengths/weaknesses to 2-3 concise bullets, captions ready-to-post and authentic to Christian audiences, and 3-5 hashtags per platform.
- Score all 5 platforms honestly and differentiate them where the content genuinely fits some platforms better than others.
- Return the complete result as valid JSON matching the required output schema."""

# Structured-output JSON Schema for `output_config.format` (type: "json_schema").
# Complies with Anthropic's constrained-decoding subset: additionalProperties=False
# on every object, no numerical/string/array-length constraints beyond minItems<=1
# (all bounds are documented in descriptions and enforced server-side).
SOCIAL_OUTPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["platforms", "clips"],
    "additionalProperties": False,
    "properties": {
        "platforms": {
            "type": "array",
            "description": "Exactly 5 entries, one for each platform: youtube, instagram, x, facebook, tiktok.",
            "minItems": 1,
            "items": {
                "type": "object",
                "required": [
                    "platform",
                    "score",
                    "verdict",
                    "strengths",
                    "weaknesses",
                    "best_format",
                    "suggested_caption",
                    "hashtags",
                ],
                "additionalProperties": False,
                "properties": {
                    "platform": {"type": "string", "enum": list(PLATFORMS)},
                    "score": {"type": "number", "description": "Score from 0 to 100."},
                    "verdict": {"type": "string", "description": "1 blunt sentence (max 240 chars)."},
                    "strengths": {
                        "type": "array",
                        "description": "2 to 3 concise bullets.",
                        "items": {"type": "string"},
                        "minItems": 1,
                    },
                    "weaknesses": {
                        "type": "array",
                        "description": "2 to 3 concise bullets.",
                        "items": {"type": "string"},
                        "minItems": 1,
                    },
                    "best_format": {"type": "string", "description": "Best format for this platform (max 200 chars)."},
                    "suggested_caption": {"type": "string", "description": "Ready-to-post caption (max 420 chars)."},
                    "hashtags": {
                        "type": "array",
                        "description": "3 to 5 relevant hashtags.",
                        "items": {"type": "string"},
                        "minItems": 1,
                    },
                },
            },
        },
        "clips": {
            "type": "array",
            "description": f"3 to {MAX_CLIPS_CAP} distinct, non-overlapping clips matching the requested count.",
            "minItems": 1,
            "items": {
                "type": "object",
                "required": ["start_block", "end_block", "short_end_block", "title", "hook", "platforms"],
                "additionalProperties": False,
                "properties": {
                    "start_block": {"type": "integer", "description": "1-based start block number (>= 1)."},
                    "end_block": {"type": "integer", "description": "1-based end block number (>= start_block)."},
                    "short_end_block": {
                        "type": ["integer", "null"],
                        "description": "Optional earlier 1-based end block for short platforms (TikTok 20-40s / max 60s; Reels & Facebook 30-60s / max 90s), or null.",
                    },
                    "title": {"type": "string", "description": "Short clip title (max 90 chars)."},
                    "hook": {"type": "string", "description": "Opening hook summary (max 180 chars)."},
                    "platforms": {
                        "type": "array",
                        "minItems": 1,
                        "items": {"type": "string", "enum": list(PLATFORMS)},
                    },
                },
            },
        },
    },
}


def _estimate_tokens(text: str) -> int:
    return max(1, len(text) // 4)


def build_claude_request(
    asset: MediaAsset,
    blocks: list[dict[str, Any]],
    *,
    model: str | None = None,
) -> dict[str, Any]:
    """Build the Messages API payload using structured outputs (`output_config.format`).
    Reusable for both single-asset calls and future Anthropic Message Batches API bulk runs."""
    use_model = model or model_name()
    duration = float(asset.duration_seconds or 0.0)
    min_clips, max_clips = clip_count_bounds(duration)
    header = [
        f"Video: {asset.filename} (duration {int(round(duration))}s, {len(blocks)} blocks)",
        f"Requested clips: {min_clips} to {max_clips} distinct, non-overlapping clips across the video.",
    ]
    if asset.synopsis:
        header.append(f"Synopsis: {asset.synopsis[:600]}")
    if asset.topics:
        topics = asset.topics if isinstance(asset.topics, list) else []
        if topics:
            header.append("Topics: " + ", ".join(str(t) for t in topics[:10]))

    user_text = "\n".join(header) + "\n\nTranscript blocks:\n" + format_blocks_for_prompt(blocks)

    # Cache the static system prompt ONLY if it meets the model's minimum
    # cacheable token threshold (512 tokens on claude-sonnet-5-5).
    prefix_tokens = _estimate_tokens(SYSTEM_PROMPT)
    system_block: dict[str, Any] = {"type": "text", "text": SYSTEM_PROMPT}
    if prefix_tokens >= min_cacheable_tokens(use_model):
        system_block["cache_control"] = {"type": "ephemeral"}

    return {
        "model": use_model,
        "max_tokens": max_output_tokens_for(max_clips),
        "system": [system_block],
        "output_config": {
            "effort": "medium",
            "format": {
                "type": "json_schema",
                "schema": SOCIAL_OUTPUT_SCHEMA,
            },
        },
        "messages": [{"role": "user", "content": user_text}],
    }


def build_batch_request(
    asset: MediaAsset,
    blocks: list[dict[str, Any]],
    *,
    model: str | None = None,
) -> dict[str, Any]:
    """Hook for future bulk social analysis via Anthropic's Message Batches API
    (`client.messages.batches.create(requests=[...])`, 50% token discount).
    Not wired to a UI/endpoint yet."""
    return {
        "custom_id": f"social-{asset.id}",
        "params": build_claude_request(asset, blocks, model=model),
    }


# ── Parsing, shot-boundary nudging & platform validation ─────────────────────

def _nudge_to_shot(t: float, boundaries: list[float], *, max_delta: float = SHOT_NUDGE_SECONDS) -> tuple[float, bool]:
    if not boundaries:
        return round(t, 3), False
    best = min(boundaries, key=lambda b: abs(b - t))
    if abs(best - t) <= max_delta:
        return round(best, 3), True
    return round(t, 3), False


def _clamp_score(v: Any) -> float:
    try:
        return round(max(0.0, min(100.0, float(v))), 1)
    except (TypeError, ValueError):
        return 0.0


def _str_list(v: Any, limit: int = 5, maxlen: int = 200) -> list[str]:
    if not isinstance(v, list):
        return []
    return [str(x).strip()[:maxlen] for x in v if str(x).strip()][:limit]


def _fit_platform_range(
    blocks: list[dict[str, Any]],
    start_idx: int,
    end_idx: int,
    short_end_idx: int | None,
    platform: str,
    boundaries: list[float],
    duration: float,
) -> dict[str, float] | None:
    """Validate and compute exact (start_time, end_time) for one platform,
    enforcing platform max/min lengths and nudging to shot boundaries <=1s."""
    max_s = PLATFORM_MAX_SECONDS[platform]
    raw_start = blocks[start_idx]["start"]
    start_t, _ = _nudge_to_shot(raw_start, boundaries)
    if duration > 0:
        start_t = max(0.0, min(start_t, duration - PLATFORM_MIN_SECONDS))

    # Prefer short_end_block for short platforms when full range exceeds limit
    cand_end_idx = end_idx
    if (
        short_end_idx is not None
        and start_idx <= short_end_idx < end_idx
        and (platform in SHORT_PLATFORMS or (blocks[end_idx]["end"] - start_t) > max_s)
    ):
        cand_end_idx = short_end_idx

    # If still over the platform's max, step back to the latest block that fits
    while cand_end_idx > start_idx and (blocks[cand_end_idx]["end"] - start_t) > max_s:
        cand_end_idx -= 1

    raw_end = blocks[cand_end_idx]["end"]
    end_t, _ = _nudge_to_shot(raw_end, boundaries)
    if end_t - start_t > max_s:
        end_t = round(min(raw_end, start_t + max_s), 3)
    if duration > 0:
        end_t = min(end_t, duration)
    if end_t - start_t < PLATFORM_MIN_SECONDS:
        return None
    return {"start_time": round(start_t, 3), "end_time": round(end_t, 3)}


def parse_tool_payload(
    payload: dict[str, Any],
    blocks: list[dict[str, Any]],
    scenes: list[Scene],
    duration: float,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Convert Claude's tool call payload into validated (social_scores, clips)."""
    # 1. Platform scores
    by_platform: dict[str, dict[str, Any]] = {}
    for e in payload.get("platforms") or []:
        if not isinstance(e, dict):
            continue
        p = str(e.get("platform", "")).strip().lower()
        if p not in PLATFORMS or p in by_platform:
            continue
        by_platform[p] = {
            "platform": p,
            "score": _clamp_score(e.get("score")),
            "verdict": (str(e.get("verdict") or "").strip()[:300] or None),
            "strengths": _str_list(e.get("strengths"), limit=4),
            "weaknesses": _str_list(e.get("weaknesses"), limit=4),
            "best_format": (str(e.get("best_format") or "").strip()[:300] or None),
            "suggested_caption": (str(e.get("suggested_caption") or "").strip()[:500] or None),
            "hashtags": _str_list(e.get("hashtags"), limit=8, maxlen=60),
        }
    scores = [by_platform[p] for p in PLATFORMS if p in by_platform]
    if not scores:
        raise RuntimeError("Claude returned no usable platform scores")

    # 2. Shot boundaries from scenes
    boundaries = sorted({
        round(float(t), 3)
        for s in scenes
        for t in (s.start_time, s.end_time)
        if t is not None and float(t) >= 0.0
    })

    # 3. Clips: map block numbers -> exact segment times -> nudge <=1s -> validate per platform
    _, max_clips = clip_count_bounds(duration)
    n_blocks = len(blocks)
    clips: list[dict[str, Any]] = []
    for idx, c in enumerate((payload.get("clips") or [])[:max_clips], start=1):
        if not isinstance(c, dict) or not n_blocks:
            continue
        try:
            sb = max(1, min(n_blocks, int(c["start_block"])))
            eb = max(sb, min(n_blocks, int(c["end_block"])))
        except (KeyError, TypeError, ValueError):
            continue
        seb_raw = c.get("short_end_block")
        seb: int | None = None
        if seb_raw is not None:
            try:
                v = int(seb_raw)
                if sb <= v < eb:
                    seb = v
            except (TypeError, ValueError):
                seb = None

        raw_platforms = [
            str(p).strip().lower()
            for p in (c.get("platforms") or [])
            if str(p).strip().lower() in PLATFORMS
        ]
        # Preserve order, deduplicate
        seen_p: list[str] = []
        for p in raw_platforms:
            if p not in seen_p:
                seen_p.append(p)
        if not seen_p:
            seen_p = ["youtube"]

        start_t, nudged_start = _nudge_to_shot(blocks[sb - 1]["start"], boundaries)
        end_t, nudged_end = _nudge_to_shot(blocks[eb - 1]["end"], boundaries)
        if duration > 0:
            start_t = max(0.0, min(start_t, duration))
            end_t = min(end_t, duration)
        if end_t - start_t < PLATFORM_MIN_SECONDS:
            continue

        short_end_t: float | None = None
        if seb is not None:
            st_cand, _ = _nudge_to_shot(blocks[seb - 1]["end"], boundaries)
            if duration > 0:
                st_cand = min(st_cand, duration)
            if st_cand - start_t >= PLATFORM_MIN_SECONDS and st_cand < end_t:
                short_end_t = round(st_cand, 3)

        platform_ranges: dict[str, dict[str, float]] = {}
        valid_platforms: list[str] = []
        for p in seen_p:
            rng = _fit_platform_range(
                blocks, sb - 1, eb - 1, (seb - 1) if seb is not None else None,
                p, boundaries, duration,
            )
            if rng is not None:
                platform_ranges[p] = rng
                valid_platforms.append(p)
        if not valid_platforms:
            continue

        clips.append({
            "id": f"clip-{idx}",
            "title": str(c.get("title") or f"Clip {idx}").strip()[:120],
            "hook": str(c.get("hook") or "").strip()[:220],
            "start_block": sb,
            "end_block": eb,
            "short_end_block": seb,
            "start_time": round(start_t, 3),
            "end_time": round(end_t, 3),
            "short_end_time": short_end_t,
            "nudged_start": nudged_start,
            "nudged_end": nudged_end,
            "platforms": valid_platforms,
            "platform_ranges": platform_ranges,
        })

    if not clips:
        raise RuntimeError("Claude returned no valid clip ranges after block/platform validation")

    return scores, clips


def _format_claude_error(exc: Exception) -> str:
    """Turn Anthropic SDK / validation exceptions into a concise user-facing reason."""
    name = type(exc).__name__
    msg = str(exc).strip()
    if name == "AuthenticationError":
        return "Anthropic API authentication failed — check ANTHROPIC_API_KEY."
    if name == "PermissionDeniedError":
        return f"Anthropic API permission denied: {msg[:300]}"
    if name == "APITimeoutError":
        return f"Anthropic API request timed out after {int(CLAUDE_TIMEOUT_SECONDS)}s."
    if name == "RateLimitError":
        return "Anthropic API rate limit exceeded — please retry shortly."
    if name == "APIConnectionError":
        return f"Could not reach Anthropic API: {msg[:300]}"
    if name == "APIStatusError":
        status = getattr(exc, "status_code", None)
        prefix = f"Anthropic API error (HTTP {status})" if status else "Anthropic API error"
        return f"{prefix}: {msg[:400]}"
    return msg[:500] or name


def _usage_dict(usage: Any, model: str) -> dict[str, Any]:
    inp = int(getattr(usage, "input_tokens", 0) or 0)
    out = int(getattr(usage, "output_tokens", 0) or 0)
    c_write = int(getattr(usage, "cache_creation_input_tokens", 0) or 0)
    c_read = int(getattr(usage, "cache_read_input_tokens", 0) or 0)
    prices = _MODEL_PRICING.get(model)
    cost = None
    if prices:
        p_in, p_out, p_cw, p_cr = prices
        cost = round(
            (inp * p_in + out * p_out + c_write * p_cw + c_read * p_cr) / 1_000_000.0,
            6,
        )
    return {
        "input_tokens": inp,
        "output_tokens": out,
        "cache_creation_input_tokens": c_write,
        "cache_read_input_tokens": c_read,
        "estimated_cost_usd": cost,
    }


def _extract_structured_payload(resp: Any) -> dict[str, Any]:
    """Extract and parse the JSON object from a structured-output Messages response."""
    stop_reason = getattr(resp, "stop_reason", None)
    if stop_reason == "refusal":
        raise ValueError("Claude refused the social analysis request (stop_reason=refusal)")
    if stop_reason == "max_tokens":
        raise ValueError("Claude output was truncated at max_tokens before completing JSON")

    raw_text = "".join(
        getattr(block, "text", "") or ""
        for block in (resp.content or [])
        if getattr(block, "type", None) == "text"
    ).strip()
    if not raw_text:
        raise ValueError(f"Claude returned no text content (stop_reason={stop_reason})")
    try:
        parsed = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Claude returned invalid JSON ({exc.msg})") from exc
    if not isinstance(parsed, dict):
        raise ValueError("Claude structured output was not a JSON object")
    return parsed


def _merge_usage(acc: dict[str, Any] | None, cur: dict[str, Any], model: str) -> dict[str, Any]:
    if acc is None:
        return cur
    inp = acc["input_tokens"] + cur["input_tokens"]
    out = acc["output_tokens"] + cur["output_tokens"]
    c_write = acc["cache_creation_input_tokens"] + cur["cache_creation_input_tokens"]
    c_read = acc["cache_read_input_tokens"] + cur["cache_read_input_tokens"]
    prices = _MODEL_PRICING.get(model)
    cost = None
    if prices:
        p_in, p_out, p_cw, p_cr = prices
        cost = round((inp * p_in + out * p_out + c_write * p_cw + c_read * p_cr) / 1_000_000.0, 6)
    return {
        "input_tokens": inp,
        "output_tokens": out,
        "cache_creation_input_tokens": c_write,
        "cache_read_input_tokens": c_read,
        "estimated_cost_usd": cost,
    }


# ── Background job runner (runs in API container) ────────────────────────────

async def run_claude_social_job(media_id: str, job_id: str) -> None:
    """Execute Claude social analysis and persist scores, clips, transcript hash,
    and token usage on the ProcessingJob and MediaAsset rows."""
    from .database import AsyncSessionLocal

    async with AsyncSessionLocal() as db:
        job = await db.get(ProcessingJob, job_id)
        asset = await db.get(MediaAsset, media_id)
        if not job or not asset:
            return
        try:
            job.status = "running"
            job.started_at = datetime.utcnow()
            job.progress = 10.0
            logs = list(job.logs or [])
            use_model = model_name()
            logs.append(f"Preparing transcript blocks for Claude ({use_model})")
            job.logs = logs
            await db.commit()

            segments = (
                await db.execute(
                    select(TranscriptSegment)
                    .where(TranscriptSegment.media_id == media_id)
                    .order_by(TranscriptSegment.start_time)
                )
            ).scalars().all()
            if not segments:
                raise RuntimeError("No transcript available — transcribe the video first")

            t_hash = compute_transcript_hash(segments)
            blocks = await build_transcript_blocks(db, asset, segments)
            if not blocks:
                raise RuntimeError("Transcript has no text segments to analyze")

            scenes = (
                await db.execute(
                    select(Scene)
                    .where(Scene.media_id == media_id)
                    .order_by(Scene.start_time)
                )
            ).scalars().all()

            if not (os.getenv("ANTHROPIC_API_KEY") or "").strip():
                raise RuntimeError("ANTHROPIC_API_KEY is not configured")

            duration = float(asset.duration_seconds or 0.0)
            req = build_claude_request(asset, blocks, model=use_model)
            cached_sys = "cache_control" in (req["system"][0] if req.get("system") else {})
            est_input_tokens = _estimate_tokens(
                json.dumps(SOCIAL_OUTPUT_SCHEMA) + SYSTEM_PROMPT + req["messages"][0]["content"]
            )
            logs = list(job.logs or [])
            logs.append(
                f"Compacted {len(segments)} segments into {len(blocks)} blocks"
                + ("; system cache enabled" if cached_sys else "; system below cache minimum")
            )
            if est_input_tokens > INPUT_TOKEN_WARNING_THRESHOLD:
                warn = (
                    f"Warning: large transcript (~{est_input_tokens:,} estimated input tokens, "
                    f"above {INPUT_TOKEN_WARNING_THRESHOLD:,} threshold) — sending full compacted transcript"
                )
                logger.warning("Social analysis %s (%s): %s", media_id, asset.filename, warn)
                logs.append(warn)
            job.logs = logs
            job.progress = 35.0
            await db.commit()

            scores = None
            clips = None
            usage: dict[str, Any] | None = None
            last_invalid: Exception | None = None
            for attempt in (1, 2):
                resp = await _anthropic().messages.create(**req, timeout=CLAUDE_TIMEOUT_SECONDS)
                usage = _merge_usage(usage, _usage_dict(resp.usage, use_model), use_model)
                try:
                    payload = _extract_structured_payload(resp)
                    scores, clips = parse_tool_payload(payload, blocks, scenes, duration)
                    last_invalid = None
                    break
                except (ValueError, RuntimeError) as exc:
                    last_invalid = exc
                    if attempt == 1:
                        logger.warning(
                            "Social analysis %s attempt 1 invalid (%s); retrying once",
                            media_id,
                            exc,
                        )
                        logs = list(job.logs or [])
                        logs.append(f"Attempt 1 returned invalid output ({exc}); retrying once")
                        job.logs = logs
                        await db.commit()
            if last_invalid is not None or scores is None or clips is None or usage is None:
                raise RuntimeError(str(last_invalid or "Claude returned invalid social analysis output"))

            total_input_tokens = (
                usage["input_tokens"]
                + usage["cache_creation_input_tokens"]
                + usage["cache_read_input_tokens"]
            )

            asset.social_scores = scores
            asset.social_analysis = {
                "version": PROMPT_VERSION,
                "transcript_hash": t_hash,
                "provider": "claude",
                "model": use_model,
                "analyzed_at": datetime.utcnow().isoformat() + "Z",
                "block_count": len(blocks),
                "usage": usage,
                "clips": clips,
            }

            cost_str = f" (~${usage['estimated_cost_usd']:.4f})" if usage["estimated_cost_usd"] is not None else ""
            logs = list(job.logs or [])
            if total_input_tokens > INPUT_TOKEN_WARNING_THRESHOLD:
                actual_warn = (
                    f"Warning: actual input tokens ({total_input_tokens:,}) exceeded "
                    f"{INPUT_TOKEN_WARNING_THRESHOLD:,} threshold"
                )
                logger.warning("Social analysis %s (%s): %s", media_id, asset.filename, actual_warn)
                logs.append(actual_warn)
            logs.append(
                f"Tokens ({use_model}): input={usage['input_tokens']}, output={usage['output_tokens']}, "
                f"cache_read={usage['cache_read_input_tokens']}, cache_write={usage['cache_creation_input_tokens']}{cost_str}"
            )
            logs.append(f"Saved {len(scores)} platform scores and {len(clips)} suggested clips")
            job.logs = logs
            job.params = {**(job.params or {}), "provider": "claude", "model": use_model, "usage": usage}
            job.status = "success"
            job.progress = 100.0
            job.finished_at = datetime.utcnow()
            await db.commit()
        except Exception as exc:
            reason = _format_claude_error(exc)
            logger.exception("Claude social analysis failed for %s: %s", media_id, reason)
            await db.rollback()
            job = await db.get(ProcessingJob, job_id)
            if job:
                logs = list(job.logs or [])
                logs.append(f"Error: {reason}")
                job.logs = logs
                job.status = "error"
                job.error_message = reason[:1000]
                job.finished_at = datetime.utcnow()
                await db.commit()
