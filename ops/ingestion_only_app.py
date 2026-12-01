"""Dedicated ingestion-stage routes. No scheduler or interactive consumers."""
from app import celery_app

INGEST_CPU_TASKS = (
    "tasks.audio.extract_audio",
    "tasks.proxy.create_proxy",
    "tasks.scene_detect.detect_scenes",
    "tasks.sprites.generate_sprite",
    "tasks.qc.run_qc",
    "tasks.qc.run_editorial_qc",
    "tasks.index.build_index",
)
INGEST_GPU_TASKS = (
    "tasks.transcribe.transcribe_audio",
    "tasks.diarize.run_diarization",
    "tasks.visual_embed.embed_scenes",
    "tasks.face_detect.detect_faces",
    "tasks.florence_caption.caption_scenes",
)
celery_app.conf.task_annotations = {
    **{name: {"queue": "cpu-ingest"} for name in INGEST_CPU_TASKS},
    **{name: {"queue": "gpu-ingest"} for name in INGEST_GPU_TASKS},
}
