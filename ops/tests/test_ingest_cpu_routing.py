import runpy
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


class CpuPublicationTests(unittest.TestCase):
    def test_annotations_override_legacy_gpu_decorators_and_preserve_other_routes(self):
        app = SimpleNamespace(conf=SimpleNamespace(
            task_annotations={"unrelated.task": {"rate_limit": "1/m"}}))
        with patch.dict(sys.modules, {"app": SimpleNamespace(celery_app=app)}):
            module = runpy.run_path(str(Path(__file__).resolve().parents[1] / "ingest_cpu_app.py"))
        annotations = app.conf.task_annotations
        for name in module["INGEST_GPU_TASKS"]:
            self.assertEqual(annotations[name]["queue"], "gpu-ingest")
        for name in module["INGEST_CPU_TASKS"]:
            self.assertEqual(annotations[name]["queue"], "cpu-ingest")
        self.assertEqual(annotations["unrelated.task"], {"rate_limit": "1/m"})
        self.assertNotIn("tasks.dub.generate_dub", annotations)
        self.assertNotIn("tasks.identify.identify_people", annotations)


if __name__ == "__main__":
    unittest.main()
