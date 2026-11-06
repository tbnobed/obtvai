"""Generate text embeddings for transcript segments and store in Qdrant."""
import uuid
from datetime import datetime
from app import celery_app
from db import get_session
from tasks.base import update_job, append_log, update_asset
from config import QDRANT_URL, EMBEDDINGS_MODEL


@celery_app.task(bind=True, name="tasks.index.build_index", queue="cpu")
def build_index(self, media_id: str, job_id: str):
    db = get_session()
    try:
        update_job(db, job_id, status="running", started_at=datetime.utcnow(), celery_task_id=self.request.id)
        update_asset(db, media_id, processing_stage="indexing", processing_progress=88.0)

        from sqlalchemy import text
        segs = db.execute(
            text("SELECT id, text FROM transcript_segments WHERE media_id = :mid"),
            {"mid": media_id},
        ).fetchall()

        if not segs:
            update_job(db, job_id, status="success", finished_at=datetime.utcnow(), progress=100.0)
            update_asset(db, media_id, status="ready", processing_stage="complete", processing_progress=100.0)
            append_log(db, job_id, "No transcript segments to index")
            return

        from sentence_transformers import SentenceTransformer
        from qdrant_client import QdrantClient
        from qdrant_client.models import Distance, VectorParams, PointStruct, Filter, FieldCondition, MatchValue

        append_log(db, job_id, f"Loading embedding model: {EMBEDDINGS_MODEL}")
        model = SentenceTransformer(EMBEDDINGS_MODEL)

        from tasks.qdrant_util import get_qdrant, qdrant_retry
        qdrant = get_qdrant()
        _ensure_collection(qdrant, "transcripts", model.get_sentence_embedding_dimension())

        texts = [seg[1] for seg in segs]
        append_log(db, job_id, f"Embedding {len(texts)} segments...")
        embeddings = model.encode(texts, normalize_embeddings=True, show_progress_bar=False)

        points = []
        for (seg_id, seg_text), emb in zip(segs, embeddings):
            point_id = str(uuid.uuid5(uuid.NAMESPACE_DNS, seg_id))
            points.append(PointStruct(
                id=point_id,
                vector=emb.tolist(),
                payload={"segment_id": seg_id, "media_id": media_id, "text": seg_text[:500]},
            ))

        # A replacement transcript may use different IDs; remove stale source
        # points before publishing its freshly computed embeddings.
        qdrant_retry(qdrant.delete, collection_name="transcripts",
                     points_selector=Filter(must=[FieldCondition(key="media_id", match=MatchValue(value=media_id))]),
                     wait=True)
        batch_size = 100
        for i in range(0, len(points), batch_size):
            qdrant_retry(qdrant.upsert, collection_name="transcripts", points=points[i:i + batch_size], wait=True)

        db.execute(
            text("UPDATE transcript_segments SET embedding_id = id WHERE media_id = :mid"),
            {"mid": media_id},
        )
        db.commit()

        update_asset(db, media_id, status="ready", processing_stage="complete", processing_progress=100.0)
        update_job(db, job_id, status="success", finished_at=datetime.utcnow(), progress=100.0)
        append_log(db, job_id, f"Indexed {len(points)} transcript segments")

        # Queue AI analysis (synopsis, key moments, topics) — asset is already
        # usable; analysis enriches it in the background on the GPU worker.
        from tasks.base import create_job
        analyze_job_id = create_job(db, media_id, "analyze")
        from tasks.analyze import analyze_media
        analyze_media.delay(media_id, analyze_job_id)

        # Editorial QC (flash frames, short shots, typos, similar shots) —
        # queued by whichever of index/visual_embed finishes last, so scene
        # vectors exist for the similar-shot check.
        from tasks.qc import maybe_queue_editorial_qc
        if maybe_queue_editorial_qc(db, media_id):
            append_log(db, job_id, "Queued editorial QC")

    except Exception as e:
        db.rollback()
        update_job(db, job_id, status="error", error_message=str(e), finished_at=datetime.utcnow())
        raise
    finally:
        db.close()


def _ensure_collection(qdrant, name: str, size: int):
    from qdrant_client.models import Distance, VectorParams
    try:
        info = qdrant.get_collection(name)
        if info.config.params.vectors.size != size:
            qdrant.delete_collection(name)
            qdrant.create_collection(name, vectors_config=VectorParams(size=size, distance=Distance.COSINE))
    except Exception:
        qdrant.create_collection(name, vectors_config=VectorParams(size=size, distance=Distance.COSINE))
