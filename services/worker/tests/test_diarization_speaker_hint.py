"""Exercise per-asset speaker-count validation without loading a GPU model."""
import ast
from pathlib import Path
from types import SimpleNamespace
import unittest

PATH=Path(__file__).resolve().parents[1]/"tasks/diarize.py"
TREE=ast.parse(PATH.read_text())
TASK=next(n for n in TREE.body if isinstance(n,ast.FunctionDef) and n.name=="run_diarization")
BODY=next(n for n in TASK.body if isinstance(n,ast.Try)).body
START=next(i for i,n in enumerate(BODY) if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=="flags" for t in n.targets))
END=next(i for i,n in enumerate(BODY) if isinstance(n,ast.ImportFrom) and n.module=="pyannote.audio")


def options(flags):
    ns={"db":SimpleNamespace(execute=lambda *a:SimpleNamespace(scalar_one=lambda:flags)),
        "text":lambda x:x,"media_id":"test","job_id":"test","append_log":lambda *args:None}
    exec(compile(ast.Module(body=BODY[START:END],type_ignores=[]),str(PATH),"exec"),ns)
    return ns["speaker_options"]


class SpeakerHintTests(unittest.TestCase):
    def test_default_remains_automatic(self):
        self.assertEqual(options(None),{})
        self.assertEqual(options({}),{})

    def test_explicit_hint_applies_to_this_asset(self):
        self.assertEqual(options({"diarization_expected_speakers":2}),{"num_speakers":2})
        self.assertEqual(options({}),{})

    def test_invalid_hints_fail_explicitly(self):
        for value in [True,False,0,-1,21,"2",2.5]:
            with self.subTest(value=value),self.assertRaises(ValueError):
                options({"diarization_expected_speakers":value})

    def test_both_pyannote_api_versions_receive_options(self):
        calls=[n for n in ast.walk(TASK) if isinstance(n,ast.Call) and isinstance(n.func,ast.Name) and n.func.id=="pipeline"]
        self.assertEqual(len(calls),2)
        for call in calls:
            self.assertTrue(any(k.arg is None and isinstance(k.value,ast.Name) and k.value.id=="speaker_options" for k in call.keywords))


if __name__=="__main__":unittest.main()
