import asyncio
import hmac
import os
import logging
import threading
import time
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
    CACHE_ENTRIES,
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
    EVALUATOR_MODEL,
    COMPOSER_MODEL,
    ANSWER_REASONING_EFFORT,
    CURATED_TIMEOUT_S,
    WEB_TIMEOUT_S,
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
    LANGFUSE_PUBLIC_KEY,
    LANGFUSE_BASE_URL,
    LANGFUSE_ENABLED,
    DEMO_MODE,
)
from app.retrievers.web_search import get_provider_name
from app.llm.scenario_parser import parse_scenario
from app.llm.cost_tracker import reset_tracker
from app.text_utils import sanitize_text, safe_truncate
from app.checkpoint import cleanup_old_checkpoints
import app.response_cache as response_cache

logging.basicConfig(level=getattr(logging, LOG_LEVEL, logging.INFO), format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger(__name__)


# ── Shared state (extracted to main_shared to avoid circular imports) ──
from app.main_shared import (
    _latency_buffer,
    _latency_lock,
    _LATENCY_BUFFER_SIZE,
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
            "OPENAI_API_KEY is required for the web server. " "Set OPENAI_API_KEY env var before starting."
        )

    # ── Langfuse LLM observability ──
    _langfuse = None
    try:
        if LANGFUSE_ENABLED and LANGFUSE_SECRET_KEY:
            from langfuse import Langfuse

            _langfuse = Langfuse()
            logger.info("Langfuse observability initialized (host=%s)", LANGFUSE_BASE_URL)
        else:
            logger.info("Langfuse disabled (no keys configured)")
    except Exception as e:
        logger.warning("Langfuse init failed (non-fatal): %s", e)

    # ── Initialize DB kind registry (curated vs ops boundary) ──
    from app.db_pool import init_db_kinds

    init_db_kinds(curated_path=CURATED_DB_PATH, ops_path=OPS_DB_PATH)
    # Auto-create ops.db if it doesn't exist (history/annotations/audit/webhooks)
    if not os.path.exists(OPS_DB_PATH):
        import sqlite3 as _sqlite3

        _ops_con = _sqlite3.connect(OPS_DB_PATH)
        _ops_con.execute("PRAGMA journal_mode=WAL")
        _ops_con.close()
        logger.info("Created ops.db at %s", OPS_DB_PATH)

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
    if o.strip() and (o.strip().startswith("http://") or o.strip().startswith("https://"))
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
                content={"detail": "Invalid or missing API key. Set x-api-key header.", "request_id": req_id},
            )

    # Rate limiting (per IP, sliding window) — thread-safe with lock
    client_ip = request.client.host if request.client else "unknown"
    now = time.time()
    window = 60.0  # 1 minute
    with _rate_lock:
        if client_ip not in _rate_counters:
            _rate_counters[client_ip] = []
        # Prune old timestamps for this IP only
        _rate_counters[client_ip] = [t for t in _rate_counters[client_ip] if now - t < window]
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
            stale = [ip for ip, ts in _rate_counters.items() if not ts or (now - ts[-1]) > prune_threshold]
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
    """Redirect to API docs — the Next.js frontend runs on its own port."""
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
    info = {"status": "healthy", "answer_model": ANSWER_MODEL, "verify_model": VERIFY_MODEL, "demo_mode": DEMO_MODE}

    # Basic API key format check (no API call — just validates presence and prefix)
    if OPENAI_API_KEY and OPENAI_API_KEY.startswith("sk-"):
        info["openai_key"] = "configured"
    else:
        info["openai_key"] = "missing_or_invalid"
        info["status"] = "degraded"

    info["web_search_provider"] = get_provider_name()
    info["exa_key"] = "configured" if EXA_API_KEY and len(EXA_API_KEY) > 10 else "missing_or_invalid"

    def _health_db_stats() -> dict:
        """Sync helper — runs in thread pool via asyncio.to_thread()."""
        from app.db_pool import get_connection

        stats: dict = {}
        con = get_connection(CURATED_DB_PATH)
        stats["curated_chunks"] = con.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
        stats["curated_sources"] = con.execute("SELECT COUNT(*) FROM sources").fetchone()[0]
        try:
            stats["objectives"] = con.execute("SELECT COUNT(*) FROM objectives").fetchone()[0]
            stats["relationships"] = con.execute("SELECT COUNT(*) FROM relationships").fetchone()[0]
        except Exception as e:
            logger.warning("Health: objectives/relationships table missing: %s", e)
            stats["objectives"] = 0
            stats["relationships"] = 0
        try:
            stats["embeddings"] = con.execute("SELECT COUNT(*) FROM chunk_embeddings").fetchone()[0]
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
    question: str = Field(..., min_length=1, max_length=10000, description="The legal question to answer")
    use_web: bool = True
    country_filter: list[str] | None = Field(
        None, description="Optional country context for retrieval and reranking bias (e.g. ['US', 'Norway'])"
    )

# Backward-compat re-exports (moved to app.chat_service)
from app.chat_service import render_citation_details, lint_grounding  # noqa: F401


@app.post("/chat")
@observe(name="chat-pipeline")
async def chat(req: ChatRequest):
    """Thin HTTP adapter — delegates to chat_service.run_chat()."""
    from app.chat_service import run_chat

    _prune_sessions()
    question = normalize_question(req.question)
    if not question:
        raise HTTPException(400, "Empty question.")

    try:
        return await run_chat(question, use_web=req.use_web, country_filter=req.country_filter or None)
    except asyncio.TimeoutError:
        raise HTTPException(504, "Chat pipeline timed out. Please try again.")
    except Exception as e:
        logger.error(f"Chat pipeline error: {type(e).__name__}: {e}", exc_info=True)
        raise HTTPException(500, "Answer generation failed. Please try again.")





# ═══════════════════════════════════════════════════════════════════════
#  SCENARIO ANALYSIS — HUMAN-IN-THE-LOOP (2-phase flow)
# ═══════════════════════════════════════════════════════════════════════

# ── Session store for intermediate parse results (TTL = 10 min) ──
_SESSION_TTL = 600  # seconds
_MAX_SESSIONS = 200  # prevent unbounded memory growth
_scenario_sessions: dict[str, dict] = {}
_session_lock = threading.Lock()


def _prune_sessions():
    """Remove expired sessions, enforce max session limit, and clean stale checkpoints."""
    now = time.time()
    with _session_lock:
        expired = [sid for sid, s in _scenario_sessions.items() if now - s["created_at"] > _SESSION_TTL]
        for sid in expired:
            del _scenario_sessions[sid]
        # If still over limit, evict oldest sessions
        if len(_scenario_sessions) > _MAX_SESSIONS:
            sorted_sessions = sorted(_scenario_sessions.items(), key=lambda x: x[1]["created_at"])
            excess = len(_scenario_sessions) - _MAX_SESSIONS
            for sid, _ in sorted_sessions[:excess]:
                del _scenario_sessions[sid]
    # Also clean up orphaned checkpoints from crashed runs
    try:
        cleanup_old_checkpoints()
    except Exception as e:
        logger.debug("Checkpoint cleanup failed (non-fatal): %s", e)


class ScenarioRequest(BaseModel):
    scenario_text: str = Field(..., min_length=1, max_length=10000, description="The scenario to analyze")
    use_web: bool = True
    include_evidence: bool = False


class ScenarioParseRequest(BaseModel):
    scenario_text: str = Field(..., min_length=1, max_length=10000, description="The scenario to parse")


class ScenarioConfirmRequest(BaseModel):
    session_id: str = Field(..., description="Session ID from /scenario/parse")
    countries: list[str] = Field(..., min_length=1, description="Confirmed/edited list of countries to evaluate")
    actions: list[dict] = Field(..., description="Confirmed/edited list of actions")
    scenario_summary: str = Field("", max_length=10000, description="Optionally edited scenario summary")
    use_web: bool = True
    include_evidence: bool = False
    risk_profile: str = Field("balanced", description="Risk tolerance preset: conservative, balanced, or aggressive")


# ── Phase 1: Parse scenario and return for human review ──
@app.post("/scenario/parse")
@observe(name="scenario-parse")
async def scenario_parse(req: ScenarioParseRequest):
    """Parse scenario into actions + countries — fast (~3s). Returns session_id for /scenario/confirm."""
    _prune_sessions()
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
            timeout=SCENARIO_TIMEOUT_S * 0.25,  # parsing should be fast relative to full pipeline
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
    logger.info(f"  ├ Parsed: {len(actions)} actions, {len(countries)} countries  ({parse_ms}ms)")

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

    _prune_sessions()

    with _session_lock:
        session = _scenario_sessions.get(req.session_id)
    if not session:
        raise HTTPException(404, "Session expired or not found. Please re-parse the scenario.")

    scenario_text = session["scenario_text"]
    scenario_summary = req.scenario_summary.strip() if req.scenario_summary.strip() else session["scenario_summary"]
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
                "Demo mode: this scenario is not cached. " "Please use one of the pre-loaded example scenarios.",
            )

    run_id = uuid.uuid4().hex[:16]

    # Web retrieval kill switch
    from app.config import WEB_RETRIEVAL_ENABLED

    _use_web = req.use_web if WEB_RETRIEVAL_ENABLED else False

    logger.info(f"▶ SCENARIO CONFIRM  run={run_id}  countries={countries}  actions={len(actions)}  web={_use_web}")

    try:
        response = await asyncio.wait_for(
            run_scenario_pipeline(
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
            ),
            timeout=SCENARIO_TIMEOUT_S,
        )
    except asyncio.TimeoutError:
        logger.error("Scenario pipeline timed out after %.0fs  run=%s", SCENARIO_TIMEOUT_S, run_id)
        raise HTTPException(504, f"Analysis timed out after {int(SCENARIO_TIMEOUT_S)}s. Please try a simpler scenario.")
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
        {"source_id": r["source_id"], "title": r["title"], "url": r["canonical_url"], "tier": r["tier"]} for r in rows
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
            timeout=SCENARIO_TIMEOUT_S * 0.25,  # parsing should be fast relative to full pipeline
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
                        if _re_country.search(r"\b" + _re_country.escape(_pat) + r"\b", _val.lower()):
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
                if any(_re_country.search(r"\b" + _re_country.escape(_p) + r"\b", _text_head) for _p in _c_patterns):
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
                if _re_country.search(r"\b" + _re_country.escape(_pat) + r"\b", _text_lower):
                    countries.append(_vc)
                    break
            if len(countries) >= 4:
                break

    logger.info(
        f"  ├ Parsed: {len(actions)} actions, {len(countries)} countries (pruned from {len(raw_countries)})  ({time.time()-t_parse:.2f}s)"
    )

    if not countries:
        countries = ["US", "Russia", "Norway"]

    # ── Web retrieval kill switch ──
    from app.config import WEB_RETRIEVAL_ENABLED

    _use_web = req.use_web if WEB_RETRIEVAL_ENABLED else False

    # ── Stage 0: Check response cache (after parsing so countries are known for cache key) ──
    cached = response_cache.get(scenario_text, countries, _use_web)
    if cached:
        logger.info(f"  └ Cache HIT — returning cached result  ({round((time.time()-t_start)*1000)}ms)")
        cached["diagnostics"]["cached"] = True
        cached["diagnostics"]["total_ms"] = round((time.time() - t_start) * 1000)
        return cached

    run_id = uuid.uuid4().hex[:16]
    parser_reasoning = parsed.get("_reasoning", [])
    parse_ms = round((time.time() - t_parse) * 1000)

    from app.scenario_pipeline import run_scenario_pipeline

    response = await run_scenario_pipeline(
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
    return response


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

from app.job_manager import JobManager, _ensure_stage_results_column

_job_manager = JobManager()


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
        raise HTTPException(409, f"Job {job_id} is not in a retriable state (must be 'failed')")

    new_job_id, _ = result
    return {"job_id": new_job_id, "retried_from": job_id, "status": "pending"}


# ── Data status endpoint moved to app/routers/admin.py ──


# ═══════════════════════════════════════════════════════════════════════
#  LIFECYCLE EVENTS — lifespan is defined above and passed to FastAPI()
# ═══════════════════════════════════════════════════════════════════════
