# Arctic Policy Intelligence Engine — Tutorial & Guide

## Table of Contents
1. [What This Project Does](#what-this-project-does)
2. [Architecture Overview](#architecture-overview)
3. [Quick Start](#quick-start)
4. [Repository Structure](#repository-structure)
5. [How the Pipeline Works](#how-the-pipeline-works)
6. [Using the Dashboard](#using-the-dashboard)
7. [Using the API](#using-the-api)
8. [Using the Python API](#using-the-python-api)
9. [Configuration](#configuration)
10. [Data & Knowledge Base](#data--knowledge-base)
11. [Evaluation & Benchmarks](#evaluation--benchmarks)
12. [Key Design Decisions](#key-design-decisions)

---

## What This Project Does

The Arctic Policy Intelligence Engine is a full-stack AI system that:

1. **Ingests** 450+ policy documents from 8 Arctic jurisdictions (USA, Russia, Norway, Sweden, Iceland, Arctic Council, NATO, EU)
2. **Indexes** them into a FAISS vector store (6,623 vectors, OpenAI 1536d embeddings) + BM25 keyword index
3. **Retrieves** relevant policies using hybrid search (LLM query expansion → FAISS + BM25 → cross-encoder reranker)
4. **Enriches** with real-time async web search (OpenAI responses API)
5. **Evaluates** geopolitical scenarios using GPT-4o for compliance analysis
6. **Detects** cross-country conflicts, cascading effects, and jurisdiction disputes
7. **Scores** risk across 8 dimensions (sovereignty, treaty, military, cascade, maritime, environmental, diplomatic, economic)
8. **Reports** with full explainability chains, exportable in JSON/CSV/Markdown

---

## Architecture Overview

```
┌─────────────────────────────────────────────────────────┐
│                 15-Layer Production Pipeline              │
├──────────────────────────────────────────────────────────┤
│ L1  Document Ingestion (PDF, HTML, DOCX, TXT, JSON, CSV, XML)  │
│ L2  Validation Gate (magic bytes, encoding, SHA-256 dedup)      │
│ L3  Version Tracking (SQLite)                                    │
│ L4  Embedding (OpenAI text-embedding-3-small, 1536d)            │
│ L5  Vector Indexing (FAISS IndexFlatIP, 6,623 vectors)          │
│ L6  API Server (FastAPI REST, 15+ endpoints)                     │
│ L7  Hybrid Retrieval:                                            │
│     ├── LLM Query Expansion (GPT-4o-mini → 3 sub-queries)      │
│     ├── FAISS Vector Search (semantic, 70% weight)               │
│     ├── BM25 Keyword Search (Pyserini/Lucene, 30% weight)       │
│     ├── Score Fusion + Cross-Encoder Reranker                    │
│     ├── Document Diversity Enforcement (max 2/doc)               │
│     └── Async Web Search (OpenAI responses API, parallel)        │
│ L8  Conflict Detection + Precedent Matching                      │
│ L9  Risk Scoring (8 weighted dimensions, 0-100)                  │
│ L10 LLM Evaluation (GPT-4o-mini extraction, GPT-4o evaluation)  │
│ L11 Explainability (full reasoning chains)                       │
│ L12 Audit Log (SQLite event trail)                               │
│ L13 Analytics Warehouse (5 BI tables)                            │
│ L14 Export (JSON, CSV, Markdown)                                 │
│ L15 Client Dashboard (HTML/JS, served by FastAPI)                │
└──────────────────────────────────────────────────────────┘
```

---

## Quick Start

### Prerequisites
- Python 3.10+
- Java 21 (for Pyserini BM25)
- OpenAI API key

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

### 3. Start the Server
```bash
export KMP_DUPLICATE_LIB_OK=TRUE
export JAVA_HOME=/opt/homebrew/opt/openjdk@21/libexec/openjdk.jdk/Contents/Home
export PYTHONPATH=src
uvicorn src.api.app:app --host 0.0.0.0 --port 8000
```

### 4. Open the Dashboard
Navigate to **http://localhost:8000** in your browser.

- Toggle **Demo → Live** to connect to the backend
- You should see "📚 6,617 policies indexed" in the top bar
- Pick a quick scenario and click **RUN SCENARIO EVALUATION**

---

## Repository Structure

```
Capstone/
├── src/                          # Source code (all 15 layers)
│   ├── api/
│   │   └── app.py                # FastAPI server (L6, L15)
│   ├── config/
│   │   └── settings.py           # All config dataclasses (12 sub-configs)
│   ├── gui/
│   │   └── index.html            # Browser dashboard (L15)
│   ├── models/
│   │   └── schemas.py            # 11 dataclasses (PolicyStatement, etc.)
│   ├── pipeline/
│   │   ├── arctic_pipeline.py    # Main orchestrator (wires all layers)
│   │   ├── ingestion/
│   │   │   ├── ingest.py         # 7-format document parser (L1)
│   │   │   ├── validator.py      # File validation (L2)
│   │   │   ├── version_tracker.py # SHA-256 version tracking (L3)
│   │   │   ├── bulk_loader.py    # Batch processor with checkpoint/resume
│   │   │   ├── url_downloader.py # Async URL downloader (httpx)
│   │   │   └── manifest_builder.py # .docx URL manifest parser
│   │   ├── extraction/
│   │   │   ├── extract.py        # Rule-based + LLM extraction
│   │   │   └── pattern_mapper.py # Historical precedent extraction
│   │   ├── indexing/
│   │   │   ├── index.py          # Embedders + FAISS + IndexingEngine (L4-5)
│   │   │   └── metadata_store.py # SQLite metadata with corrections
│   │   ├── retrieval/
│   │   │   ├── retrieve.py       # Hybrid retrieval engine (L7)
│   │   │   ├── bm25_retriever.py # Pyserini/pure-Python BM25
│   │   │   ├── reranker.py       # Cross-encoder reranker
│   │   │   └── live_context.py   # Web search enrichment
│   │   ├── generation/
│   │   │   ├── generate.py       # Split-provider LLM evaluation (L10)
│   │   │   ├── export.py         # JSON/CSV/Markdown export (L14)
│   │   │   └── report_builder.py # Compliance briefing builder
│   │   └── analysis/
│   │       ├── conflict_detector.py  # Cross-country conflicts (L8)
│   │       ├── precedent_matcher.py  # Historical precedent matching (L8)
│   │       ├── risk_scorer.py        # 8-dimension risk scoring (L9)
│   │       ├── compliance_engine.py  # Final report assembly
│   │       └── explainability.py     # Reasoning chain builder (L11)
│   └── utils/
│       ├── audit_log.py          # SQLite audit log (L12)
│       ├── analytics_warehouse.py # 5-table BI warehouse (L13)
│       ├── web_search.py         # GPT web search (sync + async)
│       ├── retry.py              # Retry with backoff + rate limiter
│       └── registry.py           # Plugin registry pattern
├── data/
│   ├── raw/                      # 450 downloaded policy documents
│   │   ├── Arctic_Council/       # 50 files
│   │   ├── EU/                   # EU policy docs
│   │   ├── Iceland/              # Icelandic policy docs
│   │   ├── NATO/                 # NATO Arctic strategy docs
│   │   ├── Nordic/               # Nordic cooperation docs
│   │   ├── Norway/               # Norwegian policy docs
│   │   ├── Russia/               # Russian policy docs
│   │   ├── Sweden/               # Swedish policy docs
│   │   └── USA/                  # US policy docs (largest set)
│   ├── indexes/                  # Pre-built FAISS index + BM25
│   │   ├── faiss.index           # 6,623 vectors (39MB)
│   │   ├── faiss.index.ids.json  # Chunk IDs + texts + metadata (17MB)
│   │   ├── bm25.pkl              # BM25 keyword index (31MB)
│   │   └── metadata.db           # SQLite metadata store
│   ├── manifests/
│   │   ├── url_manifest.json     # 565 source URLs
│   │   └── download_report.json  # Download results
│   └── outputs/                  # Exported reports
├── evaluation/
│   ├── benchmark.py              # 8-scenario ground truth benchmark
│   ├── eval_bm25.py              # Retrieval strategy evaluation
│   └── results/                  # Benchmark reports
├── tests/
│   └── unit/
│       └── test_golden_run.py    # 95 unit tests
├── docker/                       # Docker configs
├── docs/
│   └── GAP_ANALYSIS.md           # Architecture gap analysis
├── .env.example                  # Environment variable template
├── requirements.txt              # Python dependencies
├── setup.py                      # Package setup
├── Dockerfile                    # Multi-stage Docker build
├── docker-compose.yml            # One-command deployment
├── nginx.conf                    # Reverse proxy config
├── example_usage.py              # Python API demo script
└── test_live_llm.py              # Live LLM integration test
```

---

## How the Pipeline Works

### Scenario Evaluation Flow

When you run a scenario like "Russia restricts Northern Sea Route transit":

```
1. QUERY EXPANSION (GPT-4o-mini, ~1s)
   Input:  "Russia restricts Northern Sea Route transit"
   Output: ["UNCLOS Article 234 Northern Sea Route",
            "Russia Federal Law NSR transit permit",
            "Arctic maritime jurisdiction disputes"]

2. PARALLEL RETRIEVAL (~6-9s)
   ├── FAISS Vector Search (4 queries × top 15 each → deduplicated)
   ├── BM25 Keyword Search (Pyserini Lucene, top 30)
   ├── Score Fusion (70% vector + 30% keyword, normalized)
   ├── Cross-Encoder Reranker (ms-marco-MiniLM-L-6-v2)
   └── Document Diversity (max 2 chunks per source doc)
   Result: 13-15 diverse policy documents from the KB

3. ASYNC WEB SEARCH (parallel with retrieval, ~9-12s)
   ├── Generate 3 targeted queries from scenario
   ├── Fire all via AsyncOpenAI (non-blocking)
   └── Return 8-12 web results with URLs and snippets

4. GPT-4o EVALUATION (~12-16s)
   ├── Fact Extraction: Parse scenario into structured steps
   ├── Evidence Formatting: Combine KB policies + web context
   ├── Per-Country Evaluation: violation/support/uncertain for each country
   └── JSON Fix Retries: Up to 3 attempts with GPT-4o-mini

5. ANALYSIS (~0.1s)
   ├── Conflict Detection: Cross-country contradictions, cascades
   ├── Precedent Matching: Historical event similarity
   ├── Risk Scoring: 8 dimensions, weighted average, severity floors
   └── Explainability: Full reasoning chains

6. REPORT ASSEMBLY
   ├── Compliance Report: Executive summary, recommendations
   ├── Audit Log: Every stage recorded
   └── Analytics Warehouse: Run stored for trend analysis

Total: ~25-35s per scenario
```

---

## Using the Dashboard

### Demo Mode (No API Key Needed)
- Dashboard works offline with realistic generated results
- Good for UI testing and demonstrations

### Live Mode (Requires API Key)
1. Click the **Demo/Live** toggle in the top-right corner
2. If the server is running, you'll see **"LIVE — CONNECTED"** and **"📚 6,617 policies indexed"**
3. Select a quick scenario or type your own
4. Choose which countries to analyze (default: US, RU, CA, NO)
5. Toggle Web Search Enrichment on/off
6. Click **RUN SCENARIO EVALUATION**

### Dashboard Tabs
- **Overview**: Risk gauge, dimension bars, executive summary, recommendations, web sources, API costs, latency
- **Violations**: Per-country evaluation cards with confidence, rationale, violation types, citations
- **Conflicts**: Cross-country conflict cards with cascading effects and resolution options
- **Precedents**: Matched historical precedents with relevance scores
- **Report**: Formatted compliance briefing + raw JSON + download buttons (JSON & Markdown)

---

## Using the API

### Health Check
```bash
curl http://localhost:8000/api/v1/health
# {"status":"healthy","version":"5.0.0","layers":15}
```

### Engine Status
```bash
curl http://localhost:8000/api/v1/status
# Shows policies_indexed, embedding_model, reranker_enabled, etc.
```

### Run Scenario
```bash
curl -X POST http://localhost:8000/api/v1/scenarios/evaluate \
  -H "Content-Type: application/json" \
  -d '{
    "scenario": "Russia deploys military icebreaker fleet to Northern Sea Route",
    "countries": ["United States", "Russia", "Norway"],
    "enable_web_search": true
  }'
```

### Other Endpoints
- `GET /api/v1/runs` — List run history
- `GET /api/v1/runs/{run_id}` — Get specific run
- `GET /api/v1/runs/{run_id}/report` — Get Markdown report
- `POST /api/v1/kb/ingest` — Ingest documents
- `POST /api/v1/corrections` — Apply corrections to policy statements
- `GET /api/v1/warehouse/stats` — Analytics summary

---

## Using the Python API

```python
import sys, os
sys.path.insert(0, "src")
from dotenv import load_dotenv
load_dotenv()

from config.settings import PipelineConfig
from pipeline.arctic_pipeline import ArcticPolicyEngine

# Initialize engine (auto-loads 6,617 policy index)
engine = ArcticPolicyEngine(PipelineConfig.from_env())

# Run scenario
result = engine.run_scenario(
    "Russia restricts Northern Sea Route transit",
    countries=["United States", "Russia", "Norway"],
    enable_web_search=True,
)

# Access results
print(f"Risk: {result.compliance_report.risk_level} ({result.compliance_report.risk_score}/100)")
print(f"Violations: {result.compliance_report.total_violations}")
print(f"Conflicts: {len(result.policy_conflicts)}")
for ev in result.evaluations:
    print(f"  {ev.country}: {ev.evaluation} ({ev.confidence:.0%})")
```

---

## Configuration

All configuration is in `src/config/settings.py` via dataclasses. Override with environment variables:

| Variable | Default | Description |
|----------|---------|-------------|
| `OPENAI_API_KEY` | — | Required for LLM and embeddings |
| `EXTRACTION_MODEL` | `gpt-4o-mini` | Model for policy extraction |
| `EVALUATION_MODEL` | `gpt-4o` | Model for scenario evaluation |
| `EMBEDDING_MODEL` | `text-embedding-3-small` | Embedding model |
| `EMBEDDER_TYPE` | `openai` | Embedder backend (openai/sbert/stub) |

---

## Data & Knowledge Base

### Pre-Built Index
The repository includes a pre-built FAISS index with 6,623 vectors from 450 policy documents across 8 jurisdictions. The index auto-loads on engine startup.

### Adding New Documents
```python
# Option 1: Ingest a directory
engine.build_knowledge_base("data/raw/NewCountry", country="NewCountry")

# Option 2: Use the manifest pipeline
engine.ingest_from_manifest("data/manifests/url_manifest.json", download=True)

# Option 3: Via API
curl -X POST http://localhost:8000/api/v1/kb/ingest \
  -H "Content-Type: application/json" \
  -d '{"source_dir": "data/raw/NewCountry", "country": "NewCountry"}'
```

---

## Evaluation & Benchmarks

### Unit Tests (95 tests)
```bash
PYTHONPATH=src python -m pytest tests/ -v
```

### Pipeline Benchmark (8 ground truth scenarios)
```bash
PYTHONPATH=src python evaluation/benchmark.py
```

### Retrieval Strategy Evaluation
```bash
PYTHONPATH=src python evaluation/eval_bm25.py --verbose --report
```

---

## Key Design Decisions

1. **Dual-LLM Split**: GPT-4o-mini for cheap extraction, GPT-4o for strong evaluation → 83% cost reduction
2. **Hybrid Retrieval**: FAISS (semantic) + BM25 (keyword) catches both conceptual and exact matches
3. **Query Expansion**: GPT-4o-mini generates 3 sub-queries to find documents the original wouldn't match
4. **Async Web Search**: Runs in parallel with local retrieval, doesn't add latency
5. **Cross-Encoder Reranker**: Re-scores top candidates for higher precision after initial recall
6. **Document Diversity**: Max 2 chunks per source prevents result clustering
7. **Embedding Cache**: Avoids re-embedding identical queries (saves API cost)
8. **Retry with Backoff**: All OpenAI calls have automatic retry on rate limits
9. **Stub Mode**: Everything works without API keys using realistic stubs
10. **Self-Violation Detection**: Countries can violate their own treaty obligations

---

## Cost Model

| Operation | Model | Cost per Unit |
|-----------|-------|---------------|
| Extraction | GPT-4o-mini | ~$0.002/doc |
| Evaluation | GPT-4o | ~$0.05/scenario |
| Embedding | text-embedding-3-small | ~$0.0004/doc |
| Web Search | GPT-4o responses | ~$0.03/scenario |
| Query Expansion | GPT-4o-mini | ~$0.001/scenario |
| **Total per scenario** | | **~$0.08** |

---

*Arctic Policy Intelligence Engine v5 — GMU DAEN Capstone Project*
