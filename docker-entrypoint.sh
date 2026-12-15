#!/bin/sh
set -eu

ML_BACKEND="$(printf '%s' "${RS_ML_BACKEND:-local}" | tr '[:upper:]' '[:lower:]' | sed 's/^[[:space:]]*//;s/[[:space:]]*$//')"
if [ "$ML_BACKEND" = "modal" ]; then
    exec "$@"
fi

# int8 ONNX Runtime is the default local DINO backend. A fresh `app-data` volume may not have
# `/app/data/dinov2-base.int8.onnx` yet. Build it once from `facebook/dinov2-base` using the
# shipped scripts, atomically, then exec the app. Existing artifacts are reused. Custom
# `RS_DINO_ONNX_PATH` values are NOT auto-created; `RS_DINO_BACKEND=torch` skips this entirely.
DINO_BACKEND="$(printf '%s' "${RS_DINO_BACKEND:-onnx}" | tr '[:upper:]' '[:lower:]' | sed 's/^[[:space:]]*//;s/[[:space:]]*$//')"
case "$DINO_BACKEND" in
onnx|onnxruntime)
    DINO_ONNX_PATH="${RS_DINO_ONNX_PATH:-/app/data/dinov2-base.int8.onnx}"
    DEFAULT_INT8="/app/data/dinov2-base.int8.onnx"
    if [ "$DINO_ONNX_PATH" = "$DEFAULT_INT8" ] && [ ! -s "$DINO_ONNX_PATH" ]; then
        mkdir -p "$(dirname "$DINO_ONNX_PATH")"
        FP32_TMP="${DINO_ONNX_PATH%.onnx}.fp32.onnx"
        INT8_TMP="${DINO_ONNX_PATH}.tmp"
        rm -f "$FP32_TMP" "$INT8_TMP"
        python scripts/export_dino_onnx.py \
            --model-id facebook/dinov2-base \
            --output "$FP32_TMP"
        python scripts/quantize_dino_onnx.py \
            --input "$FP32_TMP" \
            --output "$INT8_TMP"
        mv "$INT8_TMP" "$DINO_ONNX_PATH"
        rm -f "$FP32_TMP"
    fi
    ;;
esac

exec "$@"
