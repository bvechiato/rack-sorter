"""Append the next catalogue page to an existing search pool.

Feedback is more useful when it can promote items the user has not seen yet: every
`/rerank` pulls one more Vinted page and merges it into the upload's pool before
scoring. The scrape is deliberately fail-soft at the call site — losing the feedback
would be worse than skipping a page.
"""

import logging
import threading
from typing import Dict

from model.repository.query import get_query_by_upload_id
from model.repository.search_items import get_item_urls_for_query, insert_search_items
from service.display import is_native_query
from service.native_search import fetch_image_search_page
from service.rank import process_and_rank_pool
from service.scraper import scrape_vinted_pool
from service.timing import timed

logger = logging.getLogger(__name__)

# Page 1 arrives with `/fetch_initial`; feedback walks 2, 3, … until the cap.
MAX_PAGE = 8

# In-process cursor per upload. A restart replays a page, which the URL merge makes
# harmless (it simply yields zero new rows), so no extra schema is needed.
_page_cursor: Dict[int, int] = {}
_locks: Dict[int, threading.Lock] = {}
_locks_guard = threading.Lock()

# The first third-tap fetch of a native search reuses the stored page instead of
# paying for a new one. Later taps keep the original cadence.
_first_fetch_skipped: set[int] = set()


def _lock_for(upload_id: int) -> threading.Lock:
    with _locks_guard:
        return _locks.setdefault(upload_id, threading.Lock())


def reset_page_cursor(upload_id: int) -> None:
    """Restart paging at page 2 for a fresh search on the same upload."""
    _page_cursor.pop(upload_id, None)
    with _locks_guard:
        _first_fetch_skipped.discard(upload_id)


def should_skip_first_fetch(upload_id: int) -> bool:
    """Consume the one free rerank for a native upload; keyword searches never skip.

    The client still resets its cadence counter for that tap, so the next third tap
    fetches page 2 as usual.
    """
    try:
        query = get_query_by_upload_id(upload_id)
    except ValueError:
        # A feedback event can arrive before the async query write lands (F2).
        return False
    if not is_native_query(query.query_params):
        return False
    with _locks_guard:
        if upload_id in _first_fetch_skipped:
            return False
        _first_fetch_skipped.add(upload_id)
    logger.info("First feedback rerank for upload %d reuses the stored pool", upload_id)
    return True


def fetch_more_for_upload(upload_id: int) -> int:
    """Fetch and persist one more catalogue page. Returns the number of new items."""
    with _lock_for(upload_id):
        query = get_query_by_upload_id(upload_id)
        if not query.query_params:
            logger.warning(f"Fetch-more skipped for upload {upload_id}: no stored query params")
            return 0

        page = _page_cursor.get(upload_id, 1) + 1
        if page > MAX_PAGE:
            logger.info(f"Fetch-more exhausted for upload {upload_id} at page cap {MAX_PAGE}")
            return 0

        params = f"{query.query_params}&page={page}"
        # The stored params identify the seed source: native image search or the
        # deprecated keyword scraper. Neither path changes the page cursor or merge.
        if "search_by_image_id=" in query.query_params:
            native_page = fetch_image_search_page(params)
            if native_page.total_pages is not None and page > native_page.total_pages:
                logger.info(
                    "Fetch-more exhausted for upload %s: Vinted reports %s pages",
                    upload_id,
                    native_page.total_pages,
                )
                _page_cursor[upload_id] = page
                return 0
            scraped = native_page.items
        else:
            scraped = scrape_vinted_pool(params)
        known = get_item_urls_for_query(query.id)
        fresh = {item for item in scraped if item.url not in known}
        logger.info(f"Fetch-more page {page} for upload {upload_id}: {len(scraped)} scraped, {len(fresh)} unseen")

        if not fresh:
            _page_cursor[upload_id] = page
            return 0

        with timed(logger, "fetch_more rank_and_insert", fresh=len(fresh)):
            processed = process_and_rank_pool(fresh, upload_id)
            insert_search_items(query.id, processed)
        _page_cursor[upload_id] = page
        logger.info(f"Fetch-more appended {len(processed)} items to query {query.id}")
        return len(processed)
