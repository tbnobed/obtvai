"""Resolve persisted archive scopes using the same permissions as the library."""
from fastapi import HTTPException
from sqlalchemy import select, func
from ..models import MediaAsset


def scope_fields(value):
    return {key: getattr(value, key) for key in ("workspace_id", "collection_id", "media_id")
            if getattr(value, key, None)}


async def resolve(db, request, scope):
    from ..auth import current_user
    from ..routers.editorial import resolve_scope
    ids = None
    if scope.get("workspace_id") or scope.get("collection_id"):
        if request is None:
            raise HTTPException(401, "Authentication required")
        ids, _ = await resolve_scope(db, current_user(request), scope.get("workspace_id"), scope.get("collection_id"))
    if scope.get("media_id"):
        mid = scope["media_id"]
        if ids is not None and mid not in ids:
            raise HTTPException(422, "The asset is outside the selected collection")
        ids = [mid]
    return ids


async def overview(db, ids):
    count, seconds = (await db.execute(select(
        func.count(MediaAsset.id), func.coalesce(func.sum(MediaAsset.duration_seconds), 0)
    ).where(MediaAsset.id.in_(ids)))).one()
    return (f"SELECTED COLLECTION ONLY: {count} assets; {float(seconds)/3600:.1f} hours. "
            "These totals describe only this selection, not the full library. "
            "Topic and people totals have not been calculated; do not infer them from retrieved samples.")
