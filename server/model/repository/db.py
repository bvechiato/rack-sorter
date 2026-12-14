"""Small helpers for the SQLite access pattern used by every repository.

Centralising the connection here keeps the ``PRAGMA``/``row_factory`` setup in one
place and avoids leaked connections when a repository forgets to ``close()``.
"""

import os
import sqlite3
import threading
from contextlib import contextmanager

from . import constants

_wal_lock = threading.Lock()
_wal_enabled_dbs: set[tuple[str, int | None, int | None]] = set()


def _wal_cache_key(db_path: str) -> tuple[str, int | None, int | None]:
    try:
        st = os.stat(db_path)
        return (db_path, st.st_dev, st.st_ino)
    except OSError:
        return (db_path, None, None)


def _ensure_wal(conn: sqlite3.Connection, db_path: str) -> None:
    """Enable SQLite WAL mode once per database file so concurrent traffic doesn't re-run PRAGMA."""
    key = _wal_cache_key(db_path)
    if key in _wal_enabled_dbs:
        return
    with _wal_lock:
        if key in _wal_enabled_dbs:
            return
        conn.execute("PRAGMA journal_mode=WAL")
        _wal_enabled_dbs.add(key)


@contextmanager
def db_connection():
    """Yield a connection with named-column rows; commit on clean exit, rollback on error."""
    db_path = str(constants.DB)
    conn = sqlite3.connect(db_path, timeout=15.0)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=15000")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA foreign_keys=ON")
        _ensure_wal(conn, db_path)
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
