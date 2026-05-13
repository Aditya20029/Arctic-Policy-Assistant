"""15-query quality evaluation across all domains with quality scoring.

Picks 15 queries from the 200-query set covering different domains and
complexity levels. Runs with concurrency 1 to avoid rate limits, with
the full deterministic quality scorer on each result.

Usage:
    python scripts/eval_15_quality.py [--output eval_runs/eval_15.json]
"""

import argparse
import asyncio
import json
import os
import sys
import time
from datetime import datetime

import httpx

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from scripts.quality_scorer import score_deterministic

API_BASE = os.getenv("EVAL_API_BASE", "http://localhost:8000")
API_KEY = os.getenv("API_KEY", "")

# 15 queries: 1-2 per domain, spanning easy/medium/hard
QUERIES = [
    # Maritime (Q1, Q4)
    {
        "id": "Q01",
        "domain": "Maritime",
        "text": "Russia sends military icebreakers through the Northern Sea Route near Norwegian waters, claiming sovereign transit rights under Russian domestic law. What U.S. and Norway government agencies' objectives would be satisfied by this action, and which would not?",
    },
    {
        "id": "Q04",
        "domain": "Maritime",
        "text": "Russia announces new mandatory pilotage rules for foreign vessels transiting the Northern Sea Route. What U.S. and Norway agencies' objectives would be advanced or undermined by this policy?",
    },
    # Fisheries (Q21, Q31)
    {
        "id": "Q21",
        "domain": "Fisheries",
        "text": "Norway detains a Spanish fishing vessel in the Svalbard fisheries protection zone for allegedly violating catch quotas. What U.S. and Norway agencies' objectives would be satisfied by this action, and which would not?",
    },
    {
        "id": "Q31",
        "domain": "Fisheries",
        "text": "A multinational dispute emerges over snow crab harvesting rights on the Arctic seabed near Svalbard. What U.S. and Norway agencies' objectives would this satisfy or conflict with?",
    },
    # Research (Q41)
    {
        "id": "Q41",
        "domain": "Research",
        "text": "China establishes a new polar research station in Svalbard and begins dual-use oceanographic and seabed mapping surveys near Norway's continental shelf claim area. What U.S. and Norway agencies' objectives would be satisfied by this action, and which would not?",
    },
    # Infrastructure (Q61)
    {
        "id": "Q61",
        "domain": "Infrastructure",
        "text": "A subsea communications cable in the Norwegian Arctic is damaged under suspicious circumstances. What U.S. and Norway agencies' objectives would be satisfied or not by a strong attribution and response effort?",
    },
    # Indigenous (Q82)
    {
        "id": "Q82",
        "domain": "Indigenous",
        "text": "Russia launches a media campaign targeting Arctic Indigenous communities to oppose NATO activity. What U.S. and Norway agencies' objectives would be satisfied or not by counter-messaging?",
    },
    # Military (Q101, Q110)
    {
        "id": "Q101",
        "domain": "Military",
        "text": "Russia holds a large-scale Arctic military exercise near NATO territory with bombers, submarines, and missile drills. What U.S. and Norway agencies' objectives would be satisfied or not by a visible allied response?",
    },
    {
        "id": "Q110",
        "domain": "Military",
        "text": "Norway conducts a snap-readiness exercise around Svalbard after ambiguous foreign vessel activity. What U.S. and Norway agencies' objectives would be satisfied or not?",
    },
    # Legal (Q125, Q140)
    {
        "id": "Q125",
        "domain": "Legal",
        "text": "Russia invokes domestic law to regulate foreign state vessels in Arctic waters beyond what others accept under international law. What U.S. and Norway agencies' objectives would be satisfied or not by challenging this?",
    },
    {
        "id": "Q140",
        "domain": "Legal",
        "text": "A treaty interpretation dispute emerges over equal access rights versus sovereign regulatory power in Arctic territories. What U.S. and Norway agencies' objectives would align or conflict?",
    },
    # Environmental (Q141)
    {
        "id": "Q141",
        "domain": "Environmental",
        "text": "An oil spill occurs in Arctic waters near overlapping areas of strategic and ecological sensitivity. What U.S. and Norway agencies' objectives would be satisfied or not by a major multinational cleanup response?",
    },
    # Sanctions (Q168)
    {
        "id": "Q168",
        "domain": "Sanctions",
        "text": "A Russian shipping company reflags vessels through third countries to continue Arctic trade. What U.S. and Norway agencies' objectives would be advanced or undermined by aggressive enforcement?",
    },
    # Gray Zone (Q187, Q200)
    {
        "id": "Q187",
        "domain": "Gray Zone",
        "text": "Russia combines legal claims, coast guard activity, and information operations to normalize expanded control over Arctic waters. What U.S. and Norway agencies' objectives would be advanced or undermined by direct challenge?",
    },
    {
        "id": "Q200",
        "domain": "Gray Zone",
        "text": "An Arctic crisis involves simultaneous maritime access disputes, dual-use research activity, cyber disruption, sanctions evasion, and Indigenous information operations. What U.S. and Norway agencies' objectives would be satisfied by a coordinated response, and what agencies' objectives would not?",
    },
]


def _headers():
    h = {"Content-Type": "application/json"}
    if API_KEY:
        h["x-api-key"] = API_KEY
    return h


async def run_query(client: httpx.AsyncClient, q: dict) -> dict:
    t0 = time.time()
    result = {"id": q["id"], "domain": q["domain"], "query": q["text"][:100]}

    try:
        r = await client.post(
            f"{API_BASE}/scenario/parse",
            json={"scenario_text": q["text"]},
            headers=_headers(),
            timeout=30,
        )
        r.raise_for_status()
        parsed = r.json()

        r2 = await client.post(
            f"{API_BASE}/scenario/confirm",
            json={
                "session_id": parsed["session_id"],
                "countries": parsed["countries"][:3],
                "actions": parsed.get("actions", []),
                "scenario_summary": parsed.get("scenario_summary", ""),
                "use_web": True,
                "risk_profile": "balanced",
            },
            headers=_headers(),
            timeout=300,
        )

        data = r2.json()
        if "job_id" in data and "bluf" not in data:
            job_id = data["job_id"]
            for _ in range(180):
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
                    return result
            else:
                result["error"] = "timeout"
                return result

        result["latency_s"] = round(time.time() - t0, 1)

        # Quality score
        det = score_deterministic(data)
        result["quality"] = det.to_dict()

        # Key diagnostics
        diag = data.get("diagnostics", {})
        eq = diag.get("evidence_quality", {})
        mix = eq.get("authority_mix", {})
        comp = {
            "mode": diag.get("composition_mode", "?"),
            "ef_active": diag.get("evidence_first_active", False),
            "ef_fallback": diag.get("evidence_first_fallback", False),
        }
        g = {
            "supported": diag.get("claim_grounding_supported", 0),
            "partial": diag.get("claim_grounding_partial", 0),
            "unrelated": diag.get("claim_grounding_unrelated", 0),
            "total": diag.get("claim_grounding_total", 0),
        }

        result["evidence"] = {
            "chunks": eq.get("total_chunks", 0),
            "sources": eq.get("unique_sources", 0),
            "tier1": mix.get("tier1", 0),
            "tier1a": mix.get("tier1a", 0),
        }
        result["composition"] = comp
        result["grounding"] = g
        result["risk"] = data.get("risk", {}).get("overall", "?")
        result["risk_score"] = data.get("risk", {}).get("overall_score", 0)
        result["conflicts"] = diag.get("conflicts_count", 0)
        result["assessments"] = diag.get("assessments_total", 0)
        result["claim_audit"] = diag.get("claim_audit", "?")
        result["re_search"] = diag.get("re_search", False)
        result["countries"] = diag.get("countries", [])
        result["cost"] = diag.get("cost", {}).get("total_cost_usd", 0)
        result["bluf_preview"] = data.get("bluf", "")[:150]

        # Russia objective check
        assessments = data.get("assessments", [])
        russia_real = [
            a
            for a in assessments
            if a.get("country") == "Russia" and "FLOOR" not in a.get("objective_id", "")
        ]
        result["russia_real_objectives"] = len(russia_real)

        # Law findings
        findings = data.get("key_findings", [])
        result["law_findings"] = sum(
            1 for f in findings if isinstance(f, str) and f.startswith("[LAW]")
        )

    except Exception as e:
        result["error"] = f"{type(e).__name__}: {str(e)[:100]}"
        result["latency_s"] = round(time.time() - t0, 1)

    return result


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", default="eval_runs/eval_15.json")
    args = parser.parse_args()

    os.makedirs(os.path.dirname(args.output), exist_ok=True)

    print("Running 15 quality queries (sequential)...")
    print(f"API: {API_BASE}\n")

    results = []
    async with httpx.AsyncClient() as client:
        for q in QUERIES:
            print(f"  {q['id']} ({q['domain']})...", end=" ", flush=True)
            r = await run_query(client, q)
            status = "OK" if "error" not in r else f"FAIL: {r['error'][:40]}"
            qual = r.get("quality", {}).get("overall", "?")
            grade = r.get("quality", {}).get("grade", "?")
            print(
                f"{status} | {r.get('latency_s', '?')}s | Quality: {qual}/10 ({grade})"
            )
            results.append(r)

    # Save
    with open(args.output, "w") as f:
        json.dump(
            {"timestamp": datetime.now().isoformat(), "results": results},
            f,
            indent=2,
            default=str,
        )

    # Summary
    successful = [r for r in results if "error" not in r]
    print(f"\n{'=' * 90}")
    print(f"RESULTS: {len(successful)}/{len(results)} succeeded")
    print(f"{'=' * 90}")
    print(
        f"{'ID':<6} {'Domain':<15} {'Qual':>5} {'Grade':>5} {'EF':>4} {'Grnd%':>6} {'LAW':>4} {'RU':>3} {'Risk':>6} {'Audit':>12} {'Time':>5}"
    )
    print(f"{'─' * 90}")

    for r in successful:
        q = r.get("quality", {})
        g = r.get("grounding", {})
        gt = g.get("total", 0)
        gs = g.get("supported", 0) + g.get("partial", 0)
        gr = f"{gs / gt * 100:.0f}%" if gt > 0 else "N/A"
        ef = (
            "Y"
            if (
                isinstance(r.get("composition", {}).get("ef_active"), list)
                or r.get("composition", {}).get("ef_active") is True
            )
            and not r.get("composition", {}).get("ef_fallback")
            else "N"
        )
        print(
            f"{r['id']:<6} {r['domain']:<15} {q.get('overall', 0):>5.1f} {q.get('grade', '?'):>5} {ef:>4} {gr:>6} {r.get('law_findings', 0):>4} {r.get('russia_real_objectives', 0):>3} {r.get('risk', '?'):>6} {str(r.get('claim_audit', '?'))[:12]:>12} {r.get('latency_s', 0):>5.0f}s"
        )

    # Aggregates
    if successful:
        avg_qual = sum(
            r.get("quality", {}).get("overall", 0) for r in successful
        ) / len(successful)
        avg_lat = sum(r.get("latency_s", 0) for r in successful) / len(successful)
        total_cost = sum(r.get("cost", 0) for r in successful)
        ef_count = sum(
            1
            for r in successful
            if (
                isinstance(r.get("composition", {}).get("ef_active"), list)
                or r.get("composition", {}).get("ef_active") is True
            )
            and not r.get("composition", {}).get("ef_fallback")
        )
        law_count = sum(r.get("law_findings", 0) for r in successful)
        ru_count = sum(r.get("russia_real_objectives", 0) for r in successful)

        print(f"\n{'─' * 90}")
        print(
            f"Average quality: {avg_qual:.1f}/10 | EF active: {ef_count}/{len(successful)} | LAW findings: {law_count} | Russia objectives: {ru_count}"
        )
        print(f"Average latency: {avg_lat:.0f}s | Total cost: ${total_cost:.3f}")

        # Grade distribution
        grades = {}
        for r in successful:
            g = r.get("quality", {}).get("grade", "?")
            grades[g] = grades.get(g, 0) + 1
        print(f"Grade distribution: {dict(sorted(grades.items()))}")


if __name__ == "__main__":
    asyncio.run(main())
