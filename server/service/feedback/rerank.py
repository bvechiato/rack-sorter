"""Rerank orchestration: blends DINO visual feedback with trait-axis steering."""

import logging
from collections.abc import Collection

from dtos import RerankFeedback, SearchItem
from service.feedback import traits
from service.feedback.aesthetic_scoring import apply_aesthetic_modifiers
from service.feedback.anchors import trait_anchor, visual_anchor
from service.feedback.trait_scoring import apply_trait_modifiers
from service.ml.clip_vectors import CLIP_DIM, ensure_clip_embeddings
from service.search.scoring import build_intent_vector, compute_base_visual_scores
from service.vinted.brand_filter import active_excluded_brands, filter_excluded_brands

logger = logging.getLogger(__name__)

CLIP_DIM = CLIP_DIM


def rerank(
    previous_results: Collection[SearchItem],
    feedback_history: list[RerankFeedback],
    query_id: int,
    upload_id: int | None = None,
) -> list[SearchItem]:
    logger.debug("Running dual-engine rerank pipeline on %d items.", len(previous_results))

    # Aesthetic and brand events are absolute (not tied to a clicked item), so they must
    # not leak into the visual lane.
    image_fb = [fb for fb in feedback_history if not fb.concept and not fb.aesthetic and not fb.brand]
    trait_fb = [fb for fb in feedback_history if fb.concept]
    aesthetic_fb = [fb for fb in feedback_history if fb.aesthetic and not fb.concept]
    brand_fb = [fb for fb in feedback_history if fb.brand and not fb.concept and not fb.aesthetic]

    items = list(previous_results)
    anchor_embedding = visual_anchor(upload_id, items)
    intent_vector = build_intent_vector(anchor_embedding, image_fb, items=items)
    logger.debug("Intent vector created")
    items_with_base_scores = compute_base_visual_scores(items, intent_vector)
    logger.debug("Generic image feedback computed")

    if trait_fb or aesthetic_fb:
        ensure_clip_embeddings(items_with_base_scores, query_id)

    if trait_fb:
        try:
            anchor_clip = trait_anchor(upload_id, items_with_base_scores)
        except ValueError as exc:
            # Missing anchor vectors skip the trait lane, as before; the visual and
            # aesthetic lanes still rerank normally.
            logger.warning("Trait feedback ignored: %s", exc)
        else:
            axes = traits.get_trait_axes()
            apply_trait_modifiers(items_with_base_scores, trait_fb, anchor_clip, axes)

    if aesthetic_fb:
        apply_aesthetic_modifiers(items_with_base_scores, aesthetic_fb)

    items_with_base_scores.sort(key=lambda x: x.rerank_score, reverse=True)
    excluded = active_excluded_brands(brand_fb)
    if excluded:
        return filter_excluded_brands(items_with_base_scores, excluded)
    return items_with_base_scores
