import unittest

from tasks.speaker_links import links_from_sync, speech_windows, window_winner


class SpeechWindowsTest(unittest.TestCase):
    def test_splits_long_turns_and_skips_short_ones(self):
        wins = speech_windows([("A", 0.0, 7.0), ("B", 10.0, 10.5)])
        self.assertEqual([(w[1], w[2]) for w in wins], [(0.0, 3.0), (3.0, 6.0), (6.0, 7.0)])

    def test_budget_is_spread_across_the_timeline(self):
        wins = speech_windows([("A", 0.0, 3000.0)], per_speaker=10)
        self.assertEqual(len(wins), 10)
        self.assertLess(wins[0][1], 300)
        self.assertGreater(wins[-1][1], 2600)

    def test_asset_cap(self):
        segs = [(f"S{i}", 0.0, 600.0) for i in range(20)]
        self.assertLessEqual(len(speech_windows(segs, cap=200)), 200)


class WindowWinnerTest(unittest.TestCase):
    def test_nobody_speaking_means_off_camera(self):
        self.assertIsNone(window_winner([("c1", [-2.0] * 50), ("c2", [-0.5] * 50)]))

    def test_speaking_face_wins(self):
        cid, secs, _ = window_winner([("c1", [-2.0] * 50), ("c2", [1.5] * 40 + [-1.0] * 10)])
        self.assertEqual(cid, "c2")
        self.assertAlmostEqual(secs, 1.6)

    def test_brief_mouth_movement_is_not_enough(self):
        # Mean above zero from a few spikes, but most frames silent.
        self.assertIsNone(window_winner([("c1", [9.0] * 10 + [-0.5] * 40)]))


class LinksFromSyncTest(unittest.TestCase):
    def test_requires_agreement(self):
        self.assertEqual(links_from_sync([("A", "c1", 1, 2.5)]), {})
        self.assertEqual(links_from_sync([("A", "c1", 2, 5.0)]), {"A": "c1"})

    def test_requires_dominant_face(self):
        rows = [("A", "c1", 3, 6.0), ("A", "c2", 3, 6.0)]
        self.assertEqual(links_from_sync(rows), {})

    def test_cluster_goes_to_one_speaker(self):
        rows = [("A", "c1", 5, 12.0), ("B", "c1", 3, 6.0)]
        self.assertEqual(links_from_sync(rows), {"A": "c1"})

    def test_narrator_over_b_roll_gets_no_face(self):
        # Narrator never lip-synced: no rows at all.
        self.assertEqual(links_from_sync([]), {})


if __name__ == "__main__":
    unittest.main()
