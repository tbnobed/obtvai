import asyncio
import json
import re
import unittest
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from app.services.editorial_review import (
    enrich_clips, reduce_candidates, review_section, review_sources, sections, verify_cut, visual_requested,
)


class Rows:
    def __init__(self, values=()):
        self.values = list(values)
    def mappings(self):
        return self
    def all(self):
        return self.values
    def first(self):
        return self.values[0] if self.values else None
    def scalar_one_or_none(self):
        return self.first()
    def scalars(self):
        return self


class Database:
    def __init__(self, cues=None):
        self.cues = cues if cues is not None else [
            dict(id=f"cue-{i}", start_time=i * 35., end_time=i * 35. + 10,
                 text=f"Complete thought number {i}. " + ("Meaningful dialogue. " * 8),
                 speaker="SPEAKER_00", emotion="warmth", sentiment=.5)
            for i in range(120)
        ]
        self.statements = []
        self.project = SimpleNamespace(id="project", name="Episode", description=None,
                                       target_runtime_seconds=60, media_ids=["source"], media_ranges={})
        self.scenes = [dict(start_time=0., end_time=5000., description="A speaker addresses the audience.")]
    async def execute(self, statement, params=None):
        sql = str(statement)
        self.statements.append(sql)
        if "FROM projects" in sql:
            return Rows([self.project])
        if "FROM project_chat_messages" in sql:
            if sql.startswith("SELECT project_chat_messages.content"):
                return Rows(["Make an inspiring one minute spoken reel."])
            return Rows()
        if "SELECT media_assets.filename, media_assets.synopsis" in sql:
            return Rows([("hour-program.mov", "A full-length program about hope.")])
        if "FROM media_assets" in sql:
            return Rows([dict(id="source", filename="hour-program.mov",
                              synopsis="A full-length program about hope.", duration_seconds=4200)])
        if "FROM transcript_segments" in sql:
            rows = [dict(c, names="Known Speaker") for c in self.cues]
            if params and "start" in params:
                rows = [c for c in rows if c["start_time"] < params["end"] and c["end_time"] > params["start"]]
            return Rows(rows)
        if "FROM scenes" in sql:
            return Rows(self.scenes)
        if "FROM person_appearances" in sql:
            return Rows([dict(speaker_label="SPEAKER_00", names="Known Speaker")])
        return Rows()
    async def commit(self):
        pass
    async def flush(self):
        pass
    def add(self, value):
        pass


class Model:
    def __init__(self, mode="select"):
        self.prompts = []
        self.mode = mode
    async def __call__(self, prompt, system="", **kwargs):
        self.prompts.append((prompt, system))
        if "Resolve the user's current editorial brief" in system:
            return json.dumps(dict(objective="An inspiring spoken reel", searches=["hope"],
                                   target_seconds=60, excluded_people=[], excluded_sources=[],
                                   air_year=None, edit_requested=True, rebuild=True))
        if system.startswith("You are a friendly"):
            return json.dumps(dict(mode="edit", searches=["hope"], notes="Find a personal spoken moment"))
        if system.startswith("You are a video editor assembling"):
            return json.dumps({"cut": [f"S{i}" for i in range(1, 7)]})
        data = json.loads(prompt)
        if "Consolidate ALL" in system:
            return '{"overview":"The full program develops a message of hope, ending in a personal payoff."}'
        if "Compare these previously reviewed" in system:
            return json.dumps({"keep": [c["id"] for c in data["candidates"]][-4:]})
        if "Verify each proposed clip" in system:
            return json.dumps({"approved": [c["id"] for c in data["clips"]]})
        chosen = data["cues"][-3:]
        moments = [] if self.mode == "empty" else [
            dict(first="invented" if self.mode == "invalid" else cue["id"],
                 last=cue["id"], reason="A complete personal statement with a payoff.")
            for cue in chosen]
        return json.dumps(dict(outline="The section develops a substantive thought.", moments=moments))


class ReviewTests(unittest.IsolatedAsyncioTestCase):
    async def test_one_minute_output_reviews_hour_plus_source_including_tail(self):
        db, model = Database(), Model()
        candidates, coverage, outlines = await review_sources(
            db, ["source"], {"objective": "A personal spoken reel"}, 60, model)
        inputs = [json.loads(p) for p, _ in model.prompts if '"cues":' in p]
        seen = [cue["start_time"] for part in inputs for cue in part["cues"]]
        self.assertEqual(seen, [c["start_time"] for c in db.cues])
        self.assertTrue(all(re.fullmatch(r"C\d+", c["id"]) for part in inputs for c in part["cues"]))
        self.assertGreater(len(inputs), 1)
        self.assertGreater(coverage[0]["last"], 3600)
        self.assertTrue(any(c["start_time"] > 3600 for c in candidates))
        self.assertIn("payoff", outlines[0]["overview"])
        self.assertIn("Known Speaker", inputs[0]["cues"][0]["speaker_name"])
        self.assertEqual(inputs[0]["cues"][0]["emotion"], "warmth")
        self.assertIn("addresses the audience", inputs[0]["scene_analysis"])

    async def test_all_selected_sources_are_reviewed(self):
        model = Model()
        _, coverage, _ = await review_sources(Database(), ["first", "second"],
                                              {"objective": "spoken hope"}, 60, model)
        self.assertEqual([c["media_id"] for c in coverage], ["first", "second"])

    async def test_empty_decisions_do_not_resurrect_search_matches(self):
        candidates, coverage, _ = await review_sources(
            Database(), ["source"], {"objective": "spoken reel"}, 60, Model("empty"))
        self.assertEqual(candidates, [])
        self.assertEqual(coverage[0]["cues"], 120)

    async def test_invented_cue_ids_fail_instead_of_creating_unreviewed_footage(self):
        with self.assertRaisesRegex(ValueError, "outside the reviewed section"):
            await review_sources(Database(), ["source"], {}, 60, Model("invalid"))

    async def test_bad_reference_retries_same_section_and_resolves_snapshot_ids(self):
        payload = dict(section=1, cues=[dict(id="real-a", text="A"), dict(id="real-b", text="B")],
                       previous_context_cues=[dict(id="previous", text="Before")],
                       following_context_cues=[dict(id="following", text="After")])
        calls = []
        async def generate(prompt, **kwargs):
            data = json.loads(prompt)
            calls.append(data)
            return json.dumps(dict(outline="A complete thought.", moments=[
                dict(first="invented" if len(calls) == 1 else "C2", last="C4", reason="Payoff")]))
        result = await review_section(payload, generate)
        self.assertEqual(result["moments"][0]["first"], "real-a")
        self.assertEqual(result["moments"][0]["last"], "following")
        self.assertEqual(calls[0]["cues"], calls[1]["cues"])
        self.assertEqual(calls[1]["selection_correction"]["allowed_first"], ["C2", "C3"])
        self.assertEqual(payload["cues"][0]["id"], "real-a")

    async def test_invalid_shapes_and_boundaries_have_bounded_retry(self):
        payload = dict(section=1, cues=[dict(id="a"), dict(id="b")],
                       previous_context_cues=[dict(id="before")], following_context_cues=[])
        for invalid in ("not json", {"outline": "x", "moments": [
                {"first": "C1", "last": "C3"}]},  # previous context cannot be selected
                {"outline": "x", "moments": [{"first": "C3", "last": "C2"}]},
                {"outline": "x", "moments": [{"first": [], "last": "C2"}]}):
            with self.subTest(invalid=invalid):
                model = AsyncMock(return_value=invalid if isinstance(invalid, str) else json.dumps(invalid))
                with self.assertRaises(ValueError):
                    await review_section(payload, model)
                self.assertEqual(model.await_count, 2)

    async def test_valid_empty_selection_does_not_retry_or_resurrect_content(self):
        model = AsyncMock(return_value='{"outline":"Nothing qualifies.","moments":[]}')
        result = await review_section(dict(section=1, cues=[dict(id="a")],
                                          previous_context_cues=[], following_context_cues=[]), model)
        self.assertEqual(result["moments"], [])
        model.assert_awaited_once()

    async def test_media_pool_ranges_are_enforced_before_review(self):
        model = Model()
        _, coverage, _ = await review_sources(Database(), ["source"], {}, 60, model,
                                             ranges={"source": {"in": 1000, "out": 2000}})
        self.assertGreaterEqual(coverage[0]["first"], 1000)
        self.assertLessEqual(coverage[0]["last"], 2000)

    async def test_missing_analysis_is_explicit_and_visual_only_requests_still_work(self):
        with self.assertRaisesRegex(ValueError, "No usable transcript"):
            await review_sources(Database([]), ["source"], {"objective": "spoken reel"}, 60, Model())
        _, coverage, _ = await review_sources(Database([]), ["source"],
                                              {"objective": "a visual montage"}, 60, Model())
        self.assertEqual(coverage[0]["cues"], 0)
        self.assertFalse(visual_requested({"objective": "No b-roll. A personal spoken moment."}))

    async def test_promotional_scene_is_excluded_despite_model_approval(self):
        db = Database()
        db.scenes[0]["description"] = "Sponsorship slate. In today's episode."
        candidates, _, _ = await review_sources(db, ["source"], {}, 60, Model())
        self.assertEqual(candidates, [])

    async def test_comparison_considers_late_candidates_without_order_truncation(self):
        candidates = [dict(media_id="source", filename="x", start_time=i*10, end_time=i*10+5,
                           _review_text=f"Meaningful passage {i}.") for i in range(95)]
        result = await reduce_candidates(candidates, {}, Model())
        self.assertLessEqual(len(result), 40)
        self.assertIn(candidates[-1], result)

    async def test_final_verification_rejects_promo_and_preserves_locked_clips(self):
        clips = [dict(filename="x", start_time=0, end_time=10,
                      _review_text="In today's episode.", locked=locked) for locked in (False, True)]
        self.assertEqual(await verify_cut(clips, {}, Model()), [clips[1]])

    async def test_current_and_visual_clips_receive_real_analysis(self):
        clips = [dict(media_id="source", filename="x", start_time=0, end_time=10,
                      snippet='[visual match — looks like "inspiration"]')]
        await enrich_clips(Database(), clips)
        self.assertIn("Complete thought", clips[0]["_review_text"])
        self.assertIn("Known Speaker", clips[0]["_review_text"])
        self.assertIn("addresses the audience", clips[0]["_scene_context"])

    async def test_final_spoken_boundaries_do_not_leave_partial_cues(self):
        clips = [dict(media_id="source", filename="x", start_time=0, end_time=42),
                 dict(media_id="source", filename="x", start_time=0, end_time=5)]
        await enrich_clips(Database(), clips, snap_spoken=True)
        self.assertEqual(clips[0]["end_time"], 10)
        self.assertTrue(clips[1]["_invalid_spoken_boundary"])
        checked = await verify_cut(clips, {}, Model())
        self.assertEqual(checked, [clips[0]])

    async def test_complete_thought_can_cross_section_boundary_when_context_is_shown(self):
        db, model = Database(), Model()
        async def boundary_model(prompt, system="", **kwargs):
            if "Review this entire section" in system:
                data = json.loads(prompt)
                if data["following_context_cues"]:
                    return json.dumps({"outline": "A thought crosses the boundary.", "moments": [{
                        "first": data["cues"][-1]["id"], "last": data["following_context_cues"][0]["id"],
                        "reason": "Complete thought."}]})
            return await model(prompt, system=system, **kwargs)
        candidates, _, _ = await review_sources(db, ["source"], {}, 60, boundary_model)
        self.assertTrue(any(c["end_time"] - c["start_time"] == 45 for c in candidates))

    async def test_actual_studio_turn_uses_full_review_and_preserves_version_history(self):
        from app.routers import project_chat as studio
        db, model = Database(), Model()
        @asynccontextmanager
        async def session():
            yield db
        saved = AsyncMock(return_value=SimpleNamespace(version=2))
        finished = AsyncMock()
        with patch.object(studio, "AsyncSessionLocal", session), \
                patch.object(studio, "_latest_revision", AsyncMock(return_value=None)), \
                patch.object(studio, "_feedback_context", AsyncMock(return_value=({}, []))), \
                patch.object(studio, "_lock_project_writes", AsyncMock()), \
                patch.object(studio, "_save_revision", saved), \
                patch.object(studio, "_finish", finished), \
                patch.object(studio, "_select_clips", AsyncMock(side_effect=AssertionError("Pool must not use retrieval"))), \
                patch.object(studio, "_visual_candidates", AsyncMock(side_effect=AssertionError("Spoken brief must not use visuals"))):
            await studio._run_turn_inner("project", "assistant", "Make an inspiring one minute spoken reel.", model)
        saved.assert_awaited_once()
        saved_clips = saved.await_args.args[2]
        self.assertEqual(len(saved_clips), 6)
        self.assertTrue(all(not key.startswith("_") for key in saved_clips[0]))
        reply = finished.await_args.args[2]
        self.assertIn("Reviewed", reply)
        self.assertIn("not a new audiovisual inspection", reply)
        final_prompt = next(p for p, s in model.prompts if s.startswith("You are a video editor assembling"))
        self.assertIn("Known Speaker", final_prompt)
        self.assertIn("Scene analysis:", final_prompt)
        self.assertIn("FULL-SOURCE REVIEW OUTLINES", final_prompt)
        self.assertTrue(any("UPDATE project_chat_messages" in sql for sql in db.statements))

    async def test_studio_recovers_bad_reference_without_overwriting_previous_draft_on_failure(self):
        from app.routers import project_chat as studio
        for recover, short in ((True, False), (False, False), (True, True)):
            with self.subTest(recover=recover, short=short):
                db, model = Database(), Model()
                review_calls = 0
                async def generate(prompt, system="", **kwargs):
                    nonlocal review_calls
                    if "Resolve the user's current editorial brief" in system or system.startswith("You are a friendly"):
                        answer = json.loads(await model(prompt, system=system, **kwargs))
                        answer["searches"] = []
                        # A model-inferred pace cap must not destroy spoken passages.
                        answer["clip_seconds"] = 4
                        return json.dumps(answer)
                    if short and system.startswith("You are a video editor assembling"):
                        return '{"cut":["S1"]}'
                    if "Review this entire section" in system:
                        review_calls += 1
                        if not recover or review_calls == 1:
                            return '{"outline":"A passage.","moments":[{"first":"missing","last":"missing"}]}'
                    return await model(prompt, system=system, **kwargs)
                @asynccontextmanager
                async def session():
                    yield db
                saved, finished = AsyncMock(return_value=SimpleNamespace(version=3)), AsyncMock()
                with patch.object(studio, "AsyncSessionLocal", session), \
                        patch.object(studio, "_latest_revision", AsyncMock(return_value=None)), \
                        patch.object(studio, "_feedback_context", AsyncMock(return_value=({}, []))), \
                        patch.object(studio, "_lock_project_writes", AsyncMock()), \
                        patch.object(studio, "_save_revision", saved), \
                        patch.object(studio, "_finish", finished):
                    await studio._run_turn_inner("project", "assistant",
                                                "Make an inspiring one minute spoken reel.", generate)
                if recover and not short:
                    saved.assert_awaited_once()
                    self.assertGreater(review_calls, 2)
                    self.assertEqual(sum(c["end_time"] - c["start_time"]
                                         for c in saved.await_args.args[2]), 60)
                else:
                    saved.assert_not_awaited()
                    if not recover:
                        self.assertEqual(review_calls, 2)
                    self.assertIn("previous draft is unchanged", finished.await_args.args[2])
                    if short:
                        self.assertIn("60s target", finished.await_args.args[2])

    def test_oversized_cue_fails_explicitly_instead_of_losing_tail(self):
        with self.assertRaises(ValueError):
            list(sections([dict(id="large", text="x"*100)], budget=50))
