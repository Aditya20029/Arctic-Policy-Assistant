# Feature Engineering Report

## Arctic Policy Intelligence Engine — Capstone Project

**Date:** March 5, 2026 (updated from March 4, 2026)
**Branch:** `dev`
**Repository:** `/Users/gyanasai/Desktop/Capstone`

---

## Table of Contents

1. [Executive Summary](#1-executive-summary)
2. [Text Processing & Document Chunking](#2-text-processing--document-chunking)
3. [Embedding Generation & Vector Indexing](#3-embedding-generation--vector-indexing)
4. [BM25 / Full-Text Search Features](#4-bm25--full-text-search-features)
5. [Query Expansion & Rewriting](#5-query-expansion--rewriting)
6. [Hybrid Retrieval & Reciprocal Rank Fusion](#6-hybrid-retrieval--reciprocal-rank-fusion)
7. [Retrieval Routing by Query Type](#7-retrieval-routing-by-query-type)
8. [Evidence Pre-Gate (3-Signal Quality Check)](#8-evidence-pre-gate-3-signal-quality-check)
9. [AI-Powered Reranking](#9-ai-powered-reranking)
10. [Source Quality & Authority Features](#10-source-quality--authority-features)
11. [Parent-Child Chunk Expansion](#11-parent-child-chunk-expansion)
12. [Policy Objective Extraction](#12-policy-objective-extraction)
13. [Country & Entity Features](#13-country--entity-features)
14. [Risk Scoring (8-Dimension Model)](#14-risk-scoring-8-dimension-model)
15. [Cross-Country Conflict Detection](#15-cross-country-conflict-detection)
16. [Temporal & Freshness Features](#16-temporal--freshness-features)
17. [Confidence Calibration](#17-confidence-calibration)
18. [Citation & Grounding Features](#18-citation--grounding-features)
19. [Evidence Gap Detection](#19-evidence-gap-detection)
20. [Configuration & Hyperparameters Summary](#20-configuration--hyperparameters-summary)
21. [Scoring Formulas Reference Table](#21-scoring-formulas-reference-table)
22. [Validation & Evaluation Metrics](#22-validation--evaluation-metrics)
23. [Operational Guardrails & Security](#23-operational-guardrails--security)
24. [Known Limitations & Edge Cases](#24-known-limitations--edge-cases)
25. [Implementation Delta (Initial Design → Shipped System)](#25-implementation-delta-initial-design--shipped-system)
26. [Appendix A: Reproducibility Checklist](#26-appendix-a-reproducibility-checklist)
27. [System Invariants](#27-system-invariants)

---

## 1. Executive Summary

The Arctic Policy Intelligence Engine employs a multi-layered feature engineering pipeline to transform raw policy documents, web sources, and geopolitical data into structured, queryable intelligence. The system serves military legal analysts (JAG officers) by providing evidence-backed answers and scenario analyses across 10 Arctic nations.

**Feature engineering spans four major stages:**

1. **Ingestion & Representation** — Document chunking, text preprocessing, embedding generation, and full-text indexing
2. **Retrieval & Ranking** — Hybrid BM25 + vector search, query expansion, Reciprocal Rank Fusion (RRF), and AI-powered reranking
3. **Analysis & Scoring** — 8-dimension risk profiling, cross-country conflict detection, confidence calibration, and temporal reasoning
4. **Quality Assurance** — Evidence pre-gating, citation validation, claim auditing, and evidence gap detection

The pipeline processes ~152,000+ curated chunks, 12,800+ policy objectives, and 145,000+ embeddings from 956 sources, stored in a 1.6 GB SQLite database with FAISS vector indices.

**As of March 2026 (dev branch):** The retrieval pipeline has been redesigned as a **contract-first system** with bounded fusion, hard relevance gating, and sufficiency states. Key properties:

- **Bounded Weighted RRF** — per-chunk contribution caps prevent any single ranked list from dominating fusion. Lane weights and query weights are **query-adaptive** per routing profile (legal_provision favors BM25, comparison favors vector), tuned via nDCG sweeps with guardrails.
- **Authority gating** — authority boosts are multiplicative (not additive), applied only above an authority floor. No low-quality source can be "rescued" into the top results by accumulating small credits.
- **Defensibility enforcement** — Primary Authority (PA) rate tracking ensures legal_provision queries surface tier-1/2 authoritative sources. PA rate held at 88% in hybrid mode.
- **HyDE reliability** — deterministic HyDE always used (LLM HyDE disabled after A/B testing showed -6pp nDCG regression). Drift detection rejects entity contamination from templates.
- **Measured and tuned** — nDCG@5, Precision@5, and Authority@5 are tracked across 35 golden queries (4 types) with automated guardrails. Online baseline: nDCG@5=0.832, Precision@5=0.954, Authority@5=47.0%.

---

## 2. Text Processing & Document Chunking

**Source file:** `scripts/ingest_curated.py`
**Utilities:** `app/text_utils.py`

### 2.1 Document Ingestion Pipeline

The system ingests documents from multiple formats (PDF, DOCX, HTML) through a unified pipeline:

```
Raw Document → Format Extraction → Text Sanitization → Section Segmentation
→ Parent Chunking → Child Chunking → FTS Indexing → Database Storage
```

### 2.2 Text Sanitization

The `sanitize_text()` and `sanitize_chunk()` functions apply the following transformations:

| Transformation | Purpose |
|---|---|
| Remove control characters | Strip non-printable chars (U+0000–U+001F except newline/tab) |
| Remove Unicode replacement chars | Clean U+FFFD artifacts from encoding errors |
| Decode HTML entities | Convert `&amp;`, `&lt;`, etc. to plain text |
| Remove PDF artifacts | Strip header/footer markers, page numbers |
| Remove markdown noise | Clean formatting artifacts (`**`, `##`, etc.) |
| Normalize ligatures | Convert fi/fl ligatures to ASCII equivalents |
| Collapse whitespace | Multiple spaces/newlines → single space |

### 2.3 Garbled Text Detection

The `is_garbled()` function flags low-quality text segments:

- **Control character ratio > 10%** → flagged as garbled
- **Unicode replacement characters present** → flagged
- **Suspicious non-ASCII character density** → flagged

Garbled segments are excluded from indexing to prevent retrieval noise.

### 2.4 Language Detection

Simple heuristic detection for non-English content:

- **Russian:** Detects Cyrillic character ranges
- **Chinese:** Detects CJK Unified Ideograph ranges
- Non-English text receives metadata-only FTS indexing (heading + section path, no body text)

### 2.5 Chunking Strategy (Parent-Child Model)

The system uses a two-tier hierarchical chunking approach:

| Parameter | Parent Chunks | Child Chunks |
|---|---|---|
| **Max size** | 2048 characters | 512 characters |
| **Overlap** | 400 characters | 100 characters |
| **Purpose** | Full context for LLM reasoning | Fine-grained retrieval units |
| **Boundary** | Sentence-level splits | Sentence-level splits |

**Sentence boundary regex:** `(?<=[.!?])\s+`

**Section awareness:**
- HTML documents: Sections extracted respecting `h1`–`h4` heading hierarchy
- PDF documents: Section boundaries inferred via `segment_document()`
- Each child chunk retains a `parent_id` link for context expansion

### 2.6 Location Metadata

Each chunk stores its origin location for citation purposes:

- **PDF sources:** `{"type": "pdf", "page": N}`
- **HTML sources:** `{"type": "html", "section": heading[:80]}`

### 2.7 Content Hashing

Each chunk stores a SHA-256 content hash for:
- Deduplication during re-ingestion
- Freshness tracking (detect content changes on re-crawl)

### 2.8 RSS/Atom Feed Auto-Ingestion

**Source files:** `scripts/rss_ingest.py`, `data/rss_feeds.yaml`
**Feature flag:** `RSS_INGEST_ENABLED` (default: true)

The system supports auto-ingestion from RSS/Atom feeds to keep the corpus current:

```
RSS/Atom Feed → Parse entries → Canonicalize URLs → Dedupe by URL+hash
→ Fetch new/changed pages → Sanitize → Chunk → Index into SQLite + FTS5
```

**Seed list** (`data/rss_feeds.yaml`): 15 feeds across Arctic Council, IMO, NATO, US Coast Guard, Government of Norway, Government of Canada, and Arctic analysis outlets (CSIS, High North News, Arctic Institute).

**URL canonicalization:** Strips UTM/tracking parameters, normalizes trailing slashes, lowercases hosts. Prevents duplicate records from URL variants.

**Deduplication:** Before fetching a page, checks `sources.source_id` (derived from canonical URL hash). Existing sources get a `last_checked` timestamp update; only genuinely new URLs are fetched and chunked.

**Conditional GET (ETag/Last-Modified):** For existing sources older than 24 hours, the pipeline sends `If-None-Match` and `If-Modified-Since` headers using stored values from previous fetches. If the server responds with **304 Not Modified**, the source is marked as checked without re-fetching content, saving bandwidth and reducing load. When content has changed, old chunks are deleted and re-ingested.

**Feed trust policy:** To prevent corpus dilution from lower-quality feeds, per-run ingestion caps are enforced: **50 new sources** for tier-1 feeds, **10 new sources** for tier-2+ feeds.

**Metadata enrichment:** Each RSS-discovered source is tagged with `discovered_via = "rss"`, `feed_url`, `etag`, `last_modified_header`, `published_year` (from RSS pubDate), and `authority_tier` from the feed config.

---

## 3. Embedding Generation & Vector Indexing

**Source file:** `scripts/build_embeddings.py`

### 3.1 Embedding Model

| Parameter | Value |
|---|---|
| **Model** | `text-embedding-3-small` (OpenAI) |
| **Dimensions** | 1536 |
| **Storage format** | Binary struct (4 bytes per float, packed) |
| **Batch size** | 100 inputs per API call |
| **Max input length** | 8000 characters |

### 3.2 Contextual Chunk Headers (CCH)

A key innovation in the embedding pipeline is the use of **Contextual Chunk Headers** (CCH). Before embedding, each chunk is prepended with source metadata:

```
[source_title | section_path | heading]
<chunk_text>
```

This technique has been reported to significantly improve retrieval quality in prior research (Anthropic, 2024). In practice, CCH ensures the embedding captures document-level context rather than just the isolated chunk text, reducing false-positive retrievals for ambiguous policy terminology.

### 3.3 Embedding Storage

Two embedding tables serve different purposes:

| Table | Content | Purpose |
|---|---|---|
| `chunk_embeddings` | Chunk text embeddings | General retrieval |
| `objective_embeddings` | Policy objective embeddings | Semantic objective search |

### 3.4 FAISS Index Configuration

The system dynamically selects the FAISS index type based on corpus size:

**Small corpus (< 5,000 vectors):**
- Index type: `IndexFlatIP` (brute-force inner product)
- Exact nearest-neighbor search
- 100% recall

**Large corpus (≥ 5,000 vectors):**
- Index type: `IndexIVFFlat` (inverted file index)
- Centroids: `nlist = max(16, sqrt(n_vectors))`
- Probe parameter: `nprobe = min(10, nlist)`
- Trades recall for speed; tuned via `nlist`/`nprobe` to target high recall in practice

**Normalization:** All vectors are L2-normalized before indexing, converting inner product search into cosine similarity.

---

## 4. BM25 / Full-Text Search Features

**Source files:** `app/query_expansion.py`, `scripts/ingest_curated.py`

### 4.1 FTS5 Setup

The system uses SQLite FTS5 for BM25-based full-text search:

| Component | Configuration |
|---|---|
| **Table** | `chunks_fts` (virtual FTS5 table) |
| **Indexed columns** | `rowid`, `text` |
| **Query syntax** | `MATCH` with double-quoted tokens |
| **Token joining** | OR (disjunctive matching) |

### 4.2 FTS Query Sanitization

```
Input: "What is Russia's policy on Arctic shipping routes?"
→ Strip punctuation
→ Remove stop words (46-word set: a, an, the, is, are, was, were, ...)
→ Filter tokens (length > 1)
→ Cap at 40 tokens
→ Join with OR
Output: "russia" OR "policy" OR "arctic" OR "shipping" OR "routes"
```

### 4.3 Stop Word List

A curated 46-word stop list is applied:

```
a, an, the, is, are, was, were, be, been, being, have, has, had,
do, does, did, will, would, could, should, may, might, shall, can,
at, by, for, from, in, of, on, to, with, about, into, through,
that, this, these, those, it, its, and, or, but, not
```

### 4.4 Enriched FTS Text

The FTS index is enriched with metadata for better recall:

- **English documents:** `heading | section_path | full_text`
- **Non-English documents:** `heading | section_path` (metadata-only, for discovery without body noise)

### 4.5 IDF-Weighted Token Selection

**Source file:** `app/query_expansion.py` — `sanitize_fts_query_idf()`
**Feature flag:** `IDF_BM25_ENABLED` (default: true)

Instead of OR-joining all query tokens equally, the system selects discriminating terms by IDF score:

```
Query: "What is Russia's current policy on Northern Sea Route shipping?"
→ Tokenize + remove stopwords → 7 tokens
→ Compute IDF via fts5vocab: idf(t) = log((N - df + 0.5) / (df + 0.5) + 1)
→ Force anchors: "russia" (country), "route" (context)
→ Select top-12 by IDF, split into MUST + SHOULD groups
→ FTS5 MATCH: ("russia" AND "route") AND ("shipping" OR "northern" OR "policy" OR "sea")
```

The `chunks_vocab` virtual table (FTS5 vocabulary) provides document frequency per token without full-table scans.

**Token hygiene filter** (`_is_clean_token()`): Before IDF selection, tokens are validated to prevent OCR artifacts and junk from contaminating BM25 queries:

- **Digit-heavy** (>40% digits) — rejected (catches "abc123456", UUID fragments)
- **Too long** (>24 characters) — rejected (catches garbled OCR runs)
- **Low alpha ratio** (<60% alphabetic) — rejected (catches "1-2-3-4" patterns)
- **Anchor tokens** (country/instrument) — always kept regardless of hygiene checks

If hygiene + IDF selection produces an empty token set, the system falls back to a simple OR-join of the original tokens, ensuring retrieval never silently returns zero results.

| Parameter | Default | Description |
|---|---|---|
| `BM25_TOP_IDF` | 12 | Max tokens to keep after IDF selection |
| `BM25_MUST_TERMS` | 2 | Tokens in the required AND group |
| `BM25_FORCE_COUNTRY` | true | Always include country tokens in MUST group |
| `BM25_FORCE_INSTRUMENT` | true | Always include instrument tokens in MUST group |

**Phrase boosts** (`extract_phrases()`): Before building the FTS5 query, the system scans for legal/policy phrases that should be matched as multi-word units rather than individual tokens:

1. **User-quoted phrases**: `"innocent passage"` → FTS5 phrase `"innocent passage"`
2. **Article/section references**: `Article 234`, `Section 5` → phrase match
3. **Known domain phrases**: 20+ terms including `continental shelf`, `freedom of navigation`, `transit passage`, `northern sea route`, `polar code`, `ice-covered waters`

Detected phrases are injected into the **SHOULD group** (OR'd, not AND'd) so they boost relevance without reducing recall. This prevents legal multi-word terms from being tokenized and scattered across unrelated matches.

---

## 5. Query Expansion & Rewriting

**Source files:** `app/query_expansion.py`, `app/retrievers/curated_sqlite.py`

### 5.1 Arctic Domain Thesaurus

A bidirectional synonym dictionary maps domain-specific abbreviations and terms:

| Abbreviation | Expansion |
|---|---|
| NSR | Northern Sea Route, Northeast Passage |
| FONOP | Freedom of Navigation Operation |
| UNCLOS | UN Convention on the Law of the Sea |
| EEZ | Exclusive Economic Zone |
| CLCS | Commission on the Limits of the Continental Shelf |
| SAR | Search and Rescue |
| IMO | International Maritime Organization |
| AEPS | Arctic Environmental Protection Strategy |

The thesaurus contains **40+ domain-specific synonym pairs** with bidirectional mapping.

### 5.2 Country Alias Expansion

Each Arctic country is expanded to its known aliases:

| Canonical | Aliases |
|---|---|
| `us` | united states, america, american, u.s. |
| `russia` | russian, russian federation, moscow |
| `norway` | norwegian, oslo |
| `denmark` | danish, greenland, greenlandic |
| `canada` | canadian, ottawa |
| `sweden` | swedish, stockholm |
| `finland` | finnish, helsinki |
| `iceland` | icelandic, reykjavik |
| `china` | chinese, beijing, prc |
| `uk` | united kingdom, british, britain |

### 5.3 Rule-Based Query Expansion

```python
expand_query(query, max_synonyms_per_term=2, max_total_expansions=15)
```

Expansion is capped both per-term and globally to prevent query explosion.

### 5.4 LLM-Powered Query Understanding

For advanced retrieval, the system uses **gpt-5-nano** to perform query understanding:

**Input:** User query
**Output (structured JSON):**

| Field | Description |
|---|---|
| `hypothetical_document` | HyDE-style hypothetical answer (150–200 words) |
| `sub_queries` | 3–5 decomposed sub-queries |
| `query_type` | `legal_provision` \| `comparison` \| `factual` \| `analytical` |
| `type_confidence` | `high` \| `medium` \| `low` |
| `constraints.instrument` | Specific treaty/agreement mentioned |
| `constraints.actors` | Countries/organizations involved |
| `constraints.timeframe` | Temporal scope |
| `constraints.jurisdiction` | Geographic scope |

**Cache:** 128 entries, 1-hour TTL to avoid redundant LLM calls.

### 5.9 Deterministic HyDE (Forced — LLM HyDE Disabled)

**Source file:** `app/retrievers/curated_sqlite.py` — `_build_fallback_hyde()`

The system **always uses deterministic HyDE** regardless of LLM availability. A/B testing showed LLM-generated HyDE documents consistently hurt retrieval quality (nDCG@5 dropped from 0.864 to 0.768) because LLM HyDE drifts from corpus-specific terminology. The LLM is still called for query-type classification (`reasoning='minimal'`), but HyDE and sub-queries are always rule-based.

**Fallback generation:**

1. Extract actors from LLM constraints or regex entity extraction
2. Extract instruments from constraints or legal anchor patterns
3. Select a query-type-specific template (legal_provision, comparison, factual, analytical)
4. Fill template with extracted entities, instruments, jurisdiction, and topic keywords
5. Guarantee minimum 80 chars output

**Template examples:**

| Query Type | Template Focus |
|---|---|
| `legal_provision` | "Under {instrument}, the legal framework governing {jurisdiction} establishes specific provisions regarding {topic}..." |
| `comparison` | "A comparative analysis of {actors} approaches to {topic} in the Arctic reveals significant differences..." |
| `factual` | "According to official records and authoritative reports, {topic} in the Arctic region involves {actors}..." |
| `analytical` | "Analysis of {topic} in the Arctic context reveals complex interactions between geopolitical, legal, and environmental factors..." |

**Diagnostics per request:**
- `hyde_status`: `"llm"` (LLM-generated), `"fallback"` (deterministic), or `"unavailable"`
- `hyde_len`: length of the HyDE doc actually used
- `hyde_llm_len`: length of the LLM-generated HyDE (0 if empty)
- `hyde_fallback_used`: boolean
- `hyde_fallback_reason`: e.g., `"llm_hyde_empty|type=legal_provision|actors=2|instrument=yes"`

**A/B test results** (35 golden queries, online mode):

| Configuration | nDCG@5 | Authority@5 | Notes |
|---|---|---|---|
| Full LLM (HyDE + sub-queries) | 0.768 | 53.5% | LLM HyDE drifts from corpus terminology |
| Deterministic HyDE + LLM sub-queries | 0.814 | — | Sub-queries still add noise |
| **Deterministic HyDE + rule-based sub-queries** | **0.832** | **47.0%** | **Shipped configuration** |

LLM HyDE was disabled because it consistently hurt nDCG (-6pp) despite improving Authority (+6pp). The corpus-specific terminology in deterministic templates aligns better with BM25 and FAISS indices than freeform LLM text.

### 5.10 HyDE Drift Detection

**Source file:** `app/retrievers/curated_sqlite.py` — `_check_hyde_drift()`

Before using a HyDE document for vector embedding, the system checks whether the HyDE introduced entities not present in the original query:

1. Extract actors/instruments from both query and HyDE document
2. Compute set difference (entities in HyDE but not in query)
3. Filter out domain-generic terms ("Arctic Council")
4. If new entities found → reject the HyDE, fall back to raw query embedding

This applies to deterministic HyDE documents (LLM HyDE is disabled). In practice, drift detection caught 2/35 golden queries where the fallback template introduced entities (NATO, Denmark, UNCLOS) that the user didn't ask about.

### 5.5 Fallback Query Variants (Rule-Based)

When LLM query understanding is unavailable or fails, the system generates deterministic variants:

| Variant | Strategy |
|---|---|
| **Original** | Broad semantic + BM25 coverage |
| **Keyword-only** | Strip stop words, keep entities and key terms |
| **Legal-anchor** | Inject domain-specific legal terms (UNCLOS, FONOP, etc.) |
| **Entity-specific** | Per-entity sub-queries (for comparison queries) |

### 5.6 Legal Anchor Patterns

9 pattern categories trigger automatic legal term injection:

| Pattern Category | Example Triggers | Injected Anchors |
|---|---|---|
| Maritime | sea, ocean, maritime, navigation | UNCLOS, innocent passage, EEZ |
| Military | military, defense, nato, fonop | FONOP, freedom of navigation |
| Economic | sanction, export, trade, energy | OFAC sanctions, Arctic LNG |
| Environmental | climate, pollution, ice, ecosystem | Paris Agreement, AEPS |
| Indigenous | indigenous, sami, inuit | ILO 169, UNDRIP |
| Sovereignty | sovereignty, territorial, border | Continental shelf, CLCS |
| Governance | governance, council, treaty | Arctic Council, Ottawa Declaration |
| Nuclear | nuclear, radioactive, waste | OSPAR, London Convention |
| Search & Rescue | rescue, emergency, safety | Arctic SAR Agreement |

### 5.7 Selective Synonym Expansion (Anchor-Gated)

**Source file:** `app/query_expansion.py` — `selective_expand_query()`
**Feature flag:** `SELECTIVE_SYNONYM_EXPANSION_ENABLED` (default: true)

Thesaurus expansion can hurt precision when retrieval is already well-anchored. The system gates expansion behind a cheap BM25 probe:

1. Run BM25 probe on the raw (unexpanded) query, returning top-5 chunks
2. Compute **anchor hit rate** = fraction of chunks mentioning query anchors (country names, instrument terms)
3. If anchor_hit_rate >= `SYNONYM_ANCHOR_THRESHOLD` (default: 0.6) → **skip expansion** (retrieval is already anchored)
4. If anchor_hit_rate < threshold → **apply expansion** as repair

This makes synonym expansion a corrective tool rather than always-on noise. Diagnostics logged per query: `synonyms_applied`, `anchor_hit_rate`, `synonyms_added_count`, `reason`.

**Agreement-aware signal:** After the evidence pre-gate computes BM25/vector Jaccard agreement, the system detects a special case: expansion was skipped as "well_anchored" but agreement is weak (< 0.18). This is flagged as `anchored_but_disagree` in diagnostics — a signal that BM25 found anchor-relevant results but they differ significantly from vector results, suggesting the query may benefit from manual review or alternative expansion strategies. This signal is included in the `metrics_json` audit log for offline analysis.

### 5.8 Auto-Thesaurus Extraction (Corpus-Mined)

**Source file:** `scripts/build_auto_thesaurus.py`
**Output:** `data/auto_thesaurus.json`
**Feature flag:** `AUTO_THESAURUS_ENABLED` (default: true)

The system can auto-mine acronyms and aliases from the corpus to supplement the manual thesaurus:

**Extraction patterns:**
- Acronyms: `Full Name (ACRONYM)` and inverse `ACRONYM (Full Name)` where acronym is 2–10 uppercase letters
- Alias phrases: `X, also known as Y`, `X, referred to as Y`, `hereinafter "Y"`
- Legal definitions: `(hereinafter "Agreement")`, `(hereinafter referred to as "the Commission")`
- Defined terms: `(the "Commission")`, `("Agreement")`

**Validation rules:**
- Expansions must be 4–80 characters
- Stopword ratio < 40%
- Acronym must appear in corpus >= 3 times
- Co-occurrence count >= 2
- Blocklisted false positives excluded (PDF, HTML, DOC, etc.)
- Manual thesaurus entries take precedence on conflicts

**Output:** Bidirectional mappings with count and confidence scores, merged with manual thesaurus at runtime.

---

## 6. Hybrid Retrieval & Reciprocal Rank Fusion

**Source file:** `app/retrievers/curated_sqlite.py`

### 6.1 Dual-Channel Retrieval

Each query variant triggers two parallel retrieval channels:

```
Query Variant ─┬─→ BM25 (FTS5 MATCH) ──────→ Ranked list 1
               └─→ FAISS (vector similarity) → Ranked list 2
                                                    │
                    Bounded Weighted RRF Fusion ◄───┘
                                │
                        Merged ranked list
```

### 6.2 Bounded Weighted RRF Formula

The core fusion formula with constant `K = 60` and **per-chunk contribution caps**:

```
rrf_contribution = lane_weight × query_weight / (K + rank + 1)
rrf_score[chunk_id] += rrf_contribution   (if n_lists < max_lists for this chunk)
```

**Lane weights** — **query-adaptive** per routing profile (added March 5, 2026):

| Query Type | BM25 | Vector | sub_q | Rationale |
|---|---|---|---|---|
| `legal_provision` | **1.4** | 0.9 | 0.25 | Favor lexical for exact treaty text |
| `comparison` | 0.8 | **1.5** | 0.45 | Favor semantic for cross-country matching |
| `factual` | **1.2** | 1.0 | 0.30 | Favor lexical for named entities/dates |
| `analytical` | 1.0 | 1.2 | 0.35 | Global defaults — no change |

Precedence: environment variable override > profile weight > global constant. This allows per-query-type tuning without changing the analytical baseline.

**Query weights:**

| Query Role | Default Weight | Rationale |
|---|---|---|
| Primary query | 1.0 | Full contribution from the user's original intent |
| Sub-queries | **0.35** (varies by type) | Dampened — reduces sub-query noise without losing recall |

**Per-chunk contribution cap** (`_MAX_RRF_LISTS_BY_TYPE`):

| Query Type | Max Lists | Effect |
|---|---|---|
| `factual` | 2 | Tight — prevents generic chunks from accumulating across many lists |
| `legal_provision` | 3 | Moderate — allows treaty articles to appear in multiple lists |
| `analytical` | 3 | Moderate |
| `comparison` | 4 | Loose — comparison queries have more sub-queries and need broad coverage |

The contribution cap is the key **bounding** mechanism: a chunk that appears in 6 different ranked lists (3 variants × 2 channels) will only accumulate RRF score from its first `max_lists` appearances. This prevents "noisy popular" chunks from dominating the fusion output.

### 6.3 Multi-Query Fusion

The system generates **3–5 query variants** per user query (from LLM sub-queries or rule-based rewrites). Each variant produces its own BM25 + vector ranked lists. All lists are fused into a single bounded ranking via RRF:

```
Total ranked lists per query = N variants × 2 channels = up to 10 lists
Final score = Σ (capped RRF contributions across all lists)
```

Diagnostics expose per-chunk contribution traces (`rrf_top_contribs`) showing which lanes and queries contributed to each chunk's final score.

### 6.4 Fetch Depth Control

```python
fetch_k = min(effective_k × fetch_k_multiplier, 80)
```

The `fetch_k_multiplier` varies by query type (see Section 7), ensuring broader candidate pools for comparison queries and tighter pools for factual lookups.

### 6.5 End-to-End Ranking Pipeline Summary

The complete retrieval-to-output pipeline, combining elements from Sections 5–11:

```
1. Query Understanding (§5)
   └─ LLM classifies type + generates HyDE + sub-queries → 3–5 query variants
   └─ HyDE fallback if LLM returns empty (§5.9)
   └─ Rule-based fallback if LLM fails entirely (§5.5)

2. Dual-Channel Retrieval (§6)
   └─ N variants × 2 channels (BM25 + FAISS) = up to 10 ranked lists
   └─ HyDE drift detection rejects entity contamination (§5.10)

3. Bounded Weighted RRF Fusion (§6.2)
   └─ Lane weights: BM25=1.0, vec=1.2 (tuned via nDCG sweep)
   └─ Query weights: primary=1.0, sub=0.35 (tuned via nDCG sweep)
   └─ Per-chunk contribution cap by query type (2–4 lists max)

4. Query-Type Routing (§7)
   └─ Apply type-specific k_mult, fetch_mult, instrument_boost
   └─ Dual-profile at 0.5× if type confidence is low

5. Score Augmentation (§10)
   └─ × instrument_boost (1.3–1.5× for matching treaties)
   └─ × authority_multiplier (tier-based, applied ONLY above authority floor)
   └─ × doc_type_multiplier, perspective_multiplier
   └─ Max compound multiplier ≤ 1.21
   └─ − country_penalty (0.35× for off-country chunks in fallback pass)

6. Source Diversity Cap (§10)
   └─ Pre-rerank cap: 8–10 per source (loose, avoids treaty starvation)
   └─ Post-rerank cap: 3–4 per source (tight, enforced after scoring)
   └─ Treaty exception: legal_provision allows up to 5 from treaty/statute tier≤2

7. Evidence Pre-Gate (§8)
   └─ 3-signal check (score, diversity, blended agreement)
   └─ Agreement = 0.5×chunk_Jaccard + 0.5×source_Jaccard
   └─ If insufficient → failure mode cataloging + CRAG corrective retrieval
   └─ Merge corrective results and re-score

8. AI Reranking (§9)
   └─ Pre-LLM dedup (4-gram Jaccard ≥ 0.70)
   └─ LLM scoring with type-specific rubric + constraint hints
   └─ Prune < 0.25 (min 4 retained)
   └─ Post-rerank dedup (6-gram Jaccard ≥ 0.92)

9. Context Expansion (§11)
   └─ Sibling window ±2 for incomplete chunks
   └─ Parent fallback if siblings unavailable

10. Output
    └─ Final ranked EvidencePack → LLM for answer/report generation
```

---

## 7. Retrieval Routing by Query Type

**Source file:** `app/retrievers/curated_sqlite.py`

### 7.1 Query Type Profiles

Each classified query type maps to a tuned retrieval profile:

| Query Type | k_mult | fetch_mult | instrument_boost | pre_gate_threshold | max_per_src |
|---|---|---|---|---|---|
| `legal_provision` | 0.75 | 2 | 1.5 | 0.025 | 4 |
| `comparison` | 1.5 | 4 | 1.0 | 0.020 | 3 |
| `factual` | 0.5 | 2 | 1.3 | 0.035 | 4 |
| `analytical` | 1.0 | 3 | 1.3 | 0.030 | 4 |

**Parameter explanations:**
- `k_mult`: Multiplier on the number of final results to return
- `fetch_mult`: Multiplier on the candidate pool size (broader pool → better recall)
- `instrument_boost`: Score multiplier for chunks matching a referenced legal instrument
- `pre_gate_threshold`: Minimum RRF score to pass the evidence quality gate
- `max_per_src`: Maximum chunks from any single source (prevents source dominance)

### 7.2 Dual-Profile Routing (Low Confidence)

When the LLM classifies a query with `low` or `medium` confidence, the system uses **two profiles simultaneously**:

| Primary Type | Secondary Type |
|---|---|
| `legal_provision` | `analytical` |
| `comparison` | `analytical` |
| `factual` | `legal_provision` |
| `analytical` | `factual` |

The secondary profile contributes at **50% weight** (0.5×) to the final RRF scores.

---

## 8. Evidence Pre-Gate (3-Signal Quality Check)

**Source file:** `app/retrievers/curated_sqlite.py` — `_evidence_pre_gate()`

### 8.1 Three Quality Signals

Before passing evidence to the LLM, a quality gate checks three independent signals:

| Signal | Metric | Threshold | Interpretation |
|---|---|---|---|
| **Score** | Top RRF score | Varies by query type (0.02–0.04) | Are the best results actually relevant? |
| **Diversity** | Unique sources in top-5 | < 2 sources | Is evidence from multiple perspectives? |
| **Agreement** | Blended Jaccard (chunk + source) | < 0.18 | Do lexical and semantic search agree? |

**Blended Agreement (updated March 2026):**

The agreement signal now uses a 50/50 blend of chunk-level and source-level Jaccard similarity:

```
agreement = 0.5 × Jaccard(BM25_chunk_ids, Vec_chunk_ids) + 0.5 × Jaccard(BM25_source_ids, Vec_source_ids)
```

Source-level Jaccard rescues cases where BM25 and vector search hit the same source but different chunks (e.g., sibling-expansion selecting different paragraphs from the same treaty). Pure chunk-level Jaccard would flag these as "disagreement" even though both retrieval channels agree on the authoritative source.

**Availability flags:** When vector search returns no results (`vec_set` is empty), agreement is undefined — not weak. The gate sets `agreement_weak = False` and `agreement_chunk_available = False` / `agreement_source_available = False` to prevent false-positive gating in offline/BM25-only mode.

**Diagnostics:** `agreement_chunk_set_sizes` and `agreement_source_set_sizes` report the BM25/vec set sizes used in the Jaccard computation for offline analysis.

### 8.2 Gate Trigger Logic

```
insufficient = score_weak AND (diversity_weak OR agreement_weak)
```

The gate fires only when the score signal is weak **and** at least one of the other signals confirms quality issues.

### 8.3 Corrective Retrieval (CRAG)

When the pre-gate fires, the system performs **Corrective Retrieval Augmented Generation (CRAG)**:

| Weak Signal | Corrective Strategy |
|---|---|
| Low diversity | Reformulate query with domain-specific keywords |
| Low agreement | Add legal anchor terms to align BM25 and vector search |

The corrective query is then re-run through BM25 + vector search, and results are merged with the original candidates.

### 8.4 Failure Mode Cataloging

When the pre-gate determines evidence is insufficient, the system classifies the failure into one of five diagnostic categories with actionable remediation guidance:

| Failure Mode | Trigger Condition | Remediation |
|---|---|---|
| `NO_RELEVANT_CONTENT` | All three signals weak (score + diversity + agreement) | Topic may not exist in corpus. Try web search or broader query terms. |
| `AMBIGUOUS_QUERY` | Score weak + BM25/vector retrievers disagree | Query may be too vague — try more specific legal terms. |
| `NARROW_CORPUS` | Score weak + only one source in top-5 | Corpus may lack coverage for this topic. |
| `WEAK_MATCH` | Score weak only | Try alternative search terms or check corpus coverage. |
| `MIXED_SIGNALS` | Multiple weak signals but no clear pattern | Consider query reformulation. |

The failure mode and remediation are included in the pre-gate result dictionary, enabling downstream components (LLM prompts, frontend indicators) to explain *why* retrieval struggled and suggest corrective actions.

---

## 9. AI-Powered Reranking

**Source file:** `app/retrievers/reranker.py`

### 9.1 Near-Duplicate Detection (Pre-LLM)

Before LLM reranking, a deduplication pass removes near-duplicates:

**Method:** 4-character n-gram Jaccard similarity

```
Jaccard(A, B) = |ngrams(A) ∩ ngrams(B)| / |ngrams(A) ∪ ngrams(B)|
```

**Threshold:** 0.70 (70% n-gram overlap → merge, keeping the higher-scored chunk)

### 9.2 LLM Reranking

**Model:** gpt-5-nano (with minimal reasoning for speed)

Each candidate chunk is scored against the query using a **type-specific rubric**:

| Query Type | High Score (0.8–1.0) | Low Score (0.2–0.4) |
|---|---|---|
| `legal_provision` | Contains exact legal text, treaty articles | Vague summary or secondary commentary |
| `comparison` | Country-specific data, direct comparison | Generic background, single-country only |
| `factual` | Concrete facts, numbers, dates, names | Discursive analysis without specifics |
| `analytical` | Strategic context, multi-factor analysis | Surface-level or outdated commentary |

### 9.3 Reranker Hints

Optional metadata hints improve reranking accuracy:

| Hint | Effect |
|---|---|
| `country_hint` | Prefer chunks mentioning the target country |
| `instrument_hint` | Boost chunks referencing the specific treaty/agreement |
| `query_type` | Apply the appropriate scoring rubric |
| `timeframe_hint` | Prefer chunks with dates/events from the query's temporal scope; older/undated content scores lower unless foundational law |
| `jurisdiction_hint` | Boost chunks discussing the specific jurisdiction (territorial waters, EEZ, continental shelf, high seas) |

### 9.4 Comparison Entity Diversity Enforcement

For comparison queries, the reranker enforces minimum representation per entity:

```python
min_per_entity = max(2, target_k // len(compared_entities))
```

This prevents one country from dominating the evidence when comparing multiple nations.

### 9.5 Score Pruning

- **Pruning threshold:** 0.25 (chunks scoring below are dropped)
- **Minimum retention:** 4 chunks (even if all score below threshold)

### 9.6 Post-Rerank Semantic Deduplication

After LLM reranking, a second deduplication pass removes semantically near-duplicate chunks that survived the pre-LLM dedup (Section 9.1) due to surface-level textual differences:

**Method:** 6-character n-gram Jaccard similarity (larger n-grams than pre-LLM dedup for tighter semantic matching)

```
Jaccard(A, B) = |ngrams₆(A) ∩ ngrams₆(B)| / |ngrams₆(A) ∪ ngrams₆(B)|
```

**Threshold:** 0.92 (92% n-gram overlap → drop the lower-scored duplicate)

**Key differences from pre-LLM dedup (Section 9.1):**

| Parameter | Pre-LLM Dedup | Post-Rerank Dedup |
|---|---|---|
| **N-gram size** | 4 characters | 6 characters |
| **Threshold** | 0.70 | 0.92 |
| **Purpose** | Remove obvious duplicates cheaply | Remove semantic near-duplicates after scoring |
| **Minimum chunks** | 4 retained | Only triggers when > 3 chunks remain |

This two-stage approach ensures the LLM sees a diverse candidate set (broad 0.70 dedup) while the final output avoids redundancy (tight 0.92 dedup).

---

## 10. Source Quality & Authority Features

**Source file:** `app/retrievers/source_quality.py`

### 10.1 Authority Tier Classification

Every source is classified into one of three tiers based on its domain:

**Tier 1 — Government & International Organizations (Score: 1.0):**

| Category | Example Domains |
|---|---|
| US Government | .gov, .mil |
| Canadian Government | .gc.ca |
| International | .un.org, .nato.int, .arcticcouncil.org, .imo.org |
| Nordic | regjeringen.no, government.se, valtioneuvosto.fi |
| Russian | kremlin.ru, mid.ru, arctic.gov.ru |
| Research Institutes | npolar.no, fni.no, sipri.org |

**Tier 2 — Think Tanks & Academic (Score: 0.7):**

| Category | Example Domains |
|---|---|
| Think Tanks | csis.org, rand.org, brookings.edu, cfr.org |
| Academic | .edu, .ac.uk |
| News of Record | reuters.com, bbc.co.uk |

**Tier 3 — General Web (Score: 0.4):**
All other sources.

**Curated Override (Score: 0.9):**
Sources from the curated database receive a fixed authority score of 0.9, regardless of domain.

### 10.2 Conditional Authority Multipliers (updated March 2026)

Authority boosts are **multiplicative**, applied only to chunks that already exceed the authority floor. This replaces the prior additive credit system.

**Authority floor:** The minimum RRF score required before any authority boost is applied:

```
authority_floor = median(top_5_rrf_scores) × 0.45
```

Chunks below the floor receive **no authority boost at all** — this is the "no-rescue" invariant. Low-quality chunks cannot be promoted into the top results by accumulating small authority credits.

**Multiplier factors:**

| Factor | Tier 1 | Tier 2 | Tier 3 |
|---|---|---|---|
| Authority tier | 1.08 | 1.04 | 1.00 (no boost) |
| Document type (preferred) | 1.06 | 1.06 | 1.06 |
| Perspective (nation-authored, single-country legal/factual) | 1.05 | 1.05 | 1.05 |

**Compound multiplier cap:** The maximum compound multiplier (tier × doc_type × perspective) is capped at **1.21** to prevent authority stacking from overriding relevance.

```
compound = authority_mult × doc_type_mult × perspective_mult
effective_mult = min(compound, 1.21)
final_score = base_rrf × effective_mult    (only if base_rrf > authority_floor)
```

**Diagnostics:**
- `authority_multiplier_counts`: how many chunks received each multiplier factor
- `authority_multiplier_examples`: sample chunks showing applied multipliers and resulting scores
- `authority_floor_dropped`: count of chunks below the floor that received no boost

### 10.3 Source Diversity Enforcement (Pre-Rerank and Post-Rerank)

Source diversity is enforced at two stages to balance treaty coverage with source variety:

**Pre-rerank cap** (loose): `MAX_PER_SOURCE = 8–10` chunks per source. This prevents any single source from flooding the reranker's input, while allowing treaty-heavy results to pass through for scoring.

**Post-rerank cap** (tight): `post_rerank_max_per_src = 3–4` chunks per source (varies by query type). Enforced after reranking, so the cap operates on scored, quality-validated results.

**Treaty exception** (legal_provision queries only): When a query targets a specific legal instrument, the system allows up to **5 chunks from treaty/statute sources** (authority tier ≤ 2 with rerank score ≥ 0.85). This prevents the diversity cap from discarding highly-relevant articles from the treaty the user is asking about.

**Truncation diagnostics:**
- `post_rerank_truncation_events`: count of chunks dropped by the post-rerank cap
- `best_dropped_score`: the highest rerank score among dropped chunks (signals potential quality loss from truncation)

### 10.4 Source Reordering

Within retrieval results, sources are reordered to **float high-authority sources to the top**, while preserving relative order within each tier.

---

## 11. Parent-Child Chunk Expansion

**Source file:** `app/retrievers/curated_sqlite.py`

### 11.1 Sibling Window Expansion

When a child chunk is retrieved, the system expands context by including neighboring sibling chunks:

```
Sibling Window = ±2 chunks around the hit
```

```
[chunk_n-2] [...] [chunk_n-1] [...] [HIT: chunk_n] [...] [chunk_n+1] [...] [chunk_n+2]
```

Siblings are joined with `" [...] "` separators.

### 11.2 Conditional Expansion Logic

Not all chunks benefit from expansion. The system applies expansion conditionally:

| Condition | Action |
|---|---|
| Chunk has unresolved references (pronouns, cross-refs) | Expand with siblings |
| Chunk starts mid-sentence | Expand with preceding sibling |
| Chunk is self-contained | Use chunk as-is (no expansion) |
| Expansion fails or no siblings | Fall back to full parent text |

This conditional approach prevents context dilution while ensuring completeness where needed.

---

## 12. Policy Objective Extraction

**Source file:** `scripts/build_objectives.py`

### 12.1 Extraction Method

Policy objectives are extracted from documents using **heuristic pattern matching**, not LLM-based extraction:

- Pattern detection for objective-like language (goals, priorities, aims, strategic interests)
- Section heading analysis (look for "objectives", "priorities", "strategic goals")
- Country attribution based on document metadata and entity mentions

### 12.2 Objective Storage

| Table | Fields |
|---|---|
| `objectives` | id, country, text, domain, source_id |
| `objectives_fts` | FTS5 virtual table for BM25 objective search |
| `objective_embeddings` | 1536-dim vectors for semantic objective search |
| `objectives_coverage` | Tracks which sources support each objective |

### 12.3 Objective Retrieval

**Source file:** `app/retrievers/objectives_sqlite.py`

Objectives are retrieved using a dual strategy:
1. **BM25 search** via FTS5 for keyword-matched objectives
2. **Semantic search** via FAISS for meaning-matched objectives

Results are fused and capped at **15 objectives per country** (`MAX_OBJ_PER_COUNTRY`).

---

## 13. Country & Entity Features

**Source files:** `app/config.py`, `app/retrievers/relationships.py`

### 13.1 Country Normalization

The system maintains a comprehensive normalization map for country identification:

```
"united states" → "us"
"america"       → "us"
"u.s."          → "us"
"russian federation" → "russia"
"moscow"        → "russia"
"greenland"     → "denmark"
... (all 10 Arctic nations + aliases)
```

### 13.2 Country Relationship Data

**Source file:** `data/relationship_seed.csv`

Pre-loaded relationship data captures bilateral dynamics:

| Feature | Values |
|---|---|
| Country pair | (country_a, country_b) |
| Relationship type | alliance, rivalry, neutral, cooperative, contested |
| Domains | military, economic, environmental, maritime, etc. |

### 13.3 Country Filtering in Retrieval

The retrieval pipeline applies country-aware filtering:

- **Pass 1 (strict):** Return only chunks tagged to the target country
- **Pass 2 (fallback):** If Pass 1 yields < 5 chunks, include all chunks but apply a **score penalty of 0.35** to non-country-tagged chunks

---

## 14. Risk Scoring (8-Dimension Model)

**Source file:** `app/analysis/risk_scoring.py`

### 14.1 Risk Dimensions

The system evaluates geopolitical risk across 8 independent dimensions:

| # | Dimension | Default Weight | Description |
|---|---|---|---|
| 1 | **Sovereignty** | 20% | Territorial integrity, border disputes, claims |
| 2 | **Treaty** | 15% | Treaty compliance, violations, obligations |
| 3 | **Military** | 15% | Military posture, deployments, escalation |
| 4 | **Maritime** | 10% | Shipping routes, naval access, maritime boundaries |
| 5 | **Environmental** | 5% | Environmental impact, resource exploitation |
| 6 | **Diplomatic** | 15% | Diplomatic relations, alliances, sanctions |
| 7 | **Economic** | 10% | Trade, resource access, economic leverage |
| 8 | **Cascade** | 10% | Spillover effects, chain reactions |

### 14.2 Weighted Keyword Scoring

Each dimension has a curated keyword list with per-keyword weights:

**Example — Sovereignty dimension:**

| Keyword | Weight |
|---|---|
| annexation | 2.0 |
| occupation | 2.0 |
| claim | 1.5 |
| sovereign | 1.5 |
| territorial | 1.5 |
| border | 1.2 |
| jurisdiction | 1.0 |

**Example — Military dimension:**

| Keyword | Weight |
|---|---|
| missile | 2.0 |
| warship | 2.0 |
| submarine | 2.0 |
| weapon | 2.0 |
| armed | 1.8 |
| deployment | 1.5 |
| military | 1.2 |

### 14.3 Keyword Scoring Formula

```
weight_sum = Σ(weight for each keyword found in text)
dimension_score = min(1.0, weight_sum / (weight_sum + 4.0))
```

This **sigmoid-like saturation function** ensures:
- Scores range from 0.0 to 1.0
- Diminishing returns after ~4 keyword hits (weight_sum ≈ 6)
- A single high-weight match (e.g., "annexation" at 2.0) produces a meaningful score (~0.33)

### 14.4 Confidence-Weighted Text Corpus

Before keyword scoring, the input text corpus is weighted by assessment confidence:

| Confidence Level | Repetitions |
|---|---|
| High (≥ 0.8) | 3× (text repeated 3 times) |
| Medium (0.5–0.8) | 2× |
| Low (< 0.5) | 1× |

This amplifies high-confidence evidence in the keyword matching process.

### 14.5 Conflict Dampener

A dampening factor prevents over-inflation of risk when few conflicts exist:

```
conflict_ratio = n_conflicts / (n_conflicts + n_satisfied)
conflict_dampener = 0.3 + 0.7 × conflict_ratio
```

- Range: [0.3, 1.0]
- When most objectives are satisfied (ratio → 0), dampener ≈ 0.3 (strong dampening)
- When most objectives are in conflict (ratio → 1), dampener ≈ 1.0 (no dampening)

### 14.6 Domain-Adaptive Weight Profiles

Depending on the scenario domain, dimension weights shift to reflect relevant priorities:

| Domain | Sov | Treaty | Mil | Mar | Env | Dip | Econ | Casc |
|---|---|---|---|---|---|---|---|---|
| Default | 0.20 | 0.15 | 0.15 | 0.10 | 0.05 | 0.15 | 0.10 | 0.10 |
| Maritime | 0.15 | 0.15 | 0.12 | **0.28** | 0.05 | 0.10 | 0.05 | 0.10 |
| Military | 0.22 | 0.12 | **0.28** | 0.10 | 0.03 | 0.12 | 0.05 | 0.08 |
| Economic | 0.10 | 0.12 | 0.05 | 0.08 | 0.03 | 0.22 | **0.30** | 0.10 |

Additional domain profiles exist for: environmental, sovereignty, diplomatic, treaty, indigenous, scientific, and energy.

### 14.7 Structural Boosts

Cross-country interactions contribute additional score boosts:

| Condition | Boost |
|---|---|
| Per conflict | `+0.04 × n_conflicts × avg_conflict_confidence` |
| Per cross-country interaction | `+0.05 × n_cross` |
| Diplomatic dimension: per cross-country | `+0.10` (capped at +0.30) |
| Cascade dimension: ≥2 cross-country | `+0.25` |
| Cascade dimension: 1 cross-country | `+0.10` |

### 14.8 Risk Classification Thresholds

| Level | Criteria |
|---|---|
| **CRITICAL** | Overall score ≥ 0.65 AND ≥ 2 dimensions scoring ≥ 0.7 |
| **HIGH** | Overall score ≥ 0.55 |
| **MEDIUM** | Overall score ≥ 0.30 |
| **LOW** | Overall score < 0.30 |

---

## 15. Cross-Country Conflict Detection

**Source file:** `app/analysis/conflict_detection.py`

### 15.1 Three Detection Strategies

The system identifies conflicts between countries through three independent strategies:

**Strategy 1 — Direct Opposition:**
- Country A has a `CONFLICT` verdict on an objective where Country B has `SATISFIED`
- Severity: `high` if Country A has ≥ 2 conflicting objectives, else `medium`

**Strategy 2 — Shared Friction:**
- Both Country A and Country B have `CONFLICT` verdicts on related topics
- Relatedness determined by ≥ 2 shared keywords (words with length > 3 characters)
- Severity: `medium`

**Strategy 3 — Domain Clash:**
- Multiple countries have `CONFLICT` verdicts within the same policy domain
- Domains: maritime, military, environmental, economic, indigenous, treaty, sovereignty, fisheries
- Severity: based on number of countries involved

### 15.2 Policy Gap Domain Classification

```python
def _classify_gap_domain(text):
    """Returns the domain with highest keyword count."""
    # Domains: maritime/navigation, military/security,
    #          environmental/climate, economic/trade,
    #          indigenous/rights, treaty/legal,
    #          sovereignty/territorial, fisheries/resource
```

### 15.3 Conflict Output Schema

Each detected conflict produces a `CrossCountryConflict` object:

| Field | Description |
|---|---|
| `countries` | Pair of countries in conflict |
| `strategy` | direct_opposition, shared_friction, or domain_clash |
| `severity` | high, medium, or low |
| `description` | Human-readable conflict explanation |
| `objectives` | Conflicting objective references |
| `confidence` | Confidence score of the detection |

---

## 16. Temporal & Freshness Features

### 16.1 Date Extraction

**Source file:** `app/temporal.py`

Five regex patterns extract dates from text:

| Pattern | Example | Precision |
|---|---|---|
| `DD Month YYYY` | "15 March 2024" | Day |
| `Month DD, YYYY` | "March 15, 2024" | Day |
| `Month YYYY` | "March 2024" | Month |
| `YYYY-MM-DD` | "2024-03-15" | Day |
| Bare year `YYYY` | "2024" (range: 1950–2099) | Year |

### 16.2 Relative Time Patterns

| Pattern | Category | Examples |
|---|---|---|
| (last/past) + time unit | `relative_past` | "last year", "past month" |
| (next/upcoming/coming) + time unit | `relative_future` | "next week", "upcoming year" |
| recently/recent | `relative_recent` | "recently announced" |
| currently/ongoing/now | `relative_present` | "currently enforced" |

### 16.3 Staleness Classification

**Source file:** `app/corpus_freshness.py`

| Category | Age | Weight |
|---|---|---|
| `fresh` | < 365 days | 1.0 |
| `aging` | 365–1,095 days (1–3 years) | 0.7 |
| `stale` | 1,095–2,555 days (3–7 years) | 0.3 |
| `very_stale` / `outdated` | > 2,555 days (7+ years) | 0.1 |

### 16.4 Recency Score

```
recency_score = Σ(staleness_weights) / count_of_sources
```

Range: [0.0, 1.0] where 1.0 = all sources are fresh.

### 16.5 Corpus Freshness Aggregation

Freshness metrics are aggregated across three dimensions:
1. **By freshness tier** — Distribution of sources across fresh/aging/stale/outdated
2. **By country** — Per-country freshness assessment
3. **By source tier** — Curated vs. web source freshness comparison

**Recheck interval:** 90 days — Sources older than 90 days since last check are flagged for re-crawl.

### 16.6 Timeline Building

Chronological merge of dates from three sources:
1. Scenario event dates (from parsed scenario)
2. Evidence dates (extracted from retrieved chunks)
3. Source publication dates (from metadata)

---

## 17. Confidence Calibration

**Source file:** `app/confidence_calibration.py` *(removed — experimental module not wired into runtime; confidence labeling now handled by `app/analysis/confidence_labels.py`)*

### 17.1 Binned Calibration Approach

Confidence scores from LLM evaluations are calibrated using a **10-bin calibration curve**:

- **Bins:** 10 equal-width bins across [0.0, 1.0]
- **Positive verdicts:** `SATISFIED` or `CONFLICT` (definitive assessments)
- **Negative verdicts:** `UNCERTAIN` or `INSUFFICIENT_EVIDENCE`

### 17.2 Calibration Metrics

| Metric | Formula | Interpretation |
|---|---|---|
| **ECE** (Expected Calibration Error) | Weighted avg \|confidence − accuracy\| | Overall calibration quality |
| **MCE** (Max Calibration Error) | Max \|confidence − accuracy\| | Worst-case calibration |
| **Brier Score** | Mean (confidence − outcome)² | Probabilistic accuracy |
| **Overconfidence ratio** | Fraction of bins where conf > accuracy | Tendency to over-claim |
| **Underconfidence ratio** | Fraction of bins where conf < accuracy | Tendency to under-claim |

### 17.3 Per-Dimension Statistics

- **Per-verdict stats:** Mean, min, max confidence for each verdict type
- **Per-country stats:** Mean confidence per country (identifies countries with less reliable evidence)

---

## 18. Citation & Grounding Features

**Source files:** `app/evidence.py`, `app/retrievers/reranker.py`, `app/guardrails/validators.py`

### 18.1 Evidence Pack Structure

Each retrieval produces an `EvidencePack` containing:

| Component | Description |
|---|---|
| `chunks` | List of `Chunk` objects (text, source, score, metadata) |
| `sources` | List of `Source` objects (title, URL, authority tier, published year) |
| `coverage_score` | Fraction of query aspects covered by evidence |
| `confidence` | Overall confidence in evidence quality |

### 18.2 Tier Overlap Detection

The system detects when curated and web sources discuss the same topic:

- **Method:** Keyword overlap analysis (3+ character words) between curated and web chunks
- **Purpose:** Identifies potential conflicts for LLM conflict sniffing

### 18.3 Conflict Sniffing (Curated vs. Web)

When tier overlap is detected, the system checks for contradictions:

| Field | Description |
|---|---|
| `conflict_detected` | Boolean flag |
| `curated_claim` | Claim from curated source |
| `web_claim` | Claim from web source |
| `topic` | Subject of disagreement |
| `nature` | `factual_contradiction`, `temporal_update`, or `policy_change` |

### 18.4 Must-Cite Enforcement

For `legal_provision` queries, certain high-authority sources are marked as **must-cite**:

- Priority: Legal anchor chunks → Top curated sources
- Minimum: 2–3 must-cite sources for answer verification
- LLM answers must reference these sources or be flagged

### 18.5 Citation Validation (Guardrails)

**Source file:** `app/guardrails/validators.py`

Post-generation validation ensures:
- All cited sources exist in the evidence pack
- No fabricated URLs appear in responses (URL stripping applied)
- Invalid citations are stripped, and answers with missing citations are downgraded

### 18.6 Verifier Evidence Optimization (Cited-Chunk Prioritization)

**Source file:** `app/llm/openai_verify.py` — `_extract_draft_cited_ids()`, `_pack_text()`

When verifying a draft answer, the system prioritizes evidence chunks that the draft actually cited, ensuring the verifier focuses on the claims that matter most:

**Step 1 — Extract cited source IDs:**

A regex `[CW][A-Za-z0-9_]+` scans the draft's `bluf`, `executive_summary`, `answer`, and `key_findings` fields to identify referenced source IDs (prefixed `C` for curated, `W` for web).

**Step 2 — Reorder evidence for verification:**

```
Draft answer → Extract cited IDs → Partition chunks into cited vs. other
→ Cited chunks first + remaining chunks → Cap at max_chunks (20)
```

| Priority | Chunks | Rationale |
|---|---|---|
| **1st** | Chunks from cited sources | Must be verified — the draft claims depend on these |
| **2nd** | Remaining highest-scored chunks | Fill context window for broader verification |

This ensures the verifier's limited context window is spent on the evidence the draft actually relied on, rather than wasting tokens on high-scored but uncited chunks.

### 18.7 Numerical Claim Validation

**Source file:** `app/llm/claim_audit.py` — `validate_numerical_claims()`

Post-generation validation identifies specific numerical claims in the report that lack evidence support:

**Detection regex:** Matches numbers with optional units (%, million, billion, km, vessels, icebreakers, nautical miles, etc.)

**Skip patterns:** Article/Section/UNCLOS/Chapter references are excluded (e.g., "Article 76" is a legal reference, not a factual claim)

**Validation logic:**

```
For each numerical claim in report:
  1. Skip if preceded by legal reference patterns (Article, Section, UNCLOS, etc.)
  2. Search evidence corpus for the same number
  3. If number not found in evidence → flag as UNVERIFIED_STATISTIC
```

Each unverified claim includes:
- The specific number
- Surrounding context (±50 characters)
- Type: `UNVERIFIED_STATISTIC`

### 18.8 Temporal Hallucination Detection

**Source file:** `app/llm/claim_audit.py` — `detect_temporal_hallucinations()`

Detects when the report uses recency language but the supporting evidence is outdated:

**Recency language patterns:** currently, recent, recently, as of now, at present, today, ongoing, latest, newest, modern

**Detection logic:**

```
1. Extract all years from evidence texts
2. Find the maximum (most recent) evidence year
3. Scan report for recency language
4. If max_evidence_year < current_year − 2 → flag as TEMPORAL_MISMATCH
```

**Severity classification:**

| Gap | Severity | Example |
|---|---|---|
| 3–4 years | `low` | Evidence from 2023, report says "currently" in 2026 |
| 5+ years | `medium` | Evidence from 2021, report says "recently" in 2026 |

Only one temporal mismatch is flagged per report (the first occurrence) to avoid noisy repetition.

### 18.9 Few-Shot Calibration Examples

**Source files:** `app/llm/objective_evaluator.py`, `app/llm/openai_verify.py`

Both the objective evaluator and verifier include inline few-shot examples in their system prompts to calibrate LLM output format and judgment:

**Objective evaluator examples** cover all four verdict types:
- `CONFLICT` (confidence 0.85) — e.g., Russia's NSR permit requirement vs. US freedom of navigation
- `NOT_RELEVANT` (confidence 0.95) — e.g., fisheries objective unrelated to military scenario
- `SATISFIED` (confidence 0.78) — e.g., naval presence objective advanced by icebreaker deployment

**Verifier examples** demonstrate the expected issue format:
- `TEMPORAL_HEDGE` (severity LOW) — report says "current policy" but evidence is from 2022
- `INCOMPLETE_COVERAGE` (severity LOW) — answer omits a relevant country's response

These examples anchor the LLM's confidence calibration and output structure without requiring separate few-shot API calls.

---

## 19. Evidence Gap Detection

**Source file:** `app/evidence_gap.py`

### 19.1 Gap Identification

The system identifies policy objectives with insufficient evidence:

- Objectives where evidence confidence falls below `MIN_CONFIDENCE` (0.4)
- Objectives with zero retrieved chunks
- Objectives classified as `INSUFFICIENT_EVIDENCE` by the evaluator

### 19.2 Gap Prioritization

Gaps are ranked by importance for targeted re-search:

| Factor | Weight |
|---|---|
| Objective importance (high/medium/low) | Primary |
| Country relevance to scenario | Secondary |
| Domain relevance to scenario | Tertiary |

### 19.3 Targeted Re-Search

When gaps are identified, the system triggers **objective-aware web search**:

**Source file:** `app/retrievers/objective_web_search.py`

- Generates targeted queries per unfulfilled objective
- Searches Exa.ai with objective-specific keywords
- Merges new evidence with existing evidence pack
- Re-evaluates the objective with augmented evidence

---

## 20. Configuration & Hyperparameters Summary

### 20.1 Retrieval Parameters

| Parameter | Value | Source |
|---|---|---|
| `CURATED_MAX_CHUNKS` | 12 | Chat evidence cap |
| `SCENARIO_MAX_CHUNKS` | 20 | Scenario evidence cap |
| `MAX_OBJ_PER_COUNTRY` | 15 | Objectives per country |
| `MIN_CONFIDENCE` | 0.4 | Confidence threshold |
| `MAX_WEB_QUERIES` | 3 | Web search budget |
| `EXA_MAX_RESULTS` | 12 | Results per Exa query |
| `TAVILY_MAX_RESULTS` | 8 | Results per Tavily query |
| `RRF_K` | 60 | RRF fusion constant |
| `LANE_WEIGHT_VEC` | 1.2 (global default) | Vector lane boost — overridden per query type profile |
| `LANE_WEIGHT_BM25` | 1.0 (global default) | BM25 lane weight — overridden per query type profile |
| `SUB_Q_WEIGHT` | 0.35 (global default) | Sub-query dampening — overridden per query type profile |
| `DEDUP_SIMILARITY` | 0.70 | Near-duplicate threshold |
| `RERANK_PRUNE_THRESHOLD` | 0.25 | Minimum reranker score |
| `SEMANTIC_DEDUP_THRESHOLD` | 0.92 | Post-rerank dedup (6-char n-grams) |
| `CLAIM_AUDIT_MAX` | 20 | Max claims extracted for audit |
| `TEMPORAL_GAP_THRESHOLD` | 2 years | Recency language vs. evidence age |
| `SIBLING_WINDOW` | ±2 | Chunk expansion window |
| `COUNTRY_PENALTY` | 0.35 | Off-country score penalty |
| `BM25_TOP_IDF` | 12 | Max tokens kept after IDF selection |
| `BM25_MUST_TERMS` | 2 | Tokens in required AND group |
| `SYNONYM_ANCHOR_THRESHOLD` | 0.6 | Anchor hit rate to skip expansion |

### 20.2 Timeouts

| Parameter | Value |
|---|---|
| `CURATED_TIMEOUT_S` | 2.0 seconds |
| `WEB_TIMEOUT_S` | 6.0 seconds |
| `ANSWER_TIMEOUT_S` | 30.0 seconds |
| `VERIFY_TIMEOUT_S` | 10.0 seconds |
| `SCENARIO_TIMEOUT_S` | 300.0 seconds |

### 20.3 LLM Models

| Role | Model | Purpose |
|---|---|---|
| Answer generation | `gpt-5-mini` | Primary Q&A |
| Verification | `gpt-5-nano` | Self-check |
| Escalation | `gpt-5.1-chat-latest` | Fallback for failed verification |
| Scenario parsing | `gpt-5-nano` | Extract entities/actions |
| Objective evaluation | `gpt-5-mini` | Assess policy objectives |
| Report composition | `gpt-5-mini` | Generate JAG briefs |
| Reranking | `gpt-5-nano` | Score chunk relevance |
| Query understanding | `gpt-5-nano` | Classify and decompose queries |

> **Note:** Model names are configurable via environment variables (`ANSWER_MODEL`, `VERIFY_MODEL`, `RERANK_MODEL`, etc.) in `app/config.py`. The table above reflects current dev-branch defaults. Production deployments may use different model versions.

### 20.4 Feature Flags

| Flag | Default | Purpose |
|---|---|---|
| `RERANK_ENABLED` | true | Enable AI-powered reranking |
| `CLAIM_AUDIT_ENABLED` | true | Enable claim verification |
| `QUERY_ROUTING_ENABLED` | true | Enable query-type-aware retrieval |
| `AUTHORITY_FIRST_ENABLED` | true | Prefer high-authority sources |
| `IDF_BM25_ENABLED` | true | IDF-weighted BM25 token selection |
| `AUTO_THESAURUS_ENABLED` | true | Load corpus-mined acronym/alias thesaurus |
| `SELECTIVE_SYNONYM_EXPANSION_ENABLED` | true | Gate synonyms behind anchor probe |
| `RSS_INGEST_ENABLED` | true | Enable RSS feed auto-ingestion |
| `FRESHNESS_SCORING_ENABLED` | true | Recency-weighted scoring |
| `LEGAL_ANCHOR_GATE_ENABLED` | true | Legal provision anchor verification |
| `EVIDENCE_DEINSTRUCTION_ENABLED` | true | Strip injection patterns from evidence |

---

## 21. Scoring Formulas Reference Table

### 21.1 Final Hybrid Score Formula (Precise, updated March 2026)

The exact computation order in `curated_retrieve()`, reflecting the actual code:

```
# Step 1: Bounded Weighted RRF score (capped contributions per chunk)
base = Σ rrf_contribution(rank, channel, query_idx)
  where rrf_contribution = lane_weight × query_weight / (K + rank + 1)
        lane_weight: BM25=1.0, vec=1.2
        query_weight: primary=1.0, sub=0.35
        K = 60
  subject to: n_lists(chunk_id) ≤ max_lists_by_type  (factual=2, legal=3, analytical=3, comparison=4)

# Step 2: Instrument boost (MULTIPLICATIVE, applied first)
if instrument_match:
    base *= instrument_boost   # 1.3–1.5× depending on query type

# Step 3: Authority multiplier (MULTIPLICATIVE, conditional on floor)
authority_floor = median(top_5_rrf) × 0.45
if base > authority_floor:
    compound = authority_mult × doc_type_mult × perspective_mult
    base *= min(compound, 1.21)   # cap prevents authority stacking
    # authority_mult: tier1=1.08, tier2=1.04, tier3=1.00
    # doc_type_mult: preferred=1.06, other=1.00
    # perspective_mult: nation-authored=1.05, other=1.00

# Step 4: Freshness penalty (MULTIPLICATIVE, recency-intent queries only)
if recency_query:
    base *= freshness_weight   # current=1.0, aging=0.85, stale=0.55, outdated=0.30
    # foundational law (treaties) floored at 0.70

# Step 5: Country penalty (during fallback pass only)
if off_country_in_fallback:
    base *= 0.35

final_score = base
```

### 21.2 All Formulas

| Component | Formula | Key Constants | Source File |
|---|---|---|---|
| **Bounded RRF** | `lane_wt × q_wt / (K + rank + 1)` capped at `max_lists` | K=60, vec=1.2, sub=0.35 | `curated_sqlite.py` |
| **Hybrid Score** | `rrf × instrument_boost × min(authority_compound, 1.21)` | boost: 1.3–1.5, tier1: 1.08, cap: 1.21 | `curated_sqlite.py` |
| **Keyword Risk Score** | `min(1.0, weight_sum / (weight_sum + 4.0))` | keyword weights: 0.6–2.0 | `risk_scoring.py` |
| **Conflict Dampener** | `0.3 + 0.7 × conflict_ratio` | floor: 0.3 | `risk_scoring.py` |
| **Overall Risk** | `Σ(dim_weight × dim_score) + structural_boosts` | struct: 0.04–0.05 per event | `risk_scoring.py` |
| **Jaccard Similarity (Pre-LLM)** | `\|A ∩ B\| / \|A ∪ B\|` | n-gram size: 4, threshold: 0.70 | `reranker.py` |
| **Semantic Dedup (Post-Rerank)** | `\|A₆ ∩ B₆\| / \|A₆ ∪ B₆\|` | n-gram size: 6, threshold: 0.92 | `reranker.py` |
| **Recency Score** | `Σ(staleness_weights) / count` | weights: 1.0, 0.7, 0.3, 0.1 | `temporal.py` |
| **Authority Tier** | Lookup-based | tier1: 1.0, tier2: 0.7, web: 0.4, curated: 0.9 | `source_quality.py` |
| **ECE** | `Σ(bin_weight × \|conf − accuracy\|)` | 10 bins | *(removed — was `confidence_calibration.py`)* |
| **Brier Score** | `mean((confidence − outcome)²)` | — | *(removed — was `confidence_calibration.py`)* |
| **BM25 IDF** | `log((N − df + 0.5) / (df + 0.5) + 1)` | N = total FTS docs | `query_expansion.py` |

---

## 22. Validation & Evaluation Metrics

**Source files:** `scripts/evaluate_performance.py`, `scripts/evaluate_scenarios.py`, `scripts/eval_retrieval_quality.py`

### 22.1 Evaluation Infrastructure

The system includes three evaluation harnesses at different levels of the pipeline:

| Harness | Level | LLM Required | Labeled Data |
|---|---|---|---|
| `evaluate_performance.py` | End-to-end chat RAG | Yes (live server) | 20 curated queries with expected keywords |
| `evaluate_scenarios.py` | End-to-end scenario pipeline | Yes (live server) | 14 labeled scenarios (`eval/scenario_eval.jsonl`) |
| `eval_retrieval_quality.py` | Retrieval mechanics only | No | 8 canned queries with expected anchors |
| `eval_labeled_retrieval.py` | Retrieval ranking quality | No | 35 golden queries with expected sources/evidence (`eval/golden_queries.jsonl`) |
| `eval_ndcg.py` | Retrieval ranking (nDCG) | Optional | 35 golden queries with graded relevance (`eval/golden_labels.jsonl`) |

### 22.2 Chat RAG Metrics (`evaluate_performance.py`)

The primary evaluation runs 20 pre-written queries across 10 dimensions (Factual Recall, Comparison, Temporal, Legal, Emerging, Indigenous, Security, Environmental, Governance, Complex) against the live `/chat` endpoint.

**Metrics computed per query:**

| Metric | Description |
|---|---|
| **Keyword coverage** | Fraction of expected keywords found in the answer (synonym-group aware: any synonym match counts) |
| **Response time** | Latency in seconds (mean, median, P90, std dev) |
| **Citations per query** | Mean number of cited sources |
| **Chunks retrieved** | Mean evidence chunks returned |
| **Unique domains** | Mean distinct source domains in evidence |
| **Rerank top score** | Mean highest reranker score |
| **Verifier pass rate** | Fraction of queries passing verification |
| **Cost per query** | USD cost (LLM tokens) |

**Aggregate grading:**

| Grade | Criteria |
|---|---|
| **A** | Keyword coverage ≥ 85%, success rate ≥ 95%, mean latency ≤ 60s |
| **B** | Keyword coverage ≥ 70%, success rate ≥ 90%, mean latency ≤ 90s |
| **C** | Keyword coverage ≥ 55%, success rate ≥ 80% |
| **D** | Below C thresholds |

Results are saved to `data/eval_results.json` for longitudinal tracking.

### 22.3 Scenario Pipeline Metrics (`evaluate_scenarios.py`)

Runs 14 labeled scenarios from `eval/scenario_eval.jsonl` against the `/scenario/analyze` endpoint.

**Labeled test set:** Each scenario includes:
- `expected_objective_substrings` — keywords that should appear in assessments
- `expected_conflict_agencies` — agencies that should receive `CONFLICT` verdicts
- `expected_satisfied_agencies` — agencies that should receive `SATISFIED` verdicts
- `expected_status` — expected response status (`ok` or `needs_clarification`)

**Metrics computed:**

| Metric | Description |
|---|---|
| **Objective recall** | Fraction of expected objective substrings found in assessment text |
| **Conflict recall** | Fraction of expected `CONFLICT` agencies correctly predicted |
| **Satisfied recall** | Fraction of expected `SATISFIED` agencies correctly predicted |
| **Citation validity rate** | Fraction of cited source IDs that exist in the evidence pack |
| **Unsupported verdict rate** | Fraction of definitive verdicts (SATISFIED/CONFLICT) lacking evidence quotes or citations |
| **URL violations** | Count of raw URLs leaking into response fields |
| **Status match rate** | Fraction of responses matching expected status |

Results are saved to timestamped directories under `eval_runs/`.

### 22.4 Retrieval Quality Smoke Test (`eval_retrieval_quality.py`)

An offline (no LLM) test of retrieval pipeline mechanics across 8 canned queries:

- Legal anchor extraction: verifies expected anchor terms (UNCLOS, EEZ, etc.) are identified
- FTS tier selection: validates `must_only` / `must_should` / `broad_fallback` routing
- Objective expansion cap: confirms ≤ 15 expansion terms
- Dual-query structure: vector query must be longer than BM25 query

Pass/fail per test case; no floating-point metrics.

### 22.5 Golden Retrieval Regression Suite (`eval_labeled_retrieval.py`)

30 labeled golden queries (in `eval/golden_queries.jsonl`) spanning all query types with expected source and evidence keywords. Supports two modes:

- **Offline (default):** BM25-only retrieval with rule-based query rewriting. No OpenAI calls, no API key required. Safe for CI and reproducible baselines.
- **Online (`--online`):** Full pipeline including LLM query understanding (HyDE + sub-queries) and vector search. Requires `OPENAI_API_KEY`.

Each run records a `run_mode` descriptor in the output JSON, making baseline comparisons unambiguous:

```json
"run_mode": {"offline": true, "bm25": true, "vector": false, "query_understanding": false, "rerank": false}
```

**Metrics computed:**

| Metric | Description |
|---|---|
| **Source hit rate** | Fraction of expected source keywords found in retrieved source titles or canonical URLs |
| **Evidence hit rate** | Fraction of expected evidence keywords found in chunk text |
| **MRR (source)** | Mean Reciprocal Rank — `1/rank` of the first retrieved source matching an expected keyword. Higher = expected sources appear earlier in results. |
| **Authority@K** | Fraction of unique sources in top-K results that are tier-1 or tier-2 (authoritative). Measures whether the system surfaces official/primary sources. |
| **Unique sources** | Source diversity in top-K results |
| **Gate pass rate** | Fraction of queries passing the evidence pre-gate |
| **Retrieval time** | Per-query latency (ms) |

All metrics are reported both as aggregate averages and **split by query type** (legal_provision, comparison, factual, analytical, etc.) so improvements for one type don't mask regressions in another.

**Regression diff:** Running with `--baseline path/to/baseline.json` (or auto-detecting `eval_runs/baseline.json`) generates a diff report comparing current vs. baseline performance:

- **Aggregate deltas** for all metrics with directional arrows (↑/↓/=)
- **Per-query degradation/improvement** list (>1pp change in hit rates)
- **Verdict:** "NO REGRESSIONS — safe to merge" or "⚠ REGRESSIONS DETECTED" with details
- Use `--save-baseline` on a known-good run to establish the comparison point

Results are saved to `eval_runs/golden_{timestamp}.json`; diff reports to `eval_runs/diff_{timestamp}.txt`.

### 22.6 Confidence Calibration Metrics (Live)

**Source file:** `app/confidence_calibration.py` *(removed — experimental module; confidence labeling now handled by `app/analysis/confidence_labels.py`)*

Computed at runtime on live inference data (not a separate evaluation set):

| Metric | Interpretation |
|---|---|
| **ECE** (Expected Calibration Error) | Weighted average of `|confidence − accuracy|` across 10 bins. Lower is better. |
| **MCE** (Max Calibration Error) | Worst single bin's `|confidence − accuracy|`. Identifies worst-case miscalibration. |
| **Brier Score** | Mean squared error between confidence and binary outcome (SATISFIED/CONFLICT = 1, else 0). |
| **Overconfidence ratio** | Fraction of bins where model confidence exceeds actual accuracy. |
| **Underconfidence ratio** | Fraction of bins where model confidence is below actual accuracy. |

### 22.6 nDCG-lite Evaluation Harness (added March 2026)

**Source file:** `scripts/eval_ndcg.py`
**Golden labels:** `eval/golden_labels.jsonl` (30 queries with graded relevance)

A dedicated retrieval ranking evaluation harness that computes standard IR metrics without requiring a live server:

**Grading function:** Each retrieved chunk receives a relevance grade based on keyword overlap with expected evidence and source keywords:

| Grade | Criteria |
|---|---|
| **2** (highly relevant) | ≥60% evidence keyword match AND source keyword match |
| **1** (partially relevant) | ≥30% evidence match OR source match |
| **0** (not relevant) | Neither threshold met |

**Metrics computed per query:**

| Metric | Description |
|---|---|
| **nDCG@5** | Normalized Discounted Cumulative Gain — standard IR ranking quality |
| **AW-nDCG@5** | Authority-Weighted nDCG — DCG gains multiplied by authority tier factor (tier1=1.0, tier2=0.9, tier3=0.75). Detects regressions where relevance stays high but authoritative sources are replaced by lower-tier sources. |
| **Precision@5** | Fraction of top-5 results with relevance ≥ 1 |
| **Authority@5** | Fraction of top-5 unique sources that are tier-1 or tier-2 |
| **Primary Authority rate** | For legal_provision queries: fraction where a tier-1/2 source matching `primary_authority_keywords` appears in top-5. Returns `None` for non-applicable query types (excluded from aggregation). |
| **Truncation pressure** | Fraction of queries where the post-rerank diversity cap dropped a chunk scoring ≥ 0.85 |
| **Best dropped score** | Highest rerank score among chunks dropped by truncation (signals quality loss from diversity enforcement) |

**Parameter sweep support:**

```bash
# Lane weight sweep
python scripts/eval_ndcg.py --online --sweep lane_weight

# Sub-query weight sweep
python scripts/eval_ndcg.py --online --sweep sub_weight

# Full sweep (both)
python scripts/eval_ndcg.py --online --sweep all
```

Sweeps use `importlib.reload()` with env var overrides (`LANE_WEIGHT_VEC_OVERRIDE`, `SUB_Q_WEIGHT_OVERRIDE`) to test parameter values without code changes.

**Tuning guardrails** (automatic veto):

| Guardrail | Threshold | Rationale |
|---|---|---|
| Legal_provision authority drop | > 10pp vs baseline | Protects JAG defensibility |
| Primary Authority rate drop | > 15pp vs baseline | Prevents authority erosion |
| Truncation pressure spike | > 0.15 | Prevents aggressive diversity caps from discarding quality |

**Current tuned defaults** (as of March 5, 2026):

| Parameter | Value | Evidence |
|---|---|---|
| `LANE_WEIGHT_VEC` | 1.2 (global) | Best nDCG@5 in lane weight sweep; overridden per query type |
| `SUB_Q_WEIGHT` | 0.35 (global) | Best nDCG@5 in sub-query weight sweep; overridden per query type |
| Per-type lane weights | See §6.2 | legal_provision favors BM25 (1.4/0.9), comparison favors vec (0.8/1.5) |

**Baseline metrics** (35 golden queries, hybrid mode, deterministic HyDE, March 5 2026):

| Metric | Value |
|---|---|
| nDCG@5 | **0.832** |
| Precision@5 | **0.954** |
| Authority@5 | **47.0%** |
| Primary Authority rate | 88% (applicable legal queries) |
| Gate pass rate | 100% |

### 22.7 Remaining Metric Coverage Gaps

| Missing Metric | Reason | Mitigation |
|---|---|---|
| F1 / exact-match accuracy | Open-ended generation precludes exact matching | Substring-based recall + verifier pass rate used instead |
| Held-out train/dev/test split | Only 14 scenario labels + 35 golden queries exist | Test queries hand-crafted to cover all query types |
| Human relevance judgments | Grading is keyword-based, not human-judged | Conservative thresholds (60%/30%) and source matching reduce false positives |

---

## 23. Operational Guardrails & Security

**Source files:** `app/guardrails/validators.py`, `app/text_utils.py`, `app/main.py`, `app/audit.py`

### 23.1 Input Defense

| Defense | Implementation | Location |
|---|---|---|
| **Prompt injection sanitization** | Strips delimiter patterns (`---`, ` ``` `, `<system>`, `<instruction>`, etc.) and replaces override phrases ("ignore previous instructions", "you are now", "system prompt:") with `[REDACTED]` | `text_utils.py` — `sanitize_prompt_field()` |
| **Input truncation** | User input capped at 2,000 characters before LLM interpolation | `text_utils.py` — `sanitize_prompt_field()` |
| **Whitespace collapse** | Triple+ whitespace (used to hide injections in visual gaps) collapsed to double space | `text_utils.py` — `sanitize_prompt_field()` |
| **Text sanitization** | 11-step pipeline: Unicode NFKC normalization, ligature replacement, control character removal, BOM/replacement char removal, invisible Unicode stripping (zero-width, bidi overrides), HTML entity resolution, PDF artifact removal, markdown noise removal, repeated character collapse, whitespace normalization, trim | `text_utils.py` — `sanitize_text()` |
| **Evidence de-instruction** | Strips instruction-like phrases from retrieved evidence before LLM interpolation — prevents indirect prompt injection via malicious content in crawled web sources. Patterns: override phrases, role impersonation (`assistant:`, `user:`), directive language (`instead, say...`), XML-like tags (`<system>`, `<tool>`) | `text_utils.py` — `sanitize_evidence_text()` |
| **Legal anchor gate** | For `legal_provision` queries, verifies evidence contains ≥ 1 chunk with legal modal language (shall, must, article, pursuant to, etc.). Logs corrective hint if insufficient. | `guardrails/legal_anchor_gate.py` — `check_legal_anchors()` |

### 23.2 Output Defense

| Defense | Implementation | Location |
|---|---|---|
| **URL stripping** | All URLs removed from LLM output and replaced with `[source removed]` — prevents fabricated or leaked source URLs | `guardrails/validators.py` — `strip_urls()` |
| **Citation validation** | All cited source IDs must exist in the EvidencePack. Status `ok` requires ≥ 1 citation. Unknown IDs raise `ValueError`. | `guardrails/validators.py` — `validate_citations()` |
| **No-evidence gate** | If EvidencePack has zero sources or zero chunks, answer generation is blocked entirely (prevents hallucination) | `guardrails/validators.py` — `validate_pack_nonempty()` |
| **Numerical claim validation** | Post-generation check for unverified statistics (§18.7) | `claim_audit.py` — `validate_numerical_claims()` |
| **Temporal mismatch detection** | Flags recency language not supported by evidence dates (§18.8) | `claim_audit.py` — `detect_temporal_hallucinations()` |

### 23.3 Access Control & Rate Limiting

| Control | Implementation | Location |
|---|---|---|
| **API key authentication** | `x-api-key` header required; compared via `hmac.compare_digest` (timing-safe). Key never accepted in URL query params. | `main.py` |
| **Production enforcement** | Missing `API_KEY` in `production`/`staging` environments raises `RuntimeError` at startup | `config.py` |
| **Rate limiting** | Per-IP sliding window: 30 requests/minute (configurable via `RATE_LIMIT_PER_MINUTE` env var). Stale IP pruning after 5 minutes idle. | `main.py` |
| **Ingestion allowlist** | Only domains listed in `data/allowlist.yaml` are accepted for web ingestion | `ingest_curated.py` |

### 23.4 Audit Trail

**Source file:** `app/audit.py`, schema in `scripts/init_db.py`

Every completed request is logged to the `audit_log` table:

| Field | Description |
|---|---|
| `endpoint` | API endpoint called |
| `request_text` | Sanitized + truncated to 2,000 chars |
| `response_status` | ok, error, needs_clarification, etc. |
| `total_ms` | End-to-end latency |
| `llm_calls` | Number of LLM API calls |
| `cost_usd` | Total token cost |
| `evidence_chunks` | Chunks retrieved |
| `violations` | Guardrail violations detected |
| `verifier_ok` | Whether verification passed |
| `escalated` | Whether answer was escalated to a stronger model |
| `metrics_json` | Compact JSON with retrieval diagnostics (see below) |

**Operational observability (`metrics_json`):** Each request stores a compact JSON blob capturing key retrieval signals for offline impact analysis:

```json
{
  "bm25": {"idf_enabled": true, "tokens_in": 8, "tokens_used": 5,
           "must_terms": ["russia"], "should_terms": ["icebreaker"],
           "fallback_used": false},
  "synonyms": {"applied": true, "reason": "poorly_anchored",
               "anchor_hit_rate": 0.3, "added_count": 4},
  "gate": {"pre_gate_fired": false, "agreement": 0.35,
           "unique_sources_top5": 5, "top_rrf": 0.78},
  "retrieval": {"mode": "hybrid", "query_type": "legal_analysis",
                "bm25_hits": 50, "vec_hits": 45, "final_chunks": 12}
}
```

Built by `build_metrics_json()` in `app/audit.py`, wired into both `app/main.py` (chat endpoint) and `app/scenario_pipeline.py` (scenario analysis).

**Privacy:** No IP addresses, usernames, or personal identifiers are stored. Request text is sanitized before logging. The system processes policy/legal documents, not personal data.

### 23.5 Async Concurrency Safety (SQLite + FastAPI)

**Source files:** `app/db_pool.py`, `app/main.py`, `tests/test_integration.py`

**Problem.** FastAPI's `async def` handlers execute on a single event-loop thread. The SQLite connection pool uses `threading.local()` to give each thread its own connection. If an async handler calls a sync DB function directly (without `asyncio.to_thread()`), every concurrent request shares the same thread-local connection — risking partial reads, lost writes, and `database is locked` errors under multi-user load.

**Before (unsafe):**
```python
@app.get("/history")
async def list_history(limit: int = 50):
    entries = list_analyses(limit=limit)  # sync DB call on event-loop thread
    return {"entries": entries}
```

**After (safe):**
```python
@app.get("/history")
async def list_history(limit: int = 50):
    entries = await asyncio.to_thread(list_analyses, limit=limit)  # dispatched to thread pool
    return {"entries": entries}
```

**Architecture:**

```
                    ┌─ async handler A ──┐
  Event-loop thread │  async handler B   │──► asyncio.to_thread(sync_db_fn)
                    └─ async handler C ──┘          │
                                                    ▼
                                          ┌─── Thread Pool ───┐
                                          │ Thread 1 → conn_1 │
                                          │ Thread 2 → conn_2 │
                                          │ Thread 3 → conn_3 │
                                          └───────────────────┘
```

For endpoints with inline DB code (feedback, admin/corpus, admin/treaties, admin/data-status, corpus/languages), the database operations were extracted into explicit synchronous helper functions (e.g., `_save_feedback_sync()`, `_get_corpus_sync()`) and then dispatched through `asyncio.to_thread()`. This pattern is mechanical, auditable in code review, and consistent with the approach already used by the system's heavy endpoints (chat, scenario analysis).

**Endpoints covered:** feedback (2), history (4), annotations (4), webhooks (4), admin/corpus, admin/treaties, admin/data-status, corpus/freshness, corpus/languages, and the chat endpoint's `log_run()` audit call — 20 call sites total.

**Regression guardrails:**

| Guardrail | Mechanism | Location |
|---|---|---|
| **Runtime detection (dev)** | `_check_async_context_safety()` in `get_connection()` detects calls from a thread with a running event loop and emits a one-time warning with stack trace | `app/db_pool.py` |
| **Concurrency regression tests** | `TestAsyncDBConcurrency`: 25 parallel reads, 15 parallel writes, mixed read/write interleave, count-consistency assertions | `tests/test_integration.py` |
| **Docstring convention** | Module-level docstring in `db_pool.py` explicitly documents the `asyncio.to_thread()` requirement | `app/db_pool.py` |

> **Lesson learned:** The heavy endpoints (chat, scenario) were correctly isolated from the start because they ran long-running pipelines via `asyncio.to_thread()`. The CRUD endpoints were missed precisely because they were "too simple to fail" — a single-line `list_analyses()` call doesn't look dangerous. The runtime guardrail ensures this class of error is caught immediately during development, regardless of endpoint complexity.

### 23.6 What Is Not Covered

- **PII detection/redaction** — Not implemented (system is designed for policy documents, not personal data)
- **Full response payload logging** — Only request text and aggregate metrics are stored
- **Encryption at rest** — SQLite database is unencrypted; relies on filesystem-level access control

---

## 24. Known Limitations & Edge Cases

### 24.1 URL Canonicalization

**Source file:** `app/text_utils.py` — `canonicalize_url()`, `canonical_source_id()`

All ingestion paths (curated, RSS, local) use a **single shared canonicalizer** in `app/text_utils.py`. Source IDs are SHA-256 hashes of the canonical URL (`C` prefix).

**Canonicalization steps:**
1. Lowercase scheme + host
2. Strip trailing slash (except root `/`)
3. Remove fragments (`#...`)
4. Remove UTM and tracking query params (`utm_*`, `fbclid`, `gclid`, etc.)
5. Sort remaining query params for stability
6. Remove default ports (`:80` for HTTP, `:443` for HTTPS)
7. Remove `index.html` / `index.htm` suffixes

This ensures URL variants (trailing slash, UTM params, param order, host casing, fragments) produce the same source ID, preventing duplicate records across ingestion runs.

### 24.2 Chunk Boundary Failure Modes

**Tables:** HTML/markdown table separator rows (`| --- |`) are stripped by `sanitize_text()`. Table body rows pass through as plain text with no structural awareness. A large table will be chunked at sentence boundaries mid-row, potentially breaking relationships between headers and data cells.

**Footnotes:** No special handling. Footnote references (e.g., `[1]`, `¹`) and footnote text are treated as regular body text. In PDFs, footnotes at the bottom of a page are included in the page's text blob and chunked alongside the main body.

**Legal numbering:** Well-handled by `app/section_segmenter.py`. The segmenter recognizes `ARTICLE X`, `CHAPTER Y`, numbered sections (`1.`, `2.3`), and all-caps headings, building a hierarchical `section_path` (e.g., `Treaty > Article 5`). The `section_path` and `heading` are indexed in FTS5 separately from body text. **Limitation:** The segmenter requires headings to be on their own line (≤ 15 words). Inline article references within body text (e.g., "as provided in Article 76") are not detected as structural boundaries.

### 24.3 Non-English Content Strategy

**Language detection:** `app/text_utils.py` — `detect_language()`

Uses **Unicode script analysis** instead of a naive non-ASCII ratio. The detector checks for Cyrillic (U+0400–U+04FF), CJK (U+4E00–U+9FFF), and Arabic (U+0600–U+06FF) character ranges, classifying text by dominant script:

- **>5% Cyrillic** → `ru` (Russian)
- **>5% CJK** → `zh` (Chinese)
- **>5% Arabic** → `ar`
- **Otherwise** → `en` (Latin-script, BM25-safe)

This correctly handles **Nordic text** (Norwegian ø/å, Swedish ä/ö, Finnish ä/ö) as Latin-script, ensuring full BM25 body indexing. The previous 30% non-ASCII heuristic incorrectly excluded Nordic government documents from FTS5.

| Channel | Latin-Script Content | Non-Latin Content |
|---|---|---|
| **BM25 (FTS5)** | Full text indexed (`heading \| section_path \| body`) | Metadata-only indexed (`heading \| section_path`, body excluded) |
| **Vector (FAISS)** | Full embedding via `text-embedding-3-small` | Full embedding (model has multilingual capability) |
| **LLM context** | Full text passed to LLM | Full text preserved and passed to LLM |

### 24.4 OCR-Only PDFs

Documents that are "Print to PDF" (image-only, no extractable text layer) produce zero-length text and are skipped during ingestion. No OCR pipeline (tesseract/pytesseract) is integrated. These documents must be manually processed before ingestion.

### 24.5 Planned Improvements

| Improvement | Rationale | Complexity |
|---|---|---|
| URL canonicalization (UTM stripping, trailing slash normalization) | Prevents duplicate source records from URL variants | Low |
| OCR ingestion pipeline (tesseract/pytesseract optional dependency) | Enables image-only PDFs to be ingested | Medium |
| Table-aware chunking (HTML table linearization with header retention) | Prevents mid-row chunk boundaries from breaking table semantics | Medium |
| Language detection via `fasttext` or `langdetect` for Nordic documents | Fixes the 30% non-ASCII false-positive for Norwegian/Swedish/Finnish content | Low |
| ~~Passage-level relevance judgments for nDCG@k evaluation~~ | **Done** — `eval/golden_labels.jsonl` + `scripts/eval_ndcg.py` with graded relevance | ~~Medium~~ ✓ |
| Sitemap ingestion for sites without RSS feeds | Expands auto-ingestion beyond RSS-enabled sources | Low |
| Country-of-authorship vs country-mentioned disambiguation | Separates "who published it" from "who it's about" for better source selection | Medium |

---

## 25. Implementation Delta (Initial Design → Shipped System)

This section documents the material changes between the initial feature engineering design and the verified system as of March 5, 2026. All changes are implemented on the `dev` branch, tested (861 tests passing), and measured against the 35-query golden evaluation set.

### 25.1 Retrieval Fusion: Unbounded → Bounded Weighted RRF

| Aspect | Initial Design | Shipped System |
|---|---|---|
| RRF accumulation | Unbounded — chunks accumulate score across all lists | **Bounded** — per-chunk contribution cap (2–4 lists by query type) |
| Lane weights | vec=1.5, BM25=1.0 (fixed) | **Query-adaptive** per routing profile: legal→BM25=1.4/vec=0.9, comparison→BM25=0.8/vec=1.5, factual→BM25=1.2/vec=1.0, analytical→BM25=1.0/vec=1.2 (global defaults) |
| Query weights | All variants equal | Primary=1.0, sub=**0.35** (tuned via nDCG sweep) |
| Diagnostics | None | Per-chunk contribution traces, contribution cap counts |

### 25.2 Authority Scoring: Additive Credits → Conditional Multipliers

| Aspect | Initial Design | Shipped System |
|---|---|---|
| Mechanism | Additive credits (tier1: +0.066, tier2: +0.033) | **Multiplicative** (tier1: ×1.08, tier2: ×1.04) |
| Floor enforcement | None — any chunk could be boosted | **Authority floor** — median(top5) × 0.45; no boost below floor |
| Compound cap | None | **Max 1.21** (tier × doc_type × perspective) |
| Invariant | — | "No rescue" — low-quality chunks cannot accumulate into top results |

### 25.3 Source Diversity: Pre-Rerank Only → Two-Stage + Treaty Exception

| Aspect | Initial Design | Shipped System |
|---|---|---|
| Cap location | Pre-rerank only (3–4 per source) | **Pre-rerank** (8–10, loose) + **post-rerank** (3–4, tight) |
| Treaty handling | Same cap as all sources | **Treaty exception**: up to 5 chunks from treaty/statute tier≤2 with rerank ≥0.85 |
| Truncation visibility | None | `best_dropped_score` + `truncation_pressure` in diagnostics |

### 25.4 Agreement Signal: Chunk-Only → Blended Chunk + Source

| Aspect | Initial Design | Shipped System |
|---|---|---|
| Formula | `Jaccard(BM25_chunks, Vec_chunks)` | **0.5 × chunk_Jaccard + 0.5 × source_Jaccard** |
| BM25-only mode | Agreement = 0 (always fires as weak) | **`agreement_weak = False`** when vec_set empty |
| Diagnostics | Single Jaccard value | Availability flags + set sizes per lane |

### 25.5 HyDE Reliability: Fail-Silent → Always Deterministic

| Aspect | Initial Design | Shipped System |
|---|---|---|
| Empty HyDE | Set `hyde_doc = None`, embed raw query | **Always deterministic** — LLM HyDE disabled after A/B testing showed -6pp nDCG regression |
| Entity drift | Not checked | **Drift detection** — rejects HyDE introducing entities not in query |
| LLM role | Generate HyDE + sub-queries + query type | **Query-type classification only** (`reasoning='minimal'`); HyDE and sub-queries always rule-based |
| Diagnostics | `hyde_used: bool` | `hyde_status`, `hyde_len`, `hyde_llm_len`, `hyde_fallback_reason` |

### 25.6 Evaluation: Keyword Coverage → nDCG-lite + Authority-Weighted nDCG

| Aspect | Initial Design | Shipped System |
|---|---|---|
| Primary metric | Keyword hit rate, MRR | **nDCG@5** with graded relevance (0/1/2) |
| Defensibility metric | None | **AW-nDCG@5** (authority tier-weighted DCG) |
| Legal defensibility | None | **PA rate** (primary authority presence for legal queries) |
| Tuning support | Manual parameter selection | **Automated sweeps** with guardrails (authority drop, PA drop, truncation spike) |
| Regression protection | Visual diff | **Automated regression diff** with per-type breakdown and veto logic |

### 25.7 Confirmed System Metrics (March 5, 2026 — 35 golden queries)

| Metric | Value |
|---|---|
| nDCG@5 | **0.832** |
| Precision@5 | **0.954** |
| Authority@5 | **47.0%** |
| PA rate | **88%** (legal queries) |
| Gate pass rate | **100%** |
| Golden queries | **35** (8 legal, 7 factual, 10 comparison, 10 analytical) |
| Test count | **861 passing** |

### 25.8 New Features (March 5, 2026)

| Feature | Description |
|---|---|
| Query-adaptive RRF weights | Per-query-type lane weights in `_QUERY_ROUTING_PROFILES` |
| PDF report export | Browser print-to-PDF with `@media print` CSS (light theme, no nav) |
| Demo mode hardening | Frontend example scenarios aligned with cached demo responses; graceful 400 error on cache miss without API key |
| Golden query expansion | 30 → 35 queries covering Hans Island, Barents fisheries, Bering Strait, Transpolar route, UNCLOS Part XII |

---

## 26. Appendix A: Reproducibility Checklist

### 26.1 Environment Setup

```bash
# Clone and install
git clone <repository-url> && cd Capstone
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# Required environment variables
export OPENAI_API_KEY="sk-..."        # Required for LLM features
export API_KEY="your-secret-key"      # Required for production auth
# Optional: EXA_API_KEY, TAVILY_API_KEY (for web search)
```

### 26.2 Database Initialization

```bash
# Initialize empty database schema
python scripts/init_db.py

# Ingest curated web sources (requires OPENAI_API_KEY for embeddings)
python scripts/ingest_curated.py --db data/curated.db

# Ingest local PDF/DOCX files from data/docx/
python scripts/ingest_local_files.py

# Build policy objectives
python scripts/build_objectives.py

# Deduplicate chunks (content-hash based)
python scripts/dedup_chunks.py

# Build auto-thesaurus from corpus (optional, improves synonym coverage)
python scripts/build_auto_thesaurus.py

# Auto-ingest from RSS feeds (optional, keeps corpus current)
python scripts/rss_ingest.py --feeds data/rss_feeds.yaml
```

### 26.3 Expected Artifacts

| Artifact | Path | Expected Size |
|---|---|---|
| SQLite database | `data/curated.db` | ~1.6 GB |
| FAISS chunk index | Built in-memory at startup | ~880 MB (145K × 1536 × 4 bytes) |
| FAISS objective index | Built in-memory at startup | ~88 MB (14K × 1536 × 4 bytes) |
| Eval results | `data/eval_results.json` | Variable |
| Scenario eval runs | `eval_runs/<timestamp>/` | Variable |
| Golden retrieval eval | `eval_runs/golden_<timestamp>.json` | Variable |
| Regression diff report | `eval_runs/diff_<timestamp>.txt` | Variable |
| Eval baseline | `eval_runs/baseline.json` | Variable |
| nDCG golden labels | `eval/golden_labels.jsonl` | ~15 KB (30 queries) |
| nDCG eval runs | `eval_runs/ndcg_<timestamp>.json` | Variable |
| nDCG baseline | `eval_runs/ndcg_baseline.json` | Variable |
| Auto-thesaurus | `data/auto_thesaurus.json` | Variable |
| RSS feed config | `data/rss_feeds.yaml` | ~2 KB |

### 26.4 Running the Server

```bash
# Development (no auth)
uvicorn app.main:app --reload --port 8000

# Production
API_KEY="strong-secret" uvicorn app.main:app --host 0.0.0.0 --port 8000
```

### 26.5 Running Evaluations

```bash
# Retrieval-only golden evaluation — offline by default (no LLM, no API key)
python scripts/eval_labeled_retrieval.py --db-path data/curated.db --k 12

# Full pipeline evaluation with LLM query understanding + vector search
python scripts/eval_labeled_retrieval.py --online

# Save a baseline for regression diffing
python scripts/eval_labeled_retrieval.py --save-baseline

# Run with regression diff against baseline
python scripts/eval_labeled_retrieval.py --baseline eval_runs/baseline.json

# Retrieval mechanics smoke test (no LLM, no server needed)
python scripts/eval_retrieval_quality.py

# End-to-end chat evaluation (requires running server + OPENAI_API_KEY)
python scripts/evaluate_performance.py --base-url http://localhost:8000

# Scenario pipeline evaluation (requires running server + OPENAI_API_KEY)
python scripts/evaluate_scenarios.py --base-url http://localhost:8000

# nDCG-lite evaluation — offline by default
python scripts/eval_ndcg.py --db-path data/curated.db --queries eval/golden_labels.jsonl

# nDCG-lite evaluation — online (full hybrid pipeline)
python scripts/eval_ndcg.py --online

# Save a baseline + run with regression diff
python scripts/eval_ndcg.py --online --save-baseline
python scripts/eval_ndcg.py --online --baseline eval_runs/ndcg_baseline.json

# Parameter sweep (lane weights, sub-query weights, or both)
python scripts/eval_ndcg.py --online --sweep lane_weight
python scripts/eval_ndcg.py --online --sweep sub_weight
python scripts/eval_ndcg.py --online --sweep all
```

### 26.6 Hardware and Time Expectations

| Operation | Approximate Time | Hardware Notes |
|---|---|---|
| Full web ingestion (`ingest_curated.py`) | 2–4 hours | Bottlenecked by OpenAI embedding API rate limits |
| Local file ingestion (`ingest_local_files.py`) | 5–15 minutes | CPU-bound (PDF extraction) |
| FAISS index build (startup) | 10–30 seconds | Memory: ~2 GB for 145K vectors |
| Single chat query | 5–30 seconds | Depends on LLM model latency |
| Scenario analysis | 60–300 seconds | Multiple LLM calls per country |
| Golden retrieval eval (30 queries) | 30–90 seconds | No LLM calls |
| Full chat eval (20 queries) | 5–15 minutes | 20 live LLM queries |
| Scenario eval (14 scenarios) | 20–60 minutes | 14 full pipeline runs |

### 26.7 Key Configuration

All configuration is via environment variables. Defaults are suitable for development:

```bash
# Models (defaults shown)
ANSWER_MODEL=gpt-4o-mini
VERIFY_MODEL=gpt-4o-mini
ESCALATE_MODEL=gpt-4o

# Feature flags (all default to true)
RERANK_ENABLED=true
CLAIM_AUDIT_ENABLED=true
QUERY_ROUTING_ENABLED=true
FRESHNESS_SCORING_ENABLED=true
LEGAL_ANCHOR_GATE_ENABLED=true
EVIDENCE_DEINSTRUCTION_ENABLED=true
IDF_BM25_ENABLED=true
AUTO_THESAURUS_ENABLED=true
SELECTIVE_SYNONYM_EXPANSION_ENABLED=true
RSS_INGEST_ENABLED=true
QUERY_UNDERSTANDING_ENABLED=true    # LLM query understanding (HyDE + sub-queries)
VECTOR_SEARCH_ENABLED=true          # FAISS vector search (requires embeddings + API key)
DUAL_PROFILE_ENABLED=true           # Dual-profile vector+BM25 queries

# Retrieval tuning
CURATED_MAX_CHUNKS=12
SCENARIO_MAX_CHUNKS=20
BM25_TOP_IDF=12
BM25_MUST_TERMS=2
SYNONYM_ANCHOR_THRESHOLD=0.6
RATE_LIMIT_PER_MINUTE=30
```

---

## 27. System Invariants

The following behaviors are non-negotiable correctness guarantees enforced by tests. Any change that violates an invariant must be treated as a regression, even if aggregate metrics improve.

### 27.1 Offline Eval Never Calls OpenAI

**Invariant:** When `eval_labeled_retrieval.py` runs in offline mode (the default), no OpenAI client is initialized and no network calls are made to any LLM or embedding API.

**Why:** The golden eval harness must be reproducible without secrets and runnable in CI. If an OpenAI dependency leaks in, the eval silently collapses to 0% instead of failing loudly — a dangerous false-negative.

**Enforcement:**
- `QUERY_UNDERSTANDING_ENABLED=false` is set before any app module is imported
- `OPENAI_API_KEY` is lazy-validated at first LLM/embedding call, not at import time (`app/config.py`)
- `_get_sync_openai_client()` raises `RuntimeError` if called without a key
- Tested in `test_round3_integrity.py::TestOfflineEvalConfig`

### 27.2 Agreement Is Only a Gate Signal When It Exists

**Invariant:** When vector search returns no results (`vec_set` is empty), the BM25–vector agreement signal (`bm25_vec_jaccard`) must not penalize gating. The pre-gate sets `agreement_weak = False` and `agreement_available = False`.

**Why:** In offline/BM25-only mode, Jaccard(BM25, ∅) = 0 always, which would cause the agreement signal to fire as "weak" on every query — rejecting all results regardless of quality. The signal is undefined, not bad.

**Enforcement:**
- `agreement_weak = jaccard < threshold if vec_set else False` in `curated_sqlite.py`
- `agreement_available: bool(vec_set)` logged in gate signals for downstream analysis
- `bm25_vec_jaccard` remains a float (always `round(jaccard, 3)`) to avoid `None`-comparison `TypeError` in downstream code
- Tested in `test_round3_integrity.py::TestPreGateBm25Only`

### 27.3 Canonical URL Is the Source Identity

**Invariant:** Every ingested source must be canonicalized (protocol normalization, trailing-slash stripping, fragment removal, query-parameter sorting) before hashing and storage. The `canonical_url` field is the unique identity for deduplication and eval matching.

**Why:** Legal documents often have formal titles that don't contain common acronyms (e.g., "UNITED NATIONS CONVENTION ON THE LAW OF THE SEA" vs. "UNCLOS"). Source-hit evaluation checks both `title` and `canonical_url` to avoid false negatives from brittle title matching.

**Enforcement:**
- `canonicalize_url()` applied in all ingestion paths (`ingest_curated.py`, `ingest_local_files.py`, `rss_ingest.py`)
- Eval source matching checks both `source.title` and `source.canonical_url`
- MRR calculation checks both title and URL for first-rank match
- Tested in `test_round3_integrity.py::TestCanonicalUrl`

### 27.4 FTS5 Phrases Are Sanitized Before MATCH

**Invariant:** Any phrase injected into an FTS5 MATCH expression must first pass through `_sanitize_fts_phrase()`, which strips `"()*/^{}[]` and collapses whitespace. Raw user input or extracted phrases must never be interpolated directly into MATCH syntax.

**Why:** FTS5 MATCH has its own query grammar — unescaped quotes, parentheses, or operators in phrases cause `sqlite3.OperationalError` at query time. This is a "boring but lethal" vulnerability that silently breaks retrieval for any query containing legal citations (e.g., `Article 234(1)`).

**Enforcement:**
- `_sanitize_fts_phrase()` applied in `extract_phrases()` at extraction time
- Belt-and-suspenders sanitization in `build_idf_fts_query()` at query-build time
- Fallback path in `sanitize_fts_query_idf()` also sanitizes
- Tested in `test_round3_integrity.py::TestSanitizeFtsPhrase` and `TestPhraseEscapingIntegration`

### 27.5 Authority Boost Requires Floor Clearance (No Rescue)

**Invariant:** No chunk with a base RRF score below the authority floor may receive an authority multiplier. The floor is `median(top_5_rrf) × 0.45`. Chunks below this threshold get `effective_mult = 1.0` regardless of their source's authority tier.

**Why:** Without a floor, tier-1 sources with marginally-relevant content could accumulate small multipliers to overtake genuinely relevant tier-3 content. The "no-rescue" invariant ensures authority is a tiebreaker for quality, not a substitute for it.

**Enforcement:**
- `_apply_authority_multipliers()` checks `base_score > authority_floor` before applying any multiplier
- `authority_floor_dropped` count in diagnostics tracks how many chunks were below the floor
- Tested in `test_authority_multipliers.py`

### 27.6 HyDE Must Never Be Empty When Query Is Non-Empty

**Invariant:** If the user query is non-empty and query understanding is enabled, the HyDE document used for vector embedding must be non-empty (≥ 80 chars). If the LLM returns empty content, the deterministic fallback must produce a valid document.

**Why:** An empty HyDE document produces a meaningless embedding, degrading vector search to near-random retrieval. This silently reduces hybrid mode to BM25-only without any diagnostic signal.

**Enforcement:**
- `_query_understanding()` validates HyDE ≥ 80 chars, triggers `_build_fallback_hyde()` on failure
- Fallback templates guarantee minimum 80 chars by construction (templates are ≥ 150 chars with substitution)
- `hyde_fallback_used` and `hyde_status` in diagnostics make degradation visible
- Tested in `test_hyde_fallback.py` (28 tests)

---

*End of Report*
