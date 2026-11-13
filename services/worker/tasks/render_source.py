"""Resolve split Curator audio without selecting unrelated neighboring renders."""
import json
from pathlib import Path
import re
import subprocess


def _audio_streams(path):
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "a",
         "-show_entries", "stream=index", "-of", "json", str(path)],
        capture_output=True, text=True, timeout=30, check=True)
    return json.loads(result.stdout).get("streams", [])


def render_source_args(source, start):
    """Return input and mapping arguments; seek each sidecar to the same time."""
    source = str(Path(source).resolve(strict=True))
    stamp = f"{float(start):.3f}"
    inputs = ["-ss", stamp, "-i", source]
    maps = ["-map", "0:v:0", "-map", "0:a:0?"]
    video = Path(source)
    match = re.fullmatch(r"(.*)_video\.mp4", video.name, re.I)
    if not match or _audio_streams(video):
        return inputs, maps
    pattern = re.compile(re.escape(match[1]) + r"_audio(\d*)\.(mp4|m4a|aac)", re.I)
    sidecars = []
    for candidate in video.parent.iterdir():
        m = pattern.fullmatch(candidate.name)
        if m and candidate.is_file():
            resolved = candidate.resolve(strict=True)
            if resolved.parent != video.parent:
                raise RuntimeError("Curator audio sidecar escapes source directory")
            sidecars.append((int(m[1] or 0), resolved))
    if not sidecars:
        raise RuntimeError("Curator video has no audio and no matching audio sidecars")
    if len(sidecars) > 16:
        raise RuntimeError("Curator render has more than 16 audio sidecars")
    pads = []
    for index, (_, path) in enumerate(sorted(sidecars), 1):
        streams = _audio_streams(path)
        if not streams:
            raise RuntimeError("Curator audio sidecar contains no audio streams")
        inputs += ["-ss", stamp, "-i", str(path)]
        pads += [f"[{index}:a:{i}]" for i in range(len(streams))]
    if len(pads) == 1:
        return inputs, ["-map", "0:v:0", "-map", "1:a:0"]
    return inputs, [
        "-filter_complex", "".join(pads) +
        f"amix=inputs={len(pads)}:duration=longest:normalize=0[render_audio]",
        "-map", "0:v:0", "-map", "[render_audio]"]
