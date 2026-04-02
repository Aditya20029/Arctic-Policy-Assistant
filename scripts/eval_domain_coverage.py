"""Domain coverage evaluation — one representative query per domain.

Runs 10 queries (one per domain from the 200-query set) through the pipeline
and reports retrieval quality, evidence gaps, and composition diagnostics
to identify which domains need corpus expansion vs code changes.

Usage:
    cd /Users/gyanasai/Desktop/Capstone
    python scripts/eval_domain_coverage.py [--output eval_runs/domain_coverage.json]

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

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from scripts.quality_scorer import (
    score_deterministic,
    score_with_llm,
)

API_BASE = os.getenv("EVAL_API_BASE", "http://localhost:8000")
API_KEY = os.getenv("API_KEY", "")

# One representative query per domain — chosen for moderate complexity
DOMAIN_QUERIES = [
    {
        "id": "D01_maritime",
        "domain": "Maritime/Navigation",
        "query_num": 4,
        "text": "Russia announces new mandatory pilotage rules for foreign vessels transiting the Northern Sea Route. What U.S. and Norway agencies' objectives would be advanced or undermined by this policy?",
    },
    {
        "id": "D02_fisheries",
        "domain": "Fisheries",
        "query_num": 31,
        "text": "A multinational dispute emerges over snow crab harvesting rights on the Arctic seabed near Svalbard. What U.S. and Norway agencies' objectives would this satisfy or conflict with?",
    },
    {
        "id": "D03_research",
        "domain": "Research/Dual-Use",
        "query_num": 49,
        "text": "China deploys unmanned underwater vehicles under a marine science program near critical seabed infrastructure. What U.S. and Norway agencies' objectives would be satisfied or frustrated?",
    },
    {
        "id": "D04_infrastructure",
        "domain": "Infrastructure/Energy",
        "query_num": 61,
        "text": "A subsea communications cable in the Norwegian Arctic is damaged under suspicious circumstances. What U.S. and Norway agencies' objectives would be satisfied or not by a strong attribution and response effort?",
    },
    {
        "id": "D05_indigenous",
        "domain": "Indigenous/Info Ops",
        "query_num": 82,
        "text": "Russia launches a media campaign targeting Arctic Indigenous communities to oppose NATO activity. What U.S. and Norway agencies' objectives would be satisfied or not by counter-messaging?",
    },
    {
        "id": "D06_military",
        "domain": "Military/Defense",
        "query_num": 101,
        "text": "Russia holds a large-scale Arctic military exercise near NATO territory with bombers, submarines, and missile drills. What U.S. and Norway agencies' objectives would be satisfied or not by a visible allied response?",
    },
    {
        "id": "D07_legal",
        "domain": "Legal/Governance",
        "query_num": 125,
        "text": "Russia invokes domestic law to regulate foreign state vessels in Arctic waters beyond what others accept under international law. What U.S. and Norway agencies' objectives would be satisfied or not by challenging this?",
    },
    {
        "id": "D08_environmental",
        "domain": "Environmental/Climate",
        "query_num": 141,
        "text": "An oil spill occurs in Arctic waters near overlapping areas of strategic and ecological sensitivity. What U.S. and Norway agencies' objectives would be satisfied or not by a major multinational cleanup response?",
    },
    {
        "id": "D09_sanctions",
        "domain": "Sanctions/Economic",
        "query_num": 168,
        "text": "A Russian shipping company reflags vessels through third countries to continue Arctic trade. What U.S. and Norway agencies' objectives would be advanced or undermined by aggressive enforcement?",
    },
    {
        "id": "D10_grayzone",
        "domain": "Gray Zone/Hybrid",
        "query_num": 187,
        "text": "Russia combines legal claims, coast guard activity, and information operations to normalize expanded control over Arctic waters. What U.S. and Norway agencies' objectives would be advanced or undermined by direct challenge?",
    },
]


def _headers():
    h = {"Content-Type": "application/json"}
    if API_KEY:
        h["x-api-key"] = API_KEY
    return h


async def run_scenario(client: httpx.AsyncClient, entry: dict) -> dict:
    """Run a single scenario and capture domain-relevant diagnostics."""
    scenario_id = entry["id"]
    text = entry["text"]
    domain = entry["domain"]
    t0 = time.time()

    result = {
        "id": scenario_id,
        "domain": domain,
        "query_num": entry["query_num"],
        "scenario": text[:150],
    }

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
        result["countries"] = parsed.get("countries", [])

        # Confirm (synchronous or async job)
        r2 = await client.post(
            f"{API_BASE}/scenario/confirm",
            json={
                "session_id": parsed["session_id"],
                "countries": parsed["countries"][:3],
                "actions": parsed.get("actions", []),
                "scenario_summary": parsed.get("scenario_summary", ""),
                "use_web": True,
                "include_evidence": False,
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
                result["error"] = "timeout waiting for job"
                return result

        result["latency_s"] = round(time.time() - t0, 1)

        # ── Extract domain-relevant diagnostics ──
        diag = data.get("diagnostics", {})
        risk = data.get("risk", {})
        assessments = data.get("assessments", [])
        findings = data.get("key_findings", [])
        bluf = data.get("bluf", "")

        # Evidence coverage
        eq = diag.get("evidence_quality", {})
        mix = eq.get("authority_mix", {})
        result["evidence"] = {
            "unique_sources": eq.get("unique_sources", 0),
            "total_chunks": eq.get("total_chunks", 0),
            "tier1a": mix.get("tier1a", 0),
            "tier1b": mix.get("tier1b", 0),
            "tier2": mix.get("tier2", 0),
            "tier3": mix.get("tier3", 0),
            "primary_authority": eq.get("primary_authority_present", False),
            "binding_authority": eq.get("binding_authority_present", False),
        }

        # Retrieval signals
        web = diag.get("web_policy", {})
        result["retrieval"] = {
            "curated_sources": web.get("curated_sources", 0),
            "curated_chunks": web.get("curated_chunks", 0),
            "web_sources": web.get("web_source_count", 0),
            "web_chunks": web.get("web_chunk_count", 0),
            "curated_tier1_density": round(web.get("curated_tier1_density", 0), 3),
            "re_search": diag.get("re_search", False),
            "re_search_score": round(diag.get("re_search_score", 0), 3),
        }

        # Composition quality
        result["composition"] = {
            "mode": diag.get("composition_mode", "?"),
            "ef_attempted": diag.get("evidence_first_attempted", False),
            "ef_active": diag.get("evidence_first_active", False),
            "ef_fallback": diag.get("evidence_first_fallback", False),
            "ef_reason": diag.get("evidence_first_reason", ""),
            "ef_error": (diag.get("evidence_synthesis", {}) or {}).get("error", ""),
        }

        # Assessment verdicts
        verdict_counts = {}
        for a in assessments:
            v = a.get("verdict", "?")
            verdict_counts[v] = verdict_counts.get(v, 0) + 1
        result["verdicts"] = verdict_counts
        result["assessment_count"] = len(assessments)

        # Finding labels
        label_counts = {
            "LAW": 0,
            "POLICY": 0,
            "FACT": 0,
            "INFERENCE": 0,
            "GAP": 0,
            "PREMISE": 0,
        }
        for f in findings:
            if isinstance(f, str):
                for label in label_counts:
                    if f.startswith(f"[{label}]"):
                        label_counts[label] += 1
                        break
        result["finding_labels"] = label_counts

        # Claim audit + grounding
        result["claim_audit"] = diag.get("claim_audit", "?")
        result["grounding"] = {
            "supported": diag.get("claim_grounding_supported", 0),
            "partial": diag.get("claim_grounding_partial", 0),
            "unrelated": diag.get("claim_grounding_unrelated", 0),
            "total": diag.get("claim_grounding_total", 0),
        }

        # Risk
        result["risk"] = {
            "overall": risk.get("overall", "?"),
            "score": risk.get("overall_score", 0),
            "raw_score": risk.get("raw_overall_score", 0),
            "decision": risk.get("decision", "?"),
            "top_drivers": [
                {"name": d["name"], "score": d["score"], "band": d["band"]}
                for d in risk.get("top_drivers", [])
            ],
        }

        # Law pack
        lp = diag.get("law_pack", {})
        lpv = diag.get("law_pack_validation", {})
        result["law_pack"] = {
            "sources": lp.get("law_pack_sources", 0),
            "chunks": lp.get("law_pack_chunks", 0),
            "instruments": lp.get("law_instruments_found", []),
            "coverage": lpv.get("law_pack_coverage", 0),
        }

        # Trust
        trust = data.get("trust_summary", {})
        result["trust"] = trust.get("level", "?")

        # Policy attribution
        attr = data.get("policy_attribution_summary", [])
        result["attribution"] = {a["country"]: a["attribution_level"] for a in attr}

        # Confidence decomposition
        conf = data.get("confidence_decomposition", {})
        result["confidence"] = {
            "composite": conf.get("composite", 0),
            "weakest": conf.get("weakest_dimension", "?"),
            "retrieval": conf.get("retrieval", 0),
            "diversity": conf.get("diversity", 0),
            "legal_anchor": conf.get("legal_anchor", 0),
        }

        # Cost
        result["cost_usd"] = diag.get("cost", {}).get("total_cost_usd", 0)

        # BLUF snippet
        result["bluf_preview"] = bluf[:200] if bluf else ""

        # Countries detected
        result["countries_analyzed"] = diag.get("countries", [])

        # ── Quality scoring (on full response, not extracted summary) ──
        det_score = score_deterministic(data)
        result["quality"] = det_score.to_dict()
        # Stash full response for LLM judge (if requested later)
        result["_full_response"] = data

    except httpx.TimeoutException:
        result["error"] = "timeout"
        result["latency_s"] = round(time.time() - t0, 1)
    except Exception as e:
        result["error"] = f"{type(e).__name__}: {e}"
        result["latency_s"] = round(time.time() - t0, 1)

    return result


def print_domain_report(results: list[dict]):
    """Print a readable domain coverage report."""
    successful = [r for r in results if "error" not in r]
    failed = [r for r in results if "error" in r]

    print("\n" + "=" * 90)
    print("DOMAIN COVERAGE EVALUATION REPORT")
    print(f"Date: {datetime.now().strftime('%Y-%m-%d %H:%M')}")
    print(f"Results: {len(successful)}/{len(results)} succeeded")
    print("=" * 90)

    if failed:
        print(f"\nFAILED ({len(failed)}):")
        for r in failed:
            print(f"  {r['id']}: {r.get('error', '?')}")

    # Domain-by-domain analysis
    for r in successful:
        ev = r.get("evidence", {})
        ret = r.get("retrieval", {})
        comp = r.get("composition", {})
        verdicts = r.get("verdicts", {})
        labels = r.get("finding_labels", {})
        grounding = r.get("grounding", {})
        law = r.get("law_pack", {})
        conf = r.get("confidence", {})

        # Compute quality signals
        total_chunks = ev.get("total_chunks", 0)
        tier1_total = ev.get("tier1a", 0) + ev.get("tier1b", 0)
        tier1_pct = (tier1_total / total_chunks * 100) if total_chunks > 0 else 0
        grounding_total = grounding.get("total", 0)
        grounding_supported = grounding.get("supported", 0) + grounding.get(
            "partial", 0
        )
        grounding_rate = (
            (grounding_supported / grounding_total * 100) if grounding_total > 0 else 0
        )

        ef_status = (
            "EF active"
            if comp.get("ef_active")
            else (
                f"EF failed ({comp.get('ef_error', 'unknown')[:40]})"
                if comp.get("ef_fallback")
                else "Classic"
            )
        )

        # Health grade
        issues = []
        if total_chunks < 20:
            issues.append("LOW_CHUNKS")
        if tier1_total < 2:
            issues.append("LOW_AUTHORITY")
        if not ev.get("binding_authority"):
            issues.append("NO_BINDING")
        if grounding_rate < 50:
            issues.append("WEAK_GROUNDING")
        if comp.get("ef_fallback"):
            issues.append("EF_FAILED")
        if r.get("assessment_count", 0) < 5:
            issues.append("FEW_ASSESSMENTS")

        grade = (
            "A"
            if len(issues) == 0
            else ("B" if len(issues) <= 1 else ("C" if len(issues) <= 2 else "D"))
        )

        print(f"\n{'─' * 90}")
        print(
            f"  {r['id']}  |  {r['domain']}  |  Grade: {grade}  |  {r.get('latency_s', '?')}s  |  ${r.get('cost_usd', 0):.3f}"
        )
        print(f"  Q{r['query_num']}: {r['scenario']}")
        print(f"  Countries: {r.get('countries_analyzed', [])}")
        print()
        print(
            f"  EVIDENCE:      {total_chunks} chunks, {ev.get('unique_sources', 0)} sources | T1A={ev.get('tier1a', 0)} T1B={ev.get('tier1b', 0)} T2={ev.get('tier2', 0)} T3={ev.get('tier3', 0)} | Tier1 density: {tier1_pct:.0f}%"
        )
        print(
            f"  RETRIEVAL:     Curated={ret.get('curated_chunks', 0)} ({ret.get('curated_sources', 0)} src) | Web={ret.get('web_chunks', 0)} ({ret.get('web_sources', 0)} src) | Re-search: {ret.get('re_search', False)} (score={ret.get('re_search_score', 0)})"
        )
        print(f"  COMPOSITION:   {ef_status} | Mode: {comp.get('mode', '?')}")
        print(f"  VERDICTS:      {r.get('assessment_count', 0)} total | {verdicts}")
        print(f"  FINDINGS:      {labels}")
        print(
            f"  GROUNDING:     {grounding.get('supported', 0)}S {grounding.get('partial', 0)}P {grounding.get('unrelated', 0)}U / {grounding_total} total ({grounding_rate:.0f}%)"
        )
        print(
            f"  LAW PACK:      {law.get('sources', 0)} sources, {law.get('chunks', 0)} chunks | Instruments: {law.get('instruments', [])} | Coverage: {law.get('coverage', 0):.0%}"
        )
        print(
            f"  RISK:          {r.get('risk', {}).get('overall', '?')} ({r.get('risk', {}).get('score', 0):.2f}) | Drivers: {r.get('risk', {}).get('top_drivers', [])}"
        )
        print(
            f"  TRUST:         {r.get('trust', '?')} | Confidence: {conf.get('composite', 0):.2f} (weakest: {conf.get('weakest', '?')})"
        )
        print(f"  AUDIT:         {r.get('claim_audit', '?')}")
        print(f"  ATTRIBUTION:   {r.get('attribution', {})}")
        if issues:
            print(f"  ISSUES:        {', '.join(issues)}")
        print(f"  BLUF:          {r.get('bluf_preview', '')[:120]}...")

        # Quality scores
        q = r.get("quality", {})
        if q:
            print(
                f"  QUALITY:       {q.get('overall', 0):.1f}/10 ({q.get('grade', '?')}) | "
                f"BLUF={q.get('bluf_discipline', 0):.0f} Grnd={q.get('evidence_grounding', 0):.0f} "
                f"Law={q.get('legal_precision', 0):.0f} Attr={q.get('balanced_attribution', 0):.0f} "
                f"Labels={q.get('finding_label_mix', 0):.0f} Risk={q.get('risk_coherence', 0):.0f} "
                f"Struct={q.get('structural_completeness', 0):.0f} Audit={q.get('claim_audit_health', 0):.0f}"
            )
            # Show problem dimensions
            problem_dims = []
            for dim_name, dim_key in [
                ("BLUF", "bluf_discipline"),
                ("Grounding", "evidence_grounding"),
                ("Legal", "legal_precision"),
                ("Attribution", "balanced_attribution"),
                ("Labels", "finding_label_mix"),
                ("Risk", "risk_coherence"),
                ("Structure", "structural_completeness"),
                ("Audit", "claim_audit_health"),
            ]:
                val = q.get(dim_key, 10)
                note = q.get(
                    dim_key.replace("_discipline", "_notes")
                    .replace("_precision", "_notes")
                    .replace("_attribution", "_notes")
                    .replace("_mix", "_notes")
                    .replace("_coherence", "_notes")
                    .replace("_completeness", "_notes")
                    .replace("_health", "_notes")
                    .replace("evidence_grounding", "grounding_notes"),
                    "",
                )
                if val < 5 and note and note != "OK":
                    problem_dims.append(f"{dim_name}: {note}")
            if problem_dims:
                print(f"  WEAK DIMS:     {' | '.join(problem_dims)}")

    # Summary table
    print(f"\n{'=' * 90}")
    print("SUMMARY TABLE")
    print(f"{'=' * 90}")
    print(
        f"{'Domain':<25} {'Qual':>5} {'Grade':>5} {'Chunks':>6} {'T1':>4} {'EF':>8} {'Ground%':>8} {'Trust':>8} {'Issues'}"
    )
    print(f"{'─' * 100}")
    for r in successful:
        ev = r.get("evidence", {})
        comp = r.get("composition", {})
        grounding = r.get("grounding", {})
        gt = grounding.get("total", 0)
        gs = grounding.get("supported", 0) + grounding.get("partial", 0)
        gr = f"{gs / gt * 100:.0f}%" if gt > 0 else "N/A"
        tier1 = ev.get("tier1a", 0) + ev.get("tier1b", 0)
        ef = "Yes" if comp.get("ef_active") else "No"

        issues = []
        if ev.get("total_chunks", 0) < 20:
            issues.append("LOW_CHUNKS")
        if tier1 < 2:
            issues.append("LOW_AUTH")
        if comp.get("ef_fallback"):
            issues.append("EF_FAIL")
        if gt > 0 and gs / gt < 0.5:
            issues.append("WEAK_GND")

        grade = (
            "A"
            if len(issues) == 0
            else ("B" if len(issues) <= 1 else ("C" if len(issues) <= 2 else "D"))
        )
        q = r.get("quality", {})
        qual = f"{q.get('overall', 0):.1f}" if q else "N/A"

        print(
            f"{r['domain']:<25} {qual:>5} {grade:>5} {ev.get('total_chunks', 0):>6} {tier1:>4} {ef:>8} {gr:>8} {r.get('trust', '?'):>8}  {', '.join(issues) if issues else 'OK'}"
        )

    # Corpus gap analysis
    print(f"\n{'=' * 90}")
    print("CORPUS GAP ANALYSIS")
    print(f"{'=' * 90}")
    needs_corpus = []
    needs_code = []
    ok_domains = []
    for r in successful:
        ev = r.get("evidence", {})
        comp = r.get("composition", {})
        grounding = r.get("grounding", {})
        gt = grounding.get("total", 0)
        gs = grounding.get("supported", 0) + grounding.get("partial", 0)
        tier1 = ev.get("tier1a", 0) + ev.get("tier1b", 0)
        total = ev.get("total_chunks", 0)

        domain = r["domain"]
        if total < 20 or tier1 < 2:
            needs_corpus.append(
                f"  {domain}: {total} chunks, {tier1} tier-1 → INGEST more sources"
            )
        elif comp.get("ef_fallback"):
            needs_code.append(
                f"  {domain}: EF failed ({comp.get('ef_error', '')[:50]}) → FIX synthesis"
            )
        elif gt > 0 and gs / gt < 0.5:
            needs_code.append(f"  {domain}: grounding {gs}/{gt} → IMPROVE composition")
        else:
            ok_domains.append(
                f"  {domain}: OK ({total} chunks, {tier1} T1, grounding {gs}/{gt})"
            )

    if needs_corpus:
        print("\nNEEDS CORPUS EXPANSION (ingest documents):")
        for line in needs_corpus:
            print(line)
    if needs_code:
        print("\nNEEDS CODE FIXES:")
        for line in needs_code:
            print(line)
    if ok_domains:
        print("\nADEQUATE COVERAGE:")
        for line in ok_domains:
            print(line)

    total_cost = sum(r.get("cost_usd", 0) for r in successful)
    avg_latency = sum(r.get("latency_s", 0) for r in successful) / max(
        1, len(successful)
    )
    print(f"\nTotal cost: ${total_cost:.3f} | Avg latency: {avg_latency:.0f}s")


async def main():
    parser = argparse.ArgumentParser(description="Domain coverage evaluation")
    parser.add_argument("--output", default="eval_runs/domain_coverage.json")
    parser.add_argument(
        "--concurrency", type=int, default=2, help="Max parallel queries"
    )
    parser.add_argument(
        "--llm-judge",
        action="store_true",
        help="Run LLM-as-judge scoring (JAG + DAPSE)",
    )
    args = parser.parse_args()

    os.makedirs(os.path.dirname(args.output), exist_ok=True)

    print(f"Running {len(DOMAIN_QUERIES)} domain coverage queries...")
    print(f"Concurrency: {args.concurrency}")
    print(f"API: {API_BASE}")
    print()

    results = []
    sem = asyncio.Semaphore(args.concurrency)

    async def run_with_sem(client, entry, delay=0):
        if delay > 0:
            await asyncio.sleep(delay)
        async with sem:
            print(f"  Starting {entry['id']} ({entry['domain']})...")
            r = await run_scenario(client, entry)
            status = "OK" if "error" not in r else f"FAIL: {r['error'][:50]}"
            print(f"  Finished {entry['id']}: {status} ({r.get('latency_s', '?')}s)")
            return r

    async with httpx.AsyncClient() as client:
        tasks = [run_with_sem(client, entry) for entry in DOMAIN_QUERIES]
        results = await asyncio.gather(*tasks)

    results = list(results)

    # Save raw results
    # Strip full responses before saving (too large for JSON file)
    save_results = []
    for r in results:
        save_r = {k: v for k, v in r.items() if k != "_full_response"}
        save_results.append(save_r)

    with open(args.output, "w") as f:
        json.dump(
            {
                "timestamp": datetime.now().isoformat(),
                "query_count": len(DOMAIN_QUERIES),
                "results": save_results,
            },
            f,
            indent=2,
            default=str,
        )
    print(f"\nRaw results saved to {args.output}")

    # LLM-as-judge scoring (optional)
    if args.llm_judge:
        openai_key = os.getenv("OPENAI_API_KEY", "")
        if not openai_key:
            print("\nWARNING: OPENAI_API_KEY not set, skipping LLM judge")
        else:
            print(
                f"\nRunning LLM judges (JAG + DAPSE) on {len([r for r in results if 'error' not in r])} results..."
            )
            for r in results:
                if "error" in r:
                    continue
                # Load the full response from the raw result
                try:
                    full_resp = r.get("_full_response", r)
                    llm_scores = asyncio.run(score_with_llm(full_resp, openai_key))
                    r["llm_judge"] = llm_scores
                    jag = llm_scores.get("jag", {}).get("overall_usefulness", "?")
                    dapse = llm_scores.get("dapse", {}).get("overall_usefulness", "?")
                    print(f"  {r['id']}: JAG={jag}/10 DAPSE={dapse}/10")
                except Exception as e:
                    print(f"  {r['id']}: LLM judge failed ({e})")

            # Save updated results with LLM scores
            with open(args.output, "w") as f:
                json.dump(
                    {
                        "timestamp": datetime.now().isoformat(),
                        "query_count": len(DOMAIN_QUERIES),
                        "results": results,
                    },
                    f,
                    indent=2,
                    default=str,
                )

    # Print report
    print_domain_report(results)


if __name__ == "__main__":
    asyncio.run(main())
