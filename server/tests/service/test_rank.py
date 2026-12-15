import logging
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
import torch

from dtos import SearchItem
from service.ml import dino_backend, image_fetcher
from service.search import anchor, visual_rank


@pytest.fixture(autouse=True)
def _torch_backend_for_torch_fakes(monkeypatch):
    """These tests exercise the PyTorch path; ONNX default has its own `test_onnx_backend.py`."""
    monkeypatch.setattr(dino_backend, "DINO_BACKEND", "torch")


class _FakeImage:
    def convert(self, _mode):
        return self


class _FakeDinoProcessor:
    def __call__(self, *, images, return_tensors="pt"):
        return {"images": images}


class _FakeDinoModel:
    def __call__(self, **inputs):
        n = len(inputs["images"])
        return SimpleNamespace(pooler_output=torch.tensor([[1.0, 0.0]] * n, dtype=torch.float32))


class _FakeClipProcessor:
    def __call__(self, *, images, return_tensors="pt", padding=True):
        return {"images": images}


class _FakeClipModel:
    def get_image_features(self, **inputs):
        n = len(inputs["images"])
        return torch.tensor([[0.0, 1.0]] * n, dtype=torch.float32)


def test_pool_ranking_accepts_a_stored_list_anchor(monkeypatch):
    monkeypatch.setattr(anchor, "get_embedding_by_upload_id", lambda upload_id: [1.0, 0.0])
    monkeypatch.setattr(image_fetcher, "fetch_image_bytes_from_item", lambda item: b"image")
    monkeypatch.setattr(visual_rank, "Image", SimpleNamespace(open=lambda *a, **k: _FakeImage()))
    monkeypatch.setattr(dino_backend, "get_dino_processor", lambda: _FakeDinoProcessor())
    monkeypatch.setattr(dino_backend, "get_dino_model", lambda: _FakeDinoModel())
    clip_model = MagicMock(side_effect=AssertionError("CLIP must stay off the request path"))
    monkeypatch.setattr("service.ml.identifier.get_clip_model", clip_model)

    item = SearchItem(title="long sleeve top", url="a", image_url="a.jpg")
    result = visual_rank.process_and_rank_pool([item], upload_id=7)

    assert len(result) == 1
    assert result[0].similarity_score == 1.0
    assert result[0].embedding == [1.0, 0.0]
    assert result[0].clip_embedding is None
    clip_model.assert_not_called()


def test_keyword_mode_keeps_neutral_scores_without_an_upload_anchor(monkeypatch, caplog):
    class _FakeDinoModel768:
        def __call__(self, **inputs):
            n = len(inputs["images"])
            return SimpleNamespace(pooler_output=torch.tensor([[1.0] + [0.0] * 767] * n, dtype=torch.float32))

    monkeypatch.setattr(
        anchor,
        "get_embedding_by_upload_id",
        lambda upload_id: pytest.fail("keyword mode must not look up an upload vector"),
    )
    monkeypatch.setattr(image_fetcher, "fetch_image_bytes_from_item", lambda item: b"image")
    monkeypatch.setattr(visual_rank, "Image", SimpleNamespace(open=lambda *a, **k: _FakeImage()))
    monkeypatch.setattr(dino_backend, "get_dino_processor", lambda: _FakeDinoProcessor())
    monkeypatch.setattr(dino_backend, "get_dino_model", lambda: _FakeDinoModel768())
    clip_model = MagicMock(side_effect=AssertionError("CLIP must stay off the request path"))
    monkeypatch.setattr("service.ml.identifier.get_clip_model", clip_model)

    items = [
        SearchItem(title="a", url="a", image_url="a.jpg"),
        SearchItem(title="b", url="b", image_url="b.jpg"),
    ]
    with caplog.at_level(logging.INFO, logger="service.search.visual_rank"):
        result = visual_rank.process_and_rank_pool(items, upload_id=None, keyword_mode=True)

    assert [item.url for item in result] == ["a", "b"]
    assert {item.similarity_score for item in result} == {1.0}
    assert all(item.embedding == [1.0] + [0.0] * 767 for item in result)
    assert "rank anchor" not in caplog.text
    clip_model.assert_not_called()


def test_dino_phase_timings_use_timed(monkeypatch, caplog):
    monkeypatch.setattr(anchor, "get_embedding_by_upload_id", lambda upload_id: [1.0, 0.0])
    monkeypatch.setattr(image_fetcher, "fetch_image_bytes_from_item", lambda item: b"image")
    monkeypatch.setattr(visual_rank, "Image", SimpleNamespace(open=lambda *a, **k: _FakeImage()))
    monkeypatch.setattr(dino_backend, "get_dino_processor", lambda: _FakeDinoProcessor())
    monkeypatch.setattr(dino_backend, "get_dino_model", lambda: _FakeDinoModel())
    monkeypatch.setattr("service.ml.identifier.get_clip_processor", lambda: _FakeClipProcessor())
    monkeypatch.setattr("service.ml.identifier.get_clip_model", lambda: _FakeClipModel())

    item = SearchItem(title="long sleeve top", url="a", image_url="a.jpg")
    with caplog.at_level(logging.INFO, logger="service.search.visual_rank"):
        visual_rank.process_and_rank_pool({item}, upload_id=7)

    assert "rank anchor elapsed=" in caplog.text
    for phase in ("init", "decode", "tensorise", "forward", "normalise", "score"):
        assert f"rank dino {phase} elapsed=" in caplog.text
    assert "items=1" in caplog.text


def test_dino_drops_a_failed_batch_and_still_logs_timings(monkeypatch, caplog):
    class _BrokenProcessor:
        def __call__(self, **inputs):
            raise RuntimeError("bad tensorise")

    monkeypatch.setattr(dino_backend, "get_dino_processor", lambda: _BrokenProcessor())
    monkeypatch.setattr(dino_backend, "get_dino_model", lambda: _FakeDinoModel())
    monkeypatch.setattr(visual_rank, "Image", SimpleNamespace(open=lambda *a, **k: _FakeImage()))
    item = SearchItem(title="long sleeve top", url="a", image_url="a.jpg")

    with caplog.at_level(logging.INFO, logger="service.search.visual_rank"):
        result = visual_rank.run_dino([(item, b"image")], [[1.0, 0.0]])

    assert result == []
    assert "DINO batch failed" in caplog.text
    assert "rank dino forward elapsed=" in caplog.text


def test_parallel_downloads_keep_order_and_skip_failures(monkeypatch):
    monkeypatch.setattr(
        image_fetcher,
        "fetch_image_bytes_from_item",
        lambda item: None if item.url == "bad" else item.url.encode(),
    )
    items = [SearchItem(title=url, url=url, image_url=url) for url in ("a", "bad", "c")]

    downloaded = image_fetcher.download_images(items)

    assert [item.url for item, _blob in downloaded] == ["a", "c"]
    assert [blob for _item, blob in downloaded] == [b"a", b"c"]
