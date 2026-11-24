import unittest
from unittest.mock import AsyncMock, patch
from app.schemas import AICitationOut
from app.search_previews import attach_citation_previews

class Previews(unittest.IsolatedAsyncioTestCase):
    def citation(self,start=42,end=47):
        return AICitationOut(media_id="a",filename="a",start_time=start,end_time=end)

    async def test_timed_only_and_historical_refresh(self):
        from unittest.mock import MagicMock
        db=MagicMock()
        db.begin_nested.return_value.__aenter__=AsyncMock()
        db.begin_nested.return_value.__aexit__=AsyncMock(return_value=False)
        timed=self.citation();timed.thumbnail_url="old-poster.jpg"
        metadata=self.citation(0,0)
        async def enrich(db,rows,check):
            self.assertEqual(len(rows),1)
            self.assertEqual(rows[0].start_time,42)
            rows[0].thumbnail_url="scene-42.jpg"
        with patch("app.search_previews.attach_moment_previews",side_effect=enrich):
            await attach_citation_previews(db,[timed,metadata])
        self.assertEqual(timed.thumbnail_url,"scene-42.jpg")
        self.assertIsNone(metadata.thumbnail_url)

    async def test_failure_leaves_answer_available(self):
        from unittest.mock import MagicMock
        db=MagicMock()
        db.begin_nested.return_value.__aenter__=AsyncMock()
        db.begin_nested.return_value.__aexit__=AsyncMock(return_value=False)
        c=self.citation()
        with patch("app.search_previews.attach_moment_previews",side_effect=RuntimeError("unavailable")):
            await attach_citation_previews(db,[c])
        self.assertIsNone(c.thumbnail_url)
