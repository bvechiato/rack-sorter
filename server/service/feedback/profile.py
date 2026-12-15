"""Read-only trait profile used by the debug radar.

Everything here reads stored CLIP vectors; no downloads and no writes. The profile is
expressed in *raw* axis projections plus the pool mean/spread so the client can draw
the same standardised scale the scorer uses (`z = (s - mean) / std`).
"""

import logging

import numpy as np

from service.feedback import traits
from service.feedback.anchors import trait_anchor
from service.feedback.trait_scoring import assert_same_space, unit_vector
from service.ml.clip_vectors import CLIP_DIM, ensure_clip_embeddings
from service.session.repository import get_results_by_query_id

logger = logging.getLogger(__name__)


class EmptyTraitProfileError(ValueError):
    """Pool has no candidates with CLIP vectors to build a trait profile."""


# Profile is feedback-independent now (the top-N polygon is gone), so there is no need
# to replay the fold. We only ensure CLIP vectors exist for legacy rows.
def build_trait_profile(query_id: int, item_url: str | None = None, upload_id: int | None = None) -> dict:
    axes = traits.get_trait_axes()

    items = get_results_by_query_id(query_id)
    ensure_clip_embeddings(items, query_id)
    try:
        anchor_unit = unit_vector(trait_anchor(upload_id, items))
    except ValueError as e:
        # The debug view still has useful pool statistics; a neutral anchor keeps the
        # radar available when the photo vector is missing or the pool mean cancels.
        logger.warning("Trait profile anchor unavailable (%s); using a neutral origin", e)
        anchor_unit = None
    if anchor_unit is None:
        anchor_unit = np.zeros(CLIP_DIM)

    vectors: dict[str, np.ndarray] = {}
    for item in items:
        vector = unit_vector(item.clip_embedding)
        if vector is not None:
            vectors[item.url] = vector

    if not vectors:
        raise EmptyTraitProfileError("no candidates with CLIP vectors; run a trait rerank first")

    for url, vector in vectors.items():
        assert_same_space(vector, axes[traits.TRAIT_KEYS[0]], url)

    scores: dict[str, dict[str, float]] = {}
    for key, axis in axes.items():
        scores[key] = {url: float(np.dot(vector, axis)) for url, vector in vectors.items()}

    mean = {key: float(np.mean(list(values.values()))) for key, values in scores.items()}
    std = {key: float(np.std(list(values.values()))) for key, values in scores.items()}
    anchor_scores = {key: float(np.dot(anchor_unit, axis)) for key, axis in axes.items()}

    item_scores: dict[str, float] | None = None
    if item_url and item_url in scores[traits.TRAIT_KEYS[0]]:
        item_scores = {key: scores[key][item_url] for key in axes}

    return {
        "count": len(vectors),
        "mean": mean,
        "std": std,
        "anchor": anchor_scores,
        "item": item_scores,
    }
