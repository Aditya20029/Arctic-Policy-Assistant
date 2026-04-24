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

from fastapi.responses import JSONResponse

from app.config import (
    OPENAI_API_KEY,
    EXA_API_KEY,
    CURATED_DB_PATH,
    OPS_DB_PATH,
    ANSWER_MODEL,
    VERIFY_MODEL,
    ESCALATE_MODEL,
    ENVIRONMENT,
    DEMO_MODE,
    WEB_RETRIEVAL_ENABLED,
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


@router.get("/health/ready")
async def readiness():
    """Production readiness probe — checks real dependencies, not just liveness.

    Use this for Kubernetes/ECS readiness gates and deploy-time smoke tests.
    ``/health`` remains the cheap liveness probe.

    Components checked:
      * ``curated_db``   — file exists and a trivial query succeeds
      * ``vector_index`` — embeddings table has rows (FAISS loads lazily from it)
      * ``ops_db``       — jobs/checkpoint DB is writable
      * ``openai_api``   — API key configured (key format check, not a live ping —
                           live pings would make this probe cost money / hit quota)
      * ``web_provider`` — EXA key configured if ``WEB_RETRIEVAL_ENABLED=true``;
                           marked ``disabled`` when the feature flag is off

    Response status:
      * ``ok``       — every required component healthy
      * ``degraded`` — optional feature unavailable but core pipeline still works
                       (e.g. empty embeddings table means BM25-only retrieval)
      * ``error``    — at least one required component is missing → 503

    Returns HTTP 200 for ``ok`` / ``degraded`` and HTTP 503 for ``error`` so
    orchestrators can treat readiness as a boolean gate.
    """
    components: dict[str, dict] = {}

    def _probe_curated_db() -> dict:
        if not os.path.exists(CURATED_DB_PATH):
            return {
                "status": "error",
                "reason": "missing_file",
                "path": str(CURATED_DB_PATH),
            }
        try:
            con = sqlite3.connect(
                f"file:{CURATED_DB_PATH}?mode=ro", uri=True, timeout=2.0
            )
            try:
                row = con.execute("SELECT COUNT(*) FROM sources").fetchone()
            finally:
                con.close()
            n = int(row[0]) if row and row[0] is not None else 0
            if n == 0:
                return {"status": "degraded", "reason": "empty_sources", "sources": 0}
            return {"status": "ok", "sources": n}
        except sqlite3.Error as exc:
            return {"status": "error", "reason": str(exc)[:140]}

    def _probe_vector_index() -> dict:
        # FAISS loads lazily from chunk_embeddings; readiness = table populated.
        # We don't force a full index build here — that would block startup.
        if not os.path.exists(CURATED_DB_PATH):
            return {"status": "error", "reason": "curated_db_missing"}
        try:
            con = sqlite3.connect(
                f"file:{CURATED_DB_PATH}?mode=ro", uri=True, timeout=2.0
            )
            try:
                row = con.execute(
                    "SELECT COUNT(*) FROM chunk_embeddings"
                ).fetchone()
            finally:
                con.close()
            n = int(row[0]) if row and row[0] is not None else 0
            if n == 0:
                # BM25 still works — degrade, don't fail.
                return {
                    "status": "degraded",
                    "reason": "empty_embeddings",
                    "rows": 0,
                }
            return {"status": "ok", "rows": n}
        except sqlite3.OperationalError as exc:
            # Table doesn't exist yet — pre-ingestion deployments.
            return {"status": "degraded", "reason": str(exc)[:140]}
        except sqlite3.Error as exc:
            return {"status": "error", "reason": str(exc)[:140]}

    def _probe_ops_db() -> dict:
        try:
            # Open R/W and do a no-op write on a throwaway table to verify
            # we can actually persist. Use IF NOT EXISTS + DROP so this is
            # idempotent and leaves no residue on success.
            con = sqlite3.connect(OPS_DB_PATH, timeout=2.0)
            try:
                con.execute(
                    "CREATE TABLE IF NOT EXISTS _readiness_probe (x INTEGER)"
                )
                con.execute("DROP TABLE _readiness_probe")
                con.commit()
            finally:
                con.close()
            return {"status": "ok", "path": str(OPS_DB_PATH)}
        except sqlite3.Error as exc:
            return {
                "status": "error",
                "reason": str(exc)[:140],
                "path": str(OPS_DB_PATH),
            }

    def _probe_openai_api() -> dict:
        # Key-format check only. We don't ping the API here because a
        # readiness probe runs on a hot path (K8s polls every ~5s) and a
        # live call would burn quota + latency. A mis-keyed server surfaces
        # via the first real request's 401.
        if not OPENAI_API_KEY:
            return {"status": "error", "reason": "missing"}
        if not OPENAI_API_KEY.startswith("sk-"):
            return {"status": "error", "reason": "malformed"}
        return {"status": "ok"}

    def _probe_web_provider() -> dict:
        if not WEB_RETRIEVAL_ENABLED:
            return {"status": "disabled"}
        if not EXA_API_KEY or len(EXA_API_KEY) < 10:
            # Web is ON per flag but no key — degrade; BM25 still serves.
            return {
                "status": "degraded",
                "reason": "missing_key",
                "provider": get_provider_name(),
            }
        return {"status": "ok", "provider": get_provider_name()}

    def _probe_artifact_manifest() -> dict:
        # Checks the curated DB against its pinned manifest. A missing
        # manifest is ``degraded`` (forgot to run build_artifact_manifest)
        # but not ``error``; a real mismatch (dim drift) must be fatal
        # because it means retrieval would silently return garbage.
        try:
            from app.config.retrieval import EMBED_DIM
            from app.ingestion.manifest import verify_manifest
        except ImportError as exc:
            return {"status": "degraded", "reason": f"import failed: {exc}"}
        try:
            # ``fast=True`` — the curated_db + vector_index probes above
            # already hit ``SELECT COUNT(*)`` on the 150k-row tables;
            # re-running them inside verify_manifest doubled per-probe
            # disk work. The embedding-dim fatal check still runs.
            result = verify_manifest(
                str(CURATED_DB_PATH),
                expected_embedding_dim=EMBED_DIM,
                fast=True,
            )
        except Exception as exc:  # defensive — probe must never crash
            return {"status": "degraded", "reason": str(exc)[:140]}
        return {
            "status": result.status,
            "checks": {
                k: {"status": v.get("status"), "reason": v.get("reason")}
                for k, v in result.checks.items()
            },
        }

    # Run DB + manifest probes off the event loop — they hit disk.
    (
        components["curated_db"],
        components["vector_index"],
        components["ops_db"],
        components["artifact_manifest"],
    ) = await asyncio.gather(
        asyncio.to_thread(_probe_curated_db),
        asyncio.to_thread(_probe_vector_index),
        asyncio.to_thread(_probe_ops_db),
        asyncio.to_thread(_probe_artifact_manifest),
    )
    components["openai_api"] = _probe_openai_api()
    components["web_provider"] = _probe_web_provider()

    statuses = {c["status"] for c in components.values()}
    if "error" in statuses:
        overall = "error"
        http_status = 503
    elif "degraded" in statuses:
        overall = "degraded"
        http_status = 200
    else:
        overall = "ok"
        http_status = 200

    return JSONResponse(
        status_code=http_status,
        content={"status": overall, "components": components},
    )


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
