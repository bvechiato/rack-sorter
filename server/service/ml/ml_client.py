"""HTTP client for the remote Modal serverless GPU inference service.

Constructs its HTTP client lazily on first use (never at import time) and keeps
`RS_ML_BACKEND=local` completely offline.
"""

from __future__ import annotations

import base64
import logging
import threading
import time

import httpx
import numpy as np

import config

logger = logging.getLogger(__name__)

# FashionCLIP's trained logit_scale is clamped near exp(4.6052) ~= 100.0.
DEFAULT_CLIP_LOGIT_SCALE = 100.0
MAX_IMAGE_ITEMS_PER_REQUEST = 256
MAX_TEXT_ITEMS_PER_REQUEST = 512
_TRANSIENT_STATUS_CODES = frozenset({502, 503, 504})
_RETRY_BACKOFF_SECONDS = 0.25

_http_client: httpx.Client | None = None
_http_client_lock = threading.Lock()
_clip_logit_scale: float = DEFAULT_CLIP_LOGIT_SCALE


def ml_backend() -> str:
    """Active ML backend: ``local`` (default) or ``modal``."""
    backend = (config.ML_BACKEND or "local").strip().lower()
    if backend in ("local", "modal"):
        return backend
    raise ValueError(f"unknown RS_ML_BACKEND {config.ML_BACKEND!r}; use 'local' or 'modal'")


def get_modal_clip_logit_scale() -> float:
    return _clip_logit_scale


def _modal_settings() -> tuple[str, str, float]:
    base_url = (config.MODAL_URL or "").strip().rstrip("/")
    token = (config.MODAL_TOKEN or "").strip()
    timeout = float(config.MODAL_TIMEOUT_SECONDS or 60.0)
    if not base_url:
        raise RuntimeError("RS_ML_BACKEND=modal requires RS_MODAL_URL")
    if not token:
        raise RuntimeError("RS_ML_BACKEND=modal requires RS_MODAL_TOKEN")
    return base_url, token, timeout


def _get_http_client() -> httpx.Client:
    global _http_client
    if _http_client is None:
        with _http_client_lock:
            if _http_client is None:
                _http_client = httpx.Client(follow_redirects=False)
    return _http_client


def close_http_client() -> None:
    """Close the pooled HTTP client (called during FastAPI lifespan shutdown)."""
    global _http_client
    with _http_client_lock:
        if _http_client is not None:
            _http_client.close()
            _http_client = None


def _post_json(path: str, payload: dict, *, timeout: float | None = None) -> dict:
    base_url, token, default_timeout = _modal_settings()
    url = f"{base_url}/{path.lstrip('/')}"
    effective_timeout = timeout if timeout is not None else default_timeout
    headers = {"Authorization": f"Bearer {token}"}

    last_exc: Exception | None = None
    for attempt in range(2):
        try:
            resp = _get_http_client().post(url, json=payload, headers=headers, timeout=effective_timeout)
            if resp.status_code in _TRANSIENT_STATUS_CODES and attempt == 0:
                logger.warning("Transient Modal %s status %d; retrying once", path, resp.status_code)
                time.sleep(_RETRY_BACKOFF_SECONDS)
                continue
            resp.raise_for_status()
            data = resp.json()
            if not isinstance(data, dict):
                raise ValueError(f"Modal {path} returned non-object JSON payload")
            return data
        except httpx.TransportError as exc:
            last_exc = exc
            if attempt == 0:
                logger.warning("Transient Modal %s transport error (%s); retrying once", path, exc)
                time.sleep(_RETRY_BACKOFF_SECONDS)
                continue
            raise
    assert last_exc is not None
    raise last_exc


def _update_logit_scale(data: dict) -> None:
    global _clip_logit_scale
    scale = data.get("logit_scale")
    if scale is None:
        scale = data.get("clip_logit_scale")
    if isinstance(scale, (int, float)) and not isinstance(scale, bool) and scale > 0:
        _clip_logit_scale = float(scale)


def _validate_optional_vectors(data: dict, expected_len: int, path: str) -> list[list[float] | None]:
    embeddings = data.get("embeddings")
    if not isinstance(embeddings, list) or len(embeddings) != expected_len:
        raise ValueError(
            f"Modal {path} returned {type(embeddings).__name__} of len "
            f"{len(embeddings) if isinstance(embeddings, list) else 'n/a'}, expected {expected_len}"
        )
    return embeddings


def ping_modal(*, timeout: float | None = None) -> dict:
    """Lightweight warm-up call to Modal's /ping endpoint."""
    data = _post_json("/ping", {}, timeout=timeout)
    _update_logit_scale(data)
    return data


def embed_dino_urls(urls: list[str], *, greyscale: bool = True) -> list[list[float] | None]:
    if not urls:
        return []
    out: list[list[float] | None] = []
    for start in range(0, len(urls), MAX_IMAGE_ITEMS_PER_REQUEST):
        chunk = list(urls[start : start + MAX_IMAGE_ITEMS_PER_REQUEST])
        data = _post_json("/embed_dino", {"urls": chunk, "greyscale": greyscale})
        out.extend(_validate_optional_vectors(data, len(chunk), "/embed_dino"))
    return out


def embed_dino_bytes(images: list[bytes], *, greyscale: bool = True) -> list[list[float] | None]:
    if not images:
        return []
    out: list[list[float] | None] = []
    for start in range(0, len(images), MAX_IMAGE_ITEMS_PER_REQUEST):
        chunk = images[start : start + MAX_IMAGE_ITEMS_PER_REQUEST]
        encoded = [base64.b64encode(blob).decode("ascii") for blob in chunk]
        data = _post_json("/embed_dino", {"images_b64": encoded, "greyscale": greyscale})
        out.extend(_validate_optional_vectors(data, len(chunk), "/embed_dino"))
    return out


def embed_clip_image_urls(urls: list[str], *, greyscale: bool = False) -> list[list[float] | None]:
    if not urls:
        return []
    out: list[list[float] | None] = []
    for start in range(0, len(urls), MAX_IMAGE_ITEMS_PER_REQUEST):
        chunk = list(urls[start : start + MAX_IMAGE_ITEMS_PER_REQUEST])
        data = _post_json("/embed_clip_images", {"urls": chunk, "greyscale": greyscale})
        _update_logit_scale(data)
        out.extend(_validate_optional_vectors(data, len(chunk), "/embed_clip_images"))
    return out


def embed_clip_image_bytes(images: list[bytes], *, greyscale: bool = False) -> list[list[float] | None]:
    if not images:
        return []
    out: list[list[float] | None] = []
    for start in range(0, len(images), MAX_IMAGE_ITEMS_PER_REQUEST):
        chunk = images[start : start + MAX_IMAGE_ITEMS_PER_REQUEST]
        encoded = [base64.b64encode(blob).decode("ascii") for blob in chunk]
        data = _post_json("/embed_clip_images", {"images_b64": encoded, "greyscale": greyscale})
        _update_logit_scale(data)
        out.extend(_validate_optional_vectors(data, len(chunk), "/embed_clip_images"))
    return out


def embed_clip_texts(texts: list[str]) -> np.ndarray:
    if not texts:
        return np.empty((0, 512), dtype=np.float32)
    rows: list[list[float]] = []
    for start in range(0, len(texts), MAX_TEXT_ITEMS_PER_REQUEST):
        chunk = list(texts[start : start + MAX_TEXT_ITEMS_PER_REQUEST])
        data = _post_json("/embed_clip_text", {"texts": chunk})
        _update_logit_scale(data)
        embeddings = _validate_optional_vectors(data, len(chunk), "/embed_clip_text")
        if any(vec is None for vec in embeddings):
            raise ValueError("Modal /embed_clip_text returned null embedding")
        rows.extend(vec for vec in embeddings if vec is not None)
    return np.asarray(rows, dtype=np.float32)
