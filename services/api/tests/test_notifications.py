import unittest
from datetime import datetime, timedelta

from app.notifications import logic
from app.notifications.logic import CheckState, observe

NOW = datetime(2026, 11, 26, 18, 0)  # 10:00 AM Pacific


class ObserveTests(unittest.TestCase):
    def test_alerts_only_after_threshold_and_once(self):
        st = CheckState()
        observe(st, True, "ok", NOW)
        events = [observe(st, False, "refused", NOW + timedelta(minutes=i + 1)) for i in range(6)]
        kinds = [e.kind for e in events if e]
        self.assertEqual(kinds, ["down"])
        self.assertIsNone(events[0])
        self.assertIsNotNone(events[logic.FAIL_THRESHOLD - 1])
        self.assertEqual(st.down_since, NOW)

    def test_brief_blip_never_alerts(self):
        st = CheckState()
        observe(st, True, "ok", NOW)
        for i in range(logic.FAIL_THRESHOLD - 1):
            self.assertIsNone(observe(st, False, "x", NOW))
        self.assertIsNone(observe(st, True, "ok", NOW))
        self.assertEqual(st.status, "up")

    def test_recovery_reports_outage_start(self):
        st = CheckState()
        observe(st, True, "ok", NOW)
        for i in range(logic.FAIL_THRESHOLD):
            observe(st, False, "x", NOW + timedelta(minutes=i + 1))
        t = observe(st, True, "ok", NOW + timedelta(minutes=30))
        self.assertEqual((t.kind, t.down_since), ("up", NOW))
        self.assertEqual(st.status, "up")
        self.assertIsNone(observe(st, True, "ok", NOW + timedelta(minutes=31)))

    def test_down_at_first_sight_still_alerts(self):
        st = CheckState()
        events = [observe(st, False, "x", NOW) for _ in range(logic.FAIL_THRESHOLD)]
        self.assertEqual(events[-1].kind, "down")


class ScheduleTests(unittest.TestCase):
    def test_slot_uses_pacific_hour(self):
        self.assertEqual(logic.report_slot(NOW, 7), "2026-11-26")
        self.assertIsNone(logic.report_slot(NOW, 11))
        # 03:00 UTC on the 27th is still the evening of the 26th in Pacific time.
        self.assertEqual(logic.report_slot(datetime(2026, 11, 27, 3, 0), 7), "2026-11-26")

    def test_dst_follows_local_clock(self):
        summer = datetime(2026, 7, 1, 14, 30)  # 7:30 AM PDT
        self.assertEqual(logic.report_slot(summer, 7), "2026-07-01")
        self.assertIsNone(logic.report_slot(summer, 8))


class EmailListTests(unittest.TestCase):
    def test_cleans_and_dedupes(self):
        self.assertEqual(logic.clean_emails(["A@x.com, b@y.org", " a@x.com ", ""]), ["a@x.com", "b@y.org"])

    def test_rejects_bad_address(self):
        with self.assertRaisesRegex(ValueError, "not-an-email"):
            logic.clean_emails(["not-an-email"])


if __name__ == "__main__":
    unittest.main()
