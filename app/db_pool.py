"""Thread-safe SQLite connection pool.

Avoids the overhead of opening/closing connections on every retrieval call.
SQLite connections are not thread-safe, so each thread gets its own connection
via threading.local(). Connections are reused across calls within the same thread.

IMPORTANT: All calls from async handlers (FastAPI async def endpoints) MUST go
through asyncio.to_thread(). Calling get_connection() directly from an async
handler will share the event-loop thread's connection across all concurrent
requests, risking data corruption. A dev-mode warning is emitted if this is
detected at runtime.
"""

import asyncio
import hashlib as _hashlib
import logging
import os
import sqlite3
import threading
import traceback

log = logging.getLogger(__name__)

_local = threading.local()
_pools: dict[str, bool] = {}  # track which DB paths have been initialized
_pools_lock = threading.Lock()

# Track whether the dev-mode async-context warning has been shown
_async_warning_shown: set[str] = set()


def _check_async_context_safety():
    """Dev-mode guardrail: warn if get_connection() is called from the event-loop thread.

    When an async handler calls sync DB code directly (without asyncio.to_thread()),
    all concurrent async requests share the same threading.local() connection.
    This function detects that pattern and emits a warning with a stack trace
    so developers can fix it immediately.

    Only fires in development (ENVIRONMENT != 'production') and only once per
    unique call site to avoid log spam.
    """
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return  # Not in an async context — all good

    # We're on a thread with a running event loop. This means a sync DB call
    # is executing directly on the event-loop thread (not in to_thread()).
    caller = "".join(traceback.format_stack(limit=6)[:-1])
    caller_hash = hash(caller)
    caller_key = str(caller_hash)

    if caller_key not in _async_warning_shown:
        _async_warning_shown.add(caller_key)
        log.warning(
            "⚠️  ASYNC-SAFETY: get_connection() called from the event-loop thread. "
            "This will share a single SQLite connection across all concurrent async "
            "requests. Wrap the call with asyncio.to_thread().\n"
            "Stack trace:\n%s",
            caller,
        )


_DB_KIND_PATHS: dict[str, str] = {}  # populated by init_db_kinds()
_boundary_warnings_shown: set[str] = set()


def init_db_kinds(curated_path: str, ops_path: str) -> None:
    """Register DB kind→path mappings. Call once at startup."""
    _DB_KIND_PATHS["curated"] = curated_path
    _DB_KIND_PATHS["ops"] = ops_path


def _check_boundary(kind: str | None) -> None:
    """Dev-only: warn if a module accesses the wrong DB kind.

    Retriever modules should only use 'curated'.
    Ops modules (job_manager, response_cache, audit, history) should only use 'ops'.
    """
    if kind is None:
        return
    import inspect

    frame = inspect.currentframe()
    caller_file = ""
    if frame and frame.f_back and frame.f_back.f_back:
        caller_file = frame.f_back.f_back.f_globals.get("__file__", "")

    warning_key = f"{caller_file}:{kind}"
    if warning_key in _boundary_warnings_shown:
        return

    if "/retrievers/" in caller_file and kind == "ops":
        _boundary_warnings_shown.add(warning_key)
        log.warning(
            "⚠️  DB-BOUNDARY: retriever module %s accessing ops.db. "
            "Retrievers should only use kind='curated'.\n%s",
            caller_file,
            "".join(traceback.format_stack(limit=4)[:-1]),
        )
    elif (
        any(
            m in caller_file
            for m in ("/job_manager.", "/response_cache.", "/audit.", "/history.")
        )
        and kind == "curated"
    ):
        _boundary_warnings_shown.add(warning_key)
        log.warning(
            "⚠️  DB-BOUNDARY: ops module %s accessing curated.db. "
            "Ops modules should only use kind='ops'.\n%s",
            caller_file,
            "".join(traceback.format_stack(limit=4)[:-1]),
        )


def get_connection(
    db_path: str | None = None, *, kind: str | None = None
) -> sqlite3.Connection:
    """Get a reusable SQLite connection for the current thread.

    Usage:
        get_connection(kind="curated")   # preferred — uses registered path
        get_connection(kind="ops")       # preferred — uses registered path
        get_connection("data/curated.db")  # backward compat — explicit path

    Each thread maintains its own connection to avoid SQLite's threading
    restrictions. Connections are created lazily and cached in thread-local
    storage, so repeated calls return the same connection.

    The connection has row_factory=sqlite3.Row for dict-style access
    and WAL mode for concurrent read performance.
    """
    if kind is not None:
        if kind not in _DB_KIND_PATHS:
            raise ValueError(
                f"Unknown DB kind {kind!r}. Call init_db_kinds() first or use kind='curated'|'ops'."
            )
        db_path = _DB_KIND_PATHS[kind]
        _check_boundary(kind)
    elif db_path is None:
        raise ValueError("Either db_path or kind must be provided")

    # Dev-mode guardrail: detect unsafe async-context calls
    _check_async_context_safety()

    attr = f"_con_{_hashlib.sha256(db_path.encode()).hexdigest()[:16]}"

    con = getattr(_local, attr, None)
    if con is not None:
        try:
            # Verify connection is still alive
            con.execute("SELECT 1")
            return con
        except sqlite3.Error as e:
            # Connection went stale — recreate
            log.debug("db_pool: stale connection for %s: %s", db_path, e)
            try:
                con.close()
            except sqlite3.Error:
                pass
            setattr(_local, attr, None)

    if not os.path.exists(db_path):
        raise FileNotFoundError(f"Database not found: {db_path}")

    con = sqlite3.connect(db_path, check_same_thread=False)
    con.row_factory = sqlite3.Row

    # Per-connection PRAGMAs — must be set on EVERY new connection, not just
    # the first one for this db_path. busy_timeout in particular is critical:
    # without it, any writer hitting a WAL lock fails immediately with
    # SQLITE_BUSY instead of waiting, causing intermittent failures under load.
    try:
        con.execute("PRAGMA busy_timeout=30000")  # 30s wait on lock contention
        con.execute("PRAGMA synchronous=NORMAL")
        con.execute("PRAGMA cache_size=-8000")  # 8MB cache
        con.execute("PRAGMA foreign_keys=ON")
    except sqlite3.Error as e:
        log.warning("db_pool: per-connection PRAGMA init failed for %s: %s", db_path, e)

    # journal_mode=WAL is database-wide (persists in the DB file header) and
    # only needs to be set once per DB path.
    with _pools_lock:
        if db_path not in _pools:
            try:
                con.execute("PRAGMA journal_mode=WAL")
                log.info("db_pool: initialized WAL mode for %s", db_path)
            except sqlite3.Error as e:
                log.warning("db_pool: WAL init failed for %s: %s", db_path, e)
            _pools[db_path] = True

    setattr(_local, attr, con)
    log.debug(
        "db_pool: new connection for thread=%s db=%s",
        threading.current_thread().name,
        db_path,
    )
    return con


def close_all():
    """Close all connections in the current thread (call at shutdown)."""
    for attr in list(vars(_local)):
        if attr.startswith("_con_"):
            con = getattr(_local, attr, None)
            if con:
                try:
                    con.close()
                except sqlite3.Error as e:
                    log.debug("db_pool: error closing connection: %s", e)
            delattr(_local, attr)
    log.info(
        "db_pool: closed all connections for thread=%s", threading.current_thread().name
    )
