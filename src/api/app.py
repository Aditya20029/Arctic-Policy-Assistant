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

    from pipeline.arctic_pipeline import ArcticPolicyEngine
    from config.settings import PipelineConfig

    app = FastAPI(
        title="Arctic Policy Intelligence Engine",
        version="5.0.0",
        description="15-Layer Arctic Policy Compliance Analysis Pipeline",
    )

    # CORS
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # ─── Rate Limiting ────────────────────────────────────────
    _rate_limit = {}  # ip → [timestamps]
    RATE_LIMIT_MAX = int(os.environ.get("API_RATE_LIMIT", "10"))  # requests per minute
    RATE_LIMIT_WINDOW = 60  # seconds

    # ─── API Key Auth (optional) ──────────────────────────────
    API_KEY = os.environ.get("API_SECRET_KEY", "")  # empty = no auth required

    @app.middleware("http")
    async def auth_and_rate_limit(request: Request, call_next):
        path = request.url.path
        # Skip auth for dashboard, health, docs, and static
        if path in ("/", "/docs", "/openapi.json", "/favicon.ico") or path == "/api/v1/health":
            return await call_next(request)

        # API key check (only if API_SECRET_KEY is set)
        if API_KEY and path.startswith("/api/"):
            key = request.headers.get("X-API-Key", request.query_params.get("api_key", ""))
            if key != API_KEY:
                return JSONResponse(status_code=401, content={"error": "Invalid or missing API key"})

        # Rate limiting for evaluation endpoint
        if path == "/api/v1/scenarios/evaluate":
            import time as _time
            client_ip = request.client.host if request.client else "unknown"
            now = _time.time()
            timestamps = _rate_limit.get(client_ip, [])
            timestamps = [t for t in timestamps if now - t < RATE_LIMIT_WINDOW]
            if len(timestamps) >= RATE_LIMIT_MAX:
                return JSONResponse(status_code=429, content={"error": f"Rate limit exceeded. Max {RATE_LIMIT_MAX} evaluations per minute."})
            timestamps.append(now)
            _rate_limit[client_ip] = timestamps

        return await call_next(request)

    # ─── .env Validation ─────────────────────────────────────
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
            with open(gui_path, "r") as f:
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

    @app.post("/api/v1/scenarios/evaluate")
    async def evaluate_scenario(req: ScenarioRequest):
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
