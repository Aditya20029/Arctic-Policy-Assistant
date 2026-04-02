"""50-scenario quality evaluation — captures structured quality metrics per response.

Runs scenarios through the live API, scores each on 8 dimensions,
and produces a summary report identifying systemic patterns.

Usage:
    cd /Users/gyanasai/Desktop/Capstone
    python scripts/eval_50_quality.py [--count 50] [--output eval_runs/quality_50.json]

Requires: running backend on localhost:8000
"""

import argparse
import asyncio
import json
import os
import sys
import time
from datetime import datetime

import httpx

API_BASE = os.getenv("EVAL_API_BASE", "http://localhost:8000")
API_KEY = os.getenv("API_KEY", "")


def _headers():
    h = {"Content-Type": "application/json"}
    if API_KEY:
        h["x-api-key"] = API_KEY
    return h


async def run_scenario(
    client: httpx.AsyncClient, scenario_id: str, text: str, timeout: int = 300
) -> dict:
    """Run a single scenario through parse+confirm and capture quality metrics."""
    t0 = time.time()
    result = {"id": scenario_id, "scenario": text[:120]}

    try:
        # Parse
        r = await client.post(
            f"{API_BASE}/scenario/parse",
            json={"scenario_text": text},
            headers=_headers(),
            timeout=30,
        )
        r.raise_for_status()
        parsed = r.json()
        result["parse_ms"] = parsed.get("parse_ms", 0)
        result["countries"] = parsed.get("countries", [])

        # Confirm
        r2 = await client.post(
            f"{API_BASE}/scenario/confirm",
            json={
                "session_id": parsed["session_id"],
                "countries": parsed["countries"][:3],  # Cap at 3 for speed
                "actions": parsed.get("actions", []),
                "scenario_summary": parsed.get("scenario_summary", ""),
                "use_web": True,
                "include_evidence": False,
                "risk_profile": "balanced",
            },
            headers=_headers(),
            timeout=timeout,
        )

        # Handle async job pattern (new SSE flow returns job_id)
        confirm_data = r2.json()
        if "job_id" in confirm_data and "bluf" not in confirm_data:
            job_id = confirm_data["job_id"]
            # Poll for result
            for _ in range(180):  # 180 * 2.5s = 7.5 min max
                await asyncio.sleep(2.5)
                poll = await client.get(
                    f"{API_BASE}/scenario/jobs/{job_id}/result",
                    headers=_headers(),
                    timeout=10,
                )
                if poll.status_code == 200:
                    data = poll.json()
                    break
                elif poll.status_code == 202:
                    continue
                else:
                    result["error"] = f"Job failed: {poll.status_code}"
                    result["latency_ms"] = round((time.time() - t0) * 1000)
                    return result
            else:
                result["error"] = "timeout waiting for job"
                result["latency_ms"] = round((time.time() - t0) * 1000)
                return result
        else:
            data = confirm_data

        result["latency_ms"] = round((time.time() - t0) * 1000)
        result["status"] = data.get("status", "unknown")

        # Extract quality metrics
        diag = data.get("diagnostics", {})
        risk = data.get("risk", {})
        trust = data.get("trust_summary", {})
        assessments = data.get("assessments", [])
        findings = data.get("key_findings", [])

        # ── Metric 1: Evidence quality ──
        eq = diag.get("evidence_quality", {})
        result["evidence_quality"] = {
            "primary_authority": eq.get("primary_authority_present", False),
            "binding_authority": eq.get("binding_authority_present", False),
            "unique_sources": eq.get("unique_sources", 0),
            "total_chunks": eq.get("total_chunks", 0),
            "tier1a_count": eq.get("authority_mix", {}).get("tier1a", 0),
        }

        # ── Metric 2: Verdict distribution ──
        verdict_counts = {}
        for a in assessments:
            v = a.get("verdict", "?")
            verdict_counts[v] = verdict_counts.get(v, 0) + 1
        result["verdicts"] = verdict_counts
        result["assessment_count"] = len(assessments)
        result["conflict_count"] = verdict_counts.get("CONFLICT", 0)
        result["satisfied_count"] = verdict_counts.get("SATISFIED", 0)
        result["consistent_count"] = verdict_counts.get("CONSISTENT_WITH", 0)
        result["insufficient_count"] = verdict_counts.get("INSUFFICIENT_EVIDENCE", 0)

        # ── Metric 3: Finding label distribution ──
        label_counts = {"LAW": 0, "POLICY": 0, "FACT": 0, "INFERENCE": 0, "GAP": 0}
        for f in findings:
            if isinstance(f, str):
                for label in label_counts:
                    if f.startswith(f"[{label}]"):
                        label_counts[label] += 1
                        break
        result["finding_labels"] = label_counts
        result["finding_count"] = len(findings)
        result["law_finding_count"] = label_counts["LAW"]
        result["gap_count"] = label_counts["GAP"]

        # ── Metric 4: Risk consistency ──
        result["risk_overall"] = risk.get("overall", "?")
        result["risk_score"] = risk.get("overall_score", 0)
        result["risk_raw_score"] = risk.get("raw_overall_score", 0)
        result["risk_calibration_note"] = risk.get("calibration_note", "")
        result["risk_decision"] = risk.get("decision", "?")

        # ── Metric 5: Trust/grounding ──
        result["trust_level"] = trust.get("level", "?")
        result["trust_authority_pct"] = trust.get("authority_pct", 0)
        result["trust_coverage_pct"] = trust.get("coverage_pct", 0)

        # ── Metric 6: Composition mode ──
        result["composition_mode"] = diag.get("composition_mode", "?")
        result["ef_attempted"] = diag.get("evidence_first_attempted", False)
        result["ef_fallback"] = diag.get("evidence_first_fallback", False)

        # ── Metric 7: Claim audit health ──
        result["claim_audit"] = diag.get("claim_audit", "?")
        result["claim_audit_ok"] = "unavailable" not in str(diag.get("claim_audit", ""))
        grounding = {
            "supported": diag.get("claim_grounding_supported", 0),
            "partial": diag.get("claim_grounding_partial", 0),
            "unrelated": diag.get("claim_grounding_unrelated", 0),
            "total": diag.get("claim_grounding_total", 0),
        }
        result["grounding"] = grounding

        # ── Metric 8: Law tag integrity ──
        result["law_downgrades"] = diag.get("law_tag_downgrades", 0)
        result["snippet_failures"] = diag.get("snippet_provenance_failures", [])

        # ── Metric 9: Country attribution ──
        attr = data.get("policy_attribution_summary", [])
        attr_summary = {}
        for a in attr:
            attr_summary[a["country"]] = a["attribution_level"]
        result["attribution"] = attr_summary

        # ── Metric 10: Timing ──
        result["retrieval_ms"] = diag.get("retrieval_ms", 0)
        result["evaluation_ms"] = diag.get("evaluation_ms", 0)
        result["composition_ms"] = diag.get("composition_ms", 0)
        result["total_ms"] = diag.get("total_ms", 0)
        result["cost_usd"] = diag.get("cost", {}).get("total_cost_usd", 0)

    except httpx.TimeoutException:
        result["error"] = "timeout"
        result["latency_ms"] = round((time.time() - t0) * 1000)
    except Exception as e:
        result["error"] = f"{type(e).__name__}: {e}"
        result["latency_ms"] = round((time.time() - t0) * 1000)

    return result


def analyze_results(results: list[dict]) -> dict:
    """Compute aggregate quality patterns from eval results."""
    successful = [r for r in results if "error" not in r]
    failed = [r for r in results if "error" in r]

    if not successful:
        return {"error": "all scenarios failed", "failures": failed}

    n = len(successful)

    # Verdict patterns
    total_conflicts = sum(r.get("conflict_count", 0) for r in successful)
    total_satisfied = sum(r.get("satisfied_count", 0) for r in successful)
    total_consistent = sum(r.get("consistent_count", 0) for r in successful)
    total_insufficient = sum(r.get("insufficient_count", 0) for r in successful)
    total_assessments = sum(r.get("assessment_count", 0) for r in successful)

    # Evidence patterns
    has_primary = sum(
        1 for r in successful if r.get("evidence_quality", {}).get("primary_authority")
    )
    has_binding = sum(
        1 for r in successful if r.get("evidence_quality", {}).get("binding_authority")
    )
    avg_sources = (
        sum(r.get("evidence_quality", {}).get("unique_sources", 0) for r in successful)
        / n
    )

    # Trust
    trust_dist = {}
    for r in successful:
        t = r.get("trust_level", "?")
        trust_dist[t] = trust_dist.get(t, 0) + 1

    # EF success
    ef_attempted = sum(1 for r in successful if r.get("ef_attempted"))
    ef_fallback = sum(1 for r in successful if r.get("ef_fallback"))

    # Claim audit
    audit_ok = sum(1 for r in successful if r.get("claim_audit_ok"))

    # Attribution patterns
    attr_levels = {}
    for r in successful:
        for country, level in r.get("attribution", {}).items():
            if level not in attr_levels:
                attr_levels[level] = 0
            attr_levels[level] += 1

    # Risk distribution
    risk_dist = {}
    for r in successful:
        rl = r.get("risk_overall", "?")
        risk_dist[rl] = risk_dist.get(rl, 0) + 1

    # Law findings
    total_law = sum(r.get("law_finding_count", 0) for r in successful)
    total_gaps = sum(r.get("gap_count", 0) for r in successful)
    total_downgrades = sum(r.get("law_downgrades", 0) for r in successful)

    # Timing
    avg_total_ms = sum(r.get("total_ms", 0) for r in successful) / n
    avg_cost = sum(r.get("cost_usd", 0) for r in successful) / n

    # Worst scenarios (highest conflict/assessment ratio or most errors)
    for r in successful:
        ac = r.get("assessment_count", 1) or 1
        r["_conflict_ratio"] = r.get("conflict_count", 0) / ac

    high_conflict = sorted(
        successful, key=lambda r: r["_conflict_ratio"], reverse=True
    )[:5]
    low_trust = [r for r in successful if r.get("trust_level") in ("Weak", "?")]
    audit_failures = [r for r in successful if not r.get("claim_audit_ok")]

    return {
        "summary": {
            "total_scenarios": len(results),
            "successful": n,
            "failed": len(failed),
            "avg_latency_ms": round(avg_total_ms),
            "avg_cost_usd": round(avg_cost, 4),
        },
        "evidence_quality": {
            "has_primary_authority": f"{has_primary}/{n} ({round(has_primary / n * 100)}%)",
            "has_binding_authority": f"{has_binding}/{n} ({round(has_binding / n * 100)}%)",
            "avg_unique_sources": round(avg_sources, 1),
        },
        "verdict_distribution": {
            "total_assessments": total_assessments,
            "CONFLICT": total_conflicts,
            "SATISFIED": total_satisfied,
            "CONSISTENT_WITH": total_consistent,
            "INSUFFICIENT_EVIDENCE": total_insufficient,
            "conflict_rate": f"{round(total_conflicts / max(1, total_assessments) * 100, 1)}%",
        },
        "finding_quality": {
            "total_law_findings": total_law,
            "total_gaps": total_gaps,
            "law_downgrades": total_downgrades,
        },
        "trust_distribution": trust_dist,
        "risk_distribution": risk_dist,
        "composition": {
            "ef_attempted": f"{ef_attempted}/{n}",
            "ef_fallback": f"{ef_fallback}/{ef_attempted}" if ef_attempted else "0/0",
            "ef_success_rate": f"{round((ef_attempted - ef_fallback) / max(1, ef_attempted) * 100)}%"
            if ef_attempted
            else "N/A",
        },
        "claim_audit": {
            "audit_ok": f"{audit_ok}/{n} ({round(audit_ok / n * 100)}%)",
            "audit_failures": len(audit_failures),
        },
        "attribution_levels": attr_levels,
        "problem_areas": {
            "high_conflict_scenarios": [
                {
                    "id": r["id"],
                    "conflict_ratio": round(r["_conflict_ratio"], 2),
                    "conflicts": r.get("conflict_count", 0),
                }
                for r in high_conflict
            ],
            "low_trust_scenarios": [
                {"id": r["id"], "trust": r.get("trust_level")} for r in low_trust
            ],
            "audit_failure_scenarios": [
                {"id": r["id"], "audit": r.get("claim_audit")} for r in audit_failures
            ],
            "ef_fallback_scenarios": [
                {"id": r["id"]} for r in successful if r.get("ef_fallback")
            ],
            "failed_scenarios": [
                {"id": r["id"], "error": r.get("error")} for r in failed
            ],
        },
    }


async def main():
    parser = argparse.ArgumentParser(description="50-scenario quality eval")
    parser.add_argument(
        "--count", type=int, default=50, help="Number of scenarios to run"
    )
    parser.add_argument("--concurrency", type=int, default=2, help="Parallel scenarios")
    parser.add_argument(
        "--timeout", type=int, default=300, help="Per-scenario timeout (seconds)"
    )
    parser.add_argument("--output", default=None, help="Output file path")
    parser.add_argument(
        "--scenarios", default="scripts/eval_100_scenarios.json", help="Scenario file"
    )
    args = parser.parse_args()

    # Load scenarios
    with open(args.scenarios) as f:
        scenarios = json.load(f)
    scenarios = scenarios[: args.count]
    print(
        f"Running {len(scenarios)} scenarios (concurrency={args.concurrency}, timeout={args.timeout}s)"
    )

    # Verify backend is up
    async with httpx.AsyncClient() as check:
        try:
            r = await check.get(f"{API_BASE}/health", timeout=5)
            health = r.json()
            print(
                f"Backend: {health.get('status')} | Sources: {health.get('curated_sources', '?')} | Chunks: {health.get('curated_chunks', '?')}"
            )
        except Exception as e:
            print(f"ERROR: Backend not reachable at {API_BASE}: {e}")
            sys.exit(1)

    results = []
    semaphore = asyncio.Semaphore(args.concurrency)

    async def run_with_semaphore(client, sid, text):
        async with semaphore:
            return await run_scenario(client, sid, text, timeout=args.timeout)

    async with httpx.AsyncClient(
        timeout=httpx.Timeout(args.timeout + 30, connect=10)
    ) as client:
        tasks = [run_with_semaphore(client, s["id"], s["scenario"]) for s in scenarios]

        for i, coro in enumerate(asyncio.as_completed(tasks)):
            result = await coro
            results.append(result)
            status = "OK" if "error" not in result else f"FAIL: {result['error'][:50]}"
            latency = result.get("latency_ms", 0)
            print(
                f"  [{i + 1}/{len(scenarios)}] {result['id']}: {status} ({latency}ms)"
            )

    # Analyze
    analysis = analyze_results(results)

    # Output
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    output_path = args.output or f"eval_runs/quality_{ts}.json"
    os.makedirs(os.path.dirname(output_path), exist_ok=True)

    output = {
        "timestamp": ts,
        "config": {
            "count": len(scenarios),
            "concurrency": args.concurrency,
            "timeout": args.timeout,
            "api_base": API_BASE,
        },
        "analysis": analysis,
        "results": results,
    }

    with open(output_path, "w") as f:
        json.dump(output, f, indent=2, default=str)

    # Print summary
    print(f"\n{'=' * 60}")
    print(f"QUALITY EVAL REPORT — {len(scenarios)} scenarios")
    print(f"{'=' * 60}")
    print(json.dumps(analysis, indent=2, default=str))
    print(f"\nFull results saved to: {output_path}")


if __name__ == "__main__":
    asyncio.run(main())
