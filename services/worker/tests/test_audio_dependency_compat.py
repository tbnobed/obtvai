"""Exercise upgraded audio/model loaders without downloading model weights."""
import ast
import os
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import Mock, patch


TASKS = Path(__file__).resolve().parents[1] / "tasks"


def load_function(filename, name, **namespace):
    path = TASKS / filename
    tree = ast.parse(path.read_text())
    function = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name)
    exec(compile(ast.Module(body=[function], type_ignores=[]), str(path), "exec"), namespace)
    return namespace[name]


class AudioDependencyCompatibilityTests(unittest.TestCase):
    def test_demucs_uses_retained_architecture_safe_weights_and_soundfile_metadata(self):
        model = Mock()
        model.eval.return_value = model
        model.parameters.return_value = iter([SimpleNamespace(device="cpu")])
        torch = SimpleNamespace(
            cuda=SimpleNamespace(is_available=lambda: False),
            hub=SimpleNamespace(load_state_dict_from_url=Mock(return_value={"tensor": 1})),
        )
        # No deprecated pretrained pipeline or info API is provided.
        audio = SimpleNamespace(models=SimpleNamespace(hdemucs_high=Mock(return_value=model)))
        soundfile = SimpleNamespace(info=Mock(return_value=SimpleNamespace(samplerate=44100, frames=0)))
        gpu_mem = ModuleType("tasks.gpu_mem")
        gpu_mem.load_with_oom_retry = lambda _name, loader: loader()
        extract = load_function(
            "dub.py", "_extract_background", os=os, _demucs_cache={},
            subprocess=SimpleNamespace(run=Mock(return_value=SimpleNamespace(returncode=0))),
        )
        with patch.dict(sys.modules, {
            "torch": torch, "torchaudio": audio, "soundfile": soundfile,
            "tasks.gpu_mem": gpu_mem,
        }), patch.object(os.path, "exists", return_value=True):
            with self.assertRaisesRegex(RuntimeError, "no audio frames"):
                extract("video.mp4", 1.0, 24000, "/tmp")
        model.load_state_dict.assert_called_once_with({"tensor": 1})
        self.assertTrue(torch.hub.load_state_dict_from_url.call_args.kwargs["weights_only"])
        soundfile.info.assert_called_once_with("/tmp/bg_src.wav")

    def test_florence_uses_native_model_without_executing_remote_code(self):
        model = Mock()
        model.to.return_value.eval.return_value = model
        native = SimpleNamespace(from_pretrained=Mock(return_value=model))
        processor = SimpleNamespace(from_pretrained=Mock(return_value="processor"))
        gpu_mem = ModuleType("tasks.gpu_mem")
        gpu_mem.load_with_oom_retry = lambda _name, loader: loader()
        torch = SimpleNamespace(
            cuda=SimpleNamespace(is_available=lambda: True, is_bf16_supported=lambda: True),
            bfloat16="bf16", float16="fp16",
        )
        loader = load_function(
            "florence_caption.py", "_load_florence",
            _florence_cache={}, _MODEL_ID="microsoft/Florence-2-large",
        )
        with patch.dict(sys.modules, {
            "torch": torch, "tasks.gpu_mem": gpu_mem,
            "transformers": SimpleNamespace(
                Florence2ForConditionalGeneration=native, AutoProcessor=processor,
            ),
        }):
            self.assertEqual(loader(), (model, "processor", "cuda", "bf16"))
        self.assertFalse(native.from_pretrained.call_args.kwargs["trust_remote_code"])
        self.assertFalse(processor.from_pretrained.call_args.kwargs["trust_remote_code"])


if __name__ == "__main__":
    unittest.main()
