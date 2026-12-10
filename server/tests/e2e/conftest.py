"""Hermetic E2E harness: real app stack, stubbed Vinted, fake ML, temp SQLite.

- ``client`` runs the real ASGI app through ``fastapi.testclient.TestClient`` (lifespan
  applies Alembic migrations) against a temp ``RS_DB_PATH``-equivalent DB.
- ``vinted`` serves canned Vinted responses (guest homepage, query-image upload, native
  RSC catalog + keyword HTML catalog, fault switches) on a local stub HTTP server, so the
  real curl_cffi call sites run over real HTTP.
- ``fake_ml`` replaces the DINOv2/FashionCLIP singletons with deterministic hash-based
  vectors (same space for anchor + candidates) and the image CDN with generated PNGs.
"""

import hashlib
import io
import json
import sqlite3
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import numpy as np
import pytest
import torch
from fastapi.testclient import TestClient
from PIL import Image

import config
import main
import service.eval_db as eval_db
import service.identifier as identifier
import service.native_search as native_search
import service.rank as rank
import service.scraper as scraper
from model.repository import constants as repo_constants
from service.clip_vectors import CLIP_DIM
from service.scoring import DINO_DIM

TOKEN_PREFIX = "rs_"


def _unit(seed: bytes, dim: int) -> np.ndarray:
    """Deterministic unit vector from a seed (stable across runs and processes)."""
    rng = np.random.RandomState(int.from_bytes(hashlib.sha256(seed).digest()[:4], "big"))
    vector = rng.randn(dim).astype(np.float32)
    return vector / np.linalg.norm(vector)


def _signature_tensor(seeds: list[bytes]) -> torch.Tensor:
    rows = [np.frombuffer(hashlib.sha256(seed).digest()[:16], dtype=np.uint8).astype(np.float32) for seed in seeds]
    return torch.from_numpy(np.stack(rows))


def _vectors(signatures: torch.Tensor, dim: int) -> torch.Tensor:
    rows = [_unit(signatures[i].numpy().astype(np.uint8).tobytes(), dim) for i in range(signatures.shape[0])]
    return torch.from_numpy(np.stack(rows))


def _png_bytes(seed: str) -> bytes:
    digest = hashlib.sha256(seed.encode()).digest()
    image = Image.new("RGB", (8, 8), (digest[0], digest[1], digest[2]))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _rsc_page(page: int, per_page: int, total_pages: int) -> str:
    """Escaped Next.js RSC payload parsed by ``native_search.parse_catalog_html``."""
    chunks = []
    for n in range(per_page):
        idx = (page - 1) * per_page + n
        chunks.append(
            '\\"productItem\\":{'
            f'\\"title\\":\\"Native item {idx}\\",'
            f'\\"url\\":\\"\\/items\\/native-{idx}\\",'
            f'\\"thumbnailUrl\\":\\"https:\\/\\/images1.vinted.net\\/native-{idx}.jpg\\",'
            f'\\"catalogTracking\\":{{\\"searchScore\\":{1000 - idx}}}'
            '}'
        )
    chunks.append(f'\\"total_pages\\":{total_pages}')
    return '<html><body><script>self.__next_f.push([1,"' + "".join(chunks) + '"])</script></body></html>'


def _keyword_page(page: int, per_page: int) -> str:
    divs = []
    for n in range(per_page):
        idx = (page - 1) * per_page + n
        divs.append(
            '<div class="feed-grid__item">'
            f'<img src="https://images1.vinted.net/keyword-{idx}.jpg" alt="Keyword item {idx}">'
            f'<a href="/items/keyword-{idx}"></a>'
            '</div>'
        )
    return f"<html><body>{''.join(divs)}</body></html>"


class VintedStub:
    """Canned Vinted with per-test fault switches and request recording."""

    def __init__(self, per_page: int = 5, total_pages: int = 4):
        self.per_page = per_page
        self.total_pages = total_pages
        self.upload_status = 200
        self.native_status = 200
        self.keyword_status = 200
        self.uploads: list[tuple[bytes, str]] = []
        self.catalog_queries: list[dict] = []

    def handler(self):
        stub = self

        class _Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _send(self, status, body, content_type="text/html"):
                data = body.encode() if isinstance(body, str) else body
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                parsed = urllib.parse.urlparse(self.path)
                if parsed.path == "/":
                    self.send_response(200)
                    self.send_header("Set-Cookie", "vinted_guest=stub")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                elif parsed.path == "/catalog":
                    params = urllib.parse.parse_qs(parsed.query)
                    stub.catalog_queries.append(params)
                    page = int(params.get("page", ["1"])[0])
                    if "search_text" in params:
                        body = _keyword_page(page, stub.per_page) if stub.keyword_status == 200 else "blocked"
                        self._send(stub.keyword_status, body)
                    else:
                        body = _rsc_page(page, stub.per_page, stub.total_pages) if stub.native_status == 200 else "blocked"
                        self._send(stub.native_status, body)
                else:
                    self._send(404, "not found")

            def do_POST(self):
                parsed = urllib.parse.urlparse(self.path)
                if parsed.path == "/images/public/api/v2/images":
                    length = int(self.headers.get("Content-Length") or 0)
                    stub.uploads.append((self.rfile.read(length), self.headers.get("Content-Type", "")))
                    if stub.upload_status == 200:
                        self._send(200, json.dumps({"id": "06_stub"}), "application/json")
                    else:
                        self._send(stub.upload_status, "denied")
                else:
                    self._send(404, "not found")

        return _Handler


class _FakeDINOProcessor:
    def __call__(self, images=None, return_tensors=None):
        if not isinstance(images, (list, tuple)):
            images = [images]
        return {"pixel_values": _signature_tensor([image.tobytes() for image in images])}


class _FakeDINOModel:
    def __call__(self, pixel_values=None, **_):
        return SimpleNamespace(pooler_output=_vectors(pixel_values, DINO_DIM))


class _FakeCLIPProcessor:
    def __call__(self, images=None, text=None, return_tensors=None, padding=None):
        if images is not None:
            if not isinstance(images, (list, tuple)):
                images = [images]
            return {"pixel_values": _signature_tensor([image.tobytes() for image in images])}
        return {"text_signature": _signature_tensor([label.encode() for label in text])}


class _FakeCLIPModel:
    logit_scale = torch.tensor(1.0)

    def get_image_features(self, pixel_values=None, **_):
        return _vectors(pixel_values, CLIP_DIM)

    def get_text_features(self, text_signature=None, **_):
        return _vectors(text_signature, CLIP_DIM)


@pytest.fixture
def png_bytes():
    """Deterministic PNG bytes for a URL/label seed (the stand-in image CDN)."""
    return _png_bytes


@pytest.fixture
def db_path(tmp_path, monkeypatch):
    """Temp SQLite DB wired through every import-time binding (config, constants, eval_db)."""
    path = tmp_path / "e2e.db"
    monkeypatch.setattr(config, "DB_PATH", str(path))
    monkeypatch.setattr(repo_constants, "DB", str(path))
    monkeypatch.setattr(eval_db, "DB", str(path))
    monkeypatch.setattr(eval_db, "UPLOADS_PATH", str(tmp_path / "uploads"))
    return path


@pytest.fixture
def db(db_path):
    """Read helper for DB side-effect assertions."""

    def rows(query, params=()):
        with sqlite3.connect(db_path) as conn:
            return conn.execute(query, params).fetchall()

    return rows


@pytest.fixture
def client(db_path):
    """Real app over real HTTP semantics; lifespan migrates the temp DB."""
    with TestClient(main.app) as test_client:
        yield test_client


@pytest.fixture
def vinted(monkeypatch):
    """Local stub Vinted wired into native_search/scraper via the host overrides."""
    stub = VintedStub()
    server = ThreadingHTTPServer(("127.0.0.1", 0), stub.handler())
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    stub.base = base
    monkeypatch.setattr(native_search, "VINTED_HOST", base)
    monkeypatch.setattr(native_search, "API_HOST", base)
    monkeypatch.setattr(scraper, "VINTED_HOST", base)
    yield stub
    server.shutdown()
    server.server_close()


@pytest.fixture
def fake_ml(monkeypatch):
    """Deterministic DINOv2/FashionCLIP fakes + stubbed image downloads."""
    monkeypatch.setattr(rank, "DINO_BACKEND", "torch")
    monkeypatch.setattr(rank, "get_dino_processor", lambda: _FakeDINOProcessor())
    monkeypatch.setattr(rank, "get_dino_model", lambda: _FakeDINOModel())
    monkeypatch.setattr(identifier, "model", _FakeCLIPModel())
    monkeypatch.setattr(identifier, "processor", _FakeCLIPProcessor())
    monkeypatch.setattr(rank, "fetch_image_bytes_from_item", lambda item: _png_bytes(item.url))
    monkeypatch.setattr(rank, "fetch_image_bytes_from_url", lambda url: _png_bytes(url))
