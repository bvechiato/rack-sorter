"""Append the next catalogue page to an existing search pool.

Feedback is more useful when it can promote items the user has not seen yet:
`/fetch_more` pulls one more Vinted page in the background and merges it into the
query's pool so subsequent `/rerank` calls can surface unseen listings immediately.
The scrape is deliberately fail-soft at the call site — a slow or failed prefetch
must never block or break a rating.
"""

import logging
import threading
from collections.abc import Collection
from contextlib import contextmanager

from dtos import FetchMoreResult, SearchItem
from model.repository.query import get_query_by_id
from model.repository.search_items import get_item_urls_for_query, insert_search_items
from model.repository.session import get_page_state_by_query_id, set_page_state_for_query_id
from service.display import is_native_query
from service.native_search import fetch_image_search_page
from service.rank import process_and_rank_pool
from service.scraper import scrape_vinted_pool
from service.timing import timed

logger = logging.getLogger(__name__)

# Page 1 arrives with `/fetch_initial`; feedback walks 2, 3, … until the cap.
MAX_PAGE = 4

# Page state lives in the sessions table so it survives a restart. The lock is
# still per query and in-process: the app remains single-process (#73).
# Entries are refcounted and removed automatically once no caller holds or waits on them.
_locks: dict[int, tuple[threading.Lock, int]] = {}
_locks_guard = threading.Lock()


@contextmanager
def _query_lock(query_id: int, *, blocking: bool = True):
    with _locks_guard:
        lock, refs = _locks.get(query_id, (threading.Lock(), 0))
        _locks[query_id] = (lock, refs + 1)
    acquired = lock.acquire(blocking=blocking)
    try:
        yield acquired
    finally:
        if acquired:
            lock.release()
        with _locks_guard:
            cur_lock, cur_refs = _locks[query_id]
            if cur_refs <= 1:
                _locks.pop(query_id, None)
            else:
                _locks[query_id] = (cur_lock, cur_refs - 1)


def reset_page_cursor(query_id: int) -> None:
    """Restart paging at page 2 for a fresh search."""
    set_page_state_for_query_id(query_id, 1, False)


def _consume_first_fetch_skip(query_id: int, query_params: str | None) -> bool:
    if not is_native_query(query_params):
        return False
    cursor, skipped = get_page_state_by_query_id(query_id)
    if skipped:
        return False
    set_page_state_for_query_id(query_id, cursor, True)
    logger.info("First feedback rerank for query %d reuses the stored pool", query_id)
    return True


def should_skip_first_fetch(query_id: int) -> bool:
    """Consume the one free rerank for a native query; keyword queries never skip.

    The client still resets its cadence counter for that tap, so the next third tap
    fetches page 2 as usual.
    """
    with _query_lock(query_id, blocking=True):
        try:
            query = get_query_by_id(query_id)
        except ValueError:
            # A feedback event can arrive before the query write lands (F2).
            return False
        return _consume_first_fetch_skip(query_id, query.query_params)


def fetch_more_for_query(query_id: int, *, respect_first_skip: bool = False) -> FetchMoreResult:
    """Fetch and persist one more catalogue page.

    Non-blocking per-query lock: if a fetch is already running for this query,
    return immediately so overlapping background calls do not stack up.
    """
    with _query_lock(query_id, blocking=False) as acquired:
        if not acquired:
            logger.info("Fetch-more already in flight for query %s; skipping", query_id)
            return FetchMoreResult(added=0, exhausted=False)
        query = get_query_by_id(query_id)
        if not query.query_params:
            logger.warning("Fetch-more skipped for query %s: no stored query params", query_id)
            return FetchMoreResult(added=0, exhausted=True)

        if respect_first_skip and _consume_first_fetch_skip(query_id, query.query_params):
            return FetchMoreResult(added=0, exhausted=False)

        cursor, skipped = get_page_state_by_query_id(query_id)
        page = cursor + 1
        if page > MAX_PAGE:
            logger.info("Fetch-more exhausted for query %s at page cap %s", query_id, MAX_PAGE)
            return FetchMoreResult(added=0, exhausted=True)

        exhausted = page >= MAX_PAGE
        params = f"{query.query_params}&page={page}"
        # The stored params identify the seed source: native image search or the
        # deprecated keyword scraper. Neither path changes the page cursor or merge.
        scraped: Collection[SearchItem]
        if "search_by_image_id=" in query.query_params:
            native_page = fetch_image_search_page(params)
            if native_page.total_pages is not None and page > native_page.total_pages:
                logger.info(
                    "Fetch-more exhausted for query %s: Vinted reports %s pages",
                    query_id,
                    native_page.total_pages,
                )
                set_page_state_for_query_id(query_id, page, skipped)
                return FetchMoreResult(added=0, exhausted=True)
            if native_page.total_pages is not None and page >= native_page.total_pages:
                exhausted = True
            scraped = native_page.items
        else:
            scraped = scrape_vinted_pool(params)
        known = get_item_urls_for_query(query.id)
        fresh = [item for item in scraped if item.url not in known]
        if not scraped:
            logger.warning("Fetch-more page %s for query %s: Vinted returned 0 items", page, query_id)
        else:
            logger.info(
                "Fetch-more page %s for query %s: %s scraped, %s unseen",
                page,
                query_id,
                len(scraped),
                len(fresh),
            )

        if not fresh:
            set_page_state_for_query_id(query_id, page, skipped)
            return FetchMoreResult(added=0, exhausted=exhausted)

        with timed(logger, "fetch_more rank_and_insert", fresh=len(fresh)):
            processed = process_and_rank_pool(fresh, upload_id=query.upload_id, keyword_mode=query.upload_id is None)
            insert_search_items(query.id, processed)
        set_page_state_for_query_id(query_id, page, skipped)
        logger.info("Fetch-more appended %s items to query %s", len(processed), query.id)
        return FetchMoreResult(added=len(processed), exhausted=exhausted)
