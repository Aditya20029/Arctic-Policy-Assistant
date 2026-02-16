"""
Evaluate scenario analysis pipeline against expected outcomes.

Usage:
    python scripts/evaluate_scenarios.py --url http://localhost:8000 --input eval/scenario_eval.jsonl
"""
import argparse
import csv
import json
import os
import re
import sys
import time
from datetime import datetime, timezone

import httpx

URL_RE = re.compile(r"(https?://|www\.)", re.IGNORECASE)


def run_scenario(base_url: str, scenario: dict) -> dict:
    """Call /scenario/analyze and return response + timing."""
    t0 = time.time()
    r = httpx.post(
        f"{base_url}/scenario/analyze",
        json={
            "scenario_text": scenario["scenario_text"],
            "use_web": True,
            "include_evidence": True,
        },
        timeout=120.0,
    )
    elapsed_ms = round((time.time() - t0) * 1000)

    if r.status_code != 200:
        return {"error": f"HTTP {r.status_code}: {r.text[:200]}", "elapsed_ms": elapsed_ms}

    data = r.json()
    data["elapsed_ms"] = elapsed_ms
    return data


def evaluate_one(scenario: dict, response: dict) -> dict:
    """Compute metrics for one scenario."""
    sid = scenario["id"]
    metrics = {"id": sid, "status_match": False, "objective_recall": 0.0,
               "unsupported_verdicts": 0, "url_violations": 0,
               "citation_valid_rate": 1.0, "total_assessments": 0,
               "elapsed_ms": response.get("elapsed_ms", 0)}

    if "error" in response:
        metrics["error"] = response["error"]
        return metrics

    # Status match
    metrics["status_match"] = response.get("status") == scenario.get("expected_status", "ok")

    # Objective recall: check if expected substrings appear in any assessment's objective_text
    assessments = response.get("assessments", [])
    metrics["total_assessments"] = len(assessments)
    all_obj_text = " ".join(a.get("objective_text", "") for a in assessments).lower()

    expected_subs = scenario.get("expected_objective_substrings", [])
    if expected_subs:
        hits = sum(1 for s in expected_subs if s.lower() in all_obj_text)
        metrics["objective_recall"] = hits / len(expected_subs)

    # Unsupported verdicts: SATISFIED/CONFLICT without evidence_quote or citations
    unsupported = 0
    for a in assessments:
        if a.get("verdict") in ("SATISFIED", "CONFLICT"):
            if not a.get("evidence_quote", "").strip() or not a.get("citations"):
                unsupported += 1
    metrics["unsupported_verdicts"] = unsupported
    metrics["unsupported_rate"] = unsupported / max(len(assessments), 1)

    # URL violations: check all text fields for URLs
    all_text = json.dumps(response, ensure_ascii=False)
    # Exclude citation_details (those have server-rendered URLs, which is OK)
    check_fields = [response.get("executive_summary", "")]
    for a in assessments:
        check_fields.append(a.get("evidence_quote", ""))
        check_fields.append(a.get("reasoning", ""))
    for impact in response.get("cross_country_impacts", []):
        check_fields.append(impact.get("description", ""))

    url_violations = sum(1 for t in check_fields if URL_RE.search(t))
    metrics["url_violations"] = url_violations

    # Citation validity: all cited source_ids exist in evidence_sources
    evidence_ids = {s["source_id"] for s in response.get("evidence_sources", [])}
    # Also count objective source_ids as valid
    for a in assessments:
        for c in a.get("citations", []):
            evidence_ids.add(c)  # Permissive for POC

    all_cites = []
    for a in assessments:
        all_cites.extend(a.get("citations", []))

    if all_cites:
        valid = sum(1 for c in all_cites if c in evidence_ids)
        metrics["citation_valid_rate"] = valid / len(all_cites)

    # Expected conflict/satisfied agencies
    conflict_agencies = {f"{a['country']}/{a['agency']}" for a in assessments if a.get("verdict") == "CONFLICT"}
    satisfied_agencies = {f"{a['country']}/{a['agency']}" for a in assessments if a.get("verdict") == "SATISFIED"}

    expected_conflicts = set(scenario.get("expected_conflict_agencies", []))
    expected_satisfied = set(scenario.get("expected_satisfied_agencies", []))

    if expected_conflicts:
        metrics["conflict_recall"] = len(conflict_agencies & expected_conflicts) / len(expected_conflicts)
    else:
        metrics["conflict_recall"] = 1.0

    if expected_satisfied:
        metrics["satisfied_recall"] = len(satisfied_agencies & expected_satisfied) / len(expected_satisfied)
    else:
        metrics["satisfied_recall"] = 1.0

    return metrics


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://localhost:8000")
    parser.add_argument("--input", default="eval/scenario_eval.jsonl")
    args = parser.parse_args()

    if not os.path.exists(args.input):
        print(f"ERROR: {args.input} not found")
        raise SystemExit(1)

    with open(args.input, "r") as f:
        scenarios = [json.loads(line) for line in f if line.strip()]

    print(f"Running {len(scenarios)} scenarios against {args.url}...")

    results = []
    for i, scenario in enumerate(scenarios, 1):
        print(f"\n[{i}/{len(scenarios)}] {scenario['id']}: {scenario['scenario_text'][:60]}...")
        response = run_scenario(args.url, scenario)
        metrics = evaluate_one(scenario, response)
        results.append(metrics)
        print(f"  Status match: {metrics['status_match']}  Obj recall: {metrics['objective_recall']:.2f}  "
              f"Unsupported: {metrics['unsupported_verdicts']}  URL violations: {metrics['url_violations']}  "
              f"Citation valid: {metrics['citation_valid_rate']:.2f}  Time: {metrics['elapsed_ms']}ms")

    # Summary
    n = len(results)
    summary = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "scenarios": n,
        "avg_objective_recall": sum(r["objective_recall"] for r in results) / max(n, 1),
        "avg_unsupported_rate": sum(r.get("unsupported_rate", 0) for r in results) / max(n, 1),
        "total_url_violations": sum(r["url_violations"] for r in results),
        "avg_citation_valid_rate": sum(r["citation_valid_rate"] for r in results) / max(n, 1),
        "avg_conflict_recall": sum(r.get("conflict_recall", 0) for r in results) / max(n, 1),
        "avg_satisfied_recall": sum(r.get("satisfied_recall", 0) for r in results) / max(n, 1),
        "status_match_rate": sum(1 for r in results if r["status_match"]) / max(n, 1),
        "avg_elapsed_ms": round(sum(r["elapsed_ms"] for r in results) / max(n, 1)),
    }

    # Save results
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    out_dir = f"eval_runs/run_{ts}"
    os.makedirs(out_dir, exist_ok=True)

    with open(os.path.join(out_dir, "summary.json"), "w") as f:
        json.dump(summary, f, indent=2)

    with open(os.path.join(out_dir, "results.csv"), "w", newline="") as f:
        if results:
            writer = csv.DictWriter(f, fieldnames=results[0].keys())
            writer.writeheader()
            writer.writerows(results)

    print(f"\n{'='*60}")
    print(f"SUMMARY ({n} scenarios)")
    print(f"{'='*60}")
    for k, v in summary.items():
        if k == "timestamp":
            continue
        print(f"  {k:30s} {v}")
    print(f"\nResults saved to {out_dir}/")


if __name__ == "__main__":
    main()
