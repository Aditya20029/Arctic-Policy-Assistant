"""Job orchestration for scenario analysis pipeline.

Manages background pipeline jobs with durable state in ops.db.
DB is the source of truth; SSE is a live view; polling is always available.

Key invariants:
  - request_hash == cache_key (from app.cache_keys)
  - build_status_snapshot() is the ONLY function that produces status dicts
  - Stage writes happen at boundaries only (7 per job max)
  - All DB access via get_connection(kind="ops") + asyncio.to_thread()
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from typing import Any, Callable, Coroutine

import httpx

from app.config import (
    JOB_CLEANUP_TTL_S,
    JOB_DEDUPE_ENABLED,
    JOB_REUSE_TTL_S,
    OPS_DB_PATH,
)
from app.db_pool import get_connection
from app.job_stages import STAGE_BY_NAME, STAGE_COUNT, initial_stages_json, progress_pct

log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Retryable exception classification (single source of truth)
# ---------------------------------------------------------------------------

RETRYABLE_EXCEPTIONS: tuple[type[Exception], ...] = (
    TimeoutError,
    asyncio.TimeoutError,
    httpx.TimeoutException,
    httpx.ConnectError,
    httpx.ReadError,
    ConnectionError,
    OSError,
)

_MAX_STAGE_RESULT_BYTES = 256 * 1024  # 256KB cap per stage result


def is_retryable(exc: Exception) -> bool:
    """Check if an exception is retryable (transient network/provider error).

    Returns True for:
      - Timeout and connection errors (RETRYABLE_EXCEPTIONS)
      - HTTP 429 (rate limit) and 5xx (server errors)
    Returns False for:
      - Validation errors, parsing errors, missing inputs (fail-fast)
    """
    if isinstance(exc, RETRYABLE_EXCEPTIONS):
        return True
    status = getattr(exc, "status_code", None) or getattr(exc, "status", None)
    if status is not None:
        return status == 429 or status >= 500
    resp = getattr(exc, "response", None)
    if resp is not None:
        resp_status = getattr(resp, "status_code", None)
        if resp_status is not None:
            return resp_status == 429 or resp_status >= 500
    return False


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------


class PipelineCancelled(Exception):
    """Raised by the pipeline when cancel_requested is detected between stages."""


# ---------------------------------------------------------------------------
# Status snapshot builder (single source of truth)
# ---------------------------------------------------------------------------


def build_status_snapshot(
    job_id: str,
    status: str,
    request_hash: str,
    current_stage: str | None,
    progress_pct_val: int,
    stages_json: str | None,
    created_at: float,
    started_at: float | None,
    completed_at: float | None,
    error: str | None,
    deduped: bool = False,
    cache_hit: bool = False,
) -> dict:
    """Build the canonical status snapshot dict.

    This function is the ONLY place that constructs the snapshot shape.
    Used by /status endpoint, SSE payloads, and internal state queries.
    """
    stages = json.loads(stages_json) if stages_json else initial_stages_json()
    stage_spec = STAGE_BY_NAME.get(current_stage or "")
    now = time.time()

    ref_time = started_at or created_at
    elapsed_ms = (
        round((now - ref_time) * 1000)
        if status == "running"
        else (round(((completed_at or now) - ref_time) * 1000) if started_at else 0)
    )

    return {
        "job_id": job_id,
        "status": status,
        "deduped": deduped,
        "request_hash": request_hash,
        "current_stage": current_stage,
        "progress_pct": progress_pct_val,
        "stage_index": stage_spec.index if stage_spec else None,
        "stage_count": STAGE_COUNT,
        "elapsed_ms": elapsed_ms,
        "cache_hit": cache_hit,
        "error": error,
        "stages": stages,
    }


def _snapshot_from_row(row, *, deduped: bool = False) -> dict:
    """Build snapshot from a sqlite3.Row from the jobs table."""
    return build_status_snapshot(
        job_id=row["job_id"],
        status=row["status"],
        request_hash=row["request_hash"],
        current_stage=row["current_stage"],
        progress_pct_val=row["progress_pct"],
        stages_json=row["stages_json"],
        created_at=row["created_at"],
        started_at=row["started_at"],
        completed_at=row["completed_at"],
        error=row["error"],
        deduped=deduped,
    )


# ---------------------------------------------------------------------------
# DB helpers (ops.db only, sync — call via to_thread from async)
# ---------------------------------------------------------------------------


_jobs_table_ensured = False


def _ensure_jobs_table():
    global _jobs_table_ensured
    if _jobs_table_ensured:
        return
    con = get_connection(OPS_DB_PATH)
    con.execute(
        """CREATE TABLE IF NOT EXISTS jobs (
            job_id TEXT PRIMARY KEY,
            status TEXT NOT NULL DEFAULT 'pending',
            request_hash TEXT,
            cancel_requested INTEGER NOT NULL DEFAULT 0,
            current_stage TEXT,
            progress_pct REAL NOT NULL DEFAULT 0,
            stages_json TEXT,
            stage_results_json TEXT,
            kwargs_json TEXT,
            result_json TEXT,
            error TEXT,
            created_at REAL,
            started_at REAL,
            completed_at REAL,
            updated_at REAL,
            version INTEGER NOT NULL DEFAULT 1
        )"""
    )
    con.execute(
        """CREATE TABLE IF NOT EXISTS job_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            job_id TEXT NOT NULL,
            event TEXT NOT NULL,
            detail TEXT,
            created_at REAL
        )"""
    )
    con.commit()
    _jobs_table_ensured = True


def _get_ops_con():
    _ensure_jobs_table()
    return get_connection(OPS_DB_PATH)


def _fetch_job(job_id: str) -> dict | None:
    """Fetch a single job row by job_id. Returns sqlite3.Row or None."""
    con = _get_ops_con()
    row = con.execute("SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
    return row


def _fetch_job_by_request_hash(request_hash: str) -> dict | None:
    """Fetch the best-match job for dedupe: prefer RUNNING/PENDING, then recent COMPLETED."""
    con = _get_ops_con()
    # Priority 1: active jobs (pending or running)
    row = con.execute(
        "SELECT * FROM jobs WHERE request_hash = ? AND status IN ('pending', 'running') "
        "ORDER BY created_at DESC LIMIT 1",
        (request_hash,),
    ).fetchone()
    if row:
        return row

    # Priority 2: completed within reuse TTL
    cutoff = time.time() - JOB_REUSE_TTL_S
    row = con.execute(
        "SELECT * FROM jobs WHERE request_hash = ? AND status = 'completed' "
        "AND completed_at >= ? ORDER BY completed_at DESC LIMIT 1",
        (request_hash, cutoff),
    ).fetchone()
    return row


def _insert_job(
    job_id: str,
    request_hash: str,
    stages_json: str | None = None,
    kwargs_json: str | None = None,
) -> None:
    """Insert a new job row.

    ``kwargs_json`` stores the pipeline kwargs so that retry can reconstruct
    the original inputs without the caller re-supplying them.
    """
    # Lazy schema migrations — ensures columns exist before first insert
    _ensure_stage_results_column()
    _ensure_kwargs_json_column()

    now = time.time()
    con = _get_ops_con()
    con.execute(
        """INSERT INTO jobs
           (job_id, status, request_hash, cancel_requested,
            current_stage, progress_pct, stages_json, stage_results_json,
            kwargs_json, result_json, error,
            created_at, started_at, completed_at, updated_at, version)
           VALUES (?, 'pending', ?, 0, NULL, 0, ?, NULL, ?, NULL, NULL, ?, NULL, NULL, ?, 1)""",
        (
            job_id,
            request_hash,
            stages_json or json.dumps(initial_stages_json()),
            kwargs_json,
            now,
            now,
        ),
    )
    con.commit()


def _atomic_submit_with_dedupe(
    job_id: str,
    request_hash: str,
    stages_json: str,
    kwargs_json: str | None,
) -> tuple[str, bool]:
    """Atomically return an existing job or insert a new one.

    Two concurrent callers with the same ``request_hash`` must not both
    create jobs. The non-atomic pattern (SELECT → check → INSERT) has a
    TOCTOU window: both callers can see "no existing" and both insert.
    Here we wrap the whole check-and-insert in ``BEGIN IMMEDIATE`` so the
    SQLite writer lock serialises concurrent callers; the second one sees
    the row the first just committed.

    This also covers the multi-worker uvicorn case: separate processes
    share the ops.db file, so the SQLite lock protects across them too
    (an ``asyncio.Lock`` would not).

    Dedupe rules (when ``JOB_DEDUPE_ENABLED`` is true — the default):
      * active (pending/running) row for this hash → return it, deduped=True
      * completed within ``JOB_REUSE_TTL_S`` → return it, deduped=True
      * otherwise → insert ``job_id``, deduped=False

    When ``JOB_DEDUPE_ENABLED`` is false the lookup is skipped and every
    submission becomes a fresh row (matches the semantics earlier commit
    ``89e6378`` wanted). The SQLite writer lock still serialises inserts
    so unique ``job_id`` collisions are impossible.
    """
    # Lazy schema migrations — mirrors _insert_job.
    _ensure_stage_results_column()
    _ensure_kwargs_json_column()

    now = time.time()
    con = _get_ops_con()
    con.execute("BEGIN IMMEDIATE")
    try:
        if JOB_DEDUPE_ENABLED:
            # Priority 1: active job for this hash.
            row = con.execute(
                "SELECT job_id FROM jobs "
                "WHERE request_hash = ? AND status IN ('pending', 'running') "
                "ORDER BY created_at DESC LIMIT 1",
                (request_hash,),
            ).fetchone()
            if row:
                con.commit()
                return row["job_id"], True

            # Priority 2: completed within reuse TTL.
            cutoff = now - JOB_REUSE_TTL_S
            row = con.execute(
                "SELECT job_id FROM jobs "
                "WHERE request_hash = ? AND status = 'completed' "
                "AND completed_at >= ? ORDER BY completed_at DESC LIMIT 1",
                (request_hash, cutoff),
            ).fetchone()
            if row:
                con.commit()
                return row["job_id"], True

        # Dedupe disabled OR no candidate — insert the caller's new job
        # inside the same txn.
        con.execute(
            """INSERT INTO jobs
               (job_id, status, request_hash, cancel_requested,
                current_stage, progress_pct, stages_json, stage_results_json,
                kwargs_json, result_json, error,
                created_at, started_at, completed_at, updated_at, version)
               VALUES (?, 'pending', ?, 0, NULL, 0, ?, NULL, ?, NULL, NULL, ?, NULL, NULL, ?, 1)""",
            (
                job_id,
                request_hash,
                stages_json or json.dumps(initial_stages_json()),
                kwargs_json,
                now,
                now,
            ),
        )
        con.commit()
        return job_id, False
    except Exception:
        try:
            con.rollback()
        except Exception:
            pass
        raise


def _update_job(job_id: str, **fields) -> None:
    """Update specific fields on a job row. Single UPDATE statement."""
    if not fields:
        return
    fields["updated_at"] = time.time()
    set_clause = ", ".join(f"{k} = ?" for k in fields)
    values = list(fields.values()) + [job_id]
    con = _get_ops_con()
    con.execute(f"UPDATE jobs SET {set_clause} WHERE job_id = ?", values)
    con.commit()


def _append_event(job_id: str, event: str, detail: str | None = None) -> None:
    """Write a row to job_events (audit trail)."""
    con = _get_ops_con()
    con.execute(
        "INSERT INTO job_events (job_id, event, detail, created_at) VALUES (?, ?, ?, ?)",
        (job_id, event, detail, time.time()),
    )
    con.commit()


def _is_cancel_requested(job_id: str) -> bool:
    """Check if cancel has been requested for a job."""
    con = _get_ops_con()
    row = con.execute(
        "SELECT cancel_requested FROM jobs WHERE job_id = ?",
        (job_id,),
    ).fetchone()
    return bool(row and row["cancel_requested"])


def _save_stage_result(job_id: str, stage_name: str, result: dict) -> None:
    """Persist a stage result checkpoint to the jobs table.

    Stage result envelope format:
        {"schema_version": 1, "stage_version": <int>, "ok": True,
         "started_at": "...", "ended_at": "...",
         "summary": {...}, "ids": {...}}

    Enforces _MAX_STAGE_RESULT_BYTES per stage. If exceeded, truncates
    stored data to IDs only and logs a warning event.
    """
    spec = STAGE_BY_NAME.get(stage_name)
    if not spec:
        return

    envelope = {
        "schema_version": 1,
        "stage_version": spec.stage_version,
        "ok": True,
        "ended_at": time.time(),
        **result,
    }

    serialized = json.dumps(envelope, default=str)
    original_bytes = len(serialized.encode())
    truncated_event_payload: str | None = None
    if original_bytes > _MAX_STAGE_RESULT_BYTES:
        # Truncate: keep only IDs and summary, drop large payloads
        truncated = {
            "schema_version": 1,
            "stage_version": spec.stage_version,
            "ok": True,
            "ended_at": envelope.get("ended_at"),
            "summary": envelope.get("summary", {}),
            "ids": envelope.get("ids", {}),
            "truncated": True,
        }
        serialized = json.dumps(truncated, default=str)
        # Defer the audit event until the UPDATE has been committed below —
        # otherwise a failed commit leaves an orphan truncation row in
        # job_events with no corresponding stored stage data.
        truncated_event_payload = json.dumps(
            {
                "stage": stage_name,
                "original_bytes": original_bytes,
                "stored_bytes": len(serialized.encode()),
            }
        )
        log.warning(
            "job %s stage %s truncated %d -> %d bytes (over %d cap)",
            job_id,
            stage_name,
            original_bytes,
            len(serialized.encode()),
            _MAX_STAGE_RESULT_BYTES,
        )

    con = _get_ops_con()
    # Load existing stage_results, merge in new result
    row = con.execute(
        "SELECT stage_results_json FROM jobs WHERE job_id = ?", (job_id,)
    ).fetchone()
    existing = (
        json.loads(row["stage_results_json"])
        if row and row["stage_results_json"]
        else {}
    )
    existing[stage_name] = json.loads(serialized)

    con.execute(
        "UPDATE jobs SET stage_results_json = ?, updated_at = ? WHERE job_id = ?",
        (json.dumps(existing, default=str), time.time(), job_id),
    )
    con.commit()

    # Audit-trail the truncation now that the stored data is durable
    if truncated_event_payload is not None:
        _append_event(job_id, "stage_output_truncated", truncated_event_payload)


def _get_stage_results(job_id: str) -> dict:
    """Load persisted stage results for a job. Returns {} if none."""
    con = _get_ops_con()
    row = con.execute(
        "SELECT stage_results_json FROM jobs WHERE job_id = ?", (job_id,)
    ).fetchone()
    if not row or not row["stage_results_json"]:
        return {}
    return json.loads(row["stage_results_json"])


def _ensure_stage_results_column() -> None:
    """Add stage_results_json column if it doesn't exist (schema migration)."""
    con = _get_ops_con()
    try:
        con.execute("SELECT stage_results_json FROM jobs LIMIT 0")
    except Exception:
        con.execute("ALTER TABLE jobs ADD COLUMN stage_results_json TEXT")
        con.commit()
        log.info("Added stage_results_json column to jobs table")


def _ensure_kwargs_json_column() -> None:
    """Add kwargs_json column if it doesn't exist (schema migration).

    Stores the original pipeline kwargs so that retry can reconstruct
    the call without the endpoint re-supplying them.
    """
    con = _get_ops_con()
    try:
        con.execute("SELECT kwargs_json FROM jobs LIMIT 0")
    except Exception:
        con.execute("ALTER TABLE jobs ADD COLUMN kwargs_json TEXT")
        con.commit()
        log.info("Added kwargs_json column to jobs table")


# ---------------------------------------------------------------------------
# JobManager (async-safe interface)
# ---------------------------------------------------------------------------


class JobManager:
    """In-process job manager using asyncio tasks + ops.db persistence.

    Usage:
        mgr = JobManager()
        job_id, deduped = await mgr.submit(request_hash, pipeline_factory, **kwargs)
        snapshot = await mgr.get_status(job_id)
        result = await mgr.get_result(job_id)
    """

    def __init__(self, max_concurrent: int = 2):
        self._tasks: dict[str, asyncio.Task] = {}
        self._subscribers: dict[str, list[asyncio.Queue]] = {}
        self._lock = asyncio.Lock()
        self._max_concurrent = max_concurrent
        # Semaphore enforces actual backpressure — jobs beyond the limit
        # wait in PENDING state until a slot opens.
        self._semaphore = asyncio.Semaphore(max_concurrent)
        # In-memory status cache (300ms debounce)
        self._status_cache: dict[str, tuple[float, dict]] = {}
        self._status_cache_ttl = 0.3  # 300ms
        # Event loop captured from the first async entry point. _notify() is
        # invoked from pipeline worker threads (via asyncio.to_thread), and
        # asyncio.Queue.put_nowait must run on the loop — so off-loop callers
        # bounce delivery back onto the loop via call_soon_threadsafe.
        self._loop: asyncio.AbstractEventLoop | None = None

    def _capture_loop(self) -> None:
        """Record the running loop on first async use (idempotent)."""
        if self._loop is None:
            try:
                self._loop = asyncio.get_running_loop()
            except RuntimeError:
                pass

    # ── Submit ──

    async def submit(
        self,
        request_hash: str,
        pipeline_coro_factory: Callable[..., Coroutine],
        **pipeline_kwargs: Any,
    ) -> tuple[str, bool]:
        """Submit a pipeline job. Returns (job_id, deduped).

        Dedupe rules (deterministic, atomic under concurrent submits):
          - Same hash + PENDING/RUNNING → return existing (deduped=True)
          - Same hash + COMPLETED within TTL → return existing (deduped=True)
          - Otherwise → create new job (deduped=False)

        Atomicity: ``_atomic_submit_with_dedupe`` wraps the check-and-insert
        in ``BEGIN IMMEDIATE`` so two concurrent submits with the same
        ``request_hash`` can't both observe "no existing" and both insert.
        """
        self._capture_loop()

        # Candidate job id + serialized kwargs. The atomic helper decides
        # whether we actually insert or dedupe onto an existing row.
        candidate_job_id = uuid.uuid4().hex[:16]
        stages_json = json.dumps(initial_stages_json())
        kwargs_json = (
            json.dumps(pipeline_kwargs, default=str) if pipeline_kwargs else None
        )

        job_id, deduped = await asyncio.to_thread(
            _atomic_submit_with_dedupe,
            candidate_job_id,
            request_hash,
            stages_json,
            kwargs_json,
        )
        if deduped:
            return job_id, True

        await asyncio.to_thread(_append_event, job_id, "created")

        # Launch background task
        async with self._lock:
            self._subscribers[job_id] = []

        task = asyncio.create_task(
            self._run_job(job_id, pipeline_coro_factory, pipeline_kwargs),
            name=f"job-{job_id}",
        )
        self._tasks[job_id] = task
        return job_id, False

    # ── Run pipeline ──

    async def _run_job(
        self,
        job_id: str,
        pipeline_coro_factory: Callable[..., Coroutine],
        kwargs: dict,
    ) -> None:
        """Execute the pipeline and update job state at each stage boundary.

        Acquires the concurrency semaphore before running — if all slots are
        occupied, the job waits in PENDING state until a slot opens.  This
        prevents API rate-limit cascades and SQLite lock contention under
        parallel load.
        """
        # Wait for a concurrency slot (backpressure)
        await self._semaphore.acquire()
        try:
            await self._run_job_inner(job_id, pipeline_coro_factory, kwargs)
        finally:
            self._semaphore.release()

    async def _run_job_inner(
        self,
        job_id: str,
        pipeline_coro_factory: Callable[..., Coroutine],
        kwargs: dict,
    ) -> None:
        """Inner pipeline execution (called after semaphore is acquired)."""
        now = time.time()
        await asyncio.to_thread(
            _update_job,
            job_id,
            status="running",
            started_at=now,
        )
        await asyncio.to_thread(_append_event, job_id, "started")
        self._notify(job_id)

        try:
            # progress_callback and cancel_check are injected into the pipeline
            def progress_cb(stage_name: str, detail: str | None = None):
                self._on_stage_update(job_id, stage_name, detail)

            def cancel_ck() -> bool:
                return _is_cancel_requested(job_id)

            result = await pipeline_coro_factory(
                progress_callback=progress_cb,
                cancel_check=cancel_ck,
                **kwargs,
            )

            # Persist result
            result_json = json.dumps(result, default=str)
            await asyncio.to_thread(
                _update_job,
                job_id,
                status="completed",
                progress_pct=100,
                result_json=result_json,
                completed_at=time.time(),
            )
            await asyncio.to_thread(_append_event, job_id, "completed")
            self._notify(job_id, event_type="complete")

        except PipelineCancelled:
            await asyncio.to_thread(
                _update_job,
                job_id,
                status="cancelled",
                error="Cancelled by user",
                completed_at=time.time(),
            )
            await asyncio.to_thread(_append_event, job_id, "cancelled")
            self._notify(job_id, event_type="error")

        except Exception as exc:
            log.exception("Job %s failed: %s", job_id, exc)
            await asyncio.to_thread(
                _update_job,
                job_id,
                status="failed",
                error=str(exc)[:2000],
                completed_at=time.time(),
            )
            await asyncio.to_thread(_append_event, job_id, "failed", str(exc)[:500])
            self._notify(job_id, event_type="error")

        finally:
            # Clean up task reference
            self._tasks.pop(job_id, None)
            # Close subscriber queues
            async with self._lock:
                for q in self._subscribers.pop(job_id, []):
                    await q.put(None)  # sentinel to close SSE

    # ── Stage updates ──

    def _on_stage_update(
        self,
        job_id: str,
        stage_name: str,
        detail: str | None,
        stage_result: dict | None = None,
    ) -> None:
        """Called synchronously by the pipeline at stage boundaries.

        Persists stage transition to DB (single UPDATE) and notifies SSE subscribers.
        This runs on a worker thread (via to_thread in the pipeline),
        so we use sync DB access directly.

        If stage_result is provided, it is saved as a checkpoint for the
        *previous* completed stage (the stage that just finished before
        the current stage_name starts).
        """
        spec = STAGE_BY_NAME.get(stage_name)
        if not spec:
            return

        pct = progress_pct(stage_name)

        # Load current stages, update the relevant stage entry
        row = _fetch_job(job_id)
        if not row:
            return
        stages = (
            json.loads(row["stages_json"])
            if row["stages_json"]
            else initial_stages_json()
        )

        job_started = row["started_at"] or row["created_at"]
        now = time.time()
        now_ms = round((now - job_started) * 1000)

        # Determine the immediately preceding stage index (handles non-consecutive indices)
        prev_stage_index = max(
            (s2.index for s2 in STAGE_BY_NAME.values() if s2.index < spec.index),
            default=None,
        )

        # Mark previous stages as completed + save checkpoint for just-completed stage
        for s in stages:
            s_spec = STAGE_BY_NAME.get(s["name"])
            if s_spec and s_spec.index < spec.index:
                if s["start_ms"] is not None and s["end_ms"] is None:
                    s["end_ms"] = now_ms
                    # Save stage result for the stage that just completed
                    if (
                        stage_result
                        and prev_stage_index is not None
                        and s_spec.index == prev_stage_index
                    ):
                        try:
                            _save_stage_result(job_id, s["name"], stage_result)
                        except Exception as e:
                            log.warning(
                                "Failed to save stage result for %s/%s: %s",
                                job_id,
                                s["name"],
                                e,
                            )

        # Mark current stage as started
        stages[spec.index]["start_ms"] = now_ms
        stages[spec.index]["detail"] = detail

        _update_job(
            job_id,
            current_stage=stage_name,
            progress_pct=pct,
            stages_json=json.dumps(stages),
        )
        _append_event(
            job_id, "stage", f"{stage_name}: {detail}" if detail else stage_name
        )

        # Invalidate status cache
        self._status_cache.pop(job_id, None)

        # Notify SSE (fire-and-forget from sync context)
        self._notify(job_id)

    def _notify(self, job_id: str, event_type: str = "stage") -> None:
        """Push snapshot to all SSE subscriber queues (non-blocking).

        Safe to call from either the event loop or a worker thread. The DB
        fetch is sync and thread-safe; the queue delivery is bounced onto the
        captured event loop when called off-loop, because asyncio.Queue is not
        thread-safe (put_nowait wakes waiters via Future.set_result, which must
        run on the loop).
        """
        if not self._subscribers.get(job_id):
            return

        row = _fetch_job(job_id)
        if not row:
            return
        snapshot = _snapshot_from_row(row)
        msg = {"event": event_type, "data": snapshot}

        try:
            asyncio.get_running_loop()
            on_loop = True
        except RuntimeError:
            on_loop = False

        if on_loop:
            self._deliver(job_id, msg)
        elif self._loop is not None:
            # Bounce delivery onto the captured loop — call_soon_threadsafe is
            # the only supported way to interact with asyncio primitives from
            # another thread.
            self._loop.call_soon_threadsafe(self._deliver, job_id, msg)
        else:
            # No loop captured yet (shouldn't happen after submit/subscribe).
            log.warning("JobManager._notify: no event loop captured; dropping %s/%s", job_id, event_type)

    def _deliver(self, job_id: str, msg: dict) -> None:
        """Fan the message out to current subscribers. Must run on the loop."""
        for q in self._subscribers.get(job_id, []):
            self._safe_put_nowait(q, msg)

    @staticmethod
    def _safe_put_nowait(q: asyncio.Queue, msg: dict) -> None:
        """Put with drop-oldest eviction on overflow. Loop-thread only."""
        try:
            q.put_nowait(msg)
        except asyncio.QueueFull:
            try:
                q.get_nowait()
            except asyncio.QueueEmpty:
                pass
            try:
                q.put_nowait(msg)
            except asyncio.QueueFull:
                pass

    # ── Status queries ──

    async def get_status(self, job_id: str) -> dict | None:
        """Get job status snapshot. Uses 300ms in-memory cache to reduce DB reads."""
        now = time.time()
        cached = self._status_cache.get(job_id)
        if cached:
            ts, snapshot = cached
            if now - ts < self._status_cache_ttl:
                return snapshot

        row = await asyncio.to_thread(_fetch_job, job_id)
        if not row:
            return None

        snapshot = _snapshot_from_row(row)
        # Only cache active jobs (terminal states are immutable)
        if row["status"] in ("pending", "running"):
            self._status_cache[job_id] = (now, snapshot)
        return snapshot

    async def get_result(self, job_id: str) -> dict | None:
        """Get completed job result. Returns None if not completed."""
        row = await asyncio.to_thread(_fetch_job, job_id)
        if not row or row["status"] != "completed" or not row["result_json"]:
            return None
        return json.loads(row["result_json"])

    async def get_job_detail(self, job_id: str) -> dict | None:
        """Get detailed job info including stage results and last error.

        Supplements SSE with a polling-friendly endpoint for debugging.
        """
        row = await asyncio.to_thread(_fetch_job, job_id)
        if not row:
            return None
        snapshot = _snapshot_from_row(row)
        stage_results = await asyncio.to_thread(_get_stage_results, job_id)

        # Count completed stages from stage_results
        completed_stages = [
            name for name, res in stage_results.items() if res.get("ok")
        ]

        snapshot["stage_results"] = stage_results
        snapshot["completed_stages"] = completed_stages
        snapshot["resumable"] = row["status"] == "failed" and len(completed_stages) > 0
        return snapshot

    # ── Retry / Resume ──

    async def retry_job(
        self,
        job_id: str,
        pipeline_coro_factory: Callable[..., Coroutine],
        **pipeline_kwargs: Any,
    ) -> tuple[str, bool] | None:
        """Retry a FAILED job by re-submitting with the same request_hash.

        Creates a new job (fresh job_id) for the same request_hash.  Pipeline
        kwargs are loaded from the failed job's stored ``kwargs_json`` so the
        retry endpoint doesn't need to re-supply them.  Any explicit
        ``pipeline_kwargs`` override the stored values (useful for one-off
        parameter tweaks on retry).

        Returns (new_job_id, False) or None if the original job isn't retriable.
        """
        row = await asyncio.to_thread(_fetch_job, job_id)
        if not row or row["status"] != "failed":
            return None

        request_hash = row["request_hash"]

        # Reconstruct original kwargs from the failed job
        stored_kwargs: dict = {}
        raw = row["kwargs_json"] if "kwargs_json" in row.keys() else None
        if raw:
            try:
                stored_kwargs = json.loads(raw)
            except (json.JSONDecodeError, TypeError):
                log.warning("retry_job: could not parse kwargs_json for %s", job_id)
        # Explicit kwargs override stored values
        merged_kwargs = {**stored_kwargs, **pipeline_kwargs}

        # Load checkpoint from the failed run for resume support.
        # The pipeline's run_id is in stored_kwargs; use it to find the checkpoint.
        _old_run_id = stored_kwargs.get("run_id")
        if _old_run_id:
            try:
                from app.checkpoint import load_checkpoint

                ckpt = load_checkpoint(_old_run_id)
                if ckpt and ckpt.get("stage_data"):
                    merged_kwargs["resume_checkpoint"] = ckpt
                    log.info(
                        "retry_job: loaded checkpoint stage=%s for run=%s",
                        ckpt.get("stage"),
                        _old_run_id,
                    )
            except Exception as e:
                log.warning("retry_job: checkpoint load failed: %s", e)

        await asyncio.to_thread(
            _append_event,
            job_id,
            "retry_requested",
            f"Creating retry job for request_hash={request_hash}",
        )

        # Create a new job with same request_hash and kwargs
        new_job_id = uuid.uuid4().hex[:16]
        stages_json = json.dumps(initial_stages_json())
        kwargs_json = json.dumps(merged_kwargs, default=str) if merged_kwargs else None
        await asyncio.to_thread(
            _insert_job, new_job_id, request_hash, stages_json, kwargs_json
        )
        await asyncio.to_thread(
            _append_event, new_job_id, "created", f"Retry of {job_id}"
        )

        # Launch background task
        async with self._lock:
            self._subscribers[new_job_id] = []

        task = asyncio.create_task(
            self._run_job(new_job_id, pipeline_coro_factory, merged_kwargs),
            name=f"job-{new_job_id}-retry",
        )
        self._tasks[new_job_id] = task
        return new_job_id, False

    # ── Cancel ──

    async def request_cancel(self, job_id: str) -> dict | None:
        """Request cancellation of a job. Idempotent.

        - PENDING → CANCELLED immediately (no pipeline start)
        - RUNNING → sets cancel_requested=1 (pipeline checks between stages)
        - Terminal states → no-op, returns current snapshot
        """
        row = await asyncio.to_thread(_fetch_job, job_id)
        if not row:
            return None

        status = row["status"]

        if status == "pending":
            # Cancel immediately — job hasn't started
            await asyncio.to_thread(
                _update_job,
                job_id,
                status="cancelled",
                cancel_requested=1,
                error="Cancelled by user",
                completed_at=time.time(),
            )
            await asyncio.to_thread(_append_event, job_id, "cancel_requested")
            await asyncio.to_thread(_append_event, job_id, "cancelled")
            # Cancel the asyncio task if it exists
            task = self._tasks.pop(job_id, None)
            if task and not task.done():
                task.cancel()

        elif status == "running":
            # Signal cancellation — pipeline will check between stages
            await asyncio.to_thread(
                _update_job,
                job_id,
                cancel_requested=1,
            )
            await asyncio.to_thread(_append_event, job_id, "cancel_requested")

        # For terminal states (completed/failed/cancelled), do nothing

        # Return current snapshot
        row = await asyncio.to_thread(_fetch_job, job_id)
        return _snapshot_from_row(row) if row else None

    # ── SSE subscription ──

    async def subscribe(self, job_id: str) -> asyncio.Queue:
        """Subscribe to SSE events for a job. Returns a queue that receives messages.

        Messages are dicts: {"event": "stage"|"complete"|"error", "data": snapshot}
        Queue receives None as sentinel when job completes.
        """
        self._capture_loop()
        q: asyncio.Queue = asyncio.Queue(maxsize=50)
        async with self._lock:
            if job_id not in self._subscribers:
                self._subscribers[job_id] = []
            self._subscribers[job_id].append(q)
        return q

    async def unsubscribe(self, job_id: str, queue: asyncio.Queue) -> None:
        """Remove a subscriber queue."""
        async with self._lock:
            subs = self._subscribers.get(job_id, [])
            if queue in subs:
                subs.remove(queue)

    def unsubscribe_sync(self, job_id: str, queue: asyncio.Queue) -> None:
        """Cancellation-proof unsubscribe for use in generator finally blocks.

        When an SSE client disconnects, Starlette cancels the response
        generator. Any ``await`` inside the generator's ``finally`` can
        re-raise ``CancelledError`` and skip subsequent cleanup, leaving
        stale queues in ``_subscribers`` — an unbounded leak per reconnect.
        This sync path is safe: list.remove is a single atomic bytecode op
        under the GIL, and all subscriber-list mutations happen on the loop
        thread, so a lock isn't required for correctness.
        """
        subs = self._subscribers.get(job_id)
        if subs is None:
            return
        try:
            subs.remove(queue)
        except ValueError:
            pass

    # ── Recovery ──

    async def recover_stale_jobs(self) -> int:
        """Mark all startup-orphaned active jobs as FAILED (crash recovery).

        Preserves stage_results_json (checkpoint data) so that failed jobs
        can be inspected or retried with context about which stages completed.

        Returns the number of recovered jobs.
        """
        # Ensure schema migrations have run
        await asyncio.to_thread(_ensure_stage_results_column)
        await asyncio.to_thread(_ensure_kwargs_json_column)

        def _do_recover():
            con = _get_ops_con()
            now = time.time()
            running = con.execute(
                "SELECT job_id, status, current_stage, stage_results_json "
                "FROM jobs WHERE status IN ('pending', 'running')"
            ).fetchall()

            if not running:
                return 0

            for r in running:
                jid = r["job_id"]
                status = r["status"]
                stage = r["current_stage"] or ("pending" if status == "pending" else "unknown")
                checkpoint_count = 0
                if r["stage_results_json"]:
                    try:
                        checkpoint_count = len(json.loads(r["stage_results_json"]))
                    except (json.JSONDecodeError, TypeError):
                        pass

                # Preserve stage_results_json — do NOT clear it
                con.execute(
                    "UPDATE jobs SET status='failed', error=?, completed_at=?, updated_at=? "
                    "WHERE job_id=?",
                    (
                        f"Server restarted while job was {status} at stage '{stage}'",
                        now,
                        now,
                        jid,
                    ),
                )
                con.execute(
                    "INSERT INTO job_events (job_id, event, detail, created_at) VALUES (?, ?, ?, ?)",
                    (
                        jid,
                        "recovered_to_failed",
                        f"Crashed at stage '{stage}', {checkpoint_count} stage checkpoints preserved",
                        now,
                    ),
                )
            con.commit()
            return len(running)

        count = await asyncio.to_thread(_do_recover)
        if count:
            log.warning("Recovered %d stale jobs to FAILED status", count)
        return count

    # ── Cleanup ──

    async def cleanup_old_jobs(self) -> dict:
        """Delete terminal jobs older than JOB_CLEANUP_TTL_S.

        Deletes: jobs + job_events + response_cache entries.
        Returns summary dict.
        """

        def _do_cleanup():
            con = _get_ops_con()
            cutoff = time.time() - JOB_CLEANUP_TTL_S
            # Find deletable jobs
            rows = con.execute(
                "SELECT job_id, request_hash FROM jobs "
                "WHERE status IN ('completed', 'failed', 'cancelled') "
                "AND completed_at < ?",
                (cutoff,),
            ).fetchall()

            if not rows:
                return {"deleted_jobs": 0, "deleted_events": 0, "deleted_cache": 0}

            job_ids = [r["job_id"] for r in rows]
            cache_keys = [r["request_hash"] for r in rows]

            placeholders_j = ",".join("?" for _ in job_ids)
            placeholders_c = ",".join("?" for _ in cache_keys)

            # Delete in order: events → cache → jobs
            cur = con.execute(
                f"DELETE FROM job_events WHERE job_id IN ({placeholders_j})",
                job_ids,
            )
            deleted_events = cur.rowcount

            cur = con.execute(
                f"DELETE FROM response_cache WHERE cache_key IN ({placeholders_c})",
                cache_keys,
            )
            deleted_cache = cur.rowcount

            cur = con.execute(
                f"DELETE FROM jobs WHERE job_id IN ({placeholders_j})",
                job_ids,
            )
            deleted_jobs = cur.rowcount

            con.commit()
            return {
                "deleted_jobs": deleted_jobs,
                "deleted_events": deleted_events,
                "deleted_cache": deleted_cache,
            }

        result = await asyncio.to_thread(_do_cleanup)
        if result["deleted_jobs"]:
            log.info("Cleaned up old jobs: %s", result)
        return result
