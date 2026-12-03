"""Render a clip window to a standalone MP4, with smart framing
(follow_speaker / fit_blur / center_crop), aspect selection (9:16, 4:5, 1:1, 16:9),
and safe-area burned-in ASS captions built from the transcript."""
import os
import tempfile
from datetime import datetime
from app import celery_app
from db import get_session
from tasks.proxy import _run_ffmpeg_with_progress, _ENCODERS
from tasks.render_source import render_source_args
from tasks.reframe import (
    ASPECT_DIMS,
    _compute_crop_box,
    build_ass_captions,
    build_render_filter_complex,
    plan_follow_speaker,
    probe_video_dims,
)
from config import RENDERS_DIR


def _update_render(db, render_id: str, **kwargs):
    from sqlalchemy import text
    set_parts = ", ".join(f"{k} = :{k}" for k in kwargs)
    db.execute(
        text(f"UPDATE render_jobs SET {set_parts} WHERE id = :rid"),
        {**kwargs, "rid": render_id},
    )
    db.commit()


def _srt_timestamp(seconds: float) -> str:
    if seconds < 0:
        seconds = 0.0
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = int(seconds % 60)
    ms = int(round((seconds % 1) * 1000))
    if ms >= 1000:
        s, ms = s + 1, ms - 1000
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _build_srt(db, media_id: str, start: float, end: float, path: str) -> bool:
    """Write an SRT of transcript segments overlapping [start, end], with
    timestamps re-based to the clip. Returns False when nothing overlaps."""
    from sqlalchemy import text
    rows = db.execute(
        text("""
            SELECT start_time, end_time, text
            FROM transcript_segments
            WHERE media_id = :mid AND end_time > :start AND start_time < :end
            ORDER BY start_time
        """),
        {"mid": media_id, "start": start, "end": end},
    ).fetchall()
    if not rows:
        return False
    with open(path, "w", encoding="utf-8") as f:
        for i, (seg_start, seg_end, seg_text) in enumerate(rows, 1):
            s = max(0.0, float(seg_start) - start)
            e = min(end - start, float(seg_end) - start)
            if e <= s:
                continue
            f.write(f"{i}\n{_srt_timestamp(s)} --> {_srt_timestamp(e)}\n{(seg_text or '').strip()}\n\n")
    return True


def _subtitles_filter(srt_path: str, vertical: bool) -> str:
    escaped = srt_path.replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'")
    size = 14 if vertical else 20
    style = (
        f"FontSize={size},PrimaryColour=&H00FFFFFF,OutlineColour=&H80000000,"
        f"BorderStyle=1,Outline=2,Shadow=0,MarginV={40 if vertical else 24}"
    )
    return f"subtitles='{escaped}':force_style='{style}'"


def _extract_audio_fc(stream_args: list[str]) -> tuple[str | None, list[str]]:
    """Split out any -filter_complex from render_source_args (multi-sidecar Curator
    audio amix) and return (audio_fc, audio_only_map_args)."""
    audio_fc = None
    audio_maps: list[str] = []
    i = 0
    while i < len(stream_args):
        tok = stream_args[i]
        if tok == "-filter_complex" and i + 1 < len(stream_args):
            audio_fc = stream_args[i + 1]
            i += 2
        elif tok == "-map" and i + 1 < len(stream_args):
            target = stream_args[i + 1]
            if not target.startswith("0:v"):
                audio_maps.extend(["-map", target])
            i += 2
        else:
            audio_maps.append(tok)
            i += 1
    return audio_fc, audio_maps


def _run_render(render_id: str):
    db = get_session()
    tmp_ass = None
    try:
        from sqlalchemy import text
        row = db.execute(
            text("""
                SELECT r.media_id, r.start_time, r.end_time, r.preset, r.burn_captions,
                       r.options, a.original_path, a.proxy_path
                FROM render_jobs r
                JOIN media_assets a ON a.id = r.media_id
                WHERE r.id = :rid
            """),
            {"rid": render_id},
        ).fetchone()
        if not row:
            raise RuntimeError(f"Render job {render_id} not found")

        media_id, start, end, preset, burn_captions, options, original_path, proxy_path = row
        start, end = float(start), float(end)
        clip_dur = end - start
        opts = options if isinstance(options, dict) else {}

        _update_render(db, render_id, status="running", progress=0.0, error_message=None)

        # Prefer the original for quality; the proxy is the fallback.
        src = original_path if original_path and os.path.exists(original_path) else proxy_path
        if not src or not os.path.exists(src):
            raise RuntimeError("No source file available for rendering")

        os.makedirs(RENDERS_DIR, exist_ok=True)
        output_path = os.path.join(RENDERS_DIR, f"{render_id}.mp4")

        aspect = str(opts.get("aspect") or ("9:16" if preset == "vertical" else "16:9"))
        if aspect not in ASPECT_DIMS:
            aspect = "9:16" if preset == "vertical" else "16:9"
        out_w, out_h = ASPECT_DIMS[aspect]

        framing = str(opts.get("framing") or ("center_crop" if preset == "vertical" else "fit_blur"))
        if framing not in ("follow_speaker", "fit_blur", "center_crop"):
            framing = "follow_speaker" if aspect != "16:9" else "fit_blur"

        platform = opts.get("platform")
        cap_opts = opts.get("captions") if isinstance(opts.get("captions"), dict) else {}
        do_captions = bool(cap_opts.get("enabled", burn_captions))
        cap_style = str(cap_opts.get("style") or "bold_outline")
        cap_pos = str(cap_opts.get("position") or "lower")

        src_w, src_h = probe_video_dims(src)

        if framing == "follow_speaker" and aspect != "16:9":
            _update_render(db, render_id, progress=5.0)
            shots = plan_follow_speaker(db, media_id, src, start, end, src_w, src_h, aspect)
            _update_render(db, render_id, progress=20.0)
        elif framing == "fit_blur" and abs((src_w / src_h) - (out_w / out_h)) >= 0.05:
            shots = [{"start": 0.0, "end": clip_dur, "mode": "fit_blur"}]
        else:
            x, y, w, h = _compute_crop_box(src_w, src_h, out_w, out_h)
            shots = [{"start": 0.0, "end": clip_dur, "mode": "crop", "x": x, "y": y, "w": w, "h": h}]

        if do_captions:
            tmp_ass = tempfile.NamedTemporaryFile(
                mode="w", suffix=".ass", delete=False, prefix=f"cap_{render_id}_"
            ).name
            if not build_ass_captions(db, media_id, start, end, out_w, out_h, platform, cap_style, cap_pos, tmp_ass):
                os.unlink(tmp_ass)
                tmp_ass = None

        source_args, stream_args = render_source_args(src, start)
        audio_fc, audio_maps = _extract_audio_fc(stream_args)
        fc, v_pad = build_render_filter_complex(shots, out_w, out_h, tmp_ass, existing_audio_fc=audio_fc)

        base_pct = 20.0 if (framing == "follow_speaker" and aspect != "16:9") else 0.0

        def report(pct: float):
            scaled = base_pct + (float(pct) * (100.0 - base_pct) / 100.0)
            _update_render(db, render_id, progress=min(99.0, round(scaled, 1)))

        rc, tail = -1, ""
        for label, codec_args in _ENCODERS:
            cmd = [
                "ffmpeg", "-y",
                *source_args, "-t", f"{clip_dur:.3f}",
                "-filter_complex", fc,
                "-map", v_pad,
                *audio_maps,
                *codec_args,
                "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-ac", "2",
                "-movflags", "+faststart",
                "-progress", "pipe:1", "-nostats",
                output_path,
            ]
            rc, tail = _run_ffmpeg_with_progress(cmd, clip_dur, report, timeout=1800)
            if rc == 0:
                break
        if rc != 0:
            raise RuntimeError(f"ffmpeg render failed: {tail}")

        _update_render(
            db, render_id,
            status="success", progress=100.0,
            output_path=output_path, finished_at=datetime.utcnow(),
        )

    except Exception as e:
        db.rollback()
        try:
            _update_render(
                db, render_id,
                status="error", error_message=str(e)[:2000],
                finished_at=datetime.utcnow(),
            )
        except Exception:
            db.rollback()
        raise
    finally:
        if tmp_ass and os.path.exists(tmp_ass):
            os.unlink(tmp_ass)
        db.close()


@celery_app.task(bind=True, name="tasks.render.render_clip", queue="cpu")
def render_clip(self, render_id: str):
    return _run_render(render_id)


@celery_app.task(bind=True, name="tasks.render.render_clip_gpu", queue="gpu")
def render_clip_gpu(self, render_id: str):
    return _run_render(render_id)
