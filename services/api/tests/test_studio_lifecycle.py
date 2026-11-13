import asyncio
import unittest
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from app.services import studio_lifecycle as lifecycle
from app.routers import project_chat as studio


class Result:
    def __init__(self, value=None, rowcount=1):
        self.value, self.rowcount = value, rowcount
    def scalar_one(self):
        return self.value
    def scalar_one_or_none(self):
        return self.value
    def scalars(self):
        return self
    def all(self):
        return self.value


def session(value="running"):
    db = SimpleNamespace(execute=AsyncMock(return_value=Result(value)),
                         commit=AsyncMock(), add=MagicMock())
    @asynccontextmanager
    async def factory():
        yield db
    return db, factory


@asynccontextmanager
async def owned(_):
    yield True


class LifecycleTests(unittest.IsolatedAsyncioTestCase):
    async def test_session_lock_released_on_error(self):
        connection = SimpleNamespace(execute=AsyncMock(side_effect=[Result(True), Result(True)]),
                                     commit=AsyncMock(), invalidate=AsyncMock())
        @asynccontextmanager
        async def connect():
            yield connection
        with patch.object(lifecycle, "ownership_engine", SimpleNamespace(connect=connect)):
            with self.assertRaisesRegex(ValueError, "test"):
                async with lifecycle.own_turn("message") as acquired:
                    self.assertTrue(acquired)
                    raise ValueError("test")
        self.assertIn("pg_advisory_unlock", str(connection.execute.await_args.args[0]))
        self.assertEqual(connection.commit.await_count, 2)

    async def test_live_owner_never_recovered_based_on_age(self):
        db, _ = session()
        db.execute.return_value = Result(["old-live-turn"])
        @asynccontextmanager
        async def busy(_):
            yield False
        with patch.object(lifecycle, "own_turn", busy):
            self.assertEqual(await lifecycle.recover_orphaned_turns(db, "project"), 0)
        db.commit.assert_not_awaited()
        self.assertEqual(db.execute.await_count, 1)
        stmt = db.execute.await_args.args[0]
        self.assertIn("created_at <", str(stmt))
        self.assertIn("project_id", str(stmt))
        self.assertIn("status", str(stmt))

    async def test_orphan_only_changes_running_status_not_cut(self):
        db, _ = session()
        db.execute.side_effect = [Result(["orphan"]), Result(rowcount=1)]
        with patch.object(lifecycle, "own_turn", owned):
            self.assertEqual(await lifecycle.recover_orphaned_turns(db, "project"), 1)
        stmt = db.execute.await_args.args[0]
        self.assertTrue(str(stmt).startswith("UPDATE project_chat_messages"))
        self.assertIn("status =", str(stmt))
        self.assertEqual(stmt.compile().params["status"], "error")
        self.assertNotIn("project_cut_revisions", str(stmt))
        db.commit.assert_awaited_once()

    async def test_timeout_marks_error_and_cancels_review(self):
        db, factory = session()
        cancelled = asyncio.Event()
        async def hanging(*_):
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()
        with patch.object(lifecycle, "own_turn", owned), \
             patch.object(lifecycle, "TURN_TIMEOUT_SECONDS", .01), \
             patch.object(lifecycle, "fail_turn", new_callable=AsyncMock) as failed, \
             patch.object(studio, "AsyncSessionLocal", factory), \
             patch.object(studio, "_run_turn_inner", hanging):
            await studio._run_turn("timeout-project", "message", "request")
        self.assertTrue(cancelled.is_set())
        failed.assert_awaited_once_with("message", lifecycle.TIMED_OUT)

    async def test_shutdown_cancellation_is_recorded_and_propagated(self):
        db, factory = session()
        started = asyncio.Event()
        async def work(*_):
            started.set()
            await asyncio.Event().wait()
        with patch.object(lifecycle, "own_turn", owned), \
             patch.object(lifecycle, "fail_turn", new_callable=AsyncMock) as failed, \
             patch.object(studio, "AsyncSessionLocal", factory), \
             patch.object(studio, "_run_turn_inner", work):
            task = asyncio.create_task(studio._run_turn("cancel-project", "message", "request"))
            await started.wait()
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        failed.assert_awaited_once_with("message", lifecycle.INTERRUPTED)

    async def test_recovered_task_cannot_restart(self):
        db, factory = session("error")
        with patch.object(lifecycle, "own_turn", owned), \
             patch.object(studio, "AsyncSessionLocal", factory), \
             patch.object(studio, "_run_turn_inner", new_callable=AsyncMock) as run:
            await studio._run_turn("inactive-project", "message", "request")
        run.assert_not_awaited()

    async def test_failed_turn_cannot_save_a_new_revision(self):
        db, _ = session("error")
        with patch.object(studio, "_latest_revision", new_callable=AsyncMock) as latest:
            with self.assertRaisesRegex(ValueError, "no longer active"):
                await studio._save_revision(db, "project", [], "summary", "assistant",
                                             assistant_id="message")
        latest.assert_not_awaited()
        db.add.assert_not_called()

    async def test_finish_does_not_resurrect_failed_message(self):
        db, _ = session(SimpleNamespace(status="error"))
        with self.assertRaisesRegex(ValueError, "no longer active"):
            await studio._finish(db, "message", "reply", None)
        db.commit.assert_not_awaited()

    async def test_error_updates_are_compare_and_set(self):
        db, factory = session()
        with patch.object(lifecycle, "AsyncSessionLocal", factory):
            await lifecycle.fail_turn("message", "reason")
        stmt = db.execute.await_args.args[0]
        self.assertIn("status =", str(stmt))
        self.assertIn("id =", str(stmt))
        self.assertIn("running", stmt.compile().params.values())
        db.commit.assert_awaited_once()
