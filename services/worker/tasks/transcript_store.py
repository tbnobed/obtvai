"""Atomic transcript replacement with recoverable originals and speaker continuity."""
import json
import uuid
from sqlalchemy import text


def replace_transcript(db, media_id, job_id, rows, language, evidence, expected_override):
    rows = [r for r in rows if r["text"].strip()]
    db.rollback()  # Do not carry a stale read transaction through inference.
    db.execute(text("SELECT pg_advisory_xact_lock(hashtext('obtv_transcript:' || :mid))"), {"mid": media_id})
    current = db.execute(text("SELECT source_language_override FROM media_assets WHERE id=:mid FOR UPDATE"),
                         {"mid": media_id}).scalar()
    if current != expected_override:
        raise ValueError("Source language changed during transcription; retry with the current setting")
    old = [dict(r._mapping) for r in db.execute(text(
        "SELECT * FROM transcript_segments WHERE media_id=:mid ORDER BY start_time,id"), {"mid": media_id})]
    if old and not rows:
        raise ValueError("No speech was decoded; the previous transcript was preserved")
    asset = db.execute(text(
        "SELECT detected_language,language_detection,translated_languages,dubbed_languages,synopsis,key_moments,topics,creative "
        "FROM media_assets WHERE id=:mid"), {"mid": media_id}).mappings().first()
    if old:
        db.execute(text("""
            INSERT INTO transcript_revisions(id,media_id,payload,created_at)
            VALUES (:id,:mid,CAST(:payload AS jsonb),now()) ON CONFLICT (id) DO NOTHING
        """), {"id": job_id, "mid": media_id,
               "payload": json.dumps({"segments": old, "asset_analysis": dict(asset)}, default=str)})
    db.execute(text("DELETE FROM transcript_segments WHERE media_id=:mid"), {"mid": media_id})
    used = set()
    for row in rows:
        overlaps = sorted(old, key=lambda c: max(0., min(c["end_time"], row["end"]) -
                                                       max(c["start_time"], row["start"])), reverse=True)
        matching = [c for c in overlaps if min(c["end_time"], row["end"]) > max(c["start_time"], row["start"])]
        previous = next((c for c in matching if c["id"] not in used), None)
        sid = previous["id"] if previous else str(uuid.uuid4())
        used.add(sid)
        speaker = matching[0].get("speaker") if matching else None
        db.execute(text("""
            INSERT INTO transcript_segments(id,media_id,start_time,end_time,text,confidence,speaker)
            VALUES (:id,:mid,:start,:end,:text,:confidence,:speaker)
        """), dict(id=sid, mid=media_id, start=float(row["start"]), end=float(row["end"]),
                   text=row["text"].strip(), confidence=row.get("confidence"), speaker=speaker))
    db.execute(text("""
        UPDATE media_assets SET detected_language=:language,language_detection=CAST(:evidence AS jsonb),
          translated_languages=NULL,dubbed_languages=NULL,synopsis=NULL,key_moments=NULL,topics=NULL,creative=NULL,
          status='processing',updated_at=now() WHERE id=:mid
    """), {"mid": media_id, "language": language, "evidence": json.dumps(evidence)})
    db.commit()
    return len(rows), bool(old)
