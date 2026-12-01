"""Read-only trait profile used by the debug radar.

Everything here reads stored CLIP vectors; no downloads and no writes. The profile is
expressed in *raw* axis projections plus the pool mean/spread so the client can draw
the same standardised scale the scorer uses (`z = (s - mean) / std`).
"""

import logging
from typing import Dict, Optional

import numpy as np

from service import traits
from service.anchors import trait_anchor
from service.clip_vectors import CLIP_DIM, ensure_clip_embeddings
from service.repository import get_results_by_query_id
from service.rerank import _assert_same_space, _unit

logger = logging.getLogger(__name__)

# Size of the "current results" polygon: the mean trait profile of the visible top.
TOP_N = 10


# Profile is feedback-independent now (the top-N polygon is gone), so there is no need
# to replay the fold. We only ensure CLIP vectors exist for legacy rows.
def build_trait_profile(query_id: int, item_url: Optional[str] = None, upload_id: Optional[int] = None) -> dict:
    axes = traits.get_trait_axes()

    items = get_results_by_query_id(query_id)
    ensure_clip_embeddings(items, query_id)
    try:
        anchor_unit = _unit(trait_anchor(upload_id, items))
    except ValueError as e:
        # The debug view still has useful pool statistics; a neutral anchor keeps the
        # radar available when the photo vector is missing or the pool mean cancels.
        logger.warning("Trait profile anchor unavailable (%s); using a neutral origin", e)
        anchor_unit = None
    if anchor_unit is None:
        anchor_unit = np.zeros(CLIP_DIM)

    vectors: Dict[str, np.ndarray] = {}
    for item in items:
        vector = _unit(item.clip_embedding)
        if vector is not None:
            vectors[item.url] = vector

    if not vectors:
        raise ValueError("no candidates with CLIP vectors; run a trait rerank first")

    for url, vector in vectors.items():
        _assert_same_space(vector, axes[traits.TRAIT_KEYS[0]], url)

    scores: Dict[str, Dict[str, float]] = {}
    for key, axis in axes.items():
        scores[key] = {url: float(np.dot(vector, axis)) for url, vector in vectors.items()}

    mean = {key: float(np.mean(list(values.values()))) for key, values in scores.items()}
    std = {key: float(np.std(list(values.values()))) for key, values in scores.items()}
    anchor_scores = {key: float(np.dot(anchor_unit, axis)) for key, axis in axes.items()}

    item_scores: Optional[Dict[str, float]] = None
    if item_url and item_url in scores[traits.TRAIT_KEYS[0]]:
        item_scores = {key: scores[key][item_url] for key in axes}

    return {
        "count": len(vectors),
        "mean": mean,
        "std": std,
        "anchor": anchor_scores,
        "item": item_scores,
    }
