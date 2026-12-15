"""E2E: full journeys running with `RS_ML_BACKEND=modal` against a hermetic Modal HTTP stub."""

from __future__ import annotations

import base64
import hashlib
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import numpy as np
import pytest

import config
import service.ml.dino_backend as dino_backend
import service.ml.identifier as identifier
import service.ml.ml_backend.ml_backend as ml_backend
import service.ml.ml_client as ml_client
from service.ml.clip_vectors import CLIP_DIM
from service.search.scoring import DINO_DIM
from tests.e2e.flow_recorder import flow_title

SUITE_TITLE = "Modal ML backend"

KEYWORD_FIELDS = {
    "keyword": "blue dress",
    "selectedSizes": "",
    "selectedCategory": "",
    "selectedColors": "",
    "maxPrice": "",
    "selectedConditions": "",
}


def _det_unit(seed: bytes, dim: int) -> list[float]:
    rng = np.random.RandomState(int.from_bytes(hashlib.sha256(seed).digest()[:4], "big"))
    vec = rng.randn(dim).astype(np.float32)
    vec = vec / np.linalg.norm(vec)
    return vec.tolist()


class ModalStub:
    """Local HTTP server mimicking `modal_ml/app.py` with bearer auth and call recording."""

    def __init__(self, token: str = "test-modal-token"):
        self.token = token
        self.calls: list[tuple[str, dict]] = []
        self.fail_urls: set[str] = set()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self._thread.start()

    def _handler(self):
        stub = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def do_POST(self):
                auth = self.headers.get("Authorization", "")
                if auth != f"Bearer {stub.token}":
                    self._send_json(401, {"detail": "Unauthorized"})
                    return
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length) if length else b"{}"
                payload = json.loads(raw.decode("utf-8"))
                stub.calls.append((self.path, payload))

                if self.path == "/ping":
                    self._send_json(200, {"status": "ok", "device": "cuda", "clip_logit_scale": 100.0})
                    return
                if self.path == "/embed_dino":
                    embeddings = stub._embed_items(payload, DINO_DIM)
                    self._send_json(200, {"embeddings": embeddings})
                    return
                if self.path == "/embed_clip_images":
                    embeddings = stub._embed_items(payload, CLIP_DIM)
                    self._send_json(200, {"embeddings": embeddings, "logit_scale": 100.0})
                    return
                if self.path == "/embed_clip_text":
                    texts = payload.get("texts", [])
                    embeddings = [_det_unit(f"text:{t}".encode(), CLIP_DIM) for t in texts]
                    self._send_json(200, {"embeddings": embeddings, "logit_scale": 100.0})
                    return
                self._send_json(404, {"detail": "Not found"})

            def _send_json(self, status: int, body: dict):
                encoded = json.dumps(body).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)

        return Handler

    def _embed_items(self, payload: dict, dim: int) -> list[list[float] | None]:
        if payload.get("images_b64") is not None:
            return [_det_unit(base64.b64decode(b64), dim) for b64 in payload["images_b64"]]
        urls = payload.get("urls") or []
        out: list[list[float] | None] = []
        for url in urls:
            if not url or url in self.fail_urls:
                out.append(None)
            else:
                out.append(_det_unit(f"url:{url}".encode(), dim))
        return out

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self._thread.join(timeout=2)


@pytest.fixture
def modal_stub(monkeypatch):
    stub = ModalStub()
    monkeypatch.setattr(config, "ML_BACKEND", "modal")
    monkeypatch.setattr(config, "MODAL_URL", stub.base)
    monkeypatch.setattr(config, "MODAL_TOKEN", stub.token)
    monkeypatch.setattr(ml_client, "_http_client", None)
    monkeypatch.setattr(ml_backend._MODAL_BACKEND, "_text_cache", {})
    monkeypatch.setattr(ml_backend, "_last_warm_monotonic", None)
    monkeypatch.setattr(identifier, "_text_embeddings_cache", {})
    monkeypatch.setattr(identifier, "_concept_embeddings", None)
    # Prove local ML models and local candidate image downloads are never touched in modal mode.
    monkeypatch.setattr(dino_backend, "get_dino_model", lambda: pytest.fail("local DINO must not load in modal mode"))
    monkeypatch.setattr(
        dino_backend, "get_dino_session", lambda: pytest.fail("local ONNX must not load in modal mode")
    )
    monkeypatch.setattr(identifier, "get_clip_model", lambda: pytest.fail("local CLIP must not load in modal mode"))
    try:
        yield stub
    finally:
        if ml_client._http_client is not None:
            ml_client._http_client.close()
            ml_client._http_client = None
        stub.close()


@flow_title("Run full image search, fetch more, rerank, and trait profile via Modal GPU backend")
def test_modal_backend_end_to_end_image_search_and_feedback(client, db, vinted, modal_stub, png_bytes):
    analyze = client.post("/analyze", files={"file": ("anchor.png", png_bytes("modal-anchor"), "image/png")})
    assert analyze.status_code == 200
    token = analyze.json()["token"]
    headers = {"X-Session-Token": token}

    initial = client.post("/fetch_initial", json=KEYWORD_FIELDS, headers=headers)
    assert initial.status_code == 200
    pool = initial.json()["pool"]
    assert len(pool) == 5

    first_more = client.post("/fetch_more", headers=headers)
    assert first_more.status_code == 200
    assert first_more.json() == {"added": 0, "exhausted": False}

    page2_more = client.post("/fetch_more", headers=headers)
    assert page2_more.status_code == 200
    assert page2_more.json() == {"added": 5, "exhausted": False}

    chosen_url = pool[0]["url"]
    rerank = client.post(
        "/rerank_batch",
        json={"feedback": [{"item_url": chosen_url, "feedback_type": "MORE", "aesthetic": "minimalist"}]},
        headers=headers,
    )
    assert rerank.status_code == 200
    assert len(rerank.json()["pool"]) == 10

    profile = client.get("/trait-profile", params={"item_url": chosen_url}, headers=headers)
    assert profile.status_code == 200
    assert profile.json()["count"] == 10

    paths = {path for path, _ in modal_stub.calls}
    assert {"/embed_dino", "/embed_clip_images", "/embed_clip_text"} <= paths


@flow_title("Run keyword search via Modal GPU backend while skipping failed candidate images")
def test_modal_backend_keyword_search_skips_failed_images(client, vinted, modal_stub):
    modal_stub.fail_urls.add("https://images1.vinted.net/keyword-1.jpg")

    response = client.post("/search_keyword", json=KEYWORD_FIELDS)
    assert response.status_code == 200
    body = response.json()
    assert body["token"].startswith("rs_")
    urls = [item["url"] for item in body["pool"]]
    assert len(urls) == 4
    assert all("keyword-1" not in u for u in urls)


@flow_title("Speculatively pre-warm Modal GPU on POST /warm with server-side cooldown")
def test_warm_endpoint_debounces_modal_pings_and_noops_locally(client, modal_stub, monkeypatch):
    first = client.post("/warm")
    assert first.status_code == 202
    assert first.json() == {"status": "warming"}
    assert [path for path, _ in modal_stub.calls] == ["/ping"]

    second = client.post("/warm")
    assert second.status_code == 202
    assert second.json() == {"status": "cooldown"}
    assert [path for path, _ in modal_stub.calls] == ["/ping"]

    monkeypatch.setattr(config, "ML_BACKEND", "local")
    local_resp = client.post("/warm")
    assert local_resp.status_code == 202
    assert local_resp.json() == {"status": "noop"}
    assert [path for path, _ in modal_stub.calls] == ["/ping"]
