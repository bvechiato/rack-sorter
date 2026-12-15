"""Retention cleanup for the single-process SQLite store.

Deletes expired sessions, queries, candidate items, feedback, tags, and uploads
in foreign-key-safe order so a single-machine database does not grow unbounded.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path

from . import constants
from .db import db_connection

logger = logging.getLogger(__name__)

_CHUNK_SIZE = 500


def _delete_by_ids(conn, table: str, column: str, ids: Sequence[int]) -> int:
    deleted = 0
    for start in range(0, len(ids), _CHUNK_SIZE):
        chunk = ids[start : start + _CHUNK_SIZE]
        placeholders = ",".join("?" for _ in chunk)
        cursor = conn.execute(f"DELETE FROM {table} WHERE {column} IN ({placeholders})", chunk)
        deleted += cursor.rowcount
    return deleted


def _remove_upload_files(image_paths: Sequence[str]) -> int:
    if not image_paths:
        return 0
    uploads_root = Path(constants.UPLOADS_PATH).resolve()
    removed = 0
    for rel_path in image_paths:
        if not rel_path:
            continue
        candidate = (uploads_root / rel_path).resolve()
        try:
            candidate.relative_to(uploads_root)
        except ValueError:
            logger.warning("Skipping upload file outside uploads directory: %s", rel_path)
            continue
        try:
            if candidate.is_file():
                candidate.unlink()
                removed += 1
        except OSError as exc:
            logger.warning("Failed to remove expired upload file %s: %s", candidate, exc)
    return removed


def prune_expired_data(retention_days: int, *, now: datetime | None = None) -> dict[str, int]:
    """Delete rows older than ``retention_days`` in foreign-key-safe order.

    Passing ``retention_days <= 0`` disables pruning and returns zero counts.
    Rows still referenced by a non-expired session (or non-expired query) are kept.
    """
    counts = {
        "sessions": 0,
        "search_items": 0,
        "rerank_feedback": 0,
        "queries": 0,
        "clip_tags": 0,
        "user_uploads": 0,
        "upload_files": 0,
    }
    if retention_days <= 0:
        return counts

    reference_time = now if now is not None else datetime.now(UTC)
    if reference_time.tzinfo is not None:
        reference_time = reference_time.astimezone(UTC)
    cutoff = (reference_time - timedelta(days=retention_days)).strftime("%Y-%m-%d %H:%M:%S")

    expired_image_paths: list[str] = []
    with db_connection() as conn:
        counts["sessions"] = conn.execute(
            "DELETE FROM sessions WHERE COALESCE(last_seen_at, created_at) < ?",
            (cutoff,),
        ).rowcount

        expired_query_ids = [
            row["id"]
            for row in conn.execute(
                """
                SELECT id FROM queries
                WHERE timestamp < ?
                  AND id NOT IN (SELECT query_id FROM sessions WHERE query_id IS NOT NULL)
                """,
                (cutoff,),
            ).fetchall()
        ]
        if expired_query_ids:
            counts["search_items"] += _delete_by_ids(conn, "search_items", "query_id", expired_query_ids)
            counts["rerank_feedback"] += _delete_by_ids(conn, "rerank_feedback", "query_id", expired_query_ids)
            counts["queries"] += _delete_by_ids(conn, "queries", "id", expired_query_ids)

        expired_uploads = conn.execute(
            """
            SELECT id, image_path FROM user_uploads
            WHERE timestamp < ?
              AND id NOT IN (SELECT upload_id FROM sessions WHERE upload_id IS NOT NULL)
              AND id NOT IN (SELECT upload_id FROM queries WHERE upload_id IS NOT NULL)
            """,
            (cutoff,),
        ).fetchall()
        expired_upload_ids = [row["id"] for row in expired_uploads]
        expired_image_paths = [row["image_path"] for row in expired_uploads if row["image_path"]]
        if expired_upload_ids:
            counts["rerank_feedback"] += _delete_by_ids(conn, "rerank_feedback", "upload_id", expired_upload_ids)
            counts["clip_tags"] += _delete_by_ids(conn, "clip_tags", "upload_id", expired_upload_ids)
            counts["user_uploads"] += _delete_by_ids(conn, "user_uploads", "id", expired_upload_ids)

    counts["upload_files"] = _remove_upload_files(expired_image_paths)
    return counts
