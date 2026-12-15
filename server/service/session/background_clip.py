"""Off-request FashionCLIP backfill for the stored candidate pool."""

import logging

from model.repository.search_items import update_item_clip_embedding
from service.ml.clip_vectors import CLIP_DIM
from service.ml.ml_backend.ml_backend import get_ml_backend
from service.session.repository import get_results_by_query_id
from service.timing import timed

logger = logging.getLogger(__name__)


def backfill_clip_for_query(query_id: int) -> None:
    """Encode CLIP vectors for stored items that still lack one.

    A trait/aesthetic request may have filled some vectors on demand before this
    queued job runs, so re-encoding the whole pool would be wasted work.
    """
    try:
        missing = [item for item in get_results_by_query_id(query_id) if item.clip_embedding is None]
        if not missing:
            return
        with timed(logger, "background clip_backfill", query_id=query_id, items=len(missing)):
            vectors = get_ml_backend().embed_clip_items(missing)
            stored = 0
            for item, vec in zip(missing, vectors, strict=True):
                if vec is None:
                    continue
                if len(vec) != CLIP_DIM:
                    logger.warning("Background CLIP backfill unexpected dim %d for %s", len(vec), item.url)
                    continue
                item.clip_embedding = vec
                update_item_clip_embedding(item.url, item.clip_embedding)
                stored += 1
        logger.info("Background CLIP backfill for query %d: %d/%d items stored", query_id, stored, len(missing))
    except Exception as e:
        logger.warning("Background CLIP backfill failed for query %d: %s", query_id, e)
