import asyncio
import json
import unittest
from unittest.mock import AsyncMock, Mock, patch

from app.services import llm, llm_remote
from app.routers import project_chat
from app.services.editorial_review import section_response_format, summarize_outlines, id_list_response_format


class StructuredTransportTests(unittest.TestCase):
    def request(self, content, finish="stop", structured=True):
        response = Mock()
        response.json.return_value = {"choices": [
            {"message": {"content": content}, "finish_reason": finish}
        ]}
        client = Mock()
        client.post.return_value = response
        with patch("httpx.Client") as factory, patch.object(llm_remote, "_resolve_model", return_value="Qwen/test"):
            factory.return_value.__enter__.return_value = client
            output = llm_remote.remote_chat(
                [{"role": "user", "content": "test"}],
                response_format={"type": "json_object"} if structured else None,
            )
        return output, client.post.call_args.kwargs["json"]

    def test_json_format_is_explicit_and_validated(self):
        output, payload = self.request('{"moments":[]}')
        self.assertEqual(json.loads(output), {"moments": []})
        self.assertEqual(payload["response_format"], {"type": "json_object"})

    def test_normal_prose_is_not_constrained(self):
        output, payload = self.request("Normal prose.", structured=False)
        self.assertEqual(output, "Normal prose.")
        self.assertNotIn("response_format", payload)

    def test_truncated_structured_response_is_not_accepted(self):
        with self.assertRaisesRegex(RuntimeError, "truncated"):
            self.request('{"moments":[]}', finish="length")

    def test_extra_objects_arrays_and_invalid_text_are_rejected(self):
        for output in ['{}\n{}', "[]", "not JSON", ""]:
            with self.subTest(output=output), self.assertRaisesRegex(RuntimeError, "JSON object"):
                self.request(output)

    def test_format_survives_async_executor_boundary(self):
        with patch.object(llm, "_generate", return_value="{}") as generate:
            asyncio.run(llm.generate_response("test", response_format={"type": "json_object"}))
        self.assertEqual(generate.call_args.kwargs["response_format"], {"type": "json_object"})

    def test_no_unconstrained_local_fallback(self):
        with patch.object(llm_remote, "remote_enabled", return_value=False):
            with self.assertRaisesRegex(RuntimeError, "JSON-capable"):
                llm._generate_inner("test", response_format={"type": "json_object"})

    def test_studio_requests_json_for_its_injected_generator(self):
        from contextlib import asynccontextmanager
        from app.services import studio_lifecycle
        from types import SimpleNamespace
        @asynccontextmanager
        async def owned(_):
            yield True
        @asynccontextmanager
        async def session():
            yield SimpleNamespace(execute=AsyncMock(return_value=SimpleNamespace(
                scalar_one_or_none=lambda: "running")))
        generate = AsyncMock(return_value="{}")
        async def turn(project, assistant, text, structured):
            await structured("evidence", system="Review", max_new_tokens=1200)
        with patch.object(llm, "generate_response", generate), \
             patch.object(project_chat, "_run_turn_inner", turn), \
             patch.object(studio_lifecycle, "own_turn", owned), \
             patch.object(project_chat, "AsyncSessionLocal", session), \
             patch.object(project_chat, "_turn_locks", {}):
            asyncio.run(project_chat._run_turn("project", "assistant", "make a cut"))
        self.assertEqual(generate.call_args.kwargs["response_format"], {"type": "json_object"})

    def test_review_schema_excludes_long_partial_and_promotional_ranges(self):
        def cue(id, start, end, **kw):
            return dict(id=id, start_time=start, end_time=end, **kw)
        schema = section_response_format({
            "cues": [cue("C1",0,10),cue("C2",10,20,sentence_start=False),
                     cue("C3",20,40,sentence_end=False),cue("C4",40,60)],
            "following_context_cues": [cue("C5",60,80)],
            "max_moment_seconds":30, "excluded_promotional_ranges":[(40,60)],
        })
        choices=schema["json_schema"]["schema"]["properties"]["moments"]["items"]["anyOf"]
        ranges={c["properties"]["first"]["const"]:c["properties"]["last"]["enum"] for c in choices}
        self.assertEqual(ranges,{"C1":["C1","C2"]})

    def test_empty_admissible_ranges_require_an_empty_moments_list(self):
        schema=section_response_format({"cues":[{"id":"C1","sentence_start":False}],
                                        "following_context_cues":[]})
        self.assertEqual(schema["json_schema"]["schema"]["properties"]["moments"]["maxItems"],0)

    def test_overview_is_constrained_without_truncating_source_notes(self):
        generate=AsyncMock(return_value='{"overview":"Both sections were reviewed."}')
        asyncio.run(summarize_outlines(["First section.", "Last section."], {}, generate))
        kwargs=generate.call_args.kwargs
        field=kwargs["response_format"]["json_schema"]["schema"]["properties"]["overview"]
        self.assertEqual(field,{"type":"string","minLength":1,"maxLength":1200})
        self.assertIn("Last section.",generate.call_args.args[0])

    def test_candidate_ids_are_bounded_and_empty_sets_stay_empty(self):
        spec=id_list_response_format("keep",8,4)["json_schema"]["schema"]["properties"]["keep"]
        self.assertEqual(spec["maxItems"],4)
        self.assertEqual(spec["items"]["maximum"],7)
        self.assertEqual(id_list_response_format("approved",0)["json_schema"]["schema"]["properties"]["approved"]["maxItems"],0)


if __name__ == "__main__":
    unittest.main()
