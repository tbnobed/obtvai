"""Async helpers for enqueuing Celery tasks via Redis.

Uses the real Celery client so messages are published in the Celery/kombu
wire format the workers expect. Hand-rolled JSON pushed straight to the
Redis list crashes workers with KeyError('properties').
"""
import uuid
from celery import Celery
from fastapi.concurrency import run_in_threadpool
from .config import settings
from .gpu_routing import publication_queue

_celery = Celery("obtv_api", broker=settings.redis_url, backend=settings.redis_url)
_celery.conf.task_serializer = "json"
_celery.conf.broker_connection_retry_on_startup = True


# Redis broker priorities: 0 is consumed first, 9 last. Workers BRPOP every
# queue's priority-0 list before any priority-9 list, so background backfill
# only runs when no normal work is waiting on any queue the worker consumes.
NORMAL_PRIORITY = 0
BACKFILL_PRIORITY = 9


async def _publish(queue: str, task_name: str, kwargs: dict, task_id: str, *, interactive: bool = False,
                   priority: int = NORMAL_PRIORITY):
    queue = publication_queue(queue, task_name, interactive=interactive)
    # send_task is blocking (sync Redis connection), so run it off the event loop.
    await run_in_threadpool(
        _celery.send_task,
        task_name,
        kwargs=kwargs,
        queue=queue,
        task_id=task_id,
        priority=priority,
    )


async def enqueue_ingest(media_id: str) -> str:
    task_id = str(uuid.uuid4())
    await _publish("ingest", "tasks.ingest.run_ingest_pipeline", {"media_id": media_id}, task_id)
    return task_id


async def enqueue_job(job_type: str, media_id: str | None, job_id: str, extra: dict | None = None,
                      *, interactive: bool = False) -> str:
    task_map = {
        "ingest": ("ingest", "tasks.ingest.run_ingest_pipeline"),
        "catalog_ingest": ("ingest", "tasks.catalog_media.ingest"),
        "proxy": ("cpu", "tasks.proxy.create_proxy"),
        "audio_extract": ("cpu", "tasks.audio.extract_audio"),
        "transcribe": ("gpu", "tasks.transcribe.transcribe_audio"),
        "diarize": ("gpu", "tasks.diarize.run_diarization"),
        "scene_detect": ("cpu", "tasks.scene_detect.detect_scenes"),
        "florence_caption": ("gpu", "tasks.florence_caption.caption_scenes"),
        "bagel_caption": ("cpu", "tasks.bagel_caption.caption_scenes"),
        "sprite": ("cpu", "tasks.sprites.generate_sprite"),
        "qc": ("cpu", "tasks.qc.run_qc"),
        "qc_editorial": ("cpu", "tasks.qc.run_editorial_qc"),
        "visual_embed": ("gpu", "tasks.visual_embed.embed_scenes"),
        "face_detect": ("gpu", "tasks.face_detect.detect_faces"),
        "index": ("cpu", "tasks.index.build_index"),
        "analyze": ("gpu", "tasks.analyze.analyze_media"),
        "creative": ("gpu", "tasks.creative.creative_pass"),
        "sentiment": ("gpu", "tasks.sentiment.sentiment_pass"),
        "highlight": ("cpu", "tasks.highlight.build_highlight"),
        "social": ("gpu", "tasks.social.score_social"),
        "translate": ("gpu", "tasks.translate.translate_transcript"),
        "dub": ("gpu", "tasks.dub.generate_dub"),
        "dub_preview": ("gpu", "tasks.dub_passages.preview"),
        "identify": ("gpu", "tasks.identify.identify_people"),
        "active_speaker": ("gpu", "tasks.active_speaker.detect_active_speakers"),
        "insights": ("gpu", "tasks.insights.generate_insights"),
        "media_report": ("gpu", "tasks.media_report.generate_media_report"),
        "trends": ("cpu", "tasks.trends.fetch_trends"),
        "social_sync": ("cpu", "tasks.social_sync.sync_social_channels"),
        "ig_trends": ("cpu", "tasks.ig_trends.monitor_instagram_trends"),
    }
    queue, task_name = task_map.get(job_type, ("cpu", f"tasks.{job_type}.run"))
    if job_type == "catalog_ingest":
        asset_type = (extra or {}).get("asset_type")
        if asset_type not in ("Audio", "Image"):
            raise ValueError("catalog_ingest requires an explicit Audio or Image asset_type")
        queue = "gpu" if asset_type == "Image" else "ingest"
    payload = {"media_id": media_id, "job_id": job_id}
    if extra:
        payload.update({k: v for k, v in extra.items() if job_type != "dub" or k in
                        ("target_language", "use_cloned_voices", "lip_sync")})
    # Ingest publication is at-least-once (durable Curator outboxes). Keeping
    # the task identity stable lets the worker resume its own running job after
    # a broker/ack gap instead of treating the retry as a different producer.
    task_id = job_id if job_type in ("ingest", "catalog_ingest") else str(uuid.uuid4())
    # Lip-sync backfill (then_identify=False, incl. its auto-retries) yields to new ingest.
    backfill = job_type == "active_speaker" and (extra or {}).get("then_identify") is False
    await _publish(queue, task_name, payload, task_id, interactive=interactive,
                   priority=BACKFILL_PRIORITY if backfill else NORMAL_PRIORITY)
    return job_id


async def enqueue_render(render_id: str, gpu: bool = False) -> str:
    if gpu:
        await _publish("gpu", "tasks.render.render_clip_gpu", {"render_id": render_id}, str(uuid.uuid4()), interactive=True)
    else:
        await _publish("cpu", "tasks.render.render_clip", {"render_id": render_id}, str(uuid.uuid4()))
    return render_id


async def enqueue_reel(reel_id: str, select_only: bool = False, skip_curation: bool = False) -> str:
    await _publish(
        "cpu", "tasks.reel.build_reel",
        {"reel_id": reel_id, "select_only": select_only, "skip_curation": skip_curation},
        str(uuid.uuid4()),
    )
    return reel_id


async def enqueue_story(story_id: str) -> str:
    await _publish("gpu", "tasks.story.build_story", {"story_id": story_id}, str(uuid.uuid4()))
    return story_id


async def enqueue_voice_sample(sample_id: str) -> str:
    await _publish("cpu", "tasks.voice.prepare_voice_sample", {"sample_id": sample_id}, str(uuid.uuid4()))
    return sample_id


async def enqueue_voice_speak(generation_id: str) -> str:
    await _publish("gpu", "tasks.voice.generate_speech", {"generation_id": generation_id}, str(uuid.uuid4()))
    return generation_id


async def enqueue_voice_lipsync(generation_id: str) -> str:
    # LatentSync diffusion inference — needs a GPU.
    await _publish("gpu", "tasks.voice.lipsync_video", {"generation_id": generation_id}, str(uuid.uuid4()))
    return generation_id


async def enqueue_graphics(generation_id: str) -> str:
    await _publish("graphics", "tasks.graphics.generate", {"generation_id": generation_id}, str(uuid.uuid4()))
    return generation_id


async def enqueue_publish(render_id: str) -> str:
    await _publish("cpu", "tasks.publish.publish_render", {"render_id": render_id}, str(uuid.uuid4()))
    return render_id
