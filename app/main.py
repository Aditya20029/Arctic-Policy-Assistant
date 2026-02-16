import asyncio
import os
import sqlite3
import logging
import time
from collections import defaultdict

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app.config import (
    OPENAI_API_KEY, TAVILY_API_KEY, CURATED_DB_PATH,
    ANSWER_MODEL, VERIFY_MODEL, ESCALATE_MODEL,
    PARSER_MODEL, EVALUATOR_MODEL, COMPOSER_MODEL,
    ANSWER_REASONING_EFFORT,
    CURATED_TIMEOUT_S, WEB_TIMEOUT_S, ANSWER_TIMEOUT_S, VERIFY_TIMEOUT_S, SCENARIO_TIMEOUT_S,
    load_allowlist_domains, API_KEY, RATE_LIMIT_PER_MINUTE,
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
from app.retrievers.relationships import get_allies_opponents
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

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger(__name__)

app = FastAPI(title="Policy Bot POC", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# ── Auth + Rate Limiting Middleware ──
_rate_counters: dict[str, list[float]] = {}  # IP -> list of request timestamps


@app.middleware("http")
async def auth_and_rate_limit(request: Request, call_next):
    path = request.url.path

    # Skip auth/rate-limit for health, static, docs, dashboard, and CORS preflight
    if path in ("/", "/health", "/docs", "/openapi.json", "/redoc") or path.startswith("/static"):
        return await call_next(request)
    if request.method == "OPTIONS":
        return await call_next(request)

    # API Key auth (if API_KEY is set)
    if API_KEY:
        provided = request.headers.get("x-api-key", "") or request.query_params.get("api_key", "")
        if provided != API_KEY:
            return JSONResponse(status_code=401, content={"detail": "Invalid or missing API key. Set x-api-key header."})

    # Rate limiting (per IP, sliding window)
    client_ip = request.client.host if request.client else "unknown"
    now = time.time()
    window = 60.0  # 1 minute
    if client_ip not in _rate_counters:
        _rate_counters[client_ip] = []
    # Prune old timestamps
    _rate_counters[client_ip] = [t for t in _rate_counters[client_ip] if now - t < window]
    if len(_rate_counters[client_ip]) >= RATE_LIMIT_PER_MINUTE:
        return JSONResponse(status_code=429, content={"detail": f"Rate limit exceeded ({RATE_LIMIT_PER_MINUTE}/min). Try again shortly."})
    _rate_counters[client_ip].append(now)

    # Periodically prune stale IPs to prevent memory leak (every ~100 requests)
    if len(_rate_counters) > 100:
        stale = [ip for ip, ts in _rate_counters.items() if not ts or (now - max(ts)) > window]
        for ip in stale:
            del _rate_counters[ip]

    return await call_next(request)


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
    question: str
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
    question = req.question.strip()
    if not question:
        raise HTTPException(400, "Empty question.")
    if len(question) > 5000:
        raise HTTPException(400, "Question too long (max 5000 characters).")

    logger.info(f"▶ CHAT  q={question[:80]}...  web={req.use_web}")
    allowlist = load_allowlist_domains()

    # ── Job 1 & 2: retrieval (parallel — curated + web at the same time) ──
    t_ret = time.time()

    curated_task = asyncio.create_task(
        asyncio.wait_for(
            asyncio.to_thread(curated_retrieve, CURATED_DB_PATH, question, 12),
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
        logger.error(f"  ├ Answer LLM timed out after {ANSWER_TIMEOUT_S}s")
        raise HTTPException(504, "Answer generation timed out. Try again.")
    except Exception as e:
        logger.error(f"  ├ Answer LLM failed: {e}")
        raise HTTPException(500, f"Answer generation failed: {e}")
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

    # ── Job 3b: Verifier LLM ──
    t_ver = time.time()
    try:
        verdict = await asyncio.wait_for(
            verify_answer(OPENAI_API_KEY, VERIFY_MODEL, draft, pack),
            timeout=VERIFY_TIMEOUT_S,
        )
    except Exception as e:
        logger.warning(f"  ├ Verifier failed: {e} — assuming ok")
        verdict = {"ok": True, "issues": []}
    logger.info(f"  ├ Verify ({VERIFY_MODEL}): ok={verdict.get('ok')}  ({time.time()-t_ver:.2f}s)")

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
                return {
                    **draft,
                    "verified": False,
                    "verifier_warnings": _verifier_warnings(verdict),
                    "citation_details": render_citation_details(pack, cited_ids),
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
    return {
        **draft,
        "citation_details": render_citation_details(pack, cited_ids),
        "diagnostics": {**pack.diagnostics, "verifier": verdict, "total_ms": total_ms, "cost": cost_info},
    }


# ═══════════════════════════════════════════════════════════════════════
#  SCENARIO ANALYSIS ENDPOINT
# ═══════════════════════════════════════════════════════════════════════

class ScenarioRequest(BaseModel):
    scenario_text: str
    use_web: bool = True
    include_evidence: bool = False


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
    scenario_text = req.scenario_text.strip()
    if not scenario_text:
        raise HTTPException(400, "Empty scenario.")
    if len(scenario_text) > 5000:
        raise HTTPException(400, "Scenario too long (max 5000 characters).")

    logger.info(f"▶ SCENARIO  text={scenario_text[:80]}...")

    # ── Stage 1: Parse scenario (gpt-5-nano) ──
    t_parse = time.time()
    try:
        parsed = await asyncio.wait_for(
            parse_scenario(OPENAI_API_KEY, PARSER_MODEL, scenario_text),
            timeout=15.0,
        )
    except Exception as e:
        logger.error(f"  ├ Parser failed: {e}")
        raise HTTPException(500, f"Scenario parser failed: {e}")

    scenario_summary = parsed.get("scenario_summary", scenario_text[:200])
    actions = parsed.get("actions", [])
    raw_countries = parsed.get("countries_involved", [])

    # Normalize country names to match DB convention
    COUNTRY_NORM = {
        "united states": "US", "usa": "US", "u.s.": "US", "u.s.a.": "US",
        "america": "US", "american": "US", "us navy": "US", "us government": "US",
        "russian federation": "Russia", "russian": "Russia", "moscow": "Russia",
        "kingdom of denmark": "Denmark", "denmark (greenland)": "Denmark",
        "greenland": "Denmark", "danish": "Denmark", "greenlandic": "Denmark",
        "faroe islands": "Denmark", "faroese": "Denmark",
        "people's republic of china": "China", "prc": "China",
        "chinese": "China", "beijing": "China",
        "norwegian": "Norway", "oslo": "Norway",
        "canadian": "Canada", "ottawa": "Canada",
        "swedish": "Sweden", "stockholm": "Sweden",
        "finnish": "Finland", "helsinki": "Finland",
        "icelandic": "Iceland", "reykjavik": "Iceland",
        "united kingdom": "UK", "britain": "UK", "british": "UK",
    }
    # Known valid DB country names
    VALID_COUNTRIES = {"US", "Russia", "Norway", "Denmark", "Sweden", "Finland", "Iceland", "Canada", "China"}
    countries = []
    for c in raw_countries:
        key = c.strip().lower()
        # Skip long parenthetical meta-strings from the parser
        if len(key) > 40:
            # Try to extract individual country names from the string
            for vc in VALID_COUNTRIES:
                if vc.lower() in key and vc not in countries:
                    countries.append(vc)
            continue
        # Handle parenthetical variants like "Denmark (Greenland)"
        norm = COUNTRY_NORM.get(key)
        if norm is None:
            base = key.split("(")[0].strip().split("/")[0].strip()
            norm = COUNTRY_NORM.get(base, c.strip())
        # Only keep if it maps to a valid DB country
        if norm in VALID_COUNTRIES and norm not in countries:
            countries.append(norm)

    logger.info(f"  ├ Parsed: {len(actions)} actions, {len(countries)} countries  ({time.time()-t_parse:.2f}s)")

    if not countries:
        countries = ["US", "Russia", "Norway"]

    # ── Stage 2a: Retrieve objectives + evidence (parallel) ──
    t_ret = time.time()

    # Build a search query from scenario summary + actions
    # Tavily has a 400-char query limit, so truncate smartly
    action_terms = " ".join(a.get("action", "") for a in actions[:3])
    search_query = f"{scenario_summary} {action_terms}"

    # Parallel: objectives + curated chunks + web (all at once for max coverage)
    async def get_objectives():
        return await asyncio.to_thread(retrieve_objectives, CURATED_DB_PATH, search_query, countries, 40)

    async def get_curated():
        return await asyncio.to_thread(curated_retrieve, CURATED_DB_PATH, search_query, 20, countries)

    obj_task = asyncio.create_task(get_objectives())
    curated_task = asyncio.create_task(get_curated())

    # Web search for scenarios — multi-query for comprehensive coverage
    # Accuracy > latency: generous timeout for advanced search+extract
    web_task = None
    if req.use_web:
        allowlist = load_allowlist_domains()
        web_task = asyncio.create_task(
            asyncio.wait_for(
                multi_query_web_search(scenario_summary, actions, countries, allowlist, TAVILY_API_KEY),
                timeout=45.0,
            )
        )

    try:
        objectives = await obj_task
    except Exception as e:
        logger.warning(f"  ├ Objectives retrieval failed: {e}")
        objectives = []
    try:
        curated_pack = await curated_task
    except Exception as e:
        logger.warning(f"  ├ Scenario curated retrieval failed: {e}")
        curated_pack = EvidencePack(sources=[], chunks=[], diagnostics={"curated_error": str(e)})

    pack = curated_pack
    # Always merge web results when available (no threshold gating)
    if web_task:
        try:
            web_pack = await web_task
            pack = merge_packs(curated_pack, web_pack)
            logger.info(f"  ├ Web: {len(web_pack.chunks)} chunks merged")
        except Exception as e:
            logger.info(f"  ├ Web: failed ({type(e).__name__}: {e})")

    # ── Feature 1: Objective-aware web search for under-evidenced objectives ──
    if req.use_web and objectives and pack.chunks:
        try:
            obj_dicts_for_search = [
                {"country": o.country, "agency": o.agency, "objective_text": o.objective_text}
                for o in objectives
            ]
            ev_dicts_for_search = [{"source_id": c.source_id, "text": c.text} for c in pack.chunks]
            obj_web_pack = await asyncio.wait_for(
                objective_aware_web_search(
                    obj_dicts_for_search, ev_dicts_for_search,
                    load_allowlist_domains(), TAVILY_API_KEY, max_queries=3,
                ),
                timeout=30.0,
            )
            if obj_web_pack.chunks:
                pack = merge_packs(pack, obj_web_pack)
                logger.info(f"  ├ Objective-aware web: {len(obj_web_pack.chunks)} extra chunks")
        except Exception as e:
            logger.info(f"  ├ Objective-aware web: skipped ({type(e).__name__}: {e})")

    logger.info(f"  ├ Retrieval: {len(objectives)} objectives, {len(pack.chunks)} evidence chunks  ({time.time()-t_ret:.2f}s)")

    # Hard rule: no evidence + no objectives → insufficient
    if not pack.chunks and not objectives:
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
    try:
        pack = await asyncio.wait_for(rerank_chunks(OPENAI_API_KEY, search_query, pack), timeout=10.0)
    except Exception as e:
        logger.warning(f"  ├ Scenario reranker failed/timed out: {e} — using original order")

    # ── Stage 2b: Evaluate objectives in parallel batches (gpt-5-nano) ──
    t_eval = time.time()

    valid_source_ids = {s.source_id for s in pack.sources}
    # Also add source_ids from objectives
    for obj in objectives:
        valid_source_ids.add(obj.source_id)

    evidence_chunks_dicts = [{"source_id": c.source_id, "text": c.text} for c in pack.chunks]

    # ── Feature 4: Source quality weighting — authoritative sources ranked higher ──
    combined_evidence = boost_evidence_by_source_quality(evidence_chunks_dicts, pack.sources)
    objectives_dicts = [
        {
            "objective_id": o.objective_id,
            "country": o.country,
            "agency": o.agency,
            "objective_text": o.objective_text,
            "source_id": o.source_id,
        }
        for o in objectives
    ]

    # Pre-filter: keep top objectives per country, exclude Unknown/unmapped
    MAX_OBJ_PER_COUNTRY = 16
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

    # Per-country evidence relevance: prioritize chunks mentioning the country
    def _rank_evidence_for_country(country: str, all_evidence: list[dict], max_chunks: int = 30) -> list[dict]:
        """Reorder evidence to prioritize chunks relevant to this country."""
        country_lower = country.lower()
        # Get country aliases for matching
        aliases = {country_lower}
        alias_map = {
            "us": {"united states", "american", "u.s."},
            "russia": {"russian", "russian federation"},
            "norway": {"norwegian", "svalbard", "barents"},
            "denmark": {"danish", "greenland"},
            "canada": {"canadian"},
            "china": {"chinese", "prc", "beijing"},
            "sweden": {"swedish"}, "finland": {"finnish"}, "iceland": {"icelandic"},
        }
        aliases.update(alias_map.get(country_lower, set()))

        relevant = []
        other = []
        for chunk in all_evidence:
            text_lower = chunk.get("text", "").lower()
            if any(a in text_lower for a in aliases):
                relevant.append(chunk)
            else:
                other.append(chunk)
        # Country-relevant chunks first, then general evidence
        return (relevant + other)[:max_chunks]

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
    for country, task in summarize_tasks.items():
        try:
            country_evidence_cache[country] = await asyncio.wait_for(task, timeout=10.0)
        except Exception as e:
            logger.info(f"  ├ Summarization for {country}: skipped ({e})")
            country_evidence_cache[country] = _rank_evidence_for_country(country, combined_evidence)

    # Multi-batch: split large country objective sets into batches of EVAL_BATCH_SIZE
    EVAL_BATCH_SIZE = 8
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
    for res in eval_results:
        if isinstance(res, Exception):
            logger.warning(f"  ├ Eval batch failed: {res}")
            continue
        all_assessments.extend(res)

    # Filter out NOT_RELEVANT — they add noise and bloat the response
    relevant_assessments = [a for a in all_assessments if a["verdict"] != "NOT_RELEVANT"]

    # ── Feature 5: Confidence thresholding — remove low-confidence verdicts ──
    MIN_CONFIDENCE = 0.4
    before_thresh = len(relevant_assessments)
    relevant_assessments = [
        a for a in relevant_assessments
        if a.get("confidence", 0) >= MIN_CONFIDENCE or a["verdict"] == "INSUFFICIENT_EVIDENCE"
    ]
    filtered_by_conf = before_thresh - len(relevant_assessments)
    logger.info(f"  ├ Evaluated: {len(all_assessments)} total, {len(relevant_assessments)} relevant, {filtered_by_conf} low-confidence filtered  ({time.time()-t_eval:.2f}s)")

    # ── Stage 2c: Get stakeholder relationships ──
    stakeholders = await asyncio.to_thread(get_allies_opponents, CURATED_DB_PATH, countries)

    # ── Stage 3: Compose report (gpt-5-mini) — uses only relevant assessments ──
    t_compose = time.time()
    try:
        report = await asyncio.wait_for(
            compose_report(
                OPENAI_API_KEY, COMPOSER_MODEL,
                scenario_summary, actions, relevant_assessments,
                stakeholders, list(valid_source_ids),
                reasoning_effort=ANSWER_REASONING_EFFORT,
            ),
            timeout=20.0,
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

    # ── Stage 4: Structured analysis ──
    t_analysis = time.time()

    # Build violations by country
    violations_by_country = defaultdict(list)
    for a in relevant_assessments:
        if a["verdict"] == "CONFLICT":
            violations_by_country[a["country"]].append(a)

    # Structured cross-country conflict detection
    structured_conflicts = detect_cross_country_conflicts(relevant_assessments, actions)

    # Policy gap detection
    policy_gaps = detect_policy_gaps(all_assessments, actions)

    # Structured risk scoring
    # Merge LLM-generated cross-country impacts with structured conflicts for risk input
    all_cross_impacts = report.get("cross_country_impacts", []) + [c.to_dict() for c in structured_conflicts]
    risk = compute_risk(relevant_assessments, all_cross_impacts, scenario_text=scenario_text)

    analysis_ms = round((time.time() - t_analysis) * 1000)
    logger.info(f"  ├ Analysis: {len(structured_conflicts)} conflicts, {len(policy_gaps)} gaps, risk={risk.overall.value} ({risk.overall_score:.2f})  ({analysis_ms}ms)")

    # ── Collect all cited source_ids for server-side rendering ──
    all_cited = set()
    for a in relevant_assessments:
        all_cited.update(a.get("citations", []))
    for impact in report.get("cross_country_impacts", []):
        all_cited.update(impact.get("citations", []))
    for entry in stakeholders.get("allies", []) + stakeholders.get("opponents", []):
        all_cited.update(entry.get("citations", []))
    for cf in structured_conflicts:
        all_cited.update(cf.citations)

    citation_details = _render_citation_details_from_db(list(all_cited))

    # Merge web source details from the evidence pack (DB only has curated sources)
    db_ids = {cd["source_id"] for cd in citation_details}
    for s in pack.sources:
        if s.source_id in all_cited and s.source_id not in db_ids:
            citation_details.append({
                "source_id": s.source_id,
                "title": s.title,
                "url": s.canonical_url,
                "tier": s.tier,
            })

    total_ms = round((time.time() - t_start) * 1000)
    n_viols = sum(len(v) for v in violations_by_country.values())
    logger.info(f"  └ Done  {total_ms}ms  assessments={len(all_assessments)}  violations={n_viols}  risk={risk.overall.value}")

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
        "stakeholders": stakeholders,
        "citations": list(all_cited),
        "citation_details": citation_details,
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
        response["evidence_chunks"] = evidence_chunks_dicts

    return response


# ═══════════════════════════════════════════════════════════════════════
#  FEEDBACK ENDPOINT
# ═══════════════════════════════════════════════════════════════════════

class FeedbackRequest(BaseModel):
    endpoint: str  # "chat" or "scenario"
    request_text: str
    response_json: str = ""
    rating: int  # 1-5
    comment: str = ""


@app.post("/feedback")
async def submit_feedback(req: FeedbackRequest):
    if req.rating < 1 or req.rating > 5:
        raise HTTPException(400, "Rating must be 1-5.")
    if not os.path.exists(CURATED_DB_PATH):
        raise HTTPException(500, "Database not initialized.")

    con = None
    try:
        con = sqlite3.connect(CURATED_DB_PATH)
        con.execute(
            "INSERT INTO feedback(endpoint, request_text, response_json, rating, comment, created_at) VALUES(?,?,?,?,?,?)",
            (req.endpoint, req.request_text[:5000], req.response_json[:50000],
             req.rating, req.comment[:2000], time.strftime("%Y-%m-%dT%H:%M:%SZ")),
        )
        con.commit()
    except Exception as e:
        raise HTTPException(500, f"Failed to save feedback: {e}")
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
