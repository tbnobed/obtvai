"""Dubbed audio track generation from translated transcripts via Meta MMS-TTS."""
import json
import math
import os
import subprocess
import tempfile
import time
import wave
from datetime import datetime, timedelta

from app import celery_app
from db import get_session
from tasks.base import update_job, append_log
from config import DUBS_DIR
from tasks.dub_passages import PassageBlocked, block as block_passage, key_for, preview_path, read_params

# ISO code → MMS-TTS ISO 639-3 model suffix. Only languages with a published
# facebook/mms-tts-* checkpoint (no Italian, Japanese, or Chinese models exist).
MMS_LANG_CODES = {
    "es": "spa",
    "fr": "fra",
    "de": "deu",
    "pt": "por",
    "nl": "nld",
    "ru": "rus",
    "ko": "kor",
    "ar": "ara",
    "hi": "hin",
}

# Max speed-up applied to a synthesized clip so it fits its transcript slot.
# Prefer a modest speed-up; overlong clips can use the bounded lateness
# allowance. FFmpeg atempo preserves pitch even when stronger fitting is needed.
_MAX_ATEMPO = 1.15
# Bound spill before placing each clip. Never drop segments or trim speech
# to hide drift: fail explicitly when the complete clip cannot fit.
_MAX_LATENESS_S = float(os.getenv("DUB_MAX_LATENESS", "1.5"))
# Natural pacing is a hard quality boundary, not an emergency override.
_MAX_ATEMPO_FORCE = _MAX_ATEMPO
# Consecutive Chatterbox segment failures before the whole rest of the job
# switches to XTTS. Per-segment engine fallback flip-flops the voice mid-show;
# one engine boundary is far less audible than dozens.
_CHATTERBOX_MAX_FAILURES = 3
# Loaded (tokenizer, model, sample_rate) per language, one at a time.
_tts_cache: dict = {}


def _load_tts(lang3: str):
    if lang3 in _tts_cache:
        return _tts_cache[lang3]
    import torch
    from huggingface_hub import snapshot_download
    from transformers import AutoTokenizer, VitsModel

    # snapshot_download first, then load from the local path — loading a hub repo
    # id directly can spawn a safetensors-conversion subprocess, which Celery's
    # daemonized prefork workers cannot do.
    local_dir = snapshot_download(f"facebook/mms-tts-{lang3}")
    from tasks.gpu_mem import load_with_oom_retry

    def _load():
        tokenizer = AutoTokenizer.from_pretrained(local_dir)
        model = VitsModel.from_pretrained(local_dir)
        if torch.cuda.is_available():
            model = model.to("cuda")
        model.eval()
        return tokenizer, model

    tokenizer, model = load_with_oom_retry(f"mms-tts-{lang3}", _load)
    _tts_cache.clear()  # keep at most one language resident
    _tts_cache[lang3] = (tokenizer, model, int(model.config.sampling_rate))
    return _tts_cache[lang3]


def _romanize_if_needed(tokenizer, text: str) -> str:
    """MMS checkpoints for some scripts were trained on uroman-romanized text."""
    if not getattr(tokenizer, "is_uroman", False):
        return text
    try:
        import uroman as ur
        if not hasattr(_romanize_if_needed, "_uroman"):
            _romanize_if_needed._uroman = ur.Uroman()
        return _romanize_if_needed._uroman.romanize_string(text)
    except ImportError:
        raise RuntimeError(
            "This MMS-TTS checkpoint requires uroman romanization — "
            "add the 'uroman' package to the worker image"
        )


def _synthesize(tokenizer, model, text: str):
    import torch
    inputs = tokenizer(_romanize_if_needed(tokenizer, text), return_tensors="pt").to(model.device)
    if inputs["input_ids"].shape[-1] == 0:
        return None
    with torch.no_grad():
        output = model(**inputs)
    return output.waveform[0].float().cpu().numpy()


def _write_wav(path: str, samples, sample_rate: int):
    import numpy as np
    clipped = np.clip(samples, -1.0, 1.0)
    pcm = (clipped * 32767.0).astype(np.int16)
    with wave.open(path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm.tobytes())


def _read_wav(path: str):
    import numpy as np
    with wave.open(path, "rb") as wf:
        frames = wf.readframes(wf.getnframes())
        data = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32767.0
        if wf.getnchannels() > 1:
            data = data.reshape(-1, wf.getnchannels()).mean(axis=1)
        return data, wf.getframerate()


# Demucs source-separation model (architecture bundled with torchaudio),
# cached per pool child; released by the gpu_mem idle watchdog.
_demucs_cache: dict = {}


def _extract_background(video_src: str, duration: float, out_rate: int, workdir: str):
    """Isolate the source's non-vocal audio (music/ambience) so dubs keep the
    original background. Returns mono float32 samples at out_rate."""
    import numpy as np
    import soundfile as sf
    import torch
    import torchaudio
    from tasks.gpu_mem import load_with_oom_retry

    src_wav = os.path.join(workdir, "bg_src.wav")
    proc = subprocess.run(
        ["ffmpeg", "-y", "-i", video_src, "-vn", "-ac", "2", "-ar", "44100",
         "-t", str(duration + 1.0), src_wav],
        capture_output=True, text=True, timeout=1800,
    )
    if proc.returncode != 0 or not os.path.exists(src_wav):
        raise RuntimeError(f"audio extract failed: {proc.stderr[-300:]}")

    # TorchAudio 2.11 retains the architecture but removed pretrained bundles.
    # Load the same official weights, restricted to tensor-only deserialization.
    model_rate = 44100
    if "model" not in _demucs_cache:
        def _load():
            m = torchaudio.models.hdemucs_high(
                sources=["drums", "bass", "other", "vocals"],
            )
            weights = torch.hub.load_state_dict_from_url(
                "https://download.pytorch.org/torchaudio/models/hdemucs_high_trained.pt",
                map_location="cpu",
                weights_only=True,
            )
            m.load_state_dict(weights)
            if torch.cuda.is_available():
                m = m.to("cuda")
            return m.eval()
        _demucs_cache["model"] = load_with_oom_retry("demucs-background", _load)
    model = _demucs_cache["model"]
    device = next(model.parameters()).device

    # WAV metadata does not need TorchAudio's removed info() API.
    info = sf.info(src_wav)
    rate = info.samplerate
    n = info.frames
    if n <= 0:
        raise RuntimeError("no audio frames in source")

    # Global normalization stats via a cheap streaming pass — per-chunk stats
    # would make the background level pump between chunks.
    stat_chunk = rate * 60
    total = 0
    acc_sum = 0.0
    acc_sq = 0.0
    for pos in range(0, n, stat_chunk):
        seg, _ = torchaudio.load(src_wav, frame_offset=pos, num_frames=stat_chunk)
        total += seg.numel()
        acc_sum += float(seg.sum())
        acc_sq += float(seg.square().sum())
    ref_mean = acc_sum / max(total, 1)
    ref_std = max((acc_sq / max(total, 1) - ref_mean * ref_mean), 1e-10) ** 0.5

    # Streaming chunked inference: each 20 s chunk (with 1 s overlap) is read
    # from disk, separated, downmixed, resampled, and overlap-added into one
    # mono buffer at the dub rate — the only full-length allocation, matching
    # the existing speech timeline's footprint, so hour-long assets fit in RAM.
    chunk = rate * 20
    overlap = rate * 1
    # Source order lives on the model, not the bundle ("drums, bass, other, vocals").
    source_names = list(getattr(model, "sources", ["drums", "bass", "other", "vocals"]))
    vocals_idx = source_names.index("vocals")
    out_len = int(n / rate * out_rate) + out_rate
    result = np.zeros(out_len, dtype=np.float32)
    pos = 0
    with torch.no_grad():
        while pos < n:
            end = min(pos + chunk, n)
            seg, _ = torchaudio.load(src_wav, frame_offset=pos, num_frames=end - pos)
            if rate != model_rate:
                seg = torchaudio.functional.resample(seg, rate, model_rate)
            seg = (seg - ref_mean) / ref_std
            sources = model(seg.unsqueeze(0).to(device))[0].cpu()  # (sources, ch, t)
            bg = sources.sum(dim=0) - sources[vocals_idx]
            bg = bg * ref_std + ref_mean
            mono = bg.mean(dim=0)
            if model_rate != out_rate:
                mono = torchaudio.functional.resample(mono, model_rate, out_rate)
            piece = mono.numpy().astype(np.float32)

            # Complementary linear crossfades sum to exactly 1 in the overlap,
            # so no weight buffer is needed: fade in unless this is the first
            # chunk, fade out unless it is the last.
            fade_len = int(overlap / rate * out_rate)
            if pos > 0 and piece.size > fade_len > 0:
                piece[:fade_len] *= np.linspace(0.0, 1.0, fade_len, dtype=np.float32)
            if end < n and piece.size > fade_len > 0:
                piece[-fade_len:] *= np.linspace(1.0, 0.0, fade_len, dtype=np.float32)

            off = int(pos / rate * out_rate)
            stop = min(off + piece.size, result.size)
            result[off:stop] += piece[: stop - off]
            if end >= n:
                break
            pos = end - overlap
    return result


def _resample(samples, from_rate: int, to_rate: int, workdir: str):
    if from_rate == to_rate:
        return samples
    src = os.path.join(workdir, "resample_in.wav")
    dst = os.path.join(workdir, "resample_out.wav")
    _write_wav(src, samples, from_rate)
    result = subprocess.run(
        ["ffmpeg", "-y", "-i", src, "-ar", str(to_rate), dst],
        capture_output=True, text=True, timeout=120,
    )
    if result.returncode != 0:
        raise RuntimeError(f"ffmpeg resample failed: {result.stderr[-400:]}")
    data, _ = _read_wav(dst)
    return data


# XTTS-v2 supported languages (voice cloning and stock-voice paths).  ``zh``
# is the menu/API code; XTTS itself requires the ``zh-cn`` locale and the
# conversion is kept in _to_xtts_lang below.
XTTS_LANGS = {
    "en", "es", "fr", "de", "it", "pt", "pl", "tr", "ru",
    "nl", "cs", "ar", "zh", "zh-cn", "ja", "hu", "ko", "hi",
}

# Chatterbox multilingual (ResembleAI) — preferred cloned-voice engine; more
# natural than XTTS-v2. Set DUB_ENGINE=xtts to force the old path.
CHATTERBOX_LANGS = {
    "ar", "da", "de", "el", "en", "es", "fi", "fr", "he", "hi", "it", "ja",
    "ko", "ms", "nl", "no", "pl", "pt", "ru", "sv", "sw", "tr", "zh",
}
_chatterbox_cache: dict = {}


def _normalize_language_code(language: str) -> str:
    """Normalize a language code without choosing an engine-specific locale."""
    return str(language).strip().lower().replace("_", "-")


def _to_xtts_lang(target: str) -> str | None:
    """Map a menu/API language to the locale accepted by XTTS-v2.

    The dubbing API deliberately stores Chinese as ``zh`` so it matches the
    translation menu and Chatterbox V3.  XTTS-v2 is the exception: its
    multilingual checkpoint calls that locale ``zh-cn``.
    """
    lang = _normalize_language_code(target)
    if lang == "zh":
        lang = "zh-cn"
    return lang if lang in XTTS_LANGS else None


def _to_chatterbox_lang(target: str) -> str | None:
    lang = _normalize_language_code(target)
    if lang == "zh-cn":
        lang = "zh"
    return lang if lang in CHATTERBOX_LANGS else None


def _resolve_dub_route(target_language: str, cloned_voice: bool = False) -> dict:
    """Resolve one target at the worker's engine boundary.

    This is intentionally dependency-free so route behavior can be tested
    without importing torch or loading any speech model.  A cloned profile
    uses Chatterbox V3 by default; DUB_ENGINE=xtts is an explicit opt-out and
    routes that same profile to XTTS instead.  Generic menu requests retain
    the XTTS stock voice path, while MMS remains available for languages XTTS
    cannot speak.
    """
    target = _normalize_language_code(target_language)
    lang3 = MMS_LANG_CODES.get(target)
    xtts_language = _to_xtts_lang(target)
    chatterbox_language = _to_chatterbox_lang(target)
    if not lang3 and xtts_language is None:
        supported = sorted(set(MMS_LANG_CODES) | XTTS_LANGS)
        raise RuntimeError(
            f"Dubbing not supported for '{target}'. Supported: {', '.join(supported)}"
        )

    force_xtts = _normalize_language_code(os.getenv("DUB_ENGINE", "")) == "xtts"
    if cloned_voice and xtts_language:
        engine = "xtts-clone" if force_xtts or not chatterbox_language else "chatterbox-clone"
    elif xtts_language:
        engine = "xtts-stock"
    else:
        engine = "mms-stock"
    return {
        "target": target,
        "mms": lang3,
        "xtts": xtts_language,
        "chatterbox": chatterbox_language,
        "engine": engine,
    }


def _load_chatterbox(lang="en"):
    """Keep one V3 model resident; Spanish uses the Latin American checkpoint."""
    from tasks.chatterbox_v3 import chatterbox_variant, load_chatterbox_v3
    variant = chatterbox_variant(lang)
    if "model" in _chatterbox_cache and _chatterbox_cache.get("variant") == variant:
        return _chatterbox_cache["model"]
    import torch
    from tasks.gpu_mem import free_cuda_cache, load_with_oom_retry
    _chatterbox_cache.clear()
    free_cuda_cache()
    device = "cuda" if torch.cuda.is_available() else "cpu"
    model = load_with_oom_retry(
        "chatterbox", lambda: load_chatterbox_v3(device, lang)
    )
    # transformers>=4.48 defaults attention to sdpa, but Chatterbox's
    # generation requests output_attentions (alignment stream analyzer),
    # which sdpa rejects: "The `output_attentions` attribute is not
    # supported ... set it to 'eager' instead." Force eager attention on
    # every HF submodule config.
    _force_eager_attention(model)
    _chatterbox_cache["model"] = model
    _chatterbox_cache["variant"] = variant
    return model


def _force_eager_attention(model):
    """Set attn_implementation='eager' on all HF configs inside a Chatterbox model."""
    seen = set()

    def _patch(cfg):
        if cfg is None or id(cfg) in seen:
            return
        seen.add(id(cfg))
        try:
            cfg._attn_implementation = "eager"
            if hasattr(cfg, "attn_implementation"):
                cfg.attn_implementation = "eager"
        except Exception:
            pass

    for attr in ("t3", "s3gen", "ve"):
        sub = getattr(model, attr, None)
        if sub is None:
            continue
        _patch(getattr(sub, "config", None))
        tfmr = getattr(sub, "tfmr", None)
        if tfmr is not None:
            _patch(getattr(tfmr, "config", None))
            gen_cfg = getattr(tfmr, "generation_config", None)
            _patch(gen_cfg)
        try:
            import torch.nn as nn
            if isinstance(sub, nn.Module):
                for m in sub.modules():
                    _patch(getattr(m, "config", None))
        except Exception:
            pass


def _synthesize_chatterbox(model, text_value: str, lang_id: str, ref_wav: str,
                           workdir: str, settings: dict | None):
    """Cloned-voice synthesis via Chatterbox. Maps our voice settings where the
    engine has an equivalent: temperature directly, speed via pitch-preserving
    atempo. top_p / repetition_penalty are XTTS-specific and ignored here."""
    kwargs = {}
    if settings and settings.get("temperature") is not None:
        temp = float(settings["temperature"])
        if math.isfinite(temp) and 0 < temp <= 1.5:
            kwargs["temperature"] = temp
    wav = model.generate(text_value, language_id=lang_id, audio_prompt_path=ref_wav, **kwargs)
    samples = wav.squeeze(0).float().cpu().numpy()
    rate = int(model.sr)
    speed = float(settings.get("speed") or 1.0) if settings else 1.0
    if not math.isfinite(speed) or speed <= 0:
        speed = 1.0
    speed = min(2.0, max(0.5, speed))
    if abs(speed - 1.0) >= 0.01:
        samples = _atempo(samples, rate, speed, workdir)
    return samples, rate

# XTTS-v2 built-in studio speakers used for gender-matched generic dubbing
# (no cloned voice profile needed).
STOCK_VOICES = {"female": "Claribel Dervla", "male": "Damien Black"}
# Median F0 at/above this → female. Typical male speech 85-155 Hz,
# female 165-255 Hz.
_F0_FEMALE_HZ = 155.0


def _median_f0(samples, rate: int) -> float | None:
    """Median fundamental frequency of voiced frames via autocorrelation."""
    import numpy as np
    frame = int(rate * 0.04)
    hop = frame // 2
    lo_lag = int(rate / 400.0)   # 400 Hz ceiling
    hi_lag = int(rate / 60.0)    # 60 Hz floor
    if samples.size < frame or hi_lag <= lo_lag:
        return None
    energy_gate = 0.05 * float(np.sqrt(np.mean(samples ** 2)) or 0.0)
    f0s = []
    for start in range(0, samples.size - frame, hop):
        w = samples[start:start + frame]
        rms = float(np.sqrt(np.mean(w ** 2)))
        if rms < max(energy_gate, 1e-4):
            continue
        w = w - w.mean()
        ac = np.correlate(w, w, mode="full")[frame - 1:]
        if ac[0] <= 0:
            continue
        seg = ac[lo_lag:hi_lag]
        if seg.size == 0:
            continue
        lag = lo_lag + int(np.argmax(seg))
        # Voicing confidence: normalized autocorrelation peak
        if ac[lag] / ac[0] < 0.3:
            continue
        f0s.append(rate / lag)
    if len(f0s) < 10:
        return None
    return float(np.median(np.array(f0s)))


def _speaker_genders(db, media_id: str, workdir: str) -> dict:
    """speaker_label → 'male' | 'female', estimated from source audio pitch.
    Defaults to 'male' when estimation fails (no audio, too little speech)."""
    from sqlalchemy import text
    row = db.execute(
        text("SELECT original_path, proxy_path FROM media_assets WHERE id = :mid"),
        {"mid": media_id},
    ).fetchone()
    src = (row[1] or row[0]) if row else None
    genders: dict = {}
    if not src or not os.path.exists(src):
        return genders
    segs = db.execute(
        text("""
            SELECT DISTINCT ON (speaker, start_time) speaker, start_time, end_time
            FROM transcript_segments
            WHERE media_id = :mid AND speaker IS NOT NULL
              AND end_time - start_time >= 2.0
            ORDER BY speaker, start_time
        """),
        {"mid": media_id},
    ).fetchall()
    by_speaker: dict = {}
    for spk, s, e in segs:
        by_speaker.setdefault(spk, [])
        if len(by_speaker[spk]) < 3:
            by_speaker[spk].append((float(s), float(e)))
    for spk, windows in by_speaker.items():
        f0s = []
        for s, e in windows:
            wav = os.path.join(workdir, "gender_probe.wav")
            proc = subprocess.run(
                ["ffmpeg", "-y", "-ss", str(s), "-to", str(min(e, s + 8.0)),
                 "-i", src, "-vn", "-ac", "1", "-ar", "16000", wav],
                capture_output=True, timeout=120,
            )
            if proc.returncode != 0 or not os.path.exists(wav):
                continue
            try:
                data, rate = _read_wav(wav)
                f0 = _median_f0(data, rate)
                if f0:
                    f0s.append(f0)
            except Exception:
                continue
        if f0s:
            import numpy as np
            med = float(np.median(np.array(f0s)))
            genders[spk] = "female" if med >= _F0_FEMALE_HZ else "male"
    return genders


def _synthesize_stock(tts, text_value: str, language: str, speaker_name: str, workdir: str):
    out = os.path.join(workdir, "xtts_stock_seg.wav")
    # Rows have already been bounded and grouped into spoken phrases. The TTS
    # wrapper otherwise synthesizes each sentence separately and inserts 10,000
    # zero samples after EACH sentence, creating artificial timing pressure.
    tts.tts_to_file(text=text_value, language=language, speaker=speaker_name,
                    file_path=out, split_sentences=False)
    return _read_wav(out)


def _cloned_voice_map(db, media_id: str) -> tuple[dict, list[str]]:
    """speaker_label → (ready voice-sample WAV paths, saved preset, saved settings).

    Also returns human-readable notes explaining every speaker/person that did
    NOT get a cloned voice, so 'why is it using a stock voice' is answerable
    from the job log.
    """
    from sqlalchemy import text
    from tasks.voice import get_ready_voice_paths, MIN_SAMPLE_SECONDS
    rows = db.execute(
        text("""
            SELECT pa.speaker_label, pa.person_id, p.display_name,
                   p.voice_preset, p.voice_settings
            FROM person_appearances pa JOIN people p ON p.id = pa.person_id
            WHERE pa.media_id = :mid
        """),
        {"mid": media_id},
    ).fetchall()
    result = {}
    notes = []
    for speaker_label, person_id, display_name, voice_preset, voice_settings in rows:
        if speaker_label is None:
            notes.append(f"{display_name}: linked by face only (no speaker label on this asset) — cannot map to dialogue")
            continue
        paths = get_ready_voice_paths(db, person_id)
        if paths:
            result[speaker_label] = (paths[:2], voice_preset, voice_settings)
            continue
        # Diagnose why there are no usable samples.
        srows = db.execute(
            text("""
                SELECT status, audio_path, COALESCE(duration_seconds, 0)
                FROM voice_samples WHERE person_id = :pid
            """),
            {"pid": person_id},
        ).fetchall()
        if not srows:
            notes.append(f"{display_name} ({speaker_label}): no voice samples")
            continue
        ready = [(p, d) for s, p, d in srows if s == "ready" and p]
        missing = [p for p, _ in ready if not os.path.isfile(p)]
        total = sum(d for p, d in ready if os.path.isfile(p))
        if not ready:
            statuses = ", ".join(sorted({s for s, _, _ in srows}))
            notes.append(f"{display_name} ({speaker_label}): {len(srows)} sample(s) but none ready (status: {statuses})")
        elif missing:
            notes.append(f"{display_name} ({speaker_label}): {len(missing)} ready sample file(s) missing on disk")
        else:
            notes.append(
                f"{display_name} ({speaker_label}): ready samples total {total:.0f}s "
                f"— need at least {MIN_SAMPLE_SECONDS:.0f}s"
            )
    return result, notes


def _synthesize_xtts(tts, text_value: str, language: str, speaker_wavs, workdir: str,
                     preset=None, settings=None):
    from tasks.voice import synthesize_cloned
    out = os.path.join(workdir, "xtts_seg.wav")
    synthesize_cloned(tts, text_value, language, speaker_wavs, out, preset=preset, settings=settings)
    return _read_wav(out)


def _atempo(samples, sample_rate: int, factor: float, workdir: str):
    """Pitch-preserving speed-up via ffmpeg atempo (chained for factors > 2)."""
    src = os.path.join(workdir, "atempo_in.wav")
    dst = os.path.join(workdir, "atempo_out.wav")
    _write_wav(src, samples, sample_rate)
    filters = []
    remaining = factor
    while remaining > 2.0:
        filters.append("atempo=2.0")
        remaining /= 2.0
    filters.append(f"atempo={remaining:.4f}")
    result = subprocess.run(
        ["ffmpeg", "-y", "-i", src, "-filter:a", ",".join(filters), dst],
        capture_output=True, text=True, timeout=120,
    )
    if result.returncode != 0:
        raise RuntimeError(f"ffmpeg atempo failed: {result.stderr[-400:]}")
    data, _ = _read_wav(dst)
    return data


def _spoken_dub_rows(rows):
    """Intentionally blank translations must not consume speech windows."""
    return [row for row in rows if (row[2] or "").strip()]


def _group_dub_rows(rows):
    """Synthesize connected phrases together, never across speaker changes."""
    grouped = []
    for row in rows:
        start, end, wording, speaker = row
        if (grouped and speaker is not None and grouped[-1][3] == speaker
                and 0 <= start - grouped[-1][1] <= .65
                and end - grouped[-1][0] <= 25
                and len(grouped[-1][2]) + len(wording) < 550):
            previous = grouped[-1]
            grouped[-1] = (previous[0], end, previous[2] + " " + wording, speaker)
        else:
            grouped.append(tuple(row))
    return grouped


def _trim_dub_silence(audio, rate):
    """Remove only near-silent synthesis margins, retaining 80ms padding."""
    import numpy as np
    active = np.flatnonzero(np.abs(audio) > 0.0001)
    if not active.size:
        return audio
    pad = int(.08 * rate)
    return audio[max(0, active[0] - pad):min(audio.size, active[-1] + pad + 1)]


def _plan_dub_room(placements, latest_end, rate):
    """Back-propagate required space within each phrase's existing sync budget.

    Return offsets without mutating anything; failure leaves accepted speech
    untouched. Moving only the current phrase cannot reclaim unused space
    behind an earlier phrase.
    """
    offsets = [p["offset"] for p in placements]
    deadline = latest_end
    for i in range(len(placements) - 1, -1, -1):
        p = placements[i]
        offset = min(p["offset"], deadline - p["audio"].size)
        release = int(max(0, p["start"] - _MAX_LATENESS_S) * rate)
        if offset < release:
            return None
        offsets[i] = offset
        if offset == p["offset"]:
            break
        deadline = offset
    return offsets


def _fit_dub_clip(clip, sample_rate, start, next_start, duration, cursor, workdir):
    """Preserve complete speech within the next cue's lateness budget."""
    offset = max(int(start * sample_rate), cursor)
    deadline = min(duration, next_start + max(0.0, _MAX_LATENESS_S))
    # Use free lead-in to finish by the NEXT cue, not only as an emergency
    # after exhausting its lateness allowance. Otherwise an earlier phrase
    # consumes the following phrase's time even when silence was available.
    minimum_samples = math.ceil(clip.size / _MAX_ATEMPO_FORCE)
    if int(next_start * sample_rate) - offset < minimum_samples:
        earliest = max(cursor, int(max(0.0, start - max(0.0, _MAX_LATENESS_S)) * sample_rate))
        offset = max(earliest, min(offset, int(next_start * sample_rate) - minimum_samples - int(.02 * sample_rate)))
    available = int(deadline * sample_rate) - offset
    if available <= 0:
        raise RuntimeError(
            f"No speech window at {start:.2f}s. Shorten the translated dialogue "
            "or correct overlapping transcript timestamps, then retry; no segment was dropped."
        )
    # Aim to finish by the next cue, accounting for delay already incurred.
    # The old 1.35x preference accumulated delay on every dense sentence and
    # exhausted the budget for later, otherwise fit-able dialogue.
    slot = max(1 / sample_rate, next_start - offset / sample_rate)
    preferred = min(_MAX_ATEMPO_FORCE, max(1.0, clip.size / sample_rate / slot))
    required = clip.size / available
    if required > _MAX_ATEMPO_FORCE:
        raise RuntimeError(
            f"Dub timing cannot fit complete speech at {start:.2f}s: needs "
            f"{required:.2f}x speed (limit {_MAX_ATEMPO_FORCE:.2f}x). "
            "Shorten this translated segment or correct its timestamps, then retry; "
            "no words were trimmed."
        )
    factor = max(preferred, required)
    original = clip
    if factor > 1.0:
        clip = _atempo(original, sample_rate, factor, workdir)
    # FFmpeg's output length is approximate. Retry from the ORIGINAL audio,
    # not from already accelerated audio, and never slice off spoken words.
    if clip.size > available:
        factor *= clip.size / available * 1.01
        if factor <= _MAX_ATEMPO_FORCE:
            clip = _atempo(original, sample_rate, factor, workdir)
    if clip.size > available:
        raise RuntimeError(
            f"Dub timing still exceeds the speech window at {start:.2f}s. "
            "Shorten this translated segment and retry; no words were trimmed."
        )
    return clip, offset, factor > _MAX_ATEMPO


def _fit_or_regenerate(clip, fit, regenerate, reject, save):
    """One fresh synthesis attempt; never reuse audio rejected for timing."""
    try:
        return fit(clip)
    except RuntimeError:
        reject()
    fresh = regenerate()
    result = fit(fresh)  # Still enforce the full timing/word-preservation guard.
    save(fresh)  # Cache raw audio only after the new attempt fits.
    return result


def _duration_adapt_text(source, translated, language, seconds, feedback=None, word_budget=None):
    """Request a concise, meaning-preserving dub line; never truncate words."""
    from tasks.llm_remote import remote_chat
    request = {
        "source": source, "translation": translated, "language": language,
        "available_seconds": round(seconds, 2),
        "maximum_spoken_words": max(1, int(word_budget if word_budget is not None else seconds * 2.3)),
        "previous_review_to_correct": feedback,
    }
    raw = remote_chat([
        {"role": "system", "content": (
            "You adapt translations for naturally paced dubbing. Return JSON "
            '{"text":"...", "meaning_preserved":true}. Use concise idiomatic wording '
            "that can be spoken naturally within the time budget. "
            "Stay within maximum_spoken_words; do not merely paraphrase to the same length. "
            "Preserve every fact, name, number, negation, qualification and intent of the SOURCE. "
            "Use spoken-language equivalents, not literal translations. Discourse "
            "fillers, redundant greetings, and rhetorical padding may be compressed "
            "without losing their communicative intent. Do not omit factual content. "
            "Try natural concise wording before declaring it impossible. If impossible return "
            '{"text":null,"meaning_preserved":false}. No commentary.'
        )},
        {"role": "user", "content": json.dumps(request, ensure_ascii=False)},
    ], max_new_tokens=4096, response_format={"type": "json_object"})
    try:
        data = json.loads(raw)
    except (ValueError, TypeError) as error:
        raise RuntimeError("Duration adaptation returned no valid wording; retrying") from error
    adapted = data.get("text") if isinstance(data, dict) else None
    if (not isinstance(data, dict) or data.get("meaning_preserved") is not True or not isinstance(adapted, str)
            or not adapted.strip() or len(adapted) >= len(translated)):
        raise RuntimeError("Needs timing review: no shorter meaning-preserving dub line available")
    _verify_dub_wording(source, adapted, language)
    return adapted.strip()


def _verify_dub_wording(source, adapted, language):
    """Independently reject omissions/additions in a proposed dub line."""
    from tasks.llm_remote import remote_chat

    if os.getenv("DUB_FACT_REVIEW", "0") == "1":
        return _verify_dub_facts(source, adapted, language)
    verdict_raw = remote_chat([
        {"role": "system", "content": (
            "Check a proposed translation against the source. Return JSON "
            '{"equivalent":true} only if it preserves all facts, names, numbers, '
            "negations, qualifications and intent without factual additions or omissions. "
            "Accept concise idiomatic equivalents and compressed discourse fillers, "
            "redundant greetings or rhetorical padding; do not require word-for-word correspondence. "
            'Otherwise return {"equivalent":false,"issues":"specific factual differences to correct"}.'
        )},
        {"role": "user", "content": json.dumps(
            {"source": source, "proposed": adapted, "language": language}, ensure_ascii=False)},
    ], max_new_tokens=4096, response_format={"type": "json_object"},
       thinking=os.getenv("DUB_REVIEW_THINKING", "0") == "1")
    try:
        verdict = json.loads(verdict_raw)
    except (ValueError, TypeError) as error:
        raise RuntimeError("Duration adaptation meaning check returned no valid result; retrying") from error
    if not isinstance(verdict, dict) or verdict.get("equivalent") is not True:
        issues = verdict.get("issues", "preserve all source facts") if isinstance(verdict, dict) else "invalid review"
        raise RuntimeError(
            f"Needs timing review: concise translation failed meaning check: {str(issues)[:1500]}. "
            f"Rejected wording: {json.dumps(adapted, ensure_ascii=False)}"
        )


def _verify_dub_facts(source, adapted, language):
    """Check every source proposition before deciding equivalence.

    Source extraction never sees the proposed translation. Target review must
    account for the exact fact IDs and cite actual target wording.
    """
    from tasks.llm_remote import remote_chat
    import re

    thinking = os.getenv("DUB_REVIEW_THINKING", "0") == "1"
    def excerpts(text):
        return list(dict.fromkeys([text, *re.split(r"(?<=[.!?;])\s+", text)]))

    def response_schema(name, properties):
        return {"type": "json_schema", "json_schema": {"name": name, "strict": True, "schema": {
            "type": "object", "properties": properties,
            "required": list(properties), "additionalProperties": False,
        }}}

    source_excerpts = excerpts(source)
    fact_schema = response_schema("dub_source_facts", {"facts": {
        "type": "array", "minItems": 1, "maxItems": 32, "items": {
            "type": "object", "properties": {
                "id": {"type": "string", "minLength": 1},
                "claim": {"type": "string", "minLength": 1},
                "source_quote": {"type": "string", "enum": source_excerpts},
            }, "required": ["id", "claim", "source_quote"], "additionalProperties": False,
        },
    }})
    raw = remote_chat([
        {"role": "system", "content": (
            "Extract ALL atomic semantic facts in the source dialogue, including "
            "forms of address, frequency, degree/intensity, negation, conditions, "
            "certainty, names, numbers, dates and temporal order. Split independent "
            "qualifications into separate facts; do not merge intensity or frequency "
            "into a vague summary. Ground each fact in one supplied source excerpt. "
            'Return JSON {"facts":[{"id":"F1","claim":"one precise fact",'
            '"source_quote":"verbatim supporting source text"}]}. '
            "Do not infer facts or omit stated qualifiers. Maximum 32 facts."
        )},
        {"role": "user", "content": json.dumps({"source": source, "excerpts": source_excerpts})},
    ], max_new_tokens=4096, response_format=fact_schema, thinking=thinking)
    try:
        # Structured transport has already validated the JSON object. Do not
        # run the legacy prose parser: it mistakes an early nested array for
        # the outer document and cuts off the object's opening key.
        facts = json.loads(raw)["facts"]
        if not isinstance(facts, list) or not 1 <= len(facts) <= 32:
            raise ValueError("Invalid fact list")
        ids = []
        for fact in facts:
            if (not isinstance(fact, dict) or not isinstance(fact.get("id"), str)
                    or not fact["id"] or not isinstance(fact.get("claim"), str)
                    or not fact["claim"].strip()
                    or not isinstance(fact.get("source_quote"), str)
                    or not fact["source_quote"].strip()
                    or fact["source_quote"] not in source_excerpts):
                raise ValueError("Ungrounded source fact")
            ids.append(fact["id"])
        if len(set(ids)) != len(ids):
            raise ValueError("Duplicate source fact")
    except (ValueError, TypeError, KeyError) as error:
        raise RuntimeError("Duration adaptation fact extraction returned no valid grounded facts") from error
    target_excerpts = excerpts(adapted)
    check_schema = response_schema("dub_fact_review", {
        "checks": {"type": "array", "minItems": len(ids), "maxItems": len(ids), "items": {
            "type": "object", "properties": {
                "id": {"type": "string", "enum": ids},
                "preserved": {"type": "boolean"},
                "target_evidence": {"type": "string", "enum": target_excerpts + [""]},
                "issue": {"type": "string"},
            }, "required": ["id", "preserved", "target_evidence", "issue"], "additionalProperties": False,
        }},
        "added_facts": {"type": "array", "items": {"type": "string"}},
    })
    raw = remote_chat([
        {"role": "system", "content": (
            "Check each source fact against the COMPLETE proposed translation in "
            "its language. Interpret pronouns, ellipsis and idiomatic equivalents "
            "in context across sentences; do not require repeated nouns or identical "
            "sentence structure. Check degree, frequency, negation and temporal order "
            "separately. For EVERY supplied fact ID return exactly one check. "
            "When preserved, select one supplied nonempty target excerpt as target_evidence. "
            "Do not invent a paraphrased quotation. When missing or changed set "
            "preserved=false, use empty evidence and explain. "
            "Also list any unsupported factual additions in added_facts. "
            'Return JSON {"checks":[{"id":"F1","preserved":true,'
            '"target_evidence":"exact target text","issue":""}],"added_facts":[]}.'
        )},
        {"role": "user", "content": json.dumps(
            {"source": source, "facts": facts, "proposed": adapted, "language": language,
             "target_excerpts": target_excerpts},
            ensure_ascii=False)},
    ], max_new_tokens=4096, response_format=check_schema, thinking=thinking)
    try:
        verdict = json.loads(raw)
        checks = verdict["checks"]
        additions = verdict["added_facts"]
        if (not isinstance(checks, list) or len(checks) != len(ids)
                or not all(isinstance(c, dict) and isinstance(c.get("id"), str) for c in checks)
                or {c["id"] for c in checks} != set(ids)
                or not isinstance(additions, list)):
            raise ValueError("Incomplete fact review")
        normalized = " ".join(adapted.casefold().split())
        issues = []
        for check in checks:
            evidence = check.get("target_evidence")
            if (check.get("preserved") is not True or not isinstance(evidence, str)
                    or not evidence.strip() or evidence not in target_excerpts
                    or " ".join(evidence.casefold().split()) not in normalized):
                issues.append(f"{check['id']}: {str(check.get('issue') or 'missing valid target evidence')}")
        if additions:
            issues.append("unsupported additions: " + str(additions))
    except (ValueError, TypeError, KeyError) as error:
        raise RuntimeError("Duration adaptation fact review returned no complete valid result") from error
    if issues:
        raise RuntimeError(
            f"Needs timing review: concise translation failed meaning check: {'; '.join(issues)[:1500]}. "
            f"Rejected wording: {json.dumps(adapted, ensure_ascii=False)}"
        )


@celery_app.task(bind=True, name="tasks.dub.generate_dub", queue="gpu")
def generate_dub(self, media_id: str, job_id: str, target_language: str, use_cloned_voices: bool = False, lip_sync: bool = False):
    db = get_session()
    try:
        import numpy as np

        route = _resolve_dub_route(target_language)
        target = route["target"]
        lang3 = route["mms"]
        xtts_language = route["xtts"]

        from sqlalchemy import text

        # Atomic claim: with acks_late + Redis, this task can be re-delivered
        # while a previous delivery is still running (visibility timeout). If
        # the job row is already 'running' with a fresh heartbeat, another
        # worker owns it — bail out instead of synthesizing the dub twice.
        # A stale heartbeat (>30 min, e.g. after a worker crash) is reclaimable
        # so redelivery can recover the job instead of stranding it.
        now = datetime.utcnow()
        claimed = db.execute(
            text("""
                UPDATE processing_jobs
                SET status = 'running', started_at = :now,
                    celery_task_id = :tid, progress = 0.0, heartbeat_at = :now
                WHERE id = :jid AND (
                    status IN ('pending', 'queued')
                    OR (status = 'running'
                        AND COALESCE(heartbeat_at, started_at, created_at) < :stale)
                )
            """),
            {"now": now, "tid": self.request.id, "jid": job_id,
             "stale": now - timedelta(minutes=30)},
        )
        db.commit()
        if claimed.rowcount == 0:
            return {"skipped": "duplicate delivery — job already running"}
        review_params = read_params(db, job_id)
        if any(r.get("state") != "approved" for r in (review_params.get("dub_reviews") or {}).values()):
            update_job(db, job_id, status="needs_review")
            return {"needs_review": True}
        asset_row = db.execute(
            text("SELECT duration_seconds, original_path, proxy_path FROM media_assets WHERE id = :mid"),
            {"mid": media_id},
        ).fetchone()
        if not asset_row:
            raise RuntimeError("Media asset not found")

        rows = db.execute(
            text("""
                SELECT start_time, end_time, translations ->> :lang, speaker
                FROM transcript_segments
                WHERE media_id = :mid AND translations ->> :lang IS NOT NULL
                ORDER BY start_time
            """),
            {"mid": media_id, "lang": target},
        ).fetchall()
        # Drop rows with non-finite timecodes (bad probe/transcribe data can
        # leave Infinity/NaN in the DB, which crashes int() conversions below).
        dropped = [r for r in rows if not (math.isfinite(float(r[0])) and math.isfinite(float(r[1])))]
        if dropped:
            append_log(db, job_id, f"Skipping {len(dropped)} segment(s) with invalid timecodes")
            rows = [r for r in rows if r not in dropped]
        rows = _spoken_dub_rows(rows)
        original_count = len(rows)
        rows = _group_dub_rows(rows)
        append_log(db, job_id, f"Grouped {original_count} transcript cues into {len(rows)} speaker phrases for natural pacing")
        if not rows:
            raise RuntimeError(
                f"No '{target}' translation found — run translation first"
            )

        # Cloned-voice path: map diarized speakers to ready voice profiles.
        voice_map: dict = {}
        xtts = None
        chatterbox = None
        chatterbox_lang = _to_chatterbox_lang(target)
        if use_cloned_voices and xtts_language:
            voice_map, voice_notes = _cloned_voice_map(db, media_id)
            if voice_map:
                append_log(db, job_id, f"{len(voice_map)} speaker(s) have ready cloned-voice profiles")
            else:
                append_log(db, job_id, "Cloned voices requested but no speaker has a ready voice profile — using stock voices")
            for note in voice_notes:
                append_log(db, job_id, f"No cloned voice — {note}")
                print(f"[dub] no cloned voice — {note}")
        elif use_cloned_voices:
            append_log(db, job_id, f"Cloned voices not supported for '{target}' — using stock voices")

        # Never silently substitute a different voice model after V3 is chosen.
        cloned_route = _resolve_dub_route(target, bool(voice_map))
        force_xtts = cloned_route["engine"] == "xtts-clone"
        if voice_map and chatterbox_lang and not force_xtts:
            from tasks.chatterbox_v3 import chatterbox_variant
            append_log(db, job_id, f"Loading {chatterbox_variant(chatterbox_lang)} (cloned voices)")
            update_job(db, job_id, progress=2.0)
            chatterbox = _load_chatterbox(chatterbox_lang)
            print(f"[dub] loaded {chatterbox.obtv_model_id}")

        # Generic (non-cloned) segments: prefer XTTS stock studio voices,
        # gender-matched to each diarized speaker's pitch. MMS-TTS (one
        # androgynous voice per language) is only the fallback for languages
        # XTTS can't speak.
        speaker_genders: dict = {}
        use_xtts_stock = xtts_language is not None
        if use_xtts_stock or voice_map:
            append_log(db, job_id, "Loading XTTS-v2")
            update_job(db, job_id, progress=3.0)
            from tasks.voice import _load_xtts
            xtts = _load_xtts()

        tokenizer = model = None
        if xtts:
            sample_rate = 24000  # XTTS output rate
        else:
            if not lang3:
                raise RuntimeError(f"No MMS-TTS checkpoint for '{target}'")
            append_log(db, job_id, f"Loading TTS model: facebook/mms-tts-{lang3}")
            update_job(db, job_id, progress=5.0)
            tokenizer, model, sample_rate = _load_tts(lang3)

        asset_duration = float(asset_row[0]) if asset_row[0] else 0.0
        if not math.isfinite(asset_duration) or asset_duration <= 0:
            asset_duration = float(rows[-1][1]) + 1.0
        duration = max(asset_duration, float(rows[-1][1]))
        timeline = np.zeros(int(duration * sample_rate) + sample_rate, dtype=np.float32)

        append_log(db, job_id, f"Synthesizing {len(rows)} segments ({target})")
        append_log(db, job_id, f"Natural pacing: maximum {_MAX_ATEMPO_FORCE:.2f}x acceleration; incompatible segments require timing review")
        total = len(rows)
        last_report = time.monotonic()
        synthesized = 0
        place_cursor = 0

        cloned_count = 0
        chatterbox_count = 0
        chatterbox_failures = 0
        unknown_gender_speakers: set = set()
        forced_refits = 0
        cache_hits = 0
        placed_spans: list = []
        placements: list = []
        # Per-segment synthesis cache so a crashed/re-queued long-form job
        # resumes instead of re-synthesizing hours of finished speech. Keyed
        # by text + engine + speaker, so translation edits invalidate cleanly.
        import hashlib
        import shutil
        cache_dir = os.path.join(DUBS_DIR, f".work_{media_id}_{target}")
        os.makedirs(cache_dir, exist_ok=True)
        with tempfile.TemporaryDirectory() as workdir:
            if use_xtts_stock:
                speaker_genders = _speaker_genders(db, media_id, workdir)
                if speaker_genders:
                    summary = ", ".join(f"{s}: {g}" for s, g in sorted(speaker_genders.items()))
                    append_log(db, job_id, f"Gender-matched stock voices — {summary}")

            for i, (start_time, end_time, seg_text, speaker) in enumerate(rows):
                seg_text = (seg_text or "").strip()
                if not seg_text:
                    continue
                cloned = voice_map.get(speaker) if (xtts or chatterbox) else None
                intended_tag = (
                    chatterbox.obtv_model_id if (cloned and chatterbox is not None)
                    else "xtts-clone" if cloned
                    else "stock" if use_xtts_stock
                    else "mms"
                )
                # Voice fingerprint: reference sample paths + mtimes, preset and
                # settings — editing a voice profile invalidates cached clips.
                voice_fp = ""
                if cloned:
                    _sw, _vp, _vs = cloned
                    try:
                        stat = [(p, os.path.getmtime(p)) for p in _sw]
                    except OSError:
                        stat = list(_sw)
                    voice_fp = hashlib.md5(json.dumps([_vp, _vs, stat], default=str, sort_keys=True).encode()).hexdigest()[:10]
                elif use_xtts_stock:
                    voice_fp = speaker_genders.get(speaker, "male")

                review_key = key_for(start_time, end_time, seg_text, speaker, intended_tag, voice_fp)
                approved = (review_params.get("dub_reviews") or {}).get(review_key)
                if not approved:
                    previous = next((r for r in (review_params.get("dub_reviews") or {}).values()
                        if r.get("state") == "approved" and r.get("source_start") == float(start_time)
                        and r.get("source_end") == float(end_time) and r.get("source_speaker") == speaker), None)
                    if previous:
                        # A voice/translation change must never silently turn an
                        # approved cloned performance into newly generated audio.
                        block_passage(db, job_id, {**previous, "restart_required": True,
                            "error": "Voice settings or translated dialogue changed after approval. Cancel this dub and start a new one."})
                if approved and approved.get("state") == "approved":
                    current_source = db.execute(text(
                        "SELECT string_agg(text, ' ' ORDER BY start_time,end_time) "
                        "FROM transcript_segments WHERE media_id=:mid "
                        "AND start_time>=:start AND end_time<=:end "
                        "AND speaker IS NOT DISTINCT FROM :speaker"
                    ), {"mid": media_id, "start": start_time, "end": end_time,
                        "speaker": speaker}).scalar() or ""
                    if current_source != approved["source_text"]:
                        block_passage(db, job_id, {**approved, "source_text": current_source,
                            "error": "The source transcript changed; review the new source before approving"})
                    seg_text = approved["text"]
                else:
                    approved = None

                def _seg_cache_path(tag: str) -> str:
                    key = hashlib.md5(
                        f"natural-phrase-v2|{seg_text}|{tag}|{speaker}|{target}|{sample_rate}|{voice_fp}".encode()
                    ).hexdigest()[:16]
                    return os.path.join(cache_dir, f"{i}_{key}.npy")

                # Only a clip synthesized by the SAME intended engine counts as
                # a cache hit — a fallback-engine clip cached earlier must not
                # impersonate the preferred engine on resume.
                adaptation_path = _seg_cache_path(intended_tag) + ".wording.json"
                original_wording = seg_text
                if (not approved and os.getenv("DUB_AUTOMATIC_REWRITE", "0") == "1"
                        and os.path.exists(adaptation_path)):
                    with open(adaptation_path) as saved:
                        adapted = json.load(saved)
                    if (adapted.get("original") == seg_text
                            and adapted.get("start") == float(start_time)
                            and adapted.get("end") == float(end_time)
                            and isinstance(adapted.get("text"), str)
                            and adapted["text"].strip()):
                        seg_text = adapted["text"]
                cache_path = _seg_cache_path(intended_tag)
                actual_tag = intended_tag
                clip = None
                if approved:
                    try:
                        approved_path = preview_path(job_id, review_key, approved["revision"])
                        with open(approved_path, "rb") as saved:
                            if hashlib.sha256(saved.read()).hexdigest() != approved.get("preview_sha256"):
                                raise RuntimeError("Preview audio changed since approval")
                        clip, clip_rate = _read_wav(approved_path)
                        clip = _resample(clip, clip_rate, sample_rate, workdir)
                    except Exception as error:
                        block_passage(db, job_id, {**approved, "error": f"Approved preview unavailable: {error}"})
                elif os.path.exists(cache_path):
                    try:
                        clip = np.load(cache_path, allow_pickle=False)
                        cache_hits += 1
                    except Exception:
                        clip = None
                try:
                    if clip is not None:
                        pass  # resumed from cache
                    elif cloned:
                        speaker_wavs, voice_preset, voice_settings = cloned
                        voice_settings = {**(voice_settings or {}), "speed": 1.0}
                        if chatterbox is not None:
                            # Retry once, then fail rather than switching voices.
                            for attempt in (1, 2):
                                try:
                                    clip, clip_rate = _synthesize_chatterbox(
                                        chatterbox, seg_text, chatterbox_lang,
                                        speaker_wavs[0], workdir, voice_settings,
                                    )
                                    chatterbox_count += 1
                                    break
                                except Exception as e:
                                    if attempt == 2:
                                        raise RuntimeError(
                                            f"Chatterbox V3 failed twice on segment {i + 1}; "
                                            "no fallback voice was substituted"
                                        ) from e
                        if clip is None:
                            actual_tag = "xtts-clone"
                            clip, clip_rate = _synthesize_xtts(
                                xtts, seg_text, xtts_language, speaker_wavs, workdir,
                                preset=voice_preset, settings=voice_settings,
                            )
                        clip = _resample(clip, clip_rate, sample_rate, workdir)
                        cloned_count += 1
                    elif use_xtts_stock:
                        gender = speaker_genders.get(speaker)
                        if gender is None:
                            gender = "male"
                            if speaker not in unknown_gender_speakers:
                                unknown_gender_speakers.add(speaker)
                                append_log(db, job_id, f"No pitch estimate for speaker '{speaker}' — defaulting to the male stock voice")
                        clip, clip_rate = _synthesize_stock(
                            xtts, seg_text, xtts_language, STOCK_VOICES[gender], workdir
                        )
                        clip = _resample(clip, clip_rate, sample_rate, workdir)
                    else:
                        if model is None:
                            append_log(db, job_id, f"Loading TTS model: facebook/mms-tts-{lang3}")
                            tokenizer, model, mms_rate = _load_tts(lang3)
                        clip = _synthesize(tokenizer, model, seg_text)
                        if clip is not None and clip.size:
                            clip = _resample(clip, int(model.config.sampling_rate), sample_rate, workdir)
                except Exception as e:
                    import traceback
                    tb_line = traceback.format_exc().strip().splitlines()[-3:]
                    append_log(db, job_id, f"Segment {i + 1}/{total} failed: {e} | {' / '.join(tb_line)}")
                    raise RuntimeError(
                        f"Dub stopped at segment {i + 1}/{total} to avoid missing dialogue: {e}"
                    ) from e
                if clip is None or clip.size == 0:
                    raise RuntimeError(f"Segment {i + 1}/{total} produced no speech")
                # Cache under the engine that ACTUALLY produced the clip.
                save_path = _seg_cache_path(actual_tag)
                if not os.path.exists(save_path):
                    try:
                        np.save(save_path, clip.astype(np.float32), allow_pickle=False)
                    except Exception:
                        pass  # cache is best-effort; synthesis result is still used

                start = float(start_time)
                next_start = float(rows[i + 1][0]) if i + 1 < total else duration
                if not math.isfinite(next_start):
                    next_start = duration
                def regenerate():
                    # Same engine, voice and text: no translated words omitted
                    # and no voice substitution to disguise a synthesis failure.
                    if cloned:
                        speaker_wavs, voice_preset, voice_settings = cloned
                        voice_settings = {**(voice_settings or {}), "speed": 1.0}
                    if cloned and chatterbox is not None:
                        fresh, rate = _synthesize_chatterbox(
                            chatterbox, seg_text, chatterbox_lang,
                            speaker_wavs[0], workdir, voice_settings,
                        )
                    elif cloned:
                        fresh, rate = _synthesize_xtts(
                            xtts, seg_text, xtts_language, speaker_wavs, workdir,
                            preset=voice_preset, settings=voice_settings,
                        )
                    elif use_xtts_stock:
                        fresh, rate = _synthesize_stock(
                            xtts, seg_text, xtts_language,
                            STOCK_VOICES[speaker_genders.get(speaker, "male")], workdir,
                        )
                    else:
                        fresh = _synthesize(tokenizer, model, seg_text)
                        rate = int(model.config.sampling_rate)
                    if fresh is None or fresh.size == 0:
                        raise RuntimeError(f"Segment {i + 1}: regeneration produced no speech")
                    return _resample(fresh, rate, sample_rate, workdir)

                def reject():
                    if os.path.exists(save_path):
                        os.replace(save_path, save_path + ".timing-rejected")
                    append_log(db, job_id, f"Segment {i + 1}: speech exceeded timing budget; regenerating once with the same voice and text")

                def fit(audio):
                    nonlocal place_cursor
                    if approved:
                        # Reuse exactly what the editor heard, never regenerate
                        # or accelerate an approved preview on full-job resume.
                        offset = round(approved["start"] * sample_rate)
                        if (offset < place_cursor or
                                offset + audio.size > min(duration, approved["end"]) * sample_rate + 1):
                            block_passage(db, job_id, {**approved,
                                "error": "Earlier speech changed the available window; preview this passage again"})
                        return audio, offset, False
                    audio = _trim_dub_silence(audio, sample_rate)
                    try:
                        return _fit_dub_clip(
                            audio, sample_rate, start, next_start, duration, place_cursor, workdir
                        )
                    except RuntimeError:
                        deadline = int(min(duration, next_start + _MAX_LATENESS_S) * sample_rate)
                        needed_start = deadline - math.ceil(audio.size / _MAX_ATEMPO_FORCE) - int(.03 * sample_rate)
                        if needed_start < int(max(0, start - _MAX_LATENESS_S) * sample_rate):
                            raise
                        offsets = _plan_dub_room(placements, needed_start, sample_rate)
                        if offsets is None or not placements or offsets[-1] == placements[-1]["offset"]:
                            raise
                        moved = [(p, new) for p, new in zip(placements, offsets) if p["offset"] != new]
                        for p, new in moved:
                            timeline[p["offset"]:p["offset"] + p["audio"].size] = 0
                        for p, new in moved:
                            p["offset"] = new
                            timeline[new:new + p["audio"].size] = p["audio"]
                        for j, p in enumerate(placements):
                            placed_spans[j] = (p["offset"] / sample_rate,
                                               (p["offset"] + p["audio"].size) / sample_rate)
                        place_cursor = placements[-1]["offset"] + placements[-1]["audio"].size
                        append_log(db, job_id, f"Segment {i + 1}: redistributed {len(moved)} preceding phrase(s) within the sync budget; no speech accelerated or removed")
                        return _fit_dub_clip(
                            audio, sample_rate, start, next_start, duration, place_cursor, workdir
                        )

                try:
                    clip, offset, refitted = _fit_or_regenerate(
                        clip, fit, regenerate, reject,
                        lambda audio: np.save(save_path, audio.astype(np.float32), allow_pickle=False),
                    )
                except RuntimeError as timing_error:
                    if "speech" not in str(timing_error).lower() and "timing" not in str(timing_error).lower():
                        raise
                    source_row = db.execute(text(
                        "SELECT string_agg(text, ' ' ORDER BY start_time,end_time), "
                        "string_agg(translations ->> :lang, ' ' ORDER BY start_time,end_time) "
                        "FROM transcript_segments WHERE media_id=:mid "
                        "AND start_time>=:start AND end_time<=:end "
                        "AND speaker IS NOT DISTINCT FROM :speaker"
                    ), {"mid": media_id, "start": start_time, "end": end_time,
                        "speaker": speaker, "lang": target}).fetchone()
                    source = source_row[0] if source_row else None
                    if not source:
                        raise
                    budget = min(duration, next_start + _MAX_LATENESS_S) - max(
                        0.0, start - _MAX_LATENESS_S, place_cursor / sample_rate
                    )
                    original_text = seg_text
                    def request_review(error):
                        voice = None
                        if cloned:
                            paths, preset, settings = cloned
                            voice = {"paths": list(paths), "preset": preset, "settings": settings,
                                     "files": [[p, os.path.getmtime(p)] for p in paths]}
                        block_passage(db, job_id, {
                            "key": review_key, "revision": 1, "source_start": float(start_time),
                            "source_end": float(end_time), "source_text": source,
                            "source_speaker": speaker,
                            "source_translation": source_row[1],
                            "original_text": original_wording, "text": original_wording,
                            "start": max(start, place_cursor / sample_rate),
                            "end": min(duration, next_start + _MAX_LATENESS_S),
                            "min_start": max(0.0, start - _MAX_LATENESS_S, place_cursor / sample_rate),
                            "max_end": min(duration, next_start + _MAX_LATENESS_S),
                            "engine": intended_tag, "gender": speaker_genders.get(speaker, "male"),
                            "voice": voice, "sample_rate": sample_rate, "error": str(error),
                        })
                    # No wording model has qualified yet. Human review is the
                    # default; automatic rewriting requires explicit opt-in.
                    if os.getenv("DUB_AUTOMATIC_REWRITE", "0") != "1":
                        request_review(timing_error)
                    adaptation_feedback = None
                    measured_original = _trim_dub_silence(clip, sample_rate).size / sample_rate
                    # The selected voice's measured rate is a better initial
                    # estimate than an arbitrarily restrictive words/second
                    # constant. Actual synthesis still has to pass fitting.
                    measured_rate = len(original_text.split()) / max(.1, measured_original)
                    word_budget = max(1, int(budget * min(3.0, measured_rate) * .95))
                    for adaptation_attempt in range(3):
                        try:
                            seg_text = _duration_adapt_text(
                                source, original_text, target, max(.1, budget), adaptation_feedback,
                                word_budget=word_budget,
                            )
                            fresh = regenerate()
                            # Calibrate the next attempt to the actual voice,
                            # not a generic reading-rate assumption.
                            measured_seconds = _trim_dub_silence(fresh, sample_rate).size / sample_rate
                            if measured_seconds > budget:
                                word_budget = max(1, min(word_budget, int(
                                    len(seg_text.split()) * budget / measured_seconds * .95
                                )))
                            clip, offset, refitted = fit(fresh)
                            break
                        except RuntimeError as error:
                            adaptation_feedback = {
                                "rejected_wording": seg_text,
                                "issue": str(error),
                            }
                            seg_text = original_text
                            if adaptation_attempt == 2:
                                request_review(error)
                    append_log(db, job_id, f"Segment {i + 1}: duration-aware wording for {budget:.2f}s: {seg_text}")
                    # Adapted speech has different text: never impersonate the
                    # original translation in the synthesis cache.
                    np.save(_seg_cache_path(actual_tag), fresh.astype(np.float32), allow_pickle=False)
                    with open(adaptation_path + ".tmp", "w") as saved:
                        json.dump({"original": original_wording, "text": seg_text,
                                   "start": float(start_time), "end": float(end_time)}, saved)
                    os.replace(adaptation_path + ".tmp", adaptation_path)
                if offset < int(start * sample_rate):
                    append_log(db, job_id, f"Segment {i + 1}: used {start - offset / sample_rate:.2f}s of unoccupied lead-in within the sync budget; complete speech retained")
                forced_refits += int(refitted)

                end = min(offset + clip.size, timeline.size)
                if offset < timeline.size:
                    timeline[offset:end] += clip[: end - offset]
                    place_cursor = end
                    # Actual placed window (post-atempo, post-shift) — this is
                    # what the lip-sync pass must follow, not the source
                    # segment times.
                    placed_spans.append((offset / sample_rate, end / sample_rate))
                    placements.append({"start": start, "offset": offset, "audio": clip})
                synthesized += 1

                now = time.monotonic()
                if now - last_report >= 3 or i + 1 == total:
                    update_job(db, job_id, progress=round(5.0 + 85.0 * (i + 1) / total, 1))
                    last_report = now

            if synthesized == 0:
                raise RuntimeError("No segments could be synthesized")

            video_src = asset_row[2] or asset_row[1]
            speech_wav = None
            if lip_sync:
                # Lip-sync must follow the dubbed SPEECH only — background
                # music/ambience in the mel spectrogram poisons mouth shapes.
                speech_wav = os.path.join(workdir, "dub_speech.wav")
                _write_wav(speech_wav, timeline, sample_rate)
            keep_bg = os.getenv("DUB_KEEP_BACKGROUND", "1").lower() not in ("0", "false", "no")
            if keep_bg and video_src and os.path.exists(video_src):
                try:
                    append_log(db, job_id, "Separating original background audio (music/ambience) to keep under the dub")
                    update_job(db, job_id, progress=90.0)
                    bg = _extract_background(video_src, duration, sample_rate, workdir)
                    gain = float(os.getenv("DUB_BG_GAIN", "0.9") or "0.9")
                    n_mix = min(bg.size, timeline.size)
                    timeline[:n_mix] += bg[:n_mix] * gain
                    append_log(db, job_id, f"Background kept (gain {gain})")
                except Exception as e:
                    append_log(db, job_id, f"Background separation failed ({e}) — dubbing speech only")

            peak = float(np.max(np.abs(timeline)))
            if peak > 0.95:
                timeline *= 0.95 / peak

            append_log(db, job_id, "Encoding dubbed track to M4A")
            update_job(db, job_id, progress=92.0)
            mix_wav = os.path.join(workdir, "dub_mix.wav")
            _write_wav(mix_wav, timeline, sample_rate)

            os.makedirs(DUBS_DIR, exist_ok=True)
            out_path = os.path.join(DUBS_DIR, f"{media_id}_{target}.m4a")
            tmp_out = os.path.join(workdir, "dub_out.m4a")
            result = subprocess.run(
                ["ffmpeg", "-y", "-i", mix_wav, "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart", tmp_out],
                capture_output=True, text=True, timeout=600,
            )
            if result.returncode != 0:
                raise RuntimeError(f"ffmpeg AAC encode failed: {result.stderr[-400:]}")
            import shutil
            shutil.copyfile(tmp_out, out_path)

            # Mux a playable dubbed VIDEO: copy the video stream (no re-encode)
            # and attach the dubbed track, so the player can switch sources
            # instead of syncing a separate audio element.
            # The player switches its source to this MP4, so a missing mux
            # must FAIL the job — otherwise the language is advertised as
            # dubbed and playback 404s.
            video_src = asset_row[2] or asset_row[1]
            if not video_src or not os.path.exists(video_src):
                raise RuntimeError("Source video unavailable — cannot produce dubbed video")
            append_log(db, job_id, "Muxing dubbed video")
            update_job(db, job_id, progress=96.0)
            tmp_mp4 = os.path.join(workdir, "dub_video.mp4")
            result = subprocess.run(
                ["ffmpeg", "-y", "-i", video_src, "-i", tmp_out,
                 "-map", "0:v:0", "-map", "1:a:0",
                 "-c:v", "copy", "-c:a", "copy",
                 "-movflags", "+faststart", "-shortest", tmp_mp4],
                capture_output=True, text=True, timeout=1800,
            )
            if result.returncode != 0 or not os.path.exists(tmp_mp4):
                raise RuntimeError(f"Dubbed video mux failed: {result.stderr[-300:]}")

            # Optional lip-sync pass: rewrite mouth regions inside dubbed
            # speech windows. Any failure falls back to the audio-only dub —
            # a playable dub always ships.
            if lip_sync and speech_wav and placed_spans:
                try:
                    append_log(db, job_id, "Lip-sync pass: loading Wav2Lip-GAN (first run downloads ~400 MB)")
                    update_job(db, job_id, progress=97.0)
                    from tasks import lipsync as _lipsync
                    synced_mp4 = os.path.join(workdir, "dub_synced.mp4")
                    last_ls = [time.monotonic()]
                    last_ls_log = [time.monotonic()]

                    def _ls_progress(frac, done=0, total_f=0):
                        now = time.monotonic()
                        if now - last_ls[0] >= 3:
                            update_job(db, job_id, progress=round(97.0 + 2.5 * frac, 1))
                            last_ls[0] = now
                        # Heartbeat in the job log so "running vs stuck" is
                        # visible from the Jobs page, not just nvidia-smi.
                        if now - last_ls_log[0] >= 30 and total_f:
                            append_log(db, job_id, f"Lip sync: {done}/{total_f} frames")
                            last_ls_log[0] = now

                    stats = _lipsync.apply_lipsync(
                        tmp_mp4, speech_wav, placed_spans, synced_mp4,
                        progress=_ls_progress,
                        log=lambda m: append_log(db, job_id, m),
                    )
                    tmp_mp4 = synced_mp4
                    append_log(db, job_id, f"Lip sync applied to {stats['synced_frames']}/{stats['total_frames']} frames")
                except Exception as e:
                    import traceback
                    tb_line = " / ".join(traceback.format_exc().strip().splitlines()[-3:])
                    append_log(db, job_id, f"Lip sync failed ({e}) — keeping audio-only dub | {tb_line}")
                    print(f"[dub] lip sync failed: {e}")
            elif lip_sync:
                append_log(db, job_id, "Lip sync requested but no dubbed speech spans — skipped")

            shutil.copyfile(tmp_mp4, os.path.join(DUBS_DIR, f"{media_id}_{target}.mp4"))

        db.execute(
            text("""
                UPDATE media_assets
                SET dubbed_languages = (
                    SELECT jsonb_agg(DISTINCT lang)
                    FROM jsonb_array_elements_text(
                        COALESCE(dubbed_languages, '[]'::jsonb) || CAST(:lang AS jsonb)
                    ) AS lang
                )
                WHERE id = :mid
            """),
            {"lang": json.dumps([target]), "mid": media_id},
        )
        db.commit()

        # Job done — drop the per-segment resume cache.
        try:
            shutil.rmtree(cache_dir, ignore_errors=True)
        except Exception:
            pass
        if cache_hits:
            append_log(db, job_id, f"Resumed {cache_hits} segment(s) from the previous attempt's cache")
        if forced_refits:
            append_log(db, job_id, f"Fit {forced_refits} segment(s) within the sync budget using stronger pitch-preserving speed-up; no speech trimmed or dropped")

        update_job(db, job_id, status="success", finished_at=datetime.utcnow(), progress=100.0)
        cloned_note = (
            f" ({cloned_count} in cloned voices — {chatterbox_count} chatterbox, "
            f"{cloned_count - chatterbox_count} XTTS)"
        ) if cloned_count else ""
        print(f"[dub] {target}: {synthesized}/{total} segments — "
              f"{chatterbox_count} chatterbox, {cloned_count - chatterbox_count} cloned-XTTS, "
              f"{synthesized - cloned_count} stock/MMS")
        append_log(db, job_id, f"Dubbed {synthesized}/{total} segments to '{target}'{cloned_note} → {os.path.basename(out_path)}")

    except PassageBlocked as e:
        db.rollback()
        append_log(db, job_id, str(e))
        update_job(db, job_id, status="needs_review", error_message=str(e),
                   finished_at=datetime.utcnow())
        return {"needs_review": True}
    except Exception as e:
        import traceback
        db.rollback()
        tb_tail = " / ".join(traceback.format_exc().strip().splitlines()[-3:])
        append_log(db, job_id, f"Traceback: {tb_tail}")
        update_job(db, job_id, status="error", error_message=str(e), finished_at=datetime.utcnow())
        raise
    finally:
        db.close()
