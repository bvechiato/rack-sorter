#!/usr/bin/env python3
"""Export `facebook/dinov2-base` (DINOv2) to ONNX for optional ONNX Runtime inference.

NO model change: same weights, same architecture, no fine-tuning. The exported graph takes a
single `pixel_values` input `(batch, 3, H, W)` float32 and returns ONE output `pooler_output`
`(batch, 768)` — the same `outputs.pooler_output` rack-sorter reads today. Batch is dynamic.
Preprocessing is unchanged: `AutoImageProcessor` + app greyscale `convert("L").convert("RGB")`
must still produce `pixel_values`. `DINO_MODEL_ID`/`DINO_DIM=768` are unaffected.

Needs `torch`, `transformers`, `onnx`, and (for `--check`) `onnxruntime`, `numpy`. NOT imported
by the server; run in a scratch env or the app container (which has torch/transformers + cached
weights).

Example (inside the app container):
    python scripts/export_dino_onnx.py --model-id facebook/dinov2-base \
        --output /app/models/dinov2-base.onnx --check
Then:
    RS_DINO_BACKEND=onnx RS_DINO_ONNX_PATH=/app/models/dinov2-base.onnx
(install `onnxruntime`; ship the .onnx artifact; **verify ranking agreement vs current
dinov2-base on a representative set** before relying on it — numeric output is not guaranteed
bit-identical; keep anchor + candidate embeddings on the same backend/precision; re-embed once
if numerics differ. No candidate-source or feedback-pipeline change.)
"""

from __future__ import annotations

import argparse
from pathlib import Path


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Export DINOv2 to ONNX (pooler_output, dynamic batch).")
    p.add_argument("--model-id", default="facebook/dinov2-base", help="HF model id; default facebook/dinov2-base.")
    p.add_argument("--output", required=True, help="Path to write the .onnx file.")
    p.add_argument("--opset", type=int, default=17, help="ONNX opset version.")
    p.add_argument("--image-size", type=int, default=None, help="Sample size for tracing; default from processor.")
    p.add_argument("--save-processor", action="store_true", help="Save AutoImageProcessor next to the .onnx.")
    p.add_argument("--check", action="store_true", help="Run onnx.checker + ONNX Runtime parity vs PyTorch.")
    p.add_argument("--atol", type=float, default=1e-4, help="Absolute tolerance for --check.")
    p.add_argument("--rtol", type=float, default=1e-4, help="Relative tolerance for --check.")
    return p


def main() -> int:
    args = _build_parser().parse_args()

    import numpy as np
    import torch
    from PIL import Image
    from transformers import AutoImageProcessor, AutoModel

    class _PoolerOnlyModule(torch.nn.Module):
        """Return only `pooler_output` so the ONNX graph has a single 768-d tensor output."""

        def __init__(self, model):
            super().__init__()
            self.model = model

        def forward(self, pixel_values):
            return self.model(pixel_values=pixel_values).pooler_output

    processor = AutoImageProcessor.from_pretrained(args.model_id)
    model = AutoModel.from_pretrained(args.model_id).to("cpu").eval()

    size = args.image_size or _infer_image_size(processor) or 224
    sample = Image.new("RGB", (size, size), (128, 128, 128)).convert("L").convert("RGB")  # app greyscale
    inputs = processor(images=[sample, sample], return_tensors="pt")
    pixel_values = inputs["pixel_values"].to(torch.float32).cpu()

    wrapped = _PoolerOnlyModule(model).eval()

    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)

    with torch.no_grad():
        torch.onnx.export(
            wrapped,
            (pixel_values,),
            str(out),
            input_names=["pixel_values"],
            output_names=["pooler_output"],
            dynamic_axes={"pixel_values": {0: "batch"}, "pooler_output": {0: "batch"}},
            opset_version=args.opset,
            do_constant_folding=True,
        )

    if args.save_processor:
        processor.save_pretrained(str(out.parent))

    print(f"wrote {out} (opset {args.opset}, dynamic batch, output=pooler_output[768])")

    if args.check:
        import onnx
        import onnxruntime as ort

        onnx.checker.check_model(onnx.load(str(out)))

        with torch.no_grad():
            reference = wrapped(pixel_values).cpu().numpy()

        session = ort.InferenceSession(str(out), providers=["CPUExecutionProvider"])
        in_name = session.get_inputs()[0].name
        out_name = session.get_outputs()[0].name
        got = session.run([out_name], {in_name: pixel_values.numpy()})[0]

        max_abs = float(np.max(np.abs(reference - got)))
        allclose = bool(np.allclose(reference, got, atol=args.atol, rtol=args.rtol))
        ref_n = reference / (np.linalg.norm(reference, axis=-1, keepdims=True) + 1e-12)
        got_n = got / (np.linalg.norm(got, axis=-1, keepdims=True) + 1e-12)
        cosine_min = float(np.min(np.sum(ref_n * got_n, axis=-1)))
        print(f"output name={out_name!r} shape={got.shape}")
        print(f"parity: max_abs_diff={max_abs:.3e} allclose(atol={args.atol}, rtol={args.rtol})={allclose}")
        print(f"per-item cosine after app L2 renormalise: min={cosine_min:.8f}")
        print("NOTE: numeric parity only; issue #63 still needs ranking agreement vs current dinov2-base.")
        return 0 if allclose else 1

    return 0


def _infer_image_size(processor) -> int | None:
    """Best-effort read of a square image size from an AutoImageProcessor; else None -> 224."""
    size = getattr(processor, "size", None) or {}
    if isinstance(size, int):
        return size
    if isinstance(size, dict):
        for key in ("height", "width", "shortest_edge", "longest_edge"):
            if isinstance(size.get(key), int):
                return int(size[key])
    return None


if __name__ == "__main__":
    raise SystemExit(main())
