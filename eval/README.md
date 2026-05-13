# Scenario Evaluation

> Last updated: 2026-03-16

## Format

Each line in `scenario_eval.jsonl` is a JSON object with:

| Field | Description |
|-------|-------------|
| `id` | Unique scenario identifier |
| `scenario_text` | Full scenario prompt |
| `expected_objective_substrings` | Substrings that should appear in retrieved objective texts |
| `expected_conflict_agencies` | Agencies expected to have CONFLICT verdicts (format: `Country/Agency`) |
| `expected_satisfied_agencies` | Agencies expected to have SATISFIED verdicts |
| `expected_status` | Expected response status (`ok`, `insufficient_evidence`) |

## Running Evaluation

```bash
# Start the server first
python -m uvicorn app.main:app --port 8000

# Run evaluation (in another terminal)
python scripts/evaluate_scenarios.py --url http://localhost:8000 --input eval/scenario_eval.jsonl
```

Results are saved to `eval_runs/run_<TIMESTAMP>/`:
- `summary.json` — aggregate metrics
- `results.csv` — per-scenario breakdown

## Legal Brief Trust Evaluation

`legal_brief_eval.jsonl` is a 50-scenario benchmark focused on the trustworthiness
of the generated scenario brief, especially the `bluf`, `executive_summary`,
authorities, caveats, and grounding signals.

Each line in `legal_brief_eval.jsonl` is a JSON object with:

| Field | Description |
|-------|-------------|
| `id` | Unique scenario identifier |
| `bucket` | One of 5 benchmark buckets |
| `scenario_text` | Full scenario prompt |
| `allowed_statuses` | Acceptable response statuses (`ok`, `needs_clarification`, etc.) |
| `expected_countries` | Countries that should be central in the brief |
| `expected_bluf_contains` | BLUF keywords that should appear |
| `expected_summary_contains` | Summary concepts that should appear |
| `expected_authorities_contain` | Authorities / legal concepts the brief should surface |
| `expected_caveats_contain` | Uncertainty / caveat concepts that should appear when applicable |
| `should_surface_uncertainty` | Whether the brief should hedge or caveat materially |
| `should_have_recommendations` | Whether `recommended_actions` should be present |
| `min_law_findings` | Minimum acceptable `[LAW]` findings count |

Run it against a live backend:

```bash
python scripts/eval_legal_brief_quality.py --url http://127.0.0.1:8011
```

Apply the stricter Tier 2 release gate:

```bash
python scripts/eval_legal_brief_quality.py --url http://127.0.0.1:8011 --release-gate
```

Run advisory Tier 3 semantic verification on `[LAW]` findings:

```bash
python scripts/eval_legal_brief_quality.py \
  --url http://127.0.0.1:8011 \
  --tier3 \
  --tier3-model gpt-5-nano \
  --tier3-cache eval_runs/legal_brief_tier3_cache.json
```

Outputs are written to `eval_runs/legal_brief_<TIMESTAMP>.json`.

Tier 2 adds deterministic release blockers on top of the existing weighted
benchmark averages. It fails runs with unsupported BLUFs, fabricated citations,
invalid statuses, missing required `[LAW]` findings, low grounding, or weak
bucket-level performance. Tier 3 is advisory-only for now and checks semantic
support on `[LAW]` findings with a prompt-versioned cache.

## Metrics

| Metric | Description |
|--------|-------------|
| **Objective Recall@K** | Did expected objective substrings appear in retrieved objectives? |
| **Unsupported Verdict Rate** | SATISFIED/CONFLICT verdicts lacking evidence_quote or valid citation |
| **URL Violation Rate** | Any URLs appearing in model output (should be 0) |
| **Citation Validity Rate** | All citations reference real source_ids in evidence_sources |

## Phase E: Evidence-First Pipeline Evaluation

The 25-scenario benchmark (`scripts/eval_phase_e.py`) evaluates the evidence-first composition pipeline across 6 success criteria:

| Criterion | Target | Post-G (web-on) |
|-----------|--------|-----------------|
| EF routing rate | >= 80% | 88% (22/25) |
| EF fallback rate | < 15% | 5% (1/22) |
| Support coverage | >= 0.95 | 1.00 |
| BLUF support | >= 0.95 | 1.00 |
| Authority violations | 0 | 0 |
| LAW ok / bad | ok > 0, bad = 0 | 8/0 |

```bash
python scripts/eval_phase_e.py
```

## Web A/B Comparison

Controlled 25-scenario comparison (`scripts/compare_web_ab.py`) measuring web retrieval impact:

- **Arm A** (`use_web=False`): Curated-only baseline
- **Arm B** (`use_web=True`): Web retrieval enabled

Key results:
- EF routing: 56% (A) → 88% (B)
- 12 scenarios helped, 0 web-caused regressions, 12 neutral
- Mean latency: +3.7s

```bash
# Run Arm B (slow, ~60 min)
python scripts/run_arm_b.py

# Compare (uses saved Arm B, runs Arm A fresh)
python scripts/compare_web_ab.py
```

Saved outputs in `data/eval/`:
- `web_ab_comparison.json` — full A/B comparison report
- `web_ab_arm_b_raw.json` — raw Arm B results
- `evaluation_progression.md` — 4-phase progression table (Pre-B1 → Post-B3 → Post-F → Post-G)
