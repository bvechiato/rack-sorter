"""Unified ML backend protocol and dispatch (`RS_ML_BACKEND=local|modal`).

This module is the single dispatch point between `LocalMLBackend`
(`service/local_ml_backend.py`) and `ModalMLBackend`
(`service/modal_ml_backend.py`). Importing this module never loads `torch`
or `transformers`.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Iterable
from typing import Protocol

import numpy as np

import config
from dtos import SearchItem
from service import ml_client
from service.ml_backend.local_ml_backend import LocalMLBackend
from service.ml_backend.modal_ml_backend import ModalMLBackend

logger = logging.getLogger(__name__)


class MLBackend(Protocol):
    """Minimal ML capability boundary required by Rack Sorter's web tier."""

    supports_prewarm: bool

    def analyze_anchor(self, image_bytes: bytes) -> tuple[dict, list[float], list[float]]: ...

    def extract_tags(self, image_bytes: bytes) -> dict: ...

    def embed_dino_anchor(self, image_bytes: bytes) -> list[float]: ...

    def embed_clip_anchor(self, image_bytes: bytes) -> list[float]: ...

    def rank_pool(
        self,
        scraped_items: Iterable[SearchItem],
        upload_id: int | None = None,
        keyword_mode: bool = False,
    ) -> list[SearchItem]: ...

    def embed_clip_items(self, items: list[SearchItem]) -> list[list[float] | None]: ...

    def get_text_embeddings(self, texts: list[str]) -> np.ndarray: ...

    def ping(self) -> None: ...

    def warm(self) -> None: ...


_LOCAL_BACKEND = LocalMLBackend()
_MODAL_BACKEND = ModalMLBackend()

_warm_lock = threading.Lock()
_last_warm_monotonic: float | None = None


def get_ml_backend() -> MLBackend:
    """Return the configured ML backend (`local` or `modal`)."""
    if ml_client.ml_backend() == "modal":
        return _MODAL_BACKEND
    return _LOCAL_BACKEND


def process_and_rank_pool(
    scraped_items: Iterable[SearchItem],
    upload_id: int | None = None,
    keyword_mode: bool = False,
) -> list[SearchItem]:
    """Convenience entry point delegating pool ranking to the active ML backend."""
    return get_ml_backend().rank_pool(scraped_items, upload_id=upload_id, keyword_mode=keyword_mode)


def request_speculative_warm() -> str:
    """Reserve a speculative pre-warm slot subject to server-side cooldown.

    Returns ``"warming"`` when the caller should dispatch `run_speculative_warm`
    in a background task, ``"cooldown"`` when throttled, or ``"noop"`` when the
    active backend does not need remote pre-warming.
    """
    global _last_warm_monotonic
    backend = get_ml_backend()
    if not backend.supports_prewarm:
        return "noop"
    now = time.monotonic()
    with _warm_lock:
        if _last_warm_monotonic is not None and (now - _last_warm_monotonic) < config.WARM_COOLDOWN_SECONDS:
            return "cooldown"
        _last_warm_monotonic = now
    return "warming"


def run_speculative_warm() -> None:
    """Fail-soft background ping to wake the remote GPU container."""
    try:
        get_ml_backend().ping()
    except Exception as exc:
        logger.warning("Speculative ML warm ping failed: %s", exc)
