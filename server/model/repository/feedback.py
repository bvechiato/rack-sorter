import logging
from collections.abc import Sequence

from dtos import RerankFeedback

from .db import db_connection
from .query import get_query_by_upload_id

logger = logging.getLogger(__name__)


def insert_feedback_for_query(
    query_id: int,
    item_url: str,
    feedback_type: str,
    concept: str | None = None,
    aesthetic: str | None = None,
    brand: str | None = None,
):
    logger.info(
        "Inserting feedback for query %s, %s, %s, %s, %s, %s",
        query_id,
        feedback_type,
        concept,
        item_url,
        aesthetic,
        brand,
    )
    with db_connection() as conn:
        cursor = conn.cursor()
        try:
            cursor.execute(
                """
                INSERT INTO rerank_feedback (query_id, upload_id, item_url, feedback_type, concept, aesthetic, brand)
                VALUES (?, NULL, ?, ?, ?, ?, ?)
                """,
                (query_id, item_url, feedback_type, concept, aesthetic, brand),
            )
        except Exception:
            logger.exception("Could not insert feedback for query %s", query_id)
            raise


def insert_feedback_batch_for_query(query_id: int, events: Sequence[RerankFeedback]) -> None:
    """Insert a batch of feedback events atomically in a single SQLite transaction."""
    if not events:
        return
    rows = [(query_id, e.item_url, e.feedback_type, e.concept, e.aesthetic, e.brand) for e in events]
    with db_connection() as conn:
        cursor = conn.cursor()
        try:
            cursor.executemany(
                """
                INSERT INTO rerank_feedback (query_id, upload_id, item_url, feedback_type, concept, aesthetic, brand)
                VALUES (?, NULL, ?, ?, ?, ?, ?)
                """,
                rows,
            )
        except Exception:
            logger.exception("Could not insert feedback batch for query %s", query_id)
            raise


def insert_rerank_feedback(
    upload_id: int,
    item_url: str,
    feedback_type: str,
    concept: str | None = None,
    aesthetic: str | None = None,
    brand: str | None = None,
):
    """Compatibility wrapper for callers that still know only an upload id."""
    try:
        query_id = get_query_by_upload_id(upload_id).id
    except ValueError:
        logger.warning("Could not insert feedback: no query for upload %s", upload_id)
        return
    insert_feedback_for_query(query_id, item_url, feedback_type, concept, aesthetic, brand)


def get_feedback_for_query(query_id: int) -> list[RerankFeedback]:
    with db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT item_url, feedback_type, concept, aesthetic, brand
            FROM rerank_feedback
            WHERE query_id = ?
            ORDER BY id ASC
            """,
            (query_id,),
        )
        rows = cursor.fetchall()

    return [RerankFeedback.from_row(row) for row in rows]


def get_feedback_for_upload(upload_id: int) -> list[RerankFeedback]:
    return get_feedback_for_query(get_query_by_upload_id(upload_id).id)


def delete_last_feedback_for_query(query_id: int) -> bool:
    """Delete the most recent feedback row for a query.

    Returns True if a row was deleted, False if there was nothing to undo.
    """
    logger.info("Deleting last feedback for query %s", query_id)
    with db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT id FROM rerank_feedback
            WHERE query_id = ?
            ORDER BY id DESC
            LIMIT 1
            """,
            (query_id,),
        )
        row = cursor.fetchone()
        if not row:
            return False
        cursor.execute("DELETE FROM rerank_feedback WHERE id = ?", (row[0],))
    return True


def delete_last_feedback_for_upload(upload_id: int) -> bool:
    return delete_last_feedback_for_query(get_query_by_upload_id(upload_id).id)


def get_last_feedback_for_query(query_id: int):
    """Return the most recent feedback event for a query, or None if none exists."""
    with db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT item_url, feedback_type, concept, aesthetic, brand
            FROM rerank_feedback
            WHERE query_id = ?
            ORDER BY id DESC
            LIMIT 1
            """,
            (query_id,),
        )
        row = cursor.fetchone()
        if not row:
            return None
        return RerankFeedback.from_row(row)


def get_last_feedback_for_upload(upload_id: int):
    return get_last_feedback_for_query(get_query_by_upload_id(upload_id).id)
