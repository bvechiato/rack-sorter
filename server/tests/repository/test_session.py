"""Sessions repository: token lookup and durable page state."""

from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config

import config
from model.repository import constants
from model.repository import query as query_repo
from model.repository import session as repo
from model.repository import user_uploads as upload_repo
from model.repository.session import UnknownTokenError

SERVER_DIR = Path(__file__).resolve().parents[2]


@pytest.fixture
def session_db(tmp_path, monkeypatch):
    db = tmp_path / "repo.db"
    monkeypatch.setattr(config, "DB_PATH", str(db))
    command.upgrade(Config(str(SERVER_DIR / "alembic.ini")), "head")
    monkeypatch.setattr(constants, "DB", str(db))
    return db


def _seed_upload() -> int:
    return upload_repo.insert_user_upload(None, [0.1, 0.2], [0.3, 0.4])


def _seed_query(upload_id: int | None = None) -> int:
    return query_repo.insert_query(upload_id, "jacket", "search_text=jacket")


def test_create_and_resolve_an_upload_session(session_db):
    upload_id = _seed_upload()
    session_id = repo.create_session("hash-1", upload_id=upload_id)

    session = repo.get_session_by_token_hash("hash-1")

    assert session.id == session_id
    assert session.upload_id == upload_id
    assert session.query_id is None
    assert (session.page_cursor, session.first_fetch_skipped) == (1, 0)


def test_attach_query_to_an_upload_session(session_db):
    upload_id = _seed_upload()
    query_id = _seed_query(upload_id)
    session_id = repo.create_session("hash-2", upload_id=upload_id)

    repo.attach_query(session_id, query_id)

    session = repo.get_session_by_token_hash("hash-2")
    assert (session.upload_id, session.query_id) == (upload_id, query_id)


def test_unknown_and_revoked_tokens_are_rejected(session_db):
    with pytest.raises(UnknownTokenError):
        repo.get_session_by_token_hash("missing")

    session_id = repo.create_session("hash-3")
    repo.revoke_session(session_id)

    with pytest.raises(UnknownTokenError):
        repo.get_session_by_token_hash("hash-3")


def test_page_state_round_trips_and_defaults_for_unknown_queries(session_db):
    query_id = _seed_query()
    repo.create_session("hash-4", query_id=query_id)

    assert repo.get_page_state_by_query_id(query_id) == (1, False)
    repo.set_page_state_for_query_id(query_id, 3, True)
    assert repo.get_page_state_by_query_id(query_id) == (3, True)
    assert repo.get_page_state_by_query_id(999) == (1, False)


def test_revoked_session_no_longer_exposes_page_state(session_db):
    query_id = _seed_query()
    session_id = repo.create_session("hash-5", query_id=query_id)
    repo.set_page_state_for_query_id(query_id, 2, False)
    repo.revoke_session(session_id)

    assert repo.get_page_state_by_query_id(query_id) == (1, False)
