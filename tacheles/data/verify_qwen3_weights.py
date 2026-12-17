"""Verify Qwen3 conversion in the managed MLX environment."""

import json
import math
import sys
from pathlib import Path


def weights_agree(source: list[float], converted: list[float]) -> bool:
    if not source or len(source) != len(converted):
        return False
    signal = math.hypot(*source)
    error = math.hypot(
        *(original - actual for original, actual in zip(source, converted, strict=True))
    )
    # Allow 2% relative RMS error for 8-bit affine quantization and bf16 rounding.
    return 0 < signal < math.inf and error <= 0.02 * signal


def verify(source: Path, converted: Path) -> bool:
    import mlx.core as mx

    layer = "model.layers.0.self_attn.q_proj"
    source_key = f"thinker.{layer}.weight"
    index = json.loads((source / "model.safetensors.index.json").read_text(encoding="utf-8"))
    shard = index["weight_map"][source_key]
    original = mx.load(str(source / shard))[source_key]
    weights = mx.load(str(converted / "model.safetensors"))
    config = json.loads((converted / "config.json").read_text(encoding="utf-8"))
    restored = mx.dequantize(
        weights[f"{layer}.weight"],
        weights[f"{layer}.scales"],
        weights[f"{layer}.biases"],
        **config["quantization"],
    )
    if original.shape != restored.shape:
        return False
    return weights_agree(
        original[:16].astype(mx.float32).reshape(-1).tolist(),
        restored[:16].astype(mx.float32).reshape(-1).tolist(),
    )


if __name__ == "__main__":
    sys.exit(0 if verify(Path(sys.argv[1]), Path(sys.argv[2])) else 1)
