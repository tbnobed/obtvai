"""Active speaker detection: which on-screen face (if any) is actually saying
each diarized voice's words.

Runs after diarize and face_detect (both queue it; the one that finishes
first exits when the other is still pending), then queues identify. For a
sample of each speaker's speech windows it decodes the video at 25 fps,
tracks faces with SCRFD, maps each track to this asset's face clusters by
ArcFace similarity, and scores lip/audio sync with Light-ASD. Per-(speaker,
cluster) agreement lands in speaker_face_sync; identify links a voice to a
face only from that evidence, and records voices with no synced face as
off-camera narration.
"""
import json
import os
import subprocess
import time
import uuid
from datetime import datetime

from app import celery_app
from config import AUDIO_DIR
from db import get_session
from tasks.base import append_log, create_job, update_job
from tasks.speaker_links import TRACK_MIN_SECONDS, speech_windows, window_winner

FPS = 25
DETECT_EVERY = 5            # SCRFD on every 5th frame (5 per second), boxes interpolated
TRACK_IOU = 0.3
TRACK_MAX_GAP = 2 * DETECT_EVERY
CLUSTER_MATCH_SIM = 0.45    # ArcFace sim to tie a track to a face cluster
MAX_DECODE_HEIGHT = 720


def _video_size(path: str) -> tuple[int, int]:
    out = subprocess.check_output(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
         "stream=width,height", "-of", "json", path], timeout=60)
    st = json.loads(out)["streams"][0]
    w, h = int(st["width"]), int(st["height"])
    if h > MAX_DECODE_HEIGHT:
        w, h = int(round(w * MAX_DECODE_HEIGHT / h / 2) * 2), MAX_DECODE_HEIGHT
    return w, h


def _decode(path: str, start: float, dur: float, w: int, h: int):
    import numpy as np
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-ss", f"{start:.3f}", "-i", path,
           "-t", f"{dur:.3f}", "-an", "-vf", f"fps={FPS},scale={w}:{h}",
           "-f", "rawvideo", "-pix_fmt", "bgr24", "pipe:1"]
    raw = subprocess.run(cmd, capture_output=True, timeout=120).stdout
    n = len(raw) // (w * h * 3)
    if n == 0:
        return None
    return np.frombuffer(raw[: n * w * h * 3], dtype=np.uint8).reshape(n, h, w, 3)


def _iou(a, b) -> float:
    x1, y1 = max(a[0], b[0]), max(a[1], b[1])
    x2, y2 = min(a[2], b[2]), min(a[3], b[3])
    inter = max(0.0, x2 - x1) * max(0.0, y2 - y1)
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


def _tracks(frames, face_app):
    """IoU tracker over SCRFD detections every DETECT_EVERY frames. Returns
    [{"frames": {idx: box}, "embs": [...]}] with boxes interpolated."""
    import numpy as np
    from tasks.face_detect import MIN_DET_SCORE, MIN_FACE_SIDE
    tracks: list[dict] = []
    for fi in range(0, len(frames), DETECT_EVERY):
        dets = []
        for f in face_app.get(frames[fi]):
            if float(f.det_score) < MIN_DET_SCORE:
                continue
            box = [float(v) for v in f.bbox]
            if box[2] - box[0] < MIN_FACE_SIDE or box[3] - box[1] < MIN_FACE_SIDE:
                continue
            dets.append((box, np.asarray(f.normed_embedding, dtype=float)))
        used = set()
        for t in tracks:
            if fi - t["last"] > TRACK_MAX_GAP:
                continue
            best, best_iou = None, TRACK_IOU
            for j, (box, _e) in enumerate(dets):
                if j in used:
                    continue
                v = _iou(t["keys"][t["last"]], box)
                if v > best_iou:
                    best, best_iou = j, v
            if best is not None:
                used.add(best)
                t["keys"][fi] = dets[best][0]
                t["embs"].append(dets[best][1])
                t["last"] = fi
        for j, (box, emb) in enumerate(dets):
            if j not in used:
                tracks.append({"keys": {fi: box}, "embs": [emb], "last": fi})
    out = []
    for t in tracks:
        keys = sorted(t["keys"])
        first, last = keys[0], min(len(frames) - 1, keys[-1] + DETECT_EVERY - 1)
        if (last - first + 1) / FPS < TRACK_MIN_SECONDS:
            continue
        boxes = {}
        for a, b in zip(keys, keys[1:] + [None]):
            ba = t["keys"][a]
            if b is None:
                for k in range(a, last + 1):
                    boxes[k] = ba
                continue
            bb = t["keys"][b]
            for k in range(a, b):
                r = (k - a) / (b - a)
                boxes[k] = [ba[i] + (bb[i] - ba[i]) * r for i in range(4)]
        out.append({"boxes": boxes, "first": first, "last": last, "embs": t["embs"]})
    return out


def score_asset(db, media_id: str, log=print, progress=lambda pct: None):
    """Score lip sync for one asset. Returns (windows, summary, sync, n_clusters)."""
    from sqlalchemy import text
    segments = db.execute(text("""
        SELECT speaker, start_time, end_time FROM transcript_segments
        WHERE media_id = :mid AND speaker IS NOT NULL ORDER BY start_time
    """), {"mid": media_id}).fetchall()
    clusters = db.execute(text("""
        SELECT cluster_id, embedding FROM face_clusters
        WHERE media_id = :mid AND embedding IS NOT NULL
    """), {"mid": media_id}).fetchall()
    row = db.execute(text("SELECT original_path, proxy_path FROM media_assets WHERE id = :mid"),
                     {"mid": media_id}).fetchone()
    video_path = (row[1] or row[0]) if row else None
    audio_path = os.path.join(AUDIO_DIR, f"{media_id}.wav")

    windows = speech_windows(segments)
    summary: dict[str, dict] = {}
    sync: dict[tuple, list] = {}   # (speaker, cluster) -> [windows, seconds, score_sum]

    if windows and clusters:
        if not video_path or not os.path.exists(video_path):
            raise FileNotFoundError(f"Video not readable for active speaker detection: {video_path}")
        if not os.path.exists(audio_path):
            raise FileNotFoundError(f"Audio not found: {audio_path}")
        import numpy as np
        from scipy.io import wavfile
        from tasks.face_detect import _load_face_app
        from tasks import light_asd

        sr, audio = wavfile.read(audio_path, mmap=True)
        if sr != light_asd.SAMPLE_RATE or audio.ndim != 1:
            raise ValueError(f"Unexpected audio format {sr} Hz, shape {audio.shape}")
        cids = [c[0] for c in clusters]
        cmat = np.array([c[1] for c in clusters], dtype=float)
        cmat /= np.linalg.norm(cmat, axis=1, keepdims=True) + 1e-9
        face_app = _load_face_app()
        light_asd.load_model()
        w, h = _video_size(video_path)
        log(f"Scoring lip sync in {len(windows)} speech windows "
                               f"({len({s for s, _, _ in windows})} speakers, {len(cids)} face clusters)")
        last_report = time.monotonic()
        for n, (spk, start, end) in enumerate(windows):
            st = summary.setdefault(spk, {"tested": 0, "face_visible": 0, "synced": 0, "synced_unclustered": 0})
            st["tested"] += 1
            frames = _decode(video_path, start, end - start, w, h)
            if frames is None:
                continue
            results = []
            for tr in _tracks(frames, face_app):
                crops = []
                for k in range(tr["first"], tr["last"] + 1):
                    b = tr["boxes"][k]
                    c = light_asd.face_crop_112(frames[k], (b[0] + b[2]) / 2, (b[1] + b[3]) / 2,
                                                max(b[2] - b[0], b[3] - b[1]) / 2)
                    if c is None:
                        break
                    crops.append(c)
                if len(crops) < TRACK_MIN_SECONDS * FPS:
                    continue
                a0 = int((start + tr["first"] / FPS) * sr)
                a1 = int((start + (tr["first"] + len(crops)) / FPS) * sr)
                feat = light_asd.mfcc(np.asarray(audio[a0:a1]))
                scores = light_asd.score_track(feat, np.stack(crops))
                emb = np.mean(tr["embs"], axis=0)
                emb /= np.linalg.norm(emb) + 1e-9
                sims = cmat @ emb
                j = int(np.argmax(sims))
                results.append((cids[j] if sims[j] >= CLUSTER_MATCH_SIM else None, scores.tolist()))
            if results:
                st["face_visible"] += 1
            win = window_winner(results)
            if win:
                cid, secs, mean = win
                if cid is None:
                    st["synced_unclustered"] += 1
                else:
                    st["synced"] += 1
                    agg = sync.setdefault((spk, cid), [0, 0.0, 0.0])
                    agg[0] += 1
                    agg[1] += secs
                    agg[2] += mean
            if time.monotonic() - last_report > 15:
                progress(round(100.0 * (n + 1) / len(windows), 1))
                last_report = time.monotonic()
    else:
        for spk, _s, _e in windows:
            summary.setdefault(spk, {"tested": 0, "face_visible": 0, "synced": 0, "synced_unclustered": 0})

    return windows, summary, sync, len(clusters)


@celery_app.task(bind=True, name="tasks.active_speaker.detect_active_speakers", queue="gpu")
def detect_active_speakers(self, media_id: str, job_id: str, then_identify: bool = True):
    """then_identify=False (manual backfill) records lip-sync only; re-identify is run separately."""
    db = get_session()
    try:
        from sqlalchemy import text
        update_job(db, job_id, status="running", started_at=datetime.utcnow(), celery_task_id=self.request.id)

        waiting = db.execute(text("""
            SELECT job_type FROM processing_jobs
            WHERE media_id = :mid AND job_type IN ('diarize', 'face_detect')
              AND status IN ('pending', 'queued', 'running')
        """), {"mid": media_id}).fetchall()
        if waiting:
            names = ", ".join(sorted({r[0] for r in waiting}))
            append_log(db, job_id, f"Waiting for {names} — it will queue active speaker detection when done")
            update_job(db, job_id, status="success", finished_at=datetime.utcnow(), progress=100.0)
            return

        windows, summary, sync, n_clusters = score_asset(db, media_id, lambda m: append_log(db, job_id, m),
                                                         lambda pct: update_job(db, job_id, progress=pct))

        db.execute(text("DELETE FROM speaker_face_sync WHERE media_id = :mid"), {"mid": media_id})
        db.execute(text("DELETE FROM active_speaker_runs WHERE media_id = :mid"), {"mid": media_id})
        now = datetime.utcnow()
        for (spk, cid), (wins, secs, score_sum) in sync.items():
            db.execute(text("""
                INSERT INTO speaker_face_sync (id, media_id, speaker_label, face_cluster_id,
                                               synced_windows, synced_seconds, mean_score, created_at)
                VALUES (:id, :mid, :spk, :cid, :w, :s, :m, :now)
            """), {"id": str(uuid.uuid4()), "mid": media_id, "spk": spk, "cid": cid,
                   "w": int(wins), "s": float(secs), "m": float(score_sum / wins), "now": now})
        from tasks import light_asd as _la
        db.execute(text("""
            INSERT INTO active_speaker_runs (media_id, model, windows_tested, summary, created_at)
            VALUES (:mid, :model, :n, CAST(:summary AS jsonb), :now)
        """), {"mid": media_id, "model": _la.MODEL_NAME, "n": len(windows) if n_clusters else 0,
               "summary": json.dumps(summary), "now": now})
        db.commit()
        synced = sum(v["synced"] for v in summary.values())
        append_log(db, job_id, f"Lip sync found in {synced} of {sum(v['tested'] for v in summary.values())} "
                               f"windows; {len(sync)} speaker/face pairs recorded")
        update_job(db, job_id, status="success", finished_at=datetime.utcnow(), progress=100.0)
        if not then_identify:
            return

        ident_job_id = create_job(db, media_id, "identify")
        from tasks.identify import identify_people
        identify_people.delay(media_id, ident_job_id)
    except Exception as e:
        db.rollback()
        update_job(db, job_id, status="error", error_message=str(e)[:2000], finished_at=datetime.utcnow())
        raise
    finally:
        db.close()


def queue_active_speaker(db, media_id: str, parent_queue: str | None = None) -> None:
    """Called by diarize and face_detect when they finish.

    Lip-sync detection stays on the queue its parent stage ran on, so bulk
    ingestion (gpu-ingest, admitted only off-hours on the GPU server) never
    reaches the editors' interactive "gpu" queue through this follow-up."""
    jid = create_job(db, media_id, "active_speaker")
    if parent_queue and parent_queue != "gpu":
        detect_active_speakers.apply_async((media_id, jid), queue=parent_queue)
    else:
        detect_active_speakers.delay(media_id, jid)


def parent_queue_of(task) -> str | None:
    """Routing key the running Celery task was delivered on."""
    return ((getattr(task.request, "delivery_info", None) or {}).get("routing_key")) or None
