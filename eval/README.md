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
