"""Anchor vectors for ranking and feedback.

Image searches use the vectors stored with the uploaded photo. Keyword searches have
no photo, so the neutral anchor is the mean of the vectors in the current pool; it is
recomputed on every rerank and shifts when a page merge adds new items. Undo removes a
feedback event but leaves the pool untouched, so the mean is unchanged by undo.
"""

import logging

import numpy as np

from model.repository.user_uploads import get_embedding_by_upload_id
from service.ml.clip_vectors import CLIP_DIM, get_anchor_clip_embedding
from service.search.scoring import DINO_DIM

logger = logging.getLogger(__name__)


def _pool_mean(items, attribute: str, dim: int, label: str) -> np.ndarray:
    vectors = []
    for item in items:
        raw = getattr(item, attribute, None)
        if raw is None:
            continue
        vector = np.asarray(raw, dtype=float).reshape(-1)
        if vector.shape != (dim,) or not np.all(np.isfinite(vector)):
            continue
        norm = np.linalg.norm(vector)
        if norm == 0:
            continue
        vectors.append(vector / norm)

    if not vectors:
        raise ValueError(f"no usable {label} vectors in the pool")

    mean = np.mean(vectors, axis=0)
    norm = np.linalg.norm(mean)
    if norm > 0:
        mean = mean / norm
    return mean.reshape(1, -1)


def visual_anchor(upload_id: int | None, items) -> np.ndarray:
    """768-d DINO intent origin: the upload, or the normalised pool mean."""
    if upload_id is not None:
        vector = np.asarray(get_embedding_by_upload_id(upload_id), dtype=float).reshape(1, -1)
        if vector.shape != (1, DINO_DIM):
            raise ValueError(f"expected {DINO_DIM}-d DINO anchor, got {vector.shape}")
        return vector
    try:
        return _pool_mean(items, "embedding", DINO_DIM, "DINO")
    except ValueError as exc:
        # A batch of failed downloads can leave a pool with no usable vectors. Keep
        # the first rerank neutral instead of turning a tap into a 500.
        logger.warning("No DINO anchor available (%s); using a neutral origin", exc)
        return np.zeros((1, DINO_DIM), dtype=float)


def trait_anchor(upload_id: int | None, items) -> np.ndarray:
    """512-d FashionCLIP trait origin: the upload, or the normalised pool mean."""
    if upload_id is not None:
        vector = get_anchor_clip_embedding(upload_id)
        if vector is None:
            raise ValueError(f"anchor CLIP embedding unavailable for upload {upload_id}")
        array = np.asarray(vector, dtype=float).reshape(1, -1)
        if array.shape != (1, CLIP_DIM):
            raise ValueError(f"expected {CLIP_DIM}-d CLIP anchor, got {array.shape}")
        return array
    return _pool_mean(items, "clip_embedding", CLIP_DIM, "CLIP")
