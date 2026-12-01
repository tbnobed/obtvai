"""Person profile input must span the library, not one episode."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from tasks.identify import confirmed_media_ids, sample_profile_lines  # noqa: E402


def _rows(media_id, seconds, n=3, length=200):
    return [(media_id, "SPEAKER_00", float(i), f"{media_id} line {i} " + "x" * length, seconds)
            for i in range(n)]


class ProfileSamplingTest(unittest.TestCase):
    def test_one_long_interview_cannot_fill_budget(self):
        rows = _rows("guest-episode", 5000, n=3, length=290)
        for i in range(40):
            rows += _rows(f"ep{i:02d}", 100 + i)
        lines = sample_profile_lines(rows, set(), budget=12000)
        episodes = {l.split(" ")[0] for l in lines if l != "---"}
        self.assertGreater(len(episodes), 15)
        guest_chars = sum(len(l) for l in lines if l.startswith("guest-episode"))
        self.assertLessEqual(guest_chars, 600)

    def test_confirmed_first_and_deterministic(self):
        rows = _rows("big", 9000) + _rows("confirmed", 10)
        first = sample_profile_lines(rows, {"confirmed"}, budget=12000)
        self.assertTrue(first[0].startswith("confirmed"))
        self.assertEqual(first, sample_profile_lines(list(reversed(rows)), {"confirmed"}, budget=12000))

    def test_confirmed_ids_ignore_bad_samples(self):
        self.assertEqual(confirmed_media_ids([{"media_id": "a"}, {"kind": "photo"}, "x", None]), {"a"})
        self.assertEqual(confirmed_media_ids(None), set())


if __name__ == "__main__":
    unittest.main()
