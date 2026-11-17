"""Qwen-local equivalents of Transformers 4 defaults removed in version 5.

This module is copied inside qwen_tts. It does not modify Transformers globals.
"""
from transformers.configuration_utils import PretrainedConfig as HFPretrainedConfig
from transformers.modeling_rope_utils import ROPE_INIT_FUNCTIONS as HF_ROPE_INIT_FUNCTIONS
from transformers.masking_utils import (
    create_causal_mask as hf_create_causal_mask,
    create_sliding_window_causal_mask as hf_create_sliding_window_causal_mask,
)
import torch


class PretrainedConfig(HFPretrainedConfig):
    def __init__(self, **kwargs):
        # These were inherited defaults, omitted by older checkpoint configs.
        for name, value in (
            ("pad_token_id", None), ("bos_token_id", None), ("eos_token_id", None),
            ("output_attentions", False), ("output_hidden_states", False),
        ):
            kwargs.setdefault(name, value)
        super().__init__(**kwargs)


def default_rope_parameters(config, device=None, seq_len=None):
    """Original unscaled rotary frequencies; no checkpoint-dependent code."""
    dimension = getattr(config, "head_dim", None) or config.hidden_size // config.num_attention_heads
    dimension = int(dimension * getattr(config, "partial_rotary_factor", 1.0))
    frequencies = 1.0 / (
        config.rope_theta ** (torch.arange(0, dimension, 2, device=device).float() / dimension)
    )
    return frequencies, 1.0


ROPE_INIT_FUNCTIONS = {**HF_ROPE_INIT_FUNCTIONS, "default": default_rope_parameters}


def create_causal_mask(*, input_embeds, cache_position=None, **kwargs):
    # Transformers 5 derives cache offsets from past_key_values/position_ids.
    return hf_create_causal_mask(inputs_embeds=input_embeds, **kwargs)


def create_sliding_window_causal_mask(*, input_embeds, cache_position=None, **kwargs):
    return hf_create_sliding_window_causal_mask(inputs_embeds=input_embeds, **kwargs)
