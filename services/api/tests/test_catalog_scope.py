import csv
import importlib.util
import tempfile
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "catalog_scope", Path(__file__).parents[1] / "app/catalog_scope.py")
scope = importlib.util.module_from_spec(spec)
spec.loader.exec_module(scope)


class ScopeTests(unittest.TestCase):
    def load(self, rows):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "scope.csv"
            with path.open("w", newline="") as f:
                writer = csv.writer(f)
                writer.writerow(["curator_asset_id", "original_air_date"])
                writer.writerows(rows)
            scope.load_scope.cache_clear()
            return scope.load_scope(str(path))

    def test_chronological_not_input_order(self):
        self.assertEqual(self.load([
            ("new", "2026-02-01T00:00:00-08:00"),
            ("b", "2026-01-01T00:00:00-08:00"),
            ("a", "2026-01-01T00:00:00-08:00"),
        ]), ("a", "b", "new"))

    def test_invalid_scope_fails_closed(self):
        for rows in [
            [], [("a", "2025-12-01T00:00:00-08:00")],
            [("a", "2026-01-01")], [("", "2026-01-01T00:00:00-08:00")],
            [("a", "2026-01-01T00:00:00-08:00")] * 2,
            [("a", "2026-01-01T00:00:00+00:00")],
        ]:
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                self.load(rows)
