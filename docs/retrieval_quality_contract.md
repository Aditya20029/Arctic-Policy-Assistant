# Retrieval Quality Contract

> Precision-first evidence pipeline: every kept chunk must be defensibly relevant.
> When evidence is insufficient, declare it honestly.

---

## Mandatory Flow

```
Query
  |
  v
Build Dual Queries  (bm25_query: short summary | vector_query: summary + actions)
  |
  v
Retrieve (broad)
  |  - 3-tier FTS:  MUST-only --> must+should --> broad OR
  |  - Vector embeddings (uses vector_query for primary)
  |  - Hybrid RRF merge
  |
  v
Weighted RRF  (sub-query weight 0.4, cap best 3 contributions per chunk)
  |
  v
RRF Score Floor  (drop chunks below threshold)
  |  - legal_provision / factual: 0.010
  |  - comparison / analytical:   0.008
  |
  v
Rerank (LLM relevance scoring)
  |  - score: 0.0 - 1.0
  |  - is_relevant: bool
  |
  v
Hard Prune (ALWAYS enforced, unconditional)
  |  - Gate: score >= 0.25 AND is_relevant = true
  |  - Rescue band: if kept < MIN_CHUNKS_FOR_EVAL (6),
  |    allow score >= 0.20 with is_relevant = true
  |
  v
Evidence Sufficiency Check
  |  - anchor_coverage (0.50 weight)
  |  - source_diversity (0.30 weight)
  |  - country_coverage (0.20 weight, metadata-first)
  |
  v
Re-search OR INSUFFICIENT_EVIDENCE
  |  - Trigger: sufficiency < 0.40 OR chunks < MIN_CHUNKS_FOR_EVAL
  |  - Hard abort: sufficiency < 0.25 AND chunks < MIN_CHUNKS_FOR_EVAL
  |
  v
Web Retrieval (default on since Phase G)
  |  - Multi-query web search (Exa API, allowlisted domains)
  |  - Objective-aware web gap-fill
  |  - Quality guard: suppress if tier-1 density dilution > 20pp
  |
  v
Merge + Quality Guard
  |  - merge_packs(curated_pack, web_pack)
  |  - _web_quality_guard: curated_density >= 0.5 AND dilution > 0.20 → SUPPRESS
  |  - Per-request diagnostics in pack.diagnostics["web_policy"]
  |
  v
Evaluation --> EF Routing Gate --> Synthesis/Composition --> Report
```

---

## Gate Details

### 1. Dual Query Separation

| Query        | Used For                     | Content                     |
|-------------|------------------------------|-----------------------------|
| bm25_query  | FTS5 keyword matching        | Scenario summary only       |
| vector_query| Embedding / semantic search  | Summary + top 3 action terms|

Sub-queries for individual actions always use their own text for both BM25 and vector search.

### 2. 3-Tier FTS5 Queries

Built from `extract_anchor_terms()` (max 3 anchors):

| Tier | Query Structure | When Used |
|------|----------------|-----------|
| must_only | `"A1" AND "A2" AND "A3"` | 2+ anchors, tried first |
| must+should | `"A1" AND ("S1" OR "S2" ...)` | 1 anchor, or fallback from tier 1 |
| broad_or | `"T1" OR "T2" OR "T3" ...` | Final fallback (always present) |

Tier cascade: each tier is tried in order; falls back to the next if results < 5.

Anchor extraction priority (NO capitalization heuristic):
1. Multi-word domain phrases (continental shelf, northern sea route, ...)
2. Known legal/domain entities (UNCLOS, EEZ, FONOP, ...)
3. THESAURUS keys (abbreviations like NSR, NWP, ...)
4. Regex legal anchors (Article 76, Convention, Treaty, ...)
5. Country names from COUNTRY_ALIASES

### 3. Weighted RRF

- Primary query weight: **1.0**
- Sub-query weight: **0.4** (`_SUB_QUERY_RRF_WEIGHT`)
- Vector lane weight: **0.5** (`_VEC_RRF_WEIGHT`)
- Per-chunk contributions capped to **best 3** (`_MAX_RRF_LISTS_PER_CHUNK`)

This prevents ubiquitous chunks (appearing at low rank in many lists) from outranking a chunk at rank 1 in the primary query.

### 4. RRF Score Floor

Chunks below the floor are dropped before reranking:

| Query Type | Floor |
|-----------|-------|
| legal_provision | 0.010 |
| factual | 0.010 |
| comparison | 0.008 |
| analytical | 0.008 |

Diagnostics: `rrf_pre_floor_count`, `rrf_floor_dropped`, `rrf_floor_value`.

### 5. Reranker Pruning (Always Enforced)

**Primary gate**: `score >= 0.25 AND is_relevant = true`

**Rescue band** (when `kept < MIN_CHUNKS_FOR_EVAL`):
  - Relaxes threshold to `score >= 0.20` but still requires `is_relevant = true`
  - Prevents calibration noise from triggering false INSUFFICIENT

**All pruned**: Returns empty EvidencePack with `evidence_sufficient: False`.

Diagnostics: `rerank_kept_count`, `rerank_not_relevant_dropped`, `evidence_sufficient`.

### 6. Objectives Query Expansion (Capped)

- Per-term expansion capped to **4 terms**
- Generic blocklist prevents drift: `rights`, `protection`, `peoples`, `security`, `policy`, `law`, etc.
- Generic terms only allowed if they appear in the original query
- Total expansion hard-capped to **15 tokens**
- FTS query capped to **18 unique terms**

### 7. Legal Anchor Gate

`is_maritime_legal_context(query)` must return `True` before `_legal_anchor_rewrite()` runs.

Requires BOTH:
1. **Mandatory**: Legal intent term (article, treaty, convention, jurisdiction, ...)
2. **Plus one of**: Maritime legal entity (UNCLOS, EEZ, ...) OR maritime context term (sea, ocean, maritime, ...)

Prevents injection of UNCLOS/EEZ terms into non-legal queries like "Red Sea shipping disruption".

### 8. Evidence Sufficiency Scoring

Three weighted signals computed over top-20 chunks:

| Signal | Weight | Description |
|--------|--------|-------------|
| anchor_coverage | 0.50 | Fraction of must-have anchor terms found in chunk text |
| source_diversity | 0.30 | unique_sources / 5, capped at 1.0 |
| country_coverage | 0.20 | Fraction of requested countries with >= 1 chunk (metadata-first, alias-fallback) |

**Re-search trigger**: `sufficiency < 0.40` OR `chunks < MIN_CHUNKS_FOR_EVAL (6)`
**Hard abort**: `sufficiency < 0.25` AND `chunks < MIN_CHUNKS_FOR_EVAL`

Country coverage prefers source DB metadata (`sources.country` column); falls back to `COUNTRY_ALIASES` text matching only when metadata is absent.

---

## Diagnostics Emitted

Every pipeline run emits these diagnostic keys:

### RRF Stage
- `rrf_pre_floor_count`: chunks before floor
- `rrf_floor_dropped`: chunks dropped by floor
- `rrf_floor_value`: threshold used
- `fts_modes`: which FTS tier was used per query variant

### Reranker Stage
- `rerank_kept_count`: chunks surviving pruning
- `rerank_not_relevant_dropped`: chunks with is_relevant=false
- `evidence_sufficient`: bool (kept >= MIN_CHUNKS_FOR_EVAL)
- `rerank_score_summary`: top-5 and bottom-3 scores

### Sufficiency Stage
- `sufficiency_score`: composite 0-1 score
- `sufficiency_signals`: dict with anchor_coverage, source_diversity, country_coverage, anchors_checked, unique_sources

### Web Policy Stage (new in Phase G)
- `web_requested`: whether web search was requested
- `web_used`: whether web results were actually merged
- `web_source_count`: number of web sources retrieved
- `web_chunk_count`: number of web chunks merged
- `quality_guard_suppressed`: whether the quality guard suppressed web results
- `quality_guard_reason`: reason for suppression (e.g., `"tier1_dilution"`)
- `curated_tier1_density`: tier-1 evidence density from curated sources only
- `merged_tier1_density`: tier-1 evidence density after web merge

---

## Constants Reference

| Constant | Value | Location |
|----------|-------|----------|
| `RRF_SCORE_FLOOR` | 0.008 | curated_sqlite.py |
| `_SUB_QUERY_RRF_WEIGHT` | 0.4 | curated_sqlite.py |
| `_MAX_RRF_LISTS_PER_CHUNK` | 3 | curated_sqlite.py |
| `_STRICT_FTS_MIN_RESULTS` | 5 | curated_sqlite.py |
| `MIN_CHUNKS_FOR_EVAL` | 6 | reranker.py |
| `min_chunks_to_rerank` | 4 | reranker.py (param) |
| `score_threshold` | 0.25 | reranker.py (param) |
| Rescue band delta | 0.05 | reranker.py |
| Sufficiency re-search trigger | 0.40 | scenario_pipeline.py |
| Sufficiency hard abort | 0.25 | scenario_pipeline.py |
| Max anchors | 3 | query_expansion.py |
| Max expansion tokens | 15 | objectives_sqlite.py |
| Max FTS terms | 18 | objectives_sqlite.py |
| `SCENARIO_MAX_CHUNKS` | 50 | config.py |
| `SCENARIO_TIMEOUT_S` | 45 | config.py |
| `MAX_WEB_QUERIES` | 5 | config.py |
| `WEB_RETRIEVAL_ENABLED` | true | config.py (env) |
| `WEB_RETRIEVAL_STRATEGY` | default_on | config.py (env) |
| Web quality guard density threshold | 0.50 | retrieval.py |
| Web quality guard dilution tolerance | 0.20 | retrieval.py |

---

## Watch-outs

1. FTS strict query (must_only) does NOT include SHOULD terms — 3-tier design keeps them separate
2. Country coverage MUST prefer `sources.country` metadata; text mentions are fallback only
3. `vector_query` override is `q_idx == 0` ONLY — never applied to sub-queries
4. Rescue band ONLY activates when `kept < MIN_CHUNKS_FOR_EVAL`
5. Start with `score_threshold = 0.25`, rescue to `0.20`; tune via benchmark
6. Anchor extraction uses thesaurus/legal regex priority, NOT capitalization heuristic
7. Re-search triggers on EITHER low sufficiency OR low chunk count (not both required)
8. Web quality guard compares curated-only tier-1 density vs merged density; suppresses when curated >= 0.5 AND dilution > 0.20
9. Objective-aware web search is skipped if quality guard suppresses (web_pack set to None)
10. Web retrieval timeout is 50% of SCENARIO_TIMEOUT_S; objective-aware web timeout is 25%
