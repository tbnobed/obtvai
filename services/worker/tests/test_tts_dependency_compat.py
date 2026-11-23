"""Verify compatibility patches reject unknown upstream code."""
import importlib.util
from pathlib import Path
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts/patch_tts_compat.py"
spec = importlib.util.spec_from_file_location("patch_tts_compat", SCRIPT)
compat = importlib.util.module_from_spec(spec)
spec.loader.exec_module(compat)


class TTSDependencyCompatibilityTests(unittest.TestCase):
    def test_qwen_configuration_patches_are_local_and_idempotent(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fixtures = {
                "core/models/configuration_qwen3_tts.py":
                    "from transformers.configuration_utils import PretrainedConfig, layer_type_validation\n",
                "core/tokenizer_12hz/configuration_qwen3_tts_tokenizer_v2.py":
                    "from transformers.configuration_utils import PretrainedConfig\n",
                "core/models/modeling_qwen3_tts.py": "logger = logging.get_logger(__name__)\n",
                "core/tokenizer_12hz/modeling_qwen3_tts_tokenizer_v2.py":
                    "logger = logging.get_logger(__name__)\n",
            }
            for name, content in fixtures.items():
                source = root / "qwen_tts" / name
                source.parent.mkdir(parents=True, exist_ok=True)
                source.write_text(content)
            compat.patch_qwen_configuration(root)
            before = {name: (root / "qwen_tts" / name).read_text() for name in fixtures}
            compat.patch_qwen_configuration(root)
            self.assertEqual(
                before, {name: (root / "qwen_tts" / name).read_text() for name in fixtures}
            )
            self.assertTrue((root / "qwen_tts/_obtv_compat.py").is_file())
            self.assertIn(
                "from qwen_tts._obtv_compat import PretrainedConfig",
                before["core/models/configuration_qwen3_tts.py"],
            )

    def test_qwen_patch_is_idempotent_and_preserves_the_decorator(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "qwen_tts/core/tokenizer_12hz/modeling_qwen3_tts_tokenizer_v2.py"
            source.parent.mkdir(parents=True)
            source.write_text("@check_model_inputs()\ndef forward(): pass\n")
            talker = root / "qwen_tts/core/models/modeling_qwen3_tts.py"
            talker.parent.mkdir(parents=True)
            talker.write_text(
                "                inputs_embeds = inputs_embeds + tts_pad_embed\n"
                "        if attention_mask is not None:\n"
            )
            compat.patch_qwen(root)
            patched = talker.read_text()
            compat.patch_qwen(root)
            self.assertEqual(source.read_text(), "@check_model_inputs\ndef forward(): pass\n")
            self.assertEqual(talker.read_text(), patched)
            self.assertIn("past_key_values.get_seq_length()", patched)
            self.assertLess(patched.index("torch.arange("), patched.index("if attention_mask is not None:"))

    def test_unknown_upstream_source_is_not_silently_modified(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "module.py"
            source.write_text("changed upstream API")
            with self.assertRaisesRegex(RuntimeError, "Unexpected upstream"):
                compat.replace_exact(source, "expected API", "replacement API")
            self.assertEqual(source.read_text(), "changed upstream API")

    def test_perth_keeps_the_same_pretrained_resource_location(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "perth/perth_net/__init__.py"
            source.parent.mkdir(parents=True)
            source.write_text(
                'from pkg_resources import resource_filename\n'
                'PREPACKAGED_MODELS_DIR = resource_filename(__name__, "pretrained")\n'
            )
            compat.patch_perth(root)
            compat.patch_perth(root)
            namespace = {"__file__": str(source)}
            exec(source.read_text(), namespace)
            self.assertEqual(
                namespace["PREPACKAGED_MODELS_DIR"],
                str(source.parent / "pretrained"),
            )


if __name__ == "__main__":
    unittest.main()
