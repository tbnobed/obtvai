import sys
import types
import tempfile
from pathlib import Path
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from test_library_search_scope import Database
from app.routers.search import semantic_search, _finish_search
from app.schemas import SearchQuery, SearchResultOut
from app.search_relevance import has_literal, allows_related, related_is_useful
from app.search_previews import attach_moment_previews


class RelevanceTests(unittest.IsolatedAsyncioTestCase):
    def test_word_names_and_related_floor(self):
        self.assertTrue(has_literal("Here is Obed.", "Obed"))
        self.assertFalse(has_literal("obedience", "Obed"))
        self.assertFalse(has_literal("you", "Obed"))
        self.assertFalse(allows_related("Obed"))
        self.assertFalse(allows_related("Rick Warren"))
        self.assertTrue(allows_related("helping families in need"))
        self.assertFalse(related_is_useful(.95, "you"))
        self.assertFalse(related_is_useful(.59, "helping families with food"))
        self.assertTrue(related_is_useful(.8, "helping families with food"))

    async def test_short_name_cannot_admit_vector_neighbors(self):
        db = Database()
        emb = types.ModuleType("app.services.embedding")
        emb.get_text_embedding = AsyncMock()
        emb.get_clip_text_embedding = AsyncMock()
        vectors = types.ModuleType("app.services.qdrant_client")
        vectors.search_vectors = AsyncMock()
        with patch.dict(sys.modules, {"app.services.embedding": emb, "app.services.qdrant_client": vectors}):
            response = await semantic_search(SearchQuery(query="Obed", search_type="transcript"), db)
        self.assertEqual(response.results, [])
        emb.get_text_embedding.assert_not_awaited()
        vectors.search_vectors.assert_not_awaited()
        sql = db.statements[0].compile()
        self.assertIn("~*", str(sql))
        self.assertIn(r"\mObed\M", sql.params.values())

    async def test_related_is_labeled_and_literal_outage_independent(self):
        asset = SimpleNamespace(id="a", filename="test.mov", thumbnail_url="bars.jpg")
        seg = SimpleNamespace(id="s", text="providing food and shelter", start_time=3, end_time=5)
        class RelatedDB(Database):
            async def execute(self, statement):
                if "transcript_segments.text ~*" in str(statement):
                    from test_library_search_scope import Rows
                    return Rows()
                return await super().execute(statement)
        emb = types.ModuleType("app.services.embedding")
        emb.get_text_embedding = AsyncMock(return_value=[1])
        emb.get_clip_text_embedding = AsyncMock()
        vectors = types.ModuleType("app.services.qdrant_client")
        vectors.search_vectors = AsyncMock(return_value=[SimpleNamespace(payload={"segment_id": "s"}, score=.85)])
        with patch.dict(sys.modules, {"app.services.embedding": emb, "app.services.qdrant_client": vectors}):
            response = await semantic_search(SearchQuery(query="helping families in need", search_type="transcript"), RelatedDB(asset, seg))
        self.assertEqual(response.results[0].match_type, "transcript_related")
        self.assertIsNone(response.results[0].thumbnail_url)

    async def test_scene_previews_do_not_reuse_poster(self):
        results = [SearchResultOut(media_id="a", filename="test.mov", start_time=42,
                                  end_time=45, score=1, match_type="transcript",
                                  thumbnail_url="bars.jpg")]
        db = SimpleNamespace(execute=AsyncMock(return_value=SimpleNamespace(all=lambda: [(0, "black.jpg"), (0, "scene42.jpg")])))
        with patch("app.search_previews.is_test_pattern", return_value=False), \
                patch("app.search_previews.os.path.isfile", return_value=True):
            await attach_moment_previews(db, results, lambda name: name == "black.jpg")
        self.assertEqual(results[0].thumbnail_url, "scene42.jpg")
        sql = str(db.execute.call_args.args[0])
        self.assertIn("JOIN LATERAL", sql)
        self.assertIn("LIMIT 3", sql)
        self.assertIn("start_time <= m.end_time", sql)

    def test_broadcast_bars_are_not_scene_previews(self):
        import numpy as np
        from PIL import Image
        from app.search_previews import is_test_pattern, settings
        with tempfile.TemporaryDirectory() as root:
            bars = np.zeros((64, 64, 3), dtype=np.uint8)
            colors = [(180, 180, 180), (180, 180, 0), (0, 180, 180),
                      (0, 180, 0), (180, 0, 180), (180, 0, 0), (0, 0, 180), (30, 30, 30)]
            for i, color in enumerate(colors):
                bars[:, i * 8:(i + 1) * 8] = color
            Image.fromarray(bars).save(Path(root) / "bars.png")
            noise = np.random.default_rng(1).integers(0, 256, size=(64, 64, 3), dtype=np.uint8)
            Image.fromarray(noise).save(Path(root) / "scene.png")
            with patch.object(settings, "thumbnails_dir", root):
                self.assertTrue(is_test_pattern("bars.png"))
                self.assertFalse(is_test_pattern("scene.png"))
                self.assertFalse(is_test_pattern("missing.png"))

    async def test_direct_matches_cannot_be_displaced_by_visual_reservation(self):
        results = [
            SearchResultOut(media_id=str(i), filename="x", start_time=1, end_time=2,
                            score=score, match_type=kind)
            for i, (kind, score) in enumerate([("visual", 1), ("transcript_related", .85), ("transcript", 1)])
        ]
        response = await _finish_search(SearchQuery(query="a long query"), Database(), results, 0, 1)
        self.assertEqual(response.results[0].match_type, "transcript")
