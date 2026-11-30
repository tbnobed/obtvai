"""LLM JSON extraction must tolerate Python-style escapes such as \\' ."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from tasks.analyze import _extract_json  # noqa: E402


class ExtractJsonTest(unittest.TestCase):
    def test_python_style_apostrophe_escape(self):
        raw = '{"title": "Release of \'The People\\\'s Hymnal\'", "topics": ["gospel"]}'
        self.assertEqual(_extract_json(raw)["title"], "Release of 'The People's Hymnal'")

    def test_valid_escapes_unchanged(self):
        raw = '{"p": "C:\\\\dir", "q": "say \\"hi\\"\\n", "u": "\\u00e9"}'
        self.assertEqual(_extract_json(raw), {"p": "C:\\dir", "q": 'say "hi"\n', "u": "\u00e9"})

    def test_fenced_and_truncated(self):
        self.assertEqual(_extract_json('ok ```json\n{"a": "it\\\'s"}\n```'), {"a": "it's"})
        self.assertEqual(_extract_json('{"a": "x", "b": ["it\\\'s", "y'), {"a": "x", "b": ["it's"]})


if __name__ == "__main__":
    unittest.main()
