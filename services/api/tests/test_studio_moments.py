"""No runtime given: the Claude assistant lists validated moments and never edits the cut."""
import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from app import studio_assistant as sa


def project(target=None):
    lines = [sa.Line(0, 10, "Host", "Welcome to the program."),
             sa.Line(10, 25, "Guest", "I was lost until faith found me."),
             sa.Line(25, 40, "Guest", "That night everything changed for my family."),
             sa.Line(40, 60, "Host", "Call 1-800 now.")]
    p = sa.Project("p1", "Vision Bible", target,
                   [sa.PoolAsset("HD-A", "HD-A.mp4", 60, 0, 60, lines),
                    sa.PoolAsset("HD-B", "HD-B.mp4", 60, 0, 60, lines)])
    p.media_ids = {"HD-A": "m-a", "HD-B": "m-b"}
    return p


class MomentsTests(unittest.TestCase):
    def test_moments_snap_and_format(self):
        p = project()
        moments, errors = sa.validate_moments(p, [{"asset_id": "HD-A", "in_s": 11, "out_s": 39, "why": "Personal turning point."}])
        self.assertEqual(errors, [])
        c, why = moments[0]
        self.assertEqual((c.in_s, c.out_s), (10, 40))
        text = sa.format_moments(p, moments)
        self.assertIn("**HD-A** 0:00:10–0:00:40 (30s)", text)
        self.assertIn("I was lost until faith found me.", text)
        self.assertIn("Personal turning point.", text)

    def test_moments_enforce_source_rules(self):
        p = project()
        p.downvoted["HD-A"] = [(12, 14)]
        p.ineligible["HD-B"] = "original air date 2024-01-01 is not in 2026"
        _, errors = sa.validate_moments(p, [
            {"asset_id": "HD-A", "in_s": 10, "out_s": 25, "why": "x"},
            {"asset_id": "HD-B", "in_s": 10, "out_s": 25, "why": "x"},
            {"asset_id": "HD-Z", "in_s": 0, "out_s": 5, "why": "x"},
        ])
        self.assertEqual(len(errors), 3)
        self.assertIn("downvoted", errors[0])
        self.assertIn("requirements", errors[1])
        self.assertIn("not in the media pool", errors[2])

    def test_no_target_blocks_save_cut_and_offers_list_moments(self):
        p = project()
        t = sa.Turn("p1", "a1", db=None)
        content, is_err = asyncio.run(sa.run_tool(t, p, "save_cut", {"clips": [], "summary": ""}))
        self.assertTrue(is_err)
        self.assertIn("list_moments", content)
        names = [x["name"] for x in sa.MOMENTS_TOOLS]
        self.assertIn("list_moments", names)
        self.assertNotIn("save_cut", names)

    def test_list_moments_tool_records_text_without_saving(self):
        p = project()
        t = sa.Turn("p1", "a1", db=None)
        with patch.object(sa, "refresh_sources_adapter", AsyncMock()), \
             patch.object(sa, "save_cut_version_adapter", AsyncMock()) as save:
            content, is_err = asyncio.run(sa.run_tool(t, p, "list_moments", {"moments": [
                {"asset_id": "HD-B", "in_s": 25, "out_s": 40, "why": "Strong family payoff."}]}))
        self.assertFalse(is_err)
        save.assert_not_called()
        self.assertIsNone(t.saved_version)
        self.assertIn("HD-B", t.moments_text)

    def test_context_states_no_target(self):
        text = sa.project_context(project(), inline=False)[0]["text"]
        self.assertIn("Target duration: none set", text)
        self.assertIn("Target duration: 0:01:00.00", sa.project_context(project(60), inline=False)[0]["text"])

    def test_final_reply_combines_summary_and_list(self):
        p = project()

        class Resp:
            def __init__(self, content):
                self.content = content
        tool = SimpleNamespace(type="tool_use", id="u1", name="list_moments",
                               input={"moments": [{"asset_id": "HD-A", "in_s": 10, "out_s": 40, "why": "Hook."}]})
        final = SimpleNamespace(type="text", text="I looked for personal testimony with emotional payoff.")
        client = SimpleNamespace(messages=SimpleNamespace(create=AsyncMock(side_effect=[Resp([tool]), Resp([final])])))
        t = sa.Turn("p1", "a1", db=None)
        finish = AsyncMock()
        with patch.object(sa, "load_project_adapter", AsyncMock(return_value=p)), \
             patch.object(sa, "refresh_sources_adapter", AsyncMock()), \
             patch.object(sa, "_anthropic", return_value=client), \
             patch("app.routers.project_chat._finish", finish):
            async def go():
                return [e async for e in sa._steps(t, "find engaging moments", [], deadline=1e18)]
            events = asyncio.run(go())
        reply = finish.call_args.args[2]
        self.assertTrue(reply.startswith("I looked for personal testimony"))
        self.assertIn("**HD-A** 0:00:10–0:00:40", reply)
        self.assertIn("The cut was not changed.", reply)
        self.assertIsNone(finish.call_args.args[3])
        self.assertTrue(any("event: message" in e for e in events))
        kwargs = client.messages.create.call_args_list[0].kwargs
        self.assertNotIn("save_cut", [x["name"] for x in kwargs["tools"]])


if __name__ == "__main__":
    unittest.main()
