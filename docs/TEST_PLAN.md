# Arctic Policy Intelligence Engine — Test Plan

**Version:** 1.2
**Date:** March 2026 (updated 2026-03-20)
**Team:** GMU DAEN WatchTower Capstone

---

## 1. Test Strategy Overview

The Arctic Policy Intelligence Engine uses a **four-layer testing strategy** to ensure correctness, prevent hallucinations, and maintain retrieval quality across releases.

| Layer | Purpose | Tools | Count |
|-------|---------|-------|-------|
| **Unit** | Individual function correctness | pytest | ~1300 |
| **Integration** | API endpoint behavior, auth, rate limiting, concurrency | pytest + httpx AsyncClient | ~100 |
| **Frontend** | Utility functions, state management, lint, build | vitest + jsdom + ESLint + next build | 73 |
| **Retrieval Quality** | Search relevance and ranking fidelity | nDCG@K, golden queries/labels | 35 labeled queries |
| **Scenario Evaluation** | End-to-end scenario correctness | Eval harness + golden scenarios | 14 scenarios |
| **Chat Quality** | Chat response correctness, citations, abstention | Eval harness + chat gold set | 20 queries |
| **Phase E Evaluation** | Evidence-first pipeline quality | 25-scenario benchmark + 6 success criteria | 25 scenarios |
| **Web A/B Comparison** | Web retrieval impact assessment | Controlled 25-scenario comparison (web-on vs web-off) | 25 scenarios |

**Total automated tests:** 1408 backend + 73 frontend, all passing as of March 2026

---

## 2. Unit Test Coverage

### 2.1 Retrieval Pipeline

| Test File | What It Validates |
|-----------|-------------------|
| `test_bm25_idf.py` | IDF-weighted token selection prefers rare terms, forces country/instrument tokens, sanitizes input |
| `test_auto_thesaurus.py` | Synonym expansion, country alias resolution, unknown term handling, no-DB fallback |
| `test_selective_expansion.py` | Query expansion selectivity, cap enforcement, anchor hit rate assessment |
| `test_rrf_bounded.py` | Reciprocal Rank Fusion bounds, per-chunk caps, lane weight + query weight application |
| `test_hyde_fallback.py` | HyDE fallback when LLM returns empty, entity contamination drift detection |
| `test_post_rerank_cap.py` | Per-source cap (4 per source), treaty exception (6 for legal_provision + tier <=2) |
| `test_blended_agreement.py` | BM25+vector agreement signal, pre-gate decision logic |

### 2.2 Quality Gates (Deterministic)

These are enforced without LLM calls and run after report composition:

| Gate | Rule | Action on Violation |
|------|------|---------------------|
| **D1: Legal tag compliance** | Key findings with `[LAW]` must cite tier 1/2 sources | Downgrade tag to `[POLICY]` |
| **D2: Snippet provenance** | Quoted text must appear in evidence chunks | Remove quote, add gap warning |
| **D3: Authority tier validation** | `[LAW]` findings require source tier <= 2 | Downgrade tag |
| **D4: Evidence quality summary** | Compute authority mix, primary authority presence | Surface in diagnostics |
| **E1: Defensibility scorecard** | Aggregate all gate results into single scorecard | Surface in report |
| **E2: No-primary-authority policy** | Legal queries without tier 1/2 sources get explicit caveats | Add caveat to report |

### 2.3 System Integrity

| Test File | What It Validates |
|-----------|-------------------|
| `test_round2_hardening.py` | Observability (metrics_json), IDF hygiene, agreement signal, hereinafter patterns, conditional GET, eval diffs |
| `test_round3_integrity.py` | End-to-end integrity across pipeline stages |
| `test_rss_ingest.py` | RSS feed parsing, incremental ingest, conditional GET headers |

---

## 3. Integration Test Coverage

### 3.1 API Endpoints (`test_integration.py`)

| Category | Tests |
|----------|-------|
| Health check | DB stats verification, model info |
| Authentication | Missing key -> 401, wrong key -> 401, valid key -> 200 |
| Rate limiting | Under-limit OK, over-limit 429 |
| History CRUD | List, get, delete, clear |
| Annotations | Create, list, get, delete |
| Admin endpoints | Corpus stats, webhook registration |
| Concurrency regression | Parallel reads, parallel writes, mixed read/write, count consistency |
| Scenario two-phase flow | Parse → confirm lifecycle, session expiry, single-use enforcement |

### 3.2 Concurrency Regression (`TestAsyncDBConcurrency`)

Validates that `asyncio.to_thread()` wrappers on all CRUD endpoints prevent `threading.local()` connection sharing under concurrent load:

| Test | What It Validates |
|------|-------------------|
| `test_concurrent_history_reads` | 25 parallel GET /history — all return 200, no DB lock errors |
| `test_concurrent_feedback_writes` | 15 parallel POST /feedback — all succeed, no "database is locked" |
| `test_mixed_read_write_concurrency` | Interleaved history reads + feedback writes + annotation reads (25 total) |
| `test_feedback_count_consistency` | 10 parallel writes followed by count check — asserts exact count increment |

### 3.3 Smoke Tests (`test_smoke.py`)

Comprehensive endpoint coverage ensuring no 500 errors on valid input across all 20+ API routes.

---

## 4. Retrieval Quality Evaluation

### 4.1 Golden Queries (`eval/golden_queries.jsonl`)

35 manually curated queries with expected source IDs and evidence keywords:

- **Legal provision queries** (9): UNCLOS articles, Polar Code, Svalbard Treaty, Arctic SAR, NWP, fisheries, Part XII
- **Factual queries** (7): Icebreaker fleets, continental shelf claims, shipping routes, Finland/Iceland Arctic Council
- **Comparison queries** (10): US-Russia FONOP, Barents Sea resources, Nordic defense, sovereignty disputes, Hans Island, fisheries cooperation
- **Analytical queries** (9): China presence, Ukraine impact, militarization, LNG, indigenous governance, Bering Strait, Transpolar route

### 4.2 Golden Labels (`eval/golden_labels.jsonl`)

35 ground-truth relevance annotations linking queries to specific chunks (binary or graded relevance). Every query has a corresponding label; orphan labels are treated as CI failures.

### 4.3 Metrics

| Metric | Description | Target |
|--------|-------------|--------|
| **nDCG@10** | Normalized Discounted Cumulative Gain at rank 10 | >= 0.65 |
| **Recall@20** | Fraction of relevant chunks in top 20 | >= 0.80 |
| **Source diversity** | Unique sources in top 10 results | >= 3 |
| **Authority tier coverage** | Tier 1/2 sources in top 10 for legal queries | >= 1 |

### 4.4 Evaluation Scripts

- `eval_labeled_retrieval.py` — Full labeled retrieval eval with diff reporting. **Exits non-zero** if source hit rate < 50%, evidence hit rate < 30%, or authority@K < 40%.
- `eval_ndcg.py` — nDCG@K computation with parameter sweeps (lane weights, sub-query weights)
- `eval_chat_quality.py` — Chat response quality eval against `eval/chat_gold.jsonl`. **Exits non-zero** if answer correctness < 50% or citation correctness < 70%.
- `eval_legal_brief_quality.py` — Scenario legal-brief trust eval against `eval/legal_brief_eval.jsonl`. **Exits non-zero** if average trust score < 75%, grounding score < 85%, or status fit < 85%. With `--release-gate`, it also enforces Tier 2 deterministic blockers on fabricated citations, unsupported BLUFs, missing required `[LAW]` findings, and weak bucket-level results. With `--tier3`, it adds advisory semantic verification on `[LAW]` findings only, backed by a prompt-versioned cache.

---

## 5. Scenario Evaluation (End-to-End)

### 5.1 Golden Scenarios (`eval/scenario_eval.jsonl`)

14 geopolitical scenarios with expected outcomes:

| ID | Scenario | Key Checks |
|----|----------|------------|
| FONOP-01 | US Navy FONOP through NSR | UNCLOS Art. 87 cited, Russia CONFLICT |
| SVALBARD-01 | Svalbard fishing dispute | Svalbard Treaty cited |
| NSR-TRANSIT-01 | Commercial transit Northern Sea Route | Russian notification requirements |
| GREENLAND-01 | Greenland resource development | Denmark sovereignty assessment |
| MINING-SAMI-01 | Mining vs. indigenous rights | ILO 169 cited |
| ICEBREAKER-01 | Icebreaker fleet comparison | Fleet size data accuracy |
| CONTINENTAL-SHELF-01 | Overlapping shelf claims | CLCS procedures cited |
| CLIMATE-ACCORD-01 | Climate policy compliance | Paris Agreement referenced |
| NATO-EXERCISE-01 | NATO Arctic exercise | Alliance obligations checked |
| CHINA-RESEARCH-01 | Chinese research station | Svalbard Treaty access rights |
| DEESCALATION-01 | Diplomatic de-escalation | Bilateral agreement references |
| FISHING-DISPUTE-01 | Transboundary fishing | RFMO citations |
| NWP-TRANSIT-01 | Northwest Passage transit | Canadian internal waters claim |
| POLAR-CODE-01 | Polar Code compliance | IMO requirements cited |

### 5.2 Evaluation Metrics

| Metric | Description | Enforcement |
|--------|-------------|-------------|
| **Objective substring recall** | Fraction of expected objectives found in results | Exit 1 if < 60% |
| **Unsupported verdict rate** | Verdicts without citations | Exit 1 if > 10% |
| **URL violation rate** | LLM-generated URLs not from evidence | Exit 1 if > 0 |
| **Citation validity** | All cited source IDs exist in evidence pack (validated strictly against `evidence_sources` — fabricated/stale cites are flagged) | Exit 1 if < 100% |
| **Agency canonicalization** | Agencies match canonical forms (fuzzy match) | Reported, not gated |

All scenario and chat eval scripts exit non-zero on threshold failures. This makes them usable as CI gates or pre-merge checks.

### 5.3 Running Evaluations

```bash
# Full scenario eval against live endpoint (exits non-zero on quality failure)
python scripts/evaluate_scenarios.py --url http://localhost:8000

# Scenario quality eval (async, with baseline diff support)
python scripts/eval_scenario_quality.py --gold eval/scenario_eval.jsonl

# Legal brief trust eval (50 scenario briefs, live endpoint)
python scripts/eval_legal_brief_quality.py --url http://127.0.0.1:8011

# Chat quality eval (exits non-zero on quality failure)
python scripts/eval_chat_quality.py --gold eval/chat_gold.jsonl

# Retrieval quality eval (exits non-zero on quality failure)
python scripts/eval_labeled_retrieval.py
```

### 5.4 Phase E: Evidence-First Pipeline Evaluation

**25-scenario benchmark** (`scripts/eval_phase_e.py`) evaluating the evidence-first composition pipeline:

| Criterion | Target | Post-G Result |
|-----------|--------|---------------|
| EF routing rate | >= 80% | 88% (22/25) |
| EF fallback rate | < 15% | 5% (1/22) |
| Support coverage | >= 0.95 | 1.00 |
| BLUF support | >= 0.95 | 1.00 |
| Authority violations | 0 | 0 |
| LAW ok / bad ratio | ok > 0, bad = 0 | 8/0 |

```bash
# Run Phase E evaluation (exits non-zero if any criterion fails)
python scripts/eval_phase_e.py
```

### 5.5 Web A/B Comparison

**Controlled 25-scenario comparison** (`scripts/compare_web_ab.py`) measuring web retrieval impact:

- **Arm A**: `use_web=False` (curated sources only)
- **Arm B**: `use_web=True` (web retrieval enabled)
- All other pipeline settings held constant

Results: 12 scenarios helped by web, 0 web-caused regressions, 12 neutral. EF routing improved from 56% (Arm A) to 88% (Arm B).

```bash
# Run web A/B comparison (requires pre-computed Arm B results)
python scripts/compare_web_ab.py

# Run Arm B separately (takes ~60 min for 25 scenarios)
python scripts/run_arm_b.py
```

Saved results: `data/eval/web_ab_comparison.json`, `data/eval/web_ab_arm_b_raw.json`

Full evaluation progression documented in `data/eval/evaluation_progression.md`.

---

## 6. Invariants (Properties That Must Always Hold)

These are properties we enforce regardless of input:

1. **No fabricated URLs**: LLM output must never contain URLs not present in evidence pack
2. **No authority rescue**: `[LAW]` tag cannot appear on findings citing only tier 3+ sources
3. **No invalid citations**: Every cited source ID must exist in the evidence pack
4. **Confidence bounds**: All confidence scores must be in [0.0, 1.0]
5. **Risk bounds**: All risk dimension scores must be in [0.0, 1.0]
6. **Country normalization**: All country names in output must be from VALID_COUNTRIES set
7. **No empty verdicts**: Every assessment must have a verdict from the valid enum
8. **Quote provenance**: Quoted evidence must appear in the evidence pack (verified by D2 gate or approved quotes pool on EF path)
9. **Offline safety**: When OPENAI_API_KEY is unset, no LLM calls are attempted
10. **Rate limiting**: Requests exceeding RATE_LIMIT_PER_MINUTE receive 429 responses
11. **BLUF discipline**: BLUF must not exceed 3 sentences (deterministic hard cap on EF path)
12. **Authority-first selection**: Evidence-first synthesis prioritizes tier-1A sources when available
13. **Web quality guard**: Web results automatically suppressed when tier-1 density dilution exceeds 20pp

---

## 7. Regression Workflow

### 7.1 Baseline Capture

Before any code change:
```bash
python scripts/eval_labeled_retrieval.py --save-baseline
```

### 7.2 Diff Reporting

After code change:
```bash
python scripts/eval_labeled_retrieval.py --baseline eval_runs/baseline.json
# Prints regression diff; exits non-zero if thresholds breached
```

### 7.3 Veto Conditions

A release is blocked if any of:
- nDCG@10 drops by > 0.05 from baseline
- Any invariant test fails
- URL violation rate > 0%
- Citation validity < 100%
- Any quality gate (D1-D4, E1-E2) stops enforcing

---

## 8. Known Limitations and Planned Tests

### Current Gaps

| Gap | Impact | Planned Mitigation |
|-----|--------|--------------------|
| No UI acceptance tests | Frontend interaction regressions not caught | Add one Playwright smoke (parse → confirm → analyze → tab switch) |
| No performance budget tests | Latency regressions not caught | Add p95 latency assertions |
| Eval gold sets are small | 35 retrieval queries, 14 scenarios, 20 chat — limited coverage of edge cases | Expand to ~60/25/40 focused on hard legal, abstention, conflict, citation cases |
| Eval harnesses not in CI | Quality evals require live API/LLM — run manually | Add small mandatory subset (~10 queries) as pre-merge gate |
| Limited Chinese source testing | PLA/NDU sources newly added | Add PLA-specific retrieval queries |

### Confidence Calibration

The system previously included Expected Calibration Error (ECE) and Brier score computation via `app/confidence_calibration.py` (removed — experimental module not wired into runtime). Confidence labeling is now handled by `app/analysis/confidence_labels.py`. These metrics can be reintroduced behind a feature flag if needed.

---

## 9. CI/CD Pipeline

### GitHub Actions (`.github/workflows/ci.yml`)

| Job | Matrix | What It Does |
|-----|--------|--------------|
| **backend** | Python 3.11, 3.12 | Ruff lint + format check, pytest (1408 tests) |
| **frontend** | Node 22 | ESLint (strict — no `\|\| true`), TypeScript check, `next build`, vitest (73 tests) |

### Pre-Merge Requirements

- `ruff check` and `ruff format --check` pass on `app/`, `tests/`, `scripts/`
- All 1408 backend tests pass across Python 3.11-3.12
- Frontend ESLint passes (strict, not soft-failed)
- `next build` succeeds (catches real UI build regressions)
- TypeScript type check passes (`tsc --noEmit`)
- All 73 frontend tests pass
- Eval data schema tests pass (minimum counts, no orphans, type consistency)

---

## 10. How We Prevent Hallucinations

The pipeline supports two composition paths: **Evidence-First (EF)** and **Classic**.

### Evidence-First Path (activated when sufficient tier-1 evidence exists)

```
Input Scenario
     │
     ▼
┌──────────────┐
│ Parse (nano) │── Extract actions, countries, domain
└──────┬───────┘
       │
       ▼
┌──────────────┐
│ Retrieve     │── BM25 + FAISS hybrid + web search (default on)
│ (no LLM)     │── Multi-query decomposition + relationship queries
│              │── Web quality guard (adaptive suppression)
└──────┬───────┘
       │
       ▼
┌──────────────┐
│ Rerank (nano)│── Cross-encoder scoring with query-type rubrics
│              │── Semantic dedup (Jaccard 70%)
│              │── Per-source cap (4/source, 6 for treaties)
└──────┬───────┘
       │
       ▼
┌─────────────────┐
│ EF Routing Gate │── Tier-1A threshold, chunk count, intent check
│ (deterministic) │── Falls back to classic if insufficient evidence
└──────┬──────────┘
       │
       ▼
┌──────────────┐
│ Synthesize   │── Topic clustering → assertion extraction
│ (mini)       │── Authority-first selection (tier 1A prioritized)
│              │── Approved quotes pool (pre-verified spans)
└──────┬───────┘
       │
       ▼
┌──────────────┐
│ Evaluate     │── Quote verification anchoring (3-anchor system)
│ (mini)       │── Scope hook validation
└──────┬───────┘
       │
       ▼
┌──────────────┐
│ Compose      │── Findings-first BLUF (max 3 sentences)
│ (mini)       │── Structured findings with support_map
│              │── Approved quotes only (no fabrication)
│              │── D1-D3 gates + support_map validation
└──────┬───────┘
       │
       ▼
┌──────────────┐
│ Claim Audit  │── Post-composition verification (nano)
│ (nano)       │── Numerical + temporal validation
│              │── Assertion reference validation
│              │── Label downgrade enforcement
└──────┬───────┘
       │
       ▼
┌──────────────┐
│ Quality Gates│── E1: Defensibility scorecard
│ (no LLM)     │── E2: No-primary-authority policy
│              │── Evidence gap detection
│              │── URL stripping + citation validation
└──────────────┘
```

### Classic Path (fallback when evidence is insufficient for EF)

Uses direct evidence-to-report composition with the same post-hoc quality gates (D1-D4, E1-E2, claim audit).

Every claim in the output is traceable to a specific evidence chunk from the curated corpus or verified web source. The system never generates claims without citation backing.
