"""Smart reframing (Follow speaker / Fit with blurred background / Center crop)
and safe-area ASS captioning for social video renders.

Runs on the GPU worker for `follow_speaker` (using InsightFace SCRFD + ArcFace
from tasks.face_detect matched against the asset's stored lip-sync speaker ->
face_cluster embeddings), and on CPU for `fit_blur`, `center_crop`, and `16:9`.
"""
from __future__ import annotations

import json
import math
import subprocess
from typing import Any

ASPECT_DIMS: dict[str, tuple[int, int]] = {
    "9:16": (1080, 1920),
    "4:5": (1080, 1350),
    "1:1": (1080, 1080),
    "16:9": (1920, 1080),
}

SAMPLE_FPS = 4.0
MAX_DECODE_HEIGHT = 720
SPEAKER_SIM_MIN = 0.40
SPEAKER_SIM_MARGIN = 0.08


def probe_video_dims(path: str) -> tuple[int, int]:
    out = subprocess.check_output(
        [
            "ffprobe", "-v", "error", "-select_streams", "v:0",
            "-show_entries", "stream=width,height", "-of", "json", path,
        ],
        timeout=30,
    )
    st = json.loads(out)["streams"][0]
    return int(st["width"]), int(st["height"])


def _even(v: float) -> int:
    n = int(round(v))
    return max(2, n - (n % 2))


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def _compute_crop_box(
    src_w: int,
    src_h: int,
    out_w: int,
    out_h: int,
    cx: float | None = None,
    cy: float | None = None,
    face_h: float | None = None,
) -> tuple[int, int, int, int]:
    """Compute (x, y, w, h) crop in source pixels for target aspect out_w:out_h.
    When (cx, cy) is provided, centers horizontally on cx and places cy in the
    upper third (~0.32 from top) with headroom."""
    target_ar = out_w / out_h
    src_ar = src_w / src_h

    if src_ar >= target_ar:
        crop_h = float(src_h)
        crop_w = crop_h * target_ar
    else:
        crop_w = float(src_w)
        crop_h = crop_w / target_ar

    # Gentle headroom zoom (up to 1.10x) only when source is >=1080p and face is
    # vertically off-center so we can place it cleanly in the upper third.
    if cy is not None and src_h >= 1080 and src_ar >= target_ar:
        ideal_y = cy - 0.32 * crop_h
        if abs(ideal_y) > 0.04 * src_h and (face_h is None or face_h < 0.35 * crop_h):
            zoom = 1.08
            crop_h = crop_h / zoom
            crop_w = crop_w / zoom

    w = min(src_w, _even(crop_w))
    h = min(src_h, _even(crop_h))

    if cx is None:
        x = (src_w - w) // 2
    else:
        x = int(round(_clamp(cx - w / 2.0, 0.0, float(src_w - w))))

    if cy is None:
        y = (src_h - h) // 2
    else:
        # Target face center at 32% from top (upper third with headroom above head)
        y = int(round(_clamp(cy - 0.32 * h, 0.0, float(src_h - h))))

    x = max(0, min(src_w - w, x - (x % 2)))
    y = max(0, min(src_h - h, y - (y % 2)))
    return x, y, w, h


def _load_shots(db, media_id: str, start: float, end: float) -> list[tuple[float, float]]:
    """Return shot intervals (relative to clip start, in seconds) covering [0, end-start]."""
    from sqlalchemy import text

    clip_dur = max(0.1, end - start)
    rows = db.execute(
        text("""
            SELECT start_time, end_time FROM scenes
            WHERE media_id = :mid AND end_time > :s AND start_time < :e
            ORDER BY start_time
        """),
        {"mid": media_id, "s": start, "e": end},
    ).fetchall()

    raw: list[tuple[float, float]] = []
    for s_t, e_t in rows:
        rs = max(0.0, float(s_t) - start)
        re_ = min(clip_dur, float(e_t) - start)
        if re_ - rs > 0.05:
            raw.append((rs, re_))

    if not raw:
        return [(0.0, clip_dur)]

    # Merge tiny slivers (<0.35s) into their neighbor and ensure full coverage
    merged: list[list[float]] = [[0.0, raw[0][1]]]
    for rs, re_ in raw[1:]:
        if rs > merged[-1][1] + 0.05:
            merged[-1][1] = rs
        if re_ - rs < 0.35:
            merged[-1][1] = re_
        else:
            merged.append([rs, re_])
    merged[-1][1] = clip_dur
    return [(round(a, 3), round(b, 3)) for a, b in merged if b - a >= 0.1]


def _load_speaker_embeddings(db, media_id: str):
    """Map speaker_label -> {embs: list[np.ndarray], off_camera: bool} from stored
    lip-sync results (speaker_face_sync + person_appearances + face_clusters)."""
    import numpy as np
    from sqlalchemy import text

    clusters: dict[str, Any] = {}
    for cid, emb in db.execute(
        text("SELECT cluster_id, embedding FROM face_clusters WHERE media_id = :mid AND embedding IS NOT NULL"),
        {"mid": media_id},
    ).fetchall():
        try:
            v = np.asarray(emb, dtype=np.float32)
            n = float(np.linalg.norm(v))
            if n > 0:
                clusters[str(cid)] = v / n
        except Exception:
            continue

    info: dict[str, dict[str, Any]] = {}

    def _add(spk: str | None, cid: str | None, off_cam: bool = False):
        if not spk:
            return
        rec = info.setdefault(spk, {"embs": [], "off_camera": off_cam})
        if cid and str(cid) in clusters:
            rec["embs"].append(clusters[str(cid)])
            rec["off_camera"] = False
        elif off_cam and not rec["embs"]:
            rec["off_camera"] = True

    for spk, cid, off_cam in db.execute(
        text("SELECT speaker_label, face_cluster_id, off_camera FROM person_appearances WHERE media_id = :mid"),
        {"mid": media_id},
    ).fetchall():
        _add(spk, cid, bool(off_cam))

    try:
        for spk, cid in db.execute(
            text("SELECT speaker_label, face_cluster_id FROM speaker_face_sync WHERE media_id = :mid ORDER BY synced_seconds DESC"),
            {"mid": media_id},
        ).fetchall():
            _add(spk, cid, False)
    except Exception:
        pass

    return info


def _load_clip_speakers(db, media_id: str, start: float, end: float) -> list[tuple[float, float, str]]:
    from sqlalchemy import text
    rows = db.execute(
        text("""
            SELECT start_time, end_time, speaker FROM transcript_segments
            WHERE media_id = :mid AND end_time > :s AND start_time < :e AND speaker IS NOT NULL
            ORDER BY start_time
        """),
        {"mid": media_id, "s": start, "e": end},
    ).fetchall()
    return [
        (max(0.0, float(s) - start), min(end - start, float(e) - start), str(spk))
        for s, e, spk in rows
    ]


def _dominant_speaker(segs: list[tuple[float, float, str]], s_start: float, s_end: float) -> str | None:
    totals: dict[str, float] = {}
    for ts, te, spk in segs:
        ov = min(te, s_end) - max(ts, s_start)
        if ov > 0:
            totals[spk] = totals.get(spk, 0.0) + ov
    if not totals:
        return None
    return max(totals.items(), key=lambda kv: kv[1])[0]


def _decode_sample_frames(src: str, start: float, dur: float, src_w: int, src_h: int):
    """Decode sampled frames at SAMPLE_FPS for face detection. Returns (frames, scale_x, scale_y)."""
    import numpy as np

    if src_h > MAX_DECODE_HEIGHT:
        dec_h = MAX_DECODE_HEIGHT
        dec_w = _even(src_w * (dec_h / src_h))
    else:
        dec_w, dec_h = _even(src_w), _even(src_h)

    cmd = [
        "ffmpeg", "-v", "error", "-nostdin",
        "-ss", f"{start:.3f}", "-i", src,
        "-t", f"{dur:.3f}", "-an",
        "-vf", f"fps={SAMPLE_FPS},scale={dec_w}:{dec_h}",
        "-f", "rawvideo", "-pix_fmt", "bgr24", "pipe:1",
    ]
    raw = subprocess.run(cmd, capture_output=True, timeout=180).stdout
    frame_bytes = dec_w * dec_h * 3
    n = len(raw) // frame_bytes
    if n == 0:
        return None, 1.0, 1.0
    frames = np.frombuffer(raw[: n * frame_bytes], dtype=np.uint8).reshape(n, dec_h, dec_w, 3)
    return frames, src_w / dec_w, src_h / dec_h


def plan_follow_speaker(
    db,
    media_id: str,
    src: str,
    start: float,
    end: float,
    src_w: int,
    src_h: int,
    aspect: str,
) -> list[dict[str, Any]]:
    """Analyze each shot in [start, end] on GPU with InsightFace SCRFD + ArcFace
    and return a per-shot crop/fit_blur plan with steady framing and smooth pans."""
    import numpy as np
    from tasks.face_detect import _load_face_app, MIN_DET_SCORE

    out_w, out_h = ASPECT_DIMS.get(aspect, (1080, 1920))
    clip_dur = max(0.1, end - start)
    shots = _load_shots(db, media_id, start, end)

    # If target matches source aspect (e.g. 16:9 -> 16:9), no reframing needed.
    if abs((src_w / src_h) - (out_w / out_h)) < 0.05:
        x, y, w, h = _compute_crop_box(src_w, src_h, out_w, out_h)
        return [{"start": 0.0, "end": clip_dur, "mode": "crop", "x": x, "y": y, "w": w, "h": h}]

    frames, sx, sy = _decode_sample_frames(src, start, clip_dur, src_w, src_h)
    if frames is None or len(frames) == 0:
        return [{"start": 0.0, "end": clip_dur, "mode": "fit_blur"}]

    face_app = _load_face_app()
    spk_embs = _load_speaker_embeddings(db, media_id)
    clip_segs = _load_clip_speakers(db, media_id, start, end)

    _, _, base_crop_w, _ = _compute_crop_box(src_w, src_h, out_w, out_h)
    min_side_dec = max(24.0, 32.0 / max(sx, sy))

    # Run SCRFD + ArcFace once across sampled frames
    frame_dets: list[list[tuple[list[float], Any]]] = []
    for fi in range(len(frames)):
        dets = []
        for f in face_app.get(frames[fi]):
            if float(f.det_score) < MIN_DET_SCORE:
                continue
            bx1, by1, bx2, by2 = [float(v) for v in f.bbox]
            if (bx2 - bx1) < min_side_dec or (by2 - by1) < min_side_dec:
                continue
            emb = getattr(f, "normed_embedding", None)
            emb_v = np.asarray(emb, dtype=np.float32) if emb is not None else None
            # Scale box back to source pixel coordinates
            dets.append(([bx1 * sx, by1 * sy, bx2 * sx, by2 * sy], emb_v))
        frame_dets.append(dets)

    plan: list[dict[str, Any]] = []
    n_frames = len(frames)

    for s_start, s_end in shots:
        f_lo = max(0, min(n_frames - 1, int(math.floor(s_start * SAMPLE_FPS))))
        f_hi = max(f_lo + 1, min(n_frames, int(math.ceil(s_end * SAMPLE_FPS))))
        shot_indices = list(range(f_lo, f_hi))

        frames_with_face = sum(1 for i in shot_indices if frame_dets[i])
        if frames_with_face / max(1, len(shot_indices)) < 0.25:
            # No face / full-screen graphic -> Fit with blurred background
            plan.append({"start": s_start, "end": s_end, "mode": "fit_blur"})
            continue

        dom_spk = _dominant_speaker(clip_segs, s_start, s_end)
        spk_rec = spk_embs.get(dom_spk) if dom_spk else None
        target_embs = spk_rec["embs"] if spk_rec else []
        is_off_cam = bool(spk_rec["off_camera"]) if spk_rec else False

        wide_two_shot_votes = 0
        matched_points: list[tuple[float, float, float, float]] = []  # (t_rel, cx, cy, fh)

        for fi in shot_indices:
            dets = frame_dets[fi]
            if not dets:
                continue
            t_rel = fi / SAMPLE_FPS

            # Sort faces by height descending
            ranked = sorted(dets, key=lambda d: (d[0][3] - d[0][1]), reverse=True)
            primary_h = ranked[0][0][3] - ranked[0][0][1]
            prominent = [d for d in ranked if (d[0][3] - d[0][1]) >= 0.65 * primary_h]

            chosen = None
            matched_by_speaker = False

            if target_embs and not is_off_cam:
                scored = []
                for box, emb in dets:
                    if emb is None:
                        continue
                    sim = max(float(np.dot(emb, te)) for te in target_embs)
                    scored.append((sim, box))
                scored.sort(key=lambda x: x[0], reverse=True)
                if scored and scored[0][0] >= SPEAKER_SIM_MIN:
                    if len(scored) == 1 or (scored[0][0] - scored[1][0]) >= SPEAKER_SIM_MARGIN:
                        chosen = scored[0][1]
                        matched_by_speaker = True

            # Two speakers too far apart to fit when no single active speaker owns the shot
            if len(prominent) >= 2 and not matched_by_speaker:
                span_left = min(d[0][0] for d in prominent[:2])
                span_right = max(d[0][2] for d in prominent[:2])
                if (span_right - span_left) > 0.85 * base_crop_w:
                    wide_two_shot_votes += 1
                    continue

            if chosen is None:
                chosen = ranked[0][0]

            bx1, by1, bx2, by2 = chosen
            matched_points.append((t_rel, (bx1 + bx2) * 0.5, (by1 + by2) * 0.5, (by2 - by1)))

        if wide_two_shot_votes > len(matched_points) or not matched_points:
            plan.append({"start": s_start, "end": s_end, "mode": "fit_blur"})
            continue

        xs = np.array([p[1] for p in matched_points], dtype=np.float64)
        ys = np.array([p[2] for p in matched_points], dtype=np.float64)
        fhs = np.array([p[3] for p in matched_points], dtype=np.float64)

        x_spread = float(np.percentile(xs, 90) - np.percentile(xs, 10)) if len(xs) >= 4 else 0.0
        shot_dur = s_end - s_start

        if x_spread < 0.18 * base_crop_w or shot_dur < 4.0:
            # Hold one steady crop position for the whole shot (zero jitter)
            cx = float(np.median(xs))
            cy = float(np.median(ys))
            fh = float(np.median(fhs))
            x, y, w, h = _compute_crop_box(src_w, src_h, out_w, out_h, cx=cx, cy=cy, face_h=fh)
            plan.append({"start": s_start, "end": s_end, "mode": "crop", "x": x, "y": y, "w": w, "h": h})
        else:
            # Speaker moves substantially across a long shot: smooth low-pass trajectory
            # into 2-second eased sub-segments so movement is steady with no jitter.
            step = 2.0
            n_sub = max(2, int(round(shot_dur / step)))
            sub_dur = shot_dur / n_sub
            ema_x = float(xs[0])
            ema_y = float(ys[0])
            alpha = 0.35
            for k in range(n_sub):
                sub_s = s_start + k * sub_dur
                sub_e = s_end if k == n_sub - 1 else s_start + (k + 1) * sub_dur
                pts = [p for p in matched_points if sub_s - 0.5 <= p[0] <= sub_e + 0.5]
                if pts:
                    mx = float(np.median([p[1] for p in pts]))
                    my = float(np.median([p[2] for p in pts]))
                    mfh = float(np.median([p[3] for p in pts]))
                    ema_x = alpha * mx + (1.0 - alpha) * ema_x
                    ema_y = alpha * my + (1.0 - alpha) * ema_y
                else:
                    mfh = float(np.median(fhs))
                x, y, w, h = _compute_crop_box(src_w, src_h, out_w, out_h, cx=ema_x, cy=ema_y, face_h=mfh)
                plan.append({"start": round(sub_s, 3), "end": round(sub_e, 3), "mode": "crop", "x": x, "y": y, "w": w, "h": h})

    # Coalesce adjacent identical entries to keep filtergraph minimal
    coalesced: list[dict[str, Any]] = []
    for seg in plan:
        if coalesced:
            prev = coalesced[-1]
            same_mode = prev["mode"] == seg["mode"]
            same_box = (
                seg["mode"] == "fit_blur"
                or (
                    prev.get("x") == seg.get("x")
                    and prev.get("y") == seg.get("y")
                    and prev.get("w") == seg.get("w")
                    and prev.get("h") == seg.get("h")
                )
            )
            if same_mode and same_box:
                prev["end"] = seg["end"]
                continue
        coalesced.append(seg)
    return coalesced


# ── Safe-area ASS captions (<=2 lines, word-timed when available) ────────────

def _ass_timestamp(seconds: float) -> str:
    s = max(0.0, float(seconds))
    h = int(s // 3600)
    m = int((s % 3600) // 60)
    sec = s % 60.0
    cs = int(round((sec - int(sec)) * 100))
    isec = int(sec)
    if cs >= 100:
        isec += 1
        cs -= 100
    if isec >= 60:
        m += 1
        isec -= 60
    return f"{h}:{m:02d}:{isec:02d}.{cs:02d}"


def _safe_margins(platform: str | None, out_w: int, out_h: int) -> tuple[int, int, int, int]:
    """Return (margin_l, margin_r, margin_v_lower, margin_v_upper) in PlayRes pixels
    respecting each platform's UI overlay safe zones."""
    p = (platform or "").lower()
    is_vertical = out_h > out_w
    if p == "tiktok" and is_vertical:
        return 60, 150, 420, 260
    if p == "instagram" and is_vertical:
        return 60, 130, 380, 240
    if p == "facebook":
        return (60, 100, 360, 220) if is_vertical else (60, 80, 190, 140)
    if p == "x":
        return (60, 100, 320, 200) if is_vertical else (60, 70, 120, 100)
    if p == "youtube":
        return (60, 130, 360, 220) if is_vertical else (90, 90, 85, 85)
    # Generic fallback by aspect
    if is_vertical:
        return 60, 130, 380, 240
    if out_w == out_h:
        return 60, 70, 130, 110
    return 80, 80, 85, 85


def _words_from_segment(seg_start: float, seg_end: float, text_str: str, words_json: Any) -> list[tuple[float, float, str]]:
    """Use stored word timings when present; otherwise proportionally interpolate
    word start/end times across [seg_start, seg_end] weighted by character length."""
    if isinstance(words_json, list) and words_json:
        out = []
        for w in words_json:
            if not isinstance(w, dict):
                continue
            tok = str(w.get("word") or w.get("text") or "").strip()
            if not tok:
                continue
            try:
                ws = float(w["start"])
                we = float(w["end"])
            except (KeyError, TypeError, ValueError):
                continue
            if we > ws:
                out.append((ws, we, tok))
        if out:
            return out

    tokens = [t for t in (text_str or "").strip().split() if t]
    if not tokens or seg_end <= seg_start:
        return []
    weights = [max(1, len(t)) + (2 if t[-1] in ".!?" else (1 if t[-1] in ",;:" else 0)) for t in tokens]
    total_w = float(sum(weights))
    dur = seg_end - seg_start
    cur = seg_start
    out = []
    for tok, w in zip(tokens, weights):
        nxt = cur + dur * (w / total_w)
        out.append((cur, nxt, tok))
        cur = nxt
    return out


def _chunk_words_to_two_line_cues(
    words: list[tuple[float, float, str]],
    max_chars_per_line: int,
) -> list[tuple[float, float, str]]:
    """Pack timed words into cues of at most 2 balanced lines."""
    cues: list[tuple[float, float, str]] = []
    buf: list[tuple[float, float, str]] = []
    max_cue_chars = max_chars_per_line * 2

    def _flush():
        nonlocal buf
        if not buf:
            return
        full = " ".join(w[2] for w in buf)
        if len(full) <= max_chars_per_line:
            rendered = full
        else:
            # Split into 2 balanced lines as close to midpoint as possible
            toks = [w[2] for w in buf]
            best_idx = 1
            best_diff = 10**9
            for i in range(1, len(toks)):
                l1 = " ".join(toks[:i])
                l2 = " ".join(toks[i:])
                if len(l1) <= max_chars_per_line and len(l2) <= max_chars_per_line:
                    diff = abs(len(l1) - len(l2))
                    if diff < best_diff:
                        best_diff = diff
                        best_idx = i
            rendered = " ".join(toks[:best_idx]) + r"\N" + " ".join(toks[best_idx:])
        cues.append((buf[0][0], buf[-1][1], rendered))
        buf = []

    for ws, we, tok in words:
        if buf:
            gap = ws - buf[-1][1]
            cand_len = len(" ".join(w[2] for w in buf)) + 1 + len(tok)
            if gap > 0.65 or cand_len > max_cue_chars or len(buf) >= 10:
                _flush()
        buf.append((ws, we, tok))
        if tok.endswith((".", "!", "?")) and len(buf) >= 3:
            _flush()
    _flush()
    return cues


def build_ass_captions(
    db,
    media_id: str,
    start: float,
    end: float,
    out_w: int,
    out_h: int,
    platform: str | None,
    style_preset: str,
    position: str,
    ass_path: str,
) -> bool:
    """Write a PlayRes-calibrated ASS subtitle file inside the platform safe area,
    with <=2 lines per cue, chosen style preset (bold_outline|boxed|clean), and
    position (lower|middle|upper). Returns False when no speech overlaps."""
    from sqlalchemy import text

    # Check if transcript_segments has an optional `words` column
    has_words = bool(
        db.execute(
            text("""
                SELECT 1 FROM information_schema.columns
                WHERE table_name = 'transcript_segments' AND column_name = 'words'
                LIMIT 1
            """)
        ).scalar()
    )
    cols = "start_time, end_time, text, words" if has_words else "start_time, end_time, text, NULL"
    rows = db.execute(
        text(f"""
            SELECT {cols}
            FROM transcript_segments
            WHERE media_id = :mid AND end_time > :s AND start_time < :e
            ORDER BY start_time
        """),
        {"mid": media_id, "s": start, "e": end},
    ).fetchall()
    if not rows:
        return False

    clip_dur = max(0.1, end - start)
    timed_words: list[tuple[float, float, str]] = []
    for seg_s, seg_e, seg_text, seg_words in rows:
        for ws, we, tok in _words_from_segment(float(seg_s), float(seg_e), seg_text or "", seg_words):
            rs = max(0.0, ws - start)
            re_ = min(clip_dur, we - start)
            if re_ > rs:
                timed_words.append((rs, re_, tok))

    if not timed_words:
        return False

    is_vertical = out_h > out_w
    max_chars_line = 22 if is_vertical else (30 if out_w == out_h else 42)
    cues = _chunk_words_to_two_line_cues(timed_words, max_chars_line)
    if not cues:
        return False

    ml, mr, mv_low, mv_up = _safe_margins(platform, out_w, out_h)
    pos = (position or "lower").lower()
    if pos == "upper":
        alignment, mv = 8, mv_up
    elif pos == "middle":
        alignment, mv = 5, 40
    else:
        alignment, mv = 2, mv_low

    font_size = int(round(out_w * (0.056 if is_vertical else 0.042 if out_w == out_h else 0.030)))
    st = (style_preset or "bold_outline").lower()
    if st == "boxed":
        bold, border_style, outline, shadow = -1, 3, 12, 0
        primary, outline_col, back_col = "&H00FFFFFF", "&H80000000", "&H80000000"
    elif st == "clean":
        bold, border_style, outline, shadow = 0, 1, 2, 1
        primary, outline_col, back_col = "&H00FFFFFF", "&H90000000", "&H60000000"
    else:  # bold_outline
        bold, border_style, outline, shadow = -1, 1, 5, 2
        primary, outline_col, back_col = "&H00FFFFFF", "&H00000000", "&H80000000"

    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {out_w}
PlayResY: {out_h}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,DejaVu Sans,{font_size},{primary},&H000000FF,{outline_col},{back_col},{bold},0,0,0,100,100,0,0,{border_style},{outline},{shadow},{alignment},{ml},{mr},{mv},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    with open(ass_path, "w", encoding="utf-8") as f:
        f.write(header)
        for cs, ce, txt in cues:
            safe_txt = txt.replace("{", "(").replace("}", ")")
            f.write(f"Dialogue: 0,{_ass_timestamp(cs)},{_ass_timestamp(ce)},Default,,0,0,0,,{safe_txt}\n")
    return True


# ── FFmpeg filtergraph builder ───────────────────────────────────────────────

def _escape_ffmpeg_path(p: str) -> str:
    return p.replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'")


def _shot_filter_chain(in_pad: str, out_pad: str, seg: dict[str, Any], out_w: int, out_h: int, idx: int) -> str:
    if seg["mode"] == "fit_blur":
        bg = f"bg{idx}"
        fg = f"fg{idx}"
        bgb = f"bgb{idx}"
        fgs = f"fgs{idx}"
        return (
            f"[{in_pad}]split=2[{fg}][{bg}];"
            f"[{bg}]scale={out_w}:{out_h}:force_original_aspect_ratio=increase,"
            f"crop={out_w}:{out_h},boxblur=24:4[{bgb}];"
            f"[{fg}]scale={out_w}:{out_h}:force_original_aspect_ratio=decrease[{fgs}];"
            f"[{bgb}][{fgs}]overlay=(W-w)/2:(H-h)/2,setsar=1[{out_pad}]"
        )
    return (
        f"[{in_pad}]crop={seg['w']}:{seg['h']}:{seg['x']}:{seg['y']},"
        f"scale={out_w}:{out_h}:flags=lanczos,setsar=1[{out_pad}]"
    )


def build_render_filter_complex(
    shots: list[dict[str, Any]],
    out_w: int,
    out_h: int,
    ass_path: str | None,
    existing_audio_fc: str | None = None,
) -> tuple[str, str]:
    """Build a complete ffmpeg -filter_complex string and return (fc, video_out_pad).
    Merges any Curator multi-sidecar audio filtergraph if present."""
    parts: list[str] = []
    if existing_audio_fc:
        parts.append(existing_audio_fc)

    if len(shots) == 1:
        parts.append(_shot_filter_chain("0:v:0", "v_framed", shots[0], out_w, out_h, 0))
    else:
        n = len(shots)
        split_outs = "".join(f"[vsrc{i}]" for i in range(n))
        parts.append(f"[0:v:0]split={n}{split_outs}")
        cat_inputs = []
        for i, seg in enumerate(shots):
            parts.append(
                f"[vsrc{i}]trim=start={seg['start']:.3f}:end={seg['end']:.3f},setpts=PTS-STARTPTS[vtrim{i}]"
            )
            parts.append(_shot_filter_chain(f"vtrim{i}", f"vseg{i}", seg, out_w, out_h, i))
            cat_inputs.append(f"[vseg{i}]")
        parts.append(f"{''.join(cat_inputs)}concat=n={n}:v=1:a=0[v_framed]")

    if ass_path:
        esc = _escape_ffmpeg_path(ass_path)
        parts.append(f"[v_framed]ass='{esc}'[v_out]")
        return ";".join(parts), "[v_out]"
    return ";".join(parts), "[v_framed]"
