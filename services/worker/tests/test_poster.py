"""Library poster frames must skip the bars/slate/black lead-in."""
import os
import sys
import unittest

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from tasks.poster import candidate_times, frame_problem  # noqa: E402


def _bars():
    colors = [(192, 192, 192), (192, 192, 0), (0, 192, 192), (0, 192, 0),
              (192, 0, 192), (192, 0, 0), (0, 0, 192)]
    img = np.zeros((54, 96, 3), dtype=np.uint8)
    w = 96 // len(colors) + 1
    for i, c in enumerate(colors):
        img[:36, i * w:(i + 1) * w] = c
    img[36:] = (30, 30, 30)
    img[45:, 40:60] = (235, 235, 235)
    return img


class PosterTest(unittest.TestCase):
    def test_first_seek_skips_lead_in(self):
        self.assertAlmostEqual(candidate_times(1710)[0], 171.0)   # 28-min show: 10%
        self.assertAlmostEqual(candidate_times(300)[0], 90.0)     # 5-min: past 90 s lead-in
        self.assertAlmostEqual(candidate_times(60)[0], 18.0)      # short clip: 30%
        self.assertTrue(all(t < 60 for t in candidate_times(60)))
        self.assertEqual(candidate_times(None), [3.0, 15.0, 45.0])

    def test_times_are_unique_and_inside_clip(self):
        for d in (2.0, 8.0, 14.0, 3600.0):
            ts = candidate_times(d)
            self.assertEqual(len(ts), len(set(ts)))
            self.assertTrue(all(0 <= t <= max(d - 1, 0) for t in ts), (d, ts))

    def test_rejects_bars_black_and_flat(self):
        self.assertEqual(frame_problem(_bars()), "color bars")
        self.assertEqual(frame_problem(np.full((54, 96, 3), 4, dtype=np.uint8)), "black")
        self.assertEqual(frame_problem(np.full((54, 96, 3), 120, dtype=np.uint8)), "flat")

    def test_accepts_natural_image(self):
        rng = np.random.default_rng(1)
        y, x = np.mgrid[0:54, 0:96]
        base = (60 + 80 * np.sin(x / 9.0) * np.cos(y / 7.0) + 40 * (y / 54)).clip(0, 255)
        img = np.stack([base, base * 0.8, base * 0.6], -1) + rng.normal(0, 12, (54, 96, 3))
        self.assertIsNone(frame_problem(img.clip(0, 255).astype(np.uint8)))


if __name__ == "__main__":
    unittest.main()
