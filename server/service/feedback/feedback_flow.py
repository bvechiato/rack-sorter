"""Orchestration for feedback, undo, and background pool expansion.

Kept out of the HTTP layer so routers stay thin and the flows are reusable/testable.
"""

import logging
from collections.abc import Callable, Sequence

from dtos import FeedbackRerankResult, FetchMoreResult, RerankFeedback
from model.repository.feedback import (
    delete_last_feedback_for_query,
    get_feedback_for_query,
    get_last_feedback_for_query,
    insert_feedback_batch_for_query,
)
from model.repository.query import get_query_by_id
from service.feedback.display import display_items
from service.feedback.pool import fetch_more_for_query
from service.feedback.rerank import rerank
from service.session.repository import get_results_by_query_id
from service.timing import timed
from service.vinted.brand_filter import filter_excluded_brands, sanitize_excluded_brands

logger = logging.getLogger(__name__)


class InvalidFeedbackError(ValueError):
    """Caller supplied an invalid or empty feedback payload."""


def _display_for_query(items, query_id: int):
    """Apply the native display cap; keyword searches keep the whole pool."""
    query = get_query_by_id(query_id)
    return display_items(items, query.query_params)


def get_last_feedback(query_id: int) -> RerankFeedback | None:
    """Return the most recent feedback event for a query, or None."""
    return get_last_feedback_for_query(query_id)


def seed_brand_exclusions(query_id: int, items, excluded_brands: Sequence[str] | None):
    """Record persisted brand exclusions as initial feedback and filter the initial window.

    The full pool stays stored in SQLite so un-excluding or undoing a brand immediately
    restores those items without re-scraping Vinted.
    """
    cleaned = sanitize_excluded_brands(excluded_brands)
    if not cleaned:
        return items
    insert_feedback_batch_for_query(
        query_id,
        [RerankFeedback(item_url="", feedback_type="LESS", brand=brand) for brand in cleaned],
    )
    return filter_excluded_brands(items, cleaned)


def apply_feedback_and_rerank(
    query_id: int,
    events: Sequence[RerankFeedback],
    upload_id: int | None = None,
) -> FeedbackRerankResult:
    """Rerank the existing pool with the new feedback and persist atomically only if reranking succeeds."""
    if not events:
        raise InvalidFeedbackError("feedback must contain at least one event")

    previous_results = get_results_by_query_id(query_id)
    feedback_history = get_feedback_for_query(query_id)
    processed_items = rerank(previous_results, [*feedback_history, *events], query_id, upload_id=upload_id)
    visible = _display_for_query(processed_items, query_id)

    insert_feedback_batch_for_query(query_id, events)
    logger.info("Inserted %d feedback event(s) for query %d", len(events), query_id)

    return FeedbackRerankResult(pool=visible, query_id=query_id)


def fetch_more_pool(
    query_id: int,
    schedule_clip_backfill: Callable[[], None] | None = None,
) -> FetchMoreResult:
    """Pull one extra catalogue page into the stored pool, fail-soft on upstream errors."""
    try:
        with timed(logger, "fetch_more", query_id=query_id):
            result = fetch_more_for_query(query_id, respect_first_skip=True)
        if result.added and schedule_clip_backfill is not None:
            schedule_clip_backfill()
        return result
    except Exception as e:
        logger.warning("Fetch-more failed for query %d: %s", query_id, e)
        return FetchMoreResult(added=0, exhausted=False)


def undo_feedback_and_rerank(query_id: int, upload_id: int | None = None) -> FeedbackRerankResult:
    """Delete the last feedback event for a query, then re-rank with remaining history.

    Undo never fetches more catalogue pages: it only removes the most recent steering
    event and re-ranks the existing pool, so add-then-undo stays cadence-neutral.
    """
    deleted = delete_last_feedback_for_query(query_id)
    if not deleted:
        raise ValueError("no feedback to undo")
    logger.info("Undid last feedback for query %d", query_id)

    previous_results = get_results_by_query_id(query_id)
    feedback_history = get_feedback_for_query(query_id)
    processed_items = rerank(previous_results, feedback_history, query_id, upload_id=upload_id)
    return FeedbackRerankResult(pool=_display_for_query(processed_items, query_id), query_id=query_id)
