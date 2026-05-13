#!/usr/bin/env python3
"""15-query deep quality evaluation — detailed per-query analysis.

Picks 15 diverse high-value queries from golden_queries.jsonl,
runs each through /chat, and produces a detailed quality report
checking every pipeline component.

Usage:
    python scripts/eval_15_deep.py [--url http://localhost:8000]
"""

import asyncio
import json
import time
import argparse
from pathlib import Path

import httpx

# 15 high-value queries — mix of legal, factual, comparison, analytical
QUERIES = [
    # Legal provision (treaty text needed)
    {
        "id": "GQ-01",
        "query": "What are the legal requirements for vessels transiting the Northern Sea Route under Russian federal law?",
        "type": "legal_provision",
        "expected": ["Northern Sea Route", "transit", "authorization"],
        "countries": ["Russia"],
    },
    {
        "id": "GQ-05",
        "query": "What does UNCLOS Article 234 say about ice-covered areas and coastal state jurisdiction?",
        "type": "legal_provision",
        "expected": ["Article 234", "ice-covered", "pollution"],
        "countries": [],
    },
    {
        "id": "GQ-03",
        "query": "What are the key provisions of the Svalbard Treaty regarding sovereignty and resource access?",
        "type": "legal_provision",
        "expected": ["Svalbard", "sovereignty", "equal rights"],
        "countries": ["Norway"],
    },
    # Factual (concrete data needed)
    {
        "id": "GQ-09",
        "query": "What military bases has Russia established or upgraded in the Arctic since 2014?",
        "type": "factual",
        "expected": ["military", "base", "Northern Fleet"],
        "countries": ["Russia"],
    },
    {
        "id": "GQ-11",
        "query": "What are the main shipping routes through the Arctic and their current traffic volumes?",
        "type": "factual",
        "expected": ["Northern Sea Route", "Northwest Passage", "shipping"],
        "countries": [],
    },
    {
        "id": "GQ-10",
        "query": "What is Denmark's continental shelf claim in the Arctic and when was it submitted?",
        "type": "factual",
        "expected": ["continental shelf", "CLCS", "North Pole"],
        "countries": ["Denmark"],
    },
    # Comparison (balance needed)
    {
        "id": "GQ-15",
        "query": "How do Russia and the United States differ in their positions on freedom of navigation in the Arctic?",
        "type": "comparison",
        "expected": ["freedom of navigation", "Northern Sea Route", "UNCLOS"],
        "countries": ["Russia", "US"],
    },
    {
        "id": "GQ-18",
        "query": "Compare Canada and Russia's positions on Arctic sovereignty and internal waters claims",
        "type": "comparison",
        "expected": [
            "internal waters",
            "sovereignty",
            "Northwest Passage",
            "Northern Sea Route",
        ],
        "countries": ["Canada", "Russia"],
    },
    {
        "id": "GQ-20",
        "query": "Compare China and Russia's Arctic cooperation agreements and strategic interests",
        "type": "comparison",
        "expected": ["Polar Silk Road", "cooperation", "LNG"],
        "countries": ["China", "Russia"],
    },
    # Analytical (depth needed)
    {
        "id": "GQ-23",
        "query": "How has Russia's invasion of Ukraine in 2022 affected Arctic cooperation and governance?",
        "type": "analytical",
        "expected": ["Arctic Council", "cooperation", "suspension", "2022"],
        "countries": [],
    },
    {
        "id": "GQ-25",
        "query": "What are the security risks of increased Arctic militarization by Russia?",
        "type": "analytical",
        "expected": ["military", "security", "escalation", "Northern Fleet"],
        "countries": ["Russia"],
    },
    {
        "id": "GQ-27",
        "query": "What are the implications of NATO expansion to Finland and Sweden for Arctic defense?",
        "type": "analytical",
        "expected": ["NATO", "Finland", "Sweden", "defense"],
        "countries": [],
    },
    # Edge cases (thin coverage expected)
    {
        "id": "GQ-29",
        "query": "What role do indigenous peoples play in Arctic governance and what are their legal rights?",
        "type": "analytical",
        "expected": ["indigenous", "Inuit", "Sami", "rights"],
        "countries": [],
    },
    {
        "id": "GQ-30",
        "query": "What is the current status of the Agreement to Prevent Unregulated High Seas Fisheries in the Central Arctic Ocean?",
        "type": "legal_provision",
        "expected": ["fisheries", "central Arctic", "moratorium"],
        "countries": [],
    },
    {
        "id": "GQ-22",
        "query": "What are the strategic implications of China's growing Arctic presence for NATO allies?",
        "type": "analytical",
        "expected": ["China", "near-Arctic", "strategic"],
        "countries": [],
    },
]


def grade_answer(result: dict, query: dict) -> dict:
    """Grade a single answer on multiple dimensions."""
    answer = result.get("answer", "")
    status = result.get("status", "unknown")
    citations = result.get("citations", [])
    diag = result.get("diagnostics", {})
    cd = result.get("confidence_decomposition") or {}
    freshness = result.get("source_freshness") or {}
    balance = result.get("comparison_balance") or {}

    grades = {}

    # 1. Status check
    grades["status"] = "PASS" if status == "ok" else f"FAIL ({status})"

    # 2. Citation count
    cite_count = len(citations)
    grades["citations"] = (
        f"PASS ({cite_count})" if cite_count >= 2 else f"WEAK ({cite_count})"
    )

    # 3. Answer length
    ans_len = len(answer)
    if ans_len >= 400:
        grades["length"] = f"PASS ({ans_len})"
    elif ans_len >= 200:
        grades["length"] = f"OK ({ans_len})"
    else:
        grades["length"] = f"SHORT ({ans_len})"

    # 4. Expected content coverage
    answer_lower = answer.lower()
    expected = query.get("expected", [])
    found = [e for e in expected if e.lower() in answer_lower]
    coverage = len(found) / len(expected) if expected else 1.0
    if coverage >= 0.7:
        grades["coverage"] = f"PASS ({len(found)}/{len(expected)})"
    elif coverage >= 0.4:
        grades["coverage"] = (
            f"PARTIAL ({len(found)}/{len(expected)} — missing: {[e for e in expected if e not in found]})"
        )
    else:
        grades["coverage"] = (
            f"FAIL ({len(found)}/{len(expected)} — missing: {[e for e in expected if e not in found]})"
        )

    # 5. Retrieval quality
    rq = diag.get("retrieval_quality", {})
    ndcg = rq.get("ndcg_10")
    auth_density = rq.get("authority_density")
    if ndcg is not None and ndcg >= 0.5:
        grades["retrieval"] = f"PASS (nDCG={ndcg:.3f}, auth={auth_density})"
    elif ndcg is not None:
        grades["retrieval"] = f"WEAK (nDCG={ndcg:.3f}, auth={auth_density})"
    else:
        grades["retrieval"] = "NO_DATA"

    # 6. Confidence
    composite = cd.get("composite")
    weakest = cd.get("weakest_dimension")
    if composite is not None and composite >= 0.6:
        grades["confidence"] = f"PASS ({composite:.0%}, weakest={weakest})"
    elif composite is not None:
        grades["confidence"] = f"LOW ({composite:.0%}, weakest={weakest})"
    else:
        grades["confidence"] = "NO_DATA"

    # 7. Freshness
    fpct = freshness.get("freshness_pct")
    if fpct is not None and fpct >= 50:
        grades["freshness"] = f"PASS ({fpct}%)"
    elif fpct is not None:
        grades["freshness"] = f"STALE ({fpct}%)"
    else:
        grades["freshness"] = "NO_DATA"

    # 8. Verification
    verified = result.get("verified")
    vw = result.get("verifier_warnings", [])
    if verified is True:
        grades["verified"] = "PASS"
    elif verified is False:
        grades["verified"] = f"FAIL ({len(vw)} warnings)"
    else:
        grades["verified"] = "SKIPPED"

    # 9. Comparison balance (only for comparison queries)
    if query.get("type") == "comparison":
        if balance.get("balanced") is True:
            grades["balance"] = "PASS"
        elif balance.get("balanced") is False:
            grades["balance"] = f"FAIL ({balance.get('issues', [])})"
        else:
            grades["balance"] = "NO_DATA"

    # 10. Auto web fallback
    auto_web = diag.get("auto_web_fallback")
    if auto_web:
        grades["auto_web"] = f"TRIGGERED (+{diag.get('auto_web_chunks', 0)} chunks)"

    # 11. Chunk quality
    quality_removed = diag.get("chunk_quality_removed")
    if quality_removed:
        grades["chunk_filter"] = f"REMOVED {quality_removed}"

    # 12. Legal anchor gate
    lag = diag.get("legal_anchor_gate", {})
    if lag:
        grades["legal_anchor"] = (
            f"{'PASS' if lag.get('sufficient') else 'INSUFFICIENT'} (anchors={lag.get('anchor_count', 0)})"
        )

    # Overall score
    pass_count = sum(
        1 for v in grades.values() if isinstance(v, str) and v.startswith("PASS")
    )
    total_scored = sum(
        1
        for v in grades.values()
        if isinstance(v, str) and not v.startswith("NO_DATA") and v != "SKIPPED"
    )
    overall = round(pass_count / total_scored * 10, 1) if total_scored > 0 else 0

    return {
        "grades": grades,
        "overall_score": overall,
        "pass_count": pass_count,
        "total_scored": total_scored,
    }


async def run_query(client: httpx.AsyncClient, query: dict, url: str) -> dict:
    """Run a single query and capture full response."""
    t0 = time.time()
    try:
        resp = await client.post(
            f"{url}/chat",
            json={
                "question": query["query"],
                "use_web": False,
                "country_filter": query.get("countries") or None,
            },
            timeout=90.0,
        )
        elapsed = time.time() - t0
        if resp.status_code != 200:
            return {
                "query": query,
                "status": "error",
                "error": f"HTTP {resp.status_code}",
                "latency_s": round(elapsed, 1),
            }
        data = resp.json()
        data["latency_s"] = round(elapsed, 1)
        return {"query": query, **data}
    except Exception as e:
        return {
            "query": query,
            "status": "error",
            "error": str(e)[:200],
            "latency_s": round(time.time() - t0, 1),
        }


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://localhost:8000")
    args = parser.parse_args()

    print("=== 15-Query Deep Quality Evaluation ===")
    print(f"URL: {args.url}")
    print()

    results = []
    async with httpx.AsyncClient() as client:
        for i, q in enumerate(QUERIES):
            print(f"[{i + 1}/15] {q['id']} ({q['type']}): {q['query'][:60]}...")
            r = await run_query(client, q, args.url)
            grading = grade_answer(r, q)
            r["grading"] = grading

            status = r.get("status", "?")
            score = grading["overall_score"]
            icon = (
                "A"
                if score >= 8
                else ("B" if score >= 6 else ("C" if score >= 4 else "D"))
            )
            print(
                f"  → {icon} ({score}/10)  status={status}  cite={len(r.get('citations', []))}  {r.get('latency_s', '?')}s"
            )

            for k, v in grading["grades"].items():
                if not v.startswith("PASS") and v not in ("NO_DATA", "SKIPPED"):
                    print(f"     ! {k}: {v}")
            print()
            results.append(r)

    # Summary
    scores = [r["grading"]["overall_score"] for r in results]
    ok_count = sum(1 for r in results if r.get("status") == "ok")
    avg_score = sum(scores) / len(scores) if scores else 0

    grade_dist = {"A": 0, "B": 0, "C": 0, "D": 0}
    for s in scores:
        if s >= 8:
            grade_dist["A"] += 1
        elif s >= 6:
            grade_dist["B"] += 1
        elif s >= 4:
            grade_dist["C"] += 1
        else:
            grade_dist["D"] += 1

    print(f"{'=' * 60}")
    print(f"SUMMARY: {ok_count}/15 ok  avg score={avg_score:.1f}/10")
    print(
        f"Grade distribution: {grade_dist['A']}A {grade_dist['B']}B {grade_dist['C']}C {grade_dist['D']}D"
    )
    print()

    # Per-type breakdown
    by_type = {}
    for r in results:
        t = r["query"]["type"]
        by_type.setdefault(t, []).append(r["grading"]["overall_score"])
    print("BY TYPE:")
    for t, ss in sorted(by_type.items()):
        avg = sum(ss) / len(ss)
        print(f"  {t:18s}  avg={avg:.1f}/10  scores={ss}")

    # Weakest dimensions
    weak_counts = {}
    for r in results:
        for k, v in r["grading"]["grades"].items():
            if isinstance(v, str) and (
                v.startswith("FAIL")
                or v.startswith("WEAK")
                or v.startswith("SHORT")
                or v.startswith("LOW")
                or v.startswith("STALE")
                or v.startswith("INSUFFICIENT")
            ):
                weak_counts[k] = weak_counts.get(k, 0) + 1
    if weak_counts:
        print()
        print("WEAKEST DIMENSIONS:")
        for k, c in sorted(weak_counts.items(), key=lambda x: -x[1]):
            print(f"  {k:18s}  {c} failures")

    # Save
    out = Path("eval_runs")
    out.mkdir(exist_ok=True)
    ts = time.strftime("%Y%m%d_%H%M%S")
    d = out / f"deep15_{ts}"
    d.mkdir(exist_ok=True)
    (d / "results.json").write_text(json.dumps(results, indent=2, default=str))
    print(f"\nSaved: {d}/")


if __name__ == "__main__":
    asyncio.run(main())
