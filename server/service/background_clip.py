"""Off-request FashionCLIP backfill for the stored candidate pool."""

import logging

from model.repository.search_items import update_item_clip_embedding
from service.rank import _download_images, _run_clip
from service.repository import get_results_by_upload_id
from service.timing import timed

logger = logging.getLogger(__name__)


def backfill_clip_for_upload(upload_id: int) -> None:
    """Encode CLIP vectors for stored items that still lack one.

    A trait/aesthetic request may have filled some vectors on demand before this
    queued job runs, so re-encoding the whole pool would be wasted work.
    """
    try:
        missing = [item for item in get_results_by_upload_id(upload_id) if item.clip_embedding is None]
        if not missing:
            return
        with timed(logger, "background clip_backfill", upload_id=upload_id, items=len(missing)):
            downloaded = _download_images(missing)
            _run_clip([item for item, _blob in downloaded], downloaded)
            stored = 0
            for item, _blob in downloaded:
                if item.clip_embedding is not None:
                    update_item_clip_embedding(item.url, item.clip_embedding)
                    stored += 1
        logger.info("Background CLIP backfill for upload %d: %d/%d items stored", upload_id, stored, len(missing))
    except Exception as e:
        logger.warning("Background CLIP backfill failed for upload %d: %s", upload_id, e)
