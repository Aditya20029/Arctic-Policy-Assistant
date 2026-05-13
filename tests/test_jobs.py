"""Tests for job orchestration (app/job_manager.py).

Covers acceptance criteria:
  - Dedupe: same request_hash → same job_id
  - Cancel-before-start: PENDING → CANCELLED immediately
  - Cancel-mid-run: RUNNING + cancel → pipeline checks → CANCELLED
  - Crash recovery: RUNNING on startup → FAILED + job_events record
  - Result idempotency: completed job returns persisted result_json only
  - Cleanup: terminal jobs older than TTL are deleted
  - Stage result checkpointing: save/load/truncation
  - Retry: failed jobs can be retried
  - Retryable exception classification
  - Recovery preserves stage checkpoints
"""

import asyncio
import json
import os
import sqlite3
import time
from unittest.mock import AsyncMock

import pytest

# Ensure ops.db points to test tmp dir
os.environ.setdefault("OPS_DB_PATH", "data/ops.db")

from app.job_manager import (
    JobManager,
    build_status_snapshot,
    is_retryable,
    _insert_job,
    _update_job,
    _fetch_job,
    _append_event,
    _save_stage_result,
    _get_stage_results,
    _MAX_STAGE_RESULT_BYTES,
)
from app.job_stages import STAGE_COUNT, STAGE_BY_NAME, initial_stages_json


@pytest.fixture
def ops_db(tmp_path):
    """Create a temporary ops.db for testing."""
    db_path = str(tmp_path / "ops.db")
    con = sqlite3.connect(db_path)
    con.executescript("""
        CREATE TABLE IF NOT EXISTS jobs (
            job_id TEXT PRIMARY KEY,
            status TEXT NOT NULL DEFAULT 'pending',
            request_hash TEXT NOT NULL,
            cancel_requested INTEGER NOT NULL DEFAULT 0,
            current_stage TEXT,
            progress_pct INTEGER NOT NULL DEFAULT 0,
            stages_json TEXT,
            stage_results_json TEXT,
            kwargs_json TEXT,
            result_json TEXT,
            error TEXT,
            created_at REAL NOT NULL,
            started_at REAL,
            completed_at REAL,
            updated_at REAL NOT NULL,
            version INTEGER NOT NULL DEFAULT 1
        );
        CREATE TABLE IF NOT EXISTS job_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            job_id TEXT NOT NULL,
            event TEXT NOT NULL,
            detail TEXT,
            created_at REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS response_cache (
            cache_key TEXT PRIMARY KEY,
            response_json TEXT NOT NULL,
            created_at REAL NOT NULL,
            last_accessed_at REAL NOT NULL,
            size_bytes INTEGER
        );
    """)
    con.commit()
    con.close()

    # Monkey-patch _get_ops_con to use test DB
    import app.job_manager as jm

    original = jm._get_ops_con

    def _test_ops_con():
        from app.db_pool import get_connection

        return get_connection(db_path)

    jm._get_ops_con = _test_ops_con
    yield db_path
    jm._get_ops_con = original


class TestBuildStatusSnapshot:
    def test_snapshot_shape(self):
        snap = build_status_snapshot(
            job_id="test123",
            status="running",
            request_hash="abc",
            current_stage="evaluate",
            progress_pct_val=42,
            stages_json=json.dumps(initial_stages_json()),
            created_at=time.time() - 10,
            started_at=time.time() - 5,
            completed_at=None,
            error=None,
        )
        assert snap["job_id"] == "test123"
        assert snap["status"] == "running"
        assert snap["stage_count"] == STAGE_COUNT
        assert snap["stage_index"] == 2  # evaluate is index 2
        assert snap["progress_pct"] == 42
        assert snap["error"] is None
        assert isinstance(snap["stages"], list)
        assert len(snap["stages"]) == STAGE_COUNT

    def test_snapshot_completed(self):
        now = time.time()
        snap = build_status_snapshot(
            job_id="done1",
            status="completed",
            request_hash="xyz",
            current_stage="finalize",
            progress_pct_val=100,
            stages_json=None,
            created_at=now - 60,
            started_at=now - 55,
            completed_at=now,
            error=None,
        )
        assert snap["status"] == "completed"
        assert snap["progress_pct"] == 100
        assert snap["elapsed_ms"] > 0


class TestJobManagerSubmitAndDedupe:
    @pytest.mark.asyncio
    async def test_submit_creates_new_job(self, ops_db):
        mgr = JobManager()
        pipeline = AsyncMock(return_value={"status": "ok"})
        job_id, deduped = await mgr.submit("hash1", pipeline)
        assert len(job_id) == 16
        assert deduped is False

        # Verify job exists in DB
        row = _fetch_job(job_id)
        assert row is not None
        assert row["status"] == "pending"
        assert row["request_hash"] == "hash1"

    @pytest.mark.asyncio
    async def test_dedupe_returns_same_job(self, ops_db):
        mgr = JobManager()
        pipeline = AsyncMock(return_value={"status": "ok"})

        job_id_1, deduped_1 = await mgr.submit("hash_dup", pipeline)
        assert deduped_1 is False

        # Second submit with same hash
        job_id_2, deduped_2 = await mgr.submit("hash_dup", pipeline)
        assert deduped_2 is True
        assert job_id_2 == job_id_1

    @pytest.mark.asyncio
    async def test_dedupe_completed_within_ttl(self, ops_db):
        # Insert a completed job manually
        _insert_job("completed1", "hash_ttl")
        _update_job(
            "completed1",
            status="completed",
            started_at=time.time() - 30,
            completed_at=time.time() - 5,
            result_json='{"status":"ok"}',
        )

        mgr = JobManager()
        pipeline = AsyncMock()
        job_id, deduped = await mgr.submit("hash_ttl", pipeline)
        assert deduped is True
        assert job_id == "completed1"

    @pytest.mark.asyncio
    async def test_no_dedupe_for_failed_job(self, ops_db):
        _insert_job("failed1", "hash_fail")
        _update_job("failed1", status="failed", error="boom", completed_at=time.time())

        mgr = JobManager()
        pipeline = AsyncMock(return_value={"status": "ok"})
        job_id, deduped = await mgr.submit("hash_fail", pipeline)
        assert deduped is False
        assert job_id != "failed1"

    @pytest.mark.asyncio
    async def test_dedupe_flag_disabled_forces_fresh_run(self, ops_db, monkeypatch):
        """When ``JOB_DEDUPE_ENABLED=false`` a second submission with the
        same ``request_hash`` must create a NEW job, not return the
        existing one. This pins the behaviour earlier commit 89e6378
        wanted ("every scenario run must be fresh") as an explicit
        opt-out rather than a branch in code history.
        """
        import app.job_manager as jm

        monkeypatch.setattr(jm, "JOB_DEDUPE_ENABLED", False)

        mgr = JobManager()
        pipeline = AsyncMock(return_value={"status": "ok"})
        job_id_1, deduped_1 = await mgr.submit("hash_no_dedupe", pipeline)
        job_id_2, deduped_2 = await mgr.submit("hash_no_dedupe", pipeline)

        assert deduped_1 is False
        assert deduped_2 is False, (
            "With dedupe disabled, the second submit must be a fresh run"
        )
        assert job_id_1 != job_id_2

    @pytest.mark.asyncio
    async def test_concurrent_submit_same_hash_atomic(self, ops_db):
        """Two concurrent ``submit`` calls with the same request_hash
        must result in exactly one persisted job. This is the atomicity
        property the previous SELECT+INSERT pattern didn't guarantee.

        We launch both submits with ``asyncio.gather`` so they interleave
        in the event loop; the atomic helper uses ``BEGIN IMMEDIATE`` to
        serialise the check-and-insert on the SQLite write lock.
        """
        mgr = JobManager()

        async def _pipeline(**_kw):
            # Yield control so the second submit can enter before this
            # one would otherwise finish — not strictly required with
            # proper transactions but exercises the scheduler.
            await asyncio.sleep(0)
            return {"status": "ok"}

        # Gather two submits with the same hash.
        results = await asyncio.gather(
            mgr.submit("concurrent_hash", _pipeline),
            mgr.submit("concurrent_hash", _pipeline),
        )

        job_ids = {jid for jid, _ in results}
        deduped_flags = [d for _, d in results]

        # Both callers see the same job_id.
        assert len(job_ids) == 1, f"concurrent submits created distinct jobs: {job_ids}"
        # Exactly one was the "fresh" insert; the other was deduped.
        assert sorted(deduped_flags) == [False, True]

        # Confirm ops.db has exactly one row for this hash.
        import sqlite3

        con = sqlite3.connect(ops_db)
        try:
            rows = con.execute(
                "SELECT COUNT(*) FROM jobs WHERE request_hash = ?",
                ("concurrent_hash",),
            ).fetchone()
        finally:
            con.close()
        assert rows[0] == 1


class TestJobManagerCancel:
    @pytest.mark.asyncio
    async def test_cancel_pending_job(self, ops_db):
        """Cancel a job before _run_job transitions it to 'running'.

        We insert the job directly into the DB as 'pending' (bypassing submit,
        which fires a background task). This isolates the cancel-before-start
        logic without a race.
        """
        mgr = JobManager()
        _insert_job("cancel_pend", "hash_cancel_pend")
        # Job sits at pending — no background task

        snap = await mgr.request_cancel("cancel_pend")
        assert snap is not None
        assert snap["status"] == "cancelled"
        assert snap["error"] == "Cancelled by user"

        # Result should be None
        result = await mgr.get_result("cancel_pend")
        assert result is None

    @pytest.mark.asyncio
    async def test_cancel_running_sets_flag(self, ops_db):
        _insert_job("running1", "hash_cancel_run")
        _update_job("running1", status="running", started_at=time.time())

        mgr = JobManager()
        snap = await mgr.request_cancel("running1")
        assert snap is not None
        # Job is still running but cancel_requested is set
        row = _fetch_job("running1")
        assert row["cancel_requested"] == 1

    @pytest.mark.asyncio
    async def test_cancel_is_idempotent(self, ops_db):
        _insert_job("cancel_idem", "hash_idem")
        _update_job(
            "cancel_idem",
            status="cancelled",
            cancel_requested=1,
            error="Cancelled by user",
            completed_at=time.time(),
        )

        mgr = JobManager()
        snap1 = await mgr.request_cancel("cancel_idem")
        snap2 = await mgr.request_cancel("cancel_idem")
        assert snap1["status"] == "cancelled"
        assert snap2["status"] == "cancelled"


class TestJobManagerRecovery:
    @pytest.mark.asyncio
    async def test_recover_stale_jobs(self, ops_db):
        _insert_job("stale1", "hash_stale1")
        _update_job(
            "stale1",
            status="running",
            started_at=time.time() - 100,
            current_stage="rerank",
        )

        _insert_job("stale2", "hash_stale2")
        _update_job(
            "stale2",
            status="running",
            started_at=time.time() - 200,
            current_stage="compose",
        )

        mgr = JobManager()
        count = await mgr.recover_stale_jobs()
        assert count == 2

        row1 = _fetch_job("stale1")
        assert row1["status"] == "failed"
        assert "rerank" in row1["error"]

        row2 = _fetch_job("stale2")
        assert row2["status"] == "failed"
        assert "compose" in row2["error"]

        # Check job_events
        con = sqlite3.connect(ops_db)
        con.row_factory = sqlite3.Row
        events = con.execute(
            "SELECT * FROM job_events WHERE event = 'recovered_to_failed'"
        ).fetchall()
        assert len(events) == 2
        con.close()

    @pytest.mark.asyncio
    async def test_recover_stale_pending_jobs(self, ops_db):
        _insert_job("stale_pending", "hash_stale_pending")

        mgr = JobManager()
        count = await mgr.recover_stale_jobs()
        assert count == 1

        row = _fetch_job("stale_pending")
        assert row["status"] == "failed"
        assert "pending" in row["error"]

    @pytest.mark.asyncio
    async def test_recover_preserves_checkpoints(self, ops_db):
        """Recovery should preserve stage_results_json for audit/resume."""
        _insert_job("stale_ckpt", "hash_stale_ckpt")
        # Save a stage result before simulating crash
        _save_stage_result(
            "stale_ckpt",
            "retrieve",
            {
                "summary": {"n_chunks": 25, "n_sources": 7},
            },
        )
        _update_job(
            "stale_ckpt",
            status="running",
            started_at=time.time() - 100,
            current_stage="rerank",
        )

        mgr = JobManager()
        await mgr.recover_stale_jobs()

        row = _fetch_job("stale_ckpt")
        assert row["status"] == "failed"

        # Stage results should still be there
        results = _get_stage_results("stale_ckpt")
        assert "retrieve" in results
        assert results["retrieve"]["summary"]["n_chunks"] == 25

    @pytest.mark.asyncio
    async def test_recover_no_stale_jobs(self, ops_db):
        mgr = JobManager()
        count = await mgr.recover_stale_jobs()
        assert count == 0


class TestJobManagerResult:
    @pytest.mark.asyncio
    async def test_get_result_completed(self, ops_db):
        result_data = {"status": "ok", "assessments": [1, 2, 3]}
        _insert_job("result1", "hash_result")
        _update_job(
            "result1",
            status="completed",
            result_json=json.dumps(result_data),
            completed_at=time.time(),
        )

        mgr = JobManager()
        result = await mgr.get_result("result1")
        assert result == result_data

    @pytest.mark.asyncio
    async def test_get_result_not_completed(self, ops_db):
        _insert_job("running_r", "hash_running_r")
        _update_job("running_r", status="running", started_at=time.time())

        mgr = JobManager()
        result = await mgr.get_result("running_r")
        assert result is None

    @pytest.mark.asyncio
    async def test_get_result_nonexistent(self, ops_db):
        mgr = JobManager()
        result = await mgr.get_result("nonexistent")
        assert result is None


class TestJobManagerCleanup:
    @pytest.mark.asyncio
    async def test_cleanup_old_jobs(self, ops_db):
        import app.job_manager as jm

        original_ttl = jm.JOB_CLEANUP_TTL_S

        # Set a very short TTL for testing
        jm.JOB_CLEANUP_TTL_S = 1.0

        # Insert completed job with old timestamp
        _insert_job("old1", "hash_old1")
        _update_job(
            "old1",
            status="completed",
            completed_at=time.time() - 10,
            result_json='{"ok":true}',
        )
        _append_event("old1", "completed")

        # Insert recent job (should NOT be deleted)
        _insert_job("recent1", "hash_recent1")
        _update_job(
            "recent1",
            status="completed",
            completed_at=time.time(),
            result_json='{"ok":true}',
        )

        mgr = JobManager()
        result = await mgr.cleanup_old_jobs()
        assert result["deleted_jobs"] == 1

        # Old job gone
        assert _fetch_job("old1") is None
        # Recent job still exists
        assert _fetch_job("recent1") is not None

        jm.JOB_CLEANUP_TTL_S = original_ttl


class TestJobManagerNotifyThreadSafety:
    """_notify() is invoked from pipeline worker threads (via asyncio.to_thread).
    asyncio.Queue is not thread-safe, so delivery must hop back onto the loop.
    """

    @pytest.mark.asyncio
    async def test_notify_from_worker_thread_delivers_to_subscriber(self, ops_db):
        import threading

        _insert_job("notify_ts", "hash_notify_ts")
        _update_job("notify_ts", status="running", started_at=time.time())

        mgr = JobManager()
        # submit/subscribe are what capture the loop in production. Here we
        # capture it explicitly — the test path doesn't go through submit.
        mgr._capture_loop()
        q = await mgr.subscribe("notify_ts")

        done = threading.Event()

        def worker():
            try:
                mgr._notify("notify_ts", event_type="stage")
            finally:
                done.set()

        threading.Thread(target=worker, daemon=True).start()
        # Wait for the worker's call_soon_threadsafe to land on the loop.
        assert done.wait(timeout=2.0)
        msg = await asyncio.wait_for(q.get(), timeout=2.0)
        assert msg["event"] == "stage"
        assert msg["data"]["job_id"] == "notify_ts"

    @pytest.mark.asyncio
    async def test_notify_on_loop_still_delivers(self, ops_db):
        _insert_job("notify_onloop", "hash_notify_onloop")
        _update_job("notify_onloop", status="running", started_at=time.time())

        mgr = JobManager()
        mgr._capture_loop()
        q = await mgr.subscribe("notify_onloop")

        mgr._notify("notify_onloop", event_type="stage")
        msg = await asyncio.wait_for(q.get(), timeout=1.0)
        assert msg["event"] == "stage"
        assert msg["data"]["job_id"] == "notify_onloop"

    @pytest.mark.asyncio
    async def test_unsubscribe_sync_removes_queue(self, ops_db):
        """SSE generator finally blocks use the sync path because an `await`
        there can be skipped when the response is cancelled on client
        disconnect — leaking the queue in _subscribers.
        """
        mgr = JobManager()
        mgr._capture_loop()
        q1 = await mgr.subscribe("unsub_sync")
        q2 = await mgr.subscribe("unsub_sync")
        assert len(mgr._subscribers["unsub_sync"]) == 2

        mgr.unsubscribe_sync("unsub_sync", q1)
        assert q1 not in mgr._subscribers["unsub_sync"]
        assert q2 in mgr._subscribers["unsub_sync"]

        # Idempotent — removing an already-removed queue shouldn't raise
        mgr.unsubscribe_sync("unsub_sync", q1)
        mgr.unsubscribe_sync("unknown_job", q1)


class TestRetryableExceptionClassification:
    """Test is_retryable() exception-typed policy."""

    def test_timeout_is_retryable(self):
        assert is_retryable(TimeoutError("timed out")) is True
        assert is_retryable(asyncio.TimeoutError()) is True

    def test_connection_error_is_retryable(self):
        assert is_retryable(ConnectionError("refused")) is True
        assert is_retryable(OSError("network unreachable")) is True

    def test_http_429_is_retryable(self):
        class FakeExc(Exception):
            status_code = 429

        assert is_retryable(FakeExc()) is True

    def test_http_500_is_retryable(self):
        class FakeExc(Exception):
            status_code = 500

        assert is_retryable(FakeExc()) is True

    def test_http_502_is_retryable(self):
        class FakeExc(Exception):
            status_code = 502

        assert is_retryable(FakeExc()) is True

    def test_http_400_not_retryable(self):
        class FakeExc(Exception):
            status_code = 400

        assert is_retryable(FakeExc()) is False

    def test_validation_error_not_retryable(self):
        assert is_retryable(ValueError("invalid input")) is False
        assert is_retryable(KeyError("missing key")) is False

    def test_json_decode_error_not_retryable(self):
        import json

        try:
            json.loads("{invalid")
        except json.JSONDecodeError as e:
            assert is_retryable(e) is False

    def test_response_status_code_attribute(self):
        """Test retryability check via exc.response.status_code path."""

        class FakeResponse:
            status_code = 503

        class FakeExc(Exception):
            response = FakeResponse()

        assert is_retryable(FakeExc()) is True


class TestStageResultCheckpointing:
    """Test stage result save/load/truncation."""

    def test_save_and_load_stage_result(self, ops_db):
        _insert_job("ckpt1", "hash_ckpt1")
        result = {
            "summary": {"n_chunks": 25, "n_sources": 7},
            "ids": {"chunk_ids": ["c1", "c2", "c3"]},
        }
        _save_stage_result("ckpt1", "retrieve", result)

        loaded = _get_stage_results("ckpt1")
        assert "retrieve" in loaded
        assert loaded["retrieve"]["schema_version"] == 1
        assert (
            loaded["retrieve"]["stage_version"]
            == STAGE_BY_NAME["retrieve"].stage_version
        )
        assert loaded["retrieve"]["ok"] is True
        assert loaded["retrieve"]["summary"]["n_chunks"] == 25

    def test_multiple_stage_results(self, ops_db):
        _insert_job("ckpt2", "hash_ckpt2")
        _save_stage_result("ckpt2", "retrieve", {"summary": {"n_chunks": 10}})
        _save_stage_result("ckpt2", "rerank", {"summary": {"n_reranked": 8}})

        loaded = _get_stage_results("ckpt2")
        assert "retrieve" in loaded
        assert "rerank" in loaded
        assert loaded["retrieve"]["summary"]["n_chunks"] == 10
        assert loaded["rerank"]["summary"]["n_reranked"] == 8

    def test_stage_result_truncation(self, ops_db):
        """Stage results exceeding 256KB should be truncated to IDs + summary."""
        _insert_job("ckpt_big", "hash_ckpt_big")
        # Create a stage result that exceeds _MAX_STAGE_RESULT_BYTES
        big_data = {
            "summary": {"n_chunks": 1000},
            "ids": {"chunk_ids": [f"chunk_{i}" for i in range(100)]},
            "full_texts": "x" * (_MAX_STAGE_RESULT_BYTES + 1000),
        }
        _save_stage_result("ckpt_big", "retrieve", big_data)

        loaded = _get_stage_results("ckpt_big")
        assert "retrieve" in loaded
        assert loaded["retrieve"]["truncated"] is True
        assert loaded["retrieve"]["summary"]["n_chunks"] == 1000
        # full_texts should have been dropped
        assert "full_texts" not in loaded["retrieve"]

        # Verify truncation event was logged
        con = sqlite3.connect(ops_db)
        con.row_factory = sqlite3.Row
        events = con.execute(
            "SELECT * FROM job_events WHERE event = 'stage_output_truncated'"
        ).fetchall()
        assert len(events) == 1
        detail = json.loads(events[0]["detail"])
        assert detail["stage"] == "retrieve"
        assert detail["original_bytes"] > _MAX_STAGE_RESULT_BYTES
        con.close()

    def test_empty_stage_results(self, ops_db):
        _insert_job("ckpt_empty", "hash_ckpt_empty")
        loaded = _get_stage_results("ckpt_empty")
        assert loaded == {}


class TestJobManagerRetry:
    """Test retry_job functionality."""

    @pytest.mark.asyncio
    async def test_retry_failed_job(self, ops_db):
        _insert_job("retry1", "hash_retry")
        _update_job(
            "retry1", status="failed", error="timeout", completed_at=time.time()
        )

        mgr = JobManager()
        pipeline = AsyncMock(return_value={"status": "ok"})
        result = await mgr.retry_job("retry1", pipeline)
        assert result is not None
        new_job_id, deduped = result
        assert new_job_id != "retry1"
        assert deduped is False

        # New job should exist in DB
        new_row = _fetch_job(new_job_id)
        assert new_row is not None
        assert new_row["request_hash"] == "hash_retry"

        # Retry event should be logged on original job
        con = sqlite3.connect(ops_db)
        con.row_factory = sqlite3.Row
        events = con.execute(
            "SELECT * FROM job_events WHERE job_id = ? AND event = 'retry_requested'",
            ("retry1",),
        ).fetchall()
        assert len(events) == 1
        con.close()

    @pytest.mark.asyncio
    async def test_retry_non_failed_returns_none(self, ops_db):
        _insert_job("retry_ok", "hash_retry_ok")
        _update_job(
            "retry_ok",
            status="completed",
            completed_at=time.time(),
            result_json='{"ok":true}',
        )

        mgr = JobManager()
        pipeline = AsyncMock()
        result = await mgr.retry_job("retry_ok", pipeline)
        assert result is None

    @pytest.mark.asyncio
    async def test_retry_nonexistent_returns_none(self, ops_db):
        mgr = JobManager()
        pipeline = AsyncMock()
        result = await mgr.retry_job("nonexistent", pipeline)
        assert result is None


class TestJobManagerDetail:
    """Test get_job_detail functionality."""

    @pytest.mark.asyncio
    async def test_detail_with_stage_results(self, ops_db):
        _insert_job("detail1", "hash_detail")
        _save_stage_result("detail1", "retrieve", {"summary": {"n_chunks": 15}})
        _update_job(
            "detail1",
            status="failed",
            error="rerank timeout",
            current_stage="rerank",
            completed_at=time.time(),
        )

        mgr = JobManager()
        detail = await mgr.get_job_detail("detail1")
        assert detail is not None
        assert detail["status"] == "failed"
        assert "retrieve" in detail["stage_results"]
        assert "retrieve" in detail["completed_stages"]
        assert detail["resumable"] is True

    @pytest.mark.asyncio
    async def test_detail_not_resumable_when_completed(self, ops_db):
        _insert_job("detail_ok", "hash_detail_ok")
        _update_job(
            "detail_ok",
            status="completed",
            completed_at=time.time(),
            result_json='{"ok":true}',
        )

        mgr = JobManager()
        detail = await mgr.get_job_detail("detail_ok")
        assert detail is not None
        assert detail["resumable"] is False

    @pytest.mark.asyncio
    async def test_detail_nonexistent(self, ops_db):
        mgr = JobManager()
        detail = await mgr.get_job_detail("nonexistent")
        assert detail is None


class TestStageSpecRetryMetadata:
    """Test that stage specs have correct retry configuration."""

    def test_retryable_stages(self):
        retryable = [s for s in STAGE_BY_NAME.values() if s.retryable]
        non_retryable = [s for s in STAGE_BY_NAME.values() if not s.retryable]

        # Network-dependent stages should be retryable
        retryable_names = {s.name for s in retryable}
        assert "retrieve" in retryable_names
        assert "rerank" in retryable_names
        assert "evaluate" in retryable_names
        assert "compose" in retryable_names
        assert "audit" in retryable_names

        # Pure computation stages should not be retryable
        non_retryable_names = {s.name for s in non_retryable}
        assert "analyze" in non_retryable_names
        assert "finalize" in non_retryable_names

    def test_stage_versions(self):
        for spec in STAGE_BY_NAME.values():
            assert spec.stage_version >= 1, (
                f"Stage {spec.name} must have stage_version >= 1"
            )

    def test_retry_limits(self):
        for spec in STAGE_BY_NAME.values():
            if spec.retryable:
                assert spec.max_retries > 0, (
                    f"Retryable stage {spec.name} must have max_retries > 0"
                )
                assert spec.retry_delay_s > 0, (
                    f"Retryable stage {spec.name} must have retry_delay_s > 0"
                )
            else:
                assert spec.max_retries == 0, (
                    f"Non-retryable stage {spec.name} must have max_retries == 0"
                )
