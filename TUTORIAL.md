# Arctic Policy Intelligence Engine — Complete Guide

## Table of Contents
1. [What This Project Does](#what-this-project-does)
2. [Quick Start](#quick-start)
3. [Repository Map — Where Everything Lives](#repository-map--where-everything-lives)
4. [Three Ways to Use the Engine](#three-ways-to-use-the-engine)
   - [A. Browser Dashboard (Chat UI)](#a-browser-dashboard-chat-ui)
   - [B. REST API](#b-rest-api)
   - [C. Python API](#c-python-api)
5. [How the Pipeline Works](#how-the-pipeline-works)
6. [Architecture — 15 Layers](#architecture--15-layers)
7. [Configuration Reference](#configuration-reference)
8. [Data & Knowledge Base](#data--knowledge-base)
9. [Testing & Benchmarks](#testing--benchmarks)
10. [Input Validation & Security](#input-validation--security)
11. [Stub Mode — Running Without an API Key](#stub-mode--running-without-an-api-key)
12. [Docker Deployment](#docker-deployment)
13. [Key Design Decisions](#key-design-decisions)
14. [Cost Model](#cost-model)
15. [Troubleshooting](#troubleshooting)

---

## What This Project Does

The Arctic Policy Intelligence Engine is a full-stack AI system designed for a **US executive** evaluating geopolitical actions in the Arctic. Given a scenario (e.g., "Deploy icebreakers to the Bering Strait"), it:

1. **Ingests** 450+ policy documents from 8 Arctic jurisdictions
2. **Indexes** them into a FAISS vector store (6,623 vectors) + BM25 keyword index
3. **Retrieves** relevant policies using adaptive hybrid search with query expansion
4. **Enriches** with real-time web search (OpenAI responses API)
5. **Evaluates** per-country compliance (violation / support / uncertain) using GPT-4o
6. **Analyzes** US department impact, foreign country stance, cross-country conflicts, and historical precedents
7. **Scores** risk across 8 dimensions (sovereignty, treaty, military, cascade, maritime, environmental, diplomatic, economic)
8. **Reports** with full explainability chains, exportable in JSON/CSV/Markdown

The dashboard shows two key views:
- **US Department Impact** — which US departments/agencies are involved and whether the action violates their policies
- **Foreign Country Impact** — how Arctic nations respond (opposes US / supports US / neutral)

---

## Quick Start

### Prerequisites
- **Python 3.10+**
- **Java 21** (for Pyserini BM25) — optional, pure-Python fallback available
- **OpenAI API key** — optional, stub mode works without it

### 1. Install Dependencies
```bash
pip install -r requirements.txt
```

### 2. Set Up Environment
```bash
cp .env.example .env
# Edit .env and add your OpenAI API key:
# OPENAI_API_KEY=sk-...
```

The `.env.example` file (`/.env.example`) contains:
```
OPENAI_API_KEY=sk-...
EXTRACTION_MODEL=gpt-4o-mini
EVALUATION_MODEL=gpt-4o
EMBEDDING_MODEL=text-embedding-3-small
EMBEDDER_TYPE=openai
```

### 3. Start the Server
```bash
export KMP_DUPLICATE_LIB_OK=TRUE
export PYTHONPATH=src
uvicorn src.api.app:app --host 0.0.0.0 --port 8000
```
> On macOS with Homebrew Java: `export JAVA_HOME=/opt/homebrew/opt/openjdk@21/libexec/openjdk.jdk/Contents/Home`

### 4. Open the Dashboard
Navigate to **http://localhost:8000** — the chat-style dashboard loads automatically.

---

## Repository Map — Where Everything Lives

```
Capstone/
│
├── src/                              # ──── ALL SOURCE CODE ────
│   │
│   ├── api/
│   │   └── app.py                    # FastAPI server — all endpoints, rate limiting,
│   │                                 #   auth middleware, Arctic relevance gate,
│   │                                 #   SSE streaming, engine singleton
│   │
│   ├── gui/
│   │   └── index.html                # Browser dashboard — single-file chat UI
│   │                                 #   (HTML + CSS + JS, no build step needed)
│   │
│   ├── config/
│   │   └── settings.py               # All 12 config dataclasses, pricing table,
│   │                                 #   cost estimator, env-override classmethod
│   │
│   ├── models/
│   │   └── schemas.py                # 15+ dataclasses (PolicyStatement, ScenarioResult,
│   │                                 #   Evaluation, ComplianceReport, RiskDimension, etc.)
│   │
│   ├── pipeline/
│   │   ├── arctic_pipeline.py        # MAIN ORCHESTRATOR — wires all 15 layers,
│   │   │                             #   parallel retrieval, confidence calibration,
│   │   │                             #   run caching, history, export
│   │   │
│   │   ├── ingestion/                # ── Layers 1-3: Document Ingestion ──
│   │   │   ├── ingest.py             #   7-format parser (PDF, HTML, DOCX, TXT, JSON, CSV, XML)
│   │   │   ├── validator.py          #   File validation (magic bytes, encoding, size)
│   │   │   ├── version_tracker.py    #   SHA-256 dedup + version tracking (SQLite)
│   │   │   ├── bulk_loader.py        #   Batch processor with checkpoint/resume
│   │   │   ├── url_downloader.py     #   Async URL downloader (httpx)
│   │   │   └── manifest_builder.py   #   .docx URL manifest parser
│   │   │
│   │   ├── extraction/               # ── Policy Extraction ──
│   │   │   ├── extract.py            #   Rule-based pre-filter + LLM extraction (GPT-4o-mini)
│   │   │   └── pattern_mapper.py     #   Historical precedent extraction
│   │   │
│   │   ├── indexing/                 # ── Layers 4-5: Embedding & Indexing ──
│   │   │   ├── index.py              #   OpenAI/SBERT/Stub embedders + FAISS IndexFlatIP
│   │   │   └── metadata_store.py     #   SQLite metadata with correction support
│   │   │
│   │   ├── retrieval/                # ── Layer 7: Hybrid Retrieval ──
│   │   │   ├── retrieve.py           #   Hybrid engine: adaptive fusion (query-aware BM25/vector
│   │   │   │                         #     weights), query expansion, country canonicalization,
│   │   │   │                         #     RRF score fusion, diversity enforcement
│   │   │   ├── bm25_retriever.py     #   Pyserini (Lucene) + pure-Python BM25 fallback
│   │   │   ├── reranker.py           #   Cross-encoder reranker (ms-marco-MiniLM-L-6-v2)
│   │   │   └── live_context.py       #   Web search enrichment (domain whitelist, scoring)
│   │   │
│   │   ├── generation/               # ── Layer 10, 14: LLM Evaluation & Export ──
│   │   │   ├── generate.py           #   Split-provider LLM engine:
│   │   │   │                         #     - Fact extraction (GPT-4o-mini)
│   │   │   │                         #     - US-centric evaluation (GPT-4o)
│   │   │   │                         #     - JSON fix retries, confidence clamping
│   │   │   │                         #     - ResilientClient (429 quota → stub fallback)
│   │   │   ├── export.py             #   JSON / CSV / Markdown export
│   │   │   └── report_builder.py     #   Compliance briefing builder
│   │   │
│   │   └── analysis/                 # ── Layers 8-9, 11: Analysis ──
│   │       ├── conflict_detector.py  #   Cross-country contradictions, cascade effects
│   │       ├── precedent_matcher.py  #   Historical precedent matching (keyword + SBERT)
│   │       ├── risk_scorer.py        #   8-dimension weighted risk scoring (0-100)
│   │       ├── compliance_engine.py  #   Final report assembly + LLM executive summary
│   │       └── explainability.py     #   Full reasoning chain builder
│   │
│   ├── utils/                        # ── Layers 12-13: Observability & Utilities ──
│   │   ├── audit_log.py              #   SQLite audit trail (every pipeline event)
│   │   ├── analytics_warehouse.py    #   5-table BI warehouse (runs, violations, risks, etc.)
│   │   ├── web_search.py             #   GPT web search (sync + async wrappers)
│   │   ├── retry.py                  #   Retry with exponential backoff + quota bypass
│   │   └── registry.py               #   Plugin registry pattern
│   │
│   └── __init__.py
│
├── data/                             # ──── DATA & INDEXES ────
│   ├── raw/                          #   450 downloaded policy documents
│   │   ├── Arctic_Council/           #     ~50 files
│   │   ├── EU/                       #     EU policy docs
│   │   ├── Iceland/                  #     Icelandic policy docs
│   │   ├── NATO/                     #     NATO Arctic strategy docs
│   │   ├── Nordic/                   #     Nordic cooperation docs
│   │   ├── Norway/                   #     Norwegian policy docs
│   │   ├── Russia/                   #     Russian policy docs
│   │   ├── Sweden/                   #     Swedish policy docs
│   │   └── USA/                      #     US policy docs (largest set)
│   ├── indexes/                      #   Pre-built search indexes
│   │   ├── faiss.index               #     FAISS vector index (6,623 vectors, ~39MB)
│   │   ├── faiss.index.ids.json      #     Chunk IDs + texts + metadata (~17MB)
│   │   ├── bm25.pkl                  #     BM25 keyword index (~31MB)
│   │   ├── metadata.db               #     SQLite metadata store
│   │   ├── audit.db                  #     Audit trail database
│   │   └── warehouse.db              #     Analytics warehouse database
│   ├── manifests/
│   │   ├── url_manifest.json         #   565 source URLs for document download
│   │   └── download_report.json      #   Download results log
│   └── outputs/                      #   Exported reports (JSON, CSV, Markdown)
│
├── tests/                            # ──── TESTS ────
│   └── unit/
│       └── test_golden_run.py        #   103 unit + regression tests
│
├── evaluation/                       # ──── BENCHMARKS ────
│   ├── benchmark.py                  #   8 ground-truth scenario benchmark
│   ├── eval_bm25.py                  #   Retrieval strategy evaluation
│   └── results/
│       ├── benchmark_report.json     #   Last benchmark results (JSON)
│       └── benchmark_report.md       #   Last benchmark results (Markdown)
│
├── docker/                           # ──── DOCKER CONFIGS ────
│   ├── app/Dockerfile                #   App-specific Dockerfile
│   ├── database/init.sql             #   DB init script
│   └── nginx/nginx.conf              #   Nginx reverse proxy config
│
├── docs/
│   └── GAP_ANALYSIS.md               #   Architecture gap analysis document
│
├── .env.example                      # Environment variable template
├── .gitignore                        # Git ignore rules
├── pytest.ini                        # Pytest config (excludes test_live_llm.py)
├── requirements.txt                  # Python dependencies
├── setup.py                          # pip-installable package setup
├── Dockerfile                        # Multi-stage production Docker build
├── docker-compose.yml                # One-command deployment
├── nginx.conf                        # Root-level nginx config
├── example_usage.py                  # Python API demo script (works without API key)
├── test_live_llm.py                  # Live LLM integration test (requires API key)
├── TUTORIAL.md                       # This file
├── README.md                         # Project overview & quick reference
└── LICENSE                           # MIT License
```

---

## Three Ways to Use the Engine

### A. Browser Dashboard (Chat UI)

**File:** `src/gui/index.html` (served at `http://localhost:8000`)

The dashboard is a **chat-style interface** with two panels:

| Panel | Description |
|-------|-------------|
| **Left — Chat** | Type your Arctic action, see streaming progress (fact extraction → retrieval → evaluation → analysis) |
| **Right — Visuals** | Risk gauge, stat cards, US department cards, foreign country impact cards, conflicts, executive summary |

**How to use:**
1. Start the server (`uvicorn src.api.app:app --port 8000`)
2. Open `http://localhost:8000`
3. The top bar shows connection status and KB count (e.g., "6,617 policies")
4. Type an Arctic scenario in the chat input (e.g., "Deploy Coast Guard icebreakers to enforce fishing regulations in the Bering Strait")
5. Click **ANALYZE** (or press Enter)
6. Watch streaming progress in the chat: facts → retrieval → per-country evaluations → final report
7. Visuals panel populates with risk gauge, US department impact, foreign country stances, conflicts, and executive summary

**Input validation:** The engine rejects non-Arctic queries (e.g., "what is today's date") with a helpful error message guiding you to describe an Arctic policy scenario.

**What the visuals show:**
- **Risk Score** — 0-100 gauge with color-coded severity (green/yellow/orange/red)
- **Stats** — violations, supports, conflicts, precedents count
- **US Department Impact** — cards for each department showing violation/support/uncertain
- **Foreign Country Impact** — cards per country showing opposes_us/supports_us/neutral stance
- **Conflicts** — cross-country policy conflicts with explanations
- **Executive Summary** — LLM-generated briefing with recommendations
- **Sources** — KB policies and web sources the engine consulted

---

### B. REST API

**File:** `src/api/app.py` — **Interactive docs at `http://localhost:8000/docs`**

#### Core Endpoints

| Method | Endpoint | Description |
|--------|----------|-------------|
| `GET` | `/api/v1/health` | Health check (`{"status":"healthy","version":"5.0.0","layers":15}`) |
| `GET` | `/api/v1/status` | Engine status (policies indexed, models, reranker, etc.) |
| `GET` | `/api/v1/costs` | API cost report for current session |

#### Scenario Evaluation

| Method | Endpoint | Description |
|--------|----------|-------------|
| `POST` | `/api/v1/scenarios/evaluate` | Synchronous evaluation — returns full JSON result |
| `POST` | `/api/v1/scenarios/stream` | **Streaming evaluation (SSE)** — real-time progress events |

**Request body** (both endpoints):
```json
{
  "scenario": "Russia restricts Northern Sea Route transit for foreign vessels",
  "countries": ["United States", "Russia", "Norway"],
  "enable_web_search": true
}
```
- `countries` — optional, defaults to all Arctic 8
- `enable_web_search` — optional, defaults to `true`

**Streaming endpoint** returns Server-Sent Events with stages: `facts` → `facts_done` → `retrieval` → `retrieval_done` → `eval_item` (per country) → `evaluation_done` → `analysis` → `complete`

**Example — synchronous:**
```bash
curl -X POST http://localhost:8000/api/v1/scenarios/evaluate \
  -H "Content-Type: application/json" \
  -d '{"scenario": "US deploys military icebreakers to the Arctic"}'
```

**Example — streaming:**
```bash
curl -X POST http://localhost:8000/api/v1/scenarios/stream \
  -H "Content-Type: application/json" \
  -d '{"scenario": "US deploys military icebreakers to the Arctic"}'
```

#### Run History

| Method | Endpoint | Description |
|--------|----------|-------------|
| `GET` | `/api/v1/runs` | List all past evaluation runs |
| `GET` | `/api/v1/runs/{run_id}` | Get a specific run's full result |
| `GET` | `/api/v1/runs/{run_id}/export` | Export run as JSON/CSV/Markdown files |
| `GET` | `/api/v1/runs/{run_id}/report` | Get formatted Markdown compliance report |
| `POST` | `/api/v1/runs/compare` | Compare two runs side-by-side |

#### Knowledge Base Management

| Method | Endpoint | Description |
|--------|----------|-------------|
| `POST` | `/api/v1/kb/ingest` | Ingest documents from a directory |
| `POST` | `/api/v1/kb/bulk-ingest` | Bulk ingest with checkpoint/resume |
| `GET` | `/api/v1/kb/status` | KB status (vector count, metadata stats) |

**Ingest request body:**
```json
{
  "source_dir": "data/raw/NewCountry",
  "country": "NewCountry",
  "source_type": "government",
  "department": "Ministry of Foreign Affairs"
}
```

#### Corrections & Country Analysis

| Method | Endpoint | Description |
|--------|----------|-------------|
| `POST` | `/api/v1/corrections` | Apply a correction to a policy statement |
| `GET` | `/api/v1/corrections/{statement_id}` | Get correction history for a statement |
| `GET` | `/api/v1/countries/{code}` | Country profile + violation patterns |

#### Analytics Warehouse

| Method | Endpoint | Description |
|--------|----------|-------------|
| `GET` | `/api/v1/warehouse/stats` | Total run stats (runs, violations, avg risk) |
| `GET` | `/api/v1/warehouse/violations` | Violations broken down by country |
| `GET` | `/api/v1/warehouse/risk-trend` | Risk score trend over time |
| `GET` | `/api/v1/warehouse/conflicts` | Conflict frequency matrix |

#### Authentication & Rate Limiting
- **API Key** (optional): Set `API_SECRET_KEY` env var → pass `X-API-Key` header
- **Rate Limit**: 10 evaluations/minute per IP (configurable via `API_RATE_LIMIT` env var)

---

### C. Python API

**File:** `example_usage.py` — runnable demo script

```python
import sys, os
sys.path.insert(0, "src")
from dotenv import load_dotenv
load_dotenv()

from config.settings import PipelineConfig
from pipeline.arctic_pipeline import ArcticPolicyEngine

# Initialize engine (auto-loads pre-built index with 6,617 policies)
engine = ArcticPolicyEngine(PipelineConfig.from_env())

# Run a scenario
result = engine.run_scenario(
    "Russia restricts Northern Sea Route transit",
    countries=["United States", "Russia", "Norway"],
    enable_web_search=True,
)

# Access results
report = result.compliance_report
print(f"Risk: {report.risk_level} ({report.risk_score}/100)")
print(f"Violations: {report.total_violations}")
print(f"Conflicts: {len(result.policy_conflicts)}")
print(f"Executive Summary: {report.executive_summary}")

for ev in result.evaluations:
    print(f"  {ev.country}: {ev.evaluation} ({ev.confidence:.0%})")

# Export results
engine.export(result)  # Writes to data/outputs/
```

**Key classes you can use directly:**

| Class | File | Purpose |
|-------|------|---------|
| `ArcticPolicyEngine` | `src/pipeline/arctic_pipeline.py` | Main orchestrator — `run_scenario()`, `build_knowledge_base()`, `export()` |
| `PipelineConfig` | `src/config/settings.py` | All configuration — `from_env()`, `budget_config()`, `premium_config()` |
| `RetrievalEngine` | `src/pipeline/retrieval/retrieve.py` | Direct hybrid search — `search(query, countries)` |
| `GenerationEngine` | `src/pipeline/generation/generate.py` | Direct LLM evaluation — `run_scenario(scenario, evidence)` |
| `ConflictDetector` | `src/pipeline/analysis/conflict_detector.py` | Direct conflict detection — `detect(evaluations)` |
| `RiskScorer` | `src/pipeline/analysis/risk_scorer.py` | Direct risk scoring — `score(evaluations, conflicts, precedents)` |

---

## How the Pipeline Works

### Scenario Evaluation Flow

When you submit "Russia restricts Northern Sea Route transit":

```
1. INPUT VALIDATION (~0ms)
   └── Arctic relevance gate: reject non-Arctic queries (keyword check)

2. FACT EXTRACTION (GPT-4o-mini, ~1-2s)
   Input:  "Russia restricts Northern Sea Route transit"
   Output: [{ step: 1, action: "restricts Northern Sea Route transit",
              actor: "Russia", location: "Northern Sea Route" }]

3. QUERY EXPANSION (GPT-4o-mini, ~1s, gated by config)
   Input:  "restricts Northern Sea Route transit"
   Output: ["UNCLOS Article 234 Northern Sea Route",
            "Russia Federal Law NSR transit permit"]

4. PARALLEL RETRIEVAL (~6-9s)
   ├── FAISS Vector Search (adaptive weight, semantic matching)
   ├── BM25 Keyword Search (adaptive weight, exact term matching)
   ├── Adaptive Fusion (query-aware BM25/vector weights via RRF)
   ├── Cross-Encoder Reranker (ms-marco-MiniLM-L-6-v2)
   ├── Country Canonicalization (US/USA/United States → United States)
   └── Document Diversity (max 2 chunks per source doc)
   Result: 13-15 diverse policy documents from the KB

5. WEB SEARCH (parallel with retrieval, ~9-12s, 15s timeout)
   ├── Route through LiveContextEngine (domain whitelist)
   ├── Generate targeted queries from scenario
   └── Return 8-12 web results with URLs and snippets

6. GPT-4o EVALUATION (~12-16s)
   ├── US-Centric Prompt: "You are advising a US executive..."
   ├── Per-Country Evaluation: violation/support/uncertain
   ├── US Department Impact: which agencies are affected
   ├── Foreign Stance: opposes_us/supports_us/neutral
   ├── JSON Fix Retries: Up to 3 attempts with GPT-4o-mini
   └── Confidence Calibration: adjust based on evidence quality

7. ANALYSIS (~0.1s)
   ├── Conflict Detection: cross-country contradictions, cascades
   ├── Precedent Matching: historical event similarity (keyword + SBERT)
   ├── Risk Scoring: 8 dimensions, weighted average, severity floors
   └── Explainability: full reasoning chains

8. REPORT ASSEMBLY
   ├── Compliance Report: executive summary, recommendations
   ├── Audit Log: every stage recorded to SQLite
   └── Analytics Warehouse: run stored for trend analysis

Total: ~25-35s per scenario (live mode)
```

---

## Architecture — 15 Layers

```
┌─────────────────────────────────────────────────────────────┐
│               15-LAYER PRODUCTION PIPELINE                    │
├─────────────────────────────────────────────────────────────┤
│                                                               │
│  ┌─ INGESTION ─────────────┐                                 │
│  │ L1  7-Format Doc Parser  │  Supported: PDF, HTML, DOCX,   │
│  │ L2  Validation Gate      │  TXT, JSON, CSV, XML            │
│  │ L3  Version Tracking     │  SHA-256 dedup, SQLite           │
│  └──────────────────────────┘                                 │
│                                                               │
│  ┌─ INDEXING ──────────────┐                                 │
│  │ L4  Embedding (1536d)    │  OpenAI / SBERT / Stub          │
│  │ L5  FAISS Vector Index   │  6,623 vectors, IndexFlatIP     │
│  └──────────────────────────┘                                 │
│                                                               │
│  ┌─ RETRIEVAL & ENRICHMENT ────────────────────────────────┐ │
│  │ L7  Hybrid Retrieval                                      │ │
│  │     ├── Adaptive Fusion (query-aware BM25/vector weights) │ │
│  │     ├── LLM Query Expansion (GPT-4o-mini, gated)         │ │
│  │     ├── Country Canonicalization                          │ │
│  │     ├── Cross-Encoder Reranker                            │ │
│  │     ├── Document Diversity (max 2/doc)                    │ │
│  │     └── Web Search (LiveContextEngine, domain whitelist)  │ │
│  └───────────────────────────────────────────────────────────┘ │
│                                                               │
│  ┌─ ANALYSIS ──────────────────────────────────────────────┐ │
│  │ L8  Conflict Detection + Precedent Matching              │ │
│  │ L9  8-Dimension Risk Scoring (0-100)                     │ │
│  │ L10 Dual-LLM Evaluation (4o-mini extract, 4o evaluate)   │ │
│  │ L11 Explainability Chains                                │ │
│  └───────────────────────────────────────────────────────────┘ │
│                                                               │
│  ┌─ DELIVERY ──────────────────────────────────────────────┐ │
│  │ L6  FastAPI Server (20+ endpoints, SSE streaming)        │ │
│  │ L12 Audit Log (SQLite event trail)                       │ │
│  │ L13 Analytics Warehouse (5 BI tables)                    │ │
│  │ L14 Export (JSON, CSV, Markdown)                         │ │
│  │ L15 Browser Dashboard (chat UI, no build step)           │ │
│  └───────────────────────────────────────────────────────────┘ │
│                                                               │
│  Models: GPT-4o-mini ($0.15/M) | GPT-4o ($2.50/M)           │
│  Embeddings: text-embedding-3-small | Web: GPT-4o responses  │
└─────────────────────────────────────────────────────────────┘
```

---

## Configuration Reference

**File:** `src/config/settings.py`

All configuration lives in 12 dataclasses under `PipelineConfig`. Override via environment variables or programmatically.

### Environment Variables

| Variable | Default | Description |
|----------|---------|-------------|
| `OPENAI_API_KEY` | — | Required for live LLM and embeddings |
| `EXTRACTION_MODEL` | `gpt-4o-mini` | Model for policy/fact extraction |
| `EXTRACTION_PROVIDER` | `openai` | Provider: `openai` or `anthropic` |
| `EVALUATION_MODEL` | `gpt-4o` | Model for scenario evaluation |
| `EVALUATION_PROVIDER` | `openai` | Provider: `openai` or `anthropic` |
| `EMBEDDING_MODEL` | `text-embedding-3-small` | Embedding model |
| `EMBEDDER_TYPE` | `openai` | Embedder: `openai`, `sbert`, or `stub` |
| `VECTOR_STORE` | `faiss` | Vector store: `faiss` or `stub` |
| `RERANKER_ENABLED` | `true` | Enable/disable cross-encoder reranker |
| `RERANKER_MODEL` | `cross-encoder/ms-marco-MiniLM-L-6-v2` | Reranker model |
| `API_SECRET_KEY` | — | Optional API key for endpoint auth |
| `API_RATE_LIMIT` | `10` | Max evaluations per minute per IP |

### Config Presets

```python
from config.settings import PipelineConfig

# Default — cost-optimized for capstone
config = PipelineConfig.from_env()

# Budget preset
config = PipelineConfig.budget_config()

# Premium preset — Claude Sonnet for everything
config = PipelineConfig.premium_config()
```

### Key Config Knobs

| Config Class | Field | Default | Notes |
|-------------|-------|---------|-------|
| `RetrievalConfig` | `vector_weight` | `0.7` | Base vector weight (adaptive fusion may override) |
| `RetrievalConfig` | `keyword_weight` | `0.3` | Base BM25 weight |
| `RetrievalConfig` | `enable_query_expansion` | `true` | LLM query expansion (costs ~$0.001/query) |
| `RetrievalConfig` | `max_expansion_queries` | `2` | Cap on expanded queries |
| `RetrievalConfig` | `score_threshold` | `0.001` | Min RRF score to include |
| `GenerationConfig` | `temperature` | `0.1` | Evaluation creativity (0.0 = deterministic) |
| `GenerationConfig` | `max_tokens` | `4096` | Max output tokens for evaluation |
| `GenerationConfig` | `max_json_retries` | `3` | JSON parse fix attempts |
| `LiveContextConfig` | `web_search_enabled` | `true` | Enable web enrichment |
| `LiveContextConfig` | `max_web_results` | `5` | Max web results per search |
| `AnalysisConfig` | `cascade_depth` | `3` | Conflict cascade analysis depth |

---

## Data & Knowledge Base

### Pre-Built Index
The repo includes a pre-built FAISS index with **6,623 vectors** from **450 policy documents** across 8 jurisdictions. It auto-loads on engine startup from `data/indexes/`.

### Knowledge Base Files

| File | Size | Contents |
|------|------|----------|
| `data/indexes/faiss.index` | ~39MB | FAISS vector index (1536d embeddings) |
| `data/indexes/faiss.index.ids.json` | ~17MB | Chunk IDs, texts, and metadata |
| `data/indexes/bm25.pkl` | ~31MB | BM25 keyword index |
| `data/indexes/metadata.db` | varies | SQLite metadata store |
| `data/raw/` | varies | 450 source documents organized by country |
| `data/manifests/url_manifest.json` | — | 565 source URLs for downloading |

### Adding New Documents

**Option 1 — Python API:**
```python
engine.build_knowledge_base("data/raw/NewCountry", country="NewCountry")
```

**Option 2 — REST API:**
```bash
curl -X POST http://localhost:8000/api/v1/kb/ingest \
  -H "Content-Type: application/json" \
  -d '{"source_dir": "data/raw/NewCountry", "country": "NewCountry"}'
```

**Option 3 — Bulk ingest with resume:**
```bash
curl -X POST http://localhost:8000/api/v1/kb/bulk-ingest \
  -H "Content-Type: application/json" \
  -d '{"source_dir": "data/raw/NewCountry", "country": "NewCountry"}'
```

**Option 4 — Manifest pipeline:**
```python
engine.ingest_from_manifest("data/manifests/url_manifest.json", download=True)
```

---

## Testing & Benchmarks

**Test file:** `tests/unit/test_golden_run.py` — **103 tests**
**Config:** `pytest.ini` — excludes `test_live_llm.py` from default collection

### Run All Unit Tests
```bash
PYTHONPATH=src python3 -m pytest tests/ -v --tb=short
```

### Run Specific Test Class
```bash
PYTHONPATH=src python3 -m pytest tests/unit/test_golden_run.py::TestRegressions -v
```

### What's Tested
- **Golden run tests** — Full pipeline end-to-end with stubs
- **Regression tests** — Stub fact extraction parsing, BM25 rebuild loop prevention, best-score merge, malformed confidence handling, country canonicalization, query expansion gating, BM25 alias matching
- **Component tests** — Ingestion, extraction, indexing, retrieval, generation, analysis, conflict detection, risk scoring

### Pipeline Benchmark (8 ground truth scenarios)
```bash
PYTHONPATH=src python evaluation/benchmark.py
PYTHONPATH=src python evaluation/benchmark.py --live --report  # Full with metrics
```

### Retrieval Strategy Evaluation
```bash
PYTHONPATH=src python evaluation/eval_bm25.py --verbose --report
```

### Live LLM Integration Test (requires API key)
```bash
PYTHONPATH=src python test_live_llm.py
```

---

## Input Validation & Security

### Arctic Relevance Gate
**File:** `src/api/app.py` — `_is_arctic_relevant()`

Both `/evaluate` and `/stream` endpoints reject queries that don't contain Arctic-related keywords. The gate checks for ~80 keywords covering:
- **Geography** — arctic, north pole, northern sea route, northwest passage, bering, svalbard, etc.
- **Arctic 8 countries** — united states, russia, canada, norway, denmark, finland, sweden, iceland
- **Policy/military** — sovereignty, territorial, maritime, nato, treaty, sanctions, embargo, etc.
- **Resources** — oil, gas, drilling, fishing, indigenous, climate, etc.

Irrelevant queries get a helpful error: _"This doesn't appear to be an Arctic policy scenario. Please describe a geopolitical action..."_

### XSS Prevention
**File:** `src/gui/index.html`
- All dynamic LLM/web content escaped via `esc()` before `innerHTML` injection
- CSS class allowlisting via `safeClass()` to prevent class injection
- URL validation via `safeUrl()` (http/https only) for outbound links
- `rel="noopener noreferrer"` on all external links

### Stream Hardening
- `resp.ok` and `resp.body` guards on SSE fetch
- Explicit error parsing for non-200 responses
- Graceful error display in chat on connection failure

### Rate Limiting & Auth
- Built-in per-IP rate limiting (10 evaluations/minute, configurable)
- Optional API key auth via `API_SECRET_KEY` env var

### LLM Quota Resilience
**File:** `src/pipeline/generation/generate.py` — `ResilientClient`
- 429/quota errors auto-fallback to `StubClient` instead of crashing
- `_QuotaExhaustedError` bypasses retry loops to avoid wasting retries

---

## Stub Mode — Running Without an API Key

The entire pipeline works without an OpenAI API key using realistic stubs:

```bash
# No .env needed — just start the server
PYTHONPATH=src uvicorn src.api.app:app --port 8000
```

Or via Python:
```python
python example_usage.py  # Uses stub mode automatically
```

In stub mode:
- **Embeddings** use random 1536d vectors (search still works with pre-built index)
- **Fact extraction** returns rule-based parsed facts
- **Evaluation** returns template-based results with realistic structure
- **Web search** is skipped
- **All analysis layers** run normally (conflicts, risk scoring, precedents, etc.)

---

## Docker Deployment

### Quick Docker Run
```bash
docker build -t arctic-engine .
docker run -p 8000:8000 --env-file .env arctic-engine
```

### Docker Compose (one command)
```bash
docker-compose up -d
# Dashboard: http://localhost:8000
# Health:    http://localhost:8000/api/v1/health
```

**Files:**
- `Dockerfile` — Multi-stage production build
- `docker-compose.yml` — Service definition with health checks, volume mounts, auto-restart
- `docker/nginx/nginx.conf` — Nginx reverse proxy config
- `docker/database/init.sql` — DB initialization script

---

## Key Design Decisions

| Decision | Rationale |
|----------|-----------|
| **Dual-LLM split** (4o-mini extraction, 4o evaluation) | 83% cost reduction vs. single-model approach |
| **Adaptive hybrid retrieval** (query-aware BM25/vector weights) | Short keyword queries favor BM25; long semantic queries favor vector |
| **Query expansion** (GPT-4o-mini generates sub-queries) | Finds documents the original query wouldn't match |
| **Country canonicalization** (US/USA/United States normalized) | Prevents false drops from alias mismatches in filtering |
| **Cross-encoder reranker** (ms-marco-MiniLM-L-6-v2) | Re-scores top candidates for higher precision |
| **ResilientClient** (429 → stub fallback) | Graceful degradation on API quota exhaustion |
| **SSE streaming** (Server-Sent Events) | Real-time progress feedback in chat UI |
| **Single HTML dashboard** (no build step) | Instant demo, no npm/webpack/React complexity |
| **Stub mode** for all external services | Full pipeline testable without API keys |
| **SQLite** for metadata/audit/analytics | Zero-config, single-file, sufficient for capstone scale |
| **XSS escaping** on all dynamic content | LLM outputs can contain arbitrary text |
| **Input validation gate** | Reject non-Arctic queries before wasting API calls |

---

## Cost Model

| Operation | Model | Cost per Unit |
|-----------|-------|---------------|
| Fact Extraction | GPT-4o-mini | ~$0.001/scenario |
| Query Expansion | GPT-4o-mini | ~$0.001/scenario |
| Evaluation | GPT-4o | ~$0.05/scenario |
| Embedding | text-embedding-3-small | ~$0.0004/doc |
| Web Search | GPT-4o responses | ~$0.03/scenario |
| **Total per scenario** | | **~$0.08** |

Knowledge base build (450 docs, one-time): ~$0.50

---

## Troubleshooting

| Issue | Solution |
|-------|----------|
| `ModuleNotFoundError: No module named 'fastapi'` | `pip install 'fastapi[standard]' uvicorn` |
| `ModuleNotFoundError: No module named 'docx'` | `pip install python-docx` (lazy import, not required) |
| Server shows "stub mode" despite .env having key | `pip install python-dotenv` — needed for .env loading |
| `SQLite threading error` in streaming | Already fixed — `check_same_thread=False` on all connections |
| Reranker segfault | Cross-encoder model crash — engine auto-catches and falls back to un-reranked results |
| 429 rate limit from OpenAI | `ResilientClient` auto-falls back to stub — results will be template-based |
| BM25 returning 0 results | Check `score_threshold` (default 0.001); ensure country filter uses canonical names |
| "Not an Arctic policy scenario" error | Input validation rejected the query — include Arctic-relevant terms |
| Java not found (BM25) | Set `JAVA_HOME` or engine falls back to pure-Python BM25 |
| `KMP_DUPLICATE_LIB_OK` error on macOS | `export KMP_DUPLICATE_LIB_OK=TRUE` before starting server |

---

*Arctic Policy Intelligence Engine v5 — GMU DAEN Capstone Project*
