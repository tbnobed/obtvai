"""Cross-process ownership for in-process Studio work; no inference or cut writes."""
import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timedelta

from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from ..config import settings
from ..database import AsyncSessionLocal
from ..models import ProjectChatMessage

# Dedicated, unpooled sessions: a long review must not occupy the ordinary
# request pool. PostgreSQL releases the session lock if its API process dies.
ownership_engine = create_async_engine(settings.database_url, poolclass=NullPool)
TURN_TIMEOUT_SECONDS = 45 * 60
ORPHAN_GRACE_SECONDS = 60
INTERRUPTED = (
    "This review was interrupted when its processing task stopped. "
    "The existing draft is unchanged. You can submit your request again."
)
TIMED_OUT = (
    "This review reached the 45-minute processing limit and was stopped. "
    "The existing draft is unchanged. Try a smaller source collection or fewer "
    "programs before retrying; no unreviewed footage was added."
)


@asynccontextmanager
async def own_turn(message_id):
    async with ownership_engine.connect() as connection:
        params = {"key": "obtv:studio-turn:" + message_id}
        acquired = (await connection.execute(text(
            "SELECT pg_try_advisory_lock(hashtextextended(:key, 0))"
        ), params)).scalar_one()
        await connection.commit()
        try:
            yield acquired
        finally:
            if acquired:
                async def release():
                    await connection.execute(text(
                        "SELECT pg_advisory_unlock(hashtextextended(:key, 0))"
                    ), params)
                    await connection.commit()
                try:
                    await asyncio.shield(release())
                except BaseException:
                    # Never return a locked physical session, even on failure.
                    await connection.invalidate()
                    raise


async def fail_turn(message_id, reason):
    async with AsyncSessionLocal() as db:
        await db.execute(update(ProjectChatMessage).where(
            ProjectChatMessage.id == message_id,
            ProjectChatMessage.status == "running",
        ).values(status="error", content=reason))
        await db.commit()


async def recover_orphaned_turns(db, project_id):
    """Age alone never means dead: take its ownership lock before recovery."""
    ids = (await db.execute(select(ProjectChatMessage.id).where(
        ProjectChatMessage.project_id == project_id,
        ProjectChatMessage.role == "assistant",
        ProjectChatMessage.status == "running",
        ProjectChatMessage.created_at < datetime.utcnow() - timedelta(seconds=ORPHAN_GRACE_SECONDS),
    ))).scalars().all()
    recovered = 0
    for message_id in ids:
        async with own_turn(message_id) as acquired:
            if not acquired:
                continue
            result = await db.execute(update(ProjectChatMessage).where(
                ProjectChatMessage.id == message_id,
                ProjectChatMessage.status == "running",
            ).values(status="error", content=INTERRUPTED))
            recovered += result.rowcount or 0
            await db.commit()
    return recovered
