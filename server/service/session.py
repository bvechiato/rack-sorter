"""Session and query lookup facade for the API layer."""

from dtos import QueryDTO, SessionDTO
from model.repository.query import get_query_by_id as _get_query_by_id
from model.repository.session import (
    UnknownTokenError,
)
from model.repository.session import (
    attach_query as _attach_query,
)
from model.repository.session import (
    create_session as _create_session,
)
from model.repository.session import (
    get_session_by_token_hash as _get_session_by_token_hash,
)

__all__ = [
    "UnknownTokenError",
    "attach_query",
    "create_session",
    "get_query_by_id",
    "get_session_by_token_hash",
]


def create_session(token_hash: str, upload_id: int | None = None, query_id: int | None = None) -> int:
    return _create_session(token_hash, upload_id=upload_id, query_id=query_id)


def get_session_by_token_hash(token_hash: str) -> SessionDTO:
    return _get_session_by_token_hash(token_hash)


def attach_query(session_id: int, query_id: int) -> None:
    _attach_query(session_id, query_id)


def get_query_by_id(query_id: int) -> QueryDTO:
    return _get_query_by_id(query_id)
