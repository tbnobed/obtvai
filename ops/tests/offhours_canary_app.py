"""Isolated broker integration fixture. Never used by production workers."""
import time
from datetime import datetime
from pathlib import Path

from celery import Celery
import gpu_offhours


class TestClock:
    @staticmethod
    def now(tz):
        return datetime.fromisoformat(Path("/tmp/schedule-time").read_text()).astimezone(tz)


gpu_offhours.datetime = TestClock
gpu_offhours.INGEST_QUEUE = "test-ingest"
gpu_offhours.INTERACTIVE_QUEUES = ("test-interactive",)
celery_app = Celery(
    "offhours_canary",
    broker="redis://offhours-test-redis:6379/0",
    backend="redis://offhours-test-redis:6379/0",
)
gpu_offhours.configure(celery_app)


@celery_app.task
def probe(seconds=0):
    time.sleep(seconds)
    return "finished"
