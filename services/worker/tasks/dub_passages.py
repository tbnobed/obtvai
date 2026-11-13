"""Durable, revisioned human review and same-voice passage previews."""
import hashlib
import json
import os
import tempfile
from datetime import datetime

from sqlalchemy import text
from app import celery_app
from db import get_session
from config import DUBS_DIR


class PassageBlocked(Exception):
    pass


def key_for(start, end, wording, speaker, engine, voice):
    return hashlib.sha256(json.dumps(
        [float(start), float(end), wording, speaker, engine, voice],
        ensure_ascii=False).encode()).hexdigest()[:32]


def preview_path(job_id, key, revision):
    if len(key) != 32 or any(c not in "0123456789abcdef" for c in key):
        raise ValueError("Invalid passage key")
    return os.path.join(DUBS_DIR, "reviews", hashlib.sha256(job_id.encode()).hexdigest()[:32],
                        key, f"{int(revision)}.wav")


def delivery_key(job_id, key, revision):
    return f"dub:preview:{hashlib.sha256(job_id.encode()).hexdigest()[:32]}:{key}:{int(revision)}"


def read_params(db, job_id, lock=False):
    return db.execute(text("SELECT params FROM processing_jobs WHERE id=:id" +
                           (" FOR UPDATE" if lock else "")), {"id": job_id}).scalar() or {}


def write_params(db, job_id, params):
    db.execute(text("UPDATE processing_jobs SET params=CAST(:p AS jsonb) WHERE id=:id"),
               {"id": job_id, "p": json.dumps(params)})
    db.commit()


def block(db, job_id, record):
    params = dict(read_params(db, job_id, lock=True))
    reviews = dict(params.get("dub_reviews") or {})
    old = reviews.get(record["key"])
    if old:
        record.update(text=old["text"], start=old["start"], end=old["end"],
                      revision=old["revision"] + 1)
    record.update(state="blocked", preview_revision=None, preview_token=None,
                  preview_duration=None)
    reviews[record["key"]] = record
    params["dub_reviews"] = reviews
    write_params(db, job_id, params)
    raise PassageBlocked(f"Passage at {record['source_start']:.2f}s needs editor review: {record['error']}")


@celery_app.task(bind=True, name="tasks.dub_passages.preview", queue="gpu")
def preview(self, media_id, job_id, key, revision, token):
    db = get_session()
    path = preview_path(job_id, key, revision)
    try:
        params = dict(read_params(db, job_id, lock=True))
        record = dict((params.get("dub_reviews") or {}).get(key) or {})
        if (db.execute(text("SELECT status FROM processing_jobs WHERE id=:id"), {"id": job_id}).scalar() != "needs_review"
                or record.get("revision") != revision or record.get("preview_token") != token
                or record.get("state") != "preview_pending"):
            db.rollback()
            return {"skipped": "stale or duplicate preview"}
        record["state"] = "preview_running"
        params["dub_reviews"] = {**params["dub_reviews"], key: record}
        write_params(db, job_id, params)
        from tasks import dub
        from tasks.voice import _load_xtts
        engine = record["engine"]
        with tempfile.TemporaryDirectory() as workdir:
            voice = record.get("voice")
            if voice:
                for filename, mtime in voice["files"]:
                    if os.path.getmtime(filename) != mtime:
                        raise RuntimeError("Voice reference changed; restart dubbing to revalidate the voice")
            if engine == "stock":
                audio, rate = dub._synthesize_stock(
                    _load_xtts(), record["text"], dub._resolve_dub_route(params["target_language"])["xtts"],
                    dub.STOCK_VOICES[record["gender"]], workdir)
            elif engine == "xtts-clone":
                audio, rate = dub._synthesize_xtts(
                    _load_xtts(), record["text"], dub._resolve_dub_route(params["target_language"])["xtts"],
                    voice["paths"], workdir, preset=voice["preset"],
                    settings={**(voice["settings"] or {}), "speed": 1.0})
            elif engine == "mms":
                route = dub._resolve_dub_route(params["target_language"])
                tokenizer, model, rate = dub._load_tts(route["mms"])
                audio = dub._synthesize(tokenizer, model, record["text"])
            else:
                language = dub._to_chatterbox_lang(params["target_language"])
                model = dub._load_chatterbox(language)
                if model.obtv_model_id != engine:
                    raise RuntimeError("Voice engine changed; restart dubbing before reviewing")
                audio, rate = dub._synthesize_chatterbox(
                    model, record["text"], language, voice["paths"][0], workdir,
                    {**(voice["settings"] or {}), "speed": 1.0})
            audio = dub._resample(audio, rate, record["sample_rate"], workdir)
            audio = dub._trim_dub_silence(audio, record["sample_rate"])
            audio, _, _ = dub._fit_dub_clip(
                audio, record["sample_rate"], record["start"], record["end"], record["end"],
                int(record["start"] * record["sample_rate"]), workdir)
            duration = audio.size / record["sample_rate"]
            os.makedirs(os.path.dirname(path), exist_ok=True)
            dub._write_wav(path + "." + token + ".tmp", audio, record["sample_rate"])
            # Revision+token prevents an obsolete preview overwriting a newer one.
            params = dict(read_params(db, job_id, lock=True))
            latest = dict((params.get("dub_reviews") or {}).get(key) or {})
            if (db.execute(text("SELECT status FROM processing_jobs WHERE id=:id"), {"id": job_id}).scalar() != "needs_review"
                    or latest.get("revision") != revision or latest.get("preview_token") != token):
                db.rollback()
                os.unlink(path + "." + token + ".tmp")
                return {"skipped": "draft changed during synthesis"}
            os.replace(path + "." + token + ".tmp", path)
            # The Dell need not mount the GPU's writable working directory.
            # Keep durable audio on the worker and a bounded, temporary delivery
            # copy in the existing private Redis, not in the job JSON/database.
            with open(path, "rb") as saved:
                payload = saved.read(2 * 1024 * 1024 + 1)
            if len(payload) > 2 * 1024 * 1024:
                raise RuntimeError("Preview exceeds the 2 MiB delivery limit; split this passage")
            celery_app.backend.client.set(delivery_key(job_id, key, revision), payload, ex=86400)
            latest.update(state="preview_ready", preview_revision=revision,
                          preview_duration=duration, preview_sha256=hashlib.sha256(payload).hexdigest(), error=None)
            params["dub_reviews"] = {**params["dub_reviews"], key: latest}
            write_params(db, job_id, params)
    except Exception as error:
        db.rollback()
        params = dict(read_params(db, job_id, lock=True))
        latest = dict((params.get("dub_reviews") or {}).get(key) or {})
        if latest.get("revision") == revision and latest.get("preview_token") == token:
            latest.update(state="preview_error", error=str(error), preview_revision=None)
            params["dub_reviews"] = {**params["dub_reviews"], key: latest}
            write_params(db, job_id, params)
        else:
            db.rollback()
        raise
    finally:
        db.close()
