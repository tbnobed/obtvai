"""Pick a library poster frame from program content, not the lead-in.

Broadcast masters open with color bars, a slate and black. Grabbing frame 0
put those on nearly every library card. This picks a frame past the lead-in
and rejects frames that still look like black, a flat card, or color bars.
"""
import json
import os
import subprocess

POSTER_SUFFIX = "_poster.jpg"
_W, _H = 96, 54


def poster_name(media_id: str) -> str:
    return f"{media_id}{POSTER_SUFFIX}"


def probe_duration(src: str) -> float | None:
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", src],
            capture_output=True, text=True, timeout=60,
        )
        return float(json.loads(out.stdout)["format"]["duration"])
    except Exception:
        return None


def candidate_times(duration: float | None) -> list[float]:
    """Seek points, earliest acceptable first. The first one skips at least
    the usual bars+slate lead-in (up to 90 s) without going past 30% of a
    short clip."""
    if not duration or duration <= 0:
        return [3.0, 15.0, 45.0]
    first = max(duration * 0.10, min(90.0, duration * 0.30))
    times = [first] + [duration * f for f in (0.25, 0.40, 0.55, 0.70)]
    out: list[float] = []
    for t in times:
        t = min(max(t, 0.0), max(duration - 1.0, 0.0))
        if all(abs(t - o) > 1.0 for o in out):
            out.append(round(t, 2))
    return out


def frame_problem(rgb) -> str | None:
    """Why a small RGB frame (H×W×3 uint8 array) is not a usable poster, or None."""
    import numpy as np
    f = rgb.astype(float)
    luma = 0.299 * f[..., 0] + 0.587 * f[..., 1] + 0.114 * f[..., 2]
    if luma.mean() < 20:
        return "black"
    if luma.std() < 8:
        return "flat"
    # SMPTE/EBU bars: the top half is vertical stripes — each column is
    # nearly constant top-to-bottom while columns differ strongly.
    top = f[: int(f.shape[0] * 0.5)]
    vertical = top.std(axis=0).mean()
    horizontal = top.mean(axis=0).std(axis=0).mean()
    if vertical < 4 and horizontal > 30:
        return "color bars"
    return None


def _grab_small(src: str, t: float):
    import numpy as np
    p = subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-ss", f"{t:.2f}", "-i", src, "-frames:v", "1",
         "-vf", f"scale={_W}:{_H}", "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"],
        capture_output=True, timeout=60,
    )
    if p.returncode != 0 or len(p.stdout) < _W * _H * 3:
        return None
    return np.frombuffer(p.stdout[: _W * _H * 3], dtype=np.uint8).reshape(_H, _W, 3)


def write_poster(src: str, out_path: str, duration: float | None = None) -> tuple[bool, str]:
    """Write the poster JPEG. Returns (ok, note) where note explains the pick."""
    if duration is None:
        duration = probe_duration(src)
    tried: list[str] = []
    chosen = None
    fallback = None
    for t in candidate_times(duration):
        small = _grab_small(src, t)
        if small is None:
            tried.append(f"{t:.0f}s unreadable")
            continue
        if fallback is None:
            fallback = t
        problem = frame_problem(small)
        if problem is None:
            chosen = t
            break
        tried.append(f"{t:.0f}s {problem}")
    if chosen is None:
        chosen = fallback
    if chosen is None:
        return False, "no readable frame (" + "; ".join(tried) + ")"
    tmp = out_path + ".tmp.jpg"
    p = subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-y", "-ss", f"{chosen:.2f}", "-i", src,
         "-frames:v", "1", "-q:v", "2", tmp],
        capture_output=True, timeout=60,
    )
    if p.returncode != 0 or not os.path.isfile(tmp) or os.path.getsize(tmp) == 0:
        if os.path.exists(tmp):
            os.remove(tmp)
        return False, f"encode failed at {chosen:.0f}s"
    os.replace(tmp, out_path)
    note = f"poster at {chosen:.0f}s"
    if tried:
        note += " (skipped " + "; ".join(tried) + ")"
    return True, note
