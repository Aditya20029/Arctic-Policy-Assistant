# Arctic Policy Engine — Gap Analysis

## What the System Does Well

- **Multi-jurisdictional scenario analysis**: Evaluates scenarios across 9 nations (US, Russia, Norway, Denmark, Sweden, Finland, Iceland, Canada, China) with per-country objective evaluation, conflict detection, and risk scoring
- **Structure-aware chunking**: Documents split by detected headings (Article, Chapter, Section, numbered clauses) so chunks stay within coherent legal units; `section_path` and `heading` are indexed for citation context
- **Hybrid retrieval**: Multi-query rewrite → FAISS vector (OpenAI text-embedding-3-small, 1536d) + SQLite FTS5 BM25 → Reciprocal Rank Fusion → windowed parent expansion (heading + ±2 siblings) → LLM cross-encoder reranker
- **Hard country filter**: Pass 1 strict (country-only chunks when ≥ k available) / Pass 2 penalty fallback (non-country chunks score −0.20) at retrieval time; `country_filter` also passed to reranker for hint-biased scoring
- **Evidence sufficiency pre-gate**: Blocks LLM evaluation when top RRF score < 0.15 or retrieved chunks < 3, returning `INSUFFICIENT_EVIDENCE` immediately
- **Scope hook check (Tier 1.3)**: Objective evaluator verifies evidence contains jurisdiction or obligation language (`EEZ`, `territorial sea`, `shall`, `must`, `prohibited`) before accepting a high-confidence SATISFIED/CONFLICT verdict
- **Objective-aware web gap-fill**: Identifies under-evidenced objectives and fires targeted Tavily web searches to fill corpus holes
- **Multi-query web search**: Generates 5 scenario-specific queries (per-action, per-country, domain-keyword) and executes in parallel; main query uses advanced depth, supplementary use basic
- **Adaptive risk weighting**: 8-dimension risk profile (sovereignty, treaty, military, cascade, maritime, environmental, diplomatic, economic) weights adapted to detected action domains in each scenario
- **Domain-specific policy gap detection**: `INSUFFICIENT_EVIDENCE` assessments classified by domain cluster (maritime, military, indigenous, economic, environmental, diplomatic) for targeted gap messages
- **Source quality ranking**: Government (`.gov`, `.mil`, Russian `kremlin.ru`/`mid.ru`, Canadian `gc.ca`, Nordic government domains) scored 1.0; think tanks / academic 0.7; generic web 0.4
- **Evidence summarization**: Compresses ≥8 chunks per country into focused legal briefs before evaluation; preserves `section_path` and `heading` for scope hook continuity
- **Full audit trail**: SQLite audit log with request-level tracking and cost per call
- **Response cache**: LRU cache (country-order-independent key) avoids redundant LLM calls for repeated scenarios
- **84+ automated smoke tests**: Unit test coverage for all retrieval, analysis, LLM helper, and pipeline components
- **Eval harness**: `scripts/eval_retrieval.py` measures keyword recall, section path coverage, gate trigger rate, and country filter pass per scenario; `--country` flag for filtered retrieval evaluation

## Current Corpus

| Jurisdiction | Sources |
|-------------|---------|
| USA | Comprehensive (DoD, State, NSC, USCG, NOAA, DOE) |
| Russia | Mid.ru, Kremlin, Ministry of Natural Resources, Rosatom |
| Norway | Regjeringen.no, Stortinget, Norwegian Coast Guard, Sámediggi |
| Denmark / Greenland | Ministry of Foreign Affairs, Danish Defence |
| Sweden | Government.se, Riksdagen |
| Finland | Valtioneuvosto.fi |
| Iceland | Government.is |
| Canada | Canada.ca, DND, gc.ca |
| China | MFA, polar research institutions |
| Arctic Council | arcticcouncil.org working group documents |
| NATO / EU | nato.int, EU Arctic strategy |

## Known Limitations

| Limitation | Severity | Mitigation |
|-----------|----------|------------|
| English-only document processing | Medium | Some Russian/Icelandic/Nordic docs in native language — retrieval misses untranslated content |
| LLM hallucination in evaluation | Medium | Scope hook check (Tier 1.3) + confidence thresholds + citation requirements + verifier pass |
| No real-time document monitoring | Medium | `full_ingest.py --incremental` supports re-ingestion; allowlist-driven URL expansion |
| Single-process SQLite (WAL mode) | Low | WAL + db_pool connection reuse handles concurrent reads; PostgreSQL migration path available |
| `objectives` table populated heuristically | Low | `build_objectives.py` uses keyword markers; LLM-based extraction would be more precise |
| No classified document handling | Low | Out of scope for academic capstone |
| Web search dependent on Tavily API key | Low | Graceful fallback to curated-only retrieval when key absent |

## Eval Harness

Run retrieval quality evaluation against the 14-scenario JSONL suite:

```bash
# General quality (all countries)
python scripts/eval_retrieval.py --k 20

# Country-scoped retrieval evaluation
python scripts/eval_retrieval.py --country US Norway --k 20 --verbose

# Single scenario
python scripts/eval_retrieval.py --ids FONOP-01 NSR-TRANSIT-01
```

Metrics: keyword recall, section path coverage %, gate trigger rate, country filter pass (pass1/pass2/no_filter), avg latency.

## Future Work
- **Near-term**: Multi-language support (translate Russian/Icelandic docs at ingest), streaming API responses
- **Medium-term**: PostgreSQL backend for concurrent multi-user access, real-time document monitoring via RSS/webhook
- **Long-term**: Multi-agent evaluation (parallel LLM judges), scenario simulation with counterfactual reasoning, policy recommendation generation
