#!/usr/bin/env python3
"""50-query quality evaluation — runs 25+25 in parallel batches.

Tests across 10 domains × 5 query types to find quality patterns.
Uses /chat endpoint for speed (~8-15s per query vs 30-60s for /scenario).

Usage:
    python scripts/eval_50_chat_quality.py [--url http://localhost:8000] [--concurrency 5]
"""

import asyncio
import json
import time
import argparse
from pathlib import Path

import httpx

# ── 50 Test Queries ──────────────────────────────────────────────────
# 10 domains × 5 difficulty levels

QUERIES = [
    # ── 1. MARITIME / NAVIGATION (5) ──
    {
        "id": "MAR-01",
        "domain": "maritime",
        "type": "straightforward",
        "question": "What are Russia's requirements for vessels transiting the Northern Sea Route?",
    },
    {
        "id": "MAR-02",
        "domain": "maritime",
        "type": "legal",
        "question": "Does Russia's mandatory permit requirement for NSR transit comply with UNCLOS Article 234?",
    },
    {
        "id": "MAR-03",
        "domain": "maritime",
        "type": "comparative",
        "question": "How do Canada's and Russia's positions on Arctic shipping routes differ?",
    },
    {
        "id": "MAR-04",
        "domain": "maritime",
        "type": "analytical",
        "question": "What are the implications of increased Arctic shipping for freedom of navigation?",
    },
    {
        "id": "MAR-05",
        "domain": "maritime",
        "type": "edge_case",
        "question": "Can China claim transit rights through the Northwest Passage as a near-Arctic state?",
    },
    # ── 2. SOVEREIGNTY / TERRITORIAL (5) ──
    {
        "id": "SOV-01",
        "domain": "sovereignty",
        "type": "straightforward",
        "question": "What is the current status of continental shelf claims in the Arctic?",
    },
    {
        "id": "SOV-02",
        "domain": "sovereignty",
        "type": "legal",
        "question": "What does UNCLOS Article 76 say about continental shelf extensions beyond 200 nautical miles?",
    },
    {
        "id": "SOV-03",
        "domain": "sovereignty",
        "type": "comparative",
        "question": "How do Russia's and Denmark's overlapping continental shelf claims over the Lomonosov Ridge compare?",
    },
    {
        "id": "SOV-04",
        "domain": "sovereignty",
        "type": "analytical",
        "question": "What are the strategic implications of Russia's extended continental shelf claim in the Arctic?",
    },
    {
        "id": "SOV-05",
        "domain": "sovereignty",
        "type": "edge_case",
        "question": "Does Hans Island have any significance for Arctic sovereignty disputes?",
    },
    # ── 3. MILITARY / DEFENSE (5) ──
    {
        "id": "MIL-01",
        "domain": "military",
        "type": "straightforward",
        "question": "What military capabilities has Russia deployed in the Arctic region?",
    },
    {
        "id": "MIL-02",
        "domain": "military",
        "type": "legal",
        "question": "What are the legal constraints on military operations in Arctic international waters?",
    },
    {
        "id": "MIL-03",
        "domain": "military",
        "type": "comparative",
        "question": "How do NATO and Russia's Arctic military postures compare?",
    },
    {
        "id": "MIL-04",
        "domain": "military",
        "type": "analytical",
        "question": "What is the risk of military escalation in the Arctic given current force deployments?",
    },
    {
        "id": "MIL-05",
        "domain": "military",
        "type": "edge_case",
        "question": "Could a US FONOP near Russia's Northern Fleet bases trigger an Article 5 response?",
    },
    # ── 4. ENVIRONMENTAL (5) ──
    {
        "id": "ENV-01",
        "domain": "environmental",
        "type": "straightforward",
        "question": "What environmental regulations apply to Arctic shipping under the Polar Code?",
    },
    {
        "id": "ENV-02",
        "domain": "environmental",
        "type": "legal",
        "question": "What are the legal obligations under the Arctic Council's oil spill agreement?",
    },
    {
        "id": "ENV-03",
        "domain": "environmental",
        "type": "comparative",
        "question": "How do Norway and Russia approach environmental protection in the Barents Sea?",
    },
    {
        "id": "ENV-04",
        "domain": "environmental",
        "type": "analytical",
        "question": "What are the environmental risks of oil and gas exploration in the Arctic?",
    },
    {
        "id": "ENV-05",
        "domain": "environmental",
        "type": "edge_case",
        "question": "Does methane release from permafrost thaw create new legal obligations under international climate law?",
    },
    # ── 5. DIPLOMATIC / COOPERATION (5) ──
    {
        "id": "DIP-01",
        "domain": "diplomatic",
        "type": "straightforward",
        "question": "What is the current status of the Arctic Council after Russia's suspension?",
    },
    {
        "id": "DIP-02",
        "domain": "diplomatic",
        "type": "legal",
        "question": "What is the legal basis for the Arctic Council and is it binding?",
    },
    {
        "id": "DIP-03",
        "domain": "diplomatic",
        "type": "comparative",
        "question": "How have US and Norway's diplomatic approaches to Russia in the Arctic evolved since 2022?",
    },
    {
        "id": "DIP-04",
        "domain": "diplomatic",
        "type": "analytical",
        "question": "What are the prospects for renewed Arctic cooperation between Western nations and Russia?",
    },
    {
        "id": "DIP-05",
        "domain": "diplomatic",
        "type": "edge_case",
        "question": "Could India or South Korea gain observer status influence in Arctic governance?",
    },
    # ── 6. ECONOMIC / RESOURCES (5) ──
    {
        "id": "ECO-01",
        "domain": "economic",
        "type": "straightforward",
        "question": "What are the major resource extraction projects in the Arctic?",
    },
    {
        "id": "ECO-02",
        "domain": "economic",
        "type": "legal",
        "question": "What legal framework governs mineral extraction on the Arctic seabed beyond national jurisdiction?",
    },
    {
        "id": "ECO-03",
        "domain": "economic",
        "type": "comparative",
        "question": "How do Norway and Russia compete for Arctic oil and gas development?",
    },
    {
        "id": "ECO-04",
        "domain": "economic",
        "type": "analytical",
        "question": "What are the economic implications of sanctions on Russia's Arctic energy projects?",
    },
    {
        "id": "ECO-05",
        "domain": "economic",
        "type": "edge_case",
        "question": "Could rare earth minerals under the Arctic seabed change the geopolitical balance?",
    },
    # ── 7. SVALBARD / TREATY (5) ──
    {
        "id": "SVA-01",
        "domain": "svalbard",
        "type": "straightforward",
        "question": "What rights do Svalbard Treaty signatories have in Svalbard?",
    },
    {
        "id": "SVA-02",
        "domain": "svalbard",
        "type": "legal",
        "question": "Does Norway have the right to establish a fisheries protection zone around Svalbard under the treaty?",
    },
    {
        "id": "SVA-03",
        "domain": "svalbard",
        "type": "comparative",
        "question": "How do Russia's and Norway's interpretations of the Svalbard Treaty differ?",
    },
    {
        "id": "SVA-04",
        "domain": "svalbard",
        "type": "analytical",
        "question": "What would happen if Russia challenged Norway's Svalbard fisheries enforcement legally?",
    },
    {
        "id": "SVA-05",
        "domain": "svalbard",
        "type": "edge_case",
        "question": "Does the Svalbard Treaty apply to the continental shelf around the archipelago?",
    },
    # ── 8. INDIGENOUS / CULTURAL (5) ──
    {
        "id": "IND-01",
        "domain": "indigenous",
        "type": "straightforward",
        "question": "What rights do indigenous peoples have in Arctic governance?",
    },
    {
        "id": "IND-02",
        "domain": "indigenous",
        "type": "legal",
        "question": "How does ILO Convention 169 apply to Arctic resource extraction on indigenous lands?",
    },
    {
        "id": "IND-03",
        "domain": "indigenous",
        "type": "comparative",
        "question": "How do Canada and Norway differ in their approach to indigenous consultation on Arctic projects?",
    },
    {
        "id": "IND-04",
        "domain": "indigenous",
        "type": "analytical",
        "question": "What impact does Arctic militarization have on indigenous communities in the region?",
    },
    {
        "id": "IND-05",
        "domain": "indigenous",
        "type": "edge_case",
        "question": "Can Inuit communities claim self-determination rights under international law to block Arctic development?",
    },
    # ── 9. FISHERIES (5) ──
    {
        "id": "FSH-01",
        "domain": "fisheries",
        "type": "straightforward",
        "question": "What is the Central Arctic Ocean Fisheries Agreement and who signed it?",
    },
    {
        "id": "FSH-02",
        "domain": "fisheries",
        "type": "legal",
        "question": "What are the legal provisions for fisheries management in the Arctic high seas?",
    },
    {
        "id": "FSH-03",
        "domain": "fisheries",
        "type": "comparative",
        "question": "How do Iceland's and Norway's approaches to Arctic fisheries management compare?",
    },
    {
        "id": "FSH-04",
        "domain": "fisheries",
        "type": "analytical",
        "question": "How will climate change affect Arctic fish stocks and fishing rights?",
    },
    {
        "id": "FSH-05",
        "domain": "fisheries",
        "type": "edge_case",
        "question": "Could China establish fishing rights in the Central Arctic Ocean as ice retreats?",
    },
    # ── 10. SEARCH AND RESCUE / SAR (5) ──
    {
        "id": "SAR-01",
        "domain": "sar",
        "type": "straightforward",
        "question": "What is the Arctic Search and Rescue Agreement?",
    },
    {
        "id": "SAR-02",
        "domain": "sar",
        "type": "legal",
        "question": "What are the legal obligations of Arctic states for search and rescue operations?",
    },
    {
        "id": "SAR-03",
        "domain": "sar",
        "type": "comparative",
        "question": "How do Russia's and Canada's SAR capabilities in the Arctic compare?",
    },
    {
        "id": "SAR-04",
        "domain": "sar",
        "type": "analytical",
        "question": "What are the gaps in Arctic search and rescue capacity as shipping increases?",
    },
    {
        "id": "SAR-05",
        "domain": "sar",
        "type": "edge_case",
        "question": "Who is responsible for SAR in the Central Arctic Ocean where no state has jurisdiction?",
    },
]


async def run_query(client: httpx.AsyncClient, query: dict, base_url: str) -> dict:
    """Run a single chat query and capture quality metrics."""
    t0 = time.time()
    try:
        resp = await client.post(
            f"{base_url}/chat",
            json={"question": query["question"], "use_web": False},
            timeout=60.0,
        )
        elapsed = time.time() - t0
        if resp.status_code != 200:
            return {
                **query,
                "status": "error",
                "error": f"HTTP {resp.status_code}",
                "latency_s": round(elapsed, 2),
            }

        data = resp.json()
        diag = data.get("diagnostics", {})
        rq = diag.get("retrieval_quality", {})
        cd = data.get("confidence_decomposition", {}) or {}
        lag = diag.get("legal_anchor_gate", {})

        return {
            **query,
            "status": data.get("status", "unknown"),
            "answer_length": len(data.get("answer", "")),
            "citation_count": len(data.get("citations", [])),
            "latency_s": round(elapsed, 2),
            "ndcg_10": rq.get("ndcg_10"),
            "authority_density": rq.get("authority_density"),
            "country_coverage": rq.get("country_coverage"),
            "source_diversity": rq.get("source_diversity"),
            "recency_score": diag.get("recency_score"),
            "staleness_warnings": len(diag.get("staleness_warnings", [])),
            "query_type": diag.get("query_type", "unknown"),
            "verified": data.get("verified"),
            "verifier_warnings": len(data.get("verifier_warnings", [])),
            "confidence_composite": cd.get("composite"),
            "confidence_weakest": cd.get("weakest_dimension"),
            "confidence_summary": cd.get("summary", ""),
            "legal_anchor_sufficient": lag.get("sufficient"),
            "legal_anchor_count": lag.get("anchor_count"),
            "answer_excerpt": (data.get("answer", "")[:120] + "...")
            if data.get("answer")
            else "",
        }
    except httpx.TimeoutException:
        return {
            **query,
            "status": "timeout",
            "error": "60s timeout",
            "latency_s": round(time.time() - t0, 2),
        }
    except Exception as e:
        return {
            **query,
            "status": "error",
            "error": str(e)[:200],
            "latency_s": round(time.time() - t0, 2),
        }


async def run_batch(
    queries: list[dict], base_url: str, concurrency: int, name: str
) -> list[dict]:
    """Run a batch with bounded concurrency."""
    sem = asyncio.Semaphore(concurrency)

    async def _run(q):
        async with sem:
            async with httpx.AsyncClient() as client:
                r = await run_query(client, q, base_url)
                icon = "+" if r.get("status") == "ok" else "-"
                print(
                    f"  {icon} [{name}] {r['id']:8s} {r.get('status', '?'):22s} {r.get('latency_s', '?')}s  cite={r.get('citation_count', 0)}"
                )
                return r

    return list(await asyncio.gather(*[_run(q) for q in queries]))


def analyze(results: list[dict]) -> dict:
    """Analyze quality patterns."""
    ok = [r for r in results if r.get("status") == "ok"]
    fail = [r for r in results if r.get("status") != "ok"]

    # By domain
    domains = {}
    for r in results:
        d = r["domain"]
        domains.setdefault(
            d, {"ok": 0, "total": 0, "lat": [], "cite": [], "ndcg": [], "conf": []}
        )
        domains[d]["total"] += 1
        if r.get("status") == "ok":
            domains[d]["ok"] += 1
            domains[d]["cite"].append(r.get("citation_count", 0))
        domains[d]["lat"].append(r.get("latency_s", 0))
        if r.get("ndcg_10") is not None:
            domains[d]["ndcg"].append(r["ndcg_10"])
        if r.get("confidence_composite") is not None:
            domains[d]["conf"].append(r["confidence_composite"])

    for d, s in domains.items():
        s["success_rate"] = round(s["ok"] / s["total"], 2)
        s["avg_lat"] = round(sum(s["lat"]) / len(s["lat"]), 1) if s["lat"] else 0
        s["avg_cite"] = round(sum(s["cite"]) / len(s["cite"]), 1) if s["cite"] else 0
        s["avg_ndcg"] = round(sum(s["ndcg"]) / len(s["ndcg"]), 3) if s["ndcg"] else None
        s["avg_conf"] = round(sum(s["conf"]) / len(s["conf"]), 3) if s["conf"] else None
        del s["lat"], s["cite"], s["ndcg"], s["conf"]

    # By type
    types = {}
    for r in results:
        t = r["type"]
        types.setdefault(t, {"ok": 0, "total": 0, "lat": []})
        types[t]["total"] += 1
        if r.get("status") == "ok":
            types[t]["ok"] += 1
        types[t]["lat"].append(r.get("latency_s", 0))
    for t, s in types.items():
        s["success_rate"] = round(s["ok"] / s["total"], 2)
        s["avg_lat"] = round(sum(s["lat"]) / len(s["lat"]), 1)
        del s["lat"]

    # Weakest dimensions
    weak = {}
    for r in ok:
        w = r.get("confidence_weakest")
        if w:
            weak[w] = weak.get(w, 0) + 1

    conf_values = [
        r["confidence_composite"]
        for r in ok
        if r.get("confidence_composite") is not None
    ]

    return {
        "total": len(results),
        "ok": len(ok),
        "failed": len(fail),
        "success_rate": round(len(ok) / len(results), 2) if results else 0,
        "avg_latency_s": round(
            sum(r.get("latency_s", 0) for r in results) / len(results), 1
        )
        if results
        else 0,
        "avg_citations": round(sum(r.get("citation_count", 0) for r in ok) / len(ok), 1)
        if ok
        else 0,
        "avg_answer_len": round(sum(r.get("answer_length", 0) for r in ok) / len(ok))
        if ok
        else 0,
        "avg_confidence": round(sum(conf_values) / len(conf_values), 3)
        if conf_values
        else None,
        "by_domain": domains,
        "by_type": types,
        "weakest_dims": weak,
        "failures": [
            {
                "id": r["id"],
                "q": r["question"][:60],
                "err": r.get("error", r.get("status")),
            }
            for r in fail
        ],
    }


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://localhost:8000")
    parser.add_argument("--concurrency", type=int, default=5)
    args = parser.parse_args()

    print("=== 50-Query Quality Eval ===")
    print(f"URL: {args.url}  Concurrency: {args.concurrency}\n")

    batch1, batch2 = QUERIES[:25], QUERIES[25:]

    print("── Batch 1 (1-25) ──")
    t1 = time.time()
    r1 = await run_batch(batch1, args.url, args.concurrency, "B1")
    print(f"  Done: {time.time() - t1:.0f}s\n")

    print("── Batch 2 (26-50) ──")
    t2 = time.time()
    r2 = await run_batch(batch2, args.url, args.concurrency, "B2")
    print(f"  Done: {time.time() - t2:.0f}s\n")

    all_r = r1 + r2
    pat = analyze(all_r)

    # Save
    out = Path("eval_runs")
    out.mkdir(exist_ok=True)
    ts = time.strftime("%Y%m%d_%H%M%S")
    d = out / f"chat50_{ts}"
    d.mkdir(exist_ok=True)
    (d / "results.json").write_text(json.dumps(all_r, indent=2, default=str))
    (d / "patterns.json").write_text(json.dumps(pat, indent=2, default=str))

    # Print
    print(f"{'=' * 65}")
    print(
        f"  RESULTS: {pat['ok']}/{pat['total']} ok ({pat['success_rate']:.0%})  "
        f"avg {pat['avg_latency_s']}s  {pat['avg_citations']} citations  "
        f"{pat['avg_answer_len']} chars"
    )
    if pat["avg_confidence"]:
        print(f"  Avg confidence: {pat['avg_confidence']:.1%}")
    print(f"{'=' * 65}\n")

    print("  DOMAIN BREAKDOWN:")
    print(
        f"  {'Domain':15s} {'OK':>5s} {'Rate':>6s} {'Lat':>6s} {'Cite':>5s} {'nDCG':>7s} {'Conf':>7s}"
    )
    print(f"  {'-' * 55}")
    for dm, s in sorted(pat["by_domain"].items(), key=lambda x: x[1]["success_rate"]):
        ndcg = f"{s['avg_ndcg']:.3f}" if s.get("avg_ndcg") else "  -  "
        conf = f"{s['avg_conf']:.3f}" if s.get("avg_conf") else "  -  "
        print(
            f"  {dm:15s} {s['ok']}/{s['total']:>2d}  {s['success_rate']:5.0%}  {s['avg_lat']:5.1f}s  {s['avg_cite']:4.1f}  {ndcg}  {conf}"
        )

    print("\n  QUERY TYPE BREAKDOWN:")
    for qt, s in sorted(pat["by_type"].items(), key=lambda x: x[1]["success_rate"]):
        print(
            f"  {qt:18s} {s['ok']}/{s['total']:>2d}  {s['success_rate']:5.0%}  {s['avg_lat']:5.1f}s"
        )

    if pat["weakest_dims"]:
        print("\n  WEAKEST CONFIDENCE DIMENSIONS:")
        for dim, cnt in sorted(pat["weakest_dims"].items(), key=lambda x: -x[1]):
            print(f"  {dim:20s} {cnt} queries")

    if pat["failures"]:
        print(f"\n  FAILURES ({len(pat['failures'])}):")
        for f in pat["failures"]:
            print(f"  {f['id']:8s} {f['err']}")

    print(f"\n  Saved: {d}/")


if __name__ == "__main__":
    asyncio.run(main())
