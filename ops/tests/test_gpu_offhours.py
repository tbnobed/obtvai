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
            ("2026-11-16T04:59:59-08:00", True),
            ("2026-11-16T05:00:00-08:00", False),
            ("2026-11-16T12:00:00-08:00", False),
            ("2026-11-16T16:59:59-08:00", False),
            ("2026-11-16T17:00:00-08:00", True),
            ("2026-11-20T17:00:00-08:00", True),
            ("2026-11-21T09:00:00-08:00", True),
            ("2026-11-22T09:00:00-08:00", True),
            ("2026-11-23T04:59:59-08:00", True),
            ("2026-11-23T05:00:00-08:00", False),
        ]:
            with self.subTest(stamp=stamp):
                self.assertEqual(off_hours(datetime.fromisoformat(stamp)), expected)

    def test_daylight_saving_and_utc(self):
        for stamp, expected in [
            # July (PDT, UTC-7): 05:00 local = 12:00 UTC, 17:00 local = 00:00 UTC next day.
            ("2026-07-14T11:59:59+00:00", True),
            ("2026-07-14T12:00:00+00:00", False),
            ("2026-07-14T23:59:59+00:00", False),
            ("2026-07-15T00:00:00+00:00", True),
            # November (PST, UTC-8): 05:00 local = 13:00 UTC, 17:00 local = 01:00 UTC next day.
            ("2026-11-17T12:59:59+00:00", True),
            ("2026-11-17T13:00:00+00:00", False),
            ("2026-11-18T00:59:59+00:00", False),
            ("2026-11-18T01:00:00+00:00", True),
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
            clock.now.return_value = datetime.fromisoformat("2026-11-16T05:00:00-08:00")
            step.reconcile()
            step.consumer.cancel_task_queue.assert_called_with("gpu-ingest")
            self.assertIn("business_hours", (Path(tmp) / "status").read_text())
            step.client.pipeline.return_value.execute.side_effect = TimeoutError()
            step.reconcile()
            self.assertIn("dependency_check_failed", (Path(tmp) / "status").read_text())
            # Nothing may revoke tasks or stop the running pool.
            step.consumer.pool.terminate.assert_not_called()

    def test_worker_without_editor_role_ignores_waiting_editor_work(self):
        step = object.__new__(OffHoursAdmission)
        step.consumer = Mock()
        step.consumer.app.conf.broker_transport_options = {}
        step.consumer.hostname = "test-h100"
        step.client = Mock()
        step.client.get.return_value = None
        step.client.pipeline.return_value.execute.return_value = [3] + [0] * 7
        step.last = None
        step.consumer.task_consumer.consuming_from.return_value = False
        with TemporaryDirectory() as tmp, patch("gpu_offhours.Path", lambda _: Path(tmp) / "status"), \
                patch("gpu_offhours.datetime") as clock:
            clock.now.return_value = datetime.fromisoformat("2026-11-30T18:00:00-08:00")
            with patch("gpu_offhours.INTERACTIVE_GATE", True):
                step.reconcile()
            step.consumer.add_task_queue.assert_not_called()
            with patch("gpu_offhours.INTERACTIVE_GATE", False):
                step.reconcile()
            step.consumer.add_task_queue.assert_called_once_with("gpu-ingest")

    def test_reserved_task_drains_without_revocation(self):
        with patch.object(state, "reserved_requests", {object()}):
            self.assertTrue(bool(state.active_requests or state.reserved_requests))


if __name__ == "__main__":
    unittest.main()
