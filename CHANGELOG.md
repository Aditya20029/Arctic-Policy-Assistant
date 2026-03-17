# Changelog

## [1.1.0-ef-tuning] — 2026-03-16

### Evidence-First Composition — Tuning Passes B1–B3

#### Pass B1: Authority-tier data plumbing (fixed zero-LAW root cause)
- Added `derive_authority_sub_tier()` — single deterministic helper mapping DB
  `authority_tier` + `policy_expression_type` → 1A/1B/2/3. Wired into Source
  construction in `curated_sqlite.py`.
- Fixed `_sync_fetch_source_rows` column whitelist to allow `authority_tier`,
  unblocking EF routing gate.
- Added LAW opportunity pipeline metrics: eligible → candidate → drafted → final
  → downgrade tracking in `scenario_pipeline.py` and `eval_phase_e.py`.
- Grouped assertion input by eligibility (LAW / POLICY / OTHER) with LAW
  CANDIDATES block for the report composer.
- Added positive LAW prompting ("WARRANTED [LAW] USAGE") to `REPORT_PROMPT_V2`.

#### Pass B2: Authority-first assertion selection (synthesis prompt tuning)
- Sorted assertion extraction input by authority tier (1A first) with tier-group
  headers so highest-authority evidence appears at the top of the prompt window.
- Added hard authority-first selection rules to synthesis prompt: tier 1A must be
  used before lower tiers when relevant; legal claims must be grounded in primary
  authority when available; downgrade justification required.
- Extended `ASSERTION_SCHEMA` with `selected_authority_tier`,
  `higher_tier_available`, `tier_selection_reason` to force explicit tier
  selection reasoning.
- **Before**: 0 LAW-eligible assertions across all scenarios; model defaulted to
  tier 2/3 chunks regardless of 1A availability.
- **After**: Svalbard 0→1 LAW-eligible (1A/direct), US FONOPS 0→2 LAW-eligible
  (both 1A); model now consistently selects 1A spans when available.
- LAW drafted counts improved from 0 to 1+ per legal scenario.

#### Pass B3: Quote-safe provenance path
- Rewrote `extract_approved_quotes()` to use span_texts (actual source excerpts)
  instead of assertion_text (model's distillation). Pre-verifies each snippet
  against chunk text using the same normalization as the provenance checker.
- Wired evidence pack into composition path so approved quotes can be verified
  against actual chunk text at composition time.
- Added `APPROVED VERBATIM QUOTES` section to EF composer input with explicit
  instruction: copy character-for-character or paraphrase without quotes.
- Strengthened `QUOTE PROVENANCE POLICY` in composer prompt: explains that the
  provenance checker will auto-downgrade invented quotes, so paraphrase is safer.
- Relaxed `check_law_tag_compliance`: verbatim quote no longer required for
  [LAW]; paraphrase with `[source_id]` citation is now sufficient. Provenance
  checker still catches fabricated quotes via `verify_snippet_provenance`.
- Raised snippet word limit from 20 to 30 (provenance checker is the real guard).
- Fixed `_SOURCE_CITE_RE` to recognize L-prefixed local source IDs alongside
  C-prefixed and W-prefixed IDs, while excluding tag names like `[LAW]`.
- Backfilled authority sub-tier map from evidence assertions so web sources
  (W-prefix) aren't incorrectly classified as tier 3 by the tier gate.
- **Result**: Provenance downgrades dropped to 0 (from 1-2), tier downgrades
  dropped to 0 (from 1-3). LAW Final findings now survive all three validation
  gates consistently.

#### Phase F: EF reliability / timeout reduction
- Capped synthesis input to 50 chunks (`_MAX_SYNTHESIS_CHUNKS`), preserving all
  tier-1 chunks and filling remaining budget by rerank score. Prevents clustering
  overload on evidence-rich scenarios (previously 94–107 chunks).
- Raised synthesis timeout from 30s to 45s (`min(45.0, remaining_budget * 0.35)`)
  to accommodate legitimate long-running extractions.
- Added deterministic BLUF hard cap (`_BLUF_MAX_SENTENCES = 3`): post-processing
  truncation on all paths (classic + EF) ensures BLUF never exceeds 3 sentences
  regardless of model output.
- **Result (Phase E re-eval, 25 scenarios)**:
  - EF routing: 22/25 (88%), up from 11/25 (44%)
  - Fallback rate: 2/22 (9%), down from 12/11 (>100%)
  - LAW integrity: 6 ok / 0 unsupported
  - BLUF over 3 sentences: 0/25 (was 11/25)
  - Support coverage: 0.98 mean
  - Quote failures: 1 total
  - All 6/6 success criteria passed

#### Phase G: Web retrieval A/B evaluation & default-on policy
- Ran controlled 25-scenario A/B comparison: Arm A (curated only) vs Arm B
  (curated + web). All other pipeline settings held constant.
- **Quality results**: Web improved EF routing from 56% to 88%, reduced fallback
  from 4/14 to 1/22, achieved perfect 1.000 support and BLUF coverage, and
  unlocked 8 LAW-ok findings (vs 0 without web). 0 authority violations.
- **Web impact**: 19/25 scenarios gained web sources (avg 4.4 per scenario).
  32% of assertions used web evidence. Web sources predominantly tier 1B (67%).
  12 scenarios helped, 1 hurt (non-deterministic; 0 web sources in both arms),
  12 neutral.
- **Latency**: Only +3.7s mean overhead (114→118s). No timeouts. p95 +13.8s.
- **Policy decision**: Web retrieval set to **default-on** based on favorable
  risk/reward (12 helped, 0 real web-caused regressions, minimal latency cost).
- Added `WEB_RETRIEVAL_ENABLED` and `WEB_RETRIEVAL_STRATEGY` config flags with
  global killswitch (env `WEB_RETRIEVAL_ENABLED=false` or `STRATEGY=off`).
  Per-request `use_web` flag still respected; `STRATEGY=force` overrides.
- Added **retrieval quality guard** in `pipeline/retrieval.py`: if web dilutes
  tier-1 evidence density by >20pp when curated density is already strong (≥50%),
  web results are automatically suppressed and pipeline falls back to curated-only.
  This is adaptive suppression, not gated activation.
- Results saved to `data/eval/web_ab_comparison.json`.

---

## [1.0.0-demo] — 2026-03-04

### Added

- **Evidence-aware conflict detection** — per-country evidence profiling with
  `CountryEvidenceProfile` (tier breakdown, authority detection, confidence
  aggregation). Conflict confidence scoring: Confirmed / Tentative / Insufficient.
  Evidence balance classification: symmetric, asymmetric, weak. Severity
  auto-downgrade when evidence is Insufficient.
- **Evidence-aware risk scoring** — per-dimension evidence profiling via keyword
  matching. Evidence dampening: FULL (x1.0), QUALIFIED (x0.85), DECLINE (x0.60).
  Dimensions with weak evidence are scaled down to prevent false positives.
- **Confidence redesign** — non-linear confidence labels (High/Medium/Low) replace
  raw percentages. Confidence driver tooltips show authority, corroboration,
  coverage, and freshness signals.
- **Risk tolerance presets** — Conservative / Balanced / Aggressive decision
  thresholds with GO / CAUTION / NO-GO decisions. User-selectable via UI dropdown.
- **Source manifest** — evidence source display with tier badges and tooltips
  in the report and visualizations tabs.
- **Docker deployment** — full three-container stack (FastAPI backend, Next.js
  frontend, Nginx reverse proxy). Cold start via `docker compose up -d --build`.
  Health checks, non-root users, volume persistence.
- **Demo Mode** (`DEMO_MODE=true`) — cached scenario results for reliable offline
  demonstrations. UI shows amber "Demo Mode" badge. First run populates cache;
  subsequent runs are instant.
- **`/version` endpoint** — returns version, git SHA, model configuration, and
  environment for release verification.
- **Smoke test** (`make smoke`) — automated cold-start validation: health check,
  version check, and a BM25-only retrieval probe.
- **Operational runbook** (`docs/RUNBOOK.md`) — cold-start guide, common
  operations, troubleshooting, architecture diagram, release checklist.
- **Demo script** (`docs/DEMO_SCRIPT.md`) — 10-minute repeatable walkthrough
  with two contrasting scenarios (strong vs. weak evidence).
- **Security notes** (`docs/SECURITY_NOTES.md`) — data classification, API key
  management, network security, allowlist policy, LLM data flow.
- **Release notes** (`RELEASE_NOTES.md`) — feature summary, known limitations,
  system requirements, quick start.

### Changed (from previous unreleased)

- **Defensibility scorecard** (`defensibility_scorecard`) — 20+ metrics tracking
  every enforcement gate's interventions: invalid cites stripped, bullets dropped,
  COAs downgraded, tier-3 confidence caps, LAW-tag enforcement, and claim audit
  corrections.
- **Defensibility summary** (`defensibility_summary`) — commander-friendly one-line
  grounding string in every response.
- **Tier-3 confidence capping** — `cap_tier3_confidence()` automatically caps
  confidence at 0.59 for assessments backed only by web (tier-3) sources.
- **Silent cite stripping** — replaced visible `[INVALID_CITE]` markers with silent
  removal plus downstream drop/downgrade.
- `enforce_composer_constraints()` now returns a metrics dict alongside the report.
- Diagnostics block includes all enforcement metrics.

### Fixed

- Purged 8 error-page noise sources from `curated.db`.
- `test_no_error_page_sources` now passes on all runs.

### Documentation

- `docs/Feature_Engineering_Report.md` — full architecture reference.
- `docs/TEST_PLAN.md` — test strategy and coverage map.
- `docs/defensibility_scorecard.md` — metrics reference.
- `docs/retrieval_quality_contract.md` — quality SLA.
