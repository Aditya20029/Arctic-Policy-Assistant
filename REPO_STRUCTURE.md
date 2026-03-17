# Repository Structure Guide

> Quick reference for navigating the codebase. Last updated: 2026-03-16

## Root Files

| File | Purpose |
|------|---------|
| `README.md` | Comprehensive project guide (features, architecture, setup, config) |
| `CHANGELOG.md` | Version history with detailed change descriptions |
| `RELEASE_NOTES.md` | Release summaries with capabilities and evaluation results |
| `CORPUS_RESOURCES.md` | Auto-generated catalog of all ingested sources by country |
| `requirements.txt` | Python production dependencies |
| `requirements-dev.txt` | Additional development/test dependencies |
| `docker-compose.yml` | Multi-service Docker stack (backend, frontend, nginx, observability) |
| `Makefile` | Build shortcuts (`make full-rebuild`, `make test`, etc.) |
| `.env.example` | Template for environment variables (API keys, config flags) |

---

## `app/` — Backend Application

The FastAPI backend. Entry point: `app/main.py`.

| File/Dir | What It Contains |
|----------|-----------------|
| `main.py` | FastAPI app, all route wiring, startup logic |
| `config.py` | All configuration constants, env var loading, model names, thresholds |
| `scenario_pipeline.py` | **Core orchestrator** — 16-stage scenario analysis pipeline (parse → retrieve → rerank → synthesize → evaluate → compose → audit → risk score) |
| `evidence.py` | `EvidencePack`, `Source`, `Chunk` dataclasses; merge logic |
| `db_pool.py` | Thread-safe SQLite connection pool |
| `query_expansion.py` | Query rewriting, anchor term extraction, thesaurus expansion |
| `text_utils.py` | Text sanitization, chunk normalization, token utilities |
| `audit.py` | Metrics JSON builder, audit logging |
| `cache_keys.py` | Country-order-independent cache key generation |
| `evidence_gap.py` | Domain-specific evidence gap detection |
| `temporal.py` | Temporal reasoning and freshness features |
| `trust_map.py` | Source trust scoring by domain |

### `app/retrievers/` — Evidence Retrieval

| File | What It Does |
|------|-------------|
| `curated_sqlite.py` | **Primary retriever** — hybrid BM25 + FAISS search with RRF fusion, country filtering, 3-tier FTS cascade |
| `reranker.py` | LLM-powered cross-encoder reranking, semantic dedup, per-source caps |
| `objectives_sqlite.py` | Policy objective retrieval with capped query expansion |
| `faiss_index.py` | FAISS index loading and vector search |
| `embedding.py` | OpenAI embedding generation |
| `rrf_fusion.py` | Reciprocal Rank Fusion implementation |
| `web_search.py` | Exa API client for web search |
| `multi_query_web.py` | Multi-query web search with cascade thresholds |
| `objective_web_search.py` | Objective-aware targeted web gap-fill |
| `exa_web.py` | Exa-specific web retrieval helpers |
| `relationships.py` | Bilateral relationship queries from seed data |
| `source_quality.py` | Source quality scoring by domain pattern |

### `app/pipeline/` — Pipeline Modules

| File | What It Does |
|------|-------------|
| `retrieval.py` | Multi-source retrieval orchestration (curated + web + objectives), web quality guard, web policy diagnostics |
| `re_search.py` | Re-search logic when initial retrieval is insufficient |
| `helpers.py` | Shared pipeline utilities |

### `app/llm/` — LLM Integration

| File | What It Does |
|------|-------------|
| `scenario_parser.py` | Scenario text → structured actions, countries, domain (gpt-5-nano) |
| `objective_evaluator.py` | Per-country objective evaluation with scope hook checks (gpt-5-mini) |
| `report_composer.py` | Report generation — classic and evidence-first paths, REPORT_SCHEMA_V2, support_map validation (gpt-5-mini) |
| `evidence_synthesis.py` | **EF path** — topic clustering, assertion extraction, authority-first selection, approved quotes pool (gpt-5-mini) |
| `claim_audit.py` | Post-composition claim verification, assertion reference validation, label downgrade enforcement (gpt-5-nano) |
| `evidence_summarizer.py` | Evidence compression for token-budgeted evaluation |
| `openai_verify.py` | Answer verification with cited-chunk prioritization |
| `openai_answer.py` | Q&A answer generation |
| `client.py` | OpenAI client wrapper with retry logic |
| `cost_tracker.py` | Per-call token/cost tracking |

### `app/analysis/` — Analysis Modules

| File | What It Does |
|------|-------------|
| `risk_scoring.py` | 8-dimension risk profiling (sovereignty, treaty, military, cascade, maritime, environmental, diplomatic, economic) |
| `conflict_detection.py` | Cross-country conflict detection and evidence balance |
| `confidence_labels.py` | Confidence labeling (High/Medium/Low) with driver explanations |
| `query_intent.py` | Query type classification (legal_provision, factual, comparison, analytical) |
| `abstention.py` | Domain-specific abstention templates |
| `policy_graph.py` | Policy relationship graph construction |
| `org_normalization.py` | Agency/organization name canonicalization |
| `comparison_fairness.py` | Cross-country comparison fairness checks |

### `app/guardrails/` — Safety Gates

| File | What It Does |
|------|-------------|
| `validators.py` | D1-D4 quality gates (legal tag compliance, snippet provenance, authority tier validation, evidence quality) |
| `legal_anchor_gate.py` | Prevents UNCLOS/EEZ injection into non-legal queries |
| `policy_attribution_gate.py` | Policy attribution validation |
| `policy_timeline.py` | Temporal policy consistency checks |

### `app/routers/` — API Route Modules

| File | Endpoints |
|------|-----------|
| `admin.py` | `/admin/corpus`, `/admin/treaties`, `/admin/data-status` |
| `history.py` | `/history` CRUD |
| `annotations.py` | `/annotations` CRUD |
| `feedback.py` | `/feedback` |
| `webhooks.py` | `/webhooks` CRUD |

---

## `frontend/` — Next.js UI

| Path | What It Contains |
|------|-----------------|
| `src/app/` | Next.js app router pages |
| `src/components/tabs/` | Main UI tabs: `ReportTab`, `VisualizationsTab`, `MapTab`, `SourcesTab` |
| `src/components/report/` | Report rendering components (findings, conflicts, BLUF, quality indicators) |
| `src/components/charts/` | D3/Recharts visualizations (risk heatmap, breakdown bars, radar) |
| `src/hooks/` | Custom React hooks (Zustand stores, API calls) |
| `src/lib/` | Shared utilities, API client, type definitions |
| `src/__tests__/` | Vitest unit tests (36 tests) |

---

## `scripts/` — Ingestion, Evaluation, Utilities

### Ingestion Pipeline

| Script | Purpose |
|--------|---------|
| `full_ingest.py` | **Single-command orchestrator** — DB init → migrate → ingest → embed → objectives |
| `init_db.py` | Create database tables and indexes |
| `ingest_curated.py` | Fetch and ingest web sources from `source_registry.csv` |
| `ingest_local_files.py` | Ingest local PDFs/DOCX/TXT from `data/docx/` |
| `build_embeddings.py` | Generate text-embedding-3-small vectors |
| `build_objectives.py` | Extract policy objectives from chunks |
| `dedup_chunks.py` | Remove duplicate/near-duplicate chunks |
| `load_relationships.py` | Load bilateral relationships from CSV |

### Evaluation

| Script | Purpose |
|--------|---------|
| `eval_phase_e.py` | **Phase E** — 25-scenario benchmark, 6 success criteria for evidence-first pipeline |
| `compare_web_ab.py` | **Web A/B** — controlled 25-scenario comparison (web-on vs web-off) |
| `run_arm_b.py` | Run Arm B (web-enabled) of A/B eval |
| `evaluate_scenarios.py` | 14-scenario golden scenario evaluation |
| `eval_ndcg.py` | nDCG@K retrieval quality computation |
| `eval_labeled_retrieval.py` | Full labeled retrieval framework with diff reporting |

---

## `tests/` — Test Suite

799 tests total (763 backend + 36 frontend).

| File Pattern | What It Tests |
|-------------|--------------|
| `test_integration.py` | API endpoints, auth, rate limiting, concurrency, two-phase scenario flow |
| `test_claim_audit_unit.py` | Claim audit functions, assertion validation, label downgrades |
| `test_bm25_idf.py`, `test_rrf_bounded.py` | Retrieval pipeline: IDF, RRF fusion, score floors |
| `test_hyde_fallback.py` | HyDE fallback and drift detection |
| `test_blended_agreement.py` | BM25+vector agreement signal |
| `test_confidence_drivers.py` | Confidence label generation |
| `test_evidence_dataclasses.py` | Evidence pack merge logic |
| `conftest.py` | Shared fixtures (mock DB, API client, evidence packs) |

---

## `data/` — Knowledge Base & Evaluation Data

| Path | What It Contains |
|------|-----------------|
| `curated.db` | **Main knowledge base** (~1.7 GB SQLite) — 955+ sources, 150K+ chunks, 12K+ objectives, 60K+ embeddings |
| `source_registry.csv` | Web source URLs for ingestion |
| `allowlist_domains.yaml` | Domain allowlist for web search |
| `trust_map.yaml` | Source trust scores by domain |
| `relationship_seed.csv` | Bilateral country relationships |
| `docx/` | Local PDF/DOCX files for ingestion |
| `eval/` | Evaluation results — `evaluation_progression.md`, `web_ab_comparison.json`, `web_ab_arm_b_raw.json` |

---

## `eval/` — Golden Test Data

| File | What It Contains |
|------|-----------------|
| `scenario_eval.jsonl` | 14 golden scenarios with expected outcomes |
| `golden_queries.jsonl` | 30 labeled retrieval queries |
| `golden_labels.jsonl` | Ground-truth relevance annotations |

---

## `docs/` — Documentation

| File | What It Covers |
|------|---------------|
| `RUNBOOK.md` | Deployment, operations, troubleshooting |
| `DEMO_SCRIPT.md` | 10-minute demo walkthrough with two contrasting scenarios |
| `TEST_PLAN.md` | Testing strategy, quality gates, invariants, CI/CD |
| `SECURITY_NOTES.md` | Data classification, API key management, network security |
| `Feature_Engineering_Report.md` | Comprehensive feature engineering documentation (27 sections) |
| `GAP_ANALYSIS.md` | System capabilities, known limitations, eval harness |
| `defensibility_scorecard.md` | Scorecard metrics reference (classic + EF path + web policy) |
| `retrieval_quality_contract.md` | Retrieval pipeline contract with gate details and constants |

---

## `docker/` — Container Configs

| Dir | What It Contains |
|-----|-----------------|
| `app/` | Backend Dockerfile |
| `frontend/` | Frontend Dockerfile |
| `nginx/` | Nginx reverse proxy config (HTTP + TLS-ready) |
| `grafana/` | Grafana dashboards for observability |
| `prometheus/` | Prometheus metrics scraping config |

---

## `.github/` — CI/CD & Templates

| Path | What It Contains |
|------|-----------------|
| `workflows/ci.yml` | GitHub Actions: lint (ruff/black), test (Python 3.10-3.12), Docker build |
| `ISSUE_TEMPLATE/` | Bug report and feature request templates |
| `PULL_REQUEST_TEMPLATE/` | PR template |
