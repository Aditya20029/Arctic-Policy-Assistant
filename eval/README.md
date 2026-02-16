# Scenario Evaluation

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
