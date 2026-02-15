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
    _rate_limit_last_cleanup = [0.0]  # mutable container for nonlocal access
    _RATE_LIMIT_CLEANUP_INTERVAL = 60  # seconds between cleanups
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
            
            # Deterministic cleanup: evict stale IPs every CLEANUP_INTERVAL seconds
            if now - _rate_limit_last_cleanup[0] > _RATE_LIMIT_CLEANUP_INTERVAL:
                cleaned = {}
                for ip, ts_list in _rate_limit.items():
                    recent = [t for t in ts_list if now - t < RATE_LIMIT_WINDOW]
                    if recent:
                        cleaned[ip] = recent
                _rate_limit.clear()
                _rate_limit.update(cleaned)
                _rate_limit_last_cleanup[0] = now
            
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

    @app.get("/api/v1/health/deep")
    async def health_deep():
        """F-12: Deep health check — probes each pipeline layer."""
        checks = {}
        overall = "healthy"
        
        try:
            engine = get_engine()
        except Exception as e:
            return {"status": "unhealthy", "error": f"Engine init failed: {e}", "checks": {}}
        
        # 1. Metadata store
        try:
            count = engine.metadata.count()
            checks["metadata_store"] = {"status": "ok", "statements": count}
        except Exception as e:
            checks["metadata_store"] = {"status": "error", "error": str(e)}
            overall = "degraded"
        
        # 2. Vector index (FAISS)
        try:
            idx_count = len(engine.indexer.id_to_statement)
            checks["vector_index"] = {"status": "ok", "indexed_vectors": idx_count}
        except Exception as e:
            checks["vector_index"] = {"status": "error", "error": str(e)}
            overall = "degraded"
        
        # 3. BM25 index
        try:
            bm25_size = engine.retrieval.bm25.corpus_size
            checks["bm25_index"] = {"status": "ok", "corpus_size": bm25_size}
        except Exception as e:
            checks["bm25_index"] = {"status": "error", "error": str(e)}
            overall = "degraded"
        
        # 4. LLM client
        try:
            client_type = type(engine.generation.extraction_client).__name__
            eval_type = type(engine.generation.evaluation_client).__name__
            checks["llm_clients"] = {
                "status": "ok",
                "extraction": client_type,
                "evaluation": eval_type,
            }
            if "Stub" in client_type or "Stub" in eval_type:
                checks["llm_clients"]["status"] = "stub"
                checks["llm_clients"]["warning"] = "Using stub clients — no real LLM calls"
        except Exception as e:
            checks["llm_clients"] = {"status": "error", "error": str(e)}
            overall = "degraded"
        
        # 5. Audit log
        try:
            audit_count = engine.audit_log.count()
            checks["audit_log"] = {"status": "ok", "total_events": audit_count}
        except Exception as e:
            checks["audit_log"] = {"status": "error", "error": str(e)}
            overall = "degraded"
        
        # 6. Analytics warehouse
        try:
            wh_stats = engine.warehouse.get_total_stats()
            checks["warehouse"] = {"status": "ok", **wh_stats}
        except Exception as e:
            checks["warehouse"] = {"status": "error", "error": str(e)}
            overall = "degraded"
        
        # 7. Retrieval cache stats
        try:
            r_stats = engine.retrieval.get_stats()
            checks["retrieval_cache"] = {
                "status": "ok",
                "cache_hits": r_stats.get("cache_hits", 0),
                "cache_misses": r_stats.get("cache_misses", 0),
                "cache_size": r_stats.get("cache_size", 0),
            }
        except Exception as e:
            checks["retrieval_cache"] = {"status": "error", "error": str(e)}
        
        return {"status": overall, "version": "5.0.0", "layers": 15, "checks": checks}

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
                for event in engine.run_scenario_streaming(
                    req.scenario, countries=countries,
                    enable_web_search=req.enable_web_search
                ):
                    yield f"data: {json.dumps(event)}\n\n"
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
