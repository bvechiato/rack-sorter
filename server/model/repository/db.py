"""Small helpers for the SQLite access pattern used by every repository.

Centralising the connection here keeps the ``PRAGMA``/``row_factory`` setup in one
place and avoids leaked connections when a repository forgets to ``close()``.
"""

import sqlite3
import threading
from contextlib import contextmanager

from . import constants

_wal_lock = threading.Lock()


def _ensure_wal(conn: sqlite3.Connection) -> None:
    """Enable SQLite WAL mode when not already active, avoiding write locks on steady-state traffic."""
    mode = conn.execute("PRAGMA journal_mode").fetchone()
    if mode and str(mode[0]).lower() == "wal":
        return
    with _wal_lock:
        mode = conn.execute("PRAGMA journal_mode").fetchone()
        if mode and str(mode[0]).lower() == "wal":
            return
        conn.execute("PRAGMA journal_mode=WAL")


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
        _ensure_wal(conn)
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
