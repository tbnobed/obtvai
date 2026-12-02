import unittest

from app.duplicate_names import classify_member, compute_duplicate_names_report, find_variant_groups

T = [1.0, 0.0, 0.0]
SAME = [0.9, 0.1, 0.0]                  # ~0.99
NEAR = [0.4, 0.9, 0.0]                  # ~0.41 (in between)
OTHER = [0.05, 1.0, 0.0]                # ~0.05 (clearly not)


def person(pid, name, *, anchor=False, source="auto", face=None, samples=None, assets=1):
    return {"id": pid, "name": name, "name_source": source, "status": "active", "anchor": anchor,
            "thumbnail_url": None, "face": face, "voice": None, "name_hint": None, "name_hint_source": None,
            "quality_score": 1.0, "on_screen_seconds": 0, "face_genericness": None, "assets": assets,
            "speaking": 0.0, "anchor_samples": samples or [], "review_required": False}


def clip(aid, face=None, cluster=True):
    return {"appearance_id": aid, "face": face, "has_cluster": cluster, "speaker": True,
            "thumbnail_url": None, "media_title": None}


class ClassifyTests(unittest.TestCase):
    def check(self, clips, action):
        self.assertEqual(classify_member(person("p", "X"), clips, T)["action"], action)

    def test_all_matching_merges(self):
        self.check([clip("a", SAME), clip("b", SAME)], "merge")

    def test_all_clearly_not_unnames(self):
        self.check([clip("a", OTHER), clip("b", OTHER)], "unname")

    def test_in_between_is_listed(self):
        self.check([clip("a", NEAR)], "list")

    def test_mixed_match_is_listed(self):
        self.check([clip("a", SAME), clip("b", OTHER)], "list")

    def test_face_plus_voice_only_is_listed(self):
        self.check([clip("a", SAME), clip("b", cluster=False)], "list")

    def test_voice_only_is_queued(self):
        self.check([clip("a", cluster=False), clip("b", cluster=False)], "queue")

    def test_uncomparable_face_is_listed(self):
        self.check([clip("a", None)], "list")

    def test_manual_and_anchored_people_never_change(self):
        for p in (person("p", "X", source="manual"), person("p", "X", anchor=True)):
            self.assertEqual(classify_member(p, [clip("a", SAME)], T)["action"], "list")


class ReportTests(unittest.TestCase):
    def test_group_needs_a_confirmed_face(self):
        people = [person("a", "Cody Crouch"), person("b", "Cody Crouch")]
        r = compute_duplicate_names_report(people, {"a": [clip("1", SAME)], "b": [clip("2", SAME)]}, {})
        self.assertEqual(r["counts"]["merge"], 0)
        self.assertIsNone(r["groups"][0]["target"])

    def test_group_against_anchor(self):
        samples = [{"face_cluster_id": "c"}]
        people = [person("t", "Cody Crouch", anchor=True, source="manual", face=T, samples=samples),
                  person("m", "Cody Crouch"), person("u", "cody crouch"), person("v", "Cody Crouch")]
        clips = {"m": [clip("1", SAME)], "u": [clip("2", OTHER)], "v": [clip("3", cluster=False)]}
        r = compute_duplicate_names_report(people, clips, {})
        self.assertEqual((r["counts"]["merge"], r["counts"]["unname"], r["counts"]["queue"]), (1, 1, 1))

    def test_equivalence_groups_spellings(self):
        samples = [{"face_cluster_id": "c"}]
        people = [person("t", "Allen Jackson", anchor=True, source="manual", face=T, samples=samples),
                  person("m", "Alan Jackson")]
        r = compute_duplicate_names_report(people, {"m": [clip("1", SAME)]}, {"alan jackson": "allen jackson"})
        self.assertEqual(r["counts"]["merge"], 1)

    def test_legacy_lists_unique_auto_names(self):
        r = compute_duplicate_names_report([person("x", "Jane Doe"), person("y", "Ann Roe", source="manual")], {}, {})
        self.assertEqual([p["id"] for p in r["legacy"]], ["x"])


class VariantTests(unittest.TestCase):
    def test_spelling_variants_group(self):
        groups = find_variant_groups(["alan jackson", "allen jackson", "eric stakelbeck", "erik stakelbeck",
                                      "eric stackelbeck", "alan parker"])
        self.assertIn(["alan jackson", "allen jackson"], groups)
        self.assertIn(["eric stackelbeck", "eric stakelbeck", "erik stakelbeck"], groups)
        self.assertFalse(any("alan parker" in g for g in groups))


if __name__ == "__main__":
    unittest.main()
