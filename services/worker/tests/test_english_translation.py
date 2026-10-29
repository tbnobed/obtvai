"""Contract tests without importing/loading GPU models."""
import ast
import asyncio
import json
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import AsyncMock, Mock, patch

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
    def test_dub_handler_accepts_english_but_rejects_unknown_language(self):
        tree=ast.parse((ROOT/"services/api/app/routers/media.py").read_text())
        definitions=[n for n in tree.body if isinstance(n,ast.Assign)
                     and any(isinstance(t,ast.Name) and t.id in {
                         "SUPPORTED_TRANSLATION_LANGUAGES","SUPPORTED_DUB_LANGUAGES"
                     } for t in n.targets)]
        handler=next(n for n in tree.body if isinstance(n,ast.AsyncFunctionDef) and n.name=="create_dub")
        handler.decorator_list=[]
        class HttpError(Exception):
            def __init__(self,status_code,detail):self.status_code=status_code
        ns={"HTTPException":HttpError,"Depends":lambda _:None,"get_db":None,
            "MediaAsset":types.SimpleNamespace(id="id"),
            "select":lambda _:types.SimpleNamespace(where=lambda _:None)}
        module=ast.Module(body=[ast.ImportFrom(module="__future__",names=[ast.alias(name="annotations")],level=0),*definitions,handler],type_ignores=[])
        exec(compile(ast.fix_missing_locations(module),"<dub-handler>","exec"),ns)
        for language,status in [("en",404),(" EN ",404),("invalid",400)]:
            db=types.SimpleNamespace(execute=AsyncMock(return_value=types.SimpleNamespace(scalar_one_or_none=lambda:None)))
            with self.assertRaises(HttpError) as exc:
                asyncio.run(ns["create_dub"]("missing",types.SimpleNamespace(target_language=language),db))
            self.assertEqual(exc.exception.status_code,status)
            self.assertEqual(db.execute.await_count,0 if status==400 else 1)

    def test_english_target_is_available_end_to_end(self):
        ns=load_contract()
        self.assertEqual(ns["NLLB_LANG_CODES"]["en"],"eng_Latn")
        self.assertEqual(ns["LANG_NAMES"]["en"],"English")
        tree=ast.parse((ROOT/"services/api/app/routers/media.py").read_text())
        supported=next(n.value for n in tree.body if isinstance(n,ast.Assign)
                       and any(isinstance(t,ast.Name) and t.id=="SUPPORTED_TRANSLATION_LANGUAGES" for t in n.targets))
        self.assertIn("en",ast.literal_eval(supported))
        dub=next(n.value for n in tree.body if isinstance(n,ast.Assign)
                 and any(isinstance(t,ast.Name) and t.id=="SUPPORTED_DUB_LANGUAGES" for t in n.targets))
        self.assertIsInstance(dub,ast.Name)
        self.assertEqual(dub.id,"SUPPORTED_TRANSLATION_LANGUAGES")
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
        self.assertIn("natural, idiomatic",prompt)
        self.assertIn("do not guess corrections",prompt)

    def test_translation_cannot_silently_drop_lines(self):
        ns=load_contract()
        remote=types.ModuleType("tasks.llm_remote")
        remote.remote_chat=Mock(return_value='["Only one line"]')
        with patch.dict(sys.modules,{"tasks":types.ModuleType("tasks"),"tasks.llm_remote":remote}):
            with self.assertRaises(RuntimeError):ns["_llm_translate_lines"](["Uno","Dos"],"en",{},[])


if __name__=="__main__":unittest.main()
