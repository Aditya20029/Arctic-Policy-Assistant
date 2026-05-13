#!/usr/bin/env python3
"""A/B test: full scenario pipeline WITH vs WITHOUT reranking.

Runs 3 demo scenarios through the complete pipeline twice:
  A) RERANK_ENABLED = True  (default — gpt-5-nano cross-encoder)
  B) RERANK_ENABLED = False (retrieval order only)

Compares output quality: evidence count, citation count, key findings,
executive summary length, and reranker-specific diagnostics.

Usage:
    python scripts/eval_rerank_ab.py
"""

import asyncio
import json
import sys
import time
from contextlib import nullcontext as _nullcontext
from pathlib import Path

# Ensure project root is importable
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dotenv import load_dotenv

load_dotenv()


SCENARIOS = [
    {
        "label": "NSR Military Transit",
        "text": (
            "Russia sends military icebreakers through the Northern Sea Route "
            "near Norwegian waters, claiming sovereign transit rights under "
            "Russian domestic law."
        ),
        "countries": ["Russia", "Norway"],
    },
    {
        "label": "Svalbard Fishing Dispute",
        "text": (
            "Norway detains a Spanish fishing vessel in the Svalbard fisheries "
            "protection zone for violating catch quotas."
        ),
        "countries": ["Norway"],
    },
    {
        "label": "China Svalbard Research",
        "text": (
            "China establishes a new polar research station in Svalbard and "
            "begins conducting dual-use oceanographic and seabed mapping surveys "
            "near Norway's continental shelf claim area."
        ),
        "countries": ["China", "Norway"],
    },
]


def extract_quality_metrics(result: dict) -> dict:
    """Extract comparable quality metrics from a pipeline result."""
    assessments = result.get("assessments", [])
    citations = result.get("citation_details", [])
    key_findings = result.get("key_findings", [])
    exec_summary = result.get("executive_summary", "")
    diag = result.get("diagnostics", {})

    # Evidence quality
    evidence_chunks = diag.get("evidence_chunks_used", 0)
    reranked = diag.get("reranked", False)
    rerank_scores = diag.get("rerank_score_summary", {})

    # Citation diversity
    unique_sources = set()
    for c in citations:
        unique_sources.add(c.get("source_id", ""))

    # Assessment quality
    avg_confidence = 0
    if assessments:
        confs = [
            a.get("confidence", 0)
            for a in assessments
            if isinstance(a.get("confidence"), (int, float))
        ]
        avg_confidence = sum(confs) / len(confs) if confs else 0

    # Trust summary
    trust = result.get("trust_summary", {})

    return {
        "assessments": len(assessments),
        "avg_confidence": round(avg_confidence, 3),
        "citations": len(citations),
        "unique_sources": len(unique_sources),
        "key_findings": len(key_findings),
        "exec_summary_len": len(exec_summary),
        "evidence_chunks": evidence_chunks,
        "reranked": reranked,
        "rerank_scores": rerank_scores,
        "trust_overall": trust.get("overall_score", 0),
        "trust_evidence_quality": trust.get("evidence_quality", 0),
        "trust_source_authority": trust.get("source_authority", 0),
        "claim_audit_pass_rate": trust.get("claim_audit_pass_rate"),
    }


async def run_scenario(scenario: dict, rerank_enabled: bool) -> dict:
    """Run a single scenario through the full pipeline."""
    from unittest.mock import patch
    from app.scenario_pipeline import run_scenario_pipeline

    run_id = f"ab_{'rerank' if rerank_enabled else 'norerank'}_{int(time.time())}"

    # Minimal parse result (skip LLM parsing — use known countries/actions)
    actions = [{"action": scenario["text"], "type": "military_transit"}]

    # When reranking disabled, mock the reranker to return pack unchanged
    async def _noop_rerank(_key, _query, pack, **kwargs):
        return pack

    ctx = (
        patch("app.scenario_pipeline.rerank_chunks", side_effect=_noop_rerank)
        if not rerank_enabled
        else _nullcontext()
    )
    t0 = time.time()
    with ctx:
        result = await run_scenario_pipeline(
            scenario_text=scenario["text"],
            scenario_summary=scenario["text"][:200],
            actions=actions,
            countries=scenario["countries"],
            use_web=False,
            include_evidence=True,
            run_id=run_id,
            risk_profile="balanced",
        )
    elapsed = time.time() - t0

    metrics = extract_quality_metrics(result)
    metrics["elapsed_s"] = round(elapsed, 1)
    metrics["label"] = scenario["label"]
    metrics["rerank_enabled"] = rerank_enabled

    return metrics


async def main():
    print("=" * 70)
    print("  RERANK A/B TEST — Full Scenario Pipeline")
    print("=" * 70)
    print()

    results_a = []  # rerank ON
    results_b = []  # rerank OFF

    for i, scenario in enumerate(SCENARIOS):
        print(f"\n{'─' * 60}")
        print(f"  Scenario {i + 1}/{len(SCENARIOS)}: {scenario['label']}")
        print(f"{'─' * 60}")

        # Run A (rerank ON)
        print("  [A] Running WITH reranking...", end="", flush=True)
        try:
            ma = await run_scenario(scenario, rerank_enabled=True)
            results_a.append(ma)
            print(f" done ({ma['elapsed_s']}s)")
        except Exception as e:
            print(f" FAILED: {e}")
            results_a.append(
                {"label": scenario["label"], "error": str(e), "rerank_enabled": True}
            )

        # Run B (rerank OFF)
        print("  [B] Running WITHOUT reranking...", end="", flush=True)
        try:
            mb = await run_scenario(scenario, rerank_enabled=False)
            results_b.append(mb)
            print(f" done ({mb['elapsed_s']}s)")
        except Exception as e:
            print(f" FAILED: {e}")
            results_b.append(
                {"label": scenario["label"], "error": str(e), "rerank_enabled": False}
            )

    # ── Print comparison ──
    print("\n\n" + "=" * 70)
    print("  COMPARISON: Rerank ON (A) vs OFF (B)")
    print("=" * 70)

    header = (
        f"{'Metric':<30} {'A (rerank ON)':>15} {'B (rerank OFF)':>15} {'Delta':>10}"
    )

    for i, scenario in enumerate(SCENARIOS):
        a = results_a[i] if i < len(results_a) else {}
        b = results_b[i] if i < len(results_b) else {}

        if "error" in a or "error" in b:
            print(f"\n  {scenario['label']}: SKIPPED (error)")
            continue

        print(f"\n  ┌─ {scenario['label']}")
        print(f"  │  {header}")
        print(f"  │  {'─' * 70}")

        compare_keys = [
            ("assessments", "Assessments"),
            ("avg_confidence", "Avg Confidence"),
            ("citations", "Citations"),
            ("unique_sources", "Unique Sources"),
            ("key_findings", "Key Findings"),
            ("exec_summary_len", "Exec Summary (chars)"),
            ("evidence_chunks", "Evidence Chunks"),
            ("trust_overall", "Trust Score"),
            ("trust_evidence_quality", "Evidence Quality"),
            ("trust_source_authority", "Source Authority"),
            ("elapsed_s", "Time (seconds)"),
        ]

        for key, label in compare_keys:
            va = a.get(key, "—")
            vb = b.get(key, "—")
            if isinstance(va, (int, float)) and isinstance(vb, (int, float)):
                delta = va - vb
                sign = "+" if delta > 0 else ""
                delta_str = (
                    f"{sign}{delta:.3f}"
                    if isinstance(delta, float)
                    else f"{sign}{delta}"
                )
            else:
                delta_str = "—"
            print(f"  │  {label:<30} {str(va):>15} {str(vb):>15} {delta_str:>10}")

        # Rerank-specific info
        if a.get("rerank_scores"):
            rs = a["rerank_scores"]
            print(
                f"  │  {'Rerank Score Range':<30} {rs.get('min', '?'):.3f}–{rs.get('max', '?'):.3f}{'':>15} {'':>10}"
            )
        print("  └─")

    # ── Summary ──
    print(f"\n{'=' * 70}")
    print("  AGGREGATE SUMMARY")
    print(f"{'=' * 70}")

    valid_a = [r for r in results_a if "error" not in r]
    valid_b = [r for r in results_b if "error" not in r]

    if valid_a and valid_b:
        for key, label in [
            ("avg_confidence", "Mean Confidence"),
            ("trust_overall", "Mean Trust Score"),
            ("trust_evidence_quality", "Mean Evidence Quality"),
            ("trust_source_authority", "Mean Source Authority"),
            ("unique_sources", "Mean Unique Sources"),
            ("elapsed_s", "Mean Time (s)"),
        ]:
            mean_a = sum(r.get(key, 0) for r in valid_a) / len(valid_a)
            mean_b = sum(r.get(key, 0) for r in valid_b) / len(valid_b)
            delta = mean_a - mean_b
            sign = "+" if delta > 0 else ""
            print(f"  {label:<30} A={mean_a:.3f}  B={mean_b:.3f}  Δ={sign}{delta:.3f}")

    # Save raw results
    out_path = Path("eval_runs/rerank_ab_results.json")
    out_path.parent.mkdir(exist_ok=True)
    with open(out_path, "w") as f:
        json.dump(
            {"rerank_on": results_a, "rerank_off": results_b}, f, indent=2, default=str
        )
    print(f"\n  Raw results saved to {out_path}")


if __name__ == "__main__":
    asyncio.run(main())
