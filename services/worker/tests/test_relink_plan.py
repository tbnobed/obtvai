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
