"""Unit tests for the Modal ML client and `MLBackend` abstraction."""

from __future__ import annotations

import base64
import io
import json
import subprocess
import sys
from pathlib import Path

import httpx
import numpy as np
import pytest
from PIL import Image

import config
import service.ml.ml_backend.ml_backend as ml_backend
import service.ml.ml_backend.modal_ml_backend as modal_ml_backend
from dtos import SearchItem
from service.ml import clip_vectors, dino_backend, identifier, image_fetcher, ml_client
from service.search import anchor
from service.session import background_clip

SERVER_ROOT = Path(__file__).resolve().parents[2]


def _make_png(color: tuple[int, int, int] = (120, 60, 200)) -> bytes:
    img = Image.new("RGB", (8, 8), color)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _unit_vec(dim: int, idx: int = 0) -> list[float]:
    v = [0.0] * dim
    v[idx] = 1.0
    return v


def test_importing_ml_backend_does_not_import_torch_or_transformers():
    """Modal web-tier isolation: importing `ml_backend` must not pull in local ML libraries."""
    code = (
        "import sys, service.ml.ml_backend; "
        "assert 'torch' not in sys.modules, 'torch was imported eagerly'; "
        "assert 'transformers' not in sys.modules, 'transformers was imported eagerly'"
    )
    proc = subprocess.run([sys.executable, "-c", code], cwd=str(SERVER_ROOT), capture_output=True, text=True)
    assert proc.returncode == 0, f"stderr:\n{proc.stderr}"


def test_ml_backend_factory_selects_local_or_modal(monkeypatch):
    monkeypatch.setattr(config, "ML_BACKEND", "local")
    assert isinstance(ml_backend.get_ml_backend(), ml_backend.LocalMLBackend)

    monkeypatch.setattr(config, "ML_BACKEND", "MODAL")
    assert isinstance(ml_backend.get_ml_backend(), ml_backend.ModalMLBackend)

    monkeypatch.setattr(config, "ML_BACKEND", "invalid")
    with pytest.raises(ValueError, match="unknown RS_ML_BACKEND"):
        ml_backend.get_ml_backend()


def test_modal_settings_require_url_and_token(monkeypatch):
    monkeypatch.setattr(config, "MODAL_URL", "")
    monkeypatch.setattr(config, "MODAL_TOKEN", "secret")
    with pytest.raises(RuntimeError, match="RS_MODAL_URL"):
        ml_client.ping_modal()

    monkeypatch.setattr(config, "MODAL_URL", "https://example.modal.run")
    monkeypatch.setattr(config, "MODAL_TOKEN", "")
    with pytest.raises(RuntimeError, match="RS_MODAL_TOKEN"):
        ml_client.ping_modal()


def test_modal_client_endpoints_auth_and_logit_scale(monkeypatch):
    captured: list[tuple[str, str, dict]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = request.read().decode("utf-8")
        payload = json.loads(body) if body else {}
        captured.append((request.url.path, request.headers.get("Authorization", ""), payload))
        if request.url.path == "/ping":
            return httpx.Response(200, json={"status": "ok", "clip_logit_scale": 88.5})
        if request.url.path == "/embed_dino":
            n = len(payload.get("urls") or payload.get("images_b64") or [])
            return httpx.Response(200, json={"embeddings": [_unit_vec(768, 0) for _ in range(n)]})
        if request.url.path == "/embed_clip_images":
            n = len(payload.get("urls") or payload.get("images_b64") or [])
            return httpx.Response(
                200,
                json={"embeddings": [_unit_vec(512, 1) for _ in range(n)], "logit_scale": 92.0},
            )
        if request.url.path == "/embed_clip_text":
            n = len(payload["texts"])
            return httpx.Response(
                200,
                json={"embeddings": [_unit_vec(512, 2) for _ in range(n)], "logit_scale": 95.0},
            )
        return httpx.Response(404)

    monkeypatch.setattr(config, "MODAL_URL", "https://stub.modal.run/")
    monkeypatch.setattr(config, "MODAL_TOKEN", "top-secret-token")
    monkeypatch.setattr(ml_client, "_clip_logit_scale", ml_client.DEFAULT_CLIP_LOGIT_SCALE)
    monkeypatch.setattr(ml_client, "_http_client", httpx.Client(transport=httpx.MockTransport(handler)))

    ping_res = ml_client.ping_modal()
    assert ping_res["status"] == "ok"
    assert ml_client.get_modal_clip_logit_scale() == pytest.approx(88.5)

    dino_vecs = ml_client.embed_dino_urls(["https://cdn/1.jpg", "https://cdn/2.jpg"])
    assert len(dino_vecs) == 2

    clip_img_vecs = ml_client.embed_clip_image_bytes([b"abc"])
    assert len(clip_img_vecs) == 1
    assert ml_client.get_modal_clip_logit_scale() == pytest.approx(92.0)

    clip_txt_vecs = ml_client.embed_clip_texts(["coat", "dress"])
    assert clip_txt_vecs.shape == (2, 512)
    assert ml_client.get_modal_clip_logit_scale() == pytest.approx(95.0)

    assert all(auth == "Bearer top-secret-token" for _, auth, _ in captured)
    assert captured[2][2]["images_b64"] == [base64.b64encode(b"abc").decode("ascii")]


def test_modal_client_edge_cases_and_retries(monkeypatch):
    monkeypatch.setattr(config, "MODAL_URL", "https://stub.modal.run")
    monkeypatch.setattr(config, "MODAL_TOKEN", "tok")
    monkeypatch.setattr(ml_client, "_RETRY_BACKOFF_SECONDS", 0.0)

    # Empty list inputs short-circuit without HTTP calls.
    monkeypatch.setattr(
        ml_client, "_http_client", httpx.Client(transport=httpx.MockTransport(lambda _r: pytest.fail()))
    )
    assert ml_client.embed_dino_urls([]) == []
    assert ml_client.embed_dino_bytes([]) == []
    assert ml_client.embed_clip_image_urls([]) == []
    assert ml_client.embed_clip_image_bytes([]) == []
    assert ml_client.embed_clip_texts([]).shape == (0, 512)

    # Boolean logit_scale must be ignored.
    monkeypatch.setattr(ml_client, "_clip_logit_scale", 100.0)
    ml_client._update_logit_scale({"logit_scale": True})
    assert ml_client.get_modal_clip_logit_scale() == pytest.approx(100.0)

    # Transient 503 retries once and succeeds.
    attempts = {"count": 0}

    def flaky_503(_request: httpx.Request) -> httpx.Response:
        attempts["count"] += 1
        if attempts["count"] == 1:
            return httpx.Response(503, text="cold start")
        return httpx.Response(200, json={"status": "ok"})

    monkeypatch.setattr(ml_client, "_http_client", httpx.Client(transport=httpx.MockTransport(flaky_503)))
    assert ml_client.ping_modal()["status"] == "ok"
    assert attempts["count"] == 2

    # Transient transport error retries once and succeeds.
    transport_attempts = {"count": 0}

    def flaky_transport(_request: httpx.Request) -> httpx.Response:
        transport_attempts["count"] += 1
        if transport_attempts["count"] == 1:
            raise httpx.ConnectError("stale socket")
        return httpx.Response(200, json={"status": "ok"})

    monkeypatch.setattr(ml_client, "_http_client", httpx.Client(transport=httpx.MockTransport(flaky_transport)))
    assert ml_client.ping_modal()["status"] == "ok"
    assert transport_attempts["count"] == 2

    # Non-transient 401 raises immediately without retry.
    auth_attempts = {"count": 0}

    def unauth(_request: httpx.Request) -> httpx.Response:
        auth_attempts["count"] += 1
        return httpx.Response(401, json={"detail": "bad token"})

    monkeypatch.setattr(ml_client, "_http_client", httpx.Client(transport=httpx.MockTransport(unauth)))
    with pytest.raises(httpx.HTTPStatusError):
        ml_client.ping_modal()
    assert auth_attempts["count"] == 1

    # Non-dict JSON and null text embedding raise ValueError.
    monkeypatch.setattr(
        ml_client, "_http_client", httpx.Client(transport=httpx.MockTransport(lambda _r: httpx.Response(200, json=[])))
    )
    with pytest.raises(ValueError, match="non-object"):
        ml_client.ping_modal()

    monkeypatch.setattr(
        ml_client,
        "_http_client",
        httpx.Client(transport=httpx.MockTransport(lambda _r: httpx.Response(200, json={"embeddings": [None]}))),
    )
    with pytest.raises(ValueError, match="null embedding"):
        ml_client.embed_clip_texts(["coat"])

    # Length mismatch raises ValueError.
    monkeypatch.setattr(
        ml_client,
        "_http_client",
        httpx.Client(
            transport=httpx.MockTransport(lambda _r: httpx.Response(200, json={"embeddings": [_unit_vec(768, 0)]}))
        ),
    )
    with pytest.raises(ValueError, match="expected 2"):
        ml_client.embed_dino_urls(["https://cdn/1.jpg", "https://cdn/2.jpg"])


def test_modal_client_chunks_requests_exceeding_modal_limits(monkeypatch):
    monkeypatch.setattr(config, "MODAL_URL", "https://stub.modal.run")
    monkeypatch.setattr(config, "MODAL_TOKEN", "tok")
    monkeypatch.setattr(ml_client, "MAX_IMAGE_ITEMS_PER_REQUEST", 2)
    monkeypatch.setattr(ml_client, "MAX_TEXT_ITEMS_PER_REQUEST", 3)

    batch_sizes: list[tuple[str, int]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.read().decode("utf-8"))
        if request.url.path == "/embed_dino":
            n = len(payload["urls"])
            batch_sizes.append(("/embed_dino", n))
            return httpx.Response(200, json={"embeddings": [_unit_vec(768, 0) for _ in range(n)]})
        if request.url.path == "/embed_clip_text":
            n = len(payload["texts"])
            batch_sizes.append(("/embed_clip_text", n))
            return httpx.Response(200, json={"embeddings": [_unit_vec(512, 0) for _ in range(n)]})
        return httpx.Response(404)

    monkeypatch.setattr(ml_client, "_http_client", httpx.Client(transport=httpx.MockTransport(handler)))

    dino_res = ml_client.embed_dino_urls([f"https://cdn/{i}.jpg" for i in range(5)])
    assert len(dino_res) == 5
    text_res = ml_client.embed_clip_texts([f"t{i}" for i in range(7)])
    assert text_res.shape == (7, 512)
    assert batch_sizes == [
        ("/embed_dino", 2),
        ("/embed_dino", 2),
        ("/embed_dino", 1),
        ("/embed_clip_text", 3),
        ("/embed_clip_text", 3),
        ("/embed_clip_text", 1),
    ]


def test_modal_backend_rank_pool_skips_local_downloads_nulls_and_bad_shapes(monkeypatch):
    monkeypatch.setattr(config, "ML_BACKEND", "modal")
    monkeypatch.setattr(modal_ml_backend, "get_embedding_by_upload_id", lambda _uid: _unit_vec(768, 0))
    monkeypatch.setattr(
        image_fetcher,
        "download_images",
        lambda _items: pytest.fail("Modal mode must not download candidate images on the web tier"),
    )
    monkeypatch.setattr(
        dino_backend,
        "get_dino_model",
        lambda: pytest.fail("Modal mode must not load local DINO"),
    )

    seen_urls: list[str] = []

    def fake_embed_dino_urls(urls, *, greyscale=True):
        assert greyscale is True
        seen_urls.extend(urls)
        return [_unit_vec(768, 0), None, [0.1, 0.2], _unit_vec(768, 1)]

    monkeypatch.setattr(ml_client, "embed_dino_urls", fake_embed_dino_urls)

    items = [
        SearchItem(title="match", url="/i/1", image_url="https://cdn/1.jpg"),
        SearchItem(title="broken", url="/i/2", image_url="https://cdn/2.jpg"),
        SearchItem(title="wrong-dim", url="/i/bad-dim", image_url="https://cdn/bad-dim.jpg"),
        SearchItem(title="other", url="/i/3", image_url="https://cdn/3.jpg"),
        SearchItem(title="no-img", url="/i/4", image_url=""),
    ]
    result = ml_backend.process_and_rank_pool(items, upload_id=1)

    assert seen_urls == ["https://cdn/1.jpg", "https://cdn/2.jpg", "https://cdn/bad-dim.jpg", "https://cdn/3.jpg"]
    assert [it.url for it in result] == ["/i/1", "/i/3"]
    assert result[0].similarity_score == pytest.approx(1.0)
    assert result[1].similarity_score == pytest.approx(0.0)


def test_modal_backend_legacy_anchor_fallback_uses_modal_not_local_dino(monkeypatch):
    monkeypatch.setattr(config, "ML_BACKEND", "modal")
    monkeypatch.setattr(config, "SAVE_UPLOAD_IMAGES", True)
    monkeypatch.setattr(modal_ml_backend, "get_embedding_by_upload_id", lambda _uid: None)
    monkeypatch.setattr(modal_ml_backend, "get_upload_bytes_by_id", lambda _uid: b"legacy-anchor")
    inserted: list[tuple[int, list[float]]] = []
    monkeypatch.setattr(modal_ml_backend, "insert_embedding_for_upload", lambda uid, vec: inserted.append((uid, vec)))
    monkeypatch.setattr(
        anchor,
        "process_and_normalise",
        lambda _b: pytest.fail("Modal anchor fallback must not invoke local DINO"),
    )
    monkeypatch.setattr(ml_client, "embed_dino_bytes", lambda blobs, *, greyscale=True: [_unit_vec(768, 0)])
    monkeypatch.setattr(ml_client, "embed_dino_urls", lambda urls, *, greyscale=True: [_unit_vec(768, 0)])

    items = [SearchItem(title="match", url="/i/1", image_url="https://cdn/1.jpg")]
    result = ml_backend.process_and_rank_pool(items, upload_id=77)
    assert len(result) == 1
    assert result[0].similarity_score == pytest.approx(1.0)
    assert len(inserted) == 1 and inserted[0][0] == 77


def test_modal_backend_rank_pool_fails_soft_on_modal_error(monkeypatch):
    monkeypatch.setattr(config, "ML_BACKEND", "modal")
    monkeypatch.setattr(modal_ml_backend, "get_embedding_by_upload_id", lambda _uid: _unit_vec(768, 0))
    monkeypatch.setattr(
        ml_client,
        "embed_dino_urls",
        lambda _urls, *, greyscale=True: (_ for _ in ()).throw(httpx.ReadTimeout("timeout")),
    )

    items = [SearchItem(title="a", url="/i/1", image_url="https://cdn/1.jpg")]
    assert ml_backend.process_and_rank_pool(items, upload_id=1) == []


def test_modal_backend_analyze_anchor_reuses_rgb_clip_vector(monkeypatch):
    monkeypatch.setattr(config, "ML_BACKEND", "modal")
    monkeypatch.setattr(ml_backend._MODAL_BACKEND, "_text_cache", {})
    monkeypatch.setattr(
        identifier,
        "get_clip_model",
        lambda: pytest.fail("Modal mode must not load local CLIPModel"),
    )

    clip_image_calls: list[int] = []
    dino_byte_calls: list[int] = []
    text_calls: list[int] = []

    def fake_embed_images(blobs, *, greyscale=False):
        clip_image_calls.append(len(blobs))
        return [_unit_vec(512, 0) for _ in blobs]

    def fake_embed_dino(blobs, *, greyscale=True):
        dino_byte_calls.append(len(blobs))
        return [_unit_vec(768, 2) for _ in blobs]

    def fake_embed_texts(texts):
        text_calls.append(len(texts))
        return np.asarray([_unit_vec(512, 0 if i == 0 else 1) for i in range(len(texts))], dtype=np.float32)

    monkeypatch.setattr(ml_client, "embed_clip_image_bytes", fake_embed_images)
    monkeypatch.setattr(ml_client, "embed_dino_bytes", fake_embed_dino)
    monkeypatch.setattr(ml_client, "embed_clip_texts", fake_embed_texts)

    png = _make_png()
    backend = ml_backend.get_ml_backend()
    payload, dino_vec, clip_vec = backend.analyze_anchor(png)

    assert "archetype" in payload
    assert len(dino_vec) == 768
    assert len(clip_vec) == 512
    # Single batched CLIP image call for RGB+greyscale (reused for clip_vec) + single DINO call.
    assert clip_image_calls == [2]
    assert dino_byte_calls == [1]

    # Second call reuses cached text embeddings from FastAPI memory.
    before_text_calls = len(text_calls)
    backend.analyze_anchor(png)
    assert len(text_calls) == before_text_calls


def test_modal_backend_warm_pings_modal_and_preloads_concepts(monkeypatch):
    monkeypatch.setattr(config, "ML_BACKEND", "modal")
    monkeypatch.setattr(ml_backend._MODAL_BACKEND, "_text_cache", {})
    pinged = []
    monkeypatch.setattr(ml_client, "ping_modal", lambda: pinged.append(True) or {"status": "ok"})
    monkeypatch.setattr(
        ml_client,
        "embed_clip_texts",
        lambda texts: np.asarray([_unit_vec(512, 0) for _ in texts], dtype=np.float32),
    )

    ml_backend.get_ml_backend().warm()
    assert pinged == [True]
    assert tuple(modal_ml_backend._CONCEPT_VOCABULARY) in ml_backend._MODAL_BACKEND._text_cache


def test_speculative_warm_is_fail_soft_on_modal_error(monkeypatch):
    monkeypatch.setattr(config, "ML_BACKEND", "modal")
    monkeypatch.setattr(ml_backend, "_last_warm_monotonic", None)
    monkeypatch.setattr(
        ml_client,
        "ping_modal",
        lambda *, timeout=None: (_ for _ in ()).throw(httpx.ReadTimeout("timeout")),
    )
    assert ml_backend.request_speculative_warm() == "warming"
    assert ml_backend.request_speculative_warm() == "cooldown"
    ml_backend.run_speculative_warm()  # must not raise from BackgroundTasks


def test_background_clip_and_lazy_clip_vectors_batch_via_modal(monkeypatch):
    monkeypatch.setattr(config, "ML_BACKEND", "modal")
    items = [
        SearchItem(title="a", url="/i/1", image_url="https://cdn/1.jpg"),
        SearchItem(title="b", url="/i/2", image_url="https://cdn/2.jpg"),
    ]
    persisted: list[tuple[str, list[float]]] = []

    monkeypatch.setattr(
        ml_client,
        "embed_clip_image_urls",
        lambda urls, *, greyscale=False: [_unit_vec(512, 0), None],
    )
    monkeypatch.setattr(
        "model.repository.search_items.update_item_clip_embedding",
        lambda url, vec: persisted.append((url, vec)),
    )

    encoded, failed = clip_vectors.ensure_clip_embeddings(items, query_id=42)
    assert (encoded, failed) == (1, 1)
    assert items[0].clip_embedding is not None
    assert items[1].clip_embedding is None
    assert [u for u, _ in persisted] == ["/i/1"]

    item3 = SearchItem(title="c", url="/i/3", image_url="https://cdn/3.jpg")
    bg_persisted: list[str] = []
    monkeypatch.setattr(background_clip, "get_results_by_query_id", lambda _qid: [item3])
    monkeypatch.setattr(
        ml_client,
        "embed_clip_image_urls",
        lambda urls, *, greyscale=False: [_unit_vec(512, 4)],
    )
    monkeypatch.setattr(
        background_clip,
        "update_item_clip_embedding",
        lambda url, _vec: bg_persisted.append(url),
    )

    background_clip.backfill_clip_for_query(99)
    assert bg_persisted == ["/i/3"]
