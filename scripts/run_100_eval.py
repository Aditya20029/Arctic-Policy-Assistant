#!/usr/bin/env python3
"""Run 100 scenario queries against POST /scenario/analyze and collect metrics.

Outputs:
  - data/eval/eval_100_results.jsonl  (per-query details)
  - data/eval/eval_100_summary.json   (aggregate metrics)

Usage:
    python scripts/run_100_eval.py
"""

import json
import os
import statistics
import sys
import time
from datetime import datetime
from pathlib import Path

try:
    import requests
except ImportError:
    import subprocess

    subprocess.check_call([sys.executable, "-m", "pip", "install", "requests", "-q"])
    import requests

BASE_URL = os.getenv("EVAL_BASE_URL", "http://localhost:8000")
SCENARIOS_FILE = Path(__file__).parent / "eval_100_scenarios.json"
OUT_DIR = Path(__file__).resolve().parent.parent / "data" / "eval"
OUT_DIR.mkdir(parents=True, exist_ok=True)
RESULTS_FILE = OUT_DIR / "eval_100_results.jsonl"
SUMMARY_FILE = OUT_DIR / "eval_100_summary.json"


def run_scenario(scenario: dict, timeout: int = 300) -> dict:
    """POST one scenario and capture metrics."""
    sid = scenario["id"]
    text = scenario["scenario"]
    t0 = time.time()
    try:
        resp = requests.post(
            f"{BASE_URL}/scenario/analyze",
            json={"scenario_text": text, "use_web": False, "include_evidence": True},
            timeout=timeout,
        )
        elapsed = round(time.time() - t0, 2)
        if resp.status_code != 200:
            return {
                "id": sid,
                "status": "HTTP_ERROR",
                "code": resp.status_code,
                "elapsed_s": elapsed,
                "error": resp.text[:300],
            }

        data = resp.json()
        # Extract metrics
        report = data.get("report", {})
        assessments = data.get("assessments", [])
        _violations = [
            a for a in assessments if a.get("impact") in ("CONFLICT", "SATISFIED")
        ]  # noqa: F841
        sources = data.get("sources", [])
        diagnostics = data.get("diagnostics", {})
        parsed = data.get("parsed", {})

        return {
            "id": sid,
            "status": "OK",
            "elapsed_s": elapsed,
            "scenario_preview": text[:100],
            # Report quality
            "has_executive_summary": bool(report.get("executive_summary")),
            "executive_summary_len": len(report.get("executive_summary", "")),
            "key_findings_count": len(report.get("key_findings", [])),
            "has_cross_country": bool(report.get("cross_country_impacts")),
            # Assessment metrics
            "total_assessments": len(assessments),
            "satisfied_count": sum(
                1 for a in assessments if a.get("impact") == "SATISFIED"
            ),
            "conflict_count": sum(
                1 for a in assessments if a.get("impact") == "CONFLICT"
            ),
            "not_relevant_count": sum(
                1 for a in assessments if a.get("impact") == "NOT_RELEVANT"
            ),
            "insufficient_count": sum(
                1 for a in assessments if a.get("impact") == "INSUFFICIENT_EVIDENCE"
            ),
            # Source diversity
            "source_count": len(sources),
            "unique_countries_in_sources": len(
                set(s.get("country", "") for s in sources if s.get("country"))
            ),
            # Parsed scenario
            "parsed_actions": len(parsed.get("actions", [])),
            "parsed_countries": parsed.get("countries", []),
            # Diagnostics
            "parse_time_s": diagnostics.get("parse_time_s"),
            "eval_time_s": diagnostics.get("eval_time_s"),
            "compose_time_s": diagnostics.get("compose_time_s"),
        }
    except requests.Timeout:
        return {"id": sid, "status": "TIMEOUT", "elapsed_s": round(time.time() - t0, 2)}
    except Exception as e:
        return {
            "id": sid,
            "status": "ERROR",
            "elapsed_s": round(time.time() - t0, 2),
            "error": str(e)[:300],
        }


def main():
    with open(SCENARIOS_FILE) as f:
        scenarios = json.load(f)

    print(f"Running {len(scenarios)} scenario evaluations against {BASE_URL}")
    print(f"Started: {datetime.now().isoformat()}\n")

    results = []
    ok_count = 0
    with open(RESULTS_FILE, "w") as out:
        for i, sc in enumerate(scenarios):
            print(f"  [{i + 1:3d}/100] Q{sc['id']:3d} ...", end="", flush=True)
            result = run_scenario(sc)
            results.append(result)
            out.write(json.dumps(result) + "\n")
            out.flush()

            if result["status"] == "OK":
                ok_count += 1
                print(
                    f" OK  {result['elapsed_s']:5.1f}s  assessments={result['total_assessments']}  sources={result['source_count']}"
                )
            else:
                print(f" {result['status']}  {result['elapsed_s']:5.1f}s")

    # Aggregate summary
    ok_results = [r for r in results if r["status"] == "OK"]
    times = [r["elapsed_s"] for r in ok_results]
    summary_lens = [r["executive_summary_len"] for r in ok_results]
    assessment_counts = [r["total_assessments"] for r in ok_results]
    source_counts = [r["source_count"] for r in ok_results]
    conflict_counts = [r["conflict_count"] for r in ok_results]
    satisfied_counts = [r["satisfied_count"] for r in ok_results]
    country_counts = [r["unique_countries_in_sources"] for r in ok_results]

    summary = {
        "timestamp": datetime.now().isoformat(),
        "total_queries": len(scenarios),
        "successful": ok_count,
        "failed": len(scenarios) - ok_count,
        "success_rate": round(ok_count / len(scenarios) * 100, 1),
        "latency": {
            "mean_s": round(statistics.mean(times), 2) if times else 0,
            "median_s": round(statistics.median(times), 2) if times else 0,
            "p95_s": round(sorted(times)[int(len(times) * 0.95)] if times else 0, 2),
            "min_s": round(min(times), 2) if times else 0,
            "max_s": round(max(times), 2) if times else 0,
        },
        "report_quality": {
            "has_executive_summary_pct": round(
                sum(1 for r in ok_results if r["has_executive_summary"])
                / max(len(ok_results), 1)
                * 100,
                1,
            ),
            "avg_summary_length": round(statistics.mean(summary_lens), 0)
            if summary_lens
            else 0,
            "has_cross_country_pct": round(
                sum(1 for r in ok_results if r["has_cross_country"])
                / max(len(ok_results), 1)
                * 100,
                1,
            ),
            "avg_key_findings": (
                round(statistics.mean([r["key_findings_count"] for r in ok_results]), 1)
                if ok_results
                else 0
            ),
        },
        "assessments": {
            "avg_total": round(statistics.mean(assessment_counts), 1)
            if assessment_counts
            else 0,
            "avg_satisfied": round(statistics.mean(satisfied_counts), 1)
            if satisfied_counts
            else 0,
            "avg_conflict": round(statistics.mean(conflict_counts), 1)
            if conflict_counts
            else 0,
            "total_satisfied": sum(satisfied_counts),
            "total_conflict": sum(conflict_counts),
        },
        "sources": {
            "avg_per_query": round(statistics.mean(source_counts), 1)
            if source_counts
            else 0,
            "avg_unique_countries": round(statistics.mean(country_counts), 1)
            if country_counts
            else 0,
        },
    }

    with open(SUMMARY_FILE, "w") as f:
        json.dump(summary, f, indent=2)

    print("\n" + "=" * 60)
    print("EVALUATION SUMMARY")
    print("=" * 60)
    print(json.dumps(summary, indent=2))
    print(f"\nResults: {RESULTS_FILE}")
    print(f"Summary: {SUMMARY_FILE}")


if __name__ == "__main__":
    main()
