"""Contract tests without importing/loading GPU models."""
import ast
import json
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[3]
WORKER = ROOT / "services/worker/tasks/translate.py"


def load_contract():
    tree=ast.parse(WORKER.read_text())
    nodes=[n for n in tree.body if
           (isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id in {"NLLB_LANG_CODES","LANG_NAMES"} for t in n.targets))
           or (isinstance(n,ast.FunctionDef) and n.name=="_llm_translate_lines")]
    namespace={"_parse_llm_json":json.loads}
    exec(compile(ast.Module(body=nodes,type_ignores=[]),str(WORKER),"exec"),namespace)
    return namespace


class EnglishTranslationTests(unittest.TestCase):
    def test_english_target_is_available_end_to_end(self):
        ns=load_contract()
        self.assertEqual(ns["NLLB_LANG_CODES"]["en"],"eng_Latn")
        self.assertEqual(ns["LANG_NAMES"]["en"],"English")
        tree=ast.parse((ROOT/"services/api/app/routers/media.py").read_text())
        supported=next(n.value for n in tree.body if isinstance(n,ast.Assign)
                       and any(isinstance(t,ast.Name) and t.id=="SUPPORTED_TRANSLATION_LANGUAGES" for t in n.targets))
        self.assertIn("en",ast.literal_eval(supported))
        frontend=(ROOT/"artifacts/frontend/src/pages/asset-detail.tsx").read_text()
        self.assertIn('{ code: "en", label: "English" }',frontend)

    def test_spanish_source_is_not_assumed_english(self):
        ns=load_contract()
        remote=types.ModuleType("tasks.llm_remote")
        remote.remote_chat=Mock(return_value=json.dumps(["Registration is free.","The deadline is February 27."]))
        with patch.dict(sys.modules,{"tasks":types.ModuleType("tasks"),"tasks.llm_remote":remote}):
            result=ns["_llm_translate_lines"](["El registro es gratis.","La fecha límite es el 27 de febrero."],"en",{},[])
        self.assertEqual(len(result),2)
        prompt=remote.remote_chat.call_args.args[0][0]["content"]
        self.assertIn("into English",prompt)
        self.assertIn("source language automatically",prompt)
        self.assertIn("do not assume it is English",prompt)
        self.assertIn("mixed-language",prompt)

    def test_translation_cannot_silently_drop_lines(self):
        ns=load_contract()
        remote=types.ModuleType("tasks.llm_remote")
        remote.remote_chat=Mock(return_value='["Only one line"]')
        with patch.dict(sys.modules,{"tasks":types.ModuleType("tasks"),"tasks.llm_remote":remote}):
            with self.assertRaises(RuntimeError):ns["_llm_translate_lines"](["Uno","Dos"],"en",{},[])


if __name__=="__main__":unittest.main()
