# Arctic Policy Intelligence Engine — v1.1.0-ef-stable

**Release Date:** 2026-03-16
**Git Tag:** v1.1.0-ef-stable
**Milestone:** Evidence-First Pipeline — Stable Release

---

## What's New in v1.1.0

### Evidence-First Composition Pipeline (Phases B1–B3, F, G, H)

A structured reasoning path where pre-validated assertions feed into report composition, replacing unconstrained generation with evidence-grounded output.

**Key capabilities:**
- Authority-first assertion selection: tier 1A evidence prioritized for legal claims
- Quote-safe provenance: approved verbatim quotes pool with pre-verification
- 3-gate LAW validation: tag compliance → snippet provenance → authority tier
- Synthesis chunk capping (50 max, tier-1 preserved) with 45s timeout budget
- Deterministic BLUF hard cap (3 sentences)

**Evaluation results (25-scenario Phase E):**
- EF routing: 88% (22/25 scenarios)
- Fallback rate: 9% (2/22)
- LAW integrity: 6 ok / 0 unsupported
- Support coverage: 0.98 mean
- BLUF compliance: 0/25 over 3 sentences
- All 6/6 success criteria passed

### Web Retrieval — Default On (Phase G)

Controlled A/B evaluation (25 scenarios) demonstrated web retrieval is net positive:
- EF routing: 56% → 88% with web
- 12 scenarios helped, 0 web-caused regressions, 12 neutral
- 8 LAW-ok findings (vs 0 without web)
- Only +3.7s mean latency overhead
- Web sources predominantly tier 1B (67%)

**Policy:** Web enabled by default with adaptive suppression guard.

**Controls:**
- `WEB_RETRIEVAL_ENABLED=true|false` — global killswitch
- `WEB_RETRIEVAL_STRATEGY=default_on|off|force` — policy mode
- Per-request `use_web` flag — runtime override
- Automatic suppression when web dilutes tier-1 density >20pp

### Observability (Phase H)

Web policy diagnostics surfaced in every scenario response:
- `web_requested`, `web_used`, `quality_guard_suppressed`
- Pre/post tier-1 density, suppression reason
- EF path, fallback reason, web source/chunk counts

### Default Configuration

| Setting | Value |
|---|---|
| `WEB_RETRIEVAL_ENABLED` | `true` |
| `WEB_RETRIEVAL_STRATEGY` | `default_on` |
| `EVIDENCE_FIRST_ENABLED` | `false` (smart routing handles activation) |
| `_MAX_SYNTHESIS_CHUNKS` | `50` |
| `_BLUF_MAX_SENTENCES` | `3` |
| `_LAW_MAX_SNIPPET_WORDS` | `30` |

### Known Limitations

- EF fallback to classic still occurs on ~9% of scenarios (low chunk count or clustering failure)
- Quote provenance occasionally rejects valid snippets due to normalization edge cases (~1 per 25 scenarios)
- Web retrieval adds ~4s mean latency per scenario
- Non-deterministic EF routing on borderline scenarios (tier1b threshold variance)

---

# Arctic Policy Intelligence Engine — v1.0.0-demo

**Release Date:** March 2026
**Git Tag:** v1.0-demo

---

## What's New

### Evidence-Aware Conflict Detection
- Per-country evidence profiling: source tier breakdown, authority detection, confidence aggregation
- Conflict confidence scoring: **Confirmed** / **Tentative** / **Insufficient** labels
- Evidence balance classification: symmetric, asymmetric, weak
- Severity downgrade: high-severity conflicts auto-demote to medium when evidence is Insufficient
- Acceptance criterion enforced: no conflict receives Confirmed without tier 1/2 sources on both sides

### Evidence-Aware Risk Scoring
- Per-dimension evidence profiling maps assessments to risk dimensions via keyword matching
- Evidence dampening: FULL (x1.0), QUALIFIED (x0.85), DECLINE (x0.60)
- Dimensions with weak evidence never show red — scores are scaled to reflect actual evidence depth
- Overall risk score recalculated from dampened dimensions

### Confidence Redesign
- Non-linear confidence labels (High/Medium/Low) replace raw percentages
- Confidence driver tooltips: authority, corroboration, coverage, freshness
- Source tier integration throughout the pipeline

### Risk Tolerance Presets
- Conservative / Balanced / Aggressive decision thresholds
- Preset-aware risk banding with GO / CAUTION / NO-GO decisions
- User-selectable via UI dropdown

### Docker Deployment
- Full three-container stack: FastAPI backend, Next.js frontend, Nginx reverse proxy
- `docker compose up -d --build` for cold-start deployment
- Health checks, non-root users, volume persistence
- Optional Langfuse observability dashboard

### Demo Mode
- `DEMO_MODE=true` serves cached scenario results for reliable, offline demonstrations
- UI shows amber "Demo Mode" badge
- First run populates cache; subsequent runs are instant
- No API keys required for cached scenarios

---

## Known Limitations

1. **LLM latency**: Multi-country scenario analysis takes 60-120 seconds depending on complexity. Single-country chat queries typically respond in 5-15 seconds.
2. **Temporal data**: Freshness scoring is placeholder — requires temporal metadata enrichment in a future release.
3. **Web search**: Exa/Tavily web enrichment is optional. Without it, analysis relies entirely on the curated knowledge base.
4. **Browser support**: Tested on Chrome 120+ and Firefox 121+. Safari may have minor layout differences.
5. **Concurrent users**: SQLite backend supports ~5 concurrent users. For higher load, migrate to PostgreSQL.

---

## System Requirements

| Component | Minimum | Recommended |
|-----------|---------|-------------|
| Docker Engine | 24.x | 25.x |
| Docker Compose | v2.20+ | v2.32+ |
| RAM | 4 GB | 8 GB |
| Disk | 5 GB | 10 GB |
| API Keys | OpenAI (`sk-proj-...`) | + Exa for web search |

---

## Quick Start

```bash
git clone <repo-url> && cd Capstone
cp .env.example .env
# Edit .env with your OPENAI_API_KEY
docker compose up -d --build
# Open http://localhost:80
```

See `docs/RUNBOOK.md` for detailed deployment instructions.
See `docs/DEMO_SCRIPT.md` for the 10-minute walkthrough.

---

## Corpus

- **956 curated sources** across 8 Arctic nations
- **152,000+ chunks** with parent-child hierarchy
- **12,000+ legal objectives** extracted via heuristic parsing
- **60,000+ embeddings** (text-embedding-3-small, 1536-dim)
- Source types: UNCLOS articles, bilateral treaties, national Arctic strategies, IGO reports, academic papers, government policy documents
