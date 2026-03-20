"""Scenario quality eval — scores /scenario/analyze responses against gold set.

Dimensions:
  - BLUF correctness: expected keywords in BLUF text
  - Legal support: [LAW]-tagged key_findings present
  - Objective coverage: expected agencies in assessments
  - Conflict detection: expected conflict agencies flagged
  - Recommendation presence: recommended_actions non-empty
  - Status: ok vs insufficient_evidence
  - Latency
"""

import argparse
import asyncio
import json
import logging
import os
import time

import httpx
from httpx import ASGITransport

logging.basicConfig(level=logging.WARNING)


def _parse_args():
    p = argparse.ArgumentParser(description="Scenario quality eval")
    p.add_argument("--gold", default="eval/scenario_eval.jsonl")
    p.add_argument("--timeout", type=int, default=180, help="Per-scenario timeout")
    p.add_argument("--save-baseline", action="store_true")
    p.add_argument("--subset", nargs="*", help="Run only these scenario IDs")
    return p.parse_args()


def _score_bluf(response: dict, gold: dict) -> float:
    """Score: fraction of expected keywords found in BLUF."""
    bluf = (response.get("bluf") or "").lower()
    if not bluf:
        return 0.0
    expected = gold.get("expected_objective_substrings", [])
    if not expected:
        return 1.0
    hits = sum(1 for kw in expected if kw.lower() in bluf)
    return round(hits / len(expected), 3)


def _score_legal_support(response: dict) -> float:
    """Score: 1.0 if any [LAW]-tagged finding exists, else 0.0."""
    findings = response.get("key_findings") or []
    law_count = sum(1 for f in findings if isinstance(f, str) and "[LAW]" in f.upper())
    if law_count >= 2:
        return 1.0
    elif law_count == 1:
        return 0.5
    return 0.0


def _score_objective_coverage(response: dict, gold: dict) -> float:
    """Score: fraction of expected satisfied agencies found in assessments."""
    expected = gold.get("expected_satisfied_agencies", [])
    if not expected:
        return 1.0
    assessments = response.get("assessments") or []
    assessment_text = json.dumps(assessments).lower()
    hits = 0
    for agency in expected:
        # Check both full name and parts (e.g. "US/DoD" -> check "dod" and "us")
        parts = agency.lower().replace("/", " ").split()
        if any(p in assessment_text for p in parts):
            hits += 1
    return round(hits / len(expected), 3)


def _score_conflict_detection(response: dict, gold: dict) -> float:
    """Score: fraction of expected conflict agencies found in violations."""
    expected = gold.get("expected_conflict_agencies", [])
    if not expected:
        return 1.0
    violations = response.get("violations_by_country") or {}
    conflicts = response.get("structured_conflicts") or []
    combined_text = (json.dumps(violations) + json.dumps(conflicts)).lower()
    hits = 0
    for agency in expected:
        parts = agency.lower().replace("/", " ").split()
        if any(p in combined_text for p in parts):
            hits += 1
    return round(hits / len(expected), 3)


def _score_recommendations(response: dict) -> float:
    """Score: 1.0 if recommended_actions non-empty, else 0.0."""
    recs = response.get("recommended_actions") or []
    return 1.0 if len(recs) >= 1 else 0.0


async def _run_single_scenario(gold: dict, timeout: int) -> dict:
    """Run one scenario through the real /scenario/analyze endpoint."""
    from app.main import app

    scenario_id = gold["id"]
    scenario_text = gold["scenario_text"]

    t_start = time.time()
    transport = ASGITransport(app=app)
    try:
        async with httpx.AsyncClient(
            transport=transport, base_url="http://testserver"
        ) as client:
            resp = await asyncio.wait_for(
                client.post(
                    "/scenario/analyze",
                    json={"scenario_text": scenario_text, "use_web": False},
                    timeout=None,
                ),
                timeout=timeout,
            )
        elapsed_ms = round((time.time() - t_start) * 1000)

        if resp.status_code != 200:
            return {
                "id": scenario_id,
                "status": f"http_{resp.status_code}",
                "error": resp.text[:200],
                "latency_ms": elapsed_ms,
            }

        response = resp.json()
    except asyncio.TimeoutError:
        elapsed_ms = round((time.time() - t_start) * 1000)
        return {
            "id": scenario_id,
            "status": "timeout",
            "error": f"timeout after {timeout}s",
            "latency_ms": elapsed_ms,
        }
    except Exception as e:
        elapsed_ms = round((time.time() - t_start) * 1000)
        return {
            "id": scenario_id,
            "status": "error",
            "error": f"{type(e).__name__}: {e}",
            "latency_ms": elapsed_ms,
        }

    bluf_score = _score_bluf(response, gold)
    legal_score = _score_legal_support(response)
    coverage_score = _score_objective_coverage(response, gold)
    conflict_score = _score_conflict_detection(response, gold)
    rec_score = _score_recommendations(response)

    status = response.get("status", "?")
    expected_status = gold.get("expected_status", "ok")
    status_correct = status == expected_status

    n_assessments = len(response.get("assessments") or [])
    n_findings = len(response.get("key_findings") or [])
    n_citations = len(response.get("citations") or [])
    n_recs = len(response.get("recommended_actions") or [])
    bluf_len = len(response.get("bluf") or "")

    risk = response.get("risk") or {}
    risk_level = risk.get("risk_level", "?") if isinstance(risk, dict) else "?"

    return {
        "id": scenario_id,
        "status": status,
        "expected_status": expected_status,
        "status_correct": status_correct,
        "latency_ms": elapsed_ms,
        "bluf_score": bluf_score,
        "legal_support": legal_score,
        "objective_coverage": coverage_score,
        "conflict_detection": conflict_score,
        "recommendation_score": rec_score,
        "n_assessments": n_assessments,
        "n_findings": n_findings,
        "n_citations": n_citations,
        "n_recs": n_recs,
        "bluf_len": bluf_len,
        "risk_level": risk_level,
    }


async def main():
    args = _parse_args()
    golds = [json.loads(line) for line in open(args.gold)]
    if args.subset:
        golds = [g for g in golds if g["id"] in args.subset]

    print(f"Loaded {len(golds)} scenario eval cases from {args.gold}")
    print(f"Timeout: {args.timeout}s per scenario\n")

    results = []
    for i, gold in enumerate(golds):
        print(
            f"  [{i + 1:2d}/{len(golds)}] {gold['id']:20s} — {gold['scenario_text'][:50]}...",
            end=" ",
            flush=True,
        )
        result = await _run_single_scenario(gold, args.timeout)
        results.append(result)

        if "error" in result:
            print(f"ERROR: {result['error'][:60]}")
        else:
            print(
                f"bluf={result['bluf_score']:.0%} legal={result['legal_support']:.0%} "
                f"obj={result['objective_coverage']:.0%} conf={result['conflict_detection']:.0%} "
                f"rec={result['recommendation_score']:.0%} {result['latency_ms']}ms"
            )

    # Aggregate
    ok_results = [r for r in results if "error" not in r]
    error_count = len(results) - len(ok_results)

    if not ok_results:
        print("\nNo successful results.")
        return

    def avg(key):
        return sum(r[key] for r in ok_results) / len(ok_results)

    status_correct_rate = sum(1 for r in ok_results if r["status_correct"]) / len(
        ok_results
    )

    summary = {
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "n_scenarios": len(results),
        "n_errors": error_count,
        "avg_bluf_score": round(avg("bluf_score"), 3),
        "avg_legal_support": round(avg("legal_support"), 3),
        "avg_objective_coverage": round(avg("objective_coverage"), 3),
        "avg_conflict_detection": round(avg("conflict_detection"), 3),
        "avg_recommendation_score": round(avg("recommendation_score"), 3),
        "status_correct_rate": round(status_correct_rate, 3),
        "avg_latency_ms": round(avg("latency_ms")),
        "avg_assessments": round(avg("n_assessments"), 1),
        "avg_findings": round(avg("n_findings"), 1),
        "avg_citations": round(avg("n_citations"), 1),
        "results": results,
    }

    print(f"\n{'=' * 70}")
    print(f"SCENARIO QUALITY SUMMARY ({len(results)} scenarios, {error_count} errors)")
    print(f"{'=' * 70}")
    print(f"  BLUF correctness:      {summary['avg_bluf_score']:.1%}")
    print(f"  Legal support:         {summary['avg_legal_support']:.1%}")
    print(f"  Objective coverage:    {summary['avg_objective_coverage']:.1%}")
    print(f"  Conflict detection:    {summary['avg_conflict_detection']:.1%}")
    print(f"  Recommendations:       {summary['avg_recommendation_score']:.1%}")
    print(f"  Status correct:        {summary['status_correct_rate']:.1%}")
    print(f"  Avg latency:           {summary['avg_latency_ms']} ms")
    print(f"  Avg assessments:       {summary['avg_assessments']}")
    print(f"  Avg findings:          {summary['avg_findings']}")
    print(f"  Avg citations:         {summary['avg_citations']}")

    # Worst scores
    print("\n  Worst BLUF:")
    worst_bluf = sorted(ok_results, key=lambda r: r["bluf_score"])[:3]
    for r in worst_bluf:
        print(f"    {r['id']:20s}: {r['bluf_score']:.0%}")

    print("\n  Worst objective coverage:")
    worst_obj = sorted(ok_results, key=lambda r: r["objective_coverage"])[:3]
    for r in worst_obj:
        print(f"    {r['id']:20s}: {r['objective_coverage']:.0%}")

    # Save
    out_path = f"eval_runs/scenario_{time.strftime('%Y%m%d_%H%M%S')}.json"
    os.makedirs("eval_runs", exist_ok=True)
    json.dump(summary, open(out_path, "w"), indent=2, default=str)
    print(f"\n  Results saved to: {out_path}")

    if args.save_baseline:
        json.dump(
            summary,
            open("eval_runs/scenario_baseline.json", "w"),
            indent=2,
            default=str,
        )
        print("  Baseline saved to: eval_runs/scenario_baseline.json")


if __name__ == "__main__":
    asyncio.run(main())
