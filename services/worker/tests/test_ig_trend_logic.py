"""Instagram trend helpers: handle extraction and snapshot-based momentum."""
import importlib.util
import unittest
from datetime import datetime, timedelta
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "ig_trend_logic_under_test", Path(__file__).resolve().parents[1] / "tasks/ig_trend_logic.py")
logic = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(logic)

NOW = datetime(2026, 11, 24, 12, 0, 0)


def h(hours):
    return NOW - timedelta(hours=hours)


class HandleExtractionTests(unittest.TestCase):
    def test_profile_url_and_title(self):
        self.assertEqual(
            logic.handles_from_search_result(
                "https://www.instagram.com/someworship.band/",
                "Some Worship (@someworship.band) • Instagram photos and videos"),
            {"someworship.band"})

    def test_post_and_reserved_urls_do_not_invent_owners(self):
        for url in ("https://www.instagram.com/p/C123abc/",
                    "https://www.instagram.com/reel/C123abc/",
                    "https://www.instagram.com/explore/tags/jesus/",
                    "https://www.instagram.com/accounts/login/"):
            self.assertEqual(logic.handles_from_search_result(url, "Post"), set(), url)

    def test_non_instagram_titles_are_ignored(self):
        self.assertEqual(
            logic.handles_from_search_result("https://example.com/x", "Fan page (@fake_handle)"), set())

    def test_mentions_exclude_emails_and_invalid_names(self):
        caption = "Thanks @Worship.Team and @pastor_j! mail me: me@example.com @.bad"
        self.assertEqual(logic.caption_mentions(caption), {"worship.team", "pastor_j"})

    def test_clean_caption_strips_tags(self):
        self.assertEqual(logic.clean_caption("Grace wins #faith #jesus with @friend today"),
                         "Grace wins with today")


class MomentumTests(unittest.TestCase):
    def test_single_snapshot_is_measuring_even_with_large_totals(self):
        m = logic.measure_momentum([(h(0), 900_000)], baseline=10.0)
        self.assertEqual(m["state"], "measuring")

    def test_snapshots_too_close_are_measuring(self):
        m = logic.measure_momentum([(h(1), 100), (h(0), 500)], baseline=1.0)
        self.assertEqual(m["state"], "measuring")

    def test_rising_against_account_baseline(self):
        m = logic.measure_momentum([(h(4), 100), (h(2), 200), (h(0), 500)], baseline=20.0)
        self.assertEqual(m["state"], "rising")
        self.assertAlmostEqual(m["velocity"], 150.0)
        self.assertTrue(m["accelerating"])

    def test_large_lifetime_total_with_flat_growth_is_cooling(self):
        m = logic.measure_momentum([(h(4), 50_000), (h(0), 50_004)], baseline=100.0)
        self.assertEqual(m["state"], "cooling")

    def test_no_baseline_needs_acceleration(self):
        steady = logic.measure_momentum([(h(4), 100), (h(2), 200), (h(0), 300)], baseline=None)
        self.assertEqual(steady["state"], "steady")
        rising = logic.measure_momentum([(h(4), 100), (h(2), 120), (h(0), 300)], baseline=None)
        self.assertEqual(rising["state"], "rising")

    def test_stale_window_is_not_used(self):
        m = logic.measure_momentum([(h(48), 10), (h(0), 1000)], baseline=1.0)
        self.assertEqual(m["state"], "measuring")

    def test_baseline_ignores_young_posts(self):
        posts = [(h(2), 10_000), (h(48), 480), (h(96), 960), (h(24), 240)]
        self.assertAlmostEqual(logic.account_baseline(posts, NOW), 10.0)
        self.assertIsNone(logic.account_baseline(posts[:2], NOW))


class MatchingTests(unittest.TestCase):
    def test_best_hit_per_allowed_asset(self):
        hits = [
            {"media_id": "ep1", "score": 0.6}, {"media_id": "ep1", "score": 0.7},
            {"media_id": "raw", "score": 0.9}, {"media_id": "ep2", "score": 0.4},
            {"media_id": "ep3", "score": 0.55},
        ]
        best = logic.best_hits_per_asset(hits, {"ep1", "ep2", "ep3"}, 0.5, 3)
        self.assertEqual([(b["media_id"], b["score"]) for b in best], [("ep1", 0.7), ("ep3", 0.55)])

    def test_broadcast_status(self):
        self.assertEqual(logic.broadcast_status(h(100), None, None, NOW), "aired")
        self.assertEqual(logic.broadcast_status(NOW + timedelta(days=1), None, None, NOW), "scheduled")
        self.assertEqual(logic.broadcast_status(None, None, True, NOW), "not_aired")
        self.assertEqual(logic.broadcast_status(None, None, None, NOW), "unknown")


class GraphUsageTests(unittest.TestCase):
    def test_reads_highest_metric(self):
        h = {"x-app-usage": '{"call_count":42,"total_cputime":10,"total_time":61}'}
        self.assertEqual(logic.graph_usage_percent(h), 61.0)
        h = {"x-business-use-case-usage":
             '{"178":[{"type":"instagram","call_count":90,"total_cputime":3,"total_time":5}]}'}
        self.assertEqual(logic.graph_usage_percent(h), 90.0)
        self.assertIsNone(logic.graph_usage_percent({}))
        self.assertIsNone(logic.graph_usage_percent({"x-app-usage": "not json"}))


class ScreeningVerdictTests(unittest.TestCase):
    def test_name_only_account_is_rejected_despite_high_score(self):
        score, reason = logic.account_verdict({"relevance": 85, "faith_content": False,
                                               "family_friendly": True, "reason": "Comedy creator."})
        self.assertLessEqual(score, logic.REJECTED_SCORE_CAP)
        self.assertIn("beyond the name", reason)

    def test_crude_account_is_rejected(self):
        score, reason = logic.account_verdict({"relevance": 80, "faith_content": True,
                                               "family_friendly": False, "reason": "x"})
        self.assertLessEqual(score, logic.REJECTED_SCORE_CAP)
        self.assertIn("not family-friendly", reason)

    def test_missing_answers_fail_closed(self):
        score, _ = logic.account_verdict({"relevance": 90, "reason": "x"})
        self.assertLessEqual(score, logic.REJECTED_SCORE_CAP)

    def test_clean_faith_account_keeps_score(self):
        self.assertEqual(logic.account_verdict({"relevance": 88, "faith_content": "yes",
                                                "family_friendly": True, "reason": "Clean Christian comedy."})[0], 88.0)

    def test_vulgar_post_scores_zero(self):
        self.assertEqual(logic.post_verdict({"relevance": 90, "vulgar": True})[0], 0.0)
        self.assertEqual(logic.post_verdict({"relevance": 90, "vulgar": False})[0], 90.0)
        self.assertEqual(logic.post_verdict({"relevance": 90})[0], 90.0)


if __name__ == "__main__":
    unittest.main()


class ViewMomentumTests(unittest.TestCase):
    def test_view_scale_floor_ignores_small_view_growth(self):
        now = datetime(2026, 11, 24, 12, 0)
        h = lambda x: now - timedelta(hours=x)
        snaps = [(h(4), 300_000), (h(0), 302_000)]  # 500 views/h
        engagement = logic.measure_momentum(snaps, baseline=100.0)
        views = logic.measure_momentum(snaps, baseline=100.0, min_velocity=logic.MIN_RISING_VIEW_VELOCITY)
        self.assertEqual(engagement["state"], "rising")
        self.assertEqual(views["state"], "steady")
        fast = logic.measure_momentum([(h(4), 300_000), (h(0), 340_000)], baseline=1_000.0,
                                      min_velocity=logic.MIN_RISING_VIEW_VELOCITY)
        self.assertEqual(fast["state"], "rising")
        self.assertEqual(fast["velocity"], 10_000.0)
