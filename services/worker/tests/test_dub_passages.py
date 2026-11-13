"""Review contract tests without loading models or touching a database."""
import ast
import asyncio
import copy
import hashlib
import json
import tempfile
import types
import unittest
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch


class HTTPError(Exception):
    def __init__(self, status_code, detail):
        self.status_code, self.detail = status_code, detail


def load_api(root):
    path = Path(__file__).resolve().parents[2] / "api/app/routers/dub_review.py"
    names = {"delivery_key", "output", "passage", "preview_stale", "assign",
             "save_draft", "create_preview", "approve", "resume"}
    nodes = [n for n in ast.parse(path.read_text()).body
             if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name in names]
    for n in nodes:
        n.decorator_list = []
    m = types.ModuleType("review_api")
    m.__dict__.update(datetime=datetime, hashlib=hashlib, Path=Path,
        settings=types.SimpleNamespace(dubs_dir=root), HTTPException=HTTPError,
        AsyncSession=object, Draft=object, Action=object, Resume=object,
        Depends=lambda fn: None, get_db=lambda: None, current_user=lambda: None,
        uuid4=lambda: "unique-preview-token")
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(path), "exec"), m.__dict__)
    return m


class ReviewTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.api = load_api(self.tmp.name)
        self.key = "a" * 32
        self.record = {"key": self.key, "revision": 1, "state": "blocked",
            "source_text": "Hello everyone", "original_text": "Hola a todos",
            "text": "Hola a todos", "start": 1, "end": 4, "min_start": .5, "max_end": 5,
            "engine": "stock", "voice": {"private": "not exposed"}}
        self.job = types.SimpleNamespace(id="test-job", media_id="test-media",
            status="needs_review", params={"target_language": "es", "use_cloned_voices": True,
            "dub_reviews": {self.key: self.record}}, error_message=None, finished_at=None)
        self.db = types.SimpleNamespace(commit=AsyncMock(), expire_all=Mock())
        self.api.get_job = AsyncMock(return_value=self.job)
        self.api.enqueue_job = AsyncMock()
        self.api.read_audio = AsyncMock(return_value=None)
        self.api.validate_source = AsyncMock()
        self.action = types.SimpleNamespace(job_id=self.job.id, revision=1)

    def ready(self):
        self.record.update(state="preview_ready", preview_revision=1,
                           preview_sha256=hashlib.sha256(b"test audio").hexdigest())
        self.api.read_audio.return_value = b"test audio"

    async def test_output_never_exposes_voice_references(self):
        p = self.api.output(self.job, "es")["passages"][0]
        self.assertNotIn("voice", p)
        self.assertNotIn("engine", p)
        self.assertIsNone(p["preview_url"])
        self.assertFalse(self.api.output(None, "es")["can_resume"])

    async def test_edits_invalidate_preview_and_approval(self):
        self.ready()
        self.record["state"] = "approved"
        body = types.SimpleNamespace(job_id=self.job.id, revision=1, text=" Hola ", start=1, end=3)
        result = await self.api.save_draft("test-media", self.key, body, self.db)
        p = result["passages"][0]
        self.assertEqual((p["text"], p["revision"], p["state"]), ("Hola", 2, "blocked"))
        self.assertIsNone(p["preview_url"])
        self.assertFalse(result["can_resume"])

    async def test_stale_edit_is_rejected(self):
        body = types.SimpleNamespace(job_id=self.job.id, revision=99, text="Hola", start=1, end=3)
        with self.assertRaises(HTTPError) as e:
            await self.api.save_draft("test-media", self.key, body, self.db)
        self.assertEqual(e.exception.status_code, 409)
        self.db.commit.assert_not_called()

    async def test_changed_voice_cannot_reuse_an_old_approval(self):
        self.record.update(restart_required=True, error="Voice changed; cancel this dub and restart")
        with self.assertRaises(HTTPError) as e:
            await self.api.create_preview("test-media", self.key, self.action, self.db)
        self.assertEqual(e.exception.status_code, 409)
        self.api.enqueue_job.assert_not_called()

    async def test_invalid_timing_and_blank_text_are_rejected(self):
        for start, end, wording in ((0, 3, "Hola"), (3, 3, "Hola"), (1, 6, "Hola"), (1, 3, " ")):
            with self.subTest(start=start, end=end, wording=wording), self.assertRaises(HTTPError):
                await self.api.save_draft("test-media", self.key,
                    types.SimpleNamespace(job_id=self.job.id, revision=1, text=wording,
                                          start=start, end=end), self.db)

    async def test_preview_claim_is_not_duplicated(self):
        await self.api.create_preview("test-media", self.key, self.action, self.db)
        with self.assertRaises(HTTPError):
            await self.api.create_preview("test-media", self.key, self.action, self.db)
        self.assertEqual(self.api.enqueue_job.await_count, 1)
        self.assertEqual(self.job.status, "needs_review")

    async def test_preview_queue_failure_can_be_retried(self):
        self.api.enqueue_job.side_effect = RuntimeError("offline")
        with self.assertRaises(HTTPError) as e:
            await self.api.create_preview("test-media", self.key, self.action, self.db)
        self.assertEqual(e.exception.status_code, 503)
        self.assertEqual(self.job.params["dub_reviews"][self.key]["state"], "preview_error")

    async def test_lost_worker_preview_becomes_retryable(self):
        self.record.update(state="preview_running",
            preview_queued_at=(datetime.utcnow() - timedelta(minutes=11)).isoformat())
        self.assertEqual(self.api.output(self.job, "es")["passages"][0]["state"], "preview_error")
        await self.api.create_preview("test-media", self.key, self.action, self.db)
        self.api.enqueue_job.assert_awaited_once()

    async def test_approval_requires_current_preview_and_file(self):
        for state, revision in (("blocked", None), ("preview_ready", 0), ("preview_ready", 1)):
            self.record.update(state=state, preview_revision=revision)
            with self.assertRaises(HTTPError):
                await self.api.approve("test-media", self.key, self.action, self.db,
                                       types.SimpleNamespace(id="editor"))

    async def test_approved_audio_resumes_same_job_once(self):
        self.ready()
        result = await self.api.approve("test-media", self.key, self.action, self.db,
                                      types.SimpleNamespace(id="editor"))
        self.assertTrue(result["can_resume"])
        result = await self.api.resume("test-media", self.action, self.db)
        self.assertEqual(result["status"], "pending")
        args = self.api.enqueue_job.call_args.args
        self.assertEqual(args[:3], ("dub", "test-media", "test-job"))
        self.assertNotIn("dub_reviews", args[3])
        with self.assertRaises(HTTPError):
            await self.api.resume("test-media", self.action, self.db)
        self.assertEqual(self.api.enqueue_job.await_count, 1)

    async def test_resume_queue_failure_preserves_approvals(self):
        self.ready()
        self.record["state"] = "approved"
        self.api.enqueue_job.side_effect = RuntimeError("offline")
        with self.assertRaises(HTTPError):
            await self.api.resume("test-media", self.action, self.db)
        self.assertEqual(self.job.status, "needs_review")
        self.assertEqual(self.job.params["dub_reviews"][self.key]["state"], "approved")

    async def test_resume_rejects_unapproved_passages(self):
        with self.assertRaises(HTTPError):
            await self.api.resume("test-media", self.action, self.db)
        self.api.enqueue_job.assert_not_called()

    async def test_delivery_cache_expiry_does_not_erase_approval(self):
        self.record["state"] = "approved"
        result = await self.api.resume("test-media", self.action, self.db)
        self.assertEqual(result["status"], "pending")

    async def test_delivery_key_is_namespaced_and_validated(self):
        with self.assertRaises(HTTPError):
            self.api.delivery_key("../../outside", "../../outside", 1)
        key = self.api.delivery_key("../../outside", self.key, 1)
        self.assertNotIn("../", key)
        self.assertTrue(key.startswith("dub:preview:"))


class PreviewWorkerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.key = "b" * 32
        ref = Path(self.tmp.name) / "reference.wav"
        ref.write_bytes(b"reference")
        self.record = {"key": self.key, "revision": 1, "state": "preview_pending",
            "preview_token": "token", "text": "Hola", "engine": "xtts-clone",
            "voice": {"paths": [str(ref)], "files": [[str(ref), os.path.getmtime(ref)]],
                      "preset": "warm", "settings": {"speed": .7, "temperature": .65}},
            "sample_rate": 24000, "start": 1, "end": 4}
        self.params = {"target_language": "es", "dub_reviews": {self.key: self.record}}
        path = Path(__file__).resolve().parents[1] / "tasks/dub_passages.py"
        names = {"key_for", "preview_path", "delivery_key", "preview"}
        nodes = [n for n in ast.parse(path.read_text()).body if isinstance(n, ast.FunctionDef) and n.name in names]
        for n in nodes:
            n.decorator_list = []
        self.worker = types.ModuleType("passage_worker")
        self.db = Mock()
        self.db.execute.return_value.scalar.return_value = "needs_review"
        self.cache = Mock()
        self.worker.__dict__.update(json=json, hashlib=hashlib, os=os, tempfile=tempfile,
            DUBS_DIR=self.tmp.name, get_session=lambda: self.db, text=lambda sql: sql,
            celery_app=types.SimpleNamespace(backend=types.SimpleNamespace(client=self.cache)))
        exec(compile(ast.Module(body=nodes, type_ignores=[]), str(path), "exec"), self.worker.__dict__)
        self.worker.read_params = lambda db, jid, lock=False: copy.deepcopy(self.params)
        def write(db, jid, params):
            self.params = copy.deepcopy(params)
        self.worker.write_params = write
        self.model = object()
        self.dub = types.ModuleType("tasks.dub")
        self.dub._resolve_dub_route = lambda language: {"xtts": language}
        self.dub._synthesize_xtts = Mock(return_value=(types.SimpleNamespace(size=24000), 24000))
        self.dub._resample = lambda audio, *args: audio
        self.dub._trim_dub_silence = lambda audio, *args: audio
        self.dub._fit_dub_clip = Mock(side_effect=lambda audio, *args: (audio, 24000, False))
        self.dub._write_wav = lambda path, audio, rate: Path(path).write_bytes(b"RIFF-preview")
        package = types.ModuleType("tasks")
        package.dub = self.dub
        voice = types.ModuleType("tasks.voice")
        voice._load_xtts = lambda: self.model
        self.modules = patch.dict(sys.modules, {"tasks": package, "tasks.dub": self.dub, "tasks.voice": voice})
        self.modules.start()
        self.addCleanup(self.modules.stop)

    def run_preview(self):
        return self.worker.preview(None, "media", "job", self.key, 1, "token")

    def test_preview_pins_clone_reference_preset_and_natural_speed(self):
        self.run_preview()
        args, kwargs = self.dub._synthesize_xtts.call_args
        self.assertIs(args[0], self.model)
        self.assertEqual(args[3], self.record["voice"]["paths"])
        self.assertEqual(kwargs, {"preset": "warm", "settings": {"speed": 1.0, "temperature": .65}})
        r = self.params["dub_reviews"][self.key]
        self.assertEqual((r["state"], r["preview_revision"]), ("preview_ready", 1))
        self.assertEqual(r["preview_sha256"], hashlib.sha256(b"RIFF-preview").hexdigest())
        self.assertEqual(self.cache.set.call_args.kwargs["ex"], 86400)
        self.assertEqual(self.dub._fit_dub_clip.call_args.args[2:6], (1, 4, 4, 24000))
        self.run_preview()
        self.assertEqual(self.dub._synthesize_xtts.call_count, 1)

    def test_changed_voice_reference_requires_review_not_fallback(self):
        self.params["dub_reviews"][self.key]["voice"]["files"][0][1] += 1
        with self.assertRaisesRegex(RuntimeError, "Voice reference changed"):
            self.run_preview()
        self.assertEqual(self.params["dub_reviews"][self.key]["state"], "preview_error")
        self.dub._synthesize_xtts.assert_not_called()
        self.cache.set.assert_not_called()

    def test_late_preview_cannot_replace_a_newer_edit(self):
        def synth(*args, **kwargs):
            self.params["dub_reviews"][self.key].update(revision=2, preview_token=None, state="blocked")
            return types.SimpleNamespace(size=24000), 24000
        self.dub._synthesize_xtts.side_effect = synth
        self.assertIn("skipped", self.run_preview())
        self.assertEqual(self.params["dub_reviews"][self.key]["revision"], 2)
        self.cache.set.assert_not_called()
        self.assertFalse(Path(self.worker.preview_path("job", self.key, 1)).exists())

    def test_cancelled_job_cannot_start_a_preview(self):
        self.db.execute.return_value.scalar.return_value = "cancelled"
        self.assertIn("skipped", self.run_preview())
        self.dub._synthesize_xtts.assert_not_called()


if __name__ == "__main__":
    unittest.main()
