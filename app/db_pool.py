"""Thread-safe SQLite connection pool.

Avoids the overhead of opening/closing connections on every retrieval call.
SQLite connections are not thread-safe, so each thread gets its own connection
via threading.local(). Connections are reused across calls within the same thread.
"""

import hashlib as _hashlib
import logging
import os
import sqlite3
import threading

log = logging.getLogger(__name__)

_local = threading.local()
_pools: dict[str, bool] = {}  # track which DB paths have been initialized
_pools_lock = threading.Lock()


def get_connection(db_path: str) -> sqlite3.Connection:
    """Get a reusable SQLite connection for the current thread.

    Each thread maintains its own connection to avoid SQLite's threading
    restrictions. Connections are created lazily and cached in thread-local
    storage, so repeated calls return the same connection.

    The connection has row_factory=sqlite3.Row for dict-style access
    and WAL mode for concurrent read performance.
    """
    attr = f"_con_{_hashlib.sha256(db_path.encode()).hexdigest()[:16]}"

    con = getattr(_local, attr, None)
    if con is not None:
        try:
            # Verify connection is still alive
            con.execute("SELECT 1")
            return con
        except Exception:
            # Connection went stale — recreate
            try:
                con.close()
            except Exception:
                pass
            setattr(_local, attr, None)

    if not os.path.exists(db_path):
        raise FileNotFoundError(f"Database not found: {db_path}")

    con = sqlite3.connect(db_path, check_same_thread=False)
    con.row_factory = sqlite3.Row

    # Enable WAL mode for concurrent reads (only needs to be done once per DB)
    with _pools_lock:
        if db_path not in _pools:
            try:
                con.execute("PRAGMA journal_mode=WAL")
                con.execute("PRAGMA synchronous=NORMAL")
                con.execute("PRAGMA cache_size=-8000")  # 8MB cache
                log.info("db_pool: initialized WAL mode for %s", db_path)
            except Exception as e:
                log.warning("db_pool: WAL init failed for %s: %s", db_path, e)
            _pools[db_path] = True

    setattr(_local, attr, con)
    log.debug("db_pool: new connection for thread=%s db=%s", threading.current_thread().name, db_path)
    return con


def close_all():
    """Close all connections in the current thread (call at shutdown)."""
    for attr in list(vars(_local)):
        if attr.startswith("_con_"):
            con = getattr(_local, attr, None)
            if con:
                try:
                    con.close()
                except Exception:
                    pass
            delattr(_local, attr)
    log.info("db_pool: closed all connections for thread=%s", threading.current_thread().name)
