"""
Arctic Policy Intelligence Engine — FastAPI Server

Layer 6:  REST API
Layer 15: Serves browser dashboard

Start: uvicorn src.api.app:app --host 0.0.0.0 --port 8000
Dashboard: http://localhost:8000
API docs: http://localhost:8000/docs
"""

import json
import logging
import os
import sys
import traceback
from typing import Optional

# ─── OpenMP Conflict Prevention ───────────────────────────────
# Prevent hard crash when reranker (PyTorch) and numpy load different OpenMP runtimes
os.environ.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")

# ─── Path Setup ────────────────────────────────────────────────
_SRC = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

# ─── Logging Setup ────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
# Quiet noisy libs
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)
logging.getLogger("openai").setLevel(logging.WARNING)

logger = logging.getLogger(__name__)


def create_app():
    from fastapi import FastAPI, HTTPException, Request
    from fastapi.middleware.cors import CORSMiddleware
    from fastapi.responses import HTMLResponse, JSONResponse
    from pydantic import BaseModel

    # Load .env first (before reading any env vars)
    try:
        from dotenv import load_dotenv
        load_dotenv()
    except ImportError:
        pass

    from pipeline.arctic_pipeline import ArcticPolicyEngine
    from config.settings import PipelineConfig

    app = FastAPI(
        title="Arctic Policy Intelligence Engine",
        version="5.0.0",
        description="15-Layer Arctic Policy Compliance Analysis Pipeline",
    )

    # CORS — use explicit origins when credentials are enabled;
    # fall back to permissive only for local development
    _cors_origins = [x.strip() for x in os.environ.get("CORS_ORIGINS", "http://localhost:8000,http://127.0.0.1:8000").split(",")]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # ─── Rate Limiting ────────────────────────────────────────
    _rate_limit = {}  # ip → [timestamps]
    try:
        RATE_LIMIT_MAX = int(os.environ.get("API_RATE_LIMIT", "10"))  # requests per minute
    except (ValueError, TypeError):
        logger.warning("Invalid API_RATE_LIMIT value, defaulting to 10")
        RATE_LIMIT_MAX = 10
    RATE_LIMIT_WINDOW = 60  # seconds

    # ─── API Key Auth (optional) ──────────────────────────────
    API_KEY = os.environ.get("API_SECRET_KEY", "")  # empty = no auth required

    @app.middleware("http")
    async def auth_and_rate_limit(request: Request, call_next):
        path = request.url.path
        method = request.method
        
        # Skip auth for dashboard, health, docs, and static
        if path in ("/", "/docs", "/openapi.json", "/favicon.ico") or path == "/api/v1/health":
            return await call_next(request)

        # Skip auth for OPTIONS (CORS preflight)
        if method == "OPTIONS":
            return await call_next(request)

        # API key check (only if API_SECRET_KEY is set)
        if API_KEY and path.startswith("/api/"):
            key = request.headers.get("X-API-Key", request.query_params.get("api_key", ""))
            if key != API_KEY:
                return JSONResponse(status_code=401, content={"error": "Invalid or missing API key"})

        # Rate limiting for evaluation and stream endpoints
        if path in ("/api/v1/scenarios/evaluate", "/api/v1/scenarios/stream"):
            import time as _time
            client_ip = request.client.host if request.client else "unknown"
            now = _time.time()
            
            # Periodic cleanup: evict IPs with no recent activity (every ~100 requests)
            if len(_rate_limit) > 100 and hash(client_ip) % 100 == 0:
                cleaned = {}
                for ip, ts_list in _rate_limit.items():
                    recent = [t for t in ts_list if now - t < RATE_LIMIT_WINDOW]
                    if recent:
                        cleaned[ip] = recent
                    # else: evict IP entirely
                _rate_limit.clear()
                _rate_limit.update(cleaned)
            
            timestamps = _rate_limit.get(client_ip, [])
            timestamps = [t for t in timestamps if now - t < RATE_LIMIT_WINDOW]
            if len(timestamps) >= RATE_LIMIT_MAX:
                return JSONResponse(status_code=429, content={"error": f"Rate limit exceeded. Max {RATE_LIMIT_MAX} evaluations per minute."})
            timestamps.append(now)
            _rate_limit[client_ip] = timestamps

        return await call_next(request)

    # ─── .env Validation ─────────────────────────────────────
    # (Already loaded at top of create_app)
    _api_key = os.environ.get("OPENAI_API_KEY", "")
    if not _api_key or _api_key.startswith("sk-...") or len(_api_key) < 10:
        logger.warning("⚠ OPENAI_API_KEY is missing or invalid — engine will use stub mode (no real LLM calls)")
    else:
        logger.info("✓ OpenAI API key detected")

    # ─── Engine Singleton ──────────────────────────────────────
    _engine = None

    def get_engine():
        nonlocal _engine
        if _engine is None:
            config = PipelineConfig.from_env()
            # Use in-memory DBs if paths don't exist
            for db_attr in ["metadata_store", "observability"]:
                cfg = getattr(config, db_attr)
                for field_name in dir(cfg):
                    if field_name.endswith("_path") or field_name.endswith("_db_path"):
                        path = getattr(cfg, field_name)
                        if path and path != ":memory:":
                            parent = os.path.dirname(path)
                            if parent:
                                os.makedirs(parent, exist_ok=True)
            _engine = ArcticPolicyEngine(config)
            logger.info("Engine initialized")
        return _engine

    # ─── Arctic Relevance Gate ─────────────────────────────────

    _ARCTIC_KEYWORDS = {
        # Geography
        "arctic", "north pole", "northern sea route", "northwest passage",
        "bering", "barents", "beaufort", "chukchi", "greenland", "svalbard",
        "nunavut", "alaska", "siberia", "nordic", "scandinavian", "polar",
        "high north", "circumpolar", "subarctic",
        # Countries (Arctic 8)
        "united states", "us ", "usa", "russia", "russian", "canada", "canadian",
        "norway", "norwegian", "denmark", "danish", "finland", "finnish",
        "sweden", "swedish", "iceland", "icelandic",
        # Policy / military / diplomatic
        "sovereignty", "territorial", "maritime", "naval", "military",
        "icebreaker", "coast guard", "nato", "sanctions", "treaty",
        "unclos", "exclusive economic zone", "eez", "continental shelf",
        "freedom of navigation", "territorial waters", "shipping lane",
        "embargo", "blockade", "patrol", "deployment", "escalation",
        "alliance", "bilateral", "multilateral", "diplomacy", "diplomatic",
        # Resources / environment
        "oil", "gas", "drilling", "pipeline", "mineral", "fishing",
        "indigenous", "climate", "ice", "permafrost", "glacier",
        "environmental", "conservation", "pollution",
        # Actions / scenarios
        "policy", "violation", "compliance", "conflict", "dispute",
        "restrict", "prohibit", "enforce", "sanction", "boycott",
        "invade", "occupy", "annex", "claim", "negotiate",
        "department", "agency", "government", "federal",
    }

    def _is_arctic_relevant(text: str) -> bool:
        """Check if input text is related to Arctic policy/geopolitics."""
        lower = text.lower()
        return any(kw in lower for kw in _ARCTIC_KEYWORDS)

    # ─── Request Models ────────────────────────────────────────

    class ScenarioRequest(BaseModel):
        scenario: str
        countries: Optional[list[str]] = None
        enable_web_search: bool = True

    class IngestRequest(BaseModel):
        source_dir: str
        country: str = ""
        source_type: str = ""
        department: str = ""

    class CorrectionRequest(BaseModel):
        statement_id: str
        field_name: str
        new_value: str
        reviewer: str = ""
        note: str = ""

    class CompareRequest(BaseModel):
        run_a_id: str
        run_b_id: str

    # ─── Dashboard (Layer 15) ──────────────────────────────────

    @app.get("/", response_class=HTMLResponse)
    async def dashboard():
        gui_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "gui", "index.html")
        if os.path.exists(gui_path):
            with open(gui_path, "r", encoding="utf-8") as f:
                return HTMLResponse(content=f.read())
        return HTMLResponse(content="<h1>Arctic Policy Engine</h1><p>Dashboard not found. API available at /docs</p>")

    # ─── Health & Status ───────────────────────────────────────

    @app.get("/api/v1/health")
    async def health():
        return {"status": "healthy", "version": "5.0.0", "layers": 15}

    @app.get("/api/v1/status")
    async def status():
        try:
            engine = get_engine()
            return engine.status()
        except Exception as e:
            return {"error": str(e), "status": "degraded"}

    @app.get("/api/v1/costs")
    async def costs():
        engine = get_engine()
        return engine.cost_report()

    # ─── Scenario Evaluation ───────────────────────────────────

    _IRRELEVANT_MSG = (
        "This doesn't appear to be an Arctic policy scenario. "
        "Please describe a geopolitical action, military deployment, trade restriction, "
        "or policy decision involving Arctic nations (US, Russia, Canada, Norway, Denmark, Finland, Sweden, Iceland)."
    )

    @app.post("/api/v1/scenarios/evaluate")
    async def evaluate_scenario(req: ScenarioRequest):
        if not _is_arctic_relevant(req.scenario):
            raise HTTPException(status_code=400, detail=_IRRELEVANT_MSG)
        try:
            engine = get_engine()
            result = engine.run_scenario(
                scenario_prompt=req.scenario,
                countries=req.countries,
                enable_web_search=req.enable_web_search,
            )
            return result.to_dict()
        except Exception as e:
            logger.error(f"Evaluation failed: {traceback.format_exc()}")
            raise HTTPException(status_code=500, detail=str(e))

    # ─── Streaming Evaluation (SSE) ──────────────────────────

    @app.post("/api/v1/scenarios/stream")
    async def stream_scenario(req: ScenarioRequest):
        from fastapi.responses import StreamingResponse
        import time as _time

        if not _is_arctic_relevant(req.scenario):
            def reject():
                yield f"data: {json.dumps({'stage': 'error', 'message': _IRRELEVANT_MSG})}\n\n"
            return StreamingResponse(reject(), media_type="text/event-stream")

        def generate():
            try:
                engine = get_engine()
                countries = req.countries or [
                    "United States", "Russia", "Canada", "Norway",
                    "Denmark", "Finland", "Sweden", "Iceland"
                ]

                # Stage 1: Fact extraction
                yield f"data: {json.dumps({'stage': 'facts', 'message': 'Extracting scenario facts...'})}\n\n"
                t0 = _time.time()
                facts = engine.generation._extract_facts(req.scenario)
                fact_dicts = [{"step_number": f.step_number, "action": f.action, "actor": f.actor, "location": f.location} for f in facts]
                yield f"data: {json.dumps({'stage': 'facts_done', 'facts': fact_dicts, 'time': round(_time.time()-t0, 2)})}\n\n"

                # Stage 2: Retrieval
                yield f"data: {json.dumps({'stage': 'retrieval', 'message': 'Searching knowledge base...'})}\n\n"
                t0 = _time.time()
                fact_queries = [f.action[:200] for f in facts if f.action and len(f.action) > 20]
                latencies = {}
                evidence, web_context, latencies = engine._parallel_retrieve(
                    req.scenario, countries, req.enable_web_search, latencies,
                    extra_queries=fact_queries,
                )
                evidence.web_context = [ctx.to_dict() if hasattr(ctx, 'to_dict') else ctx for ctx in web_context]
                # Build policy source list for frontend
                policy_sources = []
                for p in evidence.matched_policies[:20]:
                    policy_sources.append({
                        "doc_id": p.doc_id or "",
                        "country": p.country or "",
                        "department": p.department or "",
                        "subject": (p.subject or "")[:100],
                        "action": (p.action or "")[:150],
                        "evidence_quote": (p.evidence_quote or "")[:200],
                        "score": round(evidence.retrieval_scores.get(p.statement_id, 0), 4),
                    })
                web_source_list = []
                for ctx in web_context[:10]:
                    if hasattr(ctx, 'to_dict'):
                        cd = ctx.to_dict()
                    elif isinstance(ctx, dict):
                        cd = ctx
                    else:
                        cd = {}
                    web_source_list.append({
                        "title": cd.get("title", ""),
                        "url": cd.get("url", ""),
                        "snippet": (cd.get("snippet", "") or "")[:200],
                        "source_domain": cd.get("source_domain", ""),
                    })
                yield f"data: {json.dumps({'stage': 'retrieval_done', 'policies_found': len(evidence.matched_policies), 'web_sources': len(web_context), 'time_kb': round(latencies.get('retrieve', 0), 2), 'time_web': round(latencies.get('web_search', 0), 2), 'time': round(latencies.get('retrieve', 0) + latencies.get('web_search', 0), 2), 'policy_sources': policy_sources, 'web_source_list': web_source_list})}\n\n"

                # Stage 3: Evaluation
                yield f"data: {json.dumps({'stage': 'evaluation', 'message': 'Evaluating against policies...'})}\n\n"
                t0 = _time.time()
                run_result = engine.generation.run_scenario(
                    req.scenario, evidence, countries=countries, prefetched_facts=facts
                )
                eval_time = round(_time.time() - t0, 2)

                # Stream each evaluation as it's available
                for ev in run_result.evaluations:
                    ev_dict = ev.to_dict() if hasattr(ev, 'to_dict') else ev.__dict__
                    yield f"data: {json.dumps({'stage': 'eval_item', 'evaluation': ev_dict})}\n\n"

                yield f"data: {json.dumps({'stage': 'evaluation_done', 'total_evals': len(run_result.evaluations), 'time': eval_time})}\n\n"

                # Stage 4: Analysis (conflicts, precedents, risk)
                yield f"data: {json.dumps({'stage': 'analysis', 'message': 'Detecting conflicts and scoring risk...'})}\n\n"
                import uuid as _uuid
                run_id = str(_uuid.uuid4())
                run_result.run_id = run_id
                run_result.scenario_prompt = req.scenario
                run_result.countries_analyzed = countries
                run_result.web_references = getattr(evidence, 'web_context', []) or []

                engine._calibrate_confidence(run_result.evaluations, evidence)
                conflicts = engine.conflict_detector.detect(run_result.evaluations)
                run_result.policy_conflicts = [c.to_dict() if hasattr(c, 'to_dict') else c.__dict__ for c in conflicts]
                precedents = engine.precedent_matcher.match(req.scenario, countries)
                run_result.precedents_matched = precedents
                risk = engine.risk_scorer.score(run_result.evaluations, conflicts, precedents)
                chains = engine.explainability.build_chains(run_result)
                report = engine.compliance_engine.assemble(run_result.evaluations, conflicts, precedents, risk, run_id=run_id)
                run_result.compliance_report = report
                run_result.stage_latencies = latencies
                run_result.stage_latencies["evaluate"] = eval_time

                # Cache (use tuple format to match arctic_pipeline.py)
                import time
                engine._run_cache[run_id] = (time.time(), run_result)
                engine.warehouse.record_run(run_result)

                # Final result
                yield f"data: {json.dumps({'stage': 'complete', 'result': run_result.to_dict()})}\n\n"

            except Exception as e:
                logger.error(f"Stream failed: {traceback.format_exc()}")
                yield f"data: {json.dumps({'stage': 'error', 'message': str(e)})}\n\n"

        return StreamingResponse(generate(), media_type="text/event-stream")

    # ─── Run History ───────────────────────────────────────────

    @app.get("/api/v1/runs")
    async def list_runs():
        engine = get_engine()
        return engine.list_runs()

    @app.get("/api/v1/runs/{run_id}")
    async def get_run(run_id: str):
        engine = get_engine()
        result = engine.get_run(run_id)
        if not result:
            raise HTTPException(status_code=404, detail="Run not found")
        return result.to_dict()

    @app.get("/api/v1/runs/{run_id}/export")
    async def export_run(run_id: str):
        engine = get_engine()
        result = engine.get_run(run_id)
        if not result:
            raise HTTPException(status_code=404, detail="Run not found")
        exported = engine.export(result)
        return {"files": exported}

    @app.get("/api/v1/runs/{run_id}/report")
    async def run_report(run_id: str):
        engine = get_engine()
        result = engine.get_run(run_id)
        if not result:
            raise HTTPException(status_code=404, detail="Run not found")
        markdown = engine.build_report(result)
        return {"markdown": markdown}

    @app.post("/api/v1/runs/compare")
    async def compare_runs(req: CompareRequest):
        engine = get_engine()
        return engine.diff_runs(req.run_a_id, req.run_b_id)

    # ─── Knowledge Base ────────────────────────────────────────

    @app.post("/api/v1/kb/ingest")
    async def ingest_documents(req: IngestRequest):
        engine = get_engine()
        stats = engine.build_knowledge_base(
            source_dir=req.source_dir,
            country=req.country,
            source_type=req.source_type,
            department=req.department,
        )
        return stats

    @app.post("/api/v1/kb/bulk-ingest")
    async def bulk_ingest(req: IngestRequest):
        engine = get_engine()
        stats = engine.bulk_ingest(
            source_dir=req.source_dir,
            country=req.country,
            source_type=req.source_type,
            department=req.department,
        )
        return stats

    @app.get("/api/v1/kb/status")
    async def kb_status():
        engine = get_engine()
        return engine.indexer.status()

    # ─── Corrections ───────────────────────────────────────────

    @app.post("/api/v1/corrections")
    async def apply_correction(req: CorrectionRequest):
        engine = get_engine()
        result = engine.apply_correction(
            req.statement_id, req.field_name, req.new_value, req.reviewer, req.note
        )
        if not result:
            raise HTTPException(status_code=404, detail="Statement not found")
        return result.to_dict()

    @app.get("/api/v1/corrections/{statement_id}")
    async def correction_history(statement_id: str):
        engine = get_engine()
        return engine.get_correction_history(statement_id)

    # ─── Country Analysis ──────────────────────────────────────

    @app.get("/api/v1/countries/{code}")
    async def country_detail(code: str):
        engine = get_engine()
        profile = engine.get_country_profile(code)
        patterns = engine.get_country_patterns(code)
        return {"profile": profile, "patterns": patterns}

    # ─── Analytics Warehouse ───────────────────────────────────

    @app.get("/api/v1/warehouse/violations")
    async def warehouse_violations():
        engine = get_engine()
        return engine.warehouse.get_violations_by_country()

    @app.get("/api/v1/warehouse/risk-trend")
    async def warehouse_risk_trend():
        engine = get_engine()
        return engine.warehouse.get_risk_trend()

    @app.get("/api/v1/warehouse/conflicts")
    async def warehouse_conflicts():
        engine = get_engine()
        return engine.warehouse.get_conflict_matrix()

    @app.get("/api/v1/warehouse/stats")
    async def warehouse_stats():
        engine = get_engine()
        return engine.warehouse.get_total_stats()

    return app


# ─── Create App ────────────────────────────────────────────────
try:
    app = create_app()
except Exception as e:
    logger.error(f"App creation failed: {e}")
    # Minimal fallback app
    from fastapi import FastAPI
    app = FastAPI()

    @app.get("/")
    async def fallback():
        return {"error": "Engine failed to initialize", "detail": str(e)}

    @app.get("/api/v1/health")
    async def fallback_health():
        return {"status": "error", "detail": str(e)}
