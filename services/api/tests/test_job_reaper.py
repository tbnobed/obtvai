import json
import unittest
from datetime import datetime, timedelta

from app import job_reaper
from app.job_reaper import PhantomTracker, classify

NOW = datetime(2026, 11, 25, 15, 0)


class ClassifyTests(unittest.TestCase):
    def test_task_missing_from_workers_is_lost(self):
        self.assertEqual(classify("t", NOW - timedelta(hours=1), None, set(), None, None, NOW),
                         job_reaper.LOST_MESSAGE)

    def test_visible_task_with_terminal_backend_state_is_a_ghost(self):
        for state in ("FAILURE", "SUCCESS", "REVOKED"):
            msg = classify("t", NOW - timedelta(minutes=30), None, {"t"}, state, None, NOW)
            self.assertIn(state.lower(), msg)

    def test_visible_started_task_without_restart_is_left_alone(self):
        self.assertIsNone(classify("t", NOW - timedelta(days=2), None, {"t"}, "STARTED", None, NOW))

    def test_task_stranded_by_old_restart_is_a_ghost(self):
        restart = NOW - timedelta(hours=7)
        msg = classify("t", restart - timedelta(hours=8), restart - timedelta(hours=8),
                       {"t"}, "STARTED", restart, NOW)
        self.assertEqual(msg, job_reaper.STRANDED_MESSAGE)

    def test_recent_restart_waits_for_silent_long_stages(self):
        restart = NOW - timedelta(hours=2)
        self.assertIsNone(classify("t", restart - timedelta(hours=1), None, {"t"}, "STARTED", restart, NOW))

    def test_task_that_wrote_after_restart_is_alive(self):
        restart = NOW - timedelta(hours=7)
        self.assertIsNone(classify("t", restart - timedelta(hours=1), restart + timedelta(minutes=5),
                                   {"t"}, "STARTED", restart, NOW))

    def test_task_started_after_restart_is_alive(self):
        restart = NOW - timedelta(hours=9)
        self.assertIsNone(classify("t", restart + timedelta(hours=1), None, {"t"}, "STARTED", restart, NOW))


class TrackerTests(unittest.TestCase):
    def test_requires_two_consecutive_verdicts(self):
        tracker = PhantomTracker()
        key = ("job", "task")
        self.assertEqual(tracker.observe({key: "x"}), {})
        self.assertEqual(tracker.observe({key: None}), {})
        self.assertEqual(tracker.observe({key: "x"}), {})
        self.assertEqual(tracker.observe({key: "x"}), {key: "x"})

    def test_forgets_jobs_that_finished(self):
        tracker = PhantomTracker()
        tracker.observe({("a", "1"): "x"})
        tracker.observe({})
        self.assertEqual(tracker.observe({("a", "1"): "x"}), {})


class FakeRedis:
    def __init__(self, entries):
        self.hash = dict(entries)
        self.index = set(entries)

    def hscan_iter(self, name):
        return list(self.hash.items())

    def hdel(self, name, tag):
        self.hash.pop(tag, None)

    def zrem(self, name, tag):
        self.index.discard(tag)


class ReleaseTests(unittest.TestCase):
    def test_releases_only_reaped_tasks(self):
        def msg(tid):
            return json.dumps([{"headers": {"id": tid}}, "", "gpu"])
        redis = FakeRedis({b"a": msg("dead"), b"b": msg("alive"), b"c": "not json"})
        self.assertEqual(job_reaper.release_unacked(redis, ["dead"]), 1)
        self.assertEqual(set(redis.hash), {b"b", b"c"})
        self.assertEqual(redis.index, {b"b", b"c"})


if __name__ == "__main__":
    unittest.main()
