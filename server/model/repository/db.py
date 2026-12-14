"""Small helpers for the SQLite access pattern used by every repository.

Centralising the connection here keeps the ``PRAGMA``/``row_factory`` setup in one
place and avoids leaked connections when a repository forgets to ``close()``.
"""

import sqlite3
import threading
from contextlib import contextmanager

from . import constants

_wal_lock = threading.Lock()
_wal_enabled_dbs: set[str] = set()


def _ensure_wal(conn: sqlite3.Connection, db_path: str) -> None:
    """Enable SQLite WAL mode once per database path so concurrent traffic doesn't re-run PRAGMA."""
    if db_path in _wal_enabled_dbs:
        return
    with _wal_lock:
        if db_path in _wal_enabled_dbs:
            return
        conn.execute("PRAGMA journal_mode=WAL")
        _wal_enabled_dbs.add(db_path)


@contextmanager
def db_connection():
    """Yield a connection with named-column rows; commit on clean exit, rollback on error."""
    db_path = str(constants.DB)
    conn = sqlite3.connect(db_path, timeout=15.0)
    conn.row_factory = sqlite3.Row
    _ensure_wal(conn, db_path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
