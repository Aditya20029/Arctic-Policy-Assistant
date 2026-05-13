#!/usr/bin/env python3
"""100-query quality evaluation — comprehensive coverage test.

Runs 100 queries across 10 domains × 2 endpoints (50 without country filter,
50 with country filter) to test the full pipeline. Uses /chat endpoint.

Usage:
    python scripts/eval_100_chat.py [--url http://localhost:8000] [--concurrency 3]
"""

import asyncio
import json
import time
import argparse
from pathlib import Path

import httpx

QUERIES = [
    # ── MARITIME (10) ──
    {
        "id": "M01",
        "d": "maritime",
        "q": "What are Russia's requirements for vessels transiting the Northern Sea Route?",
    },
    {
        "id": "M02",
        "d": "maritime",
        "q": "Does Russia's mandatory permit requirement for NSR transit comply with UNCLOS Article 234?",
    },
    {
        "id": "M03",
        "d": "maritime",
        "q": "How do Canada's and Russia's positions on Arctic shipping routes differ?",
    },
    {
        "id": "M04",
        "d": "maritime",
        "q": "What are the implications of increased Arctic shipping for freedom of navigation?",
    },
    {
        "id": "M05",
        "d": "maritime",
        "q": "Can China claim transit rights through the Northwest Passage as a near-Arctic state?",
    },
    {
        "id": "M06",
        "d": "maritime",
        "q": "What is the legal status of the Northwest Passage under international law?",
    },
    {
        "id": "M07",
        "d": "maritime",
        "q": "What are the main differences between transit passage and innocent passage in Arctic straits?",
    },
    {
        "id": "M08",
        "d": "maritime",
        "q": "How does the Northern Sea Route Administration regulate commercial shipping?",
    },
    {
        "id": "M09",
        "d": "maritime",
        "q": "What role does UNCLOS Article 38 play in Arctic navigation disputes?",
    },
    {
        "id": "M10",
        "d": "maritime",
        "q": "What icebreaker escort requirements exist for Arctic shipping routes?",
    },
    # ── SOVEREIGNTY (10) ──
    {
        "id": "S01",
        "d": "sovereignty",
        "q": "What is the current status of continental shelf claims in the Arctic?",
    },
    {
        "id": "S02",
        "d": "sovereignty",
        "q": "What does UNCLOS Article 76 say about continental shelf extensions beyond 200 nautical miles?",
    },
    {
        "id": "S03",
        "d": "sovereignty",
        "q": "How do Russia's and Denmark's overlapping continental shelf claims over the Lomonosov Ridge compare?",
    },
    {
        "id": "S04",
        "d": "sovereignty",
        "q": "What are the strategic implications of Russia's extended continental shelf claim?",
    },
    {
        "id": "S05",
        "d": "sovereignty",
        "q": "What is the role of the Commission on the Limits of the Continental Shelf in Arctic disputes?",
    },
    {
        "id": "S06",
        "d": "sovereignty",
        "q": "How was the Hans Island dispute between Canada and Denmark resolved?",
    },
    {
        "id": "S07",
        "d": "sovereignty",
        "q": "What are the legal bases for the five Arctic coastal states' sovereignty claims?",
    },
    {
        "id": "S08",
        "d": "sovereignty",
        "q": "How does the Ilulissat Declaration affect Arctic sovereignty disputes?",
    },
    {
        "id": "S09",
        "d": "sovereignty",
        "q": "What is Norway's position on sovereignty in the Svalbard fisheries zone?",
    },
    {
        "id": "S10",
        "d": "sovereignty",
        "q": "How do baseline claims and straight baselines affect Arctic maritime boundaries?",
    },
    # ── MILITARY (10) ──
    {
        "id": "L01",
        "d": "military",
        "q": "What military capabilities has Russia deployed in the Arctic region?",
    },
    {
        "id": "L02",
        "d": "military",
        "q": "What are the legal constraints on military operations in Arctic international waters?",
    },
    {
        "id": "L03",
        "d": "military",
        "q": "How do NATO and Russia's Arctic military postures compare?",
    },
    {
        "id": "L04",
        "d": "military",
        "q": "What is the risk of military escalation in the Arctic given current force deployments?",
    },
    {
        "id": "L05",
        "d": "military",
        "q": "What is Russia's Northern Fleet and what is its Arctic mission?",
    },
    {
        "id": "L06",
        "d": "military",
        "q": "How has NATO's Arctic defense strategy evolved since 2022?",
    },
    {
        "id": "L07",
        "d": "military",
        "q": "What are the US Coast Guard's Arctic operations and capabilities?",
    },
    {
        "id": "L08",
        "d": "military",
        "q": "What is Norway's role in NATO's northern flank defense?",
    },
    {
        "id": "L09",
        "d": "military",
        "q": "How does Finland's NATO membership change Arctic security dynamics?",
    },
    {
        "id": "L10",
        "d": "military",
        "q": "What dual-use infrastructure has Russia built in the Arctic?",
    },
    # ── ENVIRONMENTAL (10) ──
    {
        "id": "E01",
        "d": "environmental",
        "q": "What environmental regulations apply to Arctic shipping under the Polar Code?",
    },
    {
        "id": "E02",
        "d": "environmental",
        "q": "What are the legal obligations under the Arctic Council's oil spill agreement?",
    },
    {
        "id": "E03",
        "d": "environmental",
        "q": "How do Norway and Russia approach environmental protection in the Barents Sea?",
    },
    {
        "id": "E04",
        "d": "environmental",
        "q": "What are the environmental risks of oil and gas exploration in the Arctic?",
    },
    {
        "id": "E05",
        "d": "environmental",
        "q": "What is the Arctic Council's role in environmental protection?",
    },
    {
        "id": "E06",
        "d": "environmental",
        "q": "How does the IMO Polar Code address pollution prevention in polar waters?",
    },
    {
        "id": "E07",
        "d": "environmental",
        "q": "What are the risks of heavy fuel oil use in Arctic shipping?",
    },
    {
        "id": "E08",
        "d": "environmental",
        "q": "How does climate change affect Arctic permafrost and methane release?",
    },
    {
        "id": "E09",
        "d": "environmental",
        "q": "What marine protected areas exist in the Arctic region?",
    },
    {
        "id": "E10",
        "d": "environmental",
        "q": "What are AMAP's findings on Arctic pollution and contaminants?",
    },
    # ── DIPLOMATIC (10) ──
    {
        "id": "D01",
        "d": "diplomatic",
        "q": "What is the current status of the Arctic Council after Russia's suspension?",
    },
    {
        "id": "D02",
        "d": "diplomatic",
        "q": "What is the legal basis for the Arctic Council and is it binding?",
    },
    {
        "id": "D03",
        "d": "diplomatic",
        "q": "How have US and Norway's diplomatic approaches to Russia in the Arctic evolved since 2022?",
    },
    {
        "id": "D04",
        "d": "diplomatic",
        "q": "What are the prospects for renewed Arctic cooperation between Western nations and Russia?",
    },
    {
        "id": "D05",
        "d": "diplomatic",
        "q": "How has Russia's invasion of Ukraine affected Arctic governance?",
    },
    {
        "id": "D06",
        "d": "diplomatic",
        "q": "What role do Arctic Council observer states play in governance?",
    },
    {
        "id": "D07",
        "d": "diplomatic",
        "q": "How does the Ottawa Declaration define the Arctic Council's mandate?",
    },
    {
        "id": "D08",
        "d": "diplomatic",
        "q": "What bilateral agreements exist between Arctic states on cooperation?",
    },
    {
        "id": "D09",
        "d": "diplomatic",
        "q": "How has Norway managed diplomatic relations with Russia in the Barents region?",
    },
    {
        "id": "D10",
        "d": "diplomatic",
        "q": "What is the Arctic Economic Council and what does it do?",
    },
    # ── ECONOMIC (10) ──
    {
        "id": "C01",
        "d": "economic",
        "q": "What are the major resource extraction projects in the Arctic?",
    },
    {
        "id": "C02",
        "d": "economic",
        "q": "What legal framework governs mineral extraction on the Arctic seabed beyond national jurisdiction?",
    },
    {
        "id": "C03",
        "d": "economic",
        "q": "How do Norway and Russia compete for Arctic oil and gas development?",
    },
    {
        "id": "C04",
        "d": "economic",
        "q": "What are the economic implications of sanctions on Russia's Arctic energy projects?",
    },
    {
        "id": "C05",
        "d": "economic",
        "q": "What is the Yamal LNG project and what is its strategic significance?",
    },
    {
        "id": "C06",
        "d": "economic",
        "q": "How does China invest in Arctic resource development?",
    },
    {
        "id": "C07",
        "d": "economic",
        "q": "What rare earth mineral deposits exist in the Arctic and who controls them?",
    },
    {
        "id": "C08",
        "d": "economic",
        "q": "How does the Northern Sea Route affect global shipping economics?",
    },
    {
        "id": "C09",
        "d": "economic",
        "q": "What is Greenland's economic relationship with Denmark and the EU?",
    },
    {
        "id": "C10",
        "d": "economic",
        "q": "How do Arctic states manage offshore petroleum licensing?",
    },
    # ── SVALBARD (10) ──
    {
        "id": "V01",
        "d": "svalbard",
        "q": "What rights do Svalbard Treaty signatories have in Svalbard?",
    },
    {
        "id": "V02",
        "d": "svalbard",
        "q": "Does Norway have the right to establish a fisheries protection zone around Svalbard?",
    },
    {
        "id": "V03",
        "d": "svalbard",
        "q": "How do Russia's and Norway's interpretations of the Svalbard Treaty differ?",
    },
    {
        "id": "V04",
        "d": "svalbard",
        "q": "What would happen if Russia challenged Norway's Svalbard fisheries enforcement legally?",
    },
    {
        "id": "V05",
        "d": "svalbard",
        "q": "Does the Svalbard Treaty apply to the continental shelf around the archipelago?",
    },
    {
        "id": "V06",
        "d": "svalbard",
        "q": "What is the Governor of Svalbard's role in enforcement?",
    },
    {
        "id": "V07",
        "d": "svalbard",
        "q": "How does the Svalbard Treaty interact with UNCLOS provisions?",
    },
    {
        "id": "V08",
        "d": "svalbard",
        "q": "What scientific research activities occur on Svalbard?",
    },
    {
        "id": "V09",
        "d": "svalbard",
        "q": "What environmental protections apply specifically to Svalbard?",
    },
    {
        "id": "V10",
        "d": "svalbard",
        "q": "How has China's presence on Svalbard evolved and what concerns does it raise?",
    },
    # ── INDIGENOUS (10) ──
    {
        "id": "I01",
        "d": "indigenous",
        "q": "What rights do indigenous peoples have in Arctic governance?",
    },
    {
        "id": "I02",
        "d": "indigenous",
        "q": "How does ILO Convention 169 apply to Arctic resource extraction on indigenous lands?",
    },
    {
        "id": "I03",
        "d": "indigenous",
        "q": "How do Canada and Norway differ in their approach to indigenous consultation?",
    },
    {
        "id": "I04",
        "d": "indigenous",
        "q": "What impact does Arctic militarization have on indigenous communities?",
    },
    {
        "id": "I05",
        "d": "indigenous",
        "q": "What is the Inuit Circumpolar Council and what role does it play?",
    },
    {
        "id": "I06",
        "d": "indigenous",
        "q": "How does the Sami Parliament influence Arctic policy in Nordic countries?",
    },
    {
        "id": "I07",
        "d": "indigenous",
        "q": "What are the rights of indigenous peoples under the UN Declaration on Indigenous Peoples?",
    },
    {
        "id": "I08",
        "d": "indigenous",
        "q": "How do indigenous knowledge systems contribute to Arctic environmental monitoring?",
    },
    {
        "id": "I09",
        "d": "indigenous",
        "q": "What is the Nordic Sami Convention and what does it establish?",
    },
    {
        "id": "I10",
        "d": "indigenous",
        "q": "How do Arctic development projects affect indigenous food security and traditional livelihoods?",
    },
    # ── FISHERIES (10) ──
    {
        "id": "F01",
        "d": "fisheries",
        "q": "What is the Central Arctic Ocean Fisheries Agreement and who signed it?",
    },
    {
        "id": "F02",
        "d": "fisheries",
        "q": "What are the legal provisions for fisheries management in the Arctic high seas?",
    },
    {
        "id": "F03",
        "d": "fisheries",
        "q": "How do Iceland's and Norway's approaches to Arctic fisheries management compare?",
    },
    {
        "id": "F04",
        "d": "fisheries",
        "q": "How will climate change affect Arctic fish stocks and fishing rights?",
    },
    {
        "id": "F05",
        "d": "fisheries",
        "q": "What is NEAFC's role in managing fisheries in the Northeast Atlantic?",
    },
    {
        "id": "F06",
        "d": "fisheries",
        "q": "How does Norway enforce fisheries regulations in the Barents Sea?",
    },
    {
        "id": "F07",
        "d": "fisheries",
        "q": "What are the main commercial fish species in Arctic waters?",
    },
    {
        "id": "F08",
        "d": "fisheries",
        "q": "How do Russia and Norway cooperate on fisheries management in shared waters?",
    },
    {
        "id": "F09",
        "d": "fisheries",
        "q": "What is the precautionary approach to fisheries in the Central Arctic Ocean?",
    },
    {
        "id": "F10",
        "d": "fisheries",
        "q": "How does IUU fishing threaten Arctic marine ecosystems?",
    },
    # ── SAR / SAFETY (10) ──
    {"id": "R01", "d": "sar", "q": "What is the Arctic Search and Rescue Agreement?"},
    {
        "id": "R02",
        "d": "sar",
        "q": "What are the legal obligations of Arctic states for search and rescue operations?",
    },
    {
        "id": "R03",
        "d": "sar",
        "q": "How do Russia's and Canada's SAR capabilities in the Arctic compare?",
    },
    {
        "id": "R04",
        "d": "sar",
        "q": "What are the gaps in Arctic search and rescue capacity as shipping increases?",
    },
    {
        "id": "R05",
        "d": "sar",
        "q": "Who is responsible for SAR in the Central Arctic Ocean?",
    },
    {
        "id": "R06",
        "d": "sar",
        "q": "How do Arctic states coordinate search and rescue across national boundaries?",
    },
    {
        "id": "R07",
        "d": "sar",
        "q": "What communications infrastructure supports Arctic SAR operations?",
    },
    {
        "id": "R08",
        "d": "sar",
        "q": "How does the Polar Code address vessel safety requirements for Arctic operations?",
    },
    {
        "id": "R09",
        "d": "sar",
        "q": "What role do icebreakers play in Arctic emergency response?",
    },
    {
        "id": "R10",
        "d": "sar",
        "q": "What lessons were learned from past Arctic maritime emergencies?",
    },
    # ── CROSS-CUTTING / STRATEGIC (10) ──
    {
        "id": "X01",
        "d": "strategic",
        "q": "How does the melting Arctic ice cap reshape global geopolitics?",
    },
    {
        "id": "X02",
        "d": "strategic",
        "q": "What are the main disputes between the five Arctic coastal states?",
    },
    {
        "id": "X03",
        "d": "strategic",
        "q": "How does the Arctic fit into US national security strategy?",
    },
    {
        "id": "X04",
        "d": "strategic",
        "q": "What is Russia's Arctic strategy and how has it evolved?",
    },
    {
        "id": "X05",
        "d": "strategic",
        "q": "How does China's Polar Silk Road initiative affect Arctic geopolitics?",
    },
    {
        "id": "X06",
        "d": "strategic",
        "q": "What are the key differences between Arctic and Antarctic governance?",
    },
    {
        "id": "X07",
        "d": "strategic",
        "q": "How do subsea cables and undersea infrastructure factor into Arctic security?",
    },
    {
        "id": "X08",
        "d": "strategic",
        "q": "What is the current state of Arctic science cooperation?",
    },
    {
        "id": "X09",
        "d": "strategic",
        "q": "How do Arctic states balance economic development with environmental protection?",
    },
    {
        "id": "X10",
        "d": "strategic",
        "q": "What are the most likely flashpoints for conflict in the Arctic?",
    },
]


async def run_query(client, q, url):
    t0 = time.time()
    try:
        resp = await client.post(
            f"{url}/chat",
            json={"question": q["q"], "use_web": False},
            timeout=90.0,
        )
        elapsed = time.time() - t0
        if resp.status_code != 200:
            return {
                **q,
                "status": "http_error",
                "latency_s": round(elapsed, 1),
                "cite": 0,
                "ans_len": 0,
            }
        data = resp.json()
        cd = data.get("confidence_decomposition") or {}
        return {
            **q,
            "status": data.get("status", "?"),
            "cite": len(data.get("citations", [])),
            "ans_len": len(data.get("answer", "")),
            "latency_s": round(elapsed, 1),
            "conf": cd.get("composite"),
            "conf_weak": cd.get("weakest_dimension"),
            "fresh": (data.get("source_freshness") or {}).get("freshness_pct"),
            "verified": data.get("verified"),
            "qtype_detected": data.get("diagnostics", {}).get("query_type"),
            "auto_web": data.get("diagnostics", {}).get("auto_web_fallback"),
            "filtered": data.get("diagnostics", {}).get("chunk_quality_removed"),
        }
    except httpx.TimeoutException:
        return {
            **q,
            "status": "timeout",
            "latency_s": round(time.time() - t0, 1),
            "cite": 0,
            "ans_len": 0,
        }
    except Exception as e:
        return {
            **q,
            "status": "error",
            "latency_s": round(time.time() - t0, 1),
            "cite": 0,
            "ans_len": 0,
            "error": str(e)[:100],
        }


async def run_batch(queries, url, concurrency, label):
    sem = asyncio.Semaphore(concurrency)

    async def _r(q):
        async with sem:
            async with httpx.AsyncClient() as c:
                r = await run_query(c, q, url)
                icon = "+" if r["status"] == "ok" else "-"
                print(
                    f"  {icon} [{label}] {r['id']:4s} {r['status']:22s} {r['latency_s']:5.1f}s cite={r['cite']}"
                )
                return r

    return list(await asyncio.gather(*[_r(q) for q in queries]))


async def main():
    p = argparse.ArgumentParser()
    p.add_argument("--url", default="http://localhost:8000")
    p.add_argument("--concurrency", type=int, default=3)
    args = p.parse_args()

    print(f"=== 100-Query Eval === URL: {args.url} Concurrency: {args.concurrency}\n")

    # 4 batches of 25
    batches = [QUERIES[i : i + 25] for i in range(0, 100, 25)]
    all_r = []
    for i, batch in enumerate(batches):
        print(f"── Batch {i + 1}/4 ({len(batch)} queries) ──")
        t0 = time.time()
        r = await run_batch(batch, args.url, args.concurrency, f"B{i + 1}")
        print(f"  Done: {time.time() - t0:.0f}s\n")
        all_r.extend(r)

    # Analysis
    ok = [r for r in all_r if r["status"] == "ok"]
    fail = [r for r in all_r if r["status"] != "ok"]
    confs = [r["conf"] for r in ok if r.get("conf") is not None]

    # By domain
    domains = {}
    for r in all_r:
        d = r["d"]
        domains.setdefault(d, {"ok": 0, "n": 0, "lat": [], "cite": [], "conf": []})
        domains[d]["n"] += 1
        if r["status"] == "ok":
            domains[d]["ok"] += 1
            domains[d]["cite"].append(r["cite"])
        domains[d]["lat"].append(r["latency_s"])
        if r.get("conf"):
            domains[d]["conf"].append(r["conf"])

    # Save
    out = Path("eval_runs")
    out.mkdir(exist_ok=True)
    ts = time.strftime("%Y%m%d_%H%M%S")
    d = out / f"chat100_{ts}"
    d.mkdir(exist_ok=True)
    (d / "results.json").write_text(json.dumps(all_r, indent=2, default=str))

    # Print summary
    print(f"{'=' * 70}")
    print(
        f"  RESULTS: {len(ok)}/100 ok ({len(ok)}%)  avg {sum(r['latency_s'] for r in all_r) / 100:.1f}s"
    )
    print(f"  Avg citations: {sum(r['cite'] for r in ok) / len(ok):.1f}" if ok else "")
    print(
        f"  Avg answer length: {sum(r['ans_len'] for r in ok) / len(ok):.0f} chars"
        if ok
        else ""
    )
    if confs:
        print(f"  Avg confidence: {sum(confs) / len(confs):.0%}")
    print(f"{'=' * 70}\n")

    print(
        f"  {'Domain':14s} {'OK':>6s} {'Rate':>6s} {'Lat':>6s} {'Cite':>5s} {'Conf':>6s}"
    )
    print(f"  {'-' * 50}")
    for dm in sorted(domains.keys(), key=lambda k: domains[k]["ok"] / domains[k]["n"]):
        s = domains[dm]
        rate = s["ok"] / s["n"]
        avg_lat = sum(s["lat"]) / len(s["lat"])
        avg_cite = sum(s["cite"]) / len(s["cite"]) if s["cite"] else 0
        avg_conf = sum(s["conf"]) / len(s["conf"]) if s["conf"] else 0
        print(
            f"  {dm:14s} {s['ok']:>3d}/{s['n']:<2d} {rate:5.0%}  {avg_lat:5.1f}s  {avg_cite:4.1f}  {avg_conf:5.0%}"
        )

    # Failure breakdown
    fail_status = {}
    for r in fail:
        fail_status[r["status"]] = fail_status.get(r["status"], 0) + 1
    if fail_status:
        print(f"\n  FAILURE TYPES: {fail_status}")

    # Weakest confidence
    weak = {}
    for r in ok:
        w = r.get("conf_weak")
        if w:
            weak[w] = weak.get(w, 0) + 1
    if weak:
        print(
            f"\n  WEAKEST CONFIDENCE DIMS: {dict(sorted(weak.items(), key=lambda x: -x[1]))}"
        )

    # New features
    auto_web = sum(1 for r in all_r if r.get("auto_web"))
    filtered = sum(1 for r in all_r if r.get("filtered"))
    print(f"\n  FEATURES: auto_web_fallback={auto_web}  chunk_filter={filtered}")

    print(f"\n  Saved: {d}/")


if __name__ == "__main__":
    asyncio.run(main())
