"""Vectorized identify matching must make the same decisions as the old
per-person Python loop it replaced."""
import os
import random
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import tasks.identify as ident  # noqa: E402
from tasks.identify import (  # noqa: E402
    FACE_SIM_THRESHOLD, FACE_VETO_THRESHOLD, VOICE_SIM_THRESHOLD, VOICE_VETO_THRESHOLD,
    _SimIndex, _best_face, _cosine, _score_candidates,
)


def _old_candidates(logs, speaker_signals, people):
    candidates = []
    for spk, (voice, face, _c) in speaker_signals.items():
        vc, fc = [], []
        for idx, p in enumerate(people):
            if voice and p[3]:
                sim = _cosine(voice, p[3])
                if sim >= VOICE_SIM_THRESHOLD:
                    if face and p[4]:
                        fsim = _cosine(face, p[4])
                        if fsim < FACE_VETO_THRESHOLD:
                            logs.append(f"Vetoed voice match: speaker {spk} vs {p[1]} "
                                        f"(voice sim {sim:.2f}, but face sim {fsim:.2f})")
                            continue
                    vc.append(((sim - VOICE_SIM_THRESHOLD) / (1.0 - VOICE_SIM_THRESHOLD), sim, spk, idx))
                    continue
            if face and p[4]:
                sim = _cosine(face, p[4])
                if sim >= FACE_SIM_THRESHOLD:
                    if voice and p[3]:
                        vsim = _cosine(voice, p[3])
                        if vsim < VOICE_VETO_THRESHOLD:
                            logs.append(f"Vetoed face match: speaker {spk} vs {p[1]} "
                                        f"(face sim {sim:.2f}, but voice sim {vsim:.2f})")
                            continue
                    fc.append(((sim - FACE_SIM_THRESHOLD) / (1.0 - FACE_SIM_THRESHOLD), sim, spk, idx))
        candidates.extend(vc if vc else fc)
    return candidates


def _old_best_face(emb, people):
    best_i, best = None, 0.0
    for i, p in enumerate(people):
        if p[4]:
            s = _cosine(emb, p[4])
            if s >= FACE_SIM_THRESHOLD and s > best:
                best, best_i = s, i
    return best_i, best


def _vec(rng, base, dim, noise):
    return [b + rng.gauss(0, noise) for b in base] if base else [rng.gauss(0, 1) for _ in range(dim)]


class IdentifyMatchingTest(unittest.TestCase):
    def _library(self, rng, n=400):
        voices = [[rng.gauss(0, 1) for _ in range(16)] for _ in range(40)]
        faces = [[rng.gauss(0, 1) for _ in range(32)] for _ in range(40)]
        people = []
        for i in range(n):
            k = rng.randrange(40)
            v = _vec(rng, voices[k], 16, 0.4) if rng.random() < 0.7 else rng.choice([None, []])
            f = _vec(rng, faces[k], 32, 0.4) if rng.random() < 0.8 else None
            if rng.random() < 0.02:
                f = [0.0] * 32  # zero vector: _cosine returns -1
            people.append([f"p{i}", f"Person {i}", None, v, f, None])
        return people, voices, faces

    def test_candidates_match_reference(self):
        for seed in range(25):
            rng = random.Random(seed)
            people, voices, faces = self._library(rng)
            signals = {}
            for s in range(6):
                k = rng.randrange(40)
                v = _vec(rng, voices[k], 16, 0.3) if rng.random() < 0.85 else None
                # Sometimes attach someone else's face to trigger vetoes.
                fk = k if rng.random() < 0.7 else rng.randrange(40)
                f = _vec(rng, faces[fk], 32, 0.3) if rng.random() < 0.7 else None
                signals[f"SPEAKER_{s:02d}"] = (v, f, None)
            old_logs, new_logs = [], []
            expected = _old_candidates(old_logs, signals, people)
            with mock.patch.object(ident, "append_log", lambda db, jid, msg: new_logs.append(msg)):
                got = _score_candidates(None, "j", signals, people,
                                        _SimIndex([p[3] for p in people]),
                                        _SimIndex([p[4] for p in people]))
            self.assertEqual([(c[2], c[3]) for c in got], [(c[2], c[3]) for c in expected], seed)
            for g, e in zip(got, expected):
                self.assertAlmostEqual(g[0], e[0], places=9)
                self.assertAlmostEqual(g[1], e[1], places=9)
            self.assertEqual(new_logs, old_logs, seed)

    def test_best_face_with_updates_matches_reference(self):
        rng = random.Random(7)
        people, _voices, faces = self._library(rng, 300)
        index = _SimIndex([p[4] for p in people])
        for step in range(60):
            emb = _vec(rng, faces[rng.randrange(40)], 32, 0.3)
            self.assertEqual(_best_face(index, emb)[0], _old_best_face(emb, people)[0], step)
            got, exp = _best_face(index, emb), _old_best_face(emb, people)
            self.assertAlmostEqual(got[1], exp[1], places=9)
            # Mutate like the task does: append new people and update prints.
            if step % 3 == 0:
                people.append([f"n{step}", "new", None, None, emb, None])
                index.set(len(people) - 1, emb)
            else:
                i = rng.randrange(len(people))
                people[i][4] = _vec(rng, faces[rng.randrange(40)], 32, 0.3) if step % 2 else None
                index.set(i, people[i][4])

    def test_duplicate_best_score_keeps_first_person(self):
        f = [1.0, 0.0, 0.0]
        people = [["a", "A", None, None, [0.0, 1.0, 0.0], None],
                  ["b", "B", None, None, list(f), None],
                  ["c", "C", None, None, list(f), None]]
        self.assertEqual(_best_face(_SimIndex([p[4] for p in people]), f)[0], 1)

    def test_dimension_mismatch_still_raises(self):
        index = _SimIndex([[1.0, 0.0], [0.0, 1.0]])
        with self.assertRaises(ValueError):
            index.sims([1.0, 0.0, 0.0])

    def test_empty_library(self):
        index = _SimIndex([])
        self.assertEqual(_best_face(index, [1.0, 0.0]), (None, 0.0))
        index.set(0, [1.0, 0.0])
        self.assertEqual(_best_face(index, [1.0, 0.0])[0], 0)


if __name__ == "__main__":
    unittest.main()
