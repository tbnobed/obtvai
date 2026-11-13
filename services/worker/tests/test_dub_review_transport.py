"""Review reasoning is opt-in; duplicated transport implementations stay equal."""
import importlib.util
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import MagicMock, Mock, patch

WORKER = Path(__file__).resolve().parents[1]


class ReviewTransportTests(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location("review_transport", WORKER / "tasks/llm_remote.py")
        self.mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.mod)

    def call(self, thinking=False, finish="stop"):
        response = Mock()
        response.json.return_value = {"choices": [
            {"message": {"content": '{"equivalent":true}'}, "finish_reason": finish}
        ]}
        client = Mock()
        client.post.return_value = response
        httpx = types.ModuleType("httpx")
        httpx.HTTPError = type("HTTPError", (Exception,), {})
        httpx.Timeout = Mock()
        httpx.Client = MagicMock()
        httpx.Client.return_value.__enter__.return_value = client
        with patch.dict(sys.modules, {"httpx": httpx}), \
             patch.object(self.mod, "_resolve_model", return_value="Qwen/Qwen3-32B-AWQ"):
            self.mod.remote_chat([{"role": "user", "content": "test"}],
                                 response_format={"type": "json_object"}, thinking=thinking)
        return client.post.call_args.kwargs["json"]

    def test_default_preserves_existing_non_reasoning_behavior(self):
        p = self.call()
        self.assertEqual(p["chat_template_kwargs"], {"enable_thinking": False})
        self.assertEqual(p["temperature"], 0)

    def test_review_reasoning_is_explicit_with_supported_sampling(self):
        p = self.call(thinking=True)
        self.assertTrue(p["chat_template_kwargs"]["enable_thinking"])
        self.assertEqual(p["temperature"], 0.6)
        self.assertEqual(p["top_p"], 0.95)
        self.assertEqual(p["response_format"], {"type": "json_object"})

    def test_reasoning_truncation_still_fails_closed(self):
        with self.assertRaisesRegex(RuntimeError, "truncated"):
            self.call(thinking=True, finish="length")

    def test_api_and_worker_transport_copies_match(self):
        self.assertEqual((WORKER / "tasks/llm_remote.py").read_bytes(),
                         (WORKER.parent / "api/app/services/llm_remote.py").read_bytes())


if __name__ == "__main__":
    unittest.main()
