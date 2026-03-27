import asyncio
import hashlib
import hmac
import json
import os
import logging
import threading
import time
from collections import OrderedDict
from contextlib import asynccontextmanager

import uuid

from langfuse import observe
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field
from prometheus_client import make_asgi_app as _make_metrics_app

from app.metrics import (
    HTTP_REQUESTS_TOTAL,
    HTTP_REQUEST_DURATION,
    REQUESTS_IN_FLIGHT,
    init_build_info,
    status_class,
    route_label,
)

from app.config import (
    OPENAI_API_KEY,
    EXA_API_KEY,
    CURATED_DB_PATH,
    OPS_DB_PATH,
    ANSWER_MODEL,
    VERIFY_MODEL,
    ESCALATE_MODEL,
    PARSER_MODEL,
    ANSWER_REASONING_EFFORT,
    CURATED_TIMEOUT_S,
    CHAT_WEB_TIMEOUT_S,
    ANSWER_TIMEOUT_S,
    VERIFY_TIMEOUT_S,
    SCENARIO_TIMEOUT_S,
    load_allowlist_domains,
    API_KEY,
    RATE_LIMIT_PER_MINUTE,
    ENVIRONMENT,
    VALID_COUNTRIES,
    normalize_country,
    normalize_question,
    COUNTRY_NORMALIZATION,
    LOG_LEVEL,
    CURATED_MAX_CHUNKS,
    LANGFUSE_SECRET_KEY,
    LANGFUSE_BASE_URL,
    LANGFUSE_ENABLED,
    DEMO_MODE,
)
from app.evidence import (
    EvidencePack,
    merge_packs,
    detect_tier_overlap,
    prepare_conflict_sniff_input,
    CONFLICT_SNIFF_SCHEMA,
    CONFLICT_SNIFF_PROMPT,
)
from app.retrievers.curated_sqlite import curated_retrieve
from app.retrievers.query_pipeline import build_retrieval_plan
from app.retrievers.web_search import web_evidence, get_web_api_key, get_provider_name
from app.retrievers.web_rrf import fuse_web_rrf, BranchResult
from app.retrievers.reranker import rerank_chunks
from app.llm.openai_answer import generate_answer
from app.llm.openai_verify import verify_answer
from app.llm.chat_provenance import run_chat_provenance
from app.llm.scenario_parser import parse_scenario
from app.guardrails.validators import (
    validate_pack_nonempty,
    validate_citations,
    strip_urls,
)
from app.llm.cost_tracker import reset_tracker
from app.audit import log_run, build_metrics_json
from app.text_utils import sanitize_text, safe_truncate
from app.checkpoint import cleanup_old_checkpoints
import app.response_cache as response_cache

logging.basicConfig(
    level=getattr(logging, LOG_LEVEL, logging.INFO),
    format="%(asctime)s %(levelname)s %(message)s",
)
logger = logging.getLogger(__name__)

# ── Chat response cache (lightweight, in-memory, TTL-based) ──
_chat_response_cache: OrderedDict[str, tuple[float, str]] = OrderedDict()
_CHAT_CACHE_TTL_S = 900.0  # 15 minutes
_CHAT_CACHE_MAX = 128

# ── Job manager singleton — used by scenario endpoints for backpressure/dedupe ──
from app.job_manager import JobManager

_job_manager = JobManager()


async def _wait_for_job_result(job_id: str, poll_interval: float = 0.5) -> dict:
    """Poll until a job completes or fails, then return its result.

    Raises RuntimeError if the job fails (so the caller can translate to HTTP 500).
    """
    while True:
        snapshot = await _job_manager.get_status(job_id)
        if snapshot is None:
            raise RuntimeError(f"Job {job_id} not found")
        status = snapshot.get("status")
        if status == "completed":
            result = await _job_manager.get_result(job_id)
            if result is not None:
                return result
            raise RuntimeError(f"Job {job_id} completed but result is None")
        if status in ("failed", "cancelled"):
            error = snapshot.get("error", "Unknown error")
            raise RuntimeError(f"Job {job_id} {status}: {error}")
        await asyncio.sleep(poll_interval)


# ── Shared state (extracted to main_shared to avoid circular imports) ──
from app.main_shared import (
    _latency_buffer,
    _latency_lock,
    _record_latency,
    _request_id_var,
    _rate_counters,
    _rate_lock,
)

# ── Router modules ──
from app.routers import feedback, history, annotations, webhooks, admin


# ── Lifespan (must be defined before FastAPI() constructor) ──
@asynccontextmanager
async def lifespan(app):
    """Startup and shutdown lifecycle for the FastAPI app."""
    # ── Validate OPENAI_API_KEY at server startup (not at import time) ──
    if not OPENAI_API_KEY:
        raise RuntimeError(
            "OPENAI_API_KEY is required for the web server. "
            "Set OPENAI_API_KEY env var before starting."
        )

    # ── Langfuse LLM observability ──
    _langfuse = None
    try:
        if LANGFUSE_ENABLED and LANGFUSE_SECRET_KEY:
            from langfuse import Langfuse

            _langfuse = Langfuse()
            logger.info(
                "Langfuse observability initialized (host=%s)", LANGFUSE_BASE_URL
            )
        else:
            logger.info("Langfuse disabled (no keys configured)")
    except Exception as e:
        logger.warning("Langfuse init failed (non-fatal): %s", e)

    # ── Initialize DB kind registry (curated vs ops boundary) ──
    from app.db_pool import init_db_kinds

    init_db_kinds(curated_path=CURATED_DB_PATH, ops_path=OPS_DB_PATH)
    # Ensure ops.db has full schema (jobs, job_events, response_cache).
    # On cold start the file may not exist; on warm start tables may be missing.
    # CREATE TABLE IF NOT EXISTS is idempotent either way.
    import sqlite3 as _sqlite3

    _ops_is_new = not os.path.exists(OPS_DB_PATH)
    _ops_con = _sqlite3.connect(OPS_DB_PATH)
    _ops_con.execute("PRAGMA journal_mode=WAL")
    _ops_con.executescript("""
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
        CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status);
        CREATE INDEX IF NOT EXISTS idx_jobs_request_hash ON jobs(request_hash);
        CREATE TABLE IF NOT EXISTS job_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            job_id TEXT NOT NULL,
            event TEXT NOT NULL,
            detail TEXT,
            created_at REAL NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_job_events_job_id ON job_events(job_id);
        CREATE TABLE IF NOT EXISTS response_cache (
            cache_key TEXT PRIMARY KEY,
            response_json TEXT NOT NULL,
            created_at REAL NOT NULL,
            last_accessed_at REAL NOT NULL,
            size_bytes INTEGER
        );
    """)
    _ops_con.commit()
    _ops_con.close()
    if _ops_is_new:
        logger.info("Created ops.db with full schema at %s", OPS_DB_PATH)
    else:
        logger.debug("ops.db schema ensured at %s", OPS_DB_PATH)

    # ── Prometheus build info ──
    init_build_info(version="1.0.0")

    logger.info(
        "JAG Arctic Legal Intelligence starting up (answer_model=%s, verify_model=%s)",
        ANSWER_MODEL,
        VERIFY_MODEL,
    )

    # ── Background FAISS index warmup (non-blocking) ──
    # Loading 224K embeddings from SQLite takes ~25-30s. Do it in a background
    # thread so the first /chat request doesn't timeout waiting for the index.
    import threading

    def _warmup_faiss():
        try:
            import sqlite3 as _sq
            import app.retrievers.faiss_index as _warmup_fi

            _wcon = _sq.connect(CURATED_DB_PATH)
            _wcon.row_factory = None
            _warmup_fi._load_faiss_index(_wcon, CURATED_DB_PATH)
            _wcon.close()
            logger.info("FAISS index warmup complete")
        except Exception as e:
            logger.warning("FAISS warmup failed (non-fatal): %s", e)

    threading.Thread(target=_warmup_faiss, daemon=True, name="faiss-warmup").start()

    yield
    # ── Shutdown cleanup ──
    try:
        if _langfuse is not None:
            _langfuse.flush()
    except Exception as e:
        logger.debug("Langfuse shutdown flush failed (non-fatal): %s", e)
    # Import from submodules directly — mutable singleton reassignment
    # doesn't work through re-exports (rebinds local name, not source module global).
    import app.retrievers.faiss_index as _fi
    import app.retrievers.embedding as _emb

    with _fi._faiss_lock:
        _fi._faiss_index = None
        _fi._faiss_chunk_ids = []
        _fi._faiss_cache_key = ""
    with _emb._embedding_cache_lock:
        _emb._embedding_cache.clear()
    with _rate_lock:
        _rate_counters.clear()
    logger.info("JAG Arctic Legal Intelligence shut down cleanly")


_is_production = ENVIRONMENT in ("production", "prod", "staging")
app = FastAPI(
    title="Arctic Legal Intelligence System",
    version="1.0.0",
    lifespan=lifespan,
    docs_url=None if _is_production else "/docs",
    redoc_url=None if _is_production else "/redoc",
    openapi_url=None if _is_production else "/openapi.json",
)

# GZip compression for large JSON responses (scenario analysis can be 100-500KB)
app.add_middleware(GZipMiddleware, minimum_size=1000)

# CORS: use CORS_ORIGINS env var for production (comma-separated), fallback to localhost in dev
# Include both :3000 (frontend) and :8000 (backend) for local development
_cors_origins = os.getenv(
    "CORS_ORIGINS",
    "http://localhost:3000,http://127.0.0.1:3000,http://localhost:8000,http://127.0.0.1:8000",
)
_cors_origin_list = [
    o.strip()
    for o in _cors_origins.split(",")
    if o.strip()
    and (o.strip().startswith("http://") or o.strip().startswith("https://"))
]
if not _cors_origin_list:
    logger.warning("No valid CORS origins configured, falling back to localhost")
    _cors_origin_list = ["http://localhost:3000", "http://localhost:8000"]

app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origin_list,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Content-Type", "x-api-key"],
)

# ── Prometheus /metrics endpoint ──
app.mount("/metrics", _make_metrics_app())

# ── Include extracted routers ──
app.include_router(feedback.router)
app.include_router(history.router)
app.include_router(annotations.router)
app.include_router(webhooks.router)
app.include_router(admin.router)

# ── Per-request context (imported from main_shared) ──


# ── Prometheus metrics middleware ──
@app.middleware("http")
async def prometheus_metrics_middleware(request: Request, call_next):
    """Record request count, duration, and in-flight gauge for Prometheus."""
    # Skip the /metrics endpoint itself to avoid self-counting
    if request.url.path.startswith("/metrics"):
        return await call_next(request)

    REQUESTS_IN_FLIGHT.inc()
    start = time.monotonic()
    try:
        response = await call_next(request)
        elapsed = time.monotonic() - start
        endpoint = route_label(request)
        sc = status_class(response.status_code)
        HTTP_REQUESTS_TOTAL.labels(endpoint=endpoint, status_class=sc).inc()
        HTTP_REQUEST_DURATION.labels(endpoint=endpoint).observe(elapsed)
        return response
    except Exception:
        elapsed = time.monotonic() - start
        endpoint = route_label(request)
        HTTP_REQUESTS_TOTAL.labels(endpoint=endpoint, status_class="5xx").inc()
        HTTP_REQUEST_DURATION.labels(endpoint=endpoint).observe(elapsed)
        raise
    finally:
        REQUESTS_IN_FLIGHT.dec()


# ── Auth + Rate Limiting Middleware ──
# _rate_counters and _rate_lock imported from main_shared


@app.middleware("http")
async def auth_and_rate_limit(request: Request, call_next):
    # Assign a unique request ID for correlated logging
    req_id = uuid.uuid4().hex[:12]
    _request_id_var.set(req_id)

    path = request.url.path

    # Skip auth/rate-limit for health, static, docs, metrics, and CORS preflight
    if (
        path in ("/", "/health", "/docs", "/openapi.json", "/redoc")
        or path.startswith("/static")
        or path.startswith("/metrics")
    ):
        return await call_next(request)
    if request.method == "OPTIONS":
        return await call_next(request)

    # API Key auth (if API_KEY is set)
    # Security: only accept API key via header, never via query param (URL-leaked in logs/referrers)
    if API_KEY:
        provided = request.headers.get("x-api-key", "")
        if not provided or not hmac.compare_digest(provided, API_KEY):
            return JSONResponse(
                status_code=401,
                content={
                    "detail": "Invalid or missing API key. Set x-api-key header.",
                    "request_id": req_id,
                },
            )

    # Rate limiting (per IP, sliding window) — thread-safe with lock
    client_ip = request.client.host if request.client else "unknown"
    now = time.time()
    window = 60.0  # 1 minute
    with _rate_lock:
        if client_ip not in _rate_counters:
            _rate_counters[client_ip] = []
        # Prune old timestamps for this IP only
        _rate_counters[client_ip] = [
            t for t in _rate_counters[client_ip] if now - t < window
        ]
        if len(_rate_counters[client_ip]) >= RATE_LIMIT_PER_MINUTE:
            return JSONResponse(
                status_code=429,
                content={
                    "detail": f"Rate limit exceeded ({RATE_LIMIT_PER_MINUTE}/min). Try again shortly.",
                    "request_id": req_id,
                },
            )
        _rate_counters[client_ip].append(now)
        # Prune stale IPs in the same lock to avoid TOCTOU race
        if len(_rate_counters) > 50:
            prune_threshold = window * 5  # 5 minutes idle = prune
            stale = [
                ip
                for ip, ts in _rate_counters.items()
                if not ts or (now - ts[-1]) > prune_threshold
            ]
            for ip in stale:
                del _rate_counters[ip]

    response = await call_next(request)
    response.headers["X-Request-ID"] = req_id
    return response


# ── Root / favicon ──


@app.get("/favicon.ico", include_in_schema=False)
async def favicon():
    return Response(status_code=204)


@app.get("/", include_in_schema=False)
async def root():
    """Health probe / landing. Redirect to docs in dev; JSON response in prod."""
    if _is_production:
        return {"status": "ok", "service": "Arctic Legal Intelligence System"}
    from fastapi.responses import RedirectResponse

    return RedirectResponse(url="/docs")


@app.get("/version")
async def version():
    """Build metadata for release verification."""
    import subprocess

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
    except Exception:
        pass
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


@app.get("/health")
async def health():
    """Public liveness probe — returns status only, no sensitive diagnostics.

    Use ``/health/detail`` (authenticated) for model IDs, key state, and corpus counts.
    """
    info: dict = {"status": "healthy"}

    # Degrade status if critical dependencies are missing
    if not (OPENAI_API_KEY and OPENAI_API_KEY.startswith("sk-")):
        info["status"] = "degraded"

    return info


@app.get("/health/detail")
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

    def _health_db_stats() -> dict:
        """Sync helper — runs in thread pool via asyncio.to_thread()."""
        from app.db_pool import get_connection

        stats: dict = {}
        con = get_connection(CURATED_DB_PATH)
        stats["curated_chunks"] = con.execute("SELECT COUNT(*) FROM chunks").fetchone()[
            0
        ]
        stats["curated_sources"] = con.execute(
            "SELECT COUNT(*) FROM sources"
        ).fetchone()[0]
        try:
            stats["objectives"] = con.execute(
                "SELECT COUNT(*) FROM objectives"
            ).fetchone()[0]
            stats["relationships"] = con.execute(
                "SELECT COUNT(*) FROM relationships"
            ).fetchone()[0]
        except Exception as e:
            logger.warning("Health: objectives/relationships table missing: %s", e)
            stats["objectives"] = 0
            stats["relationships"] = 0
        try:
            stats["embeddings"] = con.execute(
                "SELECT COUNT(*) FROM chunk_embeddings"
            ).fetchone()[0]
        except Exception as e:
            logger.warning("Health: chunk_embeddings table missing: %s", e)
            stats["embeddings"] = 0
        try:
            meta = con.execute("SELECT key, value FROM ingestion_meta").fetchall()
            stats["ingestion_meta"] = {r[0]: r[1] for r in meta}
        except Exception as e:
            logger.warning("Health: ingestion_meta table missing: %s", e)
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
    except Exception as e:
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

    return info


class ChatRequest(BaseModel):
    question: str = Field(
        ..., min_length=1, max_length=10000, description="The legal question to answer"
    )
    use_web: bool = True
    country_filter: list[str] | None = Field(
        None,
        description="Optional country context for retrieval and reranking bias (e.g. ['US', 'Norway'])",
    )


def render_citation_details(pack: EvidencePack, cited_ids: list[str]) -> list[dict]:
    by_id = {s.source_id: s for s in pack.sources}
    out = []
    for cid in cited_ids:
        s = by_id.get(cid)
        if s:
            authority_tier = None
            if getattr(s, "authority_sub_tier", None):
                first = str(s.authority_sub_tier)[0]
                if first.isdigit():
                    authority_tier = int(first)
            source_perspective = getattr(s, "source_perspective", None)
            detail = {
                "source_id": s.source_id,
                "title": s.title,
                "url": s.canonical_url,
                "tier": s.tier,
                "source_perspective": (
                    source_perspective
                    if source_perspective and source_perspective != "unknown"
                    else None
                ),
                "authority_tier": authority_tier,
                # ── Provenance fields ──
                "evidence_class": getattr(s, "evidence_class", None),
                "policy_expression_type": getattr(s, "policy_expression_type", None),
                "publisher_entity": getattr(s, "publisher_entity", None),
                "publisher_type": getattr(s, "publisher_type", None),
                "effective_date": getattr(s, "effective_date", None),
                "nation_position_strength": getattr(
                    s, "nation_position_strength", None
                ),
            }
            out.append({k: v for k, v in detail.items() if v is not None})
    return out


import re as _re_main

# ── Deterministic citation linter (cheap pre-verify check) ──
_CITATION_PATTERN = _re_main.compile(r"[CW][a-f0-9]{8,}")  # Matches source_id patterns


def _chunk_text_overlap(answer_text: str, chunk_text: str, min_ngram: int = 5) -> float:
    """Check if the answer contains phrases from a specific chunk (quotation match).

    Returns overlap ratio: fraction of chunk 5-grams found in answer.
    A ratio > 0.05 suggests the answer directly uses content from this chunk.
    """
    if not answer_text or not chunk_text:
        return 0.0
    # Normalize: lowercase, collapse whitespace
    a_norm = _re_main.sub(r"\s+", " ", answer_text.lower().strip())
    c_norm = _re_main.sub(r"\s+", " ", chunk_text.lower().strip())
    # Extract word n-grams from chunk
    c_words = c_norm.split()
    if len(c_words) < min_ngram:
        return 0.0
    chunk_ngrams = set()
    for i in range(len(c_words) - min_ngram + 1):
        chunk_ngrams.add(" ".join(c_words[i : i + min_ngram]))
    if not chunk_ngrams:
        return 0.0
    # Count how many chunk n-grams appear in answer
    found = sum(1 for ng in chunk_ngrams if ng in a_norm)
    return found / len(chunk_ngrams)


def lint_grounding(draft: dict, pack: EvidencePack) -> dict:
    """Deterministic pre-verify grounding check. Returns lint result with issues.

    Checks:
    1. must_cite_source_ids all cited
    2. must_cite_chunk_ids: answer actually references content from anchor chunks (quotation match)
    3. Legal provision queries have at least one quote
    4. Sentences without any citation pattern flagged (informational)

    Returns: {"passed": bool, "issues": [str], "must_cite_missing": [str], "chunk_overlap": {}}
    """
    issues: list[str] = []
    must_cite = pack.diagnostics.get("must_cite_source_ids", [])
    must_cite_chunks = pack.diagnostics.get("must_cite_chunk_ids", [])
    cited = set(draft.get("citations") or [])
    answer_text = draft.get("answer", "")
    query_type = pack.diagnostics.get("query_type")

    # Check 1: must_cite_source_ids coverage
    must_cite_missing = [sid for sid in must_cite if sid not in cited]
    if must_cite_missing:
        issues.append(
            f"MUST_CITE_MISSING: Required sources not cited: {', '.join(must_cite_missing)}"
        )

    # Check 2: must_cite_chunk_ids quotation match (internal — close presence-vs-quotation loophole)
    chunk_overlap: dict[str, float] = {}
    if must_cite_chunks and answer_text:
        chunk_map = {c.chunk_id: c for c in pack.chunks}
        for cid in must_cite_chunks:
            chunk = chunk_map.get(cid)
            if chunk:
                overlap = _chunk_text_overlap(answer_text, chunk.text)
                chunk_overlap[cid] = round(overlap, 3)
        # Flag if NO must_cite chunks have any overlap with the answer
        if chunk_overlap and all(v < 0.02 for v in chunk_overlap.values()):
            issues.append(
                f"ANCHOR_NOT_QUOTED: Answer cites the right sources but doesn't reference content "
                f"from anchor chunks {must_cite_chunks}. Overlap scores: {chunk_overlap}"
            )

    # Check 3: legal_provision needs a quote
    if query_type == "legal_provision" and answer_text:
        has_quote = (
            '"' in answer_text or "\u201c" in answer_text
        )  # straight or curly quotes
        if not has_quote:
            issues.append(
                "LEGAL_NO_QUOTE: Legal provision answer contains no direct quote from primary text"
            )

    # Check 4: Count sentences without any inline citation reference (informational only)
    uncited_info = None
    if answer_text and cited:
        sentences = _re_main.split(r"(?<=[.!?])\s+", answer_text)
        uncited_count = 0
        for sent in sentences:
            if len(sent.strip()) < 20:
                continue
            if not _CITATION_PATTERN.search(sent) and not any(
                sid in sent for sid in cited
            ):
                uncited_count += 1
        total_meaningful = sum(1 for s in sentences if len(s.strip()) >= 20)
        if total_meaningful > 0 and uncited_count == total_meaningful:
            uncited_info = f"NO_INLINE_CITATIONS: {uncited_count}/{total_meaningful} sentences lack inline citation references"

    return {
        "passed": len(issues) == 0,
        "issues": issues,
        "must_cite_missing": must_cite_missing,
        "chunk_overlap": chunk_overlap,
        "info": uncited_info,
    }


@app.post("/chat")
@observe(name="chat-pipeline")
async def chat(req: ChatRequest):
    await _prune_sessions()  # Clean up expired scenario sessions on chat traffic too
    cost = reset_tracker()
    t_start = time.time()
    question = normalize_question(req.question)
    # Pydantic Field handles min_length/max_length, but normalization may empty it
    if not question:
        raise HTTPException(400, "Empty question.")

    logger.info(f"▶ CHAT  q={question[:80]}...  web={req.use_web}")

    # ── Chat response cache (lightweight, in-memory) ──
    # Chat cache DISABLED (re-enable when ready)
    # _chat_cache_key = hashlib.sha256(
    #     f"{question.lower()}:{req.use_web}:{','.join(sorted(req.country_filter or []))}".encode()
    # ).hexdigest()[:24]
    # _cached_chat = _chat_response_cache.get(_chat_cache_key)
    # if _cached_chat:
    #     _age = time.time() - _cached_chat[0]
    #     if _age < _CHAT_CACHE_TTL_S:
    #         logger.info(
    #             "  └ Chat cache HIT  age=%.0fs  (%dms)",
    #             _age,
    #             round((time.time() - t_start) * 1000),
    #         )
    #         cached_resp = json.loads(_cached_chat[1])
    #         cached_resp.setdefault("diagnostics", {})["cached"] = True
    #         cached_resp["diagnostics"]["total_ms"] = round(
    #             (time.time() - t_start) * 1000
    #         )
    #         return cached_resp
    #     else:
    #         del _chat_response_cache[_chat_cache_key]
    _chat_cache_key = None  # cache disabled

    allowlist = load_allowlist_domains()

    # ── Job 0: build retrieval plan (classification + routing, cached LLM call) ──
    t_ret = time.time()
    plan = None
    try:
        plan = await asyncio.wait_for(
            asyncio.to_thread(build_retrieval_plan, question, CURATED_MAX_CHUNKS),
            timeout=4.0,  # Was 2s — too tight for cold LLM calls, causes duplicate work
        )
    except Exception as e:
        logger.warning("  ├ Retrieval plan failed (non-fatal): %s", e)

    curated_sub_queries = list(plan.query_variants) if plan else None

    # ── Job 1 & 2: retrieval (parallel — curated + web at the same time) ──
    curated_task = asyncio.create_task(
        asyncio.wait_for(
            asyncio.to_thread(
                curated_retrieve,
                CURATED_DB_PATH,
                question,
                CURATED_MAX_CHUNKS,
                req.country_filter or None,
                plan,
            ),
            timeout=CURATED_TIMEOUT_S,
        )
    )

    web_task = None
    if req.use_web:

        async def _chat_web_search(curated_subs: list[str] | None):
            # Set per-request Exa budget + reset circuit breaker for chat
            from app.retrievers.exa_web import (
                exa_call_budget,
                exa_circuit_open,
                _consecutive_429s,
            )

            _CHAT_EXA_BUDGET = 4  # max Exa calls per chat request
            exa_call_budget.set(_CHAT_EXA_BUDGET)
            exa_circuit_open.set(False)
            _consecutive_429s.set(0)

            from app.retrievers.chat_query_builder import (
                build_chat_queries,
                merge_chat_and_curated_queries,
            )

            query_type, chat_queries, recency_wt = build_chat_queries(
                question,
                country_filter=req.country_filter,
            )

            # Merge rule-based chat queries with curated sub-queries for parity
            final_queries = merge_chat_and_curated_queries(
                chat_queries, curated_subs, max_total=3
            )

            api_key = get_web_api_key()

            # Fire parallel Exa calls
            tasks = []
            for i, sq in enumerate(final_queries):
                kw = {
                    "max_results": 8 if i == 0 else 5,
                    "keep_top_n": 5 if i == 0 else 3,
                    "country_filter": req.country_filter,
                    "recency_weight": recency_wt,
                }
                if i == 0:
                    kw["enable_highlights"] = True
                tasks.append(
                    asyncio.wait_for(
                        web_evidence(sq, allowlist, api_key, **kw),
                        timeout=CHAT_WEB_TIMEOUT_S,
                    )
                )

            results = await asyncio.gather(*tasks, return_exceptions=True)

            # Build branch results for RRF fusion
            branch_results: list[BranchResult] = []
            for i, r in enumerate(results):
                query_str = final_queries[i] if i < len(final_queries) else ""
                if isinstance(r, EvidencePack):
                    # Chunks are ordered by source score (highlights first, then content,
                    # each group ordered by source rank from web_scoring). Assign
                    # positional scores so representative selection picks the best chunk.
                    chunk_scores: dict[str, float] = {}
                    for pos, c in enumerate(r.chunks):
                        chunk_scores[c.chunk_id] = 1.0 / (
                            1 + pos
                        )  # rank-based, not calibrated

                    branch_results.append(
                        BranchResult(
                            q_idx=i,
                            query=query_str,
                            ok=True,
                            chunks=r.chunks,
                            sources=r.sources,
                            chunk_scores=chunk_scores,
                        )
                    )
                else:
                    error_msg = str(r) if r is not None else "unknown"
                    branch_results.append(
                        BranchResult(
                            q_idx=i,
                            query=query_str,
                            ok=False,
                            error=error_msg,
                        )
                    )

            # Fuse via web RRF instead of naive merge
            fused_chunks, fused_sources, rrf_diag = fuse_web_rrf(branch_results)

            # Build diagnostics
            diag: dict = {
                "chat_query_type": query_type.value,
                "chat_sub_queries": final_queries,
                "chat_curated_subs_available": curated_subs is not None,
            }
            diag.update(rrf_diag)
            # Carry forward per-branch scoring diagnostics
            for br in branch_results:
                if br.ok:
                    # Get the original pack to extract its diagnostics
                    idx = br.q_idx
                    if idx < len(results) and isinstance(results[idx], EvidencePack):
                        orig_pack = results[idx]
                        for k, v in orig_pack.diagnostics.items():
                            prefixed = f"web_branch{idx}_{k}" if idx > 0 else k
                            if prefixed not in diag:
                                diag[prefixed] = v

            return EvidencePack(
                sources=fused_sources, chunks=fused_chunks, diagnostics=diag
            )

        web_task = asyncio.create_task(
            asyncio.wait_for(
                _chat_web_search(curated_sub_queries), timeout=CHAT_WEB_TIMEOUT_S
            )
        )

    try:
        curated_pack = await curated_task
    except Exception as e:
        logger.warning(f"  ├ Curated retrieval failed: {e}")
        curated_pack = EvidencePack(
            sources=[], chunks=[], diagnostics={"curated_error": str(e)}
        )
    logger.info(
        f"  ├ Curated: {len(curated_pack.chunks)} chunks  ({time.time() - t_ret:.2f}s)"
    )

    pack = curated_pack

    # Merge web results with dilution guard — suppress web evidence when curated
    # tier-1 density is strong and web would dilute it significantly.
    if web_task:
        try:
            web_pack = await web_task
            merged = merge_packs(curated_pack, web_pack)

            # Dilution guard (same logic as scenario retriever)
            from app.pipeline.retrieval import _tier1_density

            curated_density = _tier1_density(curated_pack)
            merged_density = _tier1_density(merged)
            dilution = curated_density - merged_density
            if curated_density >= 0.5 and dilution > 0.20:
                logger.info(
                    "  ├ Web: suppressed (tier-1 density %.2f→%.2f, dilution %.2f)",
                    curated_density,
                    merged_density,
                    dilution,
                )
            else:
                pack = merged
                logger.info(
                    f"  ├ Web: {len(web_pack.chunks)} chunks merged  ({time.time() - t_ret:.2f}s)"
                )
        except Exception as e:
            logger.info(f"  ├ Web: failed ({e})")
    else:
        logger.info("  ├ Web: disabled")

    # Hard rule: no evidence → no answer
    try:
        validate_pack_nonempty(pack)
    except Exception:
        logger.info(
            f"  └ No evidence → insufficient_evidence  ({time.time() - t_start:.2f}s)"
        )
        return {
            "status": "insufficient_evidence",
            "answer": "I don't have enough source support to answer from the available evidence.",
            "citations": [],
            "citation_details": [],
            "diagnostics": pack.diagnostics,
        }

    # ── Staleness analysis (cheap, deterministic) ──
    try:
        from app.temporal import compute_staleness

        source_dicts = [
            {
                "source_id": s.source_id,
                "title": s.title,
                "publish_date": s.publish_date,
                "fetched_at": s.fetched_at,
                # Authority metadata for legal-instrument-aware staleness scoring:
                # treaties/conventions/statutes remain authoritative regardless of age
                "authority_tier": (
                    int(s.authority_sub_tier[0])
                    if s.authority_sub_tier and s.authority_sub_tier[0].isdigit()
                    else 3
                ),
                "policy_state": s.policy_state,
                "doc_type": s.policy_expression_type,
            }
            for s in pack.sources
        ]
        staleness_warnings, recency_score = compute_staleness(source_dicts)
        pack.diagnostics["staleness_warnings"] = staleness_warnings
        pack.diagnostics["recency_score"] = recency_score
        if staleness_warnings:
            logger.info(
                f"  ├ Staleness: {len(staleness_warnings)} stale sources (recency={recency_score})"
            )
    except Exception as e:
        logger.warning(f"  ├ Staleness analysis failed: {e}")

    # ── Tier overlap / conflict detection ──
    conflict_sniff_task = None
    try:
        tier_overlap = detect_tier_overlap(pack)
        pack.diagnostics["tier_overlap"] = tier_overlap
        if tier_overlap.get("has_overlap"):
            logger.info(
                f"  ├ Tier overlap: curated+web discuss {tier_overlap['overlap_topics'][:3]}"
            )
            # Launch async conflict sniff (nano, cheap — runs in parallel with reranking)
            sniff_input = prepare_conflict_sniff_input(pack)
            if sniff_input:

                async def _sniff_conflicts():
                    try:
                        from app.llm.client import (
                            get_openai_client,
                            extract_response_text,
                            llm_call_with_retry,
                        )
                        import json as _json

                        client = get_openai_client(OPENAI_API_KEY)
                        user_msg = (
                            f"CURATED EVIDENCE (authoritative baseline):\n{sniff_input['curated_text']}\n\n"
                            f"WEB EVIDENCE (recent):\n{sniff_input['web_text']}"
                        )
                        resp = await llm_call_with_retry(
                            lambda: client.responses.create(
                                model=VERIFY_MODEL,
                                input=[
                                    {
                                        "role": "system",
                                        "content": CONFLICT_SNIFF_PROMPT,
                                    },
                                    {"role": "user", "content": user_msg},
                                ],
                                reasoning={"effort": "minimal"},
                                max_output_tokens=400,
                                text={
                                    "format": {
                                        "type": "json_schema",
                                        "name": "conflict_sniff",
                                        "strict": True,
                                        "schema": CONFLICT_SNIFF_SCHEMA,
                                    }
                                },
                            )
                        )
                        raw = extract_response_text(resp)
                        return _json.loads(raw)
                    except Exception as e:
                        logger.warning(f"  ├ Conflict sniff failed: {e}")
                        return {"conflict_detected": False, "conflicts": []}

                conflict_sniff_task = asyncio.create_task(
                    asyncio.wait_for(_sniff_conflicts(), timeout=8.0)
                )
    except Exception as e:
        logger.warning(f"  ├ Tier overlap detection failed: {e}")

    # ── Job 2b: Rerank chunks for better relevance ordering ──
    try:
        _country_hint = ", ".join(req.country_filter) if req.country_filter else None
        if not _country_hint:
            _qu_actors = pack.diagnostics.get("query_constraints", {}).get("actors", [])
            if _qu_actors:
                _country_hint = ", ".join(_qu_actors[:4])
        _query_type = pack.diagnostics.get("query_type")
        _instrument_hint = pack.diagnostics.get("instrument_detected")
        _post_max = pack.diagnostics.get("post_rerank_max_per_src")
        _AUTHORITY_HINTS = {
            "legal_provision": "This query targets primary legal text. Treaties and official provisions are more authoritative than secondary analysis.",
            "factual": "Official government sources and primary documents are preferred over commentary.",
        }
        _authority_hint = _AUTHORITY_HINTS.get(_query_type)
        pack = await asyncio.wait_for(
            rerank_chunks(
                OPENAI_API_KEY,
                question,
                pack,
                country_hint=_country_hint,
                query_type=_query_type,
                instrument_hint=_instrument_hint,
                post_rerank_max_per_src=_post_max,
                authority_hint=_authority_hint,
            ),
            timeout=10.0,
        )
    except Exception as e:
        logger.warning(f"  ├ Reranker failed/timed out: {e} — using original order")

    # ── Collect conflict sniff result (launched in parallel with reranking) ──
    if conflict_sniff_task:
        try:
            conflict_result = await conflict_sniff_task
            pack.diagnostics["conflict_sniff"] = conflict_result
            if conflict_result.get("conflict_detected"):
                logger.info(
                    f"  ├ Conflict detected: {len(conflict_result.get('conflicts', []))} contradictions"
                )
        except Exception as e:
            logger.warning(f"  ├ Conflict sniff timed out: {e}")
            pack.diagnostics["conflict_sniff"] = {
                "conflict_detected": False,
                "conflicts": [],
            }

    # ── Legal anchor gate (legal_provision queries) ──
    from app.config import LEGAL_ANCHOR_GATE_ENABLED, LEGAL_ANCHOR_GATE_MIN

    if LEGAL_ANCHOR_GATE_ENABLED:
        from app.guardrails.legal_anchor_gate import check_legal_anchors

        _lag = check_legal_anchors(
            pack,
            query_type=pack.diagnostics.get("query_type"),
            min_anchors=LEGAL_ANCHOR_GATE_MIN,
        )
        pack.diagnostics["legal_anchor_gate"] = _lag
        if not _lag["sufficient"]:
            logger.info(
                f"  ├ Legal anchor gate: insufficient anchors ({_lag['anchor_count']})"
            )

    # ── Job 3a: Answer LLM ──
    t_llm = time.time()
    try:
        draft = await asyncio.wait_for(
            generate_answer(
                OPENAI_API_KEY,
                ANSWER_MODEL,
                question,
                pack,
                reasoning_effort=ANSWER_REASONING_EFFORT,
            ),
            timeout=ANSWER_TIMEOUT_S,
        )
    except asyncio.TimeoutError:
        logger.error(
            f"  ├ Answer LLM timed out after {ANSWER_TIMEOUT_S}s — returning partial evidence"
        )
        total_ms = round((time.time() - t_start) * 1000)
        return {
            "status": "insufficient_evidence",
            "answer": f"Answer generation timed out after {ANSWER_TIMEOUT_S}s. The evidence below was retrieved successfully — try again or review the sources directly.",
            "citations": [],
            "citation_details": render_citation_details(pack, []),
            "diagnostics": {
                **pack.diagnostics,
                "total_ms": total_ms,
                "timeout": True,
                "request_id": _request_id_var.get(""),
            },
        }
    except Exception as e:
        logger.error(f"  ├ Answer LLM failed: {e}")
        raise HTTPException(500, "Answer generation failed. Please try again.")
    logger.info(
        f"  ├ Answer ({ANSWER_MODEL}): status={draft.get('status')}  ({time.time() - t_llm:.2f}s)"
    )

    # Validators — strip URLs instead of hard-failing
    answer_text, had_urls = strip_urls(draft.get("answer", ""))
    if had_urls:
        draft["answer"] = answer_text
        logger.warning("  ├ Stripped fabricated URLs from LLM answer")
    try:
        validate_citations(draft, pack)
    except Exception as e:
        logger.warning(f"  ├ Citation validation failed: {e}")
        draft["citations"] = [
            c
            for c in (draft.get("citations") or [])
            if c in {s.source_id for s in pack.sources}
        ]

    # Hard rule: status=ok requires at least one valid citation
    if draft.get("status") == "ok" and not draft.get("citations"):
        draft["status"] = "insufficient_evidence"
        logger.warning(
            "  ├ Downgraded status to insufficient_evidence (no valid citations)"
        )

    # ── Citation linter (deterministic pre-verify check) ──
    lint_result = {"passed": True, "issues": [], "must_cite_missing": []}
    if draft.get("status") == "ok":
        lint_result = lint_grounding(draft, pack)
        if not lint_result["passed"]:
            logger.warning(f"  ├ Grounding lint failed: {lint_result['issues']}")
            # Retry once with stronger grounding hint if must_cite sources missing
            if lint_result["must_cite_missing"]:
                logger.info("  ├ Retrying answer with grounding fix prompt...")
                try:
                    draft = await asyncio.wait_for(
                        generate_answer(
                            OPENAI_API_KEY,
                            ANSWER_MODEL,
                            question,
                            pack,
                            reasoning_effort=ANSWER_REASONING_EFFORT,
                        ),
                        timeout=ANSWER_TIMEOUT_S,
                    )
                    # Re-validate
                    answer_text, had_urls = strip_urls(draft.get("answer", ""))
                    if had_urls:
                        draft["answer"] = answer_text
                    try:
                        validate_citations(draft, pack)
                    except Exception:
                        draft["citations"] = [
                            c
                            for c in (draft.get("citations") or [])
                            if c in {s.source_id for s in pack.sources}
                        ]
                    if draft.get("status") == "ok" and not draft.get("citations"):
                        draft["status"] = "insufficient_evidence"
                    lint_result = lint_grounding(draft, pack)
                    logger.info(f"  ├ Retry lint: passed={lint_result['passed']}")
                except Exception as e:
                    logger.warning(f"  ├ Grounding retry failed: {e}")

    # ── Job 3b: Verifier LLM (skip for non-ok answers — saves ~40% of verify costs) ──
    t_ver = time.time()
    if draft.get("status") == "ok":
        try:
            verdict = await asyncio.wait_for(
                verify_answer(OPENAI_API_KEY, VERIFY_MODEL, draft, pack),
                timeout=VERIFY_TIMEOUT_S,
            )
        except Exception as e:
            logger.warning(f"  ├ Verifier failed: {e} — flagging for escalation")
            verdict = {
                "ok": False,
                "issues": [{"severity": "HIGH", "description": f"Verifier error: {e}"}],
            }
        logger.info(
            f"  ├ Verify ({VERIFY_MODEL}): ok={verdict.get('ok')}  ({time.time() - t_ver:.2f}s)"
        )
    else:
        verdict = {"ok": True, "issues": []}
        logger.info(f"  ├ Verify skipped (status={draft.get('status')!r}, not 'ok')")

    # Helper to extract verifier issue descriptions for logging/response
    def _verifier_warnings(verdict: dict) -> list[str]:
        issues = verdict.get("issues", [])
        if not issues:
            return []
        # Handle both old format (list of strings) and new format (list of {severity, description})
        out = []
        for i in issues:
            if isinstance(i, dict):
                out.append(f"[{i.get('severity', '?')}] {i.get('description', '')}")
            else:
                out.append(str(i))
        return out

    def _has_high_severity(verdict: dict) -> bool:
        """Check if verifier found any HIGH severity issues."""
        for i in verdict.get("issues", []):
            if isinstance(i, dict) and i.get("severity") == "HIGH":
                return True
            elif isinstance(i, str):
                return True  # Old format — treat all as high
        return False

    # ── Evidence rescue: on verifier failure, try targeted retrieval for unsupported claims ──
    evidence_rescued = False
    if not verdict.get("ok", False) and _has_high_severity(verdict):
        retrieval_hints = [
            i.get("retrieval_hint", "")
            for i in verdict.get("issues", [])
            if isinstance(i, dict)
            and i.get("severity") == "HIGH"
            and i.get("retrieval_hint")
        ]
        elapsed_so_far = time.time() - t_start
        if (
            retrieval_hints and elapsed_so_far < 40
        ):  # Only rescue if we have time budget left
            rescue_query = " ".join(retrieval_hints[:2])[:200]
            logger.info(
                f"  ├ Evidence rescue: targeted retrieval for: {rescue_query[:80]}..."
            )
            try:
                rescue_pack = await asyncio.wait_for(
                    asyncio.to_thread(
                        curated_retrieve,
                        CURATED_DB_PATH,
                        rescue_query,
                        6,
                        req.country_filter or None,
                    ),
                    timeout=CURATED_TIMEOUT_S,
                )
                if rescue_pack.chunks:
                    # Merge rescue chunks into pack (may add the missing evidence)
                    from app.evidence import merge_packs as _merge

                    pack = _merge(pack, rescue_pack)
                    evidence_rescued = True
                    logger.info(
                        f"  ├ Evidence rescue: added {len(rescue_pack.chunks)} chunks"
                    )
                    # Re-answer with enriched evidence
                    try:
                        draft = await asyncio.wait_for(
                            generate_answer(
                                OPENAI_API_KEY,
                                ANSWER_MODEL,
                                question,
                                pack,
                                reasoning_effort=ANSWER_REASONING_EFFORT,
                            ),
                            timeout=ANSWER_TIMEOUT_S,
                        )
                        answer_text, had_urls = strip_urls(draft.get("answer", ""))
                        if had_urls:
                            draft["answer"] = answer_text
                        try:
                            validate_citations(draft, pack)
                        except Exception:
                            draft["citations"] = [
                                c
                                for c in (draft.get("citations") or [])
                                if c in {s.source_id for s in pack.sources}
                            ]
                        # Re-verify
                        verdict = await asyncio.wait_for(
                            verify_answer(OPENAI_API_KEY, VERIFY_MODEL, draft, pack),
                            timeout=VERIFY_TIMEOUT_S,
                        )
                        logger.info(
                            f"  ├ Evidence rescue verify: ok={verdict.get('ok')}"
                        )
                    except Exception as e:
                        logger.warning(f"  ├ Evidence rescue re-answer failed: {e}")
            except Exception as e:
                logger.warning(f"  ├ Evidence rescue retrieval failed: {e}")

    # Escalate only when verifier finds HIGH severity issues (after rescue attempt)
    should_escalate = not verdict.get("ok", False) and _has_high_severity(verdict)
    if should_escalate:
        logger.info(f"  ├ Escalating to {ESCALATE_MODEL}...")
        t_esc = time.time()
        try:
            draft = await asyncio.wait_for(
                generate_answer(
                    OPENAI_API_KEY,
                    ESCALATE_MODEL,
                    question,
                    pack,
                    reasoning_effort="medium",
                ),
                timeout=ANSWER_TIMEOUT_S,
            )
        except Exception as e:
            logger.warning(f"  ├ Escalation LLM failed: {e} — keeping original draft")
            should_escalate = False

        if should_escalate:
            answer_text, had_urls = strip_urls(draft.get("answer", ""))
            if had_urls:
                draft["answer"] = answer_text
                logger.warning("  ├ Stripped fabricated URLs from escalated answer")
            try:
                validate_citations(draft, pack)
            except Exception as e:
                logger.warning(f"  ├ Escalation citation validation failed: {e}")
                draft["citations"] = [
                    c
                    for c in (draft.get("citations") or [])
                    if c in {s.source_id for s in pack.sources}
                ]

            try:
                verdict = await asyncio.wait_for(
                    verify_answer(OPENAI_API_KEY, VERIFY_MODEL, draft, pack),
                    timeout=VERIFY_TIMEOUT_S,
                )
            except Exception as e:
                # Fail closed: keep verdict from before escalation (which had
                # ok=False + HIGH severity issues).  Forcing ok=True here would
                # serve an unverified escalated answer — wrong for legal analysis.
                logger.warning(
                    "  ├ Escalation verifier failed: %s — keeping pre-escalation verdict (ok=%s)",
                    e,
                    verdict.get("ok"),
                )
            logger.info(
                f"  ├ Escalation verify: ok={verdict.get('ok')}  ({time.time() - t_esc:.2f}s)"
            )

            if not verdict.get("ok", False) and _has_high_severity(verdict):
                logger.warning(
                    "  ├ Verifier rejected escalation too — returning with warning"
                )
                total_ms = round((time.time() - t_start) * 1000)
                cited_ids = draft.get("citations") or []
                # Build reasoning trace for early return
                early_reasoning_trace = []
                early_answer_reasoning = draft.pop("_reasoning", [])
                if early_answer_reasoning:
                    early_reasoning_trace.append(
                        {
                            "stage": "Answer Generation (Escalated)",
                            "model": ESCALATE_MODEL,
                            "thoughts": early_answer_reasoning,
                        }
                    )
                early_verifier_reasoning = verdict.pop("_reasoning", [])
                if early_verifier_reasoning:
                    early_reasoning_trace.append(
                        {
                            "stage": "Verification",
                            "model": VERIFY_MODEL,
                            "thoughts": early_verifier_reasoning,
                        }
                    )
                return {
                    **draft,
                    "verified": False,
                    "verifier_warnings": _verifier_warnings(verdict),
                    "citation_details": render_citation_details(pack, cited_ids),
                    "claim_groundings": [],
                    "grounding_summary": None,
                    "reasoning_trace": early_reasoning_trace,
                    "diagnostics": {
                        **pack.diagnostics,
                        "verifier": verdict,
                        "grounding_lint": lint_result,
                        "evidence_rescued": evidence_rescued,
                        "provenance": {
                            "status": "skipped_budget",
                            "numerical_issues": [],
                            "temporal_issues": [],
                            "grounding_summary": None,
                        },
                        "total_ms": total_ms,
                        "escalated": True,
                    },
                }

    total_ms = round((time.time() - t_start) * 1000)
    latency_stats = _record_latency(total_ms)
    logger.info(
        f"  └ Done  {total_ms}ms  citations={len(draft.get('citations', []))}  p50={latency_stats['p50_ms']}ms p95={latency_stats['p95_ms']}ms"
    )

    cost_info = cost.summary()
    await asyncio.to_thread(
        log_run,
        endpoint="chat",
        request_text=question,
        response_status=draft.get("status", "ok"),
        total_ms=total_ms,
        llm_calls=cost_info.get("llm_calls", 0),
        cost_usd=cost_info.get("total_cost_usd", 0),
        evidence_chunks=len(pack.chunks),
        verifier_ok=verdict.get("ok", True),
        escalated=should_escalate,
        metrics_json=build_metrics_json(pack.diagnostics),
    )

    cited_ids = draft.get("citations") or []

    # ── Build reasoning trace from all LLM stages ──
    reasoning_trace = []
    answer_reasoning = draft.pop("_reasoning", [])
    if answer_reasoning:
        reasoning_trace.append(
            {
                "stage": "Answer Generation"
                + (" (Escalated)" if should_escalate else ""),
                "model": ESCALATE_MODEL if should_escalate else ANSWER_MODEL,
                "thoughts": answer_reasoning,
            }
        )
    verifier_reasoning = verdict.pop("_reasoning", [])
    if verifier_reasoning:
        reasoning_trace.append(
            {
                "stage": "Verification",
                "model": VERIFY_MODEL,
                "thoughts": verifier_reasoning,
            }
        )

    # ── Job 4: Provenance chain (post-composition, non-blocking) ──
    # Cap cited_ids to limit provenance work — prevents timeouts on verbose answers
    _MAX_PROVENANCE_CITATIONS = 8
    provenance_cited_ids = cited_ids[:_MAX_PROVENANCE_CITATIONS]
    provenance_result: dict = {}
    provenance_status = "skipped_budget"
    elapsed_prov = time.time() - t_start
    time_budget_prov = max(0, 50 - elapsed_prov)

    if draft.get("status") == "ok" and time_budget_prov > 5:
        try:
            provenance_result = await asyncio.wait_for(
                run_chat_provenance(
                    OPENAI_API_KEY,
                    draft.get("answer", ""),
                    provenance_cited_ids,
                    pack,
                    model=VERIFY_MODEL,
                ),
                timeout=min(time_budget_prov, 8.0),
            )
            provenance_status = provenance_result.get("status", "completed")
            logger.info(
                f"  ├ Provenance: status={provenance_status}  "
                f"groundings={len(provenance_result.get('claim_groundings', []))}  "
                f"({time.time() - t_start - elapsed_prov:.2f}s)"
            )
        except asyncio.TimeoutError:
            provenance_status = "timed_out"
            logger.warning("  ├ Provenance chain timed out — skipping")
        except Exception as e:
            provenance_status = "failed"
            logger.warning(f"  ├ Provenance chain failed: {e} — skipping")

    # Always run deterministic validators if provenance didn't (instant, no LLM)
    if not provenance_result.get("numerical_issues") and not provenance_result.get(
        "temporal_issues"
    ):
        from app.llm.chat_provenance import _run_deterministic_validators

        det_num, det_temp = _run_deterministic_validators(draft.get("answer", ""), pack)
        if "numerical_issues" not in provenance_result:
            provenance_result["numerical_issues"] = det_num
        if "temporal_issues" not in provenance_result:
            provenance_result["temporal_issues"] = det_temp

    chat_response = {
        **draft,
        "citation_details": render_citation_details(pack, cited_ids),
        "claim_groundings": provenance_result.get("claim_groundings", []),
        "grounding_summary": provenance_result.get("grounding_summary"),
        "reasoning_trace": reasoning_trace,
        "diagnostics": {
            **pack.diagnostics,
            "verifier": verdict,
            "grounding_lint": lint_result,
            "evidence_rescued": evidence_rescued,
            "provenance": {
                "status": provenance_status,
                "numerical_issues": provenance_result.get("numerical_issues", []),
                "temporal_issues": provenance_result.get("temporal_issues", []),
                "grounding_summary": provenance_result.get("grounding_summary"),
            },
            "total_ms": total_ms,
            "latency_percentiles": latency_stats,
            "cost": cost_info,
            "request_id": _request_id_var.get(""),
        },
    }

    # Cache DISABLED (re-enable when ready)
    # if draft.get("status") == "ok":
    #     try:
    #         _chat_resp_json = json.dumps(chat_response, default=str)
    #         while len(_chat_response_cache) >= _CHAT_CACHE_MAX:
    #             _chat_response_cache.popitem(last=False)
    #         _chat_response_cache[_chat_cache_key] = (time.time(), _chat_resp_json)
    #     except Exception:
    #         pass  # cache store is best-effort

    return chat_response


# ═══════════════════════════════════════════════════════════════════════
#  SCENARIO ANALYSIS — HUMAN-IN-THE-LOOP (2-phase flow)
# ═══════════════════════════════════════════════════════════════════════

# ── Session store for intermediate parse results (TTL = 10 min) ──
_SESSION_TTL = 600  # seconds
_MAX_SESSIONS = 200  # prevent unbounded memory growth
_scenario_sessions: dict[str, dict] = {}
_session_lock = threading.Lock()


async def _prune_sessions():
    """Remove expired sessions, enforce max session limit, and clean stale checkpoints."""
    now = time.time()
    with _session_lock:
        expired = [
            sid
            for sid, s in _scenario_sessions.items()
            if now - s["created_at"] > _SESSION_TTL
        ]
        for sid in expired:
            del _scenario_sessions[sid]
        # If still over limit, evict oldest sessions
        if len(_scenario_sessions) > _MAX_SESSIONS:
            sorted_sessions = sorted(
                _scenario_sessions.items(), key=lambda x: x[1]["created_at"]
            )
            excess = len(_scenario_sessions) - _MAX_SESSIONS
            for sid, _ in sorted_sessions[:excess]:
                del _scenario_sessions[sid]
    # Also clean up orphaned checkpoints from crashed runs (off event loop)
    try:
        await asyncio.to_thread(cleanup_old_checkpoints)
    except Exception as e:
        logger.debug("Checkpoint cleanup failed (non-fatal): %s", e)


class ScenarioRequest(BaseModel):
    scenario_text: str = Field(
        ..., min_length=1, max_length=10000, description="The scenario to analyze"
    )
    use_web: bool = True
    include_evidence: bool = False


class ScenarioParseRequest(BaseModel):
    scenario_text: str = Field(
        ..., min_length=1, max_length=10000, description="The scenario to parse"
    )


class ScenarioConfirmRequest(BaseModel):
    session_id: str = Field(..., description="Session ID from /scenario/parse")
    countries: list[str] = Field(
        ..., min_length=1, description="Confirmed/edited list of countries to evaluate"
    )
    actions: list[dict] = Field(..., description="Confirmed/edited list of actions")
    scenario_summary: str = Field(
        "", max_length=10000, description="Optionally edited scenario summary"
    )
    use_web: bool = True
    include_evidence: bool = False
    risk_profile: str = Field(
        "balanced",
        description="Risk tolerance preset: conservative, balanced, or aggressive",
    )


# ── Phase 1: Parse scenario and return for human review ──
@app.post("/scenario/parse")
@observe(name="scenario-parse")
async def scenario_parse(req: ScenarioParseRequest):
    """Parse scenario into actions + countries — fast (~3s). Returns session_id for /scenario/confirm."""
    await _prune_sessions()
    cost = reset_tracker()
    t_start = time.time()

    scenario_text = sanitize_text(req.scenario_text)
    if not scenario_text:
        raise HTTPException(400, "Empty scenario.")

    # ── Demo Mode: return cached parse if available ──
    if DEMO_MODE:
        from app.demo import get_cached_parse, list_cached_scenarios

        cached = get_cached_parse(scenario_text)
        if cached is not None:
            # Re-create session entry so /confirm works
            session_id = cached.get("session_id", uuid.uuid4().hex[:16])
            with _session_lock:
                _scenario_sessions[session_id] = {
                    "created_at": time.time(),
                    "scenario_text": scenario_text,
                    "scenario_summary": cached.get("scenario_summary", ""),
                    "actions": cached.get("actions", []),
                    "countries": cached.get("countries", []),
                    "reasoning": [],
                    "parse_ms": 0,
                }
            cached["session_id"] = session_id  # fresh session_id
            cached["demo_cached"] = True
            return cached
        # Cache miss in demo mode without a valid API key — refuse gracefully
        if not OPENAI_API_KEY or not OPENAI_API_KEY.startswith("sk-"):
            cached_list = list_cached_scenarios()
            raise HTTPException(
                400,
                f"Demo mode: this scenario is not cached. "
                f"Please use one of the {len(cached_list)} pre-loaded example scenarios, "
                f"or set OPENAI_API_KEY to run new analyses.",
            )

    logger.info(f"▶ SCENARIO PARSE  text={scenario_text[:80]}...")

    try:
        parsed = await asyncio.wait_for(
            parse_scenario(OPENAI_API_KEY, PARSER_MODEL, scenario_text),
            timeout=SCENARIO_TIMEOUT_S
            * 0.25,  # parsing should be fast relative to full pipeline
        )
    except Exception as e:
        logger.error(f"  ├ Parser failed: {e}")
        raise HTTPException(500, "Scenario parsing failed. Please try again.")

    scenario_summary = parsed.get("scenario_summary", safe_truncate(scenario_text, 200))
    actions = parsed.get("actions", [])
    raw_countries = parsed.get("countries_involved", [])

    # Normalize country names
    countries = []
    for c in raw_countries:
        key = c.strip()
        if len(key) > 40:
            for vc in VALID_COUNTRIES:
                if vc.lower() in key.lower() and vc not in countries:
                    countries.append(vc)
            continue
        norm = normalize_country(key)
        if norm and norm in VALID_COUNTRIES and norm not in countries:
            countries.append(norm)

    if not countries:
        countries = ["US", "Russia", "Norway"]

    parse_ms = round((time.time() - t_start) * 1000)
    logger.info(
        f"  ├ Parsed: {len(actions)} actions, {len(countries)} countries  ({parse_ms}ms)"
    )

    # Store in session for Phase 2
    session_id = uuid.uuid4().hex[:16]
    with _session_lock:
        _scenario_sessions[session_id] = {
            "created_at": time.time(),
            "scenario_text": scenario_text,
            "scenario_summary": scenario_summary,
            "actions": actions,
            "countries": countries,
            "reasoning": parsed.get("_reasoning", []),
            "parse_ms": parse_ms,
        }

    parse_result = {
        "session_id": session_id,
        "scenario_summary": scenario_summary,
        "actions": actions,
        "countries": countries,
        "available_countries": sorted(VALID_COUNTRIES),
        "parse_ms": parse_ms,
        "cost": cost.summary(),
    }

    # ── Demo Mode: cache the parse result ──
    if DEMO_MODE:
        from app.demo import save_parse_cache

        save_parse_cache(scenario_text, parse_result)

    return parse_result


# ── Phase 2: User confirms/edits, then run full evaluation ──
@app.post("/scenario/confirm")
@observe(name="scenario-confirm")
async def scenario_confirm(req: ScenarioConfirmRequest):
    """Run full evaluation with user-confirmed countries/actions from /scenario/parse."""
    from app.scenario_pipeline import run_scenario_pipeline

    await _prune_sessions()

    with _session_lock:
        session = _scenario_sessions.get(req.session_id)
    if not session:
        raise HTTPException(
            404, "Session expired or not found. Please re-parse the scenario."
        )

    scenario_text = session["scenario_text"]
    scenario_summary = (
        req.scenario_summary.strip()
        if req.scenario_summary.strip()
        else session["scenario_summary"]
    )
    actions = req.actions if req.actions else session["actions"]
    parser_reasoning = session.get("reasoning", [])
    original_parse_ms = session.get("parse_ms", 0)

    countries = []
    for c in req.countries:
        norm = normalize_country(c.strip())
        if norm and norm in VALID_COUNTRIES and norm not in countries:
            countries.append(norm)
    if not countries:
        countries = session["countries"]

    # ── Demo Mode: return cached result if available ──
    if DEMO_MODE:
        from app.demo import get_cached_confirm

        cached = get_cached_confirm(scenario_text)
        if cached is not None:
            cached["mode"] = "demo"
            cached["demo_cached"] = True
            return cached
        if not OPENAI_API_KEY or not OPENAI_API_KEY.startswith("sk-"):
            raise HTTPException(
                400,
                "Demo mode: this scenario is not cached. "
                "Please use one of the pre-loaded example scenarios.",
            )

    run_id = uuid.uuid4().hex[:16]

    # Web retrieval kill switch
    from app.config import WEB_RETRIEVAL_ENABLED

    _use_web = req.use_web if WEB_RETRIEVAL_ENABLED else False

    logger.info(
        f"▶ SCENARIO CONFIRM  run={run_id}  countries={countries}  actions={len(actions)}  web={_use_web}"
    )

    from app.cache_keys import make_cache_key

    pipeline_kwargs = dict(
        scenario_text=scenario_text,
        scenario_summary=scenario_summary,
        actions=actions,
        countries=countries,
        use_web=_use_web,
        include_evidence=req.include_evidence,
        run_id=run_id,
        parser_reasoning=parser_reasoning,
        parse_ms=original_parse_ms,
        endpoint_name="scenario_interactive",
        risk_profile=req.risk_profile,
    )

    request_hash = make_cache_key(
        scenario_text=scenario_text,
        countries=countries,
        use_web=_use_web,
        risk_profile=req.risk_profile,
        corpus_version=0,
        include_evidence=req.include_evidence,
    )
    job_id, deduped = await _job_manager.submit(
        request_hash, run_scenario_pipeline, **pipeline_kwargs
    )
    if deduped:
        result = await _job_manager.get_result(job_id)
        if result:
            logger.info("  └ Deduped to job %s — returning existing result", job_id)
            result["mode"] = "interactive"
            return result

    try:
        response = await asyncio.wait_for(
            _wait_for_job_result(job_id),
            timeout=SCENARIO_TIMEOUT_S,
        )
    except asyncio.TimeoutError:
        logger.error(
            "Scenario pipeline timed out after %.0fs  job=%s run=%s",
            SCENARIO_TIMEOUT_S,
            job_id,
            run_id,
        )
        raise HTTPException(
            504,
            f"Analysis timed out after {int(SCENARIO_TIMEOUT_S)}s. Please try a simpler scenario.",
        )
    response["mode"] = "interactive"

    # ── Demo Mode: cache the result ──
    if DEMO_MODE:
        from app.demo import save_confirm_cache

        save_confirm_cache(scenario_text, response)

    return response


def _render_citation_details_from_db(source_ids: list[str]) -> list[dict]:
    """Look up source metadata from the DB for server-side citation rendering."""
    if not source_ids or not os.path.exists(CURATED_DB_PATH):
        return []
    try:
        from app.db_pool import get_connection

        con = get_connection(CURATED_DB_PATH)
        placeholders = ",".join("?" for _ in source_ids)
        rows = con.execute(
            f"SELECT source_id, title, canonical_url, tier FROM sources WHERE source_id IN ({placeholders})",
            source_ids,
        ).fetchall()
    except Exception as e:
        logger.warning("Failed to render citation details from DB: %s", e)
        return []
    return [
        {
            "source_id": r["source_id"],
            "title": r["title"],
            "url": r["canonical_url"],
            "tier": r["tier"],
        }
        for r in rows
    ]


@app.post("/scenario/analyze")
@observe(name="scenario-analyze")
async def scenario_analyze(req: ScenarioRequest):
    reset_tracker()
    t_start = time.time()
    # For scenarios: sanitize input, collapse whitespace, do NOT strip trailing punctuation
    # (sentences like "Russia deploys icebreakers." need the period for LLM context)
    scenario_text = sanitize_text(req.scenario_text)
    if not scenario_text:
        raise HTTPException(400, "Empty scenario.")

    logger.info(f"▶ SCENARIO  text={scenario_text[:80]}...")

    # ── Stage 1: Parse scenario (gpt-5-nano) ──
    t_parse = time.time()
    try:
        parsed = await asyncio.wait_for(
            parse_scenario(OPENAI_API_KEY, PARSER_MODEL, scenario_text),
            timeout=SCENARIO_TIMEOUT_S
            * 0.25,  # parsing should be fast relative to full pipeline
        )
    except Exception as e:
        logger.error(f"  ├ Parser failed: {e}")
        raise HTTPException(500, "Scenario parsing failed. Please try again.")

    scenario_summary = parsed.get("scenario_summary", safe_truncate(scenario_text, 200))
    actions = parsed.get("actions", [])
    raw_countries = parsed.get("countries_involved", [])

    # Normalize country names using shared config (single source of truth)
    countries = []
    for c in raw_countries:
        key = c.strip()
        # Skip long parenthetical meta-strings from the parser
        if len(key) > 40:
            for vc in VALID_COUNTRIES:
                if vc.lower() in key.lower() and vc not in countries:
                    countries.append(vc)
            continue
        norm = normalize_country(key)
        if norm and norm in VALID_COUNTRIES and norm not in countries:
            countries.append(norm)

    # ── Deterministic country pruning ─────────────────────────────────────
    # The parser often returns 8-9 countries when only 2-3 are actual actors.
    # Prune to countries that appear as actor/target in parsed actions,
    # plus any explicitly mentioned in the scenario text as standalone words.
    import re as _re_country

    _action_countries: set[str] = set()
    for _act in actions:
        for _field in ("actor", "target"):
            _val = (_act.get(_field) or "").strip()
            if _val:
                _norm = normalize_country(_val)
                if _norm and _norm in VALID_COUNTRIES:
                    _action_countries.add(_norm)
                # Also try partial match for multi-word values like "US Coast Guard"
                for _vc in VALID_COUNTRIES:
                    _vc_patterns = [_vc.lower()]
                    for _alias, _canon in COUNTRY_NORMALIZATION.items():
                        if _canon == _vc:
                            _vc_patterns.append(_alias)
                    for _pat in _vc_patterns:
                        if _re_country.search(
                            r"\b" + _re_country.escape(_pat) + r"\b", _val.lower()
                        ):
                            _action_countries.add(_vc)
                            break

    if _action_countries:
        # Keep only countries that are actors/targets in parsed actions
        # Also keep any country from the parser list that appears as a
        # standalone word in the first 200 chars (likely the user's focus)
        _text_head = scenario_text[:200].lower()
        _pruned: list[str] = []
        for _c in countries:
            if _c in _action_countries:
                _pruned.append(_c)
            elif len(_pruned) < 5:
                # Check if country appears in the scenario head text
                _c_patterns = [_c.lower()]
                for _alias, _canon in COUNTRY_NORMALIZATION.items():
                    if _canon == _c:
                        _c_patterns.append(_alias)
                if any(
                    _re_country.search(
                        r"\b" + _re_country.escape(_p) + r"\b", _text_head
                    )
                    for _p in _c_patterns
                ):
                    _pruned.append(_c)
        # Ensure at least the action countries are present
        for _ac in _action_countries:
            if _ac not in _pruned:
                _pruned.append(_ac)
        if len(_pruned) >= 2:
            countries = _pruned[:6]  # hard cap at 6

    # Safety net: if still fewer than 2, scan for countries in full text
    if len(countries) < 2:
        _text_lower = scenario_text.lower()
        for _vc in VALID_COUNTRIES:
            if _vc in countries:
                continue
            _patterns = [_vc.lower()]
            for _alias, _canon in COUNTRY_NORMALIZATION.items():
                if _canon == _vc:
                    _patterns.append(_alias)
            for _pat in _patterns:
                if _re_country.search(
                    r"\b" + _re_country.escape(_pat) + r"\b", _text_lower
                ):
                    countries.append(_vc)
                    break
            if len(countries) >= 4:
                break

    logger.info(
        f"  ├ Parsed: {len(actions)} actions, {len(countries)} countries (pruned from {len(raw_countries)})  ({time.time() - t_parse:.2f}s)"
    )

    if not countries:
        countries = ["US", "Russia", "Norway"]

    # ── Web retrieval kill switch ──
    from app.config import WEB_RETRIEVAL_ENABLED

    _use_web = req.use_web if WEB_RETRIEVAL_ENABLED else False

    # ── Stage 0: Response cache DISABLED (re-enable when ready) ──
    # cached = response_cache.get(
    #     scenario_text,
    #     countries,
    #     _use_web,
    #     include_evidence=req.include_evidence,
    #     risk_profile=getattr(req, "risk_profile", "balanced"),
    # )
    # if cached:
    #     logger.info(
    #         f"  └ Cache HIT — returning cached result  ({round((time.time() - t_start) * 1000)}ms)"
    #     )
    #     cached["diagnostics"]["cached"] = True
    #     cached["diagnostics"]["total_ms"] = round((time.time() - t_start) * 1000)
    #     return cached

    run_id = uuid.uuid4().hex[:16]
    parser_reasoning = parsed.get("_reasoning", [])
    parse_ms = round((time.time() - t_parse) * 1000)

    from app.scenario_pipeline import run_scenario_pipeline
    from app.cache_keys import make_cache_key

    pipeline_kwargs = dict(
        scenario_text=scenario_text,
        scenario_summary=scenario_summary,
        actions=actions,
        countries=countries,
        use_web=_use_web,
        include_evidence=req.include_evidence,
        run_id=run_id,
        parser_reasoning=parser_reasoning,
        parse_ms=parse_ms,
        endpoint_name="scenario",
    )

    # Submit through JobManager for backpressure, dedupe, retry, and durable state
    request_hash = make_cache_key(
        scenario_text=scenario_text,
        countries=countries,
        use_web=_use_web,
        risk_profile="balanced",
        corpus_version=0,
        include_evidence=req.include_evidence,
    )
    job_id, deduped = await _job_manager.submit(
        request_hash, run_scenario_pipeline, **pipeline_kwargs
    )
    if deduped:
        # Existing job — wait for its result
        result = await _job_manager.get_result(job_id)
        if result:
            logger.info("  └ Deduped to job %s — returning existing result", job_id)
            return result

    # Wait for the job to complete (with timeout)
    try:
        result = await asyncio.wait_for(
            _wait_for_job_result(job_id),
            timeout=SCENARIO_TIMEOUT_S,
        )
    except asyncio.TimeoutError:
        logger.error(
            "Scenario pipeline timed out after %.0fs  job=%s run=%s",
            SCENARIO_TIMEOUT_S,
            job_id,
            run_id,
        )
        raise HTTPException(
            504,
            f"Analysis timed out after {int(SCENARIO_TIMEOUT_S)}s. Please try a simpler scenario.",
        )
    return result


# ═══════════════════════════════════════════════════════════════════════
#  FEEDBACK ENDPOINT
# ═══════════════════════════════════════════════════════════════════════


# ── Feedback endpoints moved to app/routers/feedback.py ──


# ── History endpoints moved to app/routers/history.py ──


# ── Annotation endpoints moved to app/routers/annotations.py ──


# ── Webhook endpoints moved to app/routers/webhooks.py ──


# ── Admin/corpus endpoints moved to app/routers/admin.py ──


# ═══════════════════════════════════════════════════════════════════════
#  JOB MANAGEMENT ENDPOINTS
# ═══════════════════════════════════════════════════════════════════════


@app.get("/scenario/jobs/{job_id}")
async def get_job_detail(job_id: str):
    """Get detailed job info including stage results, last error, and checkpoint summary."""
    detail = await _job_manager.get_job_detail(job_id)
    if not detail:
        raise HTTPException(404, f"Job {job_id} not found")
    return detail


@app.post("/scenario/jobs/{job_id}/retry")
async def retry_job(job_id: str):
    """Retry a FAILED job by creating a new pipeline run with the same request hash.

    Returns the new job_id or 409 if the original job is not in a retriable state.
    """
    from app.scenario_pipeline import run_scenario_pipeline

    result = await _job_manager.retry_job(
        job_id,
        run_scenario_pipeline,
    )
    if result is None:
        raise HTTPException(
            409, f"Job {job_id} is not in a retriable state (must be 'failed')"
        )

    new_job_id, _ = result
    return {"job_id": new_job_id, "retried_from": job_id, "status": "pending"}


# ── Data status endpoint moved to app/routers/admin.py ──


# ═══════════════════════════════════════════════════════════════════════
#  LIFECYCLE EVENTS — lifespan is defined above and passed to FastAPI()
# ═══════════════════════════════════════════════════════════════════════
