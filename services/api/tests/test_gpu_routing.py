import importlib.util
import os
from pathlib import Path
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location(
    "gpu_routing", Path(__file__).parents[1] / "app" / "gpu_routing.py"
)
routing = importlib.util.module_from_spec(spec)
spec.loader.exec_module(routing)


class GpuRoutingTests(unittest.TestCase):
    def test_default_preserves_existing_routes(self):
        with patch.dict(os.environ, {}, clear=True):
            for task in routing.INTERACTIVE_TASKS:
                self.assertEqual(routing.publication_queue("gpu", task), "gpu")

    def test_only_interactive_tasks_move(self):
        with patch.dict(os.environ, {"INTERACTIVE_GPU_QUEUE": "gpu-interactive"}):
            for task in routing.INTERACTIVE_TASKS:
                self.assertEqual(routing.publication_queue("gpu", task), "gpu-interactive")
            for task in ("tasks.transcribe.transcribe_audio", "tasks.analyze.analyze_media"):
                self.assertEqual(routing.publication_queue("gpu", task), "gpu")
            self.assertEqual(routing.publication_queue("graphics", "tasks.graphics.generate"), "graphics")

    def test_empty_configuration_fails_explicitly(self):
        with patch.dict(os.environ, {"INTERACTIVE_GPU_QUEUE": " "}):
            with self.assertRaises(ValueError):
                routing.publication_queue("gpu", "tasks.dub.generate_dub")

    def test_all_automatic_gpu_stages_use_bulk_queue(self):
        with patch.dict(os.environ, {"INGEST_GPU_QUEUE": "gpu-ingest",
                                    "INTERACTIVE_GPU_QUEUE": "gpu-interactive"}):
            for task in routing.INGEST_TASKS:
                with self.subTest(task=task):
                    self.assertEqual(routing.publication_queue("gpu", task), "gpu-ingest")
                    self.assertEqual(routing.publication_queue("gpu", task, interactive=True),
                                     "gpu-interactive")
            for task in routing.INTERACTIVE_TASKS:
                self.assertEqual(routing.publication_queue("gpu", task), "gpu-interactive")
            self.assertEqual(routing.publication_queue("gpu", "tasks.analyze.analyze_media"), "gpu")

    def test_bulk_queue_is_opt_in_and_cannot_be_blank(self):
        with patch.dict(os.environ, {}, clear=True):
            for task in routing.INGEST_TASKS:
                self.assertEqual(routing.publication_queue("gpu", task), "gpu")
        with patch.dict(os.environ, {"INGEST_GPU_QUEUE": " "}):
            for task in routing.INGEST_TASKS:
                with self.assertRaises(ValueError):
                    routing.publication_queue("gpu", task)

    def test_publisher_and_worker_stage_lists_match(self):
        import ast
        root = Path(__file__).resolve().parents[3]
        for filename, constant in (("ops/ingest_cpu_app.py", "INGEST_GPU_TASKS"),
                                   ("ops/gpu_offhours.py", "INGEST_TASKS")):
            tree = ast.parse((root / filename).read_text())
            assigned = next(node.value for node in tree.body
                            if isinstance(node, ast.Assign)
                            and any(isinstance(t, ast.Name) and t.id == constant
                                    for t in node.targets))
            self.assertEqual(set(ast.literal_eval(assigned)), routing.INGEST_TASKS, filename)


if __name__ == "__main__":
    unittest.main()
