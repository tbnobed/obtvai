"""Online index for existing deployments; keeps scene preview lookups bounded.

Run explicitly outside startup: python -m app.commands.index_scene_previews
"""
import asyncio
from sqlalchemy import text
from ..database import engine

async def main():
    async with engine.connect() as connection:
        connection = await connection.execution_options(isolation_level="AUTOCOMMIT")
        await connection.execute(text("SET statement_timeout = '15min'"))
        await connection.execute(text("""CREATE INDEX CONCURRENTLY IF NOT EXISTS
            ix_scenes_media_time ON scenes (media_id, start_time, end_time)"""))
        valid = await connection.scalar(text("""SELECT indisvalid FROM pg_index
            WHERE indexrelid = to_regclass('ix_scenes_media_time')"""))
        if not valid:
            raise RuntimeError("Scene preview index is invalid; inspect before retrying")
        await connection.execute(text("ANALYZE scenes"))
        print("Scene preview index is valid")

if __name__ == "__main__":
    asyncio.run(main())
