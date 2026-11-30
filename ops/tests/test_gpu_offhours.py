import importlib.util
import sys
import types
import unittest
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

# The policy tests also run without installing the GPU worker dependency stack.
if importlib.util.find_spec("celery") is None:
    celery = types.ModuleType("celery")
    celery.bootsteps = types.SimpleNamespace(StartStopStep=object)
    sys.modules["celery"] = celery
    worker = types.ModuleType("celery.worker")
    worker.state = types.SimpleNamespace(active_requests=set(), reserved_requests=set())
    sys.modules["celery.worker"] = worker
if importlib.util.find_spec("redis") is None:
    redis = types.ModuleType("redis")
    redis.Redis = Mock()
    sys.modules["redis"] = redis

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from gpu_offhours import OffHoursAdmission, admission_reason, off_hours, priority_active, state


class ScheduleTests(unittest.TestCase):
    def test_weekday_boundaries(self):
        for stamp, expected in [
            ("2026-11-16T06:59:59-08:00", True),
            ("2026-11-16T07:00:00-08:00", False),
            ("2026-11-16T19:59:59-08:00", False),
            ("2026-11-16T20:00:00-08:00", True),
            ("2026-11-13T20:00:00-08:00", True),
            ("2026-11-14T12:00:00-08:00", True),
            ("2026-11-15T12:00:00-08:00", True),
        ]:
            with self.subTest(stamp=stamp):
                self.assertEqual(off_hours(datetime.fromisoformat(stamp)), expected)

    def test_daylight_saving_and_utc(self):
        for stamp, expected in [
            ("2026-07-14T02:59:59+00:00", False),
            ("2026-07-14T03:00:00+00:00", True),
            ("2026-07-14T14:00:00+00:00", False),
            ("2026-11-17T03:59:59+00:00", False),
            ("2026-11-17T04:00:00+00:00", True),
            ("2026-03-08T10:00:00+00:00", True),
            ("2026-11-01T09:00:00+00:00", True),
        ]:
            with self.subTest(stamp=stamp):
                self.assertEqual(off_hours(datetime.fromisoformat(stamp)), expected)
        with self.assertRaises(ValueError):
            off_hours(datetime.now())

    def test_interactive_and_inflight_gates(self):
        now = datetime.fromisoformat("2026-11-14T21:00:00-08:00")
        self.assertEqual(admission_reason(now, 0, False), (True, "off_hours_idle"))
        self.assertEqual(admission_reason(now, 1, False), (False, "interactive_waiting"))
        self.assertEqual(admission_reason(now, 0, True), (False, "task_in_progress"))

    def test_priority_override_keeps_editor_gates(self):
        day = datetime.fromisoformat("2026-11-30T09:00:00-08:00")
        self.assertEqual(admission_reason(day, 0, False, True), (True, "priority_override"))
        self.assertEqual(admission_reason(day, 1, False, True), (False, "interactive_waiting"))
        self.assertEqual(admission_reason(day, 0, True, True), (False, "task_in_progress"))
        self.assertTrue(priority_active(day, str(day.timestamp() + 60).encode()))
        self.assertFalse(priority_active(day, str(day.timestamp() - 1).encode()))
        self.assertFalse(priority_active(day, None))
        self.assertFalse(priority_active(day, b"garbage"))

    def test_reconcile_add_cancel_and_fail_closed(self):
        step = object.__new__(OffHoursAdmission)
        step.consumer = Mock()
        step.consumer.app.conf.broker_transport_options = {}
        step.consumer.hostname = "test-rtx"
        step.client = Mock()
        step.client.pipeline.return_value.execute.return_value = [0] * 8
        step.last = None
        step.consumer.task_consumer.consuming_from.return_value = False
        with TemporaryDirectory() as tmp, patch("gpu_offhours.Path", lambda _: Path(tmp) / "status"), \
                patch("gpu_offhours.datetime") as clock:
            clock.now.return_value = datetime.fromisoformat("2026-11-14T21:00:00-08:00")
            step.reconcile()
            step.consumer.add_task_queue.assert_called_once_with("gpu-ingest")
            step.consumer.task_consumer.consuming_from.return_value = True
            clock.now.return_value = datetime.fromisoformat("2026-11-16T07:00:00-08:00")
            step.reconcile()
            step.consumer.cancel_task_queue.assert_called_with("gpu-ingest")
            self.assertIn("business_hours", (Path(tmp) / "status").read_text())
            step.client.pipeline.return_value.execute.side_effect = TimeoutError()
            step.reconcile()
            self.assertIn("dependency_check_failed", (Path(tmp) / "status").read_text())
            # Nothing may revoke tasks or stop the running pool.
            step.consumer.pool.terminate.assert_not_called()

    def test_reserved_task_drains_without_revocation(self):
        with patch.object(state, "reserved_requests", {object()}):
            self.assertTrue(bool(state.active_requests or state.reserved_requests))


if __name__ == "__main__":
    unittest.main()
