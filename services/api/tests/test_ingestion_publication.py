"""Exercise the real API publisher without sending production tasks."""
import os
import unittest
from unittest.mock import patch

from app.worker_client import enqueue_job


class IngestionPublicationTests(unittest.IsolatedAsyncioTestCase):
    async def test_automatic_stages_use_bulk_queue_with_unchanged_payload(self):
        with patch.dict(os.environ, {"INGEST_GPU_QUEUE": "gpu-ingest",
                                    "INTERACTIVE_GPU_QUEUE": "gpu-interactive"}), \
                patch("app.worker_client.run_in_threadpool") as send:
            for stage in ("transcribe", "diarize", "visual_embed", "face_detect",
                          "florence_caption"):
                await enqueue_job(stage, "asset", "job")
                self.assertEqual(send.call_args.kwargs["queue"], "gpu-ingest")
                self.assertEqual(send.call_args.kwargs["kwargs"],
                                 {"media_id": "asset", "job_id": "job"})
                self.assertNotIn("interactive", send.call_args.kwargs["kwargs"])

    async def test_explicit_editor_stages_and_dubbing_remain_interactive(self):
        with patch.dict(os.environ, {"INGEST_GPU_QUEUE": "gpu-ingest",
                                    "INTERACTIVE_GPU_QUEUE": "gpu-interactive"}), \
                patch("app.worker_client.run_in_threadpool") as send:
            for stage in ("transcribe", "diarize", "visual_embed", "face_detect",
                          "florence_caption"):
                await enqueue_job(stage, "asset", "job", interactive=True)
                self.assertEqual(send.call_args.kwargs["queue"], "gpu-interactive")
            await enqueue_job("dub", "asset", "dub-job",
                              {"target_language": "es", "use_cloned_voices": True})
            self.assertEqual(send.call_args.kwargs["queue"], "gpu-interactive")
            self.assertEqual(send.call_args.kwargs["kwargs"]["target_language"], "es")

    async def test_invalid_bulk_route_fails_without_publishing(self):
        with patch.dict(os.environ, {"INGEST_GPU_QUEUE": " "}), \
                patch("app.worker_client.run_in_threadpool") as send:
            with self.assertRaises(ValueError):
                await enqueue_job("diarize", "asset", "job")
            send.assert_not_awaited()
