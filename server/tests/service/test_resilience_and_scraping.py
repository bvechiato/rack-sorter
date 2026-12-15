"""Unit tests for CDN/corrupt-image resilience, thread-safe ML loaders, URL encoding, and session cleanup."""

import io
import logging
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import numpy as np
import pytest
import torch
from PIL import Image

import service.ml.clip_candidates as clip_candidates
import service.ml.dino_backend as dino_backend
import service.ml.identifier as identifier
import service.ml.image_fetcher as image_fetcher
import service.search.visual_rank as visual_rank
import service.vinted.native_search as native
import service.vinted.scraper as scraper
from dtos import SearchItem


def _valid_png_bytes(colour=(255, 0, 0)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (8, 8), color=colour).save(buf, format="PNG")
    return buf.getvalue()


# ---------------------------------------------------------------------------
# 1. CDN image download & corrupt-image resilience
# ---------------------------------------------------------------------------


def test_fetch_image_bytes_handles_network_errors_and_timeouts(monkeypatch, caplog):
    class _FailingScraper:
        def get(self, url, timeout=3):
            raise TimeoutError(f"timed out fetching {url}")

    monkeypatch.setattr(image_fetcher, "get_image_scraper", lambda: _FailingScraper())
    item = SearchItem(
        title="coat", url="https://www.vinted.co.uk/items/1", image_url="https://images1.vinted.net/1.jpg"
    )

    with caplog.at_level(logging.WARNING, logger="service.ml.image_fetcher"):
        assert image_fetcher.fetch_image_bytes_from_item(item) is None
        assert image_fetcher.fetch_image_bytes_from_url("https://images1.vinted.net/2.jpg") is None

    assert "timed out fetching https://images1.vinted.net/1.jpg" in caplog.text
    assert "timed out fetching https://images1.vinted.net/2.jpg" in caplog.text


def test_download_images_skips_timeout_item_and_preserves_good_items(monkeypatch):
    good_bytes = _valid_png_bytes()

    class _MixedScraper:
        def get(self, url, timeout=3):
            if "timeout" in url:
                raise ConnectionError("connection reset")
            return SimpleNamespace(status_code=200, content=good_bytes)

    monkeypatch.setattr(image_fetcher, "get_image_scraper", lambda: _MixedScraper())
    items = [
        SearchItem(title="a", url="u1", image_url="https://images1.vinted.net/a.jpg"),
        SearchItem(title="bad", url="u2", image_url="https://images1.vinted.net/timeout.jpg"),
        SearchItem(title="c", url="u3", image_url="https://images1.vinted.net/c.jpg"),
    ]

    downloaded = image_fetcher.download_images(items)

    assert [item.url for item, _blob in downloaded] == ["u1", "u3"]


def test_run_dino_skips_single_corrupt_image_without_dropping_batch(monkeypatch, caplog):
    class _FakeDinoProcessor:
        def __call__(self, *, images, return_tensors="pt"):
            return {"images": images}

    class _FakeDinoModel:
        def __call__(self, **inputs):
            n = len(inputs["images"])
            return SimpleNamespace(pooler_output=torch.tensor([[1.0, 0.0]] * n, dtype=torch.float32))

    monkeypatch.setattr(dino_backend, "DINO_BACKEND", "torch")
    monkeypatch.setattr(dino_backend, "get_dino_processor", lambda: _FakeDinoProcessor())
    monkeypatch.setattr(dino_backend, "get_dino_model", lambda: _FakeDinoModel())

    good_a = SearchItem(title="a", url="u1", image_url="a.jpg")
    corrupt = SearchItem(title="bad", url="u2", image_url="bad.jpg")
    good_c = SearchItem(title="c", url="u3", image_url="c.jpg")
    downloaded = [
        (good_a, _valid_png_bytes((255, 0, 0))),
        (corrupt, b"<html><body>403 Forbidden</body></html>"),
        (good_c, _valid_png_bytes((0, 0, 255))),
    ]

    with caplog.at_level(logging.WARNING, logger="service.search.visual_rank"):
        scored = visual_rank.run_dino(downloaded, np.array([[1.0, 0.0]]))

    assert [item.url for item in scored] == ["u1", "u3"]
    assert good_a.embedding == [1.0, 0.0]
    assert good_c.embedding == [1.0, 0.0]
    assert corrupt.embedding is None
    assert "Skipping corrupt image during DINO decode for u2" in caplog.text


def test_run_dino_handles_all_corrupt_batch(monkeypatch):
    class _FakeDinoProcessor:
        def __call__(self, *, images, return_tensors="pt"):
            raise AssertionError("processor must not be called for an empty decoded batch")

    monkeypatch.setattr(dino_backend, "DINO_BACKEND", "torch")
    monkeypatch.setattr(dino_backend, "get_dino_processor", lambda: _FakeDinoProcessor())
    monkeypatch.setattr(dino_backend, "get_dino_model", lambda: object())

    bad = SearchItem(title="bad", url="u-bad", image_url="bad.jpg")
    assert visual_rank.run_dino([(bad, b"not-an-image")], np.array([[1.0, 0.0]])) == []


def test_run_clip_skips_corrupt_image_and_continues_after_batch_error(monkeypatch, caplog):
    class _FakeClipProcessor:
        def __call__(self, *, images, return_tensors="pt"):
            return {"images": images}

    class _FlakyClipModel:
        def __init__(self):
            self.calls = 0

        def get_image_features(self, **inputs):
            self.calls += 1
            if self.calls == 1:
                raise RuntimeError("transient inference error")
            n = len(inputs["images"])
            return torch.tensor([[0.0, 1.0]] * n, dtype=torch.float32)

    monkeypatch.setattr(clip_candidates, "CLIP_BATCH_SIZE", 2)
    monkeypatch.setattr(identifier, "get_clip_processor", lambda: _FakeClipProcessor())
    monkeypatch.setattr(identifier, "get_clip_model", lambda: _FlakyClipModel())

    valid = _valid_png_bytes()
    b1_item = SearchItem(title="b1", url="u1", image_url="1.jpg")
    b1_corrupt = SearchItem(title="bad", url="u2", image_url="2.jpg")
    b2_good = SearchItem(title="b2", url="u3", image_url="3.jpg")
    b2_corrupt = SearchItem(title="bad2", url="u4", image_url="4.jpg")
    downloaded = [
        (b1_item, valid),
        (b1_corrupt, b"not-image"),
        (b2_good, valid),
        (b2_corrupt, b"<html>oops</html>"),
    ]

    with caplog.at_level(logging.WARNING, logger="service.ml.clip_candidates"):
        clip_candidates.embed_clip_items([b1_item, b1_corrupt, b2_good, b2_corrupt], downloaded)

    # Batch 1 had an inference failure (skipped); batch 2 skipped its corrupt image and embedded b2_good.
    assert b1_item.clip_embedding is None
    assert b1_corrupt.clip_embedding is None
    assert b2_corrupt.clip_embedding is None
    assert b2_good.clip_embedding == [0.0, 1.0]
    assert "Skipping corrupt image during CLIP decode" in caplog.text
    assert "CLIP batch failed" in caplog.text


# ---------------------------------------------------------------------------
# 2. Thread-safe lazy ML loaders
# ---------------------------------------------------------------------------


def _call_concurrently(fn, workers: int = 8):
    barrier = threading.Barrier(workers)

    def _worker():
        barrier.wait()
        return fn()

    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(lambda _: _worker(), range(workers)))


def test_rank_lazy_loaders_are_thread_safe(monkeypatch):
    proc_calls = 0
    model_calls = 0
    session_calls = 0

    class _FakeAutoProcessor:
        @staticmethod
        def from_pretrained(_model_id):
            nonlocal proc_calls
            time.sleep(0.02)
            proc_calls += 1
            return object()

    class _FakeModelObj:
        def __init__(self):
            self.eval_called = False

        def eval(self):
            self.eval_called = True

    class _FakeAutoModel:
        @staticmethod
        def from_pretrained(_model_id):
            nonlocal model_calls
            time.sleep(0.02)
            model_calls += 1
            return _FakeModelObj()

    class _FakeOrt:
        class GraphOptimizationLevel:
            ORT_ENABLE_ALL = 99

        class SessionOptions:
            pass

        @staticmethod
        def InferenceSession(_path, sess_options=None, providers=None):
            nonlocal session_calls
            time.sleep(0.02)
            session_calls += 1
            return object()

    monkeypatch.setattr(dino_backend, "processor", None)
    monkeypatch.setattr(dino_backend, "model", None)
    monkeypatch.setattr(dino_backend, "ort_session", None)
    monkeypatch.setattr(dino_backend, "DINO_ONNX_PATH", "/tmp/fake-dino.onnx")
    monkeypatch.setattr(dino_backend, "AutoImageProcessor", _FakeAutoProcessor)
    monkeypatch.setattr(dino_backend, "AutoModel", _FakeAutoModel)
    monkeypatch.setitem(sys.modules, "onnxruntime", _FakeOrt)

    procs = _call_concurrently(dino_backend.get_dino_processor)
    models = _call_concurrently(dino_backend.get_dino_model)
    sessions = _call_concurrently(dino_backend.get_dino_session)

    assert proc_calls == 1
    assert len({id(p) for p in procs}) == 1
    assert model_calls == 1
    assert len({id(m) for m in models}) == 1
    assert models[0].eval_called is True
    assert session_calls == 1
    assert len({id(s) for s in sessions}) == 1


def test_identifier_lazy_loaders_and_cache_are_thread_safe(monkeypatch):
    model_calls = 0
    proc_calls = 0
    concept_calls = 0

    class _FakeClipModelLoader:
        @staticmethod
        def from_pretrained(_model_id):
            nonlocal model_calls
            time.sleep(0.02)
            model_calls += 1
            return SimpleNamespace(
                get_text_features=lambda **kwargs: torch.ones((len(kwargs["text"]), 2), dtype=torch.float32)
            )

    class _FakeClipProcessorLoader:
        @staticmethod
        def from_pretrained(_model_id):
            nonlocal proc_calls
            time.sleep(0.02)
            proc_calls += 1
            return lambda **kwargs: {"text": kwargs.get("text", [])}

    def _fake_precompute(concepts):
        nonlocal concept_calls
        time.sleep(0.02)
        concept_calls += 1
        return np.ones((len(concepts), 2), dtype=np.float32)

    monkeypatch.setattr(identifier, "model", None)
    monkeypatch.setattr(identifier, "processor", None)
    monkeypatch.setattr(identifier, "_concept_embeddings", None)
    monkeypatch.setattr(identifier, "_text_embeddings_cache", {})
    monkeypatch.setattr(identifier, "CLIPModel", _FakeClipModelLoader)
    monkeypatch.setattr(identifier, "CLIPProcessor", _FakeClipProcessorLoader)
    monkeypatch.setattr(identifier, "precompute_concept_embeddings", _fake_precompute)

    models = _call_concurrently(identifier.get_clip_model)
    procs = _call_concurrently(identifier.get_clip_processor)
    concepts = _call_concurrently(identifier.get_concept_embeddings)
    text_vecs = _call_concurrently(lambda: identifier.get_text_embeddings(["linen", "cotton"]))

    assert model_calls == 1
    assert len({id(m) for m in models}) == 1
    assert proc_calls == 1
    assert len({id(p) for p in procs}) == 1
    assert concept_calls == 1
    assert len({id(c) for c in concepts}) == 1
    assert all(v.shape == (2, 2) for v in text_vecs)


# ---------------------------------------------------------------------------
# 3. URL-encoding query params & CDN shard matching
# ---------------------------------------------------------------------------


def test_build_query_params_url_encodes_special_characters():
    request = SimpleNamespace(
        keyword="H&M #vintage 100% linen",
        selectedCategory="",
        selectedColors="",
        selectedSizes="207,208&x=1",
        maxPrice="50#frag",
        selectedConditions="1,2%20",
    )

    qs = scraper.build_query_params(request)

    assert "search_text=H%26M+%23vintage+100%25+linen" in qs
    assert "size_ids[]=207" in qs
    assert "size_ids[]=208%26x%3D1" in qs
    assert "price_to=50%23frag&currency=GBP" in qs
    assert "status_ids[]=1&status_ids[]=2%2520" in qs
    # No unencoded '#' that would truncate query params / &page=N
    assert "#" not in qs


def test_scrape_vinted_pool_accepts_multiple_cdn_shards_and_rejects_non_vinted(monkeypatch):
    html = """
    <html><body>
      <div class="feed-grid__item"><a href="/itm/1"><img src="https://images1.vinted.net/1.jpg" alt="Shard 1"/></a></div>
      <div class="feed-grid__item"><a href="/itm/2"><img src="https://images2.vinted.net/2.jpg" alt="Shard 2"/></a></div>
      <div class="feed-grid__item"><a href="/itm/3"><img data-src="https://images.vinted.net/3.jpg" alt="Bare images"/></a></div>
      <div class="feed-grid__item"><a href="/itm/4"><img src="//images10.vinted.net/4.jpg" alt="Protocol relative"/></a></div>
      <div class="item-box"><a href="/itm/5"><img src="https://evil-vinted.net/5.jpg" alt="Spoofed host"/></a></div>
      <div class="item-box"><a href="/itm/6"><img src="https://example.com/images1.vinted.net/6.jpg" alt="Path spoof"/></a></div>
    </body></html>
    """

    class _FakeRequests:
        def get(self, url, headers=None, impersonate=None, timeout=None):
            return SimpleNamespace(status_code=200, text=html)

    monkeypatch.setattr(scraper, "requests", _FakeRequests())
    items = scraper.scrape_vinted_pool("search_text=linen")

    assert [item.title for item in items] == ["Shard 1", "Shard 2", "Bare images", "Protocol relative"]
    assert all(item.image_url and item.image_url.startswith("https://") for item in items)


# ---------------------------------------------------------------------------
# 4. Closing curl_cffi sessions in native_search
# ---------------------------------------------------------------------------


class _ClosableFakeSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.closed = False

    def _next(self):
        nxt = self.responses.pop(0)
        if isinstance(nxt, Exception):
            raise nxt
        return nxt

    def get(self, url, **kwargs):
        return self._next()

    def post(self, url, **kwargs):
        return self._next()

    def close(self):
        self.closed = True


class _FakeMime:
    def __init__(self):
        self.closed = False

    def addpart(self, **kwargs):
        pass

    def close(self):
        self.closed = True


_RSC_HTML = (
    r'<html><body><script>self.__next_f.push([1,"{\"id\":1,\"productItem\":{\"title\":\"Blue dress\",'
    r'\"url\":\"/items/1-blue\",\"thumbnailUrl\":\"https://images2.vinted.net/1.jpg\"}}"]);</script></body></html>'
)


def test_guest_session_closes_on_non_200_and_exception(monkeypatch):
    bad_status_session = _ClosableFakeSession([SimpleNamespace(status_code=403, text="blocked")])
    monkeypatch.setattr(native, "requests", SimpleNamespace(Session=lambda: bad_status_session))
    with pytest.raises(native.NativeSearchError):
        native.create_guest_session()
    assert bad_status_session.closed is True

    error_session = _ClosableFakeSession([ConnectionError("boom")])
    monkeypatch.setattr(native, "requests", SimpleNamespace(Session=lambda: error_session))
    with pytest.raises(ConnectionError):
        native.create_guest_session()
    assert error_session.closed is True


def test_upload_query_image_always_closes_session(monkeypatch):
    monkeypatch.setattr(native.curl_cffi, "CurlMime", _FakeMime)

    ok_session = _ClosableFakeSession(
        [
            SimpleNamespace(status_code=200),
            SimpleNamespace(status_code=200, json=lambda: {"id": "img_1"}),
        ]
    )
    monkeypatch.setattr(native, "requests", SimpleNamespace(Session=lambda: ok_session))
    assert native.upload_query_image(b"img") == "img_1"
    assert ok_session.closed is True

    fail_session = _ClosableFakeSession(
        [
            SimpleNamespace(status_code=200),
            SimpleNamespace(status_code=500, json=lambda: {}),
        ]
    )
    monkeypatch.setattr(native, "requests", SimpleNamespace(Session=lambda: fail_session))
    with pytest.raises(native.NativeSearchError):
        native.upload_query_image(b"img")
    assert fail_session.closed is True


def test_fetch_image_search_page_always_closes_session(monkeypatch):
    ok_session = _ClosableFakeSession(
        [
            SimpleNamespace(status_code=200),
            SimpleNamespace(status_code=200, text=_RSC_HTML),
        ]
    )
    monkeypatch.setattr(native, "requests", SimpleNamespace(Session=lambda: ok_session))
    page = native.fetch_image_search_page("search_by_image_id=img_1")
    assert len(page.items) == 1
    assert ok_session.closed is True

    empty_session = _ClosableFakeSession(
        [
            SimpleNamespace(status_code=200),
            SimpleNamespace(status_code=200, text="<html>empty</html>"),
        ]
    )
    monkeypatch.setattr(native, "requests", SimpleNamespace(Session=lambda: empty_session))
    with pytest.raises(native.NativeSearchError):
        native.fetch_image_search_page("search_by_image_id=img_1")
    assert empty_session.closed is True
