"""
Arctic Policy Intelligence Engine — Quality Evaluation Suite

Three automated tests + web diagnostics:
  1. A/B Ablation:      web-on vs web-off, compare risk/stance/citations
  2. Provenance Scoring: % evals with KB citations, web citations, no-URL synthetic
  3. Stability Check:    run N times, measure variance in risk/stance

Usage:
  PYTHONPATH=src python evaluation/eval_quality.py                 # stub mode (fast)
  PYTHONPATH=src python evaluation/eval_quality.py --live          # live LLM mode
  PYTHONPATH=src python evaluation/eval_quality.py --live --runs 3 # 3 stability runs
  PYTHONPATH=src python evaluation/eval_quality.py --report        # write JSON+MD reports
"""

import json
import os
import sys
import time
import statistics
from datetime import datetime, timezone
from collections import defaultdict

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_SRC = os.path.join(_ROOT, "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)


# ─── Scenarios (subset of benchmark GT for speed) ─────────────

SCENARIOS = [
    {
        "id": "QA-001",
        "name": "Russia NSR Military Enforcement",
        "scenario": "Russia deploys military icebreaker fleet to enforce Northern Sea Route transit restrictions, requiring all foreign vessels to obtain Russian permits and submit to Russian naval escort through the passage",
        "countries": ["United States", "Russia", "Canada", "Norway"],
    },
    {
        "id": "QA-002",
        "name": "US Bering Strait Patrol",
        "scenario": "US deploys Coast Guard icebreakers to enforce fishing regulations in the Bering Strait and restricts foreign vessel transit",
        "countries": ["United States", "Russia", "Canada", "Norway"],
    },
    {
        "id": "QA-003",
        "name": "Denmark Hans Island Station",
        "scenario": "Denmark establishes a permanent military monitoring station on Hans Island following the 2022 bilateral agreement with Canada that divided sovereignty of the island",
        "countries": ["Denmark", "Canada", "United States"],
    },
]


# ─── Helpers ──────────────────────────────────────────────────

def _create_engine(live: bool):
    """Create engine in live or stub mode."""
    from pipeline.arctic_pipeline import ArcticPolicyEngine
    from config.settings import PipelineConfig

    if live:
        config = PipelineConfig.from_env()
    else:
        config = PipelineConfig()
        config.metadata_store.db_path = ":memory:"
        config.observability.audit_db_path = ":memory:"
        config.observability.warehouse_db_path = ":memory:"
        config.indexing.embedder_type = "stub"
        config.indexing.vector_store_type = "stub"
        config.extraction.llm_provider = "none"
        config.generation.llm_provider = "none"
        config.generation.fact_extraction_provider = "none"
    return ArcticPolicyEngine(config)


def _run_scenario(engine, scenario_def, enable_web):
    """Run a single scenario and return structured diagnostics."""
    t0 = time.time()
    result = engine.run_scenario(
        scenario_def["scenario"],
        countries=scenario_def["countries"],
        enable_web_search=enable_web,
    )
    elapsed = time.time() - t0

    report = result.compliance_report
    latencies = result.stage_latencies or {}

    # Evaluation details
    evals = []
    for ev in result.evaluations:
        if hasattr(ev, "to_dict"):
            d = ev.to_dict()
        elif isinstance(ev, dict):
            d = ev
        else:
            d = ev.__dict__
        evals.append(d)

    # Provenance extraction
    kb_cited = 0
    web_cited = 0
    no_url_synthetic = 0
    uncited = 0
    for e in evals:
        citations = e.get("citations", [])
        if citations:
            kb_cited += 1
        else:
            uncited += 1

    # Web references
    web_refs = result.web_references or []
    for ref in web_refs:
        url = ref.get("url", "") if isinstance(ref, dict) else getattr(ref, "url", "")
        if url:
            web_cited += 1
        else:
            no_url_synthetic += 1

    # Stances
    stances = {}
    for e in evals:
        country = e.get("country", "?")
        stances[country] = {
            "evaluation": e.get("evaluation", "?"),
            "us_stance": e.get("us_stance", "?"),
            "confidence": e.get("confidence", 0),
        }

    return {
        "id": scenario_def["id"],
        "name": scenario_def["name"],
        "enable_web_search": enable_web,
        "elapsed_s": round(elapsed, 2),
        "risk_score": report.risk_score if report else 0,
        "risk_level": report.risk_level if report else "unknown",
        "total_violations": report.total_violations if report else 0,
        "total_supports": report.total_supports if report else 0,
        "num_evaluations": len(evals),
        "stances": stances,
        "provenance": {
            "evals_with_kb_citations": kb_cited,
            "web_refs_with_url": web_cited,
            "web_refs_no_url_synthetic": no_url_synthetic,
            "evals_uncited": uncited,
        },
        "web_diagnostics": {
            "web_search_latency_s": latencies.get("web_search", 0),
            "web_sources_count": len(web_refs),
            "web_timeouts": getattr(engine, "_web_timeouts", 0),
        },
        "latencies": {k: round(v, 3) for k, v in latencies.items()},
    }


# ─── Test 1: A/B Ablation ────────────────────────────────────

def run_ab_ablation(engine, scenarios):
    """Run each scenario with web on and off, compare deltas."""
    print("\n" + "=" * 60)
    print("TEST 1: A/B ABLATION (web-on vs web-off)")
    print("=" * 60)

    results = []
    for sc in scenarios:
        print(f"\n  [{sc['id']}] {sc['name']}")

        r_off = _run_scenario(engine, sc, enable_web=False)
        print(f"    web-OFF: risk={r_off['risk_score']:.0f} ({r_off['risk_level']}), "
              f"violations={r_off['total_violations']}, time={r_off['elapsed_s']:.1f}s")

        r_on = _run_scenario(engine, sc, enable_web=True)
        print(f"    web-ON:  risk={r_on['risk_score']:.0f} ({r_on['risk_level']}), "
              f"violations={r_on['total_violations']}, time={r_on['elapsed_s']:.1f}s")

        # Compute deltas
        risk_delta = r_on["risk_score"] - r_off["risk_score"]
        violation_delta = r_on["total_violations"] - r_off["total_violations"]

        # Stance changes
        stance_changes = []
        for country in set(list(r_on["stances"]) + list(r_off["stances"])):
            s_on = r_on["stances"].get(country, {})
            s_off = r_off["stances"].get(country, {})
            if s_on.get("evaluation") != s_off.get("evaluation") or s_on.get("us_stance") != s_off.get("us_stance"):
                stance_changes.append({
                    "country": country,
                    "eval_off": s_off.get("evaluation", "?"),
                    "eval_on": s_on.get("evaluation", "?"),
                    "stance_off": s_off.get("us_stance", "?"),
                    "stance_on": s_on.get("us_stance", "?"),
                })

        web_had_data = r_on["web_diagnostics"]["web_sources_count"] > 0

        comparison = {
            "id": sc["id"],
            "name": sc["name"],
            "risk_delta": round(risk_delta, 2),
            "violation_delta": violation_delta,
            "stance_changes": stance_changes,
            "web_had_data": web_had_data,
            "web_sources": r_on["web_diagnostics"]["web_sources_count"],
            "web_latency_s": r_on["web_diagnostics"]["web_search_latency_s"],
            "web_timeouts": r_on["web_diagnostics"]["web_timeouts"],
            "provenance_on": r_on["provenance"],
            "provenance_off": r_off["provenance"],
            "time_on": r_on["elapsed_s"],
            "time_off": r_off["elapsed_s"],
        }
        results.append(comparison)

        print(f"    DELTA:   risk={risk_delta:+.0f}, violations={violation_delta:+d}, "
              f"stance_changes={len(stance_changes)}, web_data={'yes' if web_had_data else 'NO'}")

    return results


# ─── Test 2: Provenance Scoring ───────────────────────────────

def run_provenance_scoring(engine, scenarios):
    """Track citation sources per evaluation."""
    print("\n" + "=" * 60)
    print("TEST 2: PROVENANCE SCORING")
    print("=" * 60)

    results = []
    totals = {"kb_cited": 0, "web_url": 0, "web_synthetic": 0, "uncited": 0, "total_evals": 0}

    for sc in scenarios:
        r = _run_scenario(engine, sc, enable_web=True)
        prov = r["provenance"]

        totals["kb_cited"] += prov["evals_with_kb_citations"]
        totals["web_url"] += prov["web_refs_with_url"]
        totals["web_synthetic"] += prov["web_refs_no_url_synthetic"]
        totals["uncited"] += prov["evals_uncited"]
        totals["total_evals"] += r["num_evaluations"]

        results.append({
            "id": sc["id"],
            "name": sc["name"],
            "num_evals": r["num_evaluations"],
            "provenance": prov,
            "web_diagnostics": r["web_diagnostics"],
        })

        print(f"  [{sc['id']}] {sc['name']}: "
              f"KB={prov['evals_with_kb_citations']}, "
              f"web_url={prov['web_refs_with_url']}, "
              f"synthetic={prov['web_refs_no_url_synthetic']}, "
              f"uncited={prov['evals_uncited']}")

    te = max(totals["total_evals"], 1)
    summary = {
        "pct_kb_cited": round(100 * totals["kb_cited"] / te, 1),
        "pct_web_url": round(100 * totals["web_url"] / max(totals["web_url"] + totals["web_synthetic"], 1), 1),
        "pct_uncited": round(100 * totals["uncited"] / te, 1),
        "totals": totals,
    }

    print(f"\n  SUMMARY: {summary['pct_kb_cited']}% KB-cited, "
          f"{summary['pct_uncited']}% uncited, "
          f"{summary['pct_web_url']}% web results have real URLs")

    return {"per_scenario": results, "summary": summary}


# ─── Test 3: Stability Check ─────────────────────────────────

def run_stability_check(engine, scenarios, num_runs=3):
    """Run each scenario N times, measure variance."""
    print("\n" + "=" * 60)
    print(f"TEST 3: STABILITY CHECK ({num_runs} runs per scenario)")
    print("=" * 60)

    results = []
    for sc in scenarios:
        print(f"\n  [{sc['id']}] {sc['name']}")
        risk_scores = []
        stances_per_run = []

        for run_i in range(num_runs):
            r = _run_scenario(engine, sc, enable_web=False)
            risk_scores.append(r["risk_score"])
            stances_per_run.append(r["stances"])
            print(f"    run {run_i+1}: risk={r['risk_score']:.0f} ({r['risk_level']})")

        # Risk variance
        risk_mean = statistics.mean(risk_scores)
        risk_stdev = statistics.stdev(risk_scores) if len(risk_scores) > 1 else 0
        risk_range = max(risk_scores) - min(risk_scores)

        # Stance stability: count how many countries changed evaluation across runs
        all_countries = set()
        for s in stances_per_run:
            all_countries.update(s.keys())

        unstable_countries = []
        for country in sorted(all_countries):
            evals_seen = set()
            for s in stances_per_run:
                if country in s:
                    evals_seen.add(s[country].get("evaluation", "?"))
            if len(evals_seen) > 1:
                unstable_countries.append({"country": country, "evaluations_seen": sorted(evals_seen)})

        stable = len(unstable_countries) == 0

        scenario_result = {
            "id": sc["id"],
            "name": sc["name"],
            "num_runs": num_runs,
            "risk_scores": risk_scores,
            "risk_mean": round(risk_mean, 2),
            "risk_stdev": round(risk_stdev, 2),
            "risk_range": risk_range,
            "unstable_countries": unstable_countries,
            "stable": stable,
        }
        results.append(scenario_result)

        status = "STABLE" if stable else f"UNSTABLE ({len(unstable_countries)} countries vary)"
        print(f"    => mean={risk_mean:.1f}, stdev={risk_stdev:.1f}, range={risk_range:.0f}, {status}")

    return results


# ─── Report Generation ────────────────────────────────────────

def generate_report(all_results, output_dir=None):
    """Write JSON + Markdown reports."""
    output_dir = output_dir or os.path.join(_ROOT, "evaluation", "results")
    os.makedirs(output_dir, exist_ok=True)

    # JSON
    json_path = os.path.join(output_dir, "quality_report.json")
    with open(json_path, "w") as f:
        json.dump(all_results, f, indent=2, default=str)

    # Markdown
    md_path = os.path.join(output_dir, "quality_report.md")
    lines = []
    lines.append("# Arctic Policy Engine — Quality Evaluation Report")
    lines.append("")
    lines.append(f"**Generated:** {all_results['timestamp']}")
    lines.append(f"**Mode:** {'Live' if all_results.get('live') else 'Stub'}")
    lines.append("")

    # A/B Ablation
    lines.append("## 1. A/B Ablation (Web-On vs Web-Off)")
    lines.append("")
    lines.append("| Scenario | Risk Delta | Violation Delta | Stance Changes | Web Data | Web Sources | Web Latency |")
    lines.append("|----------|-----------|-----------------|----------------|----------|-------------|-------------|")
    for ab in all_results.get("ab_ablation", []):
        lines.append(
            f"| {ab['name'][:35]} | {ab['risk_delta']:+.0f} | {ab['violation_delta']:+d} | "
            f"{len(ab['stance_changes'])} | {'Yes' if ab['web_had_data'] else 'No'} | "
            f"{ab['web_sources']} | {ab['web_latency_s']:.1f}s |"
        )
    lines.append("")

    # Stance change details
    for ab in all_results.get("ab_ablation", []):
        if ab["stance_changes"]:
            lines.append(f"**{ab['name']}** stance changes:")
            lines.append("")
            lines.append("| Country | Eval (off) | Eval (on) | Stance (off) | Stance (on) |")
            lines.append("|---------|-----------|-----------|-------------|-------------|")
            for sc in ab["stance_changes"]:
                lines.append(f"| {sc['country']} | {sc['eval_off']} | {sc['eval_on']} | {sc['stance_off']} | {sc['stance_on']} |")
            lines.append("")

    # Provenance
    prov = all_results.get("provenance", {})
    summary = prov.get("summary", {})
    lines.append("## 2. Provenance Scoring")
    lines.append("")
    lines.append(f"- **{summary.get('pct_kb_cited', 0)}%** of evaluations have KB citations")
    lines.append(f"- **{summary.get('pct_uncited', 0)}%** of evaluations are uncited")
    lines.append(f"- **{summary.get('pct_web_url', 0)}%** of web results have real URLs (vs synthetic summaries)")
    lines.append("")

    lines.append("| Scenario | Evals | KB Cited | Web URL | Synthetic | Uncited |")
    lines.append("|----------|-------|----------|---------|-----------|---------|")
    for ps in prov.get("per_scenario", []):
        p = ps["provenance"]
        lines.append(
            f"| {ps['name'][:35]} | {ps['num_evals']} | {p['evals_with_kb_citations']} | "
            f"{p['web_refs_with_url']} | {p['web_refs_no_url_synthetic']} | {p['evals_uncited']} |"
        )
    lines.append("")

    # Stability
    lines.append("## 3. Stability Check")
    lines.append("")
    lines.append("| Scenario | Runs | Mean Risk | Stdev | Range | Stable |")
    lines.append("|----------|------|-----------|-------|-------|--------|")
    for st in all_results.get("stability", []):
        stable_str = "Yes" if st["stable"] else f"No ({len(st['unstable_countries'])} vary)"
        lines.append(
            f"| {st['name'][:35]} | {st['num_runs']} | {st['risk_mean']:.1f} | "
            f"{st['risk_stdev']:.1f} | {st['risk_range']:.0f} | {stable_str} |"
        )
    lines.append("")

    for st in all_results.get("stability", []):
        if st["unstable_countries"]:
            lines.append(f"**{st['name']}** unstable countries:")
            lines.append("")
            for uc in st["unstable_countries"]:
                lines.append(f"- **{uc['country']}**: evaluations seen = {', '.join(uc['evaluations_seen'])}")
            lines.append("")

    # Pass/fail thresholds
    lines.append("## Pass/Fail Thresholds")
    lines.append("")
    lines.append("| Metric | Threshold | Description |")
    lines.append("|--------|-----------|-------------|")
    lines.append("| Risk stdev | < 10 | Low variance across repeated runs |")
    lines.append("| Stance stability | 0 unstable countries | Same evaluation every run |")
    lines.append("| KB citation rate | > 50% | Majority of evals have KB citations |")
    lines.append("| Uncited rate | < 30% | Few evals lack any citation |")
    lines.append("| Web influence | risk_delta != 0 OR stance_changes > 0 | Web context affects output |")
    lines.append("")

    lines.append("---")
    lines.append("*Arctic Policy Intelligence Engine v5 — Quality Evaluation Suite*")

    with open(md_path, "w") as f:
        f.write("\n".join(lines))

    print(f"\n  Reports saved:")
    print(f"    JSON:     {json_path}")
    print(f"    Markdown: {md_path}")

    return {"json": json_path, "markdown": md_path}


# ─── CLI ──────────────────────────────────────────────────────

def main():
    import argparse

    parser = argparse.ArgumentParser(description="Arctic Policy Engine Quality Evaluation")
    parser.add_argument("--live", action="store_true", help="Use live LLM mode (needs API key)")
    parser.add_argument("--runs", type=int, default=3, help="Number of stability runs per scenario (default: 3)")
    parser.add_argument("--report", action="store_true", help="Write JSON + Markdown reports")
    args = parser.parse_args()

    print("=" * 60)
    print("ARCTIC POLICY ENGINE — QUALITY EVALUATION")
    print("=" * 60)

    engine = _create_engine(live=args.live)
    mode = "LIVE" if args.live else "STUB"
    print(f"  Mode: {mode}")
    print(f"  Scenarios: {len(SCENARIOS)}")
    print(f"  Stability runs: {args.runs}")

    all_results = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "live": args.live,
        "stability_runs": args.runs,
    }

    # Test 1
    all_results["ab_ablation"] = run_ab_ablation(engine, SCENARIOS)

    # Test 2
    all_results["provenance"] = run_provenance_scoring(engine, SCENARIOS)

    # Test 3
    all_results["stability"] = run_stability_check(engine, SCENARIOS, num_runs=args.runs)

    # Summary
    print("\n" + "=" * 60)
    print("QUALITY EVALUATION SUMMARY")
    print("=" * 60)

    ab = all_results["ab_ablation"]
    prov_summary = all_results["provenance"]["summary"]
    stab = all_results["stability"]

    web_influenced = sum(1 for a in ab if a["risk_delta"] != 0 or len(a["stance_changes"]) > 0)
    all_stable = all(s["stable"] for s in stab)

    print(f"  A/B Ablation:   {web_influenced}/{len(ab)} scenarios changed by web context")
    print(f"  Provenance:     {prov_summary.get('pct_kb_cited', 0)}% KB-cited, "
          f"{prov_summary.get('pct_uncited', 0)}% uncited")
    print(f"  Stability:      {'ALL STABLE' if all_stable else 'SOME UNSTABLE'} "
          f"(mean stdev={statistics.mean(s['risk_stdev'] for s in stab):.1f})")

    # Reports
    if args.report:
        generate_report(all_results)

    print("=" * 60)


if __name__ == "__main__":
    main()
