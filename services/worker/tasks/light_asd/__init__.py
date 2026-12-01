"""Light-ASD active speaker detection runtime (self-hosted, ~1M params).

Scores, per video frame (25 fps), whether a face crop's lip movement is in
sync with the audio. The 4 MB TalkSet weights ship next to this file (GPU
worker containers have no internet) and are verified by SHA-256. No pip
dependency: MFCC is reimplemented below to match python_speech_features.mfcc
exactly, which the model was trained on.
"""
import hashlib
import math
import os
import threading

import numpy as np

# From Light-ASD commit ed38c232de5e, weight/finetuning_TalkSet.model.
WEIGHTS_SHA256 = "efc375833887eefa9d209dc92810e18519b04c3c73ea35a549f2a7f40b7d94d5"
MODEL_NAME = "light-asd-talkset"

VIDEO_FPS = 25
AUDIO_FPS = 100   # MFCC frames per second (10 ms step)
SAMPLE_RATE = 16000

_lock = threading.Lock()
_cache: dict = {}


def weights_path() -> str:
    return os.getenv("ASD_MODEL_PATH", "") or os.path.join(os.path.dirname(__file__), "finetuning_TalkSet.model")


def _ensure_weights() -> str:
    path = weights_path()
    with open(path, "rb") as f:
        digest = hashlib.sha256(f.read()).hexdigest()
    if digest != WEIGHTS_SHA256 and not os.getenv("ASD_MODEL_PATH"):
        raise RuntimeError(f"Light-ASD weights checksum mismatch ({digest})")
    return path


def load_model():
    """Returns (model, head, device). Cached per process."""
    with _lock:
        if "m" in _cache:
            return _cache["m"]
        import torch
        import torch.nn as nn
        from .model import ASD_Model

        class _Wrapper(nn.Module):
            # Mirrors upstream ASD.py attribute names so state-dict keys
            # ("model.*", "lossAV.FC.*") load unchanged.
            def __init__(self):
                super().__init__()
                self.model = ASD_Model()
                self.lossAV = nn.Module()
                self.lossAV.FC = nn.Linear(128, 2)

        w = _Wrapper()
        state = torch.load(_ensure_weights(), map_location="cpu")
        own = w.state_dict()
        loaded = 0
        for name, param in state.items():
            key = name if name in own else name.replace("module.", "")
            if key in own and own[key].shape == param.shape:
                own[key].copy_(param)
                loaded += 1
        needed = [k for k in own if not k.endswith("num_batches_tracked")]
        if loaded < len(needed):
            raise RuntimeError(f"Light-ASD weights incomplete: loaded {loaded} of {len(needed)} tensors")
        device = "cuda" if torch.cuda.is_available() else "cpu"
        w.eval().to(device)
        _cache["m"] = (w.model, w.lossAV.FC, device)
        return _cache["m"]


def release_model() -> None:
    with _lock:
        _cache.pop("m", None)


# ── MFCC identical to python_speech_features.mfcc(audio, 16000, numcep=13,
#    winlen=0.025, winstep=0.010) ─────────────────────────────────────────────

def _hz2mel(hz):
    return 2595 * np.log10(1 + hz / 700.0)


def _mel2hz(mel):
    return 700 * (10 ** (mel / 2595.0) - 1)


def _filterbanks(nfilt=26, nfft=512, samplerate=SAMPLE_RATE, lowfreq=0, highfreq=None):
    highfreq = highfreq or samplerate / 2
    melpoints = np.linspace(_hz2mel(lowfreq), _hz2mel(highfreq), nfilt + 2)
    bins = np.floor((nfft + 1) * _mel2hz(melpoints) / samplerate)
    fbank = np.zeros([nfilt, nfft // 2 + 1])
    for j in range(nfilt):
        for i in range(int(bins[j]), int(bins[j + 1])):
            fbank[j, i] = (i - bins[j]) / (bins[j + 1] - bins[j])
        for i in range(int(bins[j + 1]), int(bins[j + 2])):
            fbank[j, i] = (bins[j + 2] - i) / (bins[j + 2] - bins[j + 1])
    return fbank


_FB = None


def mfcc(signal, samplerate=SAMPLE_RATE, winlen=0.025, winstep=0.010, numcep=13,
         nfilt=26, nfft=512, preemph=0.97, ceplifter=22):
    from scipy.fftpack import dct
    global _FB
    signal = np.asarray(signal, dtype=np.float64)
    signal = np.append(signal[0], signal[1:] - preemph * signal[:-1])
    frame_len = int(round(winlen * samplerate))
    frame_step = int(round(winstep * samplerate))
    slen = len(signal)
    if slen <= frame_len:
        numframes = 1
    else:
        numframes = 1 + int(math.ceil((1.0 * slen - frame_len) / frame_step))
    padlen = int((numframes - 1) * frame_step + frame_len)
    padded = np.concatenate((signal, np.zeros(padlen - slen)))
    idx = np.tile(np.arange(0, frame_len), (numframes, 1)) + \
        np.tile(np.arange(0, numframes * frame_step, frame_step), (frame_len, 1)).T
    frames = padded[idx.astype(np.int32, copy=False)]
    mag = np.absolute(np.fft.rfft(frames, nfft))
    pspec = 1.0 / nfft * np.square(mag)
    energy = np.sum(pspec, 1)
    energy = np.where(energy == 0, np.finfo(float).eps, energy)
    if _FB is None:
        _FB = _filterbanks(nfilt, nfft, samplerate)
    feat = np.dot(pspec, _FB.T)
    feat = np.where(feat == 0, np.finfo(float).eps, feat)
    feat = np.log(feat)
    feat = dct(feat, type=2, axis=1, norm="ortho")[:, :numcep]
    n = np.arange(feat.shape[1])
    feat = feat * (1 + (ceplifter / 2.0) * np.sin(np.pi * n / ceplifter))
    feat[:, 0] = np.log(energy)
    return feat


def face_crop_112(frame_bgr, cx, cy, half, crop_scale=0.40):
    """Upstream Columbia_test crop: pad, take the box around the face with
    extra room below for the mouth, resize to 224, grayscale, center 112."""
    import cv2
    bs = float(half)
    bsi = int(bs * (1 + 2 * crop_scale))
    padded = np.pad(frame_bgr, ((bsi, bsi), (bsi, bsi), (0, 0)), "constant", constant_values=(110, 110))
    my, mx = cy + bsi, cx + bsi
    face = padded[int(my - bs):int(my + bs * (1 + 2 * crop_scale)),
                  int(mx - bs * (1 + crop_scale)):int(mx + bs * (1 + crop_scale))]
    if face.size == 0:
        return None
    face = cv2.resize(face, (224, 224))
    gray = cv2.cvtColor(face, cv2.COLOR_BGR2GRAY)
    return gray[56:168, 56:168]


def score_track(audio_feat: np.ndarray, faces: np.ndarray) -> np.ndarray:
    """Per-video-frame speaking scores (>0 = speaking) for one face track.
    audio_feat: (T*4, 13) MFCC aligned to the track; faces: (T, 112, 112)."""
    import torch
    model, head, device = load_model()
    length = min((audio_feat.shape[0] - audio_feat.shape[0] % 4) / AUDIO_FPS, faces.shape[0] / VIDEO_FPS)
    if length <= 0:
        return np.zeros(0)
    a = audio_feat[: int(round(length * AUDIO_FPS))]
    v = faces[: int(round(length * VIDEO_FPS))]
    all_scores = []
    with torch.no_grad():
        # Upstream averages several chunk durations for stability.
        for duration in (1, 1, 2, 2, 3):
            scores = []
            for i in range(int(math.ceil(length / duration))):
                ia = torch.as_tensor(a[i * duration * AUDIO_FPS:(i + 1) * duration * AUDIO_FPS],
                                     dtype=torch.float32).unsqueeze(0).to(device)
                iv = torch.as_tensor(v[i * duration * VIDEO_FPS:(i + 1) * duration * VIDEO_FPS],
                                     dtype=torch.float32).unsqueeze(0).to(device)
                if ia.shape[1] < 4 or iv.shape[1] < 1:
                    continue
                ea = model.forward_audio_frontend(ia)
                ev = model.forward_visual_frontend(iv)
                n = min(ea.shape[1], ev.shape[1])
                out = model.forward_audio_visual_backend(ea[:, :n], ev[:, :n])
                scores.extend(head(out)[:, 1].float().cpu().numpy().tolist())
            all_scores.append(scores[: v.shape[0]])
    n = min(len(s) for s in all_scores)
    return np.mean(np.array([s[:n] for s in all_scores]), axis=0)
