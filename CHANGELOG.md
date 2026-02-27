# Changelog

## [Unreleased]

### Added

- **Defensibility scorecard** (`defensibility_scorecard`) — 20+ metrics tracking
  every enforcement gate's interventions: invalid cites stripped, bullets dropped,
  COAs downgraded, tier-3 confidence caps, LAW-tag enforcement, and claim audit
  corrections.
- **Defensibility summary** (`defensibility_summary`) — commander-friendly one-line
  grounding string in every response, e.g.
  `Grounding: 0 invalid cites stripped; 2 findings capped (secondary-only evidence).`
- **Tier-3 confidence capping** — `cap_tier3_confidence()` automatically caps
  confidence at 0.59 for assessments backed only by web (tier-3) sources, and forces
  CONFLICT verdicts to INSUFFICIENT_EVIDENCE when no primary authority exists.
- **Silent cite stripping** — replaced visible `[INVALID_CITE]` markers with silent
  removal plus downstream drop/downgrade of findings, COAs, and decision-matrix rows
  that lose all citations.
- **Token budget safety margin** — evaluation batch budget set to
  `int(7000 * 0.85)` = 5950 tokens to prevent borderline batching errors.
- **4 CI invariant tests** — `test_no_web_cites_in_key_findings`,
  `test_no_web_cites_in_conflict_verdict`, `test_enforce_constraints_drops_invalid_cites`,
  `test_enforce_constraints_zero_invalid`.
- **Post-ingest noise filter** — `_purge_noise_sources()` in `ingest_curated.py`
  automatically removes error-page sources (Technical Difficulties, 404, etc.) after
  every ingestion run.
- **Primary source finder** (`app/retrievers/primary_source_finder.py`) — web search
  module for discovering authoritative primary sources.
- **Retrieval quality evaluation** (`scripts/eval_retrieval_quality.py`) — offline
  evaluation script with quality contract (`docs/retrieval_quality_contract.md`).
- **Local file ingestion** (`scripts/ingest_local_files.py`) — ingest PDFs and
  documents from `data/docx/` into the curated database.

### Changed

- `enforce_composer_constraints()` now returns a metrics dict alongside the report,
  enabling downstream diagnostics without re-scanning.
- Diagnostics block includes all new enforcement metrics: `invalid_cites_dropped`,
  `bullets_dropped_no_cite`, `coas_downgraded`, `decision_rows_dropped`,
  `tier3_confidence_caps_applied`, `tier3_verdict_downgrades`,
  `objective_batches_created`, `eval_token_budget`.

### Fixed

- Purged 8 error-page noise sources from `curated.db` (Technical Difficulties,
  Page not Found, placeholder title, Chinese maintenance page).
- `test_no_error_page_sources` now passes on all runs (previously deselected).

### Documentation

- `docs/defensibility_scorecard.md` — full metrics reference, summary format,
  CI invariants, and diagnostics block documentation.
