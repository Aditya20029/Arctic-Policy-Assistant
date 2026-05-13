"""
Focused benchmark: Q1 (FONOP) and Q6 (ICEBREAKER) with detailed batch diagnostics.
"""

import json
import sys
import time
import requests

BASE = "http://localhost:8000"

QUERIES = [
    {
        "id": "Q1-FONOP",
        "scenario_text": "The US Navy sends a ship to do a freedom of navigation operation (FONOP) in waters that the US claims is international waters and Russia claims are Russian. What US government agencies' objectives would be satisfied by this action, and what other agencies' objectives would not? Consider the same for Norway's government agencies. Also list violations to other countries' objectives and identify likely allies/opponents.",
    },
    {
        "id": "Q6-ICEBREAKER",
        "scenario_text": "The US commissions three new heavy polar icebreakers and deploys the first to patrol Arctic shipping lanes year-round. Russia responds by increasing Northern Fleet patrols along the Northern Sea Route.",
    },
]


def run_query(q: dict) -> dict:
    qid = q["id"]
    print(f"\n{'=' * 70}")
    print(f"  {qid}")
    print(f"{'=' * 70}")
    t0 = time.time()
    try:
        resp = requests.post(
            f"{BASE}/scenario/analyze",
            json={"scenario_text": q["scenario_text"], "use_web": True},
            timeout=300,
        )
        elapsed = time.time() - t0
        if resp.status_code != 200:
            print(f"  ERROR HTTP {resp.status_code}: {resp.text[:200]}")
            return {"id": qid, "status": "error", "http_status": resp.status_code}

        data = resp.json()
        diag = data.get("diagnostics", {})
        gate = diag.get("objective_gate", {})

        print(
            f"\n  Status: {data.get('status')}  |  Wall time: {elapsed:.1f}s ({diag.get('total_ms')}ms)"
        )
        print("\n  --- OBJECTIVE GATE ---")
        print(f"  objectives_before: {gate.get('objectives_before')}")
        print(f"  objectives_after:  {gate.get('objectives_after')}")
        print(f"  threshold_base:    {gate.get('threshold_base')}")
        print(f"  threshold_effective: {gate.get('threshold_effective')}")
        print(f"  obj_cap:           {gate.get('obj_cap')}")
        print(f"  contested:         {gate.get('contested_regime_relaxation')}")
        print(
            f"  rrf_nonzero_count: {json.dumps(gate.get('rrf_nonzero_count', {}), indent=4)}"
        )
        print(
            f"  per_country_after: {json.dumps(gate.get('objectives_per_country_after_gate', {}), indent=4)}"
        )
        print("  top_rrf_scores:")
        for country, scores in (gate.get("top_rrf_scores") or {}).items():
            print(f"    {country:>15}: {scores}")

        print("\n  --- BATCH DIAGNOSTICS ---")
        print(f"  batches_created:   {diag.get('objective_batches_created')}")
        print(
            f"  batches_by_country: {json.dumps(diag.get('batches_by_country', {}), indent=4)}"
        )
        print(f"  batch_sizes:       {diag.get('batch_sizes')}")
        print(f"  avg_obj_per_batch: {diag.get('avg_objectives_per_batch')}")
        bte = diag.get("batch_token_estimates", {})
        print(
            f"  token_estimates:   min={bte.get('min')}  median={bte.get('median')}  max={bte.get('max')}"
        )
        print(f"  eval_token_budget: {diag.get('eval_token_budget')}")

        print("\n  --- MICRO-COUNTRY MERGE ---")
        print(f"  micro_countries_merged:      {diag.get('micro_countries_merged')}")
        print(
            f"  merged_micro_batches_created: {diag.get('merged_micro_batches_created')}"
        )
        print(f"  batches_saved_by_merge:      {diag.get('batches_saved_by_merge')}")

        print("\n  --- CONCURRENCY ---")
        print(f"  concurrency_start: {diag.get('eval_concurrency_start')}")
        print(f"  concurrency_end:   {diag.get('eval_concurrency_end')}")
        print(f"  429_count:         {diag.get('eval_429_count')}")
        print(f"  rollback:          {diag.get('eval_rollback_activated')}")

        print("\n  --- QUALITY ---")
        print(f"  assessments_total:    {diag.get('assessments_total')}")
        print(f"  assessments_relevant: {diag.get('assessments_relevant')}")
        print(f"  violations:           {diag.get('violations_count')}")
        print(f"  conflicts:            {diag.get('conflicts_count')}")
        print(f"  eval_timeouts:        {diag.get('eval_timeouts')}")
        print(
            f"  risk:                 {diag.get('risk_level')} ({diag.get('risk_score')})"
        )

        print("\n  --- TIMING BREAKDOWN ---")
        print(f"  parse_ms:       {diag.get('parse_ms')}")
        print(f"  retrieval_ms:   {diag.get('retrieval_ms')}")
        print(f"  evaluation_ms:  {diag.get('evaluation_ms')}")
        print(f"  composition_ms: {diag.get('composition_ms')}")
        print(f"  analysis_ms:    {diag.get('analysis_ms')}")
        print(f"  total_ms:       {diag.get('total_ms')}")

        return {"id": qid, "status": data.get("status"), "diagnostics": diag}

    except Exception as e:
        elapsed = time.time() - t0
        print(f"  ERROR {type(e).__name__}: {e}")
        return {"id": qid, "status": "error", "error": str(e)}


def main():
    try:
        r = requests.get(f"{BASE}/health", timeout=5)
        print(f"Server health: {r.status_code}")
    except Exception as e:
        print(f"Server not reachable: {e}")
        sys.exit(1)

    results = []
    for q in QUERIES:
        results.append(run_query(q))

    with open("scripts/batch_diagnostics_results.json", "w") as f:
        json.dump(results, f, indent=2)
    print("\n\nFull results saved to scripts/batch_diagnostics_results.json")


if __name__ == "__main__":
    main()
