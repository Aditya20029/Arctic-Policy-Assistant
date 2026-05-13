import asyncio
import json
import os
import logging
import sqlite3
import threading
import time
from contextlib import asynccontextmanager


from langfuse import observe
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from pydantic import BaseModel, Field
from prometheus_client import make_asgi_app as _make_metrics_app

from app.metrics import init_build_info

from app.config import (
    OPENAI_API_KEY,
    CURATED_DB_PATH,
    OPS_DB_PATH,
    ANSWER_MODEL,
    VERIFY_MODEL,
    ESCALATE_MODEL,
    ANSWER_REASONING_EFFORT,
    CURATED_TIMEOUT_S,
    CHAT_WEB_TIMEOUT_S,
    ANSWER_TIMEOUT_S,
    VERIFY_TIMEOUT_S,
    load_allowlist_domains,
    ENVIRONMENT,
    normalize_question,
    LOG_LEVEL,
    CURATED_MAX_CHUNKS,
    RETRIEVAL_PLAN_TIMEOUT_S,
    WEB_DILUTION_MIN_CURATED_DENSITY,
    WEB_DILUTION_MAX_DROP,
    CHAT_EXA_BUDGET,
    LANGFUSE_SECRET_KEY,
    LANGFUSE_BASE_URL,
    LANGFUSE_ENABLED,
    MAX_PROVENANCE_CITATIONS,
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
from app.retrievers.web_search import web_evidence, get_web_api_key
from app.retrievers.web_rrf import fuse_web_rrf, BranchResult
from app.retrievers.reranker import rerank_chunks
from app.llm.openai_answer import generate_answer
from app.llm.openai_verify import verify_answer
from app.llm.chat_provenance import run_chat_provenance
from app.guardrails.validators import (
    validate_pack_nonempty,
    validate_citations,
    strip_urls,
)
from app.llm.cost_tracker import reset_tracker
from app.audit import log_run, build_metrics_json
from app.citation_utils import (
    render_citation_details,
    lint_grounding,
)
from app.main_shared import (
    _record_latency,
    _request_id_var,
    _rate_counters,
    _rate_lock,
    _job_manager,
)
from app.routers import (
    feedback,
    health,
    history,
    annotations,
    webhooks,
    admin,
    calibration,
    scenarios,
    export,
    objectives,
)
from app.middleware import prometheus_metrics_middleware, auth_and_rate_limit

logging.basicConfig(
    level=getattr(logging, LOG_LEVEL, logging.INFO),
    format="%(asctime)s %(levelname)s %(message)s",
)
logger = logging.getLogger(__name__)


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
    except (ImportError, ValueError, OSError, RuntimeError) as e:
        logger.warning("Langfuse init failed (non-fatal): %s", e)

    # ── Cost caps ──
    # These are hard stops (BudgetExceededError propagates to callers).
    # Defaults are 0 (disabled) so local dev isn't affected; prod sets them
    # via env vars. Log the effective configuration at startup so operators
    # can see the live limits without grepping env files.
    from app.config import (
        DAILY_COST_ALERT_USD,
        DAILY_COST_LIMIT_USD,
        REQUEST_COST_LIMIT_USD,
    )

    _caps = []
    if REQUEST_COST_LIMIT_USD > 0:
        _caps.append(f"per-request=${REQUEST_COST_LIMIT_USD:.2f}")
    if DAILY_COST_LIMIT_USD > 0:
        _caps.append(f"daily=${DAILY_COST_LIMIT_USD:.2f}")
    if DAILY_COST_ALERT_USD > 0:
        _caps.append(f"daily-alert=${DAILY_COST_ALERT_USD:.2f}")
    if _caps:
        logger.info("Cost caps active: %s", ", ".join(_caps))
    else:
        logger.info(
            "Cost caps: DISABLED (set REQUEST_COST_LIMIT_USD and "
            "DAILY_COST_LIMIT_USD for production)"
        )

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

    try:
        recovered_jobs = await _job_manager.recover_stale_jobs()
        if recovered_jobs:
            logger.warning("Recovered %d stale scenario job(s) on startup", recovered_jobs)
    except (sqlite3.Error, RuntimeError, OSError) as e:
        logger.warning("Stale job recovery failed (non-fatal): %s", e)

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

    def _warmup_faiss():
        try:
            import sqlite3 as _sq
            import app.retrievers.faiss_index as _warmup_fi

            _wcon = _sq.connect(CURATED_DB_PATH)
            _wcon.row_factory = None
            _warmup_fi._load_faiss_index(_wcon, CURATED_DB_PATH)
            _wcon.close()
            logger.info("FAISS index warmup complete")
        except (OSError, sqlite3.Error, RuntimeError, ValueError) as e:
            logger.warning("FAISS warmup failed (non-fatal): %s", e)

    threading.Thread(target=_warmup_faiss, daemon=True, name="faiss-warmup").start()

    # ── Background scheduler for RSS feed refresh ──
    from app.scheduler import start_scheduler, stop_scheduler

    start_scheduler()

    yield
    # ── Shutdown cleanup ──
    stop_scheduler()
    try:
        if _langfuse is not None:
            _langfuse.flush()
    except (OSError, RuntimeError, ValueError) as e:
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


# ── Cost cap exception handler ──
# Without this, a BudgetExceededError mid-request would bubble up as a 500.
# Return 429 (Too Many Requests) with a structured body so the caller can
# parse scope/spent/limit programmatically and back off cleanly. We log at
# WARNING (not ERROR) because this is an operational signal, not a bug.
from fastapi.responses import JSONResponse
from app.llm.cost_tracker import BudgetExceededError as _BudgetExceededError


@app.exception_handler(_BudgetExceededError)
async def _budget_exceeded_handler(request, exc: _BudgetExceededError):
    logger.warning(
        "Cost cap hit (scope=%s, spent=$%.4f, limit=$%.4f) on %s %s",
        exc.scope,
        exc.spent,
        exc.limit,
        request.method,
        request.url.path,
    )
    return JSONResponse(
        status_code=429,
        content={
            "error": "budget_exceeded",
            "scope": exc.scope,
            "spent_usd": round(exc.spent, 6),
            "limit_usd": round(exc.limit, 6),
            "message": str(exc),
        },
    )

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
    allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "x-api-key"],
)

# ── Prometheus /metrics endpoint ──
app.mount("/metrics", _make_metrics_app())

# ── Include extracted routers ──
app.include_router(health.router)
app.include_router(feedback.router)
app.include_router(history.router)
app.include_router(annotations.router)
app.include_router(webhooks.router)
app.include_router(admin.router)
app.include_router(calibration.router)
app.include_router(scenarios.router)
app.include_router(export.router)
app.include_router(objectives.router)

# ── Per-request context (imported from main_shared) ──


# ── Middleware (extracted to app/middleware.py) ──
app.middleware("http")(prometheus_metrics_middleware)
app.middleware("http")(auth_and_rate_limit)


class ChatRequest(BaseModel):
    question: str = Field(
        ..., min_length=1, max_length=10000, description="The legal question to answer"
    )
    use_web: bool = True
    country_filter: list[str] | None = Field(
        None,
        description="Optional country context for retrieval and reranking bias (e.g. ['US', 'Norway'])",
    )


@app.post("/chat")
@observe(name="chat-pipeline")
async def chat(req: ChatRequest):
    t_start = time.time()
    # Tag any retriever invoked during this request with path="chat"
    # so Prometheus rolls up correctly. Reset in the finally so the label
    # never leaks between requests on the same event-loop worker.
    from app.metrics import set_retrieval_path, reset_retrieval_path

    _path_token = set_retrieval_path("chat")
    try:
        return await _chat_inner(req, t_start)
    except HTTPException:
        raise  # Let FastAPI handle validation errors
    except Exception as e:
        logger.exception("Chat pipeline crashed: %s", e)
        total_ms = round((time.time() - t_start) * 1000)
        # In prod, return a stable error type but not the raw exception
        # string — it can carry file paths, DB paths, or other internal
        # state that shouldn't surface to callers. The full traceback
        # already went to the log via ``logger.exception``. A short
        # request_id (set by the auth/rate-limit middleware) lets ops
        # correlate a client report to the server log.
        diagnostics: dict = {
            "total_ms": total_ms,
            "error_type": type(e).__name__,
            "request_id": _request_id_var.get(""),
        }
        if not _is_production:
            diagnostics["error"] = str(e)[:200]
        return {
            "status": "error",
            "answer": "An internal error occurred while processing your question. Please try again.",
            "citations": [],
            "citation_details": [],
            "diagnostics": diagnostics,
        }
    finally:
        reset_retrieval_path(_path_token)


async def _chat_inner(req: ChatRequest, t_start: float):
    cost = reset_tracker()
    question = normalize_question(req.question)
    # Pydantic Field handles min_length/max_length, but normalization may empty it
    if not question:
        raise HTTPException(400, "Empty question.")

    logger.info(f"▶ CHAT  q={question[:80]}...  web={req.use_web}")

    allowlist = load_allowlist_domains()

    # ── Job 0: build retrieval plan (classification + routing, cached LLM call) ──
    t_ret = time.time()
    plan = None
    try:
        plan = await asyncio.wait_for(
            asyncio.to_thread(build_retrieval_plan, question, CURATED_MAX_CHUNKS),
            timeout=RETRIEVAL_PLAN_TIMEOUT_S,
        )
    except (asyncio.TimeoutError, RuntimeError, OSError) as e:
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

            # Legal queries need more budget for treaty text retrieval + enrichment
            _chat_query_type = None
            if plan is not None:
                _constraints = getattr(plan, "constraints", None)
                if isinstance(_constraints, dict):
                    _chat_query_type = _constraints.get("query_type")
            _chat_budget = (
                CHAT_EXA_BUDGET + 2
                if _chat_query_type == "legal_provision"
                else CHAT_EXA_BUDGET
            )
            exa_call_budget.set(_chat_budget)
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
    except (asyncio.TimeoutError, RuntimeError, OSError, sqlite3.Error) as e:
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
            if (
                curated_density >= WEB_DILUTION_MIN_CURATED_DENSITY
                and dilution > WEB_DILUTION_MAX_DROP
            ):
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
        except (asyncio.TimeoutError, RuntimeError, OSError) as e:
            logger.info(f"  ├ Web: failed ({e})")
    else:
        logger.info("  ├ Web: disabled")

    # ── Chunk quality filter — remove metadata, TOCs, garbled text ──
    try:
        from app.analysis.chunk_quality import filter_chunks

        pack.chunks, _quality_removed = filter_chunks(pack.chunks)
        if _quality_removed:
            pack.diagnostics["chunk_quality_removed"] = _quality_removed
    except Exception as e:
        logger.debug("Chunk quality filter failed (non-fatal): %s", e)

    # ── Auto web fallback — if curated too thin, enable web search ──
    if not req.use_web and len(pack.chunks) < 6 and get_web_api_key():
        logger.info(
            "  ├ Auto web fallback: curated only %d chunks, triggering web search",
            len(pack.chunks),
        )
        try:
            from app.retrievers.exa_web import (
                exa_call_budget,
                exa_circuit_open,
                _consecutive_429s,
            )

            exa_call_budget.set(CHAT_EXA_BUDGET)
            exa_circuit_open.set(False)
            _consecutive_429s.set(0)

            from app.retrievers.chat_query_builder import build_chat_queries

            _fb_query_type, _fb_queries, _fb_recency = build_chat_queries(
                question,
                country_filter=req.country_filter,
            )
            if _fb_queries:
                _fb_pack = await asyncio.wait_for(
                    web_evidence(
                        _fb_queries[0],
                        load_allowlist_domains(),
                        get_web_api_key(),
                        max_results=8,
                        keep_top_n=5,
                        enable_highlights=True,
                        query_type=_fb_query_type,
                    ),
                    timeout=CHAT_WEB_TIMEOUT_S,
                )
                if _fb_pack and _fb_pack.chunks:
                    pack = merge_packs(pack, _fb_pack)
                    pack.diagnostics["auto_web_fallback"] = True
                    pack.diagnostics["auto_web_chunks"] = len(_fb_pack.chunks)
                    # Prometheus rescue signal — complements the inline
                    # ``auto_web_fallback`` diagnostic so dashboards can
                    # alert on fallback rate without re-parsing responses.
                    from app.metrics import record_rescue as _record_rescue_fb

                    _record_rescue_fb("web_fallback")
                    logger.info(
                        f"  ├ Auto web fallback: +{len(_fb_pack.chunks)} chunks"
                    )
        except Exception as e:
            logger.info(f"  ├ Auto web fallback: failed ({e})")

    # Hard rule: no evidence → no answer
    try:
        validate_pack_nonempty(pack)
    except (ValueError, RuntimeError):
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
    except (asyncio.TimeoutError, RuntimeError, OSError) as e:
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
                                reasoning={"effort": "low"},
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
                    except (
                        asyncio.TimeoutError,
                        RuntimeError,
                        OSError,
                        json.JSONDecodeError,
                    ) as e:
                        logger.warning(f"  ├ Conflict sniff failed: {e}")
                        return {"conflict_detected": False, "conflicts": []}

                conflict_sniff_task = asyncio.create_task(
                    asyncio.wait_for(_sniff_conflicts(), timeout=8.0)
                )
    except (RuntimeError, KeyError, TypeError) as e:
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
    except (asyncio.TimeoutError, RuntimeError, OSError) as e:
        logger.warning(f"  ├ Reranker failed/timed out: {e} — using original order")

    # Record the total retrieval window (curated + web + rerank) so the
    # dashboards can show end-to-end retrieval latency per request path.
    # Individual lanes are already instrumented; this gives the roll-up.
    from app.metrics import record_retrieval as _record_retrieval

    _record_retrieval(
        "total",
        time.time() - t_ret,
        pack=pack,
        status="ok" if pack and pack.chunks else "degraded",
    )

    # ── Collect conflict sniff result (launched in parallel with reranking) ──
    if conflict_sniff_task:
        try:
            conflict_result = await conflict_sniff_task
            pack.diagnostics["conflict_sniff"] = conflict_result
            if conflict_result.get("conflict_detected"):
                logger.info(
                    f"  ├ Conflict detected: {len(conflict_result.get('conflicts', []))} contradictions"
                )
        except (asyncio.TimeoutError, RuntimeError, OSError) as e:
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
            # Corrective retrieval for legal queries with insufficient anchors
            _corrective_hint = _lag.get("corrective_hint", "treaty article provisions")
            try:
                _corrective_pack = await asyncio.wait_for(
                    asyncio.to_thread(
                        curated_retrieve,
                        CURATED_DB_PATH,
                        f"{question} {_corrective_hint}",
                        6,
                        req.country_filter or None,
                    ),
                    timeout=CURATED_TIMEOUT_S,
                )
                if _corrective_pack.chunks:
                    pack = merge_packs(pack, _corrective_pack)
                    logger.info(
                        f"  ├ Legal anchor corrective: {len(_corrective_pack.chunks)} chunks"
                    )
            except (asyncio.TimeoutError, RuntimeError, OSError) as e:
                logger.info(f"  ├ Legal anchor corrective: skipped ({e})")

    # ── Policy attribution gate (evidence quality signal) ──
    _chat_policy_attribution = {}
    try:
        from app.guardrails.policy_attribution_gate import (
            evaluate_policy_attribution_batch,
        )

        # Extract countries from the question or retrieval plan
        _chat_countries = []
        if plan and hasattr(plan, "constraints"):
            _chat_countries = list(plan.constraints.get("actors") or [])
        if not _chat_countries:
            from app.retrievers.country_normalization import extract_countries

            _chat_countries = extract_countries(question)

        if _chat_countries:
            _chat_policy_attribution = {
                c: {"level": r.level.value, "signals": r.signals}
                for c, r in evaluate_policy_attribution_batch(
                    _chat_countries, pack.sources
                ).items()
            }
            pack.diagnostics["policy_attribution"] = _chat_policy_attribution
    except Exception as e:
        logger.debug("Policy attribution failed (non-fatal): %s", e)

    # ── Confidence decomposition (evidence quality signal) ──
    _chat_confidence = None
    try:
        from app.analysis.abstention import compute_confidence_decomposition

        # Build evidence quality from retrieval diagnostics
        _rq = pack.diagnostics.get("retrieval_quality", {})
        _ev_quality = {}
        if _rq:
            _ev_quality = {
                "authority_density": _rq.get("authority_density", 0),
                "source_diversity": _rq.get("source_diversity", 0),
                "ndcg_proxy": _rq.get("ndcg_10", 0),
            }
        # Map chat diagnostics to fields expected by confidence decomposition
        # so the retrieval dimension isn't always 0.1
        pack.diagnostics.setdefault(
            "total_chunks_after_rrf",
            pack.diagnostics.get("curated_final", len(pack.chunks)),
        )
        if not pack.diagnostics.get("evidence_pre_gate"):
            # Synthesize a gate-like signal from retrieval quality metrics
            _gate_proxy = min(1.0, len(pack.chunks) / 12.0) * 0.5  # chunk sufficiency
            pack.diagnostics["evidence_pre_gate"] = {
                "score": _gate_proxy,
                "agreement_blended": _rq.get("authority_density", 0.3) if _rq else 0.3,
            }
        # Build policy attribution results from our gate
        _pa_for_conf = {}
        if _chat_policy_attribution:
            from app.guardrails.policy_attribution_gate import (
                PolicyAttributionLevel,
                PolicyAttributionResult,
            )

            for c, info in _chat_policy_attribution.items():
                try:
                    _pa_for_conf[c] = PolicyAttributionResult(
                        country=c,
                        level=PolicyAttributionLevel(info["level"]),
                        signals=info.get("signals", {}),
                    )
                except (ValueError, KeyError):
                    pass

        _chat_confidence = compute_confidence_decomposition(
            pack_diagnostics=pack.diagnostics,
            policy_attribution_results=_pa_for_conf,
            evidence_quality=_ev_quality,
            temporal_data={
                "staleness_warnings": pack.diagnostics.get("staleness_warnings", []),
                "recency_score": pack.diagnostics.get("recency_score"),
            },
        )
        pack.diagnostics["confidence_decomposition"] = _chat_confidence.to_dict()
    except Exception as e:
        logger.debug("Confidence decomposition failed (non-fatal): %s", e)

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
    except (RuntimeError, OSError, ValueError) as e:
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
    _orig_citations = list(draft.get("citations") or [])
    try:
        validate_citations(draft, pack)
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        logger.warning(f"  ├ Citation validation failed: {e}")
        draft["citations"] = [
            c for c in _orig_citations if c in {s.source_id for s in pack.sources}
        ]

    # Hallucination signal: when the LLM cited many sources but most were not
    # in the pack, the answer is grounded in fabricated IDs even if a couple
    # survived filtering. Log it and downgrade an "ok" verdict so the user
    # sees the weakened confidence rather than a confident answer built on
    # mostly-invalid citations.
    _orig_n = len(_orig_citations)
    _kept_n = len(draft.get("citations") or [])
    if _orig_n >= 3 and _kept_n < _orig_n:
        _dropped = _orig_n - _kept_n
        _drop_ratio = _dropped / _orig_n
        if _drop_ratio > 0.20:
            logger.warning(
                "  ├ Citation hallucination: dropped %d/%d citations (%.0f%%)",
                _dropped,
                _orig_n,
                _drop_ratio * 100,
            )
            if draft.get("status") == "ok":
                draft["status"] = "insufficient_evidence"
                logger.warning(
                    "  ├ Downgraded status to insufficient_evidence (citation hallucination)"
                )

    # Hard rule: status=ok requires at least one valid citation
    if draft.get("status") == "ok" and not draft.get("citations"):
        draft["status"] = "insufficient_evidence"
        logger.warning(
            "  ├ Downgraded status to insufficient_evidence (no valid citations)"
        )

    # ── Partial answer recovery ──
    # When the LLM says insufficient_evidence but wrote a substantive answer
    # with citations, upgrade to "partial" so the user sees the content
    # instead of a generic refusal. The LLM is saying "I can't fully answer
    # this but here's what I found" — that's useful, not insufficient.
    _REFUSAL_MARKERS = [
        "i don't have enough",
        "no evidence",
        "cannot answer",
        "unable to answer",
        "no relevant information",
        "no source support",
    ]
    if (
        draft.get("status") == "insufficient_evidence"
        and draft.get("citations")
        and len(draft.get("citations", [])) >= 2
        and len(draft.get("answer", "")) >= 200
        and not any(
            m in draft.get("answer", "").lower()[:100] for m in _REFUSAL_MARKERS
        )
    ):
        logger.info(
            "  ├ Partial answer recovery: LLM wrote %d-char answer with %d citations "
            "but said insufficient — upgrading to 'partial'",
            len(draft["answer"]),
            len(draft["citations"]),
        )
        draft["status"] = "partial"
        # Prepend caveat so user knows this is a partial answer
        _original_answer = draft["answer"]
        if (
            "does not" in _original_answer[:200].lower()
            or "not address" in _original_answer[:200].lower()
        ):
            # LLM already stated the limitation — don't double-caveat
            pass
        else:
            draft["answer"] = (
                "Note: The available evidence partially addresses this question. "
                + _original_answer
            )

    # ── Answer length guardrail — status=ok answers must be substantive ──
    if draft.get("status") == "ok" and len(draft.get("answer", "")) < 200:
        logger.warning(
            "  ├ Answer too short (%d chars) for status=ok — downgrading",
            len(draft.get("answer", "")),
        )
        draft["status"] = "insufficient_evidence"

    # ── Source freshness signal ──
    _freshness_signal = None
    try:
        _staleness = pack.diagnostics.get("staleness_warnings", [])
        _total_src = len(pack.sources)
        _recent = _total_src - len(_staleness)
        if _total_src > 0:
            _freshness_signal = {
                "recent_sources": _recent,
                "total_sources": _total_src,
                "freshness_pct": round(_recent / _total_src * 100),
                "note": (
                    f"{_recent}/{_total_src} sources from recent years"
                    + (f" ({len(_staleness)} may be outdated)" if _staleness else "")
                ),
            }
    except (AttributeError, TypeError, KeyError, ZeroDivisionError) as exc:
        logger.debug("freshness signal skipped: %s", exc)

    # ── Comparison balance check ──
    _comparison_balance = None
    _query_type_for_balance = pack.diagnostics.get("query_type")
    if _query_type_for_balance == "comparison" and draft.get("status") in (
        "ok",
        "partial",
    ):
        try:
            from app.analysis.comparison_balance import check_comparison_balance
            from app.retrievers.country_normalization import extract_countries

            _entities = extract_countries(question)
            if len(_entities) >= 2:
                _comparison_balance = check_comparison_balance(
                    draft.get("answer", ""),
                    _entities,
                )
                if not _comparison_balance["balanced"]:
                    logger.info(
                        "  ├ Comparison imbalance: %s", _comparison_balance["issues"]
                    )
        except Exception as e:
            logger.debug("Comparison balance check failed: %s", e)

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
                    except (ValueError, KeyError, TypeError, AttributeError):
                        draft["citations"] = [
                            c
                            for c in (draft.get("citations") or [])
                            if c in {s.source_id for s in pack.sources}
                        ]
                    if draft.get("status") == "ok" and not draft.get("citations"):
                        draft["status"] = "insufficient_evidence"
                    lint_result = lint_grounding(draft, pack)
                    logger.info(f"  ├ Retry lint: passed={lint_result['passed']}")
                except (asyncio.TimeoutError, RuntimeError, OSError, ValueError) as e:
                    logger.warning(f"  ├ Grounding retry failed: {e}")

    # ── Job 3b: Verifier LLM (skip for non-ok answers — saves ~40% of verify costs) ──
    t_ver = time.time()
    if draft.get("status") == "ok":
        try:
            verdict = await asyncio.wait_for(
                verify_answer(OPENAI_API_KEY, VERIFY_MODEL, draft, pack),
                timeout=VERIFY_TIMEOUT_S,
            )
        except (asyncio.TimeoutError, RuntimeError, OSError, json.JSONDecodeError) as e:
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
                    # Re-answer with enriched evidence + verifier feedback
                    _verifier_issues = "\n".join(
                        f"- {i.get('description', str(i))}"
                        for i in verdict.get("issues", [])
                        if isinstance(i, dict) and i.get("severity") == "HIGH"
                    )
                    try:
                        draft = await asyncio.wait_for(
                            generate_answer(
                                OPENAI_API_KEY,
                                ANSWER_MODEL,
                                question,
                                pack,
                                reasoning_effort=ANSWER_REASONING_EFFORT,
                                verifier_feedback=_verifier_issues or None,
                            ),
                            timeout=ANSWER_TIMEOUT_S,
                        )
                        answer_text, had_urls = strip_urls(draft.get("answer", ""))
                        if had_urls:
                            draft["answer"] = answer_text
                        try:
                            validate_citations(draft, pack)
                        except (ValueError, KeyError, TypeError, AttributeError):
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
                    except (
                        asyncio.TimeoutError,
                        RuntimeError,
                        OSError,
                        ValueError,
                    ) as e:
                        logger.warning(f"  ├ Evidence rescue re-answer failed: {e}")
            except (asyncio.TimeoutError, RuntimeError, OSError, sqlite3.Error) as e:
                logger.warning(f"  ├ Evidence rescue retrieval failed: {e}")

    # Escalate only when verifier finds HIGH severity issues (after rescue attempt)
    should_escalate = not verdict.get("ok", False) and _has_high_severity(verdict)
    if should_escalate:
        from app.metrics import record_rescue as _record_rescue_chat

        _record_rescue_chat("verifier")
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
        except (asyncio.TimeoutError, RuntimeError, OSError, ValueError) as e:
            logger.warning(f"  ├ Escalation LLM failed: {e} — keeping original draft")
            should_escalate = False

        if should_escalate:
            answer_text, had_urls = strip_urls(draft.get("answer", ""))
            if had_urls:
                draft["answer"] = answer_text
                logger.warning("  ├ Stripped fabricated URLs from escalated answer")
            try:
                validate_citations(draft, pack)
            except (ValueError, KeyError, TypeError, AttributeError) as e:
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
            except (
                asyncio.TimeoutError,
                RuntimeError,
                OSError,
                json.JSONDecodeError,
            ) as e:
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

    # Build preliminary reasoning trace for audit persistence
    _audit_reasoning = []
    if draft.get("_reasoning"):
        _audit_reasoning.append(
            {"stage": "Answer Generation", "thoughts": list(draft["_reasoning"])}
        )
    if verdict.get("_reasoning"):
        _audit_reasoning.append(
            {"stage": "Verification", "thoughts": list(verdict["_reasoning"])}
        )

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
        reasoning_trace=_audit_reasoning if _audit_reasoning else None,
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
    provenance_cited_ids = cited_ids[:MAX_PROVENANCE_CITATIONS]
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
        except (RuntimeError, OSError, ValueError) as e:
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

    # Lift internal-only diagnostic flags out of draft so they surface in
    # ``diagnostics`` under stable names instead of leaking as ``_parse_error``.
    _answer_parse_error = bool(draft.pop("_parse_error", False))
    _answer_stop_reason = draft.pop("_stop_reason", None)
    if _answer_parse_error:
        from app.metrics import record_citation_failure as _record_cf_chat

        _record_cf_chat("parse_error")

    # ── Reproducibility manifest (chat path) ────────────────────────
    # Mirrors the scenario pipeline's ``run_manifest``: pins prompt +
    # schema versions, retrieval plan, evidence counts, verifier verdict
    # and cost slice so a user-reported regression can be traced to a
    # specific prompt/schema/corpus state. Additive — old clients that
    # don't read ``run_manifest`` are unaffected.
    try:
        from app.scenario_pipeline import _GIT_SHA as _CHAT_GIT_SHA
        from app.pipeline.response import build_chat_manifest

        _chat_manifest = build_chat_manifest(
            pack,
            request_id=_request_id_var.get(""),
            git_sha=_CHAT_GIT_SHA,
            answer_model=ANSWER_MODEL,
            verify_model=VERIFY_MODEL,
            escalate_model=ESCALATE_MODEL,
            db_path=str(CURATED_DB_PATH),
            verify_ok=verdict.get("ok") if isinstance(verdict, dict) else None,
            escalated=bool(should_escalate),
            cost_summary=cost_info,
            answer_parse_error=_answer_parse_error,
        )
    except Exception as _mf_exc:  # defensive — manifest must never break chat
        logger.debug("chat manifest skipped: %s", _mf_exc)
        _chat_manifest = None

    chat_response = {
        **draft,
        "citation_details": render_citation_details(pack, cited_ids),
        "claim_groundings": provenance_result.get("claim_groundings", []),
        "grounding_summary": provenance_result.get("grounding_summary"),
        "policy_attribution": _chat_policy_attribution or None,
        "confidence_decomposition": (
            _chat_confidence.to_dict() if _chat_confidence else None
        ),
        "source_freshness": _freshness_signal,
        "comparison_balance": _comparison_balance,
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
            "answer_parse_error": _answer_parse_error,
            "answer_stop_reason": _answer_stop_reason,
            "total_ms": total_ms,
            "latency_percentiles": latency_stats,
            "cost": cost_info,
            "request_id": _request_id_var.get(""),
        },
    }
    if _chat_manifest is not None:
        chat_response["run_manifest"] = _chat_manifest

    return chat_response


# ── Scenario + job endpoints moved to app/routers/scenarios.py ──


# ═══════════════════════════════════════════════════════════════════════
#  LIFECYCLE EVENTS — lifespan is defined above and passed to FastAPI()
# ═══════════════════════════════════════════════════════════════════════
