"""Orchestration for a feedback request: persist, fetch more, rerank once.

Kept out of the HTTP layer so routers stay thin and the flow is reusable/testable.
"""

import logging
from collections.abc import Callable, Sequence

from dtos import FeedbackRerankResult, RerankFeedback
from model.repository.feedback import (
    delete_last_feedback_for_query,
    get_feedback_for_query,
    get_last_feedback_for_query,
    insert_feedback_for_query,
)
from model.repository.query import get_query_by_id
from service.display import display_items
from service.pool import fetch_more_for_query, should_skip_first_fetch
from service.repository import get_results_by_query_id
from service.rerank import rerank
from service.timing import timed

logger = logging.getLogger(__name__)


def _display_for_query(items, query_id: int):
    """Apply the native display cap; keyword searches keep the whole pool."""
    query = get_query_by_id(query_id)
    return display_items(items, query.query_params)


def get_last_feedback(query_id: int) -> RerankFeedback | None:
    """Return the most recent feedback event for a query, or None."""
    return get_last_feedback_for_query(query_id)


def apply_feedback_and_rerank(
    query_id: int,
    events: Sequence[RerankFeedback],
    fetch_more: bool,
    upload_id: int | None = None,
    schedule_clip_backfill: Callable[[], None] | None = None,
) -> FeedbackRerankResult:
    """Persist feedback, fetch one page, then rerank once."""
    if not events:
        raise ValueError("feedback must contain at least one event")

    for event in events:
        insert_feedback_for_query(query_id, event.item_url, event.feedback_type, event.concept, event.aesthetic)
    logger.info("Inserted %d feedback event(s) for query %d", len(events), query_id)

    if fetch_more and not should_skip_first_fetch(query_id):
        try:
            with timed(logger, "feedback fetch_more", query_id=query_id):
                added = fetch_more_for_query(query_id)
            if added and schedule_clip_backfill is not None:
                schedule_clip_backfill()
        except Exception as e:
            logger.warning("Fetch-more failed for query %d: %s; ranking the existing pool", query_id, e)

    previous_results = get_results_by_query_id(query_id)
    feedback_history = get_feedback_for_query(query_id)
    processed_items = rerank(previous_results, feedback_history, query_id, upload_id=upload_id)
    return FeedbackRerankResult(pool=_display_for_query(processed_items, query_id), query_id=query_id)


def undo_feedback_and_rerank(query_id: int, upload_id: int | None = None) -> FeedbackRerankResult:
    """Delete the last feedback event for a query, then re-rank with remaining history.

    Undo never fetches more catalogue pages: it only removes the most recent steering
    event and re-ranks the existing pool, so add-then-undo stays cadence-neutral
    (no fetch-more slot consumed).
    """
    deleted = delete_last_feedback_for_query(query_id)
    if not deleted:
        raise ValueError("no feedback to undo")
    logger.info("Undid last feedback for query %d", query_id)

    previous_results = get_results_by_query_id(query_id)
    feedback_history = get_feedback_for_query(query_id)
    processed_items = rerank(previous_results, feedback_history, query_id, upload_id=upload_id)
    return FeedbackRerankResult(pool=_display_for_query(processed_items, query_id), query_id=query_id)
