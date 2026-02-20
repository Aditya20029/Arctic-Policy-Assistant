import asyncio
import hmac
import os
import re
import sqlite3
import logging
import threading
import time
from collections import defaultdict
from contextlib import asynccontextmanager

import uuid
import contextvars

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.config import (
    OPENAI_API_KEY, TAVILY_API_KEY, CURATED_DB_PATH,
    ANSWER_MODEL, VERIFY_MODEL, ESCALATE_MODEL,
    PARSER_MODEL, EVALUATOR_MODEL, COMPOSER_MODEL,
    ANSWER_REASONING_EFFORT, COMPOSER_REASONING_EFFORT,
    CURATED_TIMEOUT_S, WEB_TIMEOUT_S, ANSWER_TIMEOUT_S, VERIFY_TIMEOUT_S, SCENARIO_TIMEOUT_S,
    load_allowlist_domains, API_KEY, RATE_LIMIT_PER_MINUTE, ENVIRONMENT,
    VALID_COUNTRIES, normalize_country, normalize_question,
    RERANK_ENABLED, EVAL_BATCH_SIZE, LOG_LEVEL,
    CURATED_MAX_CHUNKS, SCENARIO_MAX_CHUNKS, MAX_OBJ_PER_COUNTRY, MIN_CONFIDENCE, MAX_WEB_QUERIES,
)
from app.evidence import EvidencePack, merge_packs
from app.retrievers.curated_sqlite import curated_retrieve
from app.retrievers.tavily_web import tavily_web_evidence
from app.retrievers.multi_query_web import multi_query_web_search
from app.retrievers.reranker import rerank_chunks
from app.llm.openai_answer import generate_answer
from app.llm.openai_verify import verify_answer
from app.llm.scenario_parser import parse_scenario
from app.llm.objective_evaluator import evaluate_objectives
from app.llm.report_composer import compose_report
from app.retrievers.objectives_sqlite import retrieve_objectives
from app.retrievers.relationships import get_allies_opponents, get_relationship_queries
from app.guardrails.validators import (
    validate_pack_nonempty,
    validate_no_urls,
    validate_citations,
    strip_urls,
)
from app.analysis.risk_scoring import compute_risk
from app.analysis.conflict_detection import detect_cross_country_conflicts, detect_policy_gaps
from app.llm.cost_tracker import reset_tracker
from app.audit import log_run
from app.retrievers.objective_web_search import objective_aware_web_search
from app.llm.evidence_summarizer import summarize_evidence_for_country
from app.retrievers.source_quality import boost_evidence_by_source_quality
from app.text_utils import sanitize_text, sanitize_chunk, safe_truncate
from app.checkpoint import save_checkpoint, load_checkpoint, delete_checkpoint, cleanup_old_checkpoints
import app.response_cache as response_cache

logging.basicConfig(level=getattr(logging, LOG_LEVEL, logging.INFO), format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger(__name__)


# ── Lifespan (must be defined before FastAPI() constructor) ──
@asynccontextmanager
async def lifespan(app):
    """Startup and shutdown lifecycle for the FastAPI app."""
    logger.info("JAG Arctic Legal Intelligence starting up (answer_model=%s, verify_model=%s, rerank=%s)",
                ANSWER_MODEL, VERIFY_MODEL, RERANK_ENABLED)
    yield
    # ── Shutdown cleanup ──
    from app.retrievers.curated_sqlite import _faiss_lock
    with _faiss_lock:
        import app.retrievers.curated_sqlite as _csr
        _csr._faiss_index = None
        _csr._faiss_chunk_ids = []
        _csr._faiss_cache_key = ""
    from app.retrievers.curated_sqlite import _embedding_cache, _embedding_cache_lock
    with _embedding_cache_lock:
        _embedding_cache.clear()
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
_cors_origins = os.getenv("CORS_ORIGINS", "http://localhost:8000,http://127.0.0.1:8000")
_cors_origin_list = [o.strip() for o in _cors_origins.split(",") if o.strip()]

app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origin_list,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Content-Type", "x-api-key"],
)

# ── Per-request context ──
_request_id_var: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="")

# ── Auth + Rate Limiting Middleware ──
_rate_counters: dict[str, list[float]] = {}  # IP -> list of request timestamps
_rate_lock = threading.Lock()  # Protects _rate_counters from concurrent access


@app.middleware("http")
async def auth_and_rate_limit(request: Request, call_next):
    # Assign a unique request ID for correlated logging
    req_id = uuid.uuid4().hex[:12]
    _request_id_var.set(req_id)

    path = request.url.path

    # Skip auth/rate-limit for health, static, docs, dashboard, and CORS preflight
    if path in ("/", "/health", "/docs", "/openapi.json", "/redoc") or path.startswith("/static"):
        return await call_next(request)
    if request.method == "OPTIONS":
        return await call_next(request)

    # API Key auth (if API_KEY is set)
    # Security: only accept API key via header, never via query param (URL-leaked in logs/referrers)
    if API_KEY:
        provided = request.headers.get("x-api-key", "")
        if not provided or not hmac.compare_digest(provided, API_KEY):
            return JSONResponse(status_code=401, content={"detail": "Invalid or missing API key. Set x-api-key header.", "request_id": req_id})

    # Rate limiting (per IP, sliding window) — thread-safe with lock
    client_ip = request.client.host if request.client else "unknown"
    now = time.time()
    window = 60.0  # 1 minute
    should_prune = False
    with _rate_lock:
        if client_ip not in _rate_counters:
            _rate_counters[client_ip] = []
        # Prune old timestamps for this IP only
        _rate_counters[client_ip] = [t for t in _rate_counters[client_ip] if now - t < window]
        if len(_rate_counters[client_ip]) >= RATE_LIMIT_PER_MINUTE:
            return JSONResponse(status_code=429, content={"detail": f"Rate limit exceeded ({RATE_LIMIT_PER_MINUTE}/min). Try again shortly.", "request_id": req_id})
        _rate_counters[client_ip].append(now)
        should_prune = len(_rate_counters) > 50

    # Prune stale IPs outside the hot path (separate lock acquisition)
    if should_prune:
        with _rate_lock:
            prune_threshold = window * 5  # 5 minutes idle = prune
            stale = [ip for ip, ts in _rate_counters.items() if not ts or (now - max(ts)) > prune_threshold]
            for ip in stale:
                del _rate_counters[ip]

    response = await call_next(request)
    response.headers["X-Request-ID"] = req_id
    return response


# ── Serve frontend ──
_STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")


@app.get("/", response_class=HTMLResponse)
async def dashboard():
    index = os.path.join(_STATIC_DIR, "index.html")
    with open(index, "r", encoding="utf-8") as f:
        return HTMLResponse(content=f.read())


@app.get("/health")
async def health():
    info = {"status": "healthy", "answer_model": ANSWER_MODEL, "verify_model": VERIFY_MODEL}

    # Basic API key format check (no API call — just validates presence and prefix)
    if OPENAI_API_KEY and OPENAI_API_KEY.startswith("sk-"):
        info["openai_key"] = "configured"
    else:
        info["openai_key"] = "missing_or_invalid"
        info["status"] = "degraded"

    if TAVILY_API_KEY and TAVILY_API_KEY.startswith("tvly-"):
        info["tavily_key"] = "configured"
    else:
        info["tavily_key"] = "missing_or_invalid"

    try:
        if os.path.exists(CURATED_DB_PATH):
            con = None
            try:
                con = sqlite3.connect(CURATED_DB_PATH)
                row = con.execute("SELECT COUNT(*) FROM chunks").fetchone()
                sources = con.execute("SELECT COUNT(*) FROM sources").fetchone()
                info["curated_chunks"] = row[0]
                info["curated_sources"] = sources[0]
                try:
                    obj_count = con.execute("SELECT COUNT(*) FROM objectives").fetchone()
                    rel_count = con.execute("SELECT COUNT(*) FROM relationships").fetchone()
                    info["objectives"] = obj_count[0]
                    info["relationships"] = rel_count[0]
                except Exception:
                    info["objectives"] = 0
                    info["relationships"] = 0
                # Data freshness check
                try:
                    emb_count = con.execute("SELECT COUNT(*) FROM chunk_embeddings").fetchone()
                    info["embeddings"] = emb_count[0]
                except Exception:
                    info["embeddings"] = 0
                try:
                    meta = con.execute("SELECT key, value FROM ingestion_meta").fetchall()
                    info["ingestion_meta"] = {r[0]: r[1] for r in meta}
                except Exception:
                    info["ingestion_meta"] = {}
            finally:
                if con:
                    con.close()
        else:
            info["curated_chunks"] = 0
            info["curated_sources"] = 0
            info["objectives"] = 0
            info["relationships"] = 0
    except Exception as e:
        info["curated_error"] = str(e)
    return info


class ChatRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=5000, description="The legal question to answer")
    use_web: bool = True


def render_citation_details(pack: EvidencePack, cited_ids: list[str]) -> list[dict]:
    by_id = {s.source_id: s for s in pack.sources}
    out = []
    for cid in cited_ids:
        s = by_id.get(cid)
        if s:
            out.append({"source_id": s.source_id, "title": s.title, "url": s.canonical_url, "tier": s.tier})
    return out


@app.post("/chat")
async def chat(req: ChatRequest):
    cost = reset_tracker()
    t_start = time.time()
    question = normalize_question(req.question)
    # Pydantic Field handles min_length/max_length, but normalization may empty it
    if not question:
        raise HTTPException(400, "Empty question.")

    logger.info(f"▶ CHAT  q={question[:80]}...  web={req.use_web}")
    allowlist = load_allowlist_domains()

    # ── Job 1 & 2: retrieval (parallel — curated + web at the same time) ──
    t_ret = time.time()

    curated_task = asyncio.create_task(
        asyncio.wait_for(
            asyncio.to_thread(curated_retrieve, CURATED_DB_PATH, question, CURATED_MAX_CHUNKS),
            timeout=CURATED_TIMEOUT_S,
        )
    )

    web_task = None
    if req.use_web:
        web_task = asyncio.create_task(
            asyncio.wait_for(
                tavily_web_evidence(question, allowlist, TAVILY_API_KEY),
                timeout=WEB_TIMEOUT_S,
            )
        )

    try:
        curated_pack = await curated_task
    except Exception as e:
        logger.warning(f"  ├ Curated retrieval failed: {e}")
        curated_pack = EvidencePack(sources=[], chunks=[], diagnostics={"curated_error": str(e)})
    logger.info(f"  ├ Curated: {len(curated_pack.chunks)} chunks  ({time.time()-t_ret:.2f}s)")

    pack = curated_pack

    # Always merge web results — more evidence = better accuracy
    if web_task:
        try:
            web_pack = await web_task
            pack = merge_packs(curated_pack, web_pack)
            logger.info(f"  ├ Web: {len(web_pack.chunks)} chunks merged  ({time.time()-t_ret:.2f}s)")
        except Exception as e:
            logger.info(f"  ├ Web: failed ({e})")
    else:
        logger.info(f"  ├ Web: disabled")

    # Hard rule: no evidence → no answer
    try:
        validate_pack_nonempty(pack)
    except Exception:
        logger.info(f"  └ No evidence → insufficient_evidence  ({time.time()-t_start:.2f}s)")
        return {
            "status": "insufficient_evidence",
            "answer": "I don't have enough source support to answer from the available evidence.",
            "citations": [],
            "citation_details": [],
            "diagnostics": pack.diagnostics,
        }

    # ── Job 2b: Rerank chunks for better relevance ordering ──
    if RERANK_ENABLED:
        try:
            pack = await asyncio.wait_for(rerank_chunks(OPENAI_API_KEY, question, pack), timeout=10.0)
        except Exception as e:
            logger.warning(f"  ├ Reranker failed/timed out: {e} — using original order")

    # ── Job 3a: Answer LLM ──
    t_llm = time.time()
    try:
        draft = await asyncio.wait_for(
            generate_answer(OPENAI_API_KEY, ANSWER_MODEL, question, pack, reasoning_effort=ANSWER_REASONING_EFFORT),
            timeout=ANSWER_TIMEOUT_S,
        )
    except asyncio.TimeoutError:
        logger.error(f"  ├ Answer LLM timed out after {ANSWER_TIMEOUT_S}s — returning partial evidence")
        total_ms = round((time.time() - t_start) * 1000)
        return {
            "status": "insufficient_evidence",
            "answer": f"Answer generation timed out after {ANSWER_TIMEOUT_S}s. The evidence below was retrieved successfully — try again or review the sources directly.",
            "citations": [],
            "citation_details": render_citation_details(pack, set()),
            "diagnostics": {**pack.diagnostics, "total_ms": total_ms, "timeout": True, "request_id": _request_id_var.get("")},
        }
    except Exception as e:
        logger.error(f"  ├ Answer LLM failed: {e}")
        raise HTTPException(500, "Answer generation failed. Please try again.")
    logger.info(f"  ├ Answer ({ANSWER_MODEL}): status={draft.get('status')}  ({time.time()-t_llm:.2f}s)")

    # Validators — strip URLs instead of hard-failing
    answer_text, had_urls = strip_urls(draft.get("answer", ""))
    if had_urls:
        draft["answer"] = answer_text
        logger.warning("  ├ Stripped fabricated URLs from LLM answer")
    try:
        validate_citations(draft, pack)
    except Exception as e:
        logger.warning(f"  ├ Citation validation failed: {e}")
        draft["citations"] = [c for c in (draft.get("citations") or []) if c in {s.source_id for s in pack.sources}]

    # Hard rule: status=ok requires at least one valid citation
    if draft.get("status") == "ok" and not draft.get("citations"):
        draft["status"] = "insufficient_evidence"
        logger.warning("  ├ Downgraded status to insufficient_evidence (no valid citations)")

    # ── Job 3b: Verifier LLM (skip for non-ok answers — saves ~40% of verify costs) ──
    t_ver = time.time()
    if draft.get("status") == "ok":
        try:
            verdict = await asyncio.wait_for(
                verify_answer(OPENAI_API_KEY, VERIFY_MODEL, draft, pack),
                timeout=VERIFY_TIMEOUT_S,
            )
        except Exception as e:
            logger.warning(f"  ├ Verifier failed: {e} — assuming ok")
            verdict = {"ok": True, "issues": []}
        logger.info(f"  ├ Verify ({VERIFY_MODEL}): ok={verdict.get('ok')}  ({time.time()-t_ver:.2f}s)")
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

    # Escalate only when verifier finds HIGH severity issues
    should_escalate = not verdict.get("ok", False) and _has_high_severity(verdict)
    if should_escalate:
        logger.info(f"  ├ Escalating to {ESCALATE_MODEL}...")
        t_esc = time.time()
        try:
            draft = await asyncio.wait_for(
                generate_answer(OPENAI_API_KEY, ESCALATE_MODEL, question, pack, reasoning_effort="medium"),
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
                draft["citations"] = [c for c in (draft.get("citations") or []) if c in {s.source_id for s in pack.sources}]

            try:
                verdict = await asyncio.wait_for(
                    verify_answer(OPENAI_API_KEY, VERIFY_MODEL, draft, pack),
                    timeout=VERIFY_TIMEOUT_S,
                )
            except Exception as e:
                logger.warning(f"  ├ Escalation verifier failed: {e} — assuming ok")
                verdict = {"ok": True, "issues": []}
            logger.info(f"  ├ Escalation verify: ok={verdict.get('ok')}  ({time.time()-t_esc:.2f}s)")

            if not verdict.get("ok", False) and _has_high_severity(verdict):
                logger.warning(f"  ├ Verifier rejected escalation too — returning with warning")
                total_ms = round((time.time() - t_start) * 1000)
                cited_ids = draft.get("citations") or []
                # Build reasoning trace for early return
                early_reasoning_trace = []
                early_answer_reasoning = draft.pop("_reasoning", [])
                if early_answer_reasoning:
                    early_reasoning_trace.append({
                        "stage": "Answer Generation (Escalated)",
                        "model": ESCALATE_MODEL,
                        "thoughts": early_answer_reasoning,
                    })
                early_verifier_reasoning = verdict.pop("_reasoning", [])
                if early_verifier_reasoning:
                    early_reasoning_trace.append({
                        "stage": "Verification",
                        "model": VERIFY_MODEL,
                        "thoughts": early_verifier_reasoning,
                    })
                return {
                    **draft,
                    "verified": False,
                    "verifier_warnings": _verifier_warnings(verdict),
                    "citation_details": render_citation_details(pack, cited_ids),
                    "reasoning_trace": early_reasoning_trace,
                    "diagnostics": {**pack.diagnostics, "verifier": verdict, "total_ms": total_ms, "escalated": True},
                }

    total_ms = round((time.time() - t_start) * 1000)
    logger.info(f"  └ Done  {total_ms}ms  citations={len(draft.get('citations', []))}")

    cost_info = cost.summary()
    log_run(
        endpoint="chat", request_text=question, response_status=draft.get("status", "ok"),
        total_ms=total_ms, llm_calls=cost_info.get("llm_calls", 0),
        cost_usd=cost_info.get("total_cost_usd", 0), evidence_chunks=len(pack.chunks),
        verifier_ok=verdict.get("ok", True), escalated=should_escalate,
    )

    cited_ids = draft.get("citations") or []

    # ── Build reasoning trace from all LLM stages ──
    reasoning_trace = []
    answer_reasoning = draft.pop("_reasoning", [])
    if answer_reasoning:
        reasoning_trace.append({
            "stage": "Answer Generation" + (" (Escalated)" if should_escalate else ""),
            "model": ESCALATE_MODEL if should_escalate else ANSWER_MODEL,
            "thoughts": answer_reasoning,
        })
    verifier_reasoning = verdict.pop("_reasoning", [])
    if verifier_reasoning:
        reasoning_trace.append({
            "stage": "Verification",
            "model": VERIFY_MODEL,
            "thoughts": verifier_reasoning,
        })

    return {
        **draft,
        "citation_details": render_citation_details(pack, cited_ids),
        "reasoning_trace": reasoning_trace,
        "diagnostics": {**pack.diagnostics, "verifier": verdict, "total_ms": total_ms, "cost": cost_info, "request_id": _request_id_var.get("")},
    }


# ═══════════════════════════════════════════════════════════════════════
#  SHARED HELPERS FOR SCENARIO ANALYSIS
# ═══════════════════════════════════════════════════════════════════════

from app.config import COUNTRY_NORMALIZATION


def _rank_evidence_for_country(country: str, all_evidence: list[dict], max_chunks: int = 30) -> list[dict]:
    """Reorder evidence to prioritize chunks relevant to this country.
    Uses COUNTRY_NORMALIZATION from config as the single source of truth for aliases."""
    country_lower = country.lower()
    aliases = {country_lower}
    for alias, canonical in COUNTRY_NORMALIZATION.items():
        if canonical.lower() == country_lower or canonical == country:
            aliases.add(alias)
    relevant = []
    other = []
    for chunk in all_evidence:
        text_lower = chunk.get("text", "").lower()
        if any(a in text_lower for a in aliases):
            relevant.append(chunk)
        else:
            other.append(chunk)
    return (relevant + other)[:max_chunks]


def _build_search_query(scenario_summary: str, actions: list[dict]) -> str:
    """Build a search query from scenario summary + first 3 action terms."""
    action_terms = " ".join(a.get("action", "") for a in actions[:3])
    return f"{scenario_summary} {action_terms}"


def _build_reasoning_trace(
    parser_reasoning: list,
    reranker_reasoning: list,
    summarizer_reasoning: list,
    evaluator_reasoning: list,
    composer_reasoning: list,
) -> list[dict]:
    """Assemble the reasoning trace from all LLM pipeline stages."""
    trace = []
    if parser_reasoning:
        trace.append({"stage": "Scenario Parsing", "model": PARSER_MODEL, "thoughts": parser_reasoning})
    if reranker_reasoning:
        trace.append({"stage": "Evidence Reranking", "model": VERIFY_MODEL, "thoughts": reranker_reasoning})
    if summarizer_reasoning:
        trace.append({"stage": "Evidence Summarization", "model": VERIFY_MODEL, "thoughts": summarizer_reasoning})
    if evaluator_reasoning:
        trace.append({"stage": "Objective Evaluation", "model": EVALUATOR_MODEL, "thoughts": evaluator_reasoning})
    if composer_reasoning:
        trace.append({"stage": "Report Composition", "model": COMPOSER_MODEL, "thoughts": composer_reasoning})
    return trace


def _collect_cited_sources(
    relevant_assessments: list[dict],
    report: dict,
    stakeholders: dict,
    structured_conflicts: list,
    pack: EvidencePack,
) -> tuple[set, list[dict]]:
    """Collect all cited source_ids and render citation details."""
    all_cited = set()
    for a in relevant_assessments:
        all_cited.update(a.get("citations", []))
    for impact in report.get("cross_country_impacts", []):
        all_cited.update(impact.get("citations", []))
    for entry in stakeholders.get("allies", []) + stakeholders.get("opponents", []):
        all_cited.update(entry.get("citations", []))
    for cf in structured_conflicts:
        all_cited.update(cf.citations)

    citation_details = _render_citation_details_from_db(sorted(all_cited))
    db_ids = {cd["source_id"] for cd in citation_details}
    for s in pack.sources:
        if s.source_id in all_cited and s.source_id not in db_ids:
            citation_details.append({"source_id": s.source_id, "title": s.title, "url": s.canonical_url, "tier": s.tier})

    return all_cited, citation_details


async def _retrieve_scenario_evidence(
    search_query: str,
    scenario_summary: str,
    actions: list[dict],
    countries: list[str],
    objectives: list,
    use_web: bool,
) -> tuple[list, EvidencePack]:
    """Shared retrieval pipeline: objectives + curated + web + objective-aware web.

    Uses multi-vector query decomposition: when multiple actions exist,
    runs separate curated retrievals per action sub-query in parallel,
    then merges all packs. This prevents a single diluted query from
    missing action-specific evidence.
    """
    async def get_objectives():
        return await asyncio.to_thread(retrieve_objectives, CURATED_DB_PATH, search_query, countries, 40)

    # ── Multi-vector query decomposition ──
    # Build sub-queries: one for the full scenario + one per action + relationship queries
    sub_queries = [search_query]
    if len(actions) >= 2:
        for action in actions[:5]:  # cap at 5 to avoid explosion
            action_text = action.get("action", "")
            if action_text and len(action_text) > 15:
                sub_q = f"{scenario_summary} {action_text}"
                if sub_q != search_query:
                    sub_queries.append(sub_q)

    # ── Relationship-aware retrieval ──
    # Generate targeted queries from known bilateral relationships (DISPUTE/ADVERSARY)
    # between the countries in this scenario. Retrieves evidence about specific friction points.
    try:
        rel_queries = get_relationship_queries(CURATED_DB_PATH, countries, max_queries=3)
        if rel_queries:
            sub_queries.extend(rel_queries)
            logger.info(f"  ├ Relationship queries: {len(rel_queries)} added from bilateral relationships")
    except Exception as e:
        logger.debug(f"  ├ Relationship queries: skipped ({e})")

    # Run all sub-query retrievals in parallel
    async def get_curated(q: str, k: int):
        return await asyncio.to_thread(curated_retrieve, CURATED_DB_PATH, q, k, countries)

    # Allocate chunks: main query gets full budget, sub-queries get half each
    main_k = SCENARIO_MAX_CHUNKS
    sub_k = max(6, SCENARIO_MAX_CHUNKS // 2)

    obj_task = asyncio.create_task(get_objectives())
    curated_tasks = [asyncio.create_task(get_curated(sub_queries[0], main_k))]
    for sq in sub_queries[1:]:
        curated_tasks.append(asyncio.create_task(get_curated(sq, sub_k)))

    web_task = None
    if use_web:
        allowlist = load_allowlist_domains()
        web_task = asyncio.create_task(
            asyncio.wait_for(
                multi_query_web_search(scenario_summary, actions, countries, allowlist, TAVILY_API_KEY),
                timeout=SCENARIO_TIMEOUT_S * 0.75,
            )
        )

    try:
        objectives = await obj_task
    except Exception as e:
        logger.warning(f"  ├ Objectives retrieval failed: {e}")
        objectives = []

    # Gather all curated sub-query results and merge
    curated_results = await asyncio.gather(*curated_tasks, return_exceptions=True)
    curated_pack = EvidencePack(sources=[], chunks=[], diagnostics={})
    for i, result in enumerate(curated_results):
        if isinstance(result, Exception):
            logger.warning(f"  ├ Curated sub-query {i} failed: {result}")
            continue
        curated_pack = merge_packs(curated_pack, result)

    if len(sub_queries) > 1:
        logger.info(f"  ├ Multi-query decomposition: {len(sub_queries)} sub-queries → {len(curated_pack.chunks)} merged chunks")

    pack = curated_pack
    if web_task:
        try:
            web_pack = await web_task
            pack = merge_packs(curated_pack, web_pack)
            logger.info(f"  ├ Web: {len(web_pack.chunks)} chunks merged")
        except Exception as e:
            logger.info(f"  ├ Web: failed ({type(e).__name__}: {e})")

    # Objective-aware web search for under-evidenced objectives
    if use_web and objectives and pack.chunks:
        try:
            obj_dicts_for_search = [
                {"country": o.country, "agency": o.agency, "objective_text": o.objective_text}
                for o in objectives
            ]
            ev_dicts_for_search = [{"source_id": c.source_id, "text": sanitize_chunk(c.text)} for c in pack.chunks]
            obj_web_pack = await asyncio.wait_for(
                objective_aware_web_search(
                    obj_dicts_for_search, ev_dicts_for_search,
                    load_allowlist_domains(), TAVILY_API_KEY, max_queries=MAX_WEB_QUERIES,
                ),
                timeout=SCENARIO_TIMEOUT_S * 0.5,
            )
            if obj_web_pack.chunks:
                pack = merge_packs(pack, obj_web_pack)
                logger.info(f"  ├ Objective-aware web: {len(obj_web_pack.chunks)} extra chunks")
        except Exception as e:
            logger.info(f"  ├ Objective-aware web: skipped ({type(e).__name__}: {e})")

    return objectives, pack


def _prepare_objectives_by_country(objectives: list, pack: EvidencePack) -> tuple[set, list[dict], dict]:
    """Prepare valid source IDs, evidence dicts, and objectives grouped by country."""
    valid_source_ids = {s.source_id for s in pack.sources}
    for obj in objectives:
        valid_source_ids.add(obj.source_id)

    evidence_chunks_dicts = [{"source_id": c.source_id, "text": sanitize_chunk(c.text)} for c in pack.chunks]
    combined_evidence = boost_evidence_by_source_quality(evidence_chunks_dicts, pack.sources)

    objectives_dicts = [
        {
            "objective_id": o.objective_id, "country": o.country,
            "agency": o.agency, "objective_text": o.objective_text, "source_id": o.source_id,
        }
        for o in objectives
    ]

    by_country = defaultdict(list)
    for od in objectives_dicts:
        country = od["country"]
        agency = od.get("agency", "")
        if country in ("Unknown", "", "(unmapped)"):
            continue
        if agency in ("(unmapped)", "", "Unknown"):
            continue
        by_country[country].append(od)
    for country in by_country:
        by_country[country] = by_country[country][:MAX_OBJ_PER_COUNTRY]

    filtered_count = sum(len(v) for v in by_country.values())
    logger.info(f"  ├ Pre-filtered: {filtered_count} objectives (max {MAX_OBJ_PER_COUNTRY}/country)")

    return valid_source_ids, combined_evidence, dict(by_country)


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
    except Exception:
        pass


class ScenarioRequest(BaseModel):
    scenario_text: str = Field(..., min_length=1, max_length=5000, description="The scenario to analyze")
    use_web: bool = True
    include_evidence: bool = False


class ScenarioParseRequest(BaseModel):
    scenario_text: str = Field(..., min_length=1, max_length=5000, description="The scenario to parse")


class ScenarioConfirmRequest(BaseModel):
    session_id: str = Field(..., description="Session ID from /scenario/parse")
    countries: list[str] = Field(..., min_length=1, description="Confirmed/edited list of countries to evaluate")
    actions: list[dict] = Field(..., description="Confirmed/edited list of actions")
    scenario_summary: str = Field("", description="Optionally edited scenario summary")
    use_web: bool = True
    include_evidence: bool = False


# ── Phase 1: Parse scenario and return for human review ──
@app.post("/scenario/parse")
async def scenario_parse(req: ScenarioParseRequest):
    """Parse scenario into actions + countries — fast (~3s). Returns session_id for /scenario/confirm."""
    _prune_sessions()
    cost = reset_tracker()
    t_start = time.time()

    scenario_text = sanitize_text(req.scenario_text)
    if not scenario_text:
        raise HTTPException(400, "Empty scenario.")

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

    return {
        "session_id": session_id,
        "scenario_summary": scenario_summary,
        "actions": actions,
        "countries": countries,
        "available_countries": sorted(VALID_COUNTRIES),
        "parse_ms": parse_ms,
        "cost": cost.summary(),
    }


# ── Phase 2: User confirms/edits, then run full evaluation ──
@app.post("/scenario/confirm")
async def scenario_confirm(req: ScenarioConfirmRequest):
    """Run full evaluation with user-confirmed countries/actions from /scenario/parse."""
    _prune_sessions()

    with _session_lock:
        session = _scenario_sessions.pop(req.session_id, None)
    if not session:
        raise HTTPException(404, "Session expired or not found. Please re-parse the scenario.")

    cost = reset_tracker()
    t_start = time.time()

    # Use user-edited values, falling back to session originals
    scenario_text = session["scenario_text"]
    scenario_summary = req.scenario_summary.strip() if req.scenario_summary.strip() else session["scenario_summary"]
    actions = req.actions if req.actions else session["actions"]
    parser_reasoning = session.get("reasoning", [])
    original_parse_ms = session.get("parse_ms", 0)

    # Validate and normalize user-supplied countries
    countries = []
    for c in req.countries:
        norm = normalize_country(c.strip())
        if norm and norm in VALID_COUNTRIES and norm not in countries:
            countries.append(norm)
    if not countries:
        countries = session["countries"]

    run_id = uuid.uuid4().hex[:16]
    logger.info(f"▶ SCENARIO CONFIRM  run={run_id}  countries={countries}  actions={len(actions)}")

    # Save initial checkpoint
    save_checkpoint(run_id, "started", {
        "scenario_text": scenario_text, "scenario_summary": scenario_summary,
        "actions": actions, "countries": countries,
    })

    # ── From here: same pipeline as /scenario/analyze (retrieve → eval → compose) ──
    t_ret = time.time()

    search_query = _build_search_query(scenario_summary, actions)
    objectives, pack = await _retrieve_scenario_evidence(
        search_query, scenario_summary, actions, countries, [], req.use_web,
    )

    logger.info(f"  ├ Retrieval: {len(objectives)} objectives, {len(pack.chunks)} evidence chunks  ({time.time()-t_ret:.2f}s)")

    # Checkpoint: retrieval complete
    save_checkpoint(run_id, "retrieved", {
        "scenario_text": scenario_text, "scenario_summary": scenario_summary,
        "actions": actions, "countries": countries,
        "objectives_count": len(objectives), "evidence_chunks": len(pack.chunks),
    })

    if not pack.chunks and not objectives:
        delete_checkpoint(run_id)
        total_ms = round((time.time() - t_start) * 1000)
        return {
            "status": "insufficient_evidence",
            "scenario_summary": scenario_summary,
            "parsed_actions": actions,
            "assessments": [],
            "violations_by_country": {},
            "executive_summary": "Insufficient evidence to analyze this scenario.",
            "key_findings": [],
            "diagnostics": {"total_ms": total_ms, "countries": countries, "evidence_chunks": 0, "objectives_retrieved": 0},
        }

    # Rerank
    reranker_reasoning = []
    if RERANK_ENABLED:
        try:
            pack = await asyncio.wait_for(rerank_chunks(OPENAI_API_KEY, search_query, pack), timeout=10.0)
            reranker_reasoning = pack.diagnostics.get("reranker_reasoning", [])
        except Exception as e:
            logger.warning(f"  ├ Scenario reranker failed/timed out: {e} — using original order")

    t_eval = time.time()

    valid_source_ids, combined_evidence, by_country = _prepare_objectives_by_country(objectives, pack)

    # Evidence summarization (parallel)
    country_evidence_cache = {}
    summarizer_reasoning = []
    summarize_tasks = {}
    for country in by_country:
        ranked = _rank_evidence_for_country(country, combined_evidence)
        summarize_tasks[country] = asyncio.create_task(
            summarize_evidence_for_country(OPENAI_API_KEY, scenario_summary, country, ranked)
        )
    summarize_countries = list(summarize_tasks.keys())
    summarize_results = await asyncio.gather(
        *[asyncio.wait_for(summarize_tasks[c], timeout=10.0) for c in summarize_countries],
        return_exceptions=True,
    )
    for country, result in zip(summarize_countries, summarize_results):
        if isinstance(result, Exception):
            logger.info(f"  ├ Summarization for {country}: skipped ({result})")
            country_evidence_cache[country] = _rank_evidence_for_country(country, combined_evidence)
        else:
            chunks_list, reasoning_list = result
            country_evidence_cache[country] = chunks_list
            if reasoning_list:
                summarizer_reasoning.extend([f"[{country}] {r}" for r in reasoning_list])

    # Evaluate in parallel batches
    eval_tasks = []
    for country, country_objs in by_country.items():
        country_evidence = country_evidence_cache.get(country, _rank_evidence_for_country(country, combined_evidence))
        for batch_start in range(0, len(country_objs), EVAL_BATCH_SIZE):
            batch = country_objs[batch_start:batch_start + EVAL_BATCH_SIZE]
            eval_tasks.append(
                evaluate_objectives(OPENAI_API_KEY, EVALUATOR_MODEL, scenario_summary, actions, batch, country_evidence, valid_source_ids)
            )

    eval_results = await asyncio.gather(*eval_tasks, return_exceptions=True)

    all_assessments = []
    evaluator_reasoning = []
    for res in eval_results:
        if isinstance(res, Exception):
            logger.warning(f"  ├ Eval batch failed: {res}")
            continue
        assessments_batch, reasoning_batch = res
        all_assessments.extend(assessments_batch)
        evaluator_reasoning.extend(reasoning_batch)

    relevant_assessments = [a for a in all_assessments if a["verdict"] != "NOT_RELEVANT"]
    before_thresh = len(relevant_assessments)
    relevant_assessments = [
        a for a in relevant_assessments
        if a.get("confidence", 0) >= MIN_CONFIDENCE or a["verdict"] == "INSUFFICIENT_EVIDENCE"
    ]
    filtered_by_conf = before_thresh - len(relevant_assessments)
    logger.info(f"  ├ Evaluated: {len(all_assessments)} total, {len(relevant_assessments)} relevant, {filtered_by_conf} low-confidence filtered  ({time.time()-t_eval:.2f}s)")

    # Checkpoint: first evaluation complete
    save_checkpoint(run_id, "evaluated", {
        "scenario_text": scenario_text, "scenario_summary": scenario_summary,
        "actions": actions, "countries": countries,
        "assessments_total": len(all_assessments), "relevant": len(relevant_assessments),
    })

    # ── ADAPTIVE RE-SEARCH LOOP ──
    # If too many assessments are INSUFFICIENT_EVIDENCE, auto-refine search and re-evaluate
    insuf_assessments = [a for a in relevant_assessments if a["verdict"] == "INSUFFICIENT_EVIDENCE"]
    insuf_ratio = len(insuf_assessments) / max(len(relevant_assessments), 1)
    re_search_performed = False

    if req.use_web and insuf_ratio > 0.4 and len(insuf_assessments) >= 3:
        logger.info(f"  ├ ⟳ Adaptive re-search triggered: {len(insuf_assessments)}/{len(relevant_assessments)} INSUFFICIENT ({insuf_ratio:.0%})")
        t_research = time.time()

        # Build targeted queries from the under-evidenced objectives
        research_objectives = []
        for a in insuf_assessments:
            research_objectives.append({
                "country": a.get("country", ""),
                "agency": a.get("agency", ""),
                "objective_text": a.get("objective_text", ""),
            })

        try:
            research_pack = await asyncio.wait_for(
                objective_aware_web_search(
                    research_objectives,
                    [{"source_id": c.source_id, "text": sanitize_chunk(c.text)} for c in pack.chunks],
                    load_allowlist_domains(), TAVILY_API_KEY,
                    max_queries=min(len(insuf_assessments), 5),
                ),
                timeout=SCENARIO_TIMEOUT_S * 0.5,
            )
            if research_pack.chunks:
                pack = merge_packs(pack, research_pack)
                logger.info(f"  ├ ⟳ Re-search: {len(research_pack.chunks)} new chunks from {len(insuf_assessments)} under-evidenced objectives")

                # Update evidence and re-evaluate ONLY the insufficient ones
                evidence_chunks_dicts = [{"source_id": c.source_id, "text": sanitize_chunk(c.text)} for c in pack.chunks]
                combined_evidence = boost_evidence_by_source_quality(evidence_chunks_dicts, pack.sources)
                valid_source_ids = {s.source_id for s in pack.sources} | {obj.source_id for obj in objectives}

                # Collect the objective IDs that were insufficient
                insuf_obj_ids = {a["objective_id"] for a in insuf_assessments}
                retry_objs_by_country = defaultdict(list)
                for od in [o for objs in by_country.values() for o in objs]:
                    if od["objective_id"] in insuf_obj_ids:
                        retry_objs_by_country[od["country"]].append(od)

                # Re-evaluate with enriched evidence
                retry_tasks = []
                for country, retry_objs in retry_objs_by_country.items():
                    country_evidence = _rank_evidence_for_country(country, combined_evidence)
                    for batch_start in range(0, len(retry_objs), EVAL_BATCH_SIZE):
                        batch = retry_objs[batch_start:batch_start + EVAL_BATCH_SIZE]
                        retry_tasks.append(
                            evaluate_objectives(OPENAI_API_KEY, EVALUATOR_MODEL, scenario_summary, actions, batch, country_evidence, valid_source_ids)
                        )

                retry_results = await asyncio.gather(*retry_tasks, return_exceptions=True)

                # Merge: replace INSUFFICIENT verdicts with new results if they improved
                retry_map = {}
                for res in retry_results:
                    if isinstance(res, Exception):
                        logger.warning(f"  ├ ⟳ Re-eval batch failed: {res}")
                        continue
                    retry_batch, retry_reasoning = res
                    evaluator_reasoning.extend(retry_reasoning)
                    for a in retry_batch:
                        if a["verdict"] != "INSUFFICIENT_EVIDENCE":
                            retry_map[a["objective_id"]] = a

                # Replace improved assessments
                upgraded = 0
                for i, a in enumerate(relevant_assessments):
                    if a["objective_id"] in retry_map:
                        relevant_assessments[i] = retry_map[a["objective_id"]]
                        upgraded += 1
                # Also update all_assessments for gap/conflict detection
                for i, a in enumerate(all_assessments):
                    if a.get("objective_id") in retry_map:
                        all_assessments[i] = retry_map[a["objective_id"]]

                re_search_performed = True
                research_ms = round((time.time() - t_research) * 1000)
                logger.info(f"  ├ ⟳ Re-search complete: {upgraded} assessments upgraded  ({research_ms}ms)")
        except Exception as e:
            logger.info(f"  ├ ⟳ Re-search failed: {type(e).__name__}: {e}")

    # Launch stakeholders lookup in parallel with structured analysis prep
    stakeholders_task = asyncio.create_task(
        asyncio.to_thread(get_allies_opponents, CURATED_DB_PATH, countries)
    )

    # Structured analysis (runs while stakeholders loads)
    t_analysis = time.time()
    violations_by_country = defaultdict(list)
    for a in relevant_assessments:
        if a["verdict"] == "CONFLICT":
            violations_by_country[a["country"]].append(a)

    structured_conflicts = detect_cross_country_conflicts(relevant_assessments, actions)
    policy_gaps = detect_policy_gaps(all_assessments, actions)

    # Await stakeholders before compose_report (needs it as input)
    try:
        stakeholders = await stakeholders_task
    except Exception:
        stakeholders = {"allies": [], "opponents": []}

    # Compose report
    t_compose = time.time()
    try:
        report = await asyncio.wait_for(
            compose_report(
                OPENAI_API_KEY, COMPOSER_MODEL, scenario_summary, actions, relevant_assessments,
                stakeholders, sorted(valid_source_ids), reasoning_effort=COMPOSER_REASONING_EFFORT,
            ),
            timeout=SCENARIO_TIMEOUT_S,
        )
    except Exception as e:
        logger.warning(f"  ├ Report composer failed: {e}")
        report = {
            "status": "ok",
            "executive_summary": "Report composition failed. Review individual assessments below.",
            "cross_country_impacts": [], "key_findings": [],
        }

    compose_ms = round((time.time() - t_compose) * 1000)

    all_cross_impacts = report.get("cross_country_impacts", []) + [c.to_dict() for c in structured_conflicts]
    risk = compute_risk(relevant_assessments, all_cross_impacts, scenario_text=scenario_text)

    analysis_ms = round((time.time() - t_analysis) * 1000)
    logger.info(f"  ├ Analysis: {len(structured_conflicts)} conflicts, {len(policy_gaps)} gaps, risk={risk.overall.value} ({risk.overall_score:.2f})  ({analysis_ms}ms)")

    # Citation details
    all_cited, citation_details = _collect_cited_sources(
        relevant_assessments, report, stakeholders, structured_conflicts, pack,
    )

    total_ms = round((time.time() - t_start) * 1000)
    n_viols = sum(len(v) for v in violations_by_country.values())
    logger.info(f"  └ Done  {total_ms}ms  assessments={len(all_assessments)}  violations={n_viols}  risk={risk.overall.value}")

    # Checkpoint: complete — clean up
    delete_checkpoint(run_id)
    cleanup_old_checkpoints()

    composer_reasoning = report.pop("_reasoning", [])
    scenario_reasoning_trace = _build_reasoning_trace(
        parser_reasoning, reranker_reasoning, summarizer_reasoning, evaluator_reasoning, composer_reasoning,
    )

    response = {
        "status": report.get("status", "ok"),
        "mode": "interactive",
        "scenario_summary": scenario_summary,
        "parsed_actions": actions,
        "assessments": relevant_assessments,
        "violations_by_country": dict(violations_by_country),
        "cross_country_impacts": report.get("cross_country_impacts", []),
        "structured_conflicts": [c.to_dict() for c in structured_conflicts],
        "policy_gaps": [g.to_dict() for g in policy_gaps],
        "risk": risk.to_dict(),
        "executive_summary": report.get("executive_summary", ""),
        "key_findings": report.get("key_findings", []),
        "decision_matrix": report.get("decision_matrix", []),
        "legal_caveats": report.get("legal_caveats", []),
        "stakeholders": stakeholders,
        "citations": sorted(all_cited),
        "citation_details": citation_details,
        "reasoning_trace": scenario_reasoning_trace,
        "diagnostics": {
            "total_ms": total_ms,
            "parse_ms": original_parse_ms,
            "retrieval_ms": round((t_eval - t_ret) * 1000),
            "evaluation_ms": round((t_compose - t_eval) * 1000),
            "composition_ms": compose_ms,
            "analysis_ms": analysis_ms,
            "countries": countries,
            "objectives_retrieved": len(objectives),
            "evidence_chunks": len(pack.chunks),
            "assessments_total": len(all_assessments),
            "assessments_relevant": len(relevant_assessments),
            "violations_count": n_viols,
            "conflicts_count": len(structured_conflicts),
            "gaps_count": len(policy_gaps),
            "risk_level": risk.overall.value,
            "risk_score": round(risk.overall_score, 3),
            "re_search": re_search_performed,
            "cost": cost.summary(),
        },
    }

    cost_info = cost.summary()
    log_run(
        endpoint="scenario_interactive", request_text=scenario_text, response_status=report.get("status", "ok"),
        total_ms=total_ms, llm_calls=cost_info.get("llm_calls", 0),
        cost_usd=cost_info.get("total_cost_usd", 0), evidence_chunks=len(pack.chunks),
        assessments=len(all_assessments), violations=n_viols,
    )

    if req.include_evidence:
        response["evidence_sources"] = [
            {"source_id": s.source_id, "title": s.title, "url": s.canonical_url, "tier": s.tier}
            for s in pack.sources
        ]
        # Use latest combined_evidence (post-boost, post-re-search) — not the stale pre-boost snapshot
        response["evidence_chunks"] = combined_evidence

    # Cache successful response for future identical requests
    if response.get("status") == "ok":
        response_cache.put(scenario_text, countries, req.use_web, response)

    return response


def _render_citation_details_from_db(source_ids: list[str]) -> list[dict]:
    """Look up source metadata from the DB for server-side citation rendering."""
    if not source_ids or not os.path.exists(CURATED_DB_PATH):
        return []
    con = None
    try:
        con = sqlite3.connect(CURATED_DB_PATH)
        con.row_factory = sqlite3.Row
        placeholders = ','.join('?' for _ in source_ids)
        rows = con.execute(
            f"SELECT source_id, title, canonical_url, tier FROM sources WHERE source_id IN ({placeholders})",
            source_ids,
        ).fetchall()
    except Exception:
        return []
    finally:
        if con:
            con.close()
    return [{"source_id": r["source_id"], "title": r["title"], "url": r["canonical_url"], "tier": r["tier"]} for r in rows]


@app.post("/scenario/analyze")
async def scenario_analyze(req: ScenarioRequest):
    cost = reset_tracker()
    t_start = time.time()
    # For scenarios: sanitize input, collapse whitespace, do NOT strip trailing punctuation
    # (sentences like "Russia deploys icebreakers." need the period for LLM context)
    scenario_text = sanitize_text(req.scenario_text)
    if not scenario_text:
        raise HTTPException(400, "Empty scenario.")

    logger.info(f"▶ SCENARIO  text={scenario_text[:80]}...")

    # ── Stage 0: Check response cache ──
    # Parse first to get countries (needed for cache key), but use a quick pre-parse cache
    # that matches on scenario_text alone for exact repeats
    cached = response_cache.get(scenario_text, [], req.use_web)
    if cached:
        logger.info(f"  └ Cache HIT — returning cached result  ({round((time.time()-t_start)*1000)}ms)")
        cached["diagnostics"]["cached"] = True
        cached["diagnostics"]["total_ms"] = round((time.time() - t_start) * 1000)
        return cached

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

    logger.info(f"  ├ Parsed: {len(actions)} actions, {len(countries)} countries  ({time.time()-t_parse:.2f}s)")

    if not countries:
        countries = ["US", "Russia", "Norway"]

    run_id = uuid.uuid4().hex[:16]
    save_checkpoint(run_id, "started", {
        "scenario_text": scenario_text, "scenario_summary": scenario_summary,
        "actions": actions, "countries": countries,
    })

    # ── Stage 2a: Retrieve objectives + evidence (parallel) ──
    t_ret = time.time()

    search_query = _build_search_query(scenario_summary, actions)
    objectives, pack = await _retrieve_scenario_evidence(
        search_query, scenario_summary, actions, countries, [], req.use_web,
    )

    logger.info(f"  ├ Retrieval: {len(objectives)} objectives, {len(pack.chunks)} evidence chunks  ({time.time()-t_ret:.2f}s)")

    save_checkpoint(run_id, "retrieved", {
        "scenario_text": scenario_text, "scenario_summary": scenario_summary,
        "actions": actions, "countries": countries,
        "objectives_count": len(objectives), "evidence_chunks": len(pack.chunks),
    })

    # Hard rule: no evidence + no objectives → insufficient
    if not pack.chunks and not objectives:
        delete_checkpoint(run_id)
        total_ms = round((time.time() - t_start) * 1000)
        return {
            "status": "insufficient_evidence",
            "scenario_summary": scenario_summary,
            "parsed_actions": actions,
            "assessments": [],
            "violations_by_country": {},
            "executive_summary": "Insufficient evidence to analyze this scenario.",
            "key_findings": [],
            "diagnostics": {"total_ms": total_ms, "countries": countries, "evidence_chunks": 0, "objectives_retrieved": 0},
        }

    # ── Stage 2a-b: Rerank evidence for better relevance ordering ──
    reranker_reasoning = []
    if RERANK_ENABLED:
        try:
            pack = await asyncio.wait_for(rerank_chunks(OPENAI_API_KEY, search_query, pack), timeout=10.0)
            reranker_reasoning = pack.diagnostics.get("reranker_reasoning", [])
        except Exception as e:
            logger.warning(f"  ├ Scenario reranker failed/timed out: {e} — using original order")

    # ── Stage 2b: Evaluate objectives in parallel batches ──
    t_eval = time.time()

    valid_source_ids, combined_evidence, by_country = _prepare_objectives_by_country(objectives, pack)

    # ── Feature 3: Evidence summarization per country ──
    # Summarize evidence for each country to increase information density
    country_evidence_cache = {}
    summarize_tasks = {}
    for country in by_country:
        ranked = _rank_evidence_for_country(country, combined_evidence)
        summarize_tasks[country] = asyncio.create_task(
            summarize_evidence_for_country(
                OPENAI_API_KEY, scenario_summary, country, ranked
            )
        )
    # Gather all summarization tasks in parallel (not sequentially)
    summarize_countries = list(summarize_tasks.keys())
    summarize_results = await asyncio.gather(
        *[asyncio.wait_for(summarize_tasks[c], timeout=10.0) for c in summarize_countries],
        return_exceptions=True,
    )
    summarizer_reasoning = []
    for country, result in zip(summarize_countries, summarize_results):
        if isinstance(result, Exception):
            logger.info(f"  ├ Summarization for {country}: skipped ({result})")
            country_evidence_cache[country] = _rank_evidence_for_country(country, combined_evidence)
        else:
            # summarize_evidence_for_country now returns (chunks_list, reasoning_list)
            chunks_list, reasoning_list = result
            country_evidence_cache[country] = chunks_list
            if reasoning_list:
                summarizer_reasoning.extend([f"[{country}] {r}" for r in reasoning_list])

    # Multi-batch: split large country objective sets into batches of EVAL_BATCH_SIZE
    eval_tasks = []
    for country, country_objs in by_country.items():
        country_evidence = country_evidence_cache.get(
            country, _rank_evidence_for_country(country, combined_evidence)
        )
        # Split into batches if too many objectives for one LLM call
        for batch_start in range(0, len(country_objs), EVAL_BATCH_SIZE):
            batch = country_objs[batch_start:batch_start + EVAL_BATCH_SIZE]
            eval_tasks.append(
                evaluate_objectives(
                    OPENAI_API_KEY, EVALUATOR_MODEL,
                    scenario_summary, actions, batch,
                    country_evidence, valid_source_ids,
                )
            )

    eval_results = await asyncio.gather(*eval_tasks, return_exceptions=True)

    all_assessments = []
    evaluator_reasoning = []
    for res in eval_results:
        if isinstance(res, Exception):
            logger.warning(f"  ├ Eval batch failed: {res}")
            continue
        # evaluate_objectives now returns (assessments_list, reasoning_list)
        assessments_batch, reasoning_batch = res
        all_assessments.extend(assessments_batch)
        evaluator_reasoning.extend(reasoning_batch)

    # Filter out NOT_RELEVANT — they add noise and bloat the response
    relevant_assessments = [a for a in all_assessments if a["verdict"] != "NOT_RELEVANT"]

    # ── Feature 5: Confidence thresholding — remove low-confidence verdicts ──
    before_thresh = len(relevant_assessments)
    relevant_assessments = [
        a for a in relevant_assessments
        if a.get("confidence", 0) >= MIN_CONFIDENCE or a["verdict"] == "INSUFFICIENT_EVIDENCE"
    ]
    filtered_by_conf = before_thresh - len(relevant_assessments)
    logger.info(f"  ├ Evaluated: {len(all_assessments)} total, {len(relevant_assessments)} relevant, {filtered_by_conf} low-confidence filtered  ({time.time()-t_eval:.2f}s)")

    save_checkpoint(run_id, "evaluated", {
        "scenario_text": scenario_text, "scenario_summary": scenario_summary,
        "actions": actions, "countries": countries,
        "assessments_total": len(all_assessments), "relevant": len(relevant_assessments),
    })

    # ── Stage 2c: Launch stakeholder lookup in parallel with structured analysis ──
    stakeholders_task = asyncio.create_task(
        asyncio.to_thread(get_allies_opponents, CURATED_DB_PATH, countries)
    )

    # ── Stage 4: Structured analysis (runs while stakeholders loads) ──
    t_analysis = time.time()

    violations_by_country = defaultdict(list)
    for a in relevant_assessments:
        if a["verdict"] == "CONFLICT":
            violations_by_country[a["country"]].append(a)

    structured_conflicts = detect_cross_country_conflicts(relevant_assessments, actions)
    policy_gaps = detect_policy_gaps(all_assessments, actions)

    # Await stakeholders before compose_report (needs it as input)
    try:
        stakeholders = await stakeholders_task
    except Exception:
        stakeholders = {"allies": [], "opponents": []}

    # ── Stage 3: Compose report (gpt-5-mini) — uses only relevant assessments ──
    t_compose = time.time()
    try:
        report = await asyncio.wait_for(
            compose_report(
                OPENAI_API_KEY, COMPOSER_MODEL,
                scenario_summary, actions, relevant_assessments,
                stakeholders, sorted(valid_source_ids),
                reasoning_effort=COMPOSER_REASONING_EFFORT,
            ),
            timeout=SCENARIO_TIMEOUT_S,
        )
    except Exception as e:
        logger.warning(f"  ├ Report composer failed: {e}")
        report = {
            "status": "ok",
            "executive_summary": "Report composition failed. Review individual assessments below.",
            "cross_country_impacts": [],
            "key_findings": [],
        }

    compose_ms = round((time.time() - t_compose) * 1000)
    logger.info(f"  ├ Report composed  ({compose_ms}ms)")

    all_cross_impacts = report.get("cross_country_impacts", []) + [c.to_dict() for c in structured_conflicts]
    risk = compute_risk(relevant_assessments, all_cross_impacts, scenario_text=scenario_text)

    analysis_ms = round((time.time() - t_analysis) * 1000)
    logger.info(f"  ├ Analysis: {len(structured_conflicts)} conflicts, {len(policy_gaps)} gaps, risk={risk.overall.value} ({risk.overall_score:.2f})  ({analysis_ms}ms)")

    # ── Collect all cited source_ids for server-side rendering ──
    all_cited, citation_details = _collect_cited_sources(
        relevant_assessments, report, stakeholders, structured_conflicts, pack,
    )

    total_ms = round((time.time() - t_start) * 1000)
    n_viols = sum(len(v) for v in violations_by_country.values())
    logger.info(f"  └ Done  {total_ms}ms  assessments={len(all_assessments)}  violations={n_viols}  risk={risk.overall.value}")

    # Checkpoint: complete — clean up
    delete_checkpoint(run_id)
    cleanup_old_checkpoints()

    parser_reasoning = parsed.pop("_reasoning", [])
    composer_reasoning = report.pop("_reasoning", [])
    scenario_reasoning_trace = _build_reasoning_trace(
        parser_reasoning, reranker_reasoning, summarizer_reasoning, evaluator_reasoning, composer_reasoning,
    )

    response = {
        "status": report.get("status", "ok"),
        "mode": "live",
        "scenario_summary": scenario_summary,
        "parsed_actions": actions,
        "assessments": relevant_assessments,
        "violations_by_country": dict(violations_by_country),
        "cross_country_impacts": report.get("cross_country_impacts", []),
        "structured_conflicts": [c.to_dict() for c in structured_conflicts],
        "policy_gaps": [g.to_dict() for g in policy_gaps],
        "risk": risk.to_dict(),
        "executive_summary": report.get("executive_summary", ""),
        "key_findings": report.get("key_findings", []),
        "decision_matrix": report.get("decision_matrix", []),
        "legal_caveats": report.get("legal_caveats", []),
        "stakeholders": stakeholders,
        "citations": sorted(all_cited),
        "citation_details": citation_details,
        "reasoning_trace": scenario_reasoning_trace,
        "diagnostics": {
            "total_ms": total_ms,
            "parse_ms": round((t_ret - t_parse) * 1000),
            "retrieval_ms": round((t_eval - t_ret) * 1000),
            "evaluation_ms": round((t_compose - t_eval) * 1000),
            "composition_ms": compose_ms,
            "analysis_ms": analysis_ms,
            "countries": countries,
            "objectives_retrieved": len(objectives),
            "evidence_chunks": len(pack.chunks),
            "assessments_total": len(all_assessments),
            "assessments_relevant": len(relevant_assessments),
            "violations_count": n_viols,
            "conflicts_count": len(structured_conflicts),
            "gaps_count": len(policy_gaps),
            "risk_level": risk.overall.value,
            "risk_score": round(risk.overall_score, 3),
            "re_search": False,
            "cost": cost.summary(),
        },
    }

    cost_info = cost.summary()
    log_run(
        endpoint="scenario", request_text=scenario_text, response_status=report.get("status", "ok"),
        total_ms=total_ms, llm_calls=cost_info.get("llm_calls", 0),
        cost_usd=cost_info.get("total_cost_usd", 0), evidence_chunks=len(pack.chunks),
        assessments=len(all_assessments), violations=n_viols,
    )

    if req.include_evidence:
        response["evidence_sources"] = [
            {"source_id": s.source_id, "title": s.title, "url": s.canonical_url, "tier": s.tier}
            for s in pack.sources
        ]
        # Use latest combined_evidence (post-boost) — not the stale pre-boost snapshot
        response["evidence_chunks"] = combined_evidence

    # Cache successful response for future identical requests
    if response.get("status") == "ok":
        response_cache.put(scenario_text, countries, req.use_web, response)

    return response


# ═══════════════════════════════════════════════════════════════════════
#  FEEDBACK ENDPOINT
# ═══════════════════════════════════════════════════════════════════════

class FeedbackRequest(BaseModel):
    endpoint: str = Field(..., pattern="^(chat|scenario)$", description="Endpoint: 'chat' or 'scenario'")
    request_text: str = Field(..., min_length=1, max_length=5000)
    response_json: str = Field("", max_length=50000)
    rating: int = Field(..., ge=1, le=5, description="Rating from 1 to 5")
    comment: str = Field("", max_length=2000)


@app.post("/feedback")
async def submit_feedback(req: FeedbackRequest):
    # Rating range now enforced by Pydantic Field(ge=1, le=5)
    if not os.path.exists(CURATED_DB_PATH):
        raise HTTPException(500, "Database not initialized.")

    con = None
    try:
        con = sqlite3.connect(CURATED_DB_PATH)
        con.execute(
            "INSERT INTO feedback(endpoint, request_text, response_json, rating, comment, created_at) VALUES(?,?,?,?,?,?)",
            (req.endpoint, safe_truncate(sanitize_text(req.request_text), 5000), req.response_json[:50000],
             req.rating, safe_truncate(sanitize_text(req.comment), 2000), time.strftime("%Y-%m-%dT%H:%M:%SZ")),
        )
        con.commit()
    except Exception as e:
        logger.error(f"Feedback save failed: {e}")
        raise HTTPException(500, "Failed to save feedback. Please try again.")
    finally:
        if con:
            con.close()

    return {"status": "ok", "message": "Feedback recorded. Thank you."}


@app.get("/feedback/summary")
async def feedback_summary():
    if not os.path.exists(CURATED_DB_PATH):
        return {"total": 0, "avg_rating": 0, "by_endpoint": {}}
    con = None
    try:
        con = sqlite3.connect(CURATED_DB_PATH)
        con.row_factory = sqlite3.Row
        total = con.execute("SELECT COUNT(*) FROM feedback").fetchone()[0]
        avg = con.execute("SELECT AVG(rating) FROM feedback").fetchone()[0] or 0
        by_ep = con.execute(
            "SELECT endpoint, COUNT(*) as cnt, AVG(rating) as avg_r FROM feedback GROUP BY endpoint"
        ).fetchall()
        low = con.execute(
            "SELECT endpoint, request_text, comment, rating, created_at FROM feedback WHERE rating <= 2 ORDER BY created_at DESC LIMIT 10"
        ).fetchall()
    except Exception:
        return {"total": 0, "avg_rating": 0, "by_endpoint": {}}
    finally:
        if con:
            con.close()

    return {
        "total": total,
        "avg_rating": round(avg, 2),
        "by_endpoint": {r["endpoint"]: {"count": r["cnt"], "avg_rating": round(r["avg_r"], 2)} for r in by_ep},
        "low_ratings": [dict(r) for r in low],
    }


# ═══════════════════════════════════════════════════════════════════════
#  DATA FRESHNESS ENDPOINT
# ═══════════════════════════════════════════════════════════════════════

@app.get("/admin/data-status")
async def data_status():
    if not os.path.exists(CURATED_DB_PATH):
        return {"status": "no_database", "needs_reingest": True}

    con = None
    try:
        con = sqlite3.connect(CURATED_DB_PATH)
        chunks = con.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
        sources = con.execute("SELECT COUNT(*) FROM sources").fetchone()[0]
        try:
            objectives = con.execute("SELECT COUNT(*) FROM objectives").fetchone()[0]
        except Exception:
            objectives = 0
        try:
            embeddings = con.execute("SELECT COUNT(*) FROM chunk_embeddings").fetchone()[0]
        except Exception:
            embeddings = 0
        try:
            meta = {r[0]: r[1] for r in con.execute("SELECT key, value FROM ingestion_meta").fetchall()}
        except Exception:
            meta = {}
    except Exception as e:
        return {"status": "error", "error": str(e)}
    finally:
        if con:
            con.close()

    needs_objectives = objectives == 0 and chunks > 0
    needs_embeddings = embeddings == 0 and chunks > 0
    needs_reingest = chunks == 0

    return {
        "status": "ok",
        "chunks": chunks,
        "sources": sources,
        "objectives": objectives,
        "embeddings": embeddings,
        "ingestion_meta": meta,
        "needs_reingest": needs_reingest,
        "needs_objectives": needs_objectives,
        "needs_embeddings": needs_embeddings,
        "recommendations": (
            (["Run: python scripts/ingest_curated.py"] if needs_reingest else [])
            + (["Run: python scripts/build_objectives.py --mode heuristic"] if needs_objectives else [])
            + (["Run: python scripts/build_embeddings.py"] if needs_embeddings else [])
        ),
    }


# ═══════════════════════════════════════════════════════════════════════
#  LIFECYCLE EVENTS — lifespan is defined above and passed to FastAPI()
# ═══════════════════════════════════════════════════════════════════════
