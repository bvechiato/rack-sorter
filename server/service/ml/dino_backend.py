"""DINOv2 inference: lazy model loaders and the configured ONNX/PyTorch runtime.

Model construction happens on first use, never at import time. Anchor and candidate
embeddings must use the same backend and precision.
"""

import logging
import threading

import numpy as np
import torch
from transformers import AutoImageProcessor, AutoModel

from config import (
    DINO_BACKEND,
    DINO_BATCH_SIZE,
    DINO_ONNX_PATH,
    DINO_ONNX_PROVIDERS,
    DINO_ORT_INTRA_OP_THREADS,
)
from config import DINO_MODEL_ID as MODEL_ID
from service.search.scoring import DINO_DIM

logger = logging.getLogger(__name__)

BATCH_SIZE = DINO_BATCH_SIZE

processor = None
model = None
ort_session = None

session_lock = threading.Lock()
processor_lock = threading.Lock()
model_lock = threading.Lock()


def inference_backend() -> str:
    backend = (DINO_BACKEND or "onnx").strip().lower()
    if backend in ("onnx", "onnxruntime"):
        return "onnx"
    if backend == "torch":
        return "torch"
    raise ValueError(f"unknown DINO backend {DINO_BACKEND!r}; use 'torch' or 'onnx'")


def get_dino_session():
    global ort_session
    if ort_session is None:
        with session_lock:
            if ort_session is None:
                if not DINO_ONNX_PATH:
                    raise RuntimeError("RS_DINO_BACKEND=onnx requires RS_DINO_ONNX_PATH to an exported .onnx model")
                import onnxruntime as ort  # lazy so torch-only setups need no onnxruntime

                providers = [p.strip() for p in DINO_ONNX_PROVIDERS.split(",") if p.strip()] or ["CPUExecutionProvider"]
                session_options = ort.SessionOptions()
                session_options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
                session_options.inter_op_num_threads = 1
                if DINO_ORT_INTRA_OP_THREADS > 0:
                    session_options.intra_op_num_threads = DINO_ORT_INTRA_OP_THREADS
                ort_session = ort.InferenceSession(DINO_ONNX_PATH, sess_options=session_options, providers=providers)
    return ort_session


def warm_backend() -> None:
    if inference_backend() == "onnx":
        get_dino_session()
    else:
        get_dino_model()


def warm_dino() -> None:
    """Load the processor and selected runtime during lifespan, before the first request."""
    get_dino_processor()
    warm_backend()


def get_dino_processor():
    global processor
    if processor is None:
        with processor_lock:
            if processor is None:
                processor = AutoImageProcessor.from_pretrained(MODEL_ID)
    return processor


def get_dino_model():
    global model
    if model is None:
        with model_lock:
            if model is None:
                loaded = AutoModel.from_pretrained(MODEL_ID)
                loaded.eval()
                model = loaded
    return model


def pooler_output_name(session) -> str:
    outputs = session.get_outputs()
    names = [o.name for o in outputs]
    if "pooler_output" in names:
        return "pooler_output"
    for output in outputs:
        shape = list(getattr(output, "shape", None) or [])
        if len(shape) == 2 and shape[-1] == DINO_DIM:
            return output.name
    return names[0]


def forward_onnx(inputs, session=None):
    sess = session if session is not None else get_dino_session()
    if isinstance(inputs, torch.Tensor):
        pixel = inputs
    elif isinstance(inputs, dict) or hasattr(inputs, "keys"):
        keys = list(inputs.keys())
        pixel = inputs["pixel_values"] if "pixel_values" in keys else inputs[keys[0]]
    else:
        pixel = inputs
    pixel_arr = pixel.detach().cpu().numpy() if isinstance(pixel, torch.Tensor) else pixel
    pixel_arr = np.ascontiguousarray(np.asarray(pixel_arr, dtype=np.float32))
    input_name = sess.get_inputs()[0].name
    outputs = sess.run([pooler_output_name(sess)], {input_name: pixel_arr})
    out = np.ascontiguousarray(np.asarray(outputs[0], dtype=np.float32))
    return torch.from_numpy(out.copy())


def forward_torch(inputs):
    mdl = get_dino_model()
    with torch.inference_mode():
        return mdl(**inputs).pooler_output


def forward(inputs):
    if inference_backend() == "onnx":
        return forward_onnx(inputs)
    return forward_torch(inputs)
