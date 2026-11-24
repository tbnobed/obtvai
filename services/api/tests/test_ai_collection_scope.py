import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from fastapi import HTTPException
from test_ai_air_dates import AsyncDbAdapter
from app.models import MediaAsset, TranscriptSegment, AIConversation, AIMessage, EditorialRecord
from app.schemas import AIQuestion
from app.routers import ai
from app.services import archive_scope, archive_memory


class CollectionScopeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        for table in (MediaAsset, TranscriptSegment, AIConversation, AIMessage, EditorialRecord):
            table.__table__.create(self.engine)
        self.session = sessionmaker(self.engine, expire_on_commit=False)()
        self.db = AsyncDbAdapter(self.session)
        self.request = SimpleNamespace(state=SimpleNamespace(user=SimpleNamespace(id="editor",role="editor")))
        for mid in ("inside", "outside"):
            self.session.add(MediaAsset(id=mid, filename=mid, duration_seconds=3600, synopsis="family",
                                        curator_original_air_date=datetime(2025,7,1)))
            self.session.add(TranscriptSegment(id=mid, media_id=mid, text="family faith", start_time=10,end_time=20))
        self.session.add(EditorialRecord(id="praise",kind="collection",owner_id="editor",
            data={"kind":"manual","items":[{"media_id":"inside"}],"visibility":"private"}))
        self.session.commit()

    def tearDown(self):
        self.session.close()
        self.engine.dispose()

    async def test_date_answer_persists_scope_and_followup_cannot_widen(self):
        first = await ai.ask_ai(AIQuestion(question="show me everything aired in July 2025",collection_id="praise"),self.db,self.request)
        self.assertEqual([c.media_id for c in first.citations],["inside"])
        second = await ai.ask_ai(AIQuestion(question="show me everything aired in 2025",conversation_id=first.conversation_id),self.db,self.request)
        self.assertEqual([c.media_id for c in second.citations],["inside"])
        history=await ai._conversation_history(self.db,first.conversation_id,allowed_ids={"inside"})
        self.assertEqual(len(history),4)
        with self.assertRaises(HTTPException) as raised:
            await ai.ask_ai(AIQuestion(question="find faith",conversation_id=first.conversation_id,collection_id="other"),self.db,self.request)
        self.assertEqual(raised.exception.status_code,409)

    async def test_empty_and_private_fail_closed(self):
        row=self.session.get(EditorialRecord,"praise")
        row.data={**row.data,"items":[]}
        self.session.commit()
        with patch.object(ai,"_route_turn",side_effect=AssertionError("must not retrieve")):
            answer=await ai.ask_ai(AIQuestion(question="find family",collection_id="praise"),self.db,self.request)
        self.assertEqual(answer.citations,[])
        self.assertIn("no assets",answer.answer)
        stranger=SimpleNamespace(state=SimpleNamespace(user=SimpleNamespace(id="stranger",role="viewer")))
        with self.assertRaises(HTTPException) as raised:
            await archive_scope.resolve(self.db,stranger,{"collection_id":"praise"})
        self.assertEqual(raised.exception.status_code,404)

    async def test_count_keyword_metadata_and_overview_are_scoped(self):
        result=await ai.ask_ai(AIQuestion(question="how many assets in this collection?",collection_id="praise"),self.db,self.request)
        self.assertIn("contains 1 assets",result.answer)
        self.assertEqual(await archive_memory.exact_mentions(self.db,"faith",None,media_ids=["inside"]),1)
        self.assertEqual(await archive_memory.exact_mentions(self.db,"faith",None,media_ids=[]),0)
        self.assertEqual([a.id for _,a in await ai._keyword_segments(self.db,"family",None,media_ids=["inside"])],["inside"])
        self.assertEqual([a.id for a in await ai._structured_assets(self.db,"find videos about family",media_ids=["inside"])],["inside"])
        summary=await archive_scope.overview(self.db,["inside"])
        self.assertIn("1 assets",summary)
        self.assertIn("1.0 hours",summary)

    async def test_retrieval_branches_and_followup_use_current_membership(self):
        with patch.object(ai,"_route_turn",AsyncMock(return_value=("search","find family"))), \
             patch.object(ai,"_standalone_question",AsyncMock(return_value="find family")), \
             patch("app.services.embedding.get_text_embedding",AsyncMock(return_value=[1.])), \
             patch("app.services.qdrant_client.search_vectors",AsyncMock(return_value=[])) as vector, \
             patch("app.services.archive_memory.hierarchical_segments",AsyncMock(return_value=[])) as summaries, \
             patch("app.routers.project_chat._visual_segments",AsyncMock(return_value=[
                 ("family","outside","outside",[[1,5]]),("family","inside","inside",[[10,20]])])) as visual, \
             patch.object(ai,"_run_qa",AsyncMock(return_value=("Scoped answer",[]))) as qa:
            result=await ai.ask_ai(AIQuestion(question="find family",collection_id="praise"),self.db,self.request)
            self.assertEqual(vector.call_args.kwargs["media_ids"],["inside"])
            self.assertEqual(summaries.call_args.kwargs["media_ids"],["inside"])
            self.assertEqual(visual.call_args.args[1],["inside"])
            self.assertTrue(qa.call_args.kwargs["scoped"])
            self.assertEqual([c.media_id for c in qa.call_args.kwargs["visual_citations"]],["inside"])
            self.assertEqual([a.id for _,a in qa.call_args.args[1]],["inside"])
            await ai.ask_ai(AIQuestion(question="find more family",conversation_id=result.conversation_id),self.db,self.request)
            self.assertTrue(qa.call_args.kwargs["history"])

    async def test_project_visual_lookup_does_not_escape_collection(self):
        with patch("app.routers.project_chat._visual_segments",AsyncMock(return_value=[
                 ("family","outside","outside",[[1,5]]),("family","inside","inside",[[10,20]])])) as visual, \
             patch("app.services.llm.generate_response",AsyncMock(return_value='{"create": false}')) as llm:
            await ai._maybe_create_project(self.db,"make a project","family",[],[],media_ids=["inside"])
            self.assertEqual(visual.call_args.args[1],["inside"])
            self.assertNotIn("[outside]",llm.call_args.args[0])
            self.assertIn("[inside]",llm.call_args.args[0])

    async def test_removed_asset_invalidates_old_answer_context(self):
        first=await ai.ask_ai(AIQuestion(question="show everything aired in 2025",collection_id="praise"),self.db,self.request)
        self.assertTrue(await ai._conversation_history(self.db,first.conversation_id,allowed_ids={"inside"}))
        self.assertEqual(await ai._conversation_history(self.db,first.conversation_id,allowed_ids={"outside"}),[])
