"""People control rules: machine-label names, evidence scoring, runaway
holds and anchor preference in matching."""
import os
import sys
import unittest

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from tasks.identity_rules import (  # noqa: E402
    LOW_EVIDENCE_SCORE, is_low_evidence, is_machine_label, normalize_name, quality_score, should_hold,
)
from tasks.identify import (  # noqa: E402
    FACE_SIM_THRESHOLD, _SimIndex, _best_face, _score_candidates,
)


def _unit(v):
    v = np.asarray(v, dtype=float)
    return (v / np.linalg.norm(v)).tolist()


class MachineLabelTest(unittest.TestCase):
    def test_rejects_placeholders(self):
        for name in ("SPEAKER_00", "speaker 3", "Speaker A", "SPK_2", "Unknown", "unknown speaker",
                     "Person 12", "Person", "VO", "VO2", "Narrator", "Host", "N/A", "null", "  ", "",
                     "42", "Unidentified Man"):
            self.assertTrue(is_machine_label(name), name)

    def test_accepts_real_names(self):
        for name in ("Joyce Meyer", "Dr. Robert Jeffress", "Erick Stakelbeck", "Tony", "Speakerman Jones"):
            self.assertFalse(is_machine_label(name), name)

    def test_normalize_name(self):
        self.assertEqual(normalize_name("Dr. Robert  Jeffress"), "dr robert jeffress")
        self.assertEqual(normalize_name("JOYCE MEYER"), normalize_name("joyce meyer"))


class EvidenceTest(unittest.TestCase):
    def test_face_only_junk_is_low_evidence(self):
        # Person 15291: 0 s speaking, 146 s on screen, ordinary face print.
        self.assertTrue(is_low_evidence(quality_score(0, 146.4, 0.154)))

    def test_generic_hub_face_scores_zero(self):
        # Person 337: hours of attached clips, but an "average face" print.
        self.assertEqual(quality_score(0, 40000, 0.53), 0.0)

    def test_real_speaker_is_kept(self):
        self.assertFalse(is_low_evidence(quality_score(600, 300, 0.05)))
        self.assertGreaterEqual(quality_score(LOW_EVIDENCE_SCORE, 0, None), LOW_EVIDENCE_SCORE)

    def test_unknown_score_is_not_hidden(self):
        self.assertFalse(is_low_evidence(None))


class HoldTest(unittest.TestCase):
    def test_runaway_face_only_growth_is_held(self):
        self.assertTrue(should_hold(25, 900, 950))

    def test_speaking_person_not_held(self):
        self.assertFalse(should_hold(25, 30, 200))

    def test_slow_growth_not_held(self):
        self.assertFalse(should_hold(3, 900, 950))


class AnchorPreferenceTest(unittest.TestCase):
    def test_best_face_prefers_anchor_within_margin(self):
        q = _unit([1.0, 0.0, 0.0])
        near = _unit([1.0, 0.30, 0.0])     # sim ≈ 0.958 (non-anchor, best)
        anchor = _unit([1.0, 0.36, 0.0])   # sim ≈ 0.941 (anchor, within margin)
        idx = _SimIndex([near, anchor])
        self.assertEqual(_best_face(idx, q)[0], 0)
        self.assertEqual(_best_face(idx, q, np.array([False, True]))[0], 1)

    def test_best_face_anchor_outside_margin_loses(self):
        q = _unit([1.0, 0.0, 0.0])
        near = _unit([1.0, 0.0, 0.0])      # sim 1.0
        anchor = _unit([1.0, 1.0, 0.0])    # sim ≈ 0.707
        idx = _SimIndex([near, anchor])
        self.assertEqual(_best_face(idx, q, np.array([False, True]))[0], 0)

    def test_score_candidates_ranks_anchor_higher(self):
        f = _unit([1.0, 0.0, 0.0])
        people = [
            ["a", "Person 1", None, None, _unit([1.0, 0.30, 0.0]), None, "active", False],
            ["b", "Joyce Meyer", "manual", None, _unit([1.0, 0.36, 0.0]), None, "active", True],
        ]
        cands = _score_candidates(None, "j", {"S0": (None, f, None)}, people,
                                  _SimIndex([None, None]), _SimIndex([p[4] for p in people]))
        best = max(cands, key=lambda c: c[0])
        self.assertEqual(people[best[3]][0], "b")
        self.assertTrue(all(c[1] >= FACE_SIM_THRESHOLD for c in cands))


if __name__ == "__main__":
    unittest.main()
