#!/usr/bin/env python3
"""Phase 4 pipeline evaluation — 20 queries across query types.

Sends queries to /chat and extracts Phase 4 diagnostics:
- curated_boosted_count, expression_type_boosted_count, tier1_override_applied
- authority_diversity_weak (pre-gate)
- reranker authority_hint presence
- authority multiplier counts breakdown
"""

import json
import time

import requests

BASE = "http://localhost:8000"

QUESTIONS = [
    # ── legal_provision (should trigger tier1 override 1.15x + expression type) ──
    {
        "q": "What does UNCLOS Article 76 say about continental shelf claims?",
        "label": "legal_provision",
        "countries": ["Russia"],
    },
    {
        "q": "What are the legal provisions of the Svalbard Treaty?",
        "label": "legal_provision",
        "countries": ["Norway"],
    },
    {
        "q": "What does the IMO Polar Code require for Arctic shipping?",
        "label": "legal_provision",
        "countries": [],
    },
    {
        "q": "What are Russia's legal obligations under the UN Fish Stocks Agreement in Arctic waters?",
        "label": "legal_provision",
        "countries": ["Russia"],
    },
    {
        "q": "What provisions does UNCLOS Part XI contain about deep seabed mining?",
        "label": "legal_provision",
        "countries": [],
    },
    # ── factual (should trigger authority hint for official sources) ──
    {
        "q": "How many icebreakers does Russia currently operate in the Arctic?",
        "label": "factual",
        "countries": ["Russia"],
    },
    {
        "q": "What is China's current investment in Arctic infrastructure?",
        "label": "factual",
        "countries": ["China"],
    },
    {
        "q": "What military bases has Russia established along the Northern Sea Route?",
        "label": "factual",
        "countries": ["Russia"],
    },
    {
        "q": "How much cargo transited the Northern Sea Route in 2023?",
        "label": "factual",
        "countries": ["Russia"],
    },
    {
        "q": "What are Canada's current search and rescue capabilities in the Arctic?",
        "label": "factual",
        "countries": ["Canada"],
    },
    # ── comparison (should NOT trigger tier1 override) ──
    {
        "q": "Compare Russian and Norwegian approaches to Arctic continental shelf claims",
        "label": "comparison",
        "countries": ["Russia", "Norway"],
    },
    {
        "q": "How do US and Canadian policies differ on Northwest Passage sovereignty?",
        "label": "comparison",
        "countries": ["United States", "Canada"],
    },
    {
        "q": "Compare Arctic Council and NATO approaches to Arctic security",
        "label": "comparison",
        "countries": [],
    },
    # ── analytical (should boost analysis sources) ──
    {
        "q": "What are the strategic implications of Russia's Arctic militarization?",
        "label": "analytical",
        "countries": ["Russia"],
    },
    {
        "q": "How does climate change affect Arctic maritime boundary disputes?",
        "label": "analytical",
        "countries": [],
    },
    {
        "q": "What are the geopolitical risks of China's Polar Silk Road initiative?",
        "label": "analytical",
        "countries": ["China"],
    },
    # ── temporal-constrained (test timeframe + metadata interaction) ──
    {
        "q": "What Arctic policy changes has Russia made since 2020?",
        "label": "temporal",
        "countries": ["Russia"],
        "timeframe": "post-2020",
    },
    {
        "q": "What were Norway's Arctic strategy updates in 2022-2024?",
        "label": "temporal",
        "countries": ["Norway"],
        "timeframe": "2022-2024",
    },
    # ── broad/exploratory ──
    {
        "q": "What is the current state of Arctic governance?",
        "label": "broad",
        "countries": [],
    },
    {
        "q": "What environmental regulations apply to Arctic oil and gas extraction?",
        "label": "broad",
        "countries": [],
    },
]


def run_query(q_obj: dict, idx: int) -> dict:
    payload = {
        "question": q_obj["q"],
        "country_filter": q_obj.get("countries", []),
    }
    t0 = time.time()
    try:
        resp = requests.post(f"{BASE}/chat", json=payload, timeout=60)
        elapsed = time.time() - t0
        if resp.status_code != 200:
            return {
                "idx": idx,
                "label": q_obj["label"],
                "error": f"HTTP {resp.status_code}",
                "elapsed": elapsed,
            }
        data = resp.json()
    except Exception as e:
        return {
            "idx": idx,
            "label": q_obj["label"],
            "error": str(e),
            "elapsed": time.time() - t0,
        }

    diag = data.get("diagnostics", {})
    status = data.get("status", "?")
    is_insufficient = (
        diag.get("insufficient_evidence", False) or status == "insufficient_evidence"
    )

    # Pre-gate signals (nested under gate_signals when insufficient, or pre_gate_signals when ok)
    gate_signals = diag.get("gate_signals") or diag.get("pre_gate_signals") or {}

    result = {
        "idx": idx,
        "label": q_obj["label"],
        "question": q_obj["q"][:80],
        "elapsed": round(elapsed, 1),
        "status": status,
        "query_type": diag.get("query_type", "?"),
        "citations": len(data.get("citations", [])),
        "insufficient": is_insufficient,
        # Pre-gate
        "authority_diversity_weak": gate_signals.get("authority_diversity_weak"),
        "top5_publisher_types": gate_signals.get("top5_publisher_types"),
        "gate_reason": diag.get("gate_reason"),
        # Authority multipliers (only present when gate passes)
        "authority_multiplier_counts": diag.get("authority_multiplier_counts"),
        "curated_boosted_count": diag.get("curated_boosted_count"),
        "expression_type_boosted_count": diag.get("expression_type_boosted_count"),
        "tier1_override_applied": diag.get("tier1_override_applied"),
        # Reranker
        "reranked": diag.get("reranked"),
        # Authority examples
        "authority_examples": diag.get("authority_multiplier_examples", [])[:2],
        # Timeframe
        "timeframe_applied": diag.get("timeframe_applied"),
        "timeframe_penalty_count": diag.get("timeframe_penalty_count"),
    }
    return result


def main():
    print(f"{'=' * 80}")
    print("Phase 4: Structural Metadata Scoring — Pipeline Evaluation (20 queries)")
    print(f"{'=' * 80}\n")

    results = []
    for i, q in enumerate(QUESTIONS):
        label = f"[{i + 1:2d}/20] {q['label']:18s}"
        print(f"{label} | {q['q'][:60]}...", end="", flush=True)
        r = run_query(q, i + 1)
        results.append(r)
        if "error" in r:
            print(f" ERROR: {r['error']}")
        else:
            tag = "INSUFF" if r.get("insufficient") else f"cites={r['citations']}"
            print(f" {r['elapsed']}s | qt={r['query_type']} | {tag}")

    print(f"\n{'=' * 80}")
    print("PHASE 4 DIAGNOSTICS SUMMARY")
    print(f"{'=' * 80}\n")

    ok_results = [r for r in results if "error" not in r]
    succeeded = [r for r in ok_results if not r.get("insufficient")]
    failed = [r for r in ok_results if r.get("insufficient")]

    print(f"Queries succeeded: {len(succeeded)}/{len(ok_results)}")
    print(f"Queries insufficient: {len(failed)}/{len(ok_results)}")
    for r in failed:
        print(f"  Q{r['idx']}: {r['question'][:60]} | reason={r.get('gate_reason')}")

    # ── Phase 4 diagnostics (only on succeeded queries) ──
    if succeeded:
        curated_counts = [r.get("curated_boosted_count", 0) or 0 for r in succeeded]
        print(
            f"\nCurated boosted:  min={min(curated_counts)}, max={max(curated_counts)}, avg={sum(curated_counts) / len(curated_counts):.1f}"
        )

        expr_counts = [
            r.get("expression_type_boosted_count", 0) or 0 for r in succeeded
        ]
        print(
            f"Expression type:  min={min(expr_counts)}, max={max(expr_counts)}, avg={sum(expr_counts) / len(expr_counts):.1f}"
        )

        tier1_applied = [r for r in succeeded if r.get("tier1_override_applied")]
        print(
            f"Tier1 override:   {len(tier1_applied)} queries (expected on legal_provision)"
        )
        for r in tier1_applied:
            print(f"  Q{r['idx']}: qt={r.get('query_type')} | {r['question'][:60]}")
    else:
        print("\nNo succeeded queries — Phase 4 multiplier diagnostics unavailable")

    # ── Authority diversity weak (fires on ALL queries, even insufficient) ──
    auth_div_weak = [r for r in ok_results if r.get("authority_diversity_weak")]
    print(f"\nAuthority diversity weak (pre-gate): {len(auth_div_weak)} queries")
    for r in auth_div_weak:
        print(f"  Q{r['idx']}: {r['question'][:60]}")

    # ── Authority multiplier breakdown per query ──
    print(f"\n{'─' * 80}")
    print("PER-QUERY AUTHORITY MULTIPLIER COUNTS")
    print(f"{'─' * 80}")
    for r in results:
        if "error" in r or r.get("insufficient"):
            continue
        counts = r.get("authority_multiplier_counts") or {}
        parts = []
        for k in [
            "tier1",
            "tier2",
            "tier3",
            "doc_type",
            "perspective",
            "curated",
            "expression_type",
        ]:
            v = counts.get(k, 0)
            if v:
                parts.append(f"{k}={v}")
        count_str = ", ".join(parts) if parts else "(none)"
        qt_tag = r.get("query_type", "?")
        print(f"  Q{r['idx']:2d} [{qt_tag:18s}] {count_str}")

    # ── Top authority examples with component breakdown ──
    print(f"\n{'─' * 80}")
    print("TOP AUTHORITY EXAMPLES (component breakdown)")
    print(f"{'─' * 80}")
    for r in results:
        if "error" in r or r.get("insufficient"):
            continue
        examples = r.get("authority_examples", [])
        if not examples:
            continue
        print(f"\n  Q{r['idx']:2d} [{r.get('query_type', '?'):18s}]")
        for ex in examples[:2]:
            comps = ex.get("components", {})
            comp_parts = []
            for k, v in comps.items():
                if k == "tier1_override":
                    if v:
                        comp_parts.append("tier1_override=YES")
                elif v != 1.0:
                    comp_parts.append(f"{k}={v}")
            print(
                f"    base={ex['base']:.6f} -> {ex['post']:.6f} (x{ex['multiplier']:.4f}) | {', '.join(comp_parts)}"
            )

    # ── Timeframe interaction ──
    tf_queries = [r for r in results if r.get("timeframe_applied")]
    print(f"\n{'─' * 80}")
    print(f"Timeframe applied: {len(tf_queries)} queries")
    for r in tf_queries:
        print(f"  Q{r['idx']}: penalty_count={r.get('timeframe_penalty_count', 0)}")

    # ── Timing ──
    if ok_results:  # already computed above
        times = [r["elapsed"] for r in ok_results]
        print(f"\n{'─' * 80}")
        print(
            f"Timing: min={min(times):.1f}s, max={max(times):.1f}s, avg={sum(times) / len(times):.1f}s, total={sum(times):.0f}s"
        )

    errors = [r for r in results if "error" in r]
    if errors:
        print(f"\n{'─' * 80}")
        print(f"ERRORS: {len(errors)}")
        for r in errors:
            print(f"  Q{r['idx']}: {r['error']}")

    # Save raw results
    with open("scripts/phase4_eval_results.json", "w") as f:
        json.dump(results, f, indent=2, default=str)
    print("\nRaw results saved to scripts/phase4_eval_results.json")


if __name__ == "__main__":
    main()
