"""Orchestration for candidate seeding: native image search with keyword fallback.

Routers hand in the request and receive a ranked pool plus the query params to persist.
The deprecated keyword scraper is invoked only when native seeding is disabled or fails.
"""

import logging

from dtos import SearchItem
from model.repository.user_uploads import get_search_by_image_id, set_search_by_image_id
from service.feedback.seed_mode import get_seed_mode
from service.ml.ml_backend.ml_backend import process_and_rank_pool
from service.timing import timed
from service.vinted.native_search import fetch_image_search_page, upload_query_image
from service.vinted.scraper import build_query_params, scrape_vinted_pool

logger = logging.getLogger(__name__)


def prepare_native_seed(upload_id: int, image_bytes: bytes, content_type: str) -> None:
    """Best-effort query-image upload during /analyze; no id means keyword fallback later."""
    if get_seed_mode() != "native":
        return
    try:
        image_id = upload_query_image(image_bytes, content_type)
        set_search_by_image_id(upload_id, image_id)
    except Exception as exc:
        logger.warning(
            "Native image upload failed for upload %s; keyword fallback will be used: %s",
            upload_id,
            exc,
        )


def build_ranked_pool(
    request, keyword_mode: bool = False, upload_id: int | None = None
) -> tuple[list[SearchItem], str]:
    """Fetch candidates from the selected seed source and rank them locally.

    ``upload_id`` comes from the session row (the request body carries no upload
    field); it selects native image seeding and the visual anchor.
    """
    with timed(logger, "seed total"):
        with timed(logger, "seed candidates"):
            items, query_params = _fetch_candidates(request, keyword_mode, upload_id)
        ranked = process_and_rank_pool(items, upload_id=upload_id, keyword_mode=keyword_mode)
    return ranked, query_params


def _fetch_candidates(
    request, keyword_mode: bool = False, upload_id: int | None = None
) -> tuple[list[SearchItem], str]:
    if get_seed_mode() == "native" and not keyword_mode:
        try:
            image_id = get_search_by_image_id(upload_id) if upload_id is not None else None
            if image_id:
                native_params = f"search_by_image_id={image_id}"
                filters = build_query_params(request, include_keyword=False)
                if filters:
                    native_params = f"{native_params}&{filters}"
                return list(fetch_image_search_page(native_params).items), native_params
        except Exception as exc:
            logger.warning(
                "Native image seeding failed for upload %s: %s; falling back to keyword scraper",
                upload_id,
                exc,
            )

    query_params = build_query_params(request)
    return scrape_vinted_pool(query_params), query_params
