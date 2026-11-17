"""Small CPU-only Qwen inference checks; no checkpoints or GPU required."""
import torch
from qwen_tts.core.models.configuration_qwen3_tts import Qwen3TTSTalkerConfig
from qwen_tts.core.models.modeling_qwen3_tts import Qwen3TTSTalkerModel
from qwen_tts.core.tokenizer_12hz.configuration_qwen3_tts_tokenizer_v2 import (
    Qwen3TTSTokenizerV2DecoderConfig,
)
from qwen_tts.core.tokenizer_12hz.modeling_qwen3_tts_tokenizer_v2 import (
    Qwen3TTSTokenizerV2DecoderTransformerModel,
)


def main():
    config = Qwen3TTSTalkerConfig(
        hidden_size=32, intermediate_size=64, num_hidden_layers=1,
        num_attention_heads=4, num_key_value_heads=2, head_dim=8,
        text_hidden_size=32, text_vocab_size=128, vocab_size=128,
        rope_scaling={
            "rope_type": "default", "mrope_section": [2, 1, 1], "interleaved": True,
        },
    )
    model = Qwen3TTSTalkerModel(config).eval()
    with torch.inference_mode():
        first = model(inputs_embeds=torch.zeros(1, 3, 32), use_cache=True)
        second = model(
            inputs_embeds=torch.zeros(1, 1, 32),
            past_key_values=first.past_key_values,
            use_cache=True,
        )
    assert tuple(first.last_hidden_state.shape) == (1, 3, 32)
    assert tuple(second.last_hidden_state.shape) == (1, 1, 32)
    assert second.past_key_values.get_seq_length() == 4

    decoder = Qwen3TTSTokenizerV2DecoderTransformerModel(
        Qwen3TTSTokenizerV2DecoderConfig(
            hidden_size=32, latent_dim=16, intermediate_size=64,
            num_hidden_layers=1, num_attention_heads=4, num_key_value_heads=2,
            head_dim=8,
        )
    ).eval()
    with torch.inference_mode():
        output = decoder(inputs_embeds=torch.zeros(1, 3, 16), use_cache=False)
    assert tuple(output.last_hidden_state.shape) == (1, 3, 16)
    print("Qwen talker, cached decoding, and audio decoder compatibility checks passed")


if __name__ == "__main__":
    main()
