"""Read-time channel stats over the last 30 days of posts."""

from datetime import datetime, timedelta
from types import SimpleNamespace
import unittest

try:
    from app.routers.socials import _channel_stats
except ModuleNotFoundError:  # The API image installs FastAPI; local smoke tests may not.
    _channel_stats = None

NOW = datetime(2026, 11, 25, 12, 0)


def post(days_ago, views=None, likes=None, comments=None, title="p"):
    return SimpleNamespace(published_at=NOW - timedelta(days=days_ago), views=views, likes=likes,
                           comments=comments, title=title, url=None, thumbnail_url=None)


def snap(followers):
    return SimpleNamespace(followers=followers)


@unittest.skipIf(_channel_stats is None, "FastAPI not installed")
class ChannelStatsTests(unittest.TestCase):
    def test_window_sums_averages_and_engagement(self):
        posts = [post(1, 1000, 50, 10, "a"), post(10, 3000, 100, 20, "b"), post(45, 99999, 1, 1, "old")]
        s = _channel_stats(posts, snap(1200), snap(1100), snap(1000), NOW)
        self.assertEqual(s.posts_30d, 2)
        self.assertEqual(s.views_30d, 4000)
        self.assertEqual(s.avg_views_per_post, 2000.0)
        self.assertEqual(s.engagement_rate, round(180 / 4000, 5))
        self.assertEqual(s.top_post.title, "b")
        self.assertEqual((s.followers_change_7d, s.followers_change_30d), (100, 200))
        self.assertEqual(s.last_post_at, NOW - timedelta(days=1))

    def test_unknown_views_are_not_zero(self):
        s = _channel_stats([post(2, None, 40, 4)], snap(10), None, None, NOW)
        self.assertIsNone(s.views_30d)
        self.assertIsNone(s.avg_views_per_post)
        self.assertIsNone(s.engagement_rate)
        self.assertEqual(s.avg_likes_per_post, 40.0)
        self.assertIsNone(s.followers_change_7d)


if __name__ == "__main__":
    unittest.main()
