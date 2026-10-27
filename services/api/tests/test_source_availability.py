import asyncio
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, AsyncMock, patch
from datetime import datetime, timedelta
from fastapi import HTTPException
from app import source_availability as s


class SourceTests(unittest.IsolatedAsyncioTestCase):
    def test_real_local_source_missing_and_readable(self):
        with tempfile.TemporaryDirectory() as root, patch("app.playback.archive_asset",return_value=False):
            asset=NS(proxy_path=None,original_path=str(Path(root)/"clip.mp4"))
            self.assertEqual(s.probe(asset)[0],"missing")
            Path(asset.original_path).write_bytes(b"video")
            self.assertEqual(s.probe(asset),("available",None))
            Path(asset.original_path).write_bytes(b"")
            self.assertEqual(s.probe(asset)[0],"temporarily_unreachable")

    def test_storage_outage_is_not_a_missing_file(self):
        with patch("app.playback.archive_asset",return_value=True), patch("app.playback.source",side_effect=HTTPException(503,"mount")):
            self.assertEqual(s.probe(NS())[0],"temporarily_unreachable")

    async def test_missing_requires_separate_confirmations_and_preserves_last_seen(self):
        row=NS(media_id="a",status="available",checked_at=datetime.utcnow()-timedelta(seconds=60),
               last_available_at=datetime(2026,1,1),reason=None,missing_count=0)
        result=Mock();result.scalar_one_or_none.return_value=row;result.scalar_one.return_value=row
        db=NS(execute=AsyncMock(return_value=result),flush=AsyncMock())
        with patch.object(s,"bounded_probe",AsyncMock(return_value=("missing","Source not found"))):
            first=await s.check(db,NS(id="a"),retry=True)
            self.assertEqual(first["status"],"temporarily_unreachable")
            row.checked_at-=timedelta(seconds=5)
            second=await s.check(db,NS(id="a"),retry=True)
            self.assertEqual(second["status"],"missing")
            self.assertEqual(second["last_available_at"],"2026-01-01T00:00:00Z")
        row.checked_at-=timedelta(seconds=5)
        with patch.object(s,"bounded_probe",AsyncMock(return_value=("available",None))):
            self.assertEqual((await s.check(db,NS(id="a"),retry=True))["status"],"available")
            self.assertEqual(row.missing_count,0)

    async def test_retry_cooldown_does_not_probe_again(self):
        row=NS(media_id="a",status="missing",checked_at=datetime.utcnow(),last_available_at=None,reason="Missing")
        result=Mock();result.scalar_one_or_none.return_value=row
        with patch.object(s,"bounded_probe",AsyncMock()) as probe:
            await s.check(NS(execute=AsyncMock(return_value=result)),NS(id="a"),retry=True)
            probe.assert_not_awaited()

    async def test_export_reports_each_missing_source(self):
        result=Mock();result.scalars.return_value.all.return_value=[NS(id="a",filename="Episode A")]
        db=NS(execute=AsyncMock(return_value=result),commit=AsyncMock())
        with patch.object(s,"check",AsyncMock(return_value={"status":"missing","reason":"Source missing"})):
            with self.assertRaises(HTTPException) as raised:
                await s.require_sources(db,["a","deleted","a"])
        self.assertEqual(raised.exception.status_code,409)
        self.assertEqual({i["media_id"] for i in raised.exception.detail["assets"]},{"a","deleted"})

    async def test_storage_timeout_retains_capacity_until_thread_finishes(self):
        import threading
        release=threading.Event()
        def slow(_):release.wait(2);return ("available",None)
        old=s._slots;s._slots=asyncio.Semaphore(1)
        try:
            with patch.object(s,"probe",slow):
                task=asyncio.create_task(s.bounded_probe(NS(proxy_path=None,original_path="x")))
                await asyncio.sleep(.05)
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):await task
                self.assertTrue(s._slots.locked())
                release.set()
                await asyncio.sleep(.1)
                self.assertFalse(s._slots.locked())
        finally:
            release.set();s._slots=old


if __name__=="__main__":unittest.main()
