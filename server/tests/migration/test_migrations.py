import asyncio
import sqlite3
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory

import config

SERVER_DIR = Path(__file__).resolve().parents[2]
ALEMBIC_INI = SERVER_DIR / "alembic.ini"
TABLES = {
    "user_uploads",
    "queries",
    "search_items",
    "clip_tags",
    "rerank_feedback",
    "sessions",
}


def _alembic_config():
    return Config(str(ALEMBIC_INI))


def _db_tables(db_path):
    with sqlite3.connect(db_path) as conn:
        return {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


def test_upgrade_from_empty_db_creates_baseline(tmp_path, monkeypatch):
    db = tmp_path / "fresh.db"
    monkeypatch.setattr(config, "DB_PATH", str(db))

    command.upgrade(_alembic_config(), "head")

    assert _db_tables(db) >= TABLES
    assert "alembic_version" in _db_tables(db)


def test_stamp_at_base_then_upgrade_to_head(tmp_path, monkeypatch):
    db = tmp_path / "stamped.db"
    monkeypatch.setattr(config, "DB_PATH", str(db))
    cfg = _alembic_config()

    command.stamp(cfg, "base")
    command.upgrade(cfg, "head")

    assert _db_tables(db) >= TABLES


def test_upgrade_is_idempotent(tmp_path, monkeypatch):
    db = tmp_path / "repeat.db"
    monkeypatch.setattr(config, "DB_PATH", str(db))
    cfg = _alembic_config()

    command.upgrade(cfg, "head")
    command.upgrade(cfg, "head")

    with sqlite3.connect(db) as conn:
        version = conn.execute("SELECT version_num FROM alembic_version").fetchone()[0]
    assert version == ScriptDirectory.from_config(cfg).get_current_head()


def test_upgrade_adds_native_image_id_column(tmp_path, monkeypatch):
    db = tmp_path / "native.db"
    monkeypatch.setattr(config, "DB_PATH", str(db))

    command.upgrade(_alembic_config(), "head")

    with sqlite3.connect(db) as conn:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(user_uploads)")}
    assert "search_by_image_id" in columns


def test_0006_adds_and_removes_brand_column_on_rerank_feedback(tmp_path, monkeypatch):
    db = tmp_path / "brand_feedback.db"
    monkeypatch.setattr(config, "DB_PATH", str(db))
    cfg = _alembic_config()

    command.upgrade(cfg, "0005")
    command.upgrade(cfg, "head")
    with sqlite3.connect(db) as conn:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(rerank_feedback)")}
    assert "brand" in columns

    command.downgrade(cfg, "0005")
    with sqlite3.connect(db) as conn:
        columns_after = {row[1] for row in conn.execute("PRAGMA table_info(rerank_feedback)")}
    assert "brand" not in columns_after


def test_0004_backfills_feedback_with_the_newest_query_per_upload(tmp_path, monkeypatch):
    db = tmp_path / "query_keyed.db"
    monkeypatch.setattr(config, "DB_PATH", str(db))
    cfg = _alembic_config()

    command.upgrade(cfg, "0003")
    with sqlite3.connect(db) as conn:
        conn.execute("INSERT INTO user_uploads (id) VALUES (1), (2)")
        # Upload 1 has two queries; feedback written before 0004 belongs to the newest.
        conn.execute(
            "INSERT INTO queries (id, upload_id, search_keyword) VALUES (1, 1, 'old'), (2, 1, 'new'), (3, 2, 'other')"
        )
        conn.execute(
            """
            INSERT INTO rerank_feedback (upload_id, item_url, feedback_type)
            VALUES (1, 'u-old', 'MORE'), (1, 'u-new', 'LESS'), (2, 'u-other', 'MORE')
            """
        )

    command.upgrade(cfg, "head")

    with sqlite3.connect(db) as conn:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(rerank_feedback)")}
        indexes = {row[1] for row in conn.execute("PRAGMA index_list(rerank_feedback)")}
        rows = {
            item_url: query_id for item_url, query_id in conn.execute("SELECT item_url, query_id FROM rerank_feedback")
        }
        version = conn.execute("SELECT version_num FROM alembic_version").fetchone()[0]

    assert "query_id" in columns
    assert "ix_rerank_feedback_query_id" in indexes
    assert rows == {"u-old": 2, "u-new": 2, "u-other": 3}
    assert version == ScriptDirectory.from_config(cfg).get_current_head()


def test_0005_creates_sessions_without_backfilling_legacy_rows(tmp_path, monkeypatch):
    db = tmp_path / "sessions.db"
    monkeypatch.setattr(config, "DB_PATH", str(db))
    cfg = _alembic_config()

    command.upgrade(cfg, "0004")
    with sqlite3.connect(db) as conn:
        conn.execute("INSERT INTO user_uploads (id) VALUES (1)")
        conn.execute("INSERT INTO queries (id, upload_id, search_keyword) VALUES (1, 1, 'old')")

    command.upgrade(cfg, "head")

    with sqlite3.connect(db) as conn:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(sessions)")}
        indexes = {row[1] for row in conn.execute("PRAGMA index_list(sessions)")}
        sessions = list(conn.execute("SELECT token_hash, page_cursor, first_fetch_skipped FROM sessions"))
        version = conn.execute("SELECT version_num FROM alembic_version").fetchone()[0]

    assert {
        "id",
        "token_hash",
        "upload_id",
        "query_id",
        "page_cursor",
        "first_fetch_skipped",
        "created_at",
        "last_seen_at",
        "revoked_at",
    } <= columns
    assert "ix_sessions_token_hash" in indexes
    assert sessions == []  # legacy uploads/queries stay unreachable by token
    assert version == ScriptDirectory.from_config(cfg).get_current_head()

    command.downgrade(cfg, "0004")
    assert "sessions" not in _db_tables(db)


def test_app_startup_applies_migrations(tmp_path, monkeypatch):
    from model.repository import constants as repo_constants

    db = tmp_path / "app.db"
    monkeypatch.setattr(config, "DB_PATH", str(db))
    monkeypatch.setattr(repo_constants, "DB", str(db))
    monkeypatch.setattr(repo_constants, "UPLOADS_PATH", str(tmp_path / "uploads"))

    import main

    async def _enter_lifespan():
        async with main.lifespan(app=None):
            pass

    asyncio.run(_enter_lifespan())

    assert _db_tables(db) >= TABLES
