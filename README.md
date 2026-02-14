# Arctic Policy Intelligence Engine v5

**15-Layer Production Pipeline for Multi-Jurisdictional Arctic Policy Compliance Analysis**

A full-stack AI system that ingests policy documents from 8 Arctic nations, extracts enforceable rules, and evaluates geopolitical scenarios for compliance violations, cross-country conflicts, and escalation risk.

## Architecture

```
┌─────────────────────────────────────────────────────────────────────────┐
│                    ARCTIC POLICY INTELLIGENCE ENGINE v5                  │
├─────────────────────────────────────────────────────────────────────────┤
│                                                                         │
│  ┌─ INGESTION ──────────┐  ┌─ ANALYSIS ──────────────────────────────┐ │
│  │ L1  Document Parse    │  │ L7  Hybrid Retrieval (70/30 vec+kw)    │ │
│  │ L2  Validation Gate   │  │ L8  Conflict Detection + Precedents    │ │
│  │ L3  Version Tracking  │  │ L9  8-Dimension Risk Scoring           │ │
│  └───────────────────────┘  │ L10 Dual-LLM Evaluation               │ │
│  ┌─ INDEXING ───────────┐  │ L11 Explainability Chains              │ │
│  │ L4  Embedding (1536d) │  └────────────────────────────────────────┘ │
│  │ L5  FAISS Vector Index│  ┌─ DELIVERY ─────────────────────────────┐ │
│  └───────────────────────┘  │ L6  FastAPI Server                     │ │
│  ┌─ OBSERVABILITY ──────┐  │ L12 Audit Log                          │ │
│  │ L13 Analytics (5 tbl) │  │ L14 Export (JSON/CSV/MD)               │ │
│  │ L12 Audit Trail       │  │ L15 Browser Dashboard                  │ │
│  └───────────────────────┘  └────────────────────────────────────────┘ │
│                                                                         │
│  Extraction: GPT-4o-mini ($0.15/M in)  │  Evaluation: GPT-4o ($2.50/M) │
│  Embedding:  text-embedding-3-small    │  Web Search: GPT-4o responses  │
└─────────────────────────────────────────────────────────────────────────┘
```

## Quick Start

### 1. Prerequisites
```bash
python 3.10+
pip install -r requirements.txt
```

### 2. Environment
```bash
cp .env.example .env
# Add your OpenAI API key to .env
# System works in demo/stub mode without a key
```

### 3. Run Dashboard (Demo Mode — No API Key Needed)
```bash
pip install 'fastapi[standard]' uvicorn
uvicorn src.api.app:app --port 8000
# Open http://localhost:8000
# Click any quick scenario → see results instantly
```

### 4. Run from Python
```python
import sys; sys.path.insert(0, 'src')
from pipeline.arctic_pipeline import ArcticPolicyEngine

engine = ArcticPolicyEngine()
result = engine.run_scenario("Russia restricts Northern Sea Route transit")
print(f"Risk: {result.compliance_report.risk_level}")
print(f"Violations: {result.compliance_report.total_violations}")
```

### 5. Run Tests & Benchmark
```bash
python tests/unit/test_golden_run.py           # Unit tests
python evaluation/benchmark.py                  # Offline benchmark
python evaluation/benchmark.py --live --report  # Full benchmark with metrics
```

### 6. Docker
```bash
docker build -t arctic-engine .
docker run -p 8000:8000 --env-file .env arctic-engine
```

## Directory Structure

```
Capstone/
├── src/
│   ├── config/          # Settings, pricing, environment
│   ├── models/          # Dataclasses (15+ types)
│   ├── pipeline/
│   │   ├── ingestion/   # L1-3: Parse, validate, version
│   │   ├── extraction/  # LLM: Policy + precedent extraction
│   │   ├── indexing/    # L4-5: Embed + FAISS index
│   │   ├── retrieval/   # L7: Hybrid search + web enrichment
│   │   ├── analysis/    # L8-9,11: Conflicts, risk, explain
│   │   ├── generation/  # L10,14: LLM eval, export, reports
│   │   └── arctic_pipeline.py  # Orchestrator (wires all 15 layers)
│   ├── api/             # L6: FastAPI server
│   ├── gui/             # L15: Browser dashboard
│   └── utils/           # L12-13: Audit, analytics, web search
├── tests/unit/          # 70+ unit & integration tests
├── evaluation/          # 8 ground truth scenarios, benchmark
├── data/                # Raw docs, indexes, outputs
├── docs/                # Gap analysis, design docs
├── Dockerfile           # Multi-stage production build
├── docker-compose.yml   # One-command deployment
├── setup.py             # pip installable
├── requirements.txt     # Dependencies
└── README.md            # This file
```

## Design Decisions

| Decision | Rationale |
|----------|-----------|
| **Dual-LLM split** (4o-mini extraction, 4o evaluation) | 83% cost reduction vs. single model |
| **FAISS IndexFlatIP** over approximate methods | Exact cosine similarity, no training needed |
| **Hybrid retrieval** (70% vector + 30% keyword) | Captures both semantic and exact-match relevance |
| **8-dimension risk scoring** | Weighted dimensions enable nuanced policy analysis |
| **Rule-based pre-filter** before LLM extraction | Skip chunks without policy language, save API costs |
| **SQLite** for metadata/audit/analytics | Zero-config, single-file, sufficient for capstone scale |
| **Single HTML dashboard** (no build step) | Instant demo, no npm/webpack/React complexity |
| **Stub mode** for all external services | Full pipeline testable without API keys |

## Cost Model

| Stage | Model | Per-Doc Cost | Monthly (100 docs) |
|-------|-------|-------------|-------------------|
| Extraction | GPT-4o-mini | $0.002 | $0.20 |
| Evaluation | GPT-4o | $0.05 | $5.00 |
| Embedding | text-embedding-3-small | $0.0004 | $0.04 |
| Web Search | GPT-4o responses | $0.03 | $3.00 |
| **Total** | | **$0.08/doc** | **~$8/month** |

Knowledge base build (568 docs): ~$0.53 one-time.

## Evaluation

8 hand-labeled ground truth scenarios spanning:
- Military escalation (GT-001, GT-005)
- Sovereignty disputes (GT-002, GT-007)
- Regulatory compliance (GT-003)
- Compliant baselines (GT-004, GT-006)
- Maritime jurisdiction (GT-008)

Metrics measured: violation detection precision/recall/F1, conflict detection accuracy, risk classification accuracy.

Run `python evaluation/benchmark.py --live --report` for current results.

## Limitations

| Limitation | Impact | Future Mitigation |
|-----------|--------|-------------------|
| Knowledge base coverage | Analysis quality depends on ingested docs | Expand to full 568-URL corpus |
| LLM hallucination | May produce inaccurate extractions | Confidence thresholds + human review |
| English only | Cannot process Russian/Nordic originals | Multi-language extraction pipeline |
| Single-user SQLite | No concurrent access | PostgreSQL migration |
| No classified handling | Cannot process restricted documents | Air-gapped deployment variant |
| Stub vs. live accuracy | Demo results are synthetic | Benchmark measures real performance |

## License

MIT — see LICENSE file.

---

*Arctic Policy Intelligence Engine v5 — Built for GMU DAEN Capstone Project*

