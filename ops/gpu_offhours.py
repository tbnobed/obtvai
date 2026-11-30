"""Reboot-safe Pacific off-hours queue admission for the production GPU-server workers.

Business hours (Mon-Fri 05:00-17:00 Pacific): GPU-server workers do editor work only.
All other times: they also ingest. The ingest server is not scheduled (ingests 24/7).
"""
import json
import logging
import os
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from celery import bootsteps
from celery.worker import state
from redis import Redis

LOG = logging.getLogger(__name__)
PACIFIC = ZoneInfo("America/Los_Angeles")
INGEST_QUEUE = "gpu-ingest"
INTERACTIVE_QUEUES = ("gpu-interactive", "gpu")
BUSINESS_START_HOUR = 5
BUSINESS_END_HOUR = 17
# Workers that never serve editor work (the H100 beside the language model) set
# this to 0: waiting editor tasks are for other workers and must not hold them back.
INTERACTIVE_GATE = os.getenv("OFFHOURS_INTERACTIVE_GATE", "1") != "0"
# Operator-set epoch seconds. Until then, business hours do not block bulk
# admission; interactive-waiting and in-flight gates still apply. Expires on
# its own, so a forgotten override cannot outlive its window.
PRIORITY_KEY = "obtv:gpu_offhours:priority_until"
INGEST_TASKS = (
    "tasks.transcribe.transcribe_audio",
    "tasks.diarize.run_diarization",
    "tasks.visual_embed.embed_scenes",
    "tasks.face_detect.detect_faces",
    "tasks.florence_caption.caption_scenes",
)
CPU_TASKS = (
    "tasks.audio.extract_audio",
    "tasks.proxy.create_proxy",
    "tasks.scene_detect.detect_scenes",
    "tasks.sprites.generate_sprite",
    "tasks.qc.run_qc",
    "tasks.qc.run_editorial_qc",
    "tasks.index.build_index",
)


def off_hours(now):
    if now.tzinfo is None:
        raise ValueError("Schedule requires a timezone-aware timestamp")
    local = now.astimezone(PACIFIC)
    return (local.weekday() >= 5 or local.hour >= BUSINESS_END_HOUR
            or local.hour < BUSINESS_START_HOUR)


def priority_active(now, raw):
    if raw is None:
        return False
    try:
        until = float(raw.decode() if isinstance(raw, bytes) else raw)
    except (TypeError, ValueError, AttributeError):
        return False
    return now.timestamp() < until


def admission_reason(now, pending_interactive, busy, priority=False):
    if not off_hours(now) and not priority:
        return False, "business_hours"
    if pending_interactive:
        return False, "interactive_waiting"
    if busy:
        return False, "task_in_progress"
    return True, "priority_override" if priority and not off_hours(now) else "off_hours_idle"


class OffHoursAdmission(bootsteps.StartStopStep):
    """Only adjusts consumption; never revokes, kills, or republishes jobs."""

    requires = ("celery.worker.consumer.tasks:Tasks",)

    def start(self, consumer):
        self.consumer = consumer
        self.client = Redis.from_url(
            consumer.app.conf.broker_url,
            socket_connect_timeout=1,
            socket_timeout=1,
        )
        self.last = None
        # The process always starts with interactive queues only. Reconcile at
        # startup and periodically, rather than relying on a missed cron event.
        self.reconcile()
        self.timer = consumer.timer.call_repeatedly(5, self.reconcile)

    def stop(self, consumer):
        timer = getattr(self, "timer", None)
        if timer:
            timer.cancel()
        client = getattr(self, "client", None)
        if client:
            client.close()

    def reconcile(self):
        consumer = self.consumer
        now = datetime.now(PACIFIC)
        try:
            # Respect the Redis transport's priority buckets and key prefix.
            options = consumer.app.conf.broker_transport_options or {}
            prefix = options.get("global_keyprefix", "")
            priorities = options.get("priority_steps", [0, 3, 6, 9])
            pipe = self.client.pipeline(transaction=False)
            for queue in INTERACTIVE_QUEUES:
                for priority in priorities:
                    key = queue if priority == 0 else f"{queue}\x06\x16{priority}"
                    pipe.llen(prefix + key)
            pending = sum(pipe.execute()) if INTERACTIVE_GATE else 0
            # Includes pre-fetched work, not just the running pool process.
            busy = bool(state.active_requests or state.reserved_requests)
            prefix_key = prefix + PRIORITY_KEY
            priority = priority_active(now, self.client.get(prefix_key))
            enabled, reason = admission_reason(now, pending, busy, priority)
        except Exception as exc:
            # No successful dependency check means no new bulk work.
            enabled, reason = False, "dependency_check_failed"
            LOG.warning("Off-hours ingestion check failed: %s", type(exc).__name__)
        try:
            consuming = consumer.task_consumer.consuming_from(INGEST_QUEUE)
            if enabled and not consuming:
                consumer.add_task_queue(INGEST_QUEUE)
            elif not enabled and consuming:
                consumer.cancel_task_queue(INGEST_QUEUE)
            status = {
                "checked_at": now.isoformat(),
                "timezone": str(PACIFIC),
                "ingestion_enabled": enabled,
                "reason": reason,
                "worker": consumer.hostname,
            }
            Path("/tmp/obtv-offhours.json").write_text(json.dumps(status))
            current = (enabled, reason)
            if current != self.last:
                LOG.info("Off-hours ingestion admission: %s (%s)", enabled, reason)
                self.last = current
        except Exception:
            # Raising out of a timer can leave an unintended consumer alive.
            # Close the broker connection so the worker reconnects with its
            # safe, interactive-only startup queues instead.
            LOG.exception("Off-hours queue reconciliation failed; closing connection")
            consumer.connection.close()
            raise


def configure(app):
    annotations = dict(app.conf.task_annotations or {})
    annotations.update({name: {"queue": "gpu-ingest"} for name in INGEST_TASKS})
    annotations.update({name: {"queue": "cpu-ingest"} for name in CPU_TASKS})
    app.conf.task_annotations = annotations
    app.conf.worker_prefetch_multiplier = 1
    app.conf.task_acks_late = True
    app.conf.broker_transport_options = {
        **(app.conf.broker_transport_options or {}),
        "queue_order_strategy": "priority",
    }
    app.steps["consumer"].add(OffHoursAdmission)
