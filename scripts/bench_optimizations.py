"""
Quick benchmark: run 6 scenario queries against the local server
and report objective gate + concurrency diagnostics.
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
        "id": "Q2-SVALBARD",
        "scenario_text": "Norway enforces its fisheries protection zone around Svalbard by arresting a Russian fishing vessel operating without a Norwegian license. Russia protests, claiming equal rights under the Svalbard Treaty.",
    },
    {
        "id": "Q3-NSR",
        "scenario_text": "A Chinese commercial shipping company sends a cargo vessel through the Northern Sea Route without requesting Russian permits, claiming it is an international strait. Russia scrambles naval assets to intercept.",
    },
    {
        "id": "Q4-NATO",
        "scenario_text": "NATO conducts its largest Arctic military exercise in history, with 30,000 troops from 15 nations practicing cold-weather operations in northern Norway and Finland, 50 miles from the Russian border.",
    },
    {
        "id": "Q5-MINING-SAMI",
        "scenario_text": "Sweden approves a major rare earth mining operation in Sami reindeer herding territory in the Arctic region. The EU supports the mine as critical for green transition minerals.",
    },
    {
        "id": "Q6-ICEBREAKER",
        "scenario_text": "The US commissions three new heavy polar icebreakers and deploys the first to patrol Arctic shipping lanes year-round. Russia responds by increasing Northern Fleet patrols along the Northern Sea Route.",
    },
]


def run_query(q: dict) -> dict:
    """Run a single scenario query and return summary."""
    qid = q["id"]
    print(f"\n{'=' * 60}")
    print(f"  {qid}: {q['scenario_text'][:80]}...")
    print(f"{'=' * 60}")
    t0 = time.time()
    try:
        resp = requests.post(
            f"{BASE}/scenario/analyze",
            json={"scenario_text": q["scenario_text"], "use_web": True},
            timeout=300,
        )
        elapsed = time.time() - t0
        if resp.status_code != 200:
            print(f"  ❌ HTTP {resp.status_code}: {resp.text[:200]}")
            return {
                "id": qid,
                "status": "error",
                "http_status": resp.status_code,
                "elapsed_s": round(elapsed, 1),
            }

        data = resp.json()
        diag = data.get("diagnostics", {})
        gate = diag.get("objective_gate", {})
        status = data.get("status", "?")

        summary = {
            "id": qid,
            "status": status,
            "elapsed_s": round(elapsed, 1),
            "total_ms": diag.get("total_ms"),
            # Objective gate
            "obj_before": gate.get("objectives_before"),
            "obj_after": gate.get("objectives_after"),
            "threshold_base": gate.get("threshold_base"),
            "threshold_effective": gate.get("threshold_effective"),
            "rrf_nonzero": gate.get("rrf_nonzero_count"),
            "obj_per_country": gate.get("objectives_per_country_after_gate"),
            # Batching
            "batches_created": diag.get("objective_batches_created"),
            # Concurrency
            "concurrency_start": diag.get("eval_concurrency_start"),
            "concurrency_end": diag.get("eval_concurrency_end"),
            "eval_429_count": diag.get("eval_429_count"),
            "rollback_activated": diag.get("eval_rollback_activated"),
            # Quality
            "assessments_total": diag.get("assessments_total"),
            "assessments_relevant": diag.get("assessments_relevant"),
            "violations": diag.get("violations_count"),
            "conflicts": diag.get("conflicts_count"),
            "risk_level": diag.get("risk_level"),
            "eval_timeouts": diag.get("eval_timeouts"),
        }

        print(f"  ✅ {status} in {elapsed:.1f}s ({diag.get('total_ms')}ms)")
        print(
            f"  Objective gate: {gate.get('objectives_before')}→{gate.get('objectives_after')} "
            f"(threshold={gate.get('threshold_effective')}, cap={gate.get('obj_cap')})"
        )
        print(f"  RRF nonzero: {gate.get('rrf_nonzero_count')}")
        print(
            f"  Objectives/country after gate: {gate.get('objectives_per_country_after_gate')}"
        )
        print(f"  Batches: {diag.get('objective_batches_created')}")
        print(
            f"  Concurrency: {diag.get('eval_concurrency_start')}→{diag.get('eval_concurrency_end')} "
            f"(429s={diag.get('eval_429_count')}, rollback={diag.get('eval_rollback_activated')})"
        )
        print(
            f"  Assessments: {diag.get('assessments_total')} total, "
            f"{diag.get('assessments_relevant')} relevant, "
            f"{diag.get('violations_count')} violations, "
            f"{diag.get('eval_timeouts')} timeouts"
        )
        print(f"  Risk: {diag.get('risk_level')} ({diag.get('risk_score')})")

        return summary

    except requests.exceptions.Timeout:
        elapsed = time.time() - t0
        print(f"  ❌ TIMEOUT after {elapsed:.1f}s")
        return {"id": qid, "status": "timeout", "elapsed_s": round(elapsed, 1)}
    except Exception as e:
        elapsed = time.time() - t0
        print(f"  ❌ {type(e).__name__}: {e}")
        return {
            "id": qid,
            "status": "error",
            "error": str(e),
            "elapsed_s": round(elapsed, 1),
        }


def main():
    # Health check
    try:
        r = requests.get(f"{BASE}/health", timeout=5)
        print(f"Server health: {r.status_code}")
    except Exception as e:
        print(f"Server not reachable: {e}")
        sys.exit(1)

    results = []
    for q in QUERIES:
        results.append(run_query(q))

    # Summary table
    print(f"\n\n{'=' * 80}")
    print("SUMMARY")
    print(f"{'=' * 80}")
    print(
        f"{'ID':<18} {'Status':<8} {'Time':>6} {'Obj B→A':>10} {'Batches':>8} "
        f"{'Conc':>6} {'429s':>5} {'Assess':>7} {'Viols':>6} {'Risk':<10}"
    )
    print("-" * 80)
    for r in results:
        obj_ba = f"{r.get('obj_before', '?')}→{r.get('obj_after', '?')}"
        conc = f"{r.get('concurrency_start', '?')}→{r.get('concurrency_end', '?')}"
        print(
            f"{r['id']:<18} {r['status']:<8} {r.get('elapsed_s', '?'):>5}s {obj_ba:>10} "
            f"{r.get('batches_created', '?'):>8} {conc:>6} {r.get('eval_429_count', '?'):>5} "
            f"{r.get('assessments_total', '?'):>7} {r.get('violations', '?'):>6} {r.get('risk_level', '?'):<10}"
        )

    # Save full results
    with open("scripts/optimization_benchmark_results.json", "w") as f:
        json.dump(results, f, indent=2)
    print("\nFull results saved to scripts/optimization_benchmark_results.json")


if __name__ == "__main__":
    main()
