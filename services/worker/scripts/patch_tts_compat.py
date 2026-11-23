"""Narrow, fail-closed compatibility patches for the audited TTS stack.

Qwen-TTS 0.1.1 uses the Transformers 4 decorator calling convention.
Perth uses pkg_resources, removed by secure setuptools releases.
Patch only the known source strings, never Transformers or security checks.
"""
import argparse
from importlib.metadata import distribution
from pathlib import Path
import shutil


def replace_exact(path: Path, before: str, after: str) -> None:
    source = path.read_text()
    if source.count(after) == 1 and source.count(before) == after.count(before):
        return  # Already patched.
    if source.count(before) != 1:
        raise RuntimeError(f"Unexpected upstream source in {path}; compatibility patch needs review")
    path.write_text(source.replace(before, after, 1))


def patch_qwen(root: Path) -> None:
    replace_exact(
        root / "qwen_tts/core/tokenizer_12hz/modeling_qwen3_tts_tokenizer_v2.py",
        "@check_model_inputs()", "@check_model_inputs",
    )
    # Transformers 5 no longer supplies cache_position to GenerationMixin
    # callers. The talker's rotary path still needs this to distinguish the
    # prefill (whole prompt) from the one-token cached decoding steps.
    replace_exact(
        root / "qwen_tts/core/models/modeling_qwen3_tts.py",
        "                inputs_embeds = inputs_embeds + tts_pad_embed\n        if attention_mask is not None:",
        "                inputs_embeds = inputs_embeds + tts_pad_embed\n"
        "        if cache_position is None:\n"
        "            past_length = past_key_values.get_seq_length() if past_key_values is not None else 0\n"
        "            cache_position = torch.arange(past_length, past_length + inputs_embeds.shape[1],\n"
        "                                          device=inputs_embeds.device)\n"
        "        if attention_mask is not None:",
    )


def patch_qwen_configuration(root: Path) -> None:
    package = root / "qwen_tts"
    shutil.copyfile(Path(__file__).with_name("tts_transformers_compat.py"), package / "_obtv_compat.py")
    replace_exact(
        package / "core/models/configuration_qwen3_tts.py",
        "from transformers.configuration_utils import PretrainedConfig, layer_type_validation",
        "from transformers.configuration_utils import layer_type_validation\n"
        "from qwen_tts._obtv_compat import PretrainedConfig",
    )
    replace_exact(
        package / "core/tokenizer_12hz/configuration_qwen3_tts_tokenizer_v2.py",
        "from transformers.configuration_utils import PretrainedConfig",
        "from qwen_tts._obtv_compat import PretrainedConfig",
    )
    for path in (
        package / "core/models/modeling_qwen3_tts.py",
        package / "core/tokenizer_12hz/modeling_qwen3_tts_tokenizer_v2.py",
    ):
        replace_exact(
            path, "logger = logging.get_logger(__name__)",
            "from qwen_tts._obtv_compat import ROPE_INIT_FUNCTIONS, create_causal_mask, create_sliding_window_causal_mask\n"
            "logger = logging.get_logger(__name__)",
        )


def patch_perth(root: Path) -> None:
    replace_exact(
        root / "perth/perth_net/__init__.py",
        'from pkg_resources import resource_filename\n'
        'PREPACKAGED_MODELS_DIR = resource_filename(__name__, "pretrained")',
        'from pathlib import Path\n'
        'PREPACKAGED_MODELS_DIR = str(Path(__file__).resolve().parent / "pretrained")',
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--qwen-root", type=Path)
    parser.add_argument("--perth-root", type=Path)
    args = parser.parse_args()
    qwen_root = args.qwen_root or Path(distribution("qwen-tts").locate_file(""))
    patch_qwen(qwen_root)
    patch_qwen_configuration(qwen_root)
    patch_perth(args.perth_root or Path(distribution("resemble-perth").locate_file("")))
