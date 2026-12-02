#!/usr/bin/env python3
"""Dynamic int8-quantize an exported `facebook/dinov2-base` ONNX model (ONNX Runtime, CPU).

NO model change: same `dinov2-base` weights exported to ONNX, then `onnxruntime.quantization`
stores weights as int8 and quantizes activations dynamically at runtime. Output remains
`pooler_output[768]`. Same preprocessing (`AutoImageProcessor` + greyscale), L2 + cosine. But
numeric output is NOT bit-identical — issue #63 still requires **ranking agreement vs current
dinov2-base** on a representative set + per-96-item latency, and anchor + candidate embeddings
must use the SAME backend/precision (re-embed once if numerics differ). int8 speed depends on
CPU (AVX2 / AVX512-VNNI / AMX), ORT version, `RS_DINO_ORT_INTRA_OP_THREADS`, `RS_DINO_BATCH_SIZE`.
NOT `facebook/dinov2-small`. No candidate-source or feedback-pipeline change.

Needs `onnxruntime` (its `onnxruntime.quantization`). NOT imported by the server.

Example (app container; artifact on `app-data`):
    python scripts/quantize_dino_onnx.py \
        --input /app/data/dinov2-base.onnx \
        --output /app/data/dinov2-base.int8.onnx
Then:
    RS_DINO_BACKEND=onnx RS_DINO_ONNX_PATH=/app/data/dinov2-base.int8.onnx \
    RS_DINO_ONNX_PROVIDERS=CPUExecutionProvider RS_DINO_BATCH_SIZE=16 ...
Verify ranking + latency before relying on it. (Dynamic int8; static/calibrated int8 not done.)
"""

from __future__ import annotations

import argparse
from pathlib import Path


def main() -> int:
    p = argparse.ArgumentParser(description="Dynamic int8-quantize a DINOv2 ONNX model.")
    p.add_argument("--input", required=True, help="Path to fp32 .onnx.")
    p.add_argument("--output", required=True, help="Path to write int8 .onnx.")
    p.add_argument("--per-channel", action=argparse.BooleanOptionalAction, default=True, help="Per-channel weight quant.")
    p.add_argument("--reduce-range", action=argparse.BooleanOptionalAction, default=False, help="Reduce range for int8.")
    p.add_argument("--nodes-to-exclude", nargs="*", default=None, help="Node names to keep unquantized.")
    args = p.parse_args()

    from onnxruntime.quantization import QuantType, quantize_dynamic

    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)

    quantize_dynamic(
        str(args.input),
        str(out),
        weight_type=QuantType.QInt8,
        per_channel=args.per_channel,
        reduce_range=args.reduce_range,
        nodes_to_exclude=args.nodes_to_exclude,
    )

    print(f"wrote {out} (dynamic int8, weight_type=QInt8, per_channel={args.per_channel}; output=pooler_output[768])")
    print("NOTE: numeric output not bit-identical; verify ranking agreement vs dinov2-base + per-96 latency.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
