"""No runtime given: no length is required. Moments requests list validated moments; cut requests save a cut of any length."""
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

    def test_no_target_saves_cut_of_any_length(self):
        p = project()
        t = sa.Turn("p1", "a1", db=None)
        clips = [{"asset_id": "HD-A", "in_s": 10, "out_s": 40}, {"asset_id": "HD-B", "in_s": 10, "out_s": 25}]
        with patch.object(sa, "refresh_sources_adapter", AsyncMock()), \
             patch.object(sa, "save_cut_version_adapter", AsyncMock(return_value=3)) as save:
            content, is_err = asyncio.run(sa.run_tool(t, p, "save_cut", {"clips": clips, "summary": "s"}))
        self.assertFalse(is_err, content)
        save.assert_called_once()
        self.assertIn("45.0s", content)
        names = [x["name"] for x in sa.NO_TARGET_TOOLS]
        self.assertIn("list_moments", names)
        self.assertIn("save_cut", names)

    def test_target_still_enforces_length(self):
        _, errors = sa.validate_cut(project(120), [{"asset_id": "HD-A", "in_s": 10, "out_s": 40}])
        self.assertTrue(any("target is 120.0s" in e for e in errors))

    def test_no_length_refusal_gets_one_reminder(self):
        p = project()

        class Resp:
            def __init__(self, content):
                self.content = content
        refuse = SimpleNamespace(type="text", text="Set a target runtime first.")
        tool = SimpleNamespace(type="tool_use", id="u1", name="save_cut",
                               input={"clips": [{"asset_id": "HD-A", "in_s": 10, "out_s": 40}], "summary": "s"})
        done = SimpleNamespace(type="text", text="Built a 30-second cut.")
        client = SimpleNamespace(messages=SimpleNamespace(create=AsyncMock(side_effect=[Resp([refuse]), Resp([tool]), Resp([done])])))
        t = sa.Turn("p1", "a1", db=None)
        finish = AsyncMock()
        with patch.object(sa, "load_project_adapter", AsyncMock(return_value=p)), \
             patch.object(sa, "refresh_sources_adapter", AsyncMock()), \
             patch.object(sa, "save_cut_version_adapter", AsyncMock(return_value=4)), \
             patch.object(sa, "_anthropic", return_value=client), \
             patch("app.routers.project_chat._finish", finish):
            async def go():
                t.saved_version = None
                return [e async for e in sa._steps(t, "place these moments in a cut", [], deadline=1e18)]
            asyncio.run(go())
        reply = finish.call_args.args[2]
        self.assertEqual(reply, "Built a 30-second cut.")
        self.assertNotIn("how long", reply.lower())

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
        self.assertNotIn("how long", reply.lower())
        self.assertIsNone(finish.call_args.args[3])
        self.assertTrue(any("event: message" in e for e in events))
        kwargs = client.messages.create.call_args_list[0].kwargs
        self.assertIn("list_moments", [x["name"] for x in kwargs["tools"]])


if __name__ == "__main__":
    unittest.main()
