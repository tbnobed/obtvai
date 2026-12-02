"""Identify-only re-link plan: lip-sync links replace old voice-face links,
nobody is created or removed, and a second run changes nothing."""
from tasks.speaker_links import plan_relink


def _apply(apps, plan):
    rows = {a["id"]: dict(a) for a in apps}
    for u in plan["updates"]:
        rows[u["id"]].update(face_cluster_id=u["face_cluster_id"], off_camera=u["off_camera"])
    for d in plan["deletes"]:
        rows.pop(d)
    return list(rows.values())


APPS = [
    {"id": "a1", "person_id": "P", "speaker_label": "S0", "face_cluster_id": "C1", "off_camera": False},
    {"id": "a2", "person_id": "Q", "speaker_label": "S1", "face_cluster_id": None, "off_camera": False},
    {"id": "a3", "person_id": "R", "speaker_label": None, "face_cluster_id": "C2", "off_camera": False},
    {"id": "a4", "person_id": "T", "speaker_label": None, "face_cluster_id": "C3", "off_camera": False},
]


def test_relinks_from_lip_sync():
    plan = plan_relink(APPS, {"S1": "C2"})
    assert {"id": "a1", "face_cluster_id": None, "off_camera": True} in plan["updates"]
    assert {"id": "a2", "face_cluster_id": "C2", "off_camera": False} in plan["updates"]
    assert plan["deletes"] == ["a3"]
    assert plan["detached_faces"] == [{"face_cluster_id": "C1", "person_id": "P", "speaker_label": "S0"}]
    assert plan["affected_people"] == ["P", "Q", "R"]


def test_idempotent():
    links = {"S1": "C2"}
    after = _apply(APPS, plan_relink(APPS, links))
    again = plan_relink(after, links)
    assert again["updates"] == [] and again["deletes"] == []


def test_confirmed_rows_kept():
    plan = plan_relink(APPS, {"S0": "C3"}, confirmed_speakers={"S0"})
    assert all(u["id"] != "a1" for u in plan["updates"])
    assert plan["kept_confirmed"] == [{"speaker_label": "S0", "person_id": "P"}]


def test_link_to_confirmed_face_blocked():
    plan = plan_relink(APPS, {"S1": "C3"}, confirmed_clusters={"C3"})
    assert plan["conflicts"][0]["face_cluster_id"] == "C3"
    assert "a4" not in plan["deletes"]
    assert all(u["id"] != "a2" for u in plan["updates"])


# ── undo ────────────────────────────────────────────────────────────────────
from tasks.speaker_links import plan_undo  # noqa: E402


def _clip(pid, spk=None, cid=None, off=False):
    return {"person_id": pid, "speaker_label": spk, "face_cluster_id": cid, "off_camera": off}


def test_undo_restores_unchanged_and_leaves_hand_edits():
    changes = [
        {"id": "u1", "kind": "update", "appearance_id": "a1", "before": _clip("P1", "S1", "C1"),
         "after": _clip("P1", "S1", "C2")},
        {"id": "u2", "kind": "update", "appearance_id": "a2", "before": _clip("P2", "S2", "C3"),
         "after": _clip("P2", "S2", None, True)},
        {"id": "d1", "kind": "delete", "appearance_id": "a3", "before": _clip("P3", None, "C4")},
    ]
    current = {"a1": _clip("P1", "S1", "C2"), "a2": _clip("P2", "S2", "C9")}  # a2 edited by hand
    out = plan_undo(changes, current, {"P3"})
    assert out["restores"] == [("a1", _clip("P1", "S1", "C1"))]
    assert out["reinserts"] == [("a3", _clip("P3", None, "C4"))]
    assert out["results"]["u2"]["status"] == "skipped"


def test_undo_skips_folded_row_when_person_gone_or_face_taken():
    changes = [{"id": "d1", "kind": "delete", "appearance_id": "a3", "before": _clip("P3", None, "C4")}]
    assert plan_undo(changes, {}, set())["results"]["d1"]["status"] == "skipped"
    taken = {"a9": _clip("P5", None, "C4")}
    assert plan_undo(changes, taken, {"P3"})["results"]["d1"]["status"] == "skipped"


def test_undo_removes_unchanged_inserts_only():
    changes = [
        {"id": "i1", "kind": "insert", "appearance_id": "n1", "after": _clip("PN", "S5", "C7")},
        {"id": "i2", "kind": "insert", "appearance_id": "n2", "after": _clip("PN", None, "C8")},
    ]
    current = {"n1": _clip("PN", "S5", "C7"), "n2": _clip("PX", None, "C8")}  # n2 reassigned since
    out = plan_undo(changes, current, set())
    assert out["deletes"] == ["n1"]
    assert out["results"]["i2"]["status"] == "skipped"
