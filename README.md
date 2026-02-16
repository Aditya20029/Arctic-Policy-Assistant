# Arctic Policy Intelligence Engine

**Production-grade accuracy-first Arctic policy analysis system.**

Built for GMU DAEN — Ingests policy documents from 8 Arctic nations, evaluates geopolitical scenarios for compliance violations, cross-country conflicts, and escalation risk.

## Hard Rules Enforced

- LLM **never outputs URLs** (stripped + blocked server-side)
- LLM can only cite **source IDs** (`C...` for curated, `W...` for web)
- **No evidence → no answer** (status=insufficient_evidence) — both chat and scenario
- **status=ok requires citations** (no-citation = auto-downgrade)
- Evidence quotes **verified** against actual chunk text (fuzzy match)
- **Multi-source triangulation** — confidence boosted when 2+ sources agree

## Pipeline Architecture

### Chat (`POST /chat`)
1. **Hybrid retrieval** — BM25 (FTS5) + FAISS vector (cosine sim) + thesaurus expansion — parallel
2. **Tavily web search** — always-on, open web with allowlist preference — parallel with curated
3. **LLM reranker** — gpt-5-nano scores each chunk for relevance
4. **Answer** — gpt-5-mini with Structured Outputs
5. **Verifier** — gpt-5-nano with severity levels (HIGH/LOW), escalation to gpt-5.1 on HIGH issues only

### Scenario (`POST /scenario/analyze`)
1. **Parser** — gpt-5-nano extracts actions + countries
2. **Retrieval** — hybrid BM25+FAISS + web + country-filtered boost + reranker
3. **Evaluation** — per-country evidence ranking, multi-batch (8 obj/batch), parallel
4. **Report** — deterministic summary + gpt-5-mini narrative
5. **Analysis** — 8-dimension risk scoring, cross-country conflict detection, policy gap detection

### Endpoints
| Endpoint | Purpose |
|----------|---------|
| `POST /chat` | Policy Q&A with grounded answers |
| `POST /scenario/analyze` | Full scenario impact analysis |
| `GET /health` | System status + data freshness |
| `POST /feedback` | User feedback (1-5 rating) |
| `GET /feedback/summary` | Feedback analytics |
| `GET /admin/data-status` | Data freshness + recommendations |

## One-Command Bootstrap

```bash
cp .env.example .env
# Fill OPENAI_API_KEY, TAVILY_API_KEY, and optionally API_KEY

bash scripts/bootstrap_poc.sh
```

Bootstrap pipeline:
1. Creates venv + installs deps
2. Initializes SQLite DB (chunks, objectives, embeddings, feedback, audit_log)
3. Extracts URLs from DOCX link directories
4. Ingests curated sources (sentence-boundary chunking + title extraction)
5. Builds objectives registry (heuristic extraction with false-positive filters)
6. Deduplicates chunks (SHA-256 exact + Jaccard near-duplicate)
7. Builds FAISS embeddings (text-embedding-3-small)
8. Starts FastAPI on :8000

## Manual Setup

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env

python scripts/init_db.py
python scripts/extract_links_from_docx.py data/docx/*.docx
python scripts/ingest_curated.py
python scripts/build_objectives.py --mode heuristic
python scripts/dedup_chunks.py
python scripts/build_embeddings.py

uvicorn app.main:app --reload --port 8000
```

## Security

- **API key auth** via `x-api-key` header (set `API_KEY` env var; empty = dev mode)
- **Rate limiting** — 30 requests/minute per IP (configurable via `RATE_LIMIT_PER_MINUTE`)
- **Input validation** — 5000 char max on all inputs
- **URL guardrail** — LLM output stripped of all URLs server-side

## Testing

```bash
# Smoke tests
pytest tests/test_smoke.py -v

# Full 14-scenario evaluation benchmark
python scripts/evaluate_scenarios.py --url http://localhost:8000 --input eval/scenario_eval.jsonl
```

## Design Decisions

| Decision | Rationale |
|----------|-----------|
| **Hybrid BM25 + FAISS + reranker** | BM25 catches keyword matches, FAISS catches semantic, reranker orders by relevance |
| **Always-on web search** | More evidence = better accuracy; curated + web run in parallel |
| **Severity-based verifier** | HIGH issues trigger escalation; LOW issues (temporal hedge, minor phrasing) pass |
| **Multi-source triangulation** | 2+ sources → confidence boost; single source → confidence cap at 0.7 |
| **Per-country evidence ranking** | Each country's eval batch sees its most relevant evidence first |
| **Audit logging** | Every request logged with timing, cost, quality metrics |
| **contextvars cost tracking** | Async-safe per-request cost accumulation |

## License

MIT

---

*Arctic Policy Intelligence Engine — GMU DAEN*

