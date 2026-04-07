"""Health, version, root, and favicon endpoints.

Extracted from app/main.py to reduce monolith size.
"""

import asyncio
import logging
import os
import sqlite3
import subprocess

from fastapi import APIRouter
from fastapi.responses import Response

from app.config import (
    OPENAI_API_KEY,
    EXA_API_KEY,
    CURATED_DB_PATH,
    ANSWER_MODEL,
    VERIFY_MODEL,
    ESCALATE_MODEL,
    ENVIRONMENT,
    DEMO_MODE,
)
from app.retrievers.web_search import get_provider_name
from app.main_shared import _latency_buffer, _latency_lock

logger = logging.getLogger(__name__)

router = APIRouter()

_is_production = ENVIRONMENT in ("production", "prod", "staging")


@router.get("/favicon.ico", include_in_schema=False)
async def favicon():
    return Response(status_code=204)


@router.get("/", include_in_schema=False)
async def root():
    """Health probe / landing. Redirect to docs in dev; JSON response in prod."""
    if _is_production:
        return {"status": "ok", "service": "Arctic Legal Intelligence System"}
    from fastapi.responses import RedirectResponse

    return RedirectResponse(url="/docs")


@router.get("/version")
async def version():
    """Build metadata for release verification."""
    git_sha = "unknown"
    try:
        git_sha = (
            subprocess.check_output(
                ["git", "rev-parse", "--short", "HEAD"],
                stderr=subprocess.DEVNULL,
                timeout=2,
            )
            .decode()
            .strip()
        )
    except (OSError, subprocess.SubprocessError):
        logger.debug("Could not determine git SHA")
    return {
        "version": "1.0.0",
        "git_sha": git_sha,
        "models": {
            "answer": ANSWER_MODEL,
            "verify": VERIFY_MODEL,
            "escalate": ESCALATE_MODEL,
        },
        "environment": ENVIRONMENT,
        "demo_mode": DEMO_MODE,
    }


@router.get("/health")
async def health():
    """Public liveness probe — returns status only, no sensitive diagnostics.

    Use ``/health/detail`` (authenticated) for model IDs, key state, and corpus counts.
    """
    info: dict = {"status": "healthy"}

    # Degrade status if critical dependencies are missing
    if not (OPENAI_API_KEY and OPENAI_API_KEY.startswith("sk-")):
        info["status"] = "degraded"

    return info


@router.get("/health/detail")
async def health_detail():
    """Authenticated health endpoint with full diagnostics.

    Returns model IDs, key state, corpus counts, and ingestion metadata.
    Protected by the same API key as other endpoints.
    """
    info = {
        "status": "healthy",
        "answer_model": ANSWER_MODEL,
        "verify_model": VERIFY_MODEL,
        "demo_mode": DEMO_MODE,
    }

    if OPENAI_API_KEY and OPENAI_API_KEY.startswith("sk-"):
        info["openai_key"] = "configured"
    else:
        info["openai_key"] = "missing_or_invalid"
        info["status"] = "degraded"

    info["web_search_provider"] = get_provider_name()
    info["exa_key"] = (
        "configured" if EXA_API_KEY and len(EXA_API_KEY) > 10 else "missing_or_invalid"
    )

    def _scalar(con, sql: str, default: int = 0) -> int:
        row = con.execute(sql).fetchone()
        if row is None:
            return default
        try:
            return int(row[0]) if row[0] is not None else default
        except (TypeError, ValueError):
            return default

    def _health_db_stats() -> dict:
        """Sync helper — runs in thread pool via asyncio.to_thread()."""
        from app.db_pool import get_connection

        stats: dict = {}
        con = get_connection(CURATED_DB_PATH)
        stats["curated_chunks"] = _scalar(con, "SELECT COUNT(*) FROM chunks")
        stats["curated_sources"] = _scalar(con, "SELECT COUNT(*) FROM sources")
        try:
            stats["objectives"] = _scalar(con, "SELECT COUNT(*) FROM objectives")
            stats["relationships"] = _scalar(con, "SELECT COUNT(*) FROM relationships")
        except sqlite3.Error:
            logger.exception("Health: objectives/relationships table missing")
            stats["objectives"] = 0
            stats["relationships"] = 0
        try:
            stats["embeddings"] = _scalar(con, "SELECT COUNT(*) FROM chunk_embeddings")
        except sqlite3.Error:
            logger.exception("Health: chunk_embeddings table missing")
            stats["embeddings"] = 0
        try:
            meta = con.execute("SELECT key, value FROM ingestion_meta").fetchall()
            stats["ingestion_meta"] = {
                str(r[0]): r[1]
                for r in meta
                if r is not None and r[0] is not None
            }
        except sqlite3.Error:
            logger.exception("Health: ingestion_meta table missing")
            stats["ingestion_meta"] = {}
        return stats

    try:
        if os.path.exists(CURATED_DB_PATH):
            db_stats = await asyncio.to_thread(_health_db_stats)
            info.update(db_stats)
        else:
            info["curated_chunks"] = 0
            info["curated_sources"] = 0
            info["objectives"] = 0
            info["relationships"] = 0
    except (sqlite3.Error, OSError) as e:
        info["curated_error"] = str(e)

    # ── Latency percentiles ──
    with _latency_lock:
        if _latency_buffer:
            sorted_buf = sorted(_latency_buffer)
            n = len(sorted_buf)
            info["latency"] = {
                "p50_ms": round(sorted_buf[n // 2]),
                "p95_ms": round(sorted_buf[int(n * 0.95)]),
                "sample_size": n,
            }

    # ── Scheduler status ──
    try:
        from app.scheduler import get_scheduler_status

        info["scheduler"] = get_scheduler_status()
    except (ImportError, RuntimeError):
        logger.debug("Scheduler status unavailable")

    return info


@router.get("/health/coverage")
async def coverage_map():
    """Evidence coverage map — per-country and per-domain source statistics.

    Shows where evidence is strong or thin. Thin countries (< 10 sources)
    are flagged explicitly.
    """
    from app.analysis.coverage_map import compute_coverage_map

    try:
        result = await asyncio.to_thread(compute_coverage_map, str(CURATED_DB_PATH))
        return result
    except Exception as e:
        return {"error": str(e)}
