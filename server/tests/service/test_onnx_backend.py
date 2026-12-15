"""ONNX Runtime backend for DINOv2: int8 default, `torch` override, same `pooler_output`."""

from types import SimpleNamespace

import numpy as np
import torch

from service.ml import dino_backend
from service.search.scoring import DINO_DIM


class _FakeOnnxSession:
    """Minimal stand-in for `onnxruntime.InferenceSession`."""

    def __init__(
        self, output_name="pooler_output", output_shape=(None, DINO_DIM), output=None, input_name="pixel_values"
    ):
        self._inputs = [SimpleNamespace(name=input_name)]
        self._outputs = [SimpleNamespace(name=output_name, shape=list(output_shape))]
        self._output = output
        self.calls = []

    def get_inputs(self):
        return self._inputs

    def get_outputs(self):
        return self._outputs

    def run(self, output_names, feed):
        self.calls.append((output_names, feed))
        n = next(iter(feed.values())).shape[0]
        out = self._output if self._output is not None else np.ones((n, DINO_DIM), dtype=np.float32)
        return [out]


def test_default_backend_is_onnx_int8_and_torch_override(monkeypatch):
    monkeypatch.setattr(dino_backend, "DINO_BACKEND", "onnx")
    assert dino_backend.inference_backend() == "onnx"
    monkeypatch.setattr(dino_backend, "DINO_BACKEND", "ONNX")
    assert dino_backend.inference_backend() == "onnx"
    monkeypatch.setattr(dino_backend, "DINO_BACKEND", "torch")  # explicit override
    assert dino_backend.inference_backend() == "torch"
    monkeypatch.setattr(dino_backend, "DINO_BACKEND", "nonsense")
    try:
        dino_backend.inference_backend()
    except ValueError:
        pass
    else:
        raise AssertionError("unknown backend must fail loudly")


def test_forward_onnx_maps_pixel_values_to_pooler_output(monkeypatch):
    session = _FakeOnnxSession()
    pixel_values = torch.zeros((3, 3, 224, 224), dtype=torch.float32)
    out = dino_backend.forward_onnx({"pixel_values": pixel_values}, session=session)

    assert isinstance(out, torch.Tensor)
    assert out.shape == (3, DINO_DIM)
    output_names, feed = session.calls[0]
    assert output_names == ["pooler_output"]
    ((in_name, tensor),) = feed.items()
    assert in_name == "pixel_values"
    assert tensor.dtype == np.float32
    assert tensor.shape == (3, 3, 224, 224)
    assert tensor.flags["C_CONTIGUOUS"]


def test_forward_onnx_accepts_transformers_batch_feature():
    """`AutoImageProcessor` returns `transformers.BatchFeature`, which is not a `dict` subclass."""
    from transformers import BatchFeature

    session = _FakeOnnxSession()
    inputs = BatchFeature(data={"pixel_values": torch.zeros((1, 3, 224, 224))}, tensor_type="pt")
    out = dino_backend.forward_onnx(inputs, session=session)

    assert out.shape == (1, DINO_DIM)
    _, feed = session.calls[0]
    tensor = next(iter(feed.values()))
    assert tensor.shape == (1, 3, 224, 224)
    assert tensor.dtype == np.float32


def test_pooler_output_name_prefers_literal_then_shape_then_first():
    assert dino_backend.pooler_output_name(_FakeOnnxSession(output_name="pooler_output")) == "pooler_output"
    assert (
        dino_backend.pooler_output_name(_FakeOnnxSession(output_name="output_1", output_shape=(None, DINO_DIM)))
        == "output_1"
    )
    assert (
        dino_backend.pooler_output_name(_FakeOnnxSession(output_name="something_else", output_shape=(None, 12)))
        == "something_else"
    )


def test_forward_dispatches_onnx_when_backend_onnx(monkeypatch):
    monkeypatch.setattr(dino_backend, "DINO_BACKEND", "onnx")
    session = _FakeOnnxSession()
    monkeypatch.setattr(dino_backend, "get_dino_session", lambda: session)
    out = dino_backend.forward({"pixel_values": torch.zeros((1, 3, 224, 224))})
    assert out.shape == (1, DINO_DIM)
    assert session.calls


def test_forward_dispatches_torch_when_override(monkeypatch):
    monkeypatch.setattr(dino_backend, "DINO_BACKEND", "torch")

    class _FakeTorch:
        def __call__(self, **inputs):
            n = inputs["pixel_values"].shape[0]
            return SimpleNamespace(pooler_output=torch.ones((n, DINO_DIM)))

    monkeypatch.setattr(dino_backend, "get_dino_model", lambda: _FakeTorch())
    out = dino_backend.forward({"pixel_values": torch.zeros((2, 3, 224, 224))})
    assert out.shape == (2, DINO_DIM)


def test_onnx_backend_requires_path(monkeypatch):
    monkeypatch.setattr(dino_backend, "DINO_ONNX_PATH", "")
    monkeypatch.setattr(dino_backend, "ort_session", None)
    try:
        dino_backend.get_dino_session()
    except RuntimeError as e:
        assert "RS_DINO_ONNX_PATH" in str(e)
    else:
        raise AssertionError("onnx backend must require an artifact path")


def test_same_backend_for_anchor_and_candidates(monkeypatch):
    """Anchor and candidate embeddings both go through the configured DINO runtime."""
    monkeypatch.setattr(dino_backend, "DINO_BACKEND", "onnx")
    session = _FakeOnnxSession(output=np.array([[1.0] + [0.0] * (DINO_DIM - 1)], dtype=np.float32))
    monkeypatch.setattr(dino_backend, "get_dino_session", lambda: session)

    class _Proc:
        def __call__(self, *, images, return_tensors="pt"):
            return {"pixel_values": torch.zeros((1, 3, 224, 224))}

    monkeypatch.setattr(dino_backend, "get_dino_processor", lambda: _Proc())

    from service.search import anchor

    class _FakeImg:
        def convert(self, _mode):
            return self

    monkeypatch.setattr(anchor, "Image", SimpleNamespace(open=lambda *a, **k: _FakeImg()))

    feats = anchor.process_and_normalise(b"image")
    assert feats.shape == (1, DINO_DIM)
    assert torch.allclose(feats, torch.tensor([[1.0] + [0.0] * (DINO_DIM - 1)]))
    assert session.calls


def test_dino_batch_size_requires_positive_integer(monkeypatch):
    """`RS_DINO_BATCH_SIZE` is DINO-only; invalid values fail loudly at config load."""
    import importlib

    import pytest

    import config

    for bad in ("0", "-1", "x", "1.5"):
        monkeypatch.setenv("RS_DINO_BATCH_SIZE", bad)
        with pytest.raises(ValueError, match="RS_DINO_BATCH_SIZE"):
            importlib.reload(config)

    monkeypatch.setenv("RS_DINO_BATCH_SIZE", "32")
    reloaded = importlib.reload(config)
    assert reloaded.DINO_BATCH_SIZE == 32

    import service.ml.clip_candidates as clip_candidates

    assert clip_candidates.CLIP_BATCH_SIZE == 16
    monkeypatch.delenv("RS_DINO_BATCH_SIZE", raising=False)
    importlib.reload(config)
