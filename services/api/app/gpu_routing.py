"""Separate scheduled bulk analysis from user-requested GPU work."""
import os

INGEST_TASKS = frozenset({
    "tasks.transcribe.transcribe_audio",
    "tasks.diarize.run_diarization",
    "tasks.visual_embed.embed_scenes",
    "tasks.face_detect.detect_faces",
    "tasks.active_speaker.detect_active_speakers",
    "tasks.florence_caption.caption_scenes",
})

INTERACTIVE_TASKS = frozenset({
    "tasks.translate.translate_transcript",
    "tasks.dub.generate_dub",
    "tasks.dub_passages.preview",
    "tasks.voice.generate_speech",
    "tasks.voice.lipsync_video",
    "tasks.render.render_clip_gpu",
})


def publication_queue(default_queue: str, task_name: str, *, interactive: bool = False) -> str:
    if task_name in INGEST_TASKS and not interactive:
        queue = os.environ.get("INGEST_GPU_QUEUE", default_queue).strip()
        if not queue:
            raise ValueError("INGEST_GPU_QUEUE must not be empty")
        return queue
    if task_name not in INTERACTIVE_TASKS and not (interactive and task_name in INGEST_TASKS):
        return default_queue
    queue = os.environ.get("INTERACTIVE_GPU_QUEUE", default_queue).strip()
    if not queue:
        raise ValueError("INTERACTIVE_GPU_QUEUE must not be empty")
    return queue
