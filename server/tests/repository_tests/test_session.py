"""Sessions repository: token lookup and durable page state."""

from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config

import config
from model.repository import constants
from model.repository import session as repo
from model.repository.session import UnknownTokenError

SERVER_DIR = Path(__file__).resolve().parents[2]


@pytest.fixture
def session_db(tmp_path, monkeypatch):
    db = tmp_path / "repo.db"
    monkeypatch.setattr(config, "DB_PATH", str(db))
    command.upgrade(Config(str(SERVER_DIR / "alembic.ini")), "head")
    monkeypatch.setattr(constants, "DB", str(db))
    return db


def test_create_and_resolve_an_upload_session(session_db):
    session_id = repo.create_session("hash-1", upload_id=5)

    session = repo.get_session_by_token_hash("hash-1")

    assert session.id == session_id
    assert session.upload_id == 5
    assert session.query_id is None
    assert (session.page_cursor, session.first_fetch_skipped) == (1, 0)


def test_attach_query_to_an_upload_session(session_db):
    session_id = repo.create_session("hash-2", upload_id=5)

    repo.attach_query(session_id, 12)

    session = repo.get_session_by_token_hash("hash-2")
    assert (session.upload_id, session.query_id) == (5, 12)


def test_unknown_and_revoked_tokens_are_rejected(session_db):
    with pytest.raises(UnknownTokenError):
        repo.get_session_by_token_hash("missing")

    session_id = repo.create_session("hash-3")
    repo.revoke_session(session_id)

    with pytest.raises(UnknownTokenError):
        repo.get_session_by_token_hash("hash-3")


def test_page_state_round_trips_and_defaults_for_unknown_queries(session_db):
    repo.create_session("hash-4", query_id=11)

    assert repo.get_page_state_by_query_id(11) == (1, False)
    repo.set_page_state_for_query_id(11, 3, True)
    assert repo.get_page_state_by_query_id(11) == (3, True)
    assert repo.get_page_state_by_query_id(999) == (1, False)


def test_revoked_session_no_longer_exposes_page_state(session_db):
    session_id = repo.create_session("hash-5", query_id=13)
    repo.set_page_state_for_query_id(13, 2, False)
    repo.revoke_session(session_id)

    assert repo.get_page_state_by_query_id(13) == (1, False)
