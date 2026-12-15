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
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
import torch
from fastapi.testclient import TestClient
from PIL import Image

import config
import main
import service.eval_db as eval_db
import service.ml.dino_backend as dino_backend
import service.ml.identifier as identifier
import service.ml.image_fetcher as image_fetcher
import service.vinted.native_search as native_search
import service.vinted.scraper as scraper
from model.repository import constants as repo_constants
from service.ml.clip_vectors import CLIP_DIM
from service.search.scoring import DINO_DIM
from tests.e2e.flow_recorder import (
    FlowRecorder,
    format_http_request_detail,
    format_http_response_detail,
    parse_sql_operation,
    summarize_http_request,
    summarize_http_response,
)

TOKEN_PREFIX = "rs_"

_REAL_FETCH_IMAGE_FROM_ITEM = image_fetcher.fetch_image_bytes_from_item
_REAL_FETCH_IMAGE_FROM_URL = image_fetcher.fetch_image_bytes_from_url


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


_STUB_BRANDS = ("Shein", "AllSaints", "Zara", "Primark", "Mango")


def _rsc_page(page: int, per_page: int, total_pages: int) -> str:
    """Escaped Next.js RSC payload parsed by ``native_search.parse_catalog_html``."""
    chunks = []
    for n in range(per_page):
        idx = (page - 1) * per_page + n
        brand = _STUB_BRANDS[idx % len(_STUB_BRANDS)]
        chunks.append(
            '\\"productItem\\":{'
            f'\\"title\\":\\"Native item {idx}\\",'
            f'\\"url\\":\\"\\/items\\/native-{idx}\\",'
            f'\\"thumbnailUrl\\":\\"https:\\/\\/images1.vinted.net\\/native-{idx}.jpg\\",'
            f'\\"itemBox\\":{{\\"firstLine\\":\\"{brand}\\",\\"accessibilityLabel\\":\\"Native item {idx}, brand: {brand}\\"}},'
            f'\\"catalogTracking\\":{{\\"searchScore\\":{1000 - idx}}}'
            "}"
        )
    chunks.append(f'\\"total_pages\\":{total_pages}')
    return '<html><body><script>self.__next_f.push([1,"' + "".join(chunks) + '"])</script></body></html>'


def _keyword_page(page: int, per_page: int) -> str:
    divs = []
    for n in range(per_page):
        idx = (page - 1) * per_page + n
        brand = _STUB_BRANDS[idx % len(_STUB_BRANDS)]
        divs.append(
            '<div class="feed-grid__item">'
            f'<img src="https://images1.vinted.net/keyword-{idx}.jpg" alt="Keyword item {idx}, brand: {brand}">'
            f'<a href="/items/keyword-{idx}"></a>'
            "</div>"
        )
    return f"<html><body>{''.join(divs)}</body></html>"


class VintedStub:
    """Canned Vinted with per-test fault switches and request recording."""

    def __init__(self, per_page: int = 5, total_pages: int = 4, recorder: FlowRecorder | None = None):
        self.per_page = per_page
        self.total_pages = total_pages
        self.upload_status = 200
        self.native_status = 200
        self.keyword_status = 200
        self.uploads: list[tuple[bytes, str]] = []
        self.catalog_queries: list[dict] = []
        self.recorder = recorder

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
                    if stub.recorder:
                        stub.recorder.record("FastAPI", "Vinted", "GET / (guest session)")
                        stub.recorder.record("Vinted", "FastAPI", "200 (guest cookie)", dashed=True)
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
                        if stub.recorder:
                            stub.recorder.record(
                                "FastAPI",
                                "Vinted",
                                f"GET /catalog (keyword, page {page})",
                                detail=f"GET {self.path}",
                            )
                            resp = (
                                f"200 ({stub.per_page} items)"
                                if stub.keyword_status == 200
                                else str(stub.keyword_status)
                            )
                            stub.recorder.record("Vinted", "FastAPI", resp, dashed=True)
                        self._send(stub.keyword_status, body)
                    else:
                        body = (
                            _rsc_page(page, stub.per_page, stub.total_pages) if stub.native_status == 200 else "blocked"
                        )
                        if stub.recorder:
                            stub.recorder.record(
                                "FastAPI",
                                "Vinted",
                                f"GET /catalog (native, page {page})",
                                detail=f"GET {self.path}",
                            )
                            resp = (
                                f"200 ({stub.per_page} items)" if stub.native_status == 200 else str(stub.native_status)
                            )
                            stub.recorder.record("Vinted", "FastAPI", resp, dashed=True)
                        self._send(stub.native_status, body)
                else:
                    self._send(404, "not found")

            def do_POST(self):
                parsed = urllib.parse.urlparse(self.path)
                if parsed.path == "/images/public/api/v2/images":
                    length = int(self.headers.get("Content-Length") or 0)
                    stub.uploads.append((self.rfile.read(length), self.headers.get("Content-Type", "")))
                    if stub.upload_status == 200:
                        if stub.recorder:
                            stub.recorder.record("FastAPI", "Vinted", "POST query image upload")
                            stub.recorder.record("Vinted", "FastAPI", "200 (image_id)", dashed=True)
                        self._send(200, json.dumps({"id": "06_stub"}), "application/json")
                    else:
                        if stub.recorder:
                            stub.recorder.record("FastAPI", "Vinted", "POST query image upload")
                            stub.recorder.record("Vinted", "FastAPI", str(stub.upload_status), dashed=True)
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
    def __init__(self, recorder: FlowRecorder | None = None):
        self._recorder = recorder

    def __call__(self, pixel_values=None, **_):
        if self._recorder is not None and pixel_values is not None:
            self._recorder.record_ml("DINOv2", "encode images", int(pixel_values.shape[0]), dim=DINO_DIM)
        return SimpleNamespace(pooler_output=_vectors(pixel_values, DINO_DIM))


class _FakeCLIPProcessor:
    def __call__(self, images=None, text=None, return_tensors=None, padding=None, truncation=None):
        if images is not None:
            if not isinstance(images, (list, tuple)):
                images = [images]
            return {"pixel_values": _signature_tensor([image.tobytes() for image in images])}
        return {"text_signature": _signature_tensor([label.encode() for label in text])}


class _FakeCLIPModel:
    logit_scale = torch.tensor(1.0)

    def __init__(self, recorder: FlowRecorder | None = None):
        self._recorder = recorder

    def get_image_features(self, pixel_values=None, **_):
        if self._recorder is not None and pixel_values is not None:
            self._recorder.record_ml("FashionCLIP", "encode images", int(pixel_values.shape[0]), dim=CLIP_DIM)
        return _vectors(pixel_values, CLIP_DIM)

    def get_text_features(self, text_signature=None, **_):
        if self._recorder is not None and text_signature is not None:
            self._recorder.record_ml("FashionCLIP", "encode text", int(text_signature.shape[0]), dim=CLIP_DIM)
        return _vectors(text_signature, CLIP_DIM)


class _RecordingTestClient(TestClient):
    """TestClient wrapper that logs HTTP request/response hops when a FlowRecorder is active."""

    def __init__(self, app, recorder: FlowRecorder | None = None, **kwargs):
        super().__init__(app, **kwargs)
        self._recorder = recorder

    def request(self, method, url, **kwargs):
        if self._recorder is None:
            return super().request(method, url, **kwargs)
        req_label = summarize_http_request(
            method,
            url,
            json_body=kwargs.get("json"),
            files=kwargs.get("files"),
            params=kwargs.get("params"),
        )
        req_detail = format_http_request_detail(
            method,
            url,
            json_body=kwargs.get("json"),
            files=kwargs.get("files"),
            params=kwargs.get("params"),
        )
        self._recorder.record("Client", "FastAPI", req_label, detail=req_detail)
        self._recorder.begin_request()
        try:
            response = super().request(method, url, **kwargs)
        finally:
            self._recorder.end_request()
        self._recorder.record(
            "FastAPI",
            "Client",
            summarize_http_response(response),
            dashed=True,
            detail=format_http_response_detail(response),
        )
        return response


@pytest.fixture(autouse=True)
def flow_recorder(request, monkeypatch):
    """Per-test seam recorder; active only when pytest is invoked with ``--emit-flows``."""
    collector = getattr(request.config, "_flow_collector", None)
    if collector is None:
        yield None
        return

    recorder = FlowRecorder()
    raw_connect = sqlite3.connect

    class _TracingCursor(sqlite3.Cursor):
        def __init__(self, conn):
            super().__init__(conn)
            self._pending_select: tuple[str, str] | None = None

        def execute(self, sql, parameters=()):
            self._pending_select = None
            result = super().execute(sql, parameters)
            if recorder.in_request:
                parsed = parse_sql_operation(sql)
                if parsed is not None:
                    verb, table = parsed
                    if verb == "SELECT":
                        self._pending_select = (sql, table)
                    else:
                        recorder.record_sql_write(sql, self.rowcount, self.lastrowid)
            return result

        def executemany(self, sql, seq_of_parameters):
            self._pending_select = None
            result = super().executemany(sql, seq_of_parameters)
            if recorder.in_request:
                parsed = parse_sql_operation(sql)
                if parsed is not None and parsed[0] != "SELECT":
                    recorder.record_sql_write(sql, self.rowcount, self.lastrowid)
            return result

        def _columns(self) -> list[str]:
            return [col[0] for col in (self.description or ())]

        def fetchone(self):
            row = super().fetchone()
            if self._pending_select is not None:
                sql, table = self._pending_select
                self._pending_select = None
                rows = [row] if row is not None else []
                recorder.record_sql_select_result(sql, table, rows, self._columns())
            return row

        def fetchall(self):
            rows = super().fetchall()
            if self._pending_select is not None:
                sql, table = self._pending_select
                self._pending_select = None
                recorder.record_sql_select_result(sql, table, rows, self._columns())
            return rows

    class _TracingConnection(sqlite3.Connection):
        def cursor(self, factory=None):
            if factory is None:
                return super().cursor(_TracingCursor)
            return super().cursor(factory)

    def _traced_connect(*args, **kwargs):
        # recorder.in_request filters out non-request connections (Alembic migrations, db() assertions).
        kwargs.setdefault("factory", _TracingConnection)
        return raw_connect(*args, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", _traced_connect)

    yield recorder

    file_stem = Path(str(request.node.path)).stem
    module = getattr(request.node, "module", None)
    test_fn = getattr(request.node, "obj", None)
    docstring = getattr(test_fn, "__doc__", None)
    collector.add(
        file_stem=file_stem,
        test_name=request.node.name,
        nodeid=request.node.nodeid,
        docstring=docstring,
        recorder=recorder,
        suite_title=getattr(module, "SUITE_TITLE", None),
        title=getattr(test_fn, "_flow_title", None),
        setup_paths=getattr(module, "SETUP_PATHS", None),
    )


@pytest.fixture
def png_bytes():
    """Deterministic PNG bytes for a URL/label seed (the stand-in image CDN)."""
    return _png_bytes


@pytest.fixture
def db_path(tmp_path, monkeypatch):
    """Temp SQLite DB wired through every import-time binding (config, constants, eval_db)."""
    path = tmp_path / "e2e.db"
    uploads = str(tmp_path / "uploads")
    monkeypatch.setattr(config, "DB_PATH", str(path))
    monkeypatch.setattr(repo_constants, "DB", str(path))
    monkeypatch.setattr(repo_constants, "UPLOADS_PATH", uploads)
    monkeypatch.setattr(eval_db, "UPLOADS_PATH", uploads)
    return path


@pytest.fixture
def db(db_path):
    """Read helper for DB side-effect assertions."""

    def rows(query, params=()):
        with sqlite3.connect(db_path) as conn:
            return conn.execute(query, params).fetchall()

    return rows


@pytest.fixture
def client(db_path, flow_recorder):
    """Real app over real HTTP semantics; lifespan migrates the temp DB."""
    with _RecordingTestClient(main.app, recorder=flow_recorder) as test_client:
        yield test_client


@pytest.fixture
def vinted(monkeypatch, flow_recorder):
    """Local stub Vinted wired into native_search/scraper via the host overrides."""
    stub = VintedStub(recorder=flow_recorder)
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


class ImageCdnStub:
    """Configurable stand-in for image CDN GETs through the real fetch helpers."""

    def __init__(self):
        self.default_mode = "ok"
        self.url_modes: dict[str, str] = {}
        self.requested_urls: list[str] = []

    def _mode_for(self, url: str) -> str:
        for needle, mode in self.url_modes.items():
            if needle in url:
                return mode
        return self.default_mode

    def get(self, url: str, **_kwargs):
        self.requested_urls.append(url)
        mode = self._mode_for(url)
        if mode == "status_500":
            return SimpleNamespace(status_code=500, content=b"server error")
        if mode == "corrupt":
            return SimpleNamespace(status_code=200, content=b"not-a-valid-image")
        if mode == "timeout":
            raise TimeoutError(f"CDN timed out fetching {url}")
        if mode == "connection_error":
            raise ConnectionError(f"CDN connection failed for {url}")
        return SimpleNamespace(status_code=200, content=_png_bytes(url))


@pytest.fixture
def fake_ml(monkeypatch, flow_recorder):
    """Deterministic DINOv2/FashionCLIP fakes + stubbed image downloads."""
    monkeypatch.setattr(dino_backend, "DINO_BACKEND", "torch")
    monkeypatch.setattr(dino_backend, "get_dino_processor", lambda: _FakeDINOProcessor())
    monkeypatch.setattr(dino_backend, "get_dino_model", lambda: _FakeDINOModel(recorder=flow_recorder))
    monkeypatch.setattr(identifier, "model", _FakeCLIPModel(recorder=flow_recorder))
    monkeypatch.setattr(identifier, "processor", _FakeCLIPProcessor())
    monkeypatch.setattr(image_fetcher, "fetch_image_bytes_from_item", lambda item: _png_bytes(item.url))
    monkeypatch.setattr(image_fetcher, "fetch_image_bytes_from_url", lambda url: _png_bytes(url))


@pytest.fixture
def image_cdn(fake_ml, monkeypatch):
    """Route real image downloads through ImageCdnStub with per-URL fault modes."""
    cdn = ImageCdnStub()
    monkeypatch.setattr(image_fetcher, "fetch_image_bytes_from_item", _REAL_FETCH_IMAGE_FROM_ITEM)
    monkeypatch.setattr(image_fetcher, "fetch_image_bytes_from_url", _REAL_FETCH_IMAGE_FROM_URL)
    monkeypatch.setattr(image_fetcher, "get_image_scraper", lambda: cdn)
    return cdn
