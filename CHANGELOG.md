# Changelog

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
