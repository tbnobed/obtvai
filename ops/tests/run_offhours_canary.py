"""Exercise real consumer admission/drain against an isolated Redis instance."""
import subprocess
import time
from pathlib import Path

from offhours_canary_app import celery_app, probe


def wait_for(description, predicate, timeout=45):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            print("PASS:", description, flush=True)
            return
        time.sleep(0.5)
    raise AssertionError(description)


def clock(stamp):
    Path("/tmp/schedule-time").write_text(stamp)


def queues():
    response = celery_app.control.inspect(timeout=1).active_queues() or {}
    return {q["name"] for qs in response.values() for q in qs}


def running():
    return any((celery_app.control.inspect(timeout=1).active() or {}).values())


clock("2026-11-16T09:00:00-08:00")
with open("/tmp/canary-worker.log", "w") as log:
    worker = subprocess.Popen([
        "celery", "-A", "offhours_canary_app", "worker", "--concurrency=1",
        "--queues=test-interactive", "--hostname=offhours-canary@%h",
        "--loglevel=INFO", "--without-gossip", "--without-mingle",
    ], stdout=log, stderr=log)
    try:
        wait_for("daytime startup is interactive-only",
                 lambda: queues() == {"test-interactive"})
        first = probe.apply_async(args=[14], queue="test-ingest")
        clock("2026-11-13T20:00:00-08:00")
        wait_for("8 PM admits a real queued task", running)
        clock("2026-11-16T07:00:00-08:00")
        wait_for("7 AM removes ingestion consumer without killing task",
                 lambda: queues() == {"test-interactive"} and not first.ready())
        second = probe.apply_async(queue="test-ingest")
        editor = probe.apply_async(queue="test-interactive")
        wait_for("in-flight ingestion finishes successfully", first.successful)
        wait_for("editor task executes during daytime", editor.successful)
        assert not second.ready(), "Daytime must not accept another ingestion task"
        print("PASS: queued ingestion stays available rather than being dropped", flush=True)
        clock("2026-11-15T12:00:00-08:00")
        wait_for("weekend reopens ingestion and processes retained task", second.successful)
    finally:
        worker.terminate()
        try:
            worker.wait(timeout=20)
        except subprocess.TimeoutExpired:
            worker.kill()
            worker.wait()
        if worker.returncode not in (0, -15):
            print(Path("/tmp/canary-worker.log").read_text()[-6000:])
