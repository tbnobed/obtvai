"""Regression tests for blocked SMB reads, cancellation and request isolation."""
import asyncio
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient
from app.search_runtime import BoundedExecutor, bounded_search
from app.search_previews import unusable_previews


class SearchRuntimeTests(unittest.IsolatedAsyncioTestCase):
    async def test_slow_smb_check_does_not_block_other_users(self):
        app = FastAPI()
        entered = threading.Event()
        release = threading.Event()
        executor = BoundedExecutor("test-thumbnail")

        def slow(_):
            entered.set()
            release.wait(3)
            return False

        @app.get("/search")
        @bounded_search
        async def search():
            with patch("app.search_previews.thumbnail_executor", executor), \
                    patch("app.search_previews.os.path.isfile", return_value=True), \
                    patch("app.search_previews.is_test_pattern", return_value=False):
                return list(await unusable_previews(["test-slow.jpg"], slow))

        @app.get("/health")
        async def health():
            return {"ok": True}

        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                pending = asyncio.create_task(client.get("/search"))
                while not entered.is_set():
                    await asyncio.sleep(.005)
                started = time.monotonic()
                for _ in range(10):
                    self.assertEqual((await client.get("/health")).status_code, 200)
                self.assertLess(time.monotonic() - started, .5)
                self.assertFalse(pending.done())
                release.set()
                self.assertEqual((await pending).status_code, 200)
        finally:
            release.set()
            executor.pool.shutdown(wait=True)

    async def test_cancelled_work_holds_capacity_until_thread_exits(self):
        executor = BoundedExecutor("test-cancel", capacity=1)
        entered = threading.Event()
        release = threading.Event()
        def work():
            entered.set()
            release.wait(3)
        try:
            pending = asyncio.create_task(executor.run(work, timeout=.05))
            while not entered.is_set():
                await asyncio.sleep(.005)
            with self.assertRaises(asyncio.TimeoutError):
                await pending
            with self.assertRaises(HTTPException) as error:
                await executor.run(lambda: 1, timeout=1)
            self.assertEqual(error.exception.status_code, 503)
            release.set()
            for _ in range(100):
                if executor.slots.acquire(blocking=False):
                    executor.slots.release()
                    break
                await asyncio.sleep(.005)
            self.assertEqual(await executor.run(lambda: 7, timeout=1), 7)
        finally:
            release.set()
            executor.pool.shutdown(wait=True)

    async def test_search_admission_rejects_excess_requests(self):
        release = asyncio.Event()
        @bounded_search
        async def search():
            await release.wait()
            return 1
        tasks = [asyncio.create_task(search()) for _ in range(2)]
        await asyncio.sleep(.01)
        try:
            with self.assertRaises(HTTPException) as error:
                await search()
            self.assertEqual(error.exception.status_code, 429)
        finally:
            release.set()
            await asyncio.gather(*tasks)
        self.assertEqual(await search(), 1)

    async def test_failed_storage_check_finishes_without_unrelated_preview(self):
        executor = BoundedExecutor("test-storage")
        try:
            with patch("app.search_previews.thumbnail_executor", executor), \
                    patch("app.search_previews.os.path.isfile", side_effect=OSError("storage down")):
                self.assertEqual(await unusable_previews(["missing.jpg"], lambda _: False),
                                 {"missing.jpg"})
        finally:
            executor.pool.shutdown(wait=True)
