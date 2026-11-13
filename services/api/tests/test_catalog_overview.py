"""No production connections: database responses and lock ownership are isolated."""
import os
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://test:test@localhost/test")

import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock, patch

from fastapi import HTTPException
from sqlalchemy.dialects import postgresql
from app.catalog_overview import overview, runner_health
from app.routers import catalog
from app.catalog_models import CatalogCheckpoint


def result(rows=(), scalars=None, scalar=None):
    obj = Mock()
    obj.all.return_value = rows
    obj.scalars.return_value.all.return_value = rows if scalars is None else scalars
    obj.scalar.return_value = scalar
    return obj


class CatalogOverviewTests(unittest.IsolatedAsyncioTestCase):
    async def test_snapshot_counts_media_readiness_not_root_success(self):
        now = datetime.utcnow()
        db = AsyncMock()
        db.get.return_value = NS(cursor={"state": "waiting", "max_inflight": 2},
                                 updated_at=now, last_error=None)
        job = NS(id="job", media_id="media", job_type="transcribe", status="running",
                 progress=17, started_at=now, error_message=None)
        run = NS(id="run", started_at=now, finished_at=None,
                 options={"dry_run": False}, stats={"admitted": 1}, error=None)
        db.execute.side_effect = [
            result([("queued", 9), ("complete", 1)]),
            result([("ready", 1), ("processing", 2)]),
            result([("running", 1), ("pending", 3)]),
            result([(job, "Episode", "asset")]),
            result(scalars=[run]),
        ]
        with patch.dict(os.environ, {"CURATOR_CATALOG_SCOPE_CSV": ""}):
            data = await overview(db)
        self.assertEqual(data["media_counts"]["ready"], 1)
        self.assertEqual(data["counts"]["queued"], 9)
        self.assertEqual(data["runner_state"], "waiting")
        self.assertTrue(data["heartbeat_fresh"])
        self.assertIsNone(data["scope"]["total"])
        self.assertEqual(data["tasks"][0]["progress"], 17)
        self.assertTrue(data["heartbeat_at"].endswith("+00:00"))
        self.assertEqual(data["task_counts"]["pending"], 3)
        queries = [str(c.args[0].compile(dialect=postgresql.dialect()))
                   for c in db.execute.call_args_list]
        self.assertIn("EXISTS", queries[1])
        self.assertIn("EXISTS", queries[2])
        self.assertIn("LIMIT", queries[3])
        db.commit.assert_not_awaited()

    def test_stale_heartbeat_overrides_running_state(self):
        now = datetime.utcnow()
        row = NS(updated_at=now - timedelta(hours=1), cursor={"state": "running"})
        self.assertEqual(runner_health(row, now), (False, "stale"))
        self.assertEqual(runner_health(None, now), (False, "not_registered"))
        row.updated_at = now
        row.cursor["paused"] = True
        self.assertEqual(runner_health(row, now), (True, "paused"))

    async def test_pause_disables_automatic_recovery_and_preserves_scope(self):
        db = AsyncMock()
        row = NS(cursor={"paused": True, "llm_recovery": {"pending": True}, "max_inflight": 2},
                 last_error="existing failure", updated_at=datetime.utcnow())
        db.get.return_value = row
        heartbeat = row.updated_at
        with patch.object(catalog, "require_admin"), patch.object(catalog, "runner_lock", new=AsyncMock()):
            data = await catalog.pause_runner(Mock(), db)
        self.assertTrue(row.cursor["paused"])
        self.assertIsNone(row.cursor["llm_recovery"])
        self.assertEqual(row.cursor["max_inflight"], 2)
        self.assertEqual(row.last_error, "existing failure")
        self.assertEqual(row.updated_at, heartbeat)  # Not a fabricated heartbeat.
        self.assertIn("Already queued", data["note"])
        db.commit.assert_awaited_once()

    async def test_controls_require_admin_before_reading_or_writing(self):
        for action in (catalog.pause_runner, catalog.resume, catalog.ingest_overview):
            db = AsyncMock()
            with patch.object(catalog, "require_admin", side_effect=HTTPException(403)):
                with self.assertRaises(HTTPException) as caught:
                    await action(Mock(), db)
            self.assertEqual(caught.exception.status_code, 403)
            db.get.assert_not_awaited()
            db.execute.assert_not_awaited()

    async def test_busy_catalog_lock_returns_conflict(self):
        db = AsyncMock()
        db.execute.return_value = result(scalar=False)
        with self.assertRaises(HTTPException) as caught:
            await catalog.runner_lock(db)
        self.assertEqual(caught.exception.status_code, 409)

    async def test_asset_cursor_uses_lookahead(self):
        db = AsyncMock()
        db.execute.return_value = result([NS(asset_id="a"), NS(asset_id="b")])
        with patch.object(catalog, "require_admin"):
            page = await catalog.assets(Mock(), "failed", "", 1, db)
        self.assertEqual([r.asset_id for r in page["items"]], ["a"])
        self.assertEqual(page["next"], "a")
        db.execute.return_value = result([NS(asset_id="b")])
        with patch.object(catalog, "require_admin"):
            page = await catalog.assets(Mock(), "failed", "a", 1, db)
        self.assertIsNone(page["next"])

    async def test_retry_cannot_duplicate_active_work(self):
        db = AsyncMock()
        db.get.return_value = NS(status="failed", media_id="media")
        db.execute.return_value = result(scalar="active-job")
        with patch.object(catalog, "require_admin"), patch.object(catalog, "runner_lock", new=AsyncMock()):
            with self.assertRaises(HTTPException) as caught:
                await catalog.retry_asset("asset", Mock(), db)
        self.assertEqual(caught.exception.status_code, 409)
        db.commit.assert_not_awaited()

    async def test_failed_retry_resets_without_publishing(self):
        db = AsyncMock()
        row = NS(status="failed", media_id=None, attempts=3, error="bad file")
        db.get.return_value = row
        with patch.object(catalog, "require_admin"), patch.object(catalog, "runner_lock", new=AsyncMock()):
            data = await catalog.retry_asset("asset", Mock(), db)
        self.assertEqual((row.status, row.attempts, row.error), ("retry", 0, None))
        self.assertIn("next explicitly authorized", data["note"])

    async def test_manual_admission_cannot_bypass_managed_scope(self):
        db = AsyncMock()
        db.get.return_value = NS(cursor={"paused": False})
        with patch.object(catalog, "require_admin"), patch.object(catalog, "run_catalog", new=AsyncMock()) as dispatch:
            with self.assertRaises(HTTPException) as caught:
                await catalog.run(Mock(), catalog.CatalogOptions(dry_run=False), db)
        self.assertEqual(caught.exception.status_code, 409)
        dispatch.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
