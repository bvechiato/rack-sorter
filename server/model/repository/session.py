"""Sessions: the only row a client token resolves to.

A session links the upload and query created during a search and owns the page
state. The plaintext token never reaches this layer; callers pass its hash.
"""

import logging

from dtos import SessionDTO

from .db import db_connection

logger = logging.getLogger(__name__)


class UnknownTokenError(Exception):
    """No active session matches the token hash."""


_SESSION_COLUMNS = (
    "id, token_hash, upload_id, query_id, page_cursor, first_fetch_skipped, "
    "created_at, last_seen_at, revoked_at"
)


def create_session(token_hash: str, upload_id: int | None = None, query_id: int | None = None) -> int:
    with db_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO sessions (token_hash, upload_id, query_id) VALUES (?, ?, ?)",
            (token_hash, upload_id, query_id),
        )
        return cursor.lastrowid


def get_session_by_token_hash(token_hash: str) -> SessionDTO:
    with db_connection() as conn:
        row = conn.execute(
            f"SELECT {_SESSION_COLUMNS} FROM sessions WHERE token_hash = ? AND revoked_at IS NULL",
            (token_hash,),
        ).fetchone()
    if row is None:
        raise UnknownTokenError("no active session for that token")
    return SessionDTO.from_row(row)


def attach_query(session_id: int, query_id: int) -> None:
    with db_connection() as conn:
        conn.execute("UPDATE sessions SET query_id = ? WHERE id = ?", (query_id, session_id))


def get_page_state_by_query_id(query_id: int) -> tuple[int, bool]:
    """Return (next page cursor, native first-fetch skip already consumed)."""
    with db_connection() as conn:
        row = conn.execute(
            "SELECT page_cursor, first_fetch_skipped FROM sessions "
            "WHERE query_id = ? AND revoked_at IS NULL",
            (query_id,),
        ).fetchone()
    if row is None:
        return 1, False
    return row["page_cursor"], bool(row["first_fetch_skipped"])


def set_page_state_for_query_id(query_id: int, page_cursor: int, first_fetch_skipped: bool) -> None:
    with db_connection() as conn:
        conn.execute(
            "UPDATE sessions SET page_cursor = ?, first_fetch_skipped = ? WHERE query_id = ?",
            (page_cursor, int(first_fetch_skipped), query_id),
        )


def revoke_session(session_id: int) -> None:
    with db_connection() as conn:
        conn.execute(
            "UPDATE sessions SET revoked_at = CURRENT_TIMESTAMP, last_seen_at = CURRENT_TIMESTAMP "
            "WHERE id = ?",
            (session_id,),
        )
