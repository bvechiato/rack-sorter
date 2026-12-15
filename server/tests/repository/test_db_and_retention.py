"""SQLite safety pragmas, single-process concurrency, and retention pruning (#73)."""

import asyncio
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config

import config
from model.repository import constants, retention
from model.repository.db import db_connection
from model.repository.retention import _remove_upload_files, prune_expired_data
from model.repository.session import create_session, get_session_by_token_hash

SERVER_DIR = Path(__file__).resolve().parents[2]


@pytest.fixture
def isolated_db(tmp_path, monkeypatch):
    db = tmp_path / "retention.db"
    uploads_dir = tmp_path / "uploads"
    uploads_dir.mkdir()
    monkeypatch.setattr(config, "DB_PATH", str(db))
    monkeypatch.setattr(config, "UPLOADS_PATH", str(uploads_dir))
    command.upgrade(Config(str(SERVER_DIR / "alembic.ini")), "head")
    monkeypatch.setattr(constants, "DB", str(db))
    monkeypatch.setattr(constants, "UPLOADS_PATH", str(uploads_dir))
    return db, uploads_dir


def test_db_connection_enforces_sqlite_safety_pragmas(isolated_db):
    with db_connection() as conn:
        journal_mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        busy_timeout = conn.execute("PRAGMA busy_timeout").fetchone()[0]
        foreign_keys = conn.execute("PRAGMA foreign_keys").fetchone()[0]
        synchronous = conn.execute("PRAGMA synchronous").fetchone()[0]

    assert str(journal_mode).lower() == "wal"
    assert busy_timeout == 15000
    assert foreign_keys == 1
    assert synchronous == 1  # NORMAL


def test_foreign_keys_reject_dangling_session_references(isolated_db):
    with pytest.raises(sqlite3.IntegrityError):
        create_session("dangling-hash", upload_id=9999)


def test_concurrent_reads_and_writes_succeed_without_corruption(isolated_db):
    def worker(idx: int) -> str:
        token_hash = f"concurrent-token-{idx}"
        create_session(token_hash)
        session = get_session_by_token_hash(token_hash)
        return session.token_hash

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(worker, range(40)))

    assert len(results) == 40
    with db_connection() as conn:
        count = conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]
    assert count == 40


def _insert_full_chain(
    conn: sqlite3.Connection,
    *,
    tag: str,
    upload_ts: str,
    query_ts: str,
    session_ts: str,
    image_path: str | None = None,
) -> tuple[int, int, int]:
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO user_uploads (timestamp, image_path, embedding, clip_embedding) VALUES (?, ?, ?, ?)",
        (upload_ts, image_path, b"\x00\x00\x00\x00", b"\x00\x00\x00\x00"),
    )
    upload_id = cur.lastrowid
    cur.execute(
        "INSERT INTO clip_tags (upload_id, tag_name, score, category_type) VALUES (?, ?, ?, ?)",
        (upload_id, f"tag-{tag}", 0.9, "style"),
    )
    cur.execute(
        "INSERT INTO queries (upload_id, timestamp, search_keyword, query_params) VALUES (?, ?, ?, ?)",
        (upload_id, query_ts, f"kw-{tag}", "search_text=coat"),
    )
    query_id = cur.lastrowid
    cur.execute(
        "INSERT INTO search_items (query_id, title, url, image_url) VALUES (?, ?, ?, ?)",
        (query_id, f"item-{tag}", f"https://vinted.co.uk/items/{tag}", "https://images1.vinted.net/a.jpg"),
    )
    cur.execute(
        """
        INSERT INTO rerank_feedback (upload_id, query_id, item_url, feedback_type, timestamp)
        VALUES (?, ?, ?, 'MORE', ?)
        """,
        (upload_id, query_id, f"https://vinted.co.uk/items/{tag}", query_ts),
    )
    cur.execute(
        "INSERT INTO sessions (token_hash, upload_id, query_id, created_at) VALUES (?, ?, ?, ?)",
        (f"hash-{tag}", upload_id, query_id, session_ts),
    )
    session_id = cur.lastrowid
    return upload_id, query_id, session_id


def test_prune_expired_data_deletes_old_rows_and_preserves_active_references(isolated_db):
    _db, uploads_dir = isolated_db
    old_file = uploads_dir / "old.jpg"
    old_file.write_bytes(b"old-image")
    kept_file = uploads_dir / "kept.jpg"
    kept_file.write_bytes(b"kept-image")

    old_ts = "2026-11-01 00:00:00"
    recent_ts = "2026-12-10 00:00:00"
    now = datetime(2026, 12, 14, 0, 0, 0, tzinfo=UTC)

    with db_connection() as conn:
        # 1. Fully expired chain (should be deleted completely, including its file)
        _insert_full_chain(
            conn,
            tag="expired",
            upload_ts=old_ts,
            query_ts=old_ts,
            session_ts=old_ts,
            image_path="old.jpg",
        )
        # 2. Recent chain (should be preserved completely)
        _insert_full_chain(
            conn,
            tag="recent",
            upload_ts=recent_ts,
            query_ts=recent_ts,
            session_ts=recent_ts,
            image_path="kept.jpg",
        )
        # 3. Old upload/query still referenced by an active session (must be protected)
        _insert_full_chain(
            conn,
            tag="active-ref",
            upload_ts=old_ts,
            query_ts=old_ts,
            session_ts=recent_ts,
        )

    counts = prune_expired_data(14, now=now)

    assert counts == {
        "sessions": 1,
        "search_items": 1,
        "rerank_feedback": 1,
        "queries": 1,
        "clip_tags": 1,
        "user_uploads": 1,
        "upload_files": 1,
    }
    assert not old_file.exists()
    assert kept_file.exists()

    with db_connection() as conn:
        remaining_sessions = [r["token_hash"] for r in conn.execute("SELECT token_hash FROM sessions").fetchall()]
        remaining_uploads = conn.execute("SELECT COUNT(*) FROM user_uploads").fetchone()[0]
        remaining_queries = conn.execute("SELECT COUNT(*) FROM queries").fetchone()[0]

    assert sorted(remaining_sessions) == ["hash-active-ref", "hash-recent"]
    assert remaining_uploads == 2
    assert remaining_queries == 2


def test_prune_expired_data_is_noop_when_disabled(isolated_db):
    with db_connection() as conn:
        _insert_full_chain(
            conn,
            tag="ancient",
            upload_ts="2020-01-01 00:00:00",
            query_ts="2020-01-01 00:00:00",
            session_ts="2020-01-01 00:00:00",
        )

    counts = prune_expired_data(0, now=datetime(2026, 12, 14, tzinfo=UTC))

    assert all(v == 0 for v in counts.values())
    with db_connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 1


def test_wal_reenabled_when_db_file_replaced_at_same_path(isolated_db):
    db, _uploads_dir = isolated_db
    with db_connection() as conn:
        assert str(conn.execute("PRAGMA journal_mode").fetchone()[0]).lower() == "wal"

    # Replace the DB file at the exact same path (new inode, starts in DELETE mode).
    for suffix in ("", "-wal", "-shm"):
        p = Path(f"{db}{suffix}")
        if p.exists():
            p.unlink()
    sqlite3.connect(db).close()

    with db_connection() as conn:
        assert str(conn.execute("PRAGMA journal_mode").fetchone()[0]).lower() == "wal"


def test_prune_respects_last_seen_at_recent_query_keyword_only_and_legacy_feedback(isolated_db):
    old_ts = "2026-11-01 00:00:00"
    recent_ts = "2026-12-10 00:00:00"
    now = datetime(2026, 12, 14, 0, 0, 0, tzinfo=UTC)

    with db_connection() as conn:
        cur = conn.cursor()
        # 1. Session with old created_at but recent last_seen_at must survive.
        cur.execute(
            "INSERT INTO sessions (token_hash, created_at, last_seen_at) VALUES (?, ?, ?)",
            ("recent-seen", old_ts, recent_ts),
        )
        # 2. Old upload protected by a recent query (no active session).
        cur.execute("INSERT INTO user_uploads (timestamp) VALUES (?)", (old_ts,))
        protected_upload_id = cur.lastrowid
        cur.execute(
            "INSERT INTO queries (upload_id, timestamp, search_keyword, query_params) VALUES (?, ?, ?, ?)",
            (protected_upload_id, recent_ts, "coat", "search_text=coat"),
        )
        # 3. Expired keyword-only query (upload_id IS NULL).
        cur.execute(
            "INSERT INTO queries (upload_id, timestamp, search_keyword, query_params) VALUES (NULL, ?, ?, ?)",
            (old_ts, "boots", "search_text=boots"),
        )
        kw_query_id = cur.lastrowid
        cur.execute(
            "INSERT INTO search_items (query_id, title, url, image_url) VALUES (?, ?, ?, ?)",
            (kw_query_id, "boot", "https://vinted.co.uk/items/boot", "https://images1.vinted.net/b.jpg"),
        )
        # 4. Expired upload with legacy rerank_feedback (query_id IS NULL, upload_id IS NOT NULL).
        cur.execute("INSERT INTO user_uploads (timestamp) VALUES (?)", (old_ts,))
        legacy_upload_id = cur.lastrowid
        cur.execute(
            """
            INSERT INTO rerank_feedback (upload_id, query_id, item_url, feedback_type, timestamp)
            VALUES (?, NULL, ?, 'LESS', ?)
            """,
            (legacy_upload_id, "https://vinted.co.uk/items/legacy", old_ts),
        )

    counts = prune_expired_data(14, now=now)

    assert counts["sessions"] == 0
    assert counts["queries"] == 1
    assert counts["search_items"] == 1
    assert counts["rerank_feedback"] == 1
    assert counts["user_uploads"] == 1

    with db_connection() as conn:
        assert conn.execute("SELECT token_hash FROM sessions").fetchall()[0]["token_hash"] == "recent-seen"
        assert conn.execute("SELECT id FROM user_uploads").fetchall()[0]["id"] == protected_upload_id


def test_prune_chunks_deletes_above_chunk_size(isolated_db, monkeypatch):
    monkeypatch.setattr(retention, "_CHUNK_SIZE", 2)
    old_ts = "2026-11-01 00:00:00"
    now = datetime(2026, 12, 14, 0, 0, 0, tzinfo=UTC)

    with db_connection() as conn:
        for i in range(5):
            _insert_full_chain(
                conn,
                tag=f"chunk-{i}",
                upload_ts=old_ts,
                query_ts=old_ts,
                session_ts=old_ts,
            )

    counts = prune_expired_data(14, now=now)
    assert counts["sessions"] == 5
    assert counts["queries"] == 5
    assert counts["user_uploads"] == 5


def test_remove_upload_files_blocks_path_traversal_and_symlinks(isolated_db, tmp_path):
    _db, uploads_dir = isolated_db
    outside = tmp_path / "secret.jpg"
    outside.write_bytes(b"do-not-delete")
    symlink = uploads_dir / "link.jpg"
    symlink.symlink_to(outside)
    valid = uploads_dir / "valid.jpg"
    valid.write_bytes(b"ok-to-delete")

    removed = _remove_upload_files(["../secret.jpg", str(outside), "link.jpg", "valid.jpg"])

    assert removed == 1
    assert outside.exists()
    assert symlink.is_symlink()
    assert not valid.exists()


def test_env_number_validation(monkeypatch):
    monkeypatch.setenv("RS_TEST_NONNEG", "0")
    assert config.env_number("RS_TEST_NONNEG", 14, minimum=0) == 0

    monkeypatch.setenv("RS_TEST_NONNEG", "7")
    assert config.env_number("RS_TEST_NONNEG", 14, minimum=0) == 7

    monkeypatch.setenv("RS_TEST_NONNEG", "-1")
    with pytest.raises(ValueError, match=">= 0"):
        config.env_number("RS_TEST_NONNEG", 14, minimum=0)

    monkeypatch.setenv("RS_TEST_NONNEG", "abc")
    with pytest.raises(ValueError, match=">= 0"):
        config.env_number("RS_TEST_NONNEG", 14, minimum=0)


def test_lifespan_runs_startup_prune_and_handles_errors_gracefully(isolated_db, monkeypatch):
    import main
    from service.session import repository as service_repo

    calls: list[int] = []

    def fake_prune(days: int) -> dict[str, int]:
        calls.append(days)
        return {"sessions": 0}

    monkeypatch.setattr(service_repo, "prune_expired_data", fake_prune)
    monkeypatch.setattr(main, "WARM_MODELS", False)

    # Enabled: calls prune_expired_data with RETENTION_DAYS.
    monkeypatch.setattr(main, "RETENTION_DAYS", 14)

    async def _run():
        async with main.lifespan(app=None):
            pass

    asyncio.run(_run())
    assert calls == [14]

    # Disabled (0): skips prune_expired_data.
    calls.clear()
    monkeypatch.setattr(main, "RETENTION_DAYS", 0)
    asyncio.run(_run())
    assert calls == []

    # Transient failure: logged, does not crash startup.
    def boom(_days: int) -> dict[str, int]:
        raise RuntimeError("transient lock")

    monkeypatch.setattr(service_repo, "prune_expired_data", boom)
    monkeypatch.setattr(main, "RETENTION_DAYS", 14)
    asyncio.run(_run())
