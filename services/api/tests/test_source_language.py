import importlib.util
import json
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from fastapi import HTTPException
from app.routers.source_language import SourceLanguageIn, set_source_language


class Result:
    def __init__(self, value=None): self.value = value
    def scalar_one_or_none(self): return self.value


class Database:
    def __init__(self, active=False, missing=False):
        self.asset = None if missing else SimpleNamespace(id="asset", source_language_override=None)
        self.active = active
        self.commits = 0
    async def execute(self, statement, params=None):
        sql = str(statement)
        if "FROM media_assets" in sql: return Result(self.asset)
        if "FROM processing_jobs" in sql: return Result("job" if self.active else None)
        return Result()
    async def commit(self): self.commits += 1
    async def refresh(self, row): pass
    def add(self, job): job.id = "new-job"


class ApiTests(unittest.IsolatedAsyncioTestCase):
    def test_language_validation_and_clear(self):
        self.assertEqual(SourceLanguageIn(language=" EN ").language, "en")
        self.assertIsNone(SourceLanguageIn(language=None).language)
        for bad in ("zz", "auto", "", "English"):
            with self.assertRaises(ValueError): SourceLanguageIn(language=bad)

    async def test_save_and_clear_persist_explicit_null(self):
        db = Database()
        for lang in ("en", None, "ms", "es"):
            result = await set_source_language("asset", SourceLanguageIn(language=lang), db, SimpleNamespace(role="user"))
            self.assertEqual(result.source_language_override, lang)

    async def test_viewer_cannot_modify(self):
        db = Database()
        with self.assertRaises(HTTPException) as e:
            await set_source_language("asset", SourceLanguageIn(language="en"), db, SimpleNamespace(role="viewer"))
        self.assertEqual(e.exception.status_code, 403)
        self.assertEqual(db.commits, 0)

    async def test_conflict_and_missing_do_not_save(self):
        for db, status in ((Database(active=True), 409), (Database(missing=True), 404)):
            with self.assertRaises(HTTPException) as e:
                await set_source_language("asset", SourceLanguageIn(language="en"), db, SimpleNamespace(role="user"))
            self.assertEqual(e.exception.status_code, status)
            self.assertEqual(db.commits, 0)

    async def test_reprocess_publishes_real_job(self):
        with patch("app.worker_client.enqueue_job", new_callable=AsyncMock) as enqueue:
            await set_source_language("asset", SourceLanguageIn(language="en", reprocess=True),
                                     Database(), SimpleNamespace(role="admin"))
            enqueue.assert_awaited_once_with("transcribe", "asset", "new-job", interactive=True)


def load(name):
    path = Path("/tmp/obtv-language-test-modules") / (name + ".py")
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    return module


class DetectorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.module = load("transcription_language")
    def probes(self, language="ms"):
        return [dict(start=i * 100, language=language, probability=.95) for i in range(5)]
    def test_confident_repeated_malay_error_is_challenged_without_english_vote(self):
        lang, evidence = self.module.validate_language(self.probes(), lambda p, l: -.12 if l == "en" else -.38)
        self.assertEqual(lang, "en")
        self.assertEqual(len(evidence["validation"]), 5)
    def test_real_malay_is_not_forced_to_english(self):
        lang, _ = self.module.validate_language(self.probes(), lambda p, l: -.12 if l == "ms" else -.6)
        self.assertEqual(lang, "ms")
    def test_spanish_program_with_english_promo_stays_spanish(self):
        probes = self.probes("es"); probes[-1]["language"] = "en"
        lang, _ = self.module.validate_language(probes, lambda p, l: (-.1 if l == "en" else -.7) if p["start"] == 400 else (-.1 if l == "es" else -.5))
        self.assertEqual(lang, "es")
    def test_unambiguous_spanish_does_not_need_extra_decoding(self):
        lang, _ = self.module.validate_language(self.probes("es"), lambda *args: self.fail("Unexpected validation"))
        self.assertEqual(lang, "es")
    def test_ambiguous_scores_require_review(self):
        with self.assertRaises(self.module.LanguageReviewRequired) as e:
            self.module.validate_language(self.probes(), lambda p, l: -.3 if l == "ms" else -.25)
        self.assertEqual(e.exception.evidence["status"], "needs_review")
    def test_no_speech_does_not_default_to_english(self):
        lang, _ = self.module.validate_language([], lambda *args: self.fail())
        self.assertIsNone(lang)


class StoredResult:
    def __init__(self, value=None, rows=()):
        self.value, self.rows = value, rows
    def scalar(self): return self.value
    def mappings(self): return self
    def first(self): return self.value
    def __iter__(self): return iter(self.rows)


class StoreTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.store = load("transcript_store")
    def database(self, override="en"):
        old = dict(id="old-cue", media_id="asset", start_time=1., end_time=4.,
                   text="Old wrong-language text", speaker="SPEAKER_00", translations={"es": "old"},
                   confidence=-.5, emotion="warmth")
        calls = []
        def execute(statement, params=None):
            sql = str(statement); calls.append((sql, params))
            if "SELECT source_language_override" in sql: return StoredResult(override)
            if "SELECT * FROM transcript_segments" in sql: return StoredResult(rows=[SimpleNamespace(_mapping=old)])
            if "SELECT detected_language" in sql: return StoredResult({"detected_language": "ms"})
            return StoredResult()
        db = SimpleNamespace(execute=execute, rollback=lambda: None, commit=lambda: calls.append(("COMMIT", None)))
        return db, calls
    def test_snapshot_and_speaker_continuity_before_atomic_replacement(self):
        db, calls = self.database()
        count, had_old = self.store.replace_transcript(db, "asset", "job",
            [dict(start=1., end=4., text="Correct English", confidence=-.1)], "en", {"status": "override"}, "en")
        self.assertEqual((count, had_old), (1, True))
        snapshot = next(p for sql, p in calls if "INSERT INTO transcript_revisions" in sql)
        self.assertEqual(json.loads(snapshot["payload"])["segments"][0]["text"], "Old wrong-language text")
        cue = next(p for sql, p in calls if "INSERT INTO transcript_segments" in sql)
        self.assertEqual(cue["id"], "old-cue")
        self.assertEqual(cue["speaker"], "SPEAKER_00")
        self.assertEqual(calls[-1][0], "COMMIT")
    def test_empty_decode_preserves_existing_transcript(self):
        db, calls = self.database()
        with self.assertRaises(ValueError):
            self.store.replace_transcript(db, "asset", "job", [], "en", {}, "en")
        self.assertFalse(any("DELETE FROM" in sql for sql, _ in calls))
    def test_changed_override_does_not_replace_transcript(self):
        db, calls = self.database("es")
        with self.assertRaises(ValueError):
            self.store.replace_transcript(db, "asset", "job", [dict(text="Hello")], "en", {}, "en")
        self.assertFalse(any("DELETE FROM" in sql for sql, _ in calls))
