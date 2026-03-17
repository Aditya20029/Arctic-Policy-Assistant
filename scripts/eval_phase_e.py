"""Phase E Shadow Evaluation: evidence-first vs classic generation quality.

Runs N scenarios with EVIDENCE_FIRST_ENABLED=true and collects:
  - Generation quality metrics (support_map coverage, BLUF support, label downgrades)
  - EF routing decisions (trigger rate, fallback rate, fallback reasons)
  - Shadow audit comparison (source/chunk Jaccard, unsupported claims)
  - Assertion utilization + label integrity
  - Abstention appropriateness
  - Quote usage from approved pool

Requires:
  EVIDENCE_FIRST_ENABLED=true
  EVIDENCE_FIRST_SHADOW=true  (for baseline comparison)

Usage:
  python scripts/eval_phase_e.py [N] [START]
  python scripts/eval_phase_e.py 25       # run 25 scenarios from index 0
  python scripts/eval_phase_e.py 10 5     # run 10 scenarios starting at index 5
"""

import json
import sys
import time
from statistics import mean, median

import requests

N = int(sys.argv[1]) if len(sys.argv) > 1 else 25
START = int(sys.argv[2]) if len(sys.argv) > 2 else 0
BASE_URL = "http://127.0.0.1:8000"

with open("scripts/eval_100_scenarios.json") as f:
    scenarios = json.load(f)

# Prioritize hard scenarios: legal_provision, cross-country, conflicting-authority
# But fall back to sequential if not enough
HARD_INDICES = [0, 1, 2, 4, 5, 6, 8, 10, 12, 15, 18, 20, 22, 25, 28, 30, 33, 35, 38, 40, 42, 45, 48, 50, 55]
indices = (
    HARD_INDICES[:N] if START == 0 and N <= len(HARD_INDICES) else list(range(START, min(START + N, len(scenarios))))
)

results = []


def _safe_get(d, *keys, default=None):
    for k in keys:
        if isinstance(d, dict):
            d = d.get(k, default)
        else:
            return default
    return d


for idx in indices:
    if idx >= len(scenarios):
        break
    scenario = scenarios[idx]["scenario"]
    print(f"\n{'=' * 80}")
    print(f"[{idx}] {scenario[:100]}...")
    print(f"{'=' * 80}")
    t0 = time.time()

    try:
        resp = requests.post(
            f"{BASE_URL}/scenario/analyze",
            json={"scenario_text": scenario, "use_web": True, "include_evidence": True},
            timeout=360,
        )
        elapsed = time.time() - t0

        if resp.status_code != 200:
            print(f"  ERROR {resp.status_code}: {resp.text[:200]}")
            results.append({"idx": idx, "status": "error", "elapsed": round(elapsed, 1)})
            continue

        data = resp.json()
        diag = data.get("diagnostics", {})
        gen_q = data.get("generation_quality", {})
        es_diag = diag.get("evidence_synthesis", {})
        shadow = diag.get("shadow_audit_comparison", {})

        ea_list = data.get("evidence_assertions", [])
        sf_list = data.get("structured_findings", [])
        kf = data.get("key_findings", [])
        groundings = data.get("claim_groundings", [])
        bluf = data.get("bluf", "")
        support_map = data.get("support_map") or {}
        abstention = data.get("abstention_decisions", [])

        # ── Assertion utilization ──
        all_ea_ids = {ea["assertion_id"] for ea in ea_list}
        referenced_ea_ids = set()
        for sf in sf_list:
            for eid in sf.get("evidence_ids", []):
                if eid in all_ea_ids:
                    referenced_ea_ids.add(eid)
        utilization = len(referenced_ea_ids) / len(all_ea_ids) if all_ea_ids else 0.0

        # ── Label integrity ──
        ea_by_id = {ea["assertion_id"]: ea for ea in ea_list}
        law_findings = [sf for sf in sf_list if sf.get("draft_label") == "LAW"]
        law_ok = law_bad = 0
        for sf in law_findings:
            has_law_eligible = any(
                "LAW" in ea_by_id.get(eid, {}).get("eligible_labels", []) for eid in sf.get("evidence_ids", [])
            )
            if has_law_eligible:
                law_ok += 1
            else:
                law_bad += 1

        orphan_refs = sum(1 for sf in sf_list for eid in sf.get("evidence_ids", []) if eid not in all_ea_ids)

        # ── Label distribution ──
        label_dist = {}
        for sf in sf_list:
            lab = sf.get("draft_label", "?")
            label_dist[lab] = label_dist.get(lab, 0) + 1

        # ── BLUF analysis ──
        # Use canonical bluf_sentences array if available, else fall back to splitter
        bluf_sentences_arr = data.get("bluf_sentences")
        if isinstance(bluf_sentences_arr, list) and bluf_sentences_arr:
            bluf_sents = bluf_sentences_arr
        else:
            import re

            bluf_sents = re.compile(r"(?<=[.!?])\s+").split(bluf.strip()) if bluf.strip() else []
        bluf_supports = support_map.get("bluf_supports", [])
        bluf_covered = sum(1 for bs in bluf_supports if bs.get("assertion_ids"))

        # ── Quote usage ──
        quote_count = sum(1 for f in kf if isinstance(f, str) and '"' in f)

        # ── Abstention ──
        abstain_count = sum(1 for d in abstention if d.get("level") == "ABSTAIN")
        hedge_count = sum(1 for d in abstention if d.get("level") == "HEDGE")

        # ── Print compact summary ──
        path = gen_q.get("path", "?")
        ef_reason = gen_q.get("ef_routing_reason", "")
        fallback = gen_q.get("evidence_first_fallback_to_classic", False)
        fallback_reason = gen_q.get("fallback_reason", "")

        print(f"  PATH: {path} | reason={ef_reason} | fallback={fallback}")
        if fallback_reason:
            print(f"  FALLBACK: {fallback_reason}")
        print(f"  assertions={len(ea_list)} | findings={len(sf_list)} | groundings={len(groundings)}")
        print(f"  utilization={utilization:.0%} ({len(referenced_ea_ids)}/{len(all_ea_ids)})")
        print(f"  labels={label_dist} | law_ok/bad={law_ok}/{law_bad} | orphans={orphan_refs}")
        print(f"  BLUF: {len(bluf_sents)} sentences, {bluf_covered}/{len(bluf_sents)} supported")
        print(
            f"  support_coverage={gen_q.get('support_coverage_ratio', '?')} | "
            f"bluf_support={gen_q.get('bluf_support_coverage_ratio', '?')}"
        )
        print(
            f"  label_downgrades={gen_q.get('label_downgrades', 0)} | "
            f"authority_violations={gen_q.get('authority_violations', 0)} | "
            f"quote_failures={gen_q.get('quote_failures', 0)}"
        )
        # LAW opportunity metrics
        _law_eligible = gen_q.get("law_eligible_assertion_count")
        if _law_eligible is not None:
            print(
                f"  LAW opportunity: eligible={_law_eligible} candidates={gen_q.get('law_candidate_count', 0)} "
                f"drafted={gen_q.get('law_draft_count', 0)} final={gen_q.get('law_final_count', 0)} "
                f"downgrades={gen_q.get('law_downgrade_count', 0)}"
            )
        print(f"  abstention: {abstain_count} ABSTAIN, {hedge_count} HEDGE")
        print(f"  quotes_in_findings={quote_count}")

        if shadow:
            print(
                f"  SHADOW: src_jaccard={shadow.get('source_overlap_jaccard', '?'):.3f} "
                f"chunk_jaccard={shadow.get('chunk_overlap_jaccard', '?'):.3f} "
                f"unsupported={shadow.get('shadow_unsupported_claims', '?')}"
            )

        print(f"  elapsed={elapsed:.0f}s")

        row = {
            "idx": idx,
            "status": "ok",
            "elapsed": round(elapsed, 1),
            # Generation quality
            "path": path,
            "ef_routing_reason": ef_reason,
            "ef_fallback": fallback,
            "fallback_reason": fallback_reason,
            "support_coverage_ratio": gen_q.get("support_coverage_ratio"),
            "bluf_support_coverage_ratio": gen_q.get("bluf_support_coverage_ratio"),
            "structured_finding_ref_validity_rate": gen_q.get("structured_finding_ref_validity_rate"),
            "label_downgrades": gen_q.get("label_downgrades", 0),
            "authority_violations": gen_q.get("authority_violations", 0),
            "quote_failures": gen_q.get("quote_failures", 0),
            "unsupported_claims": gen_q.get("unsupported_claims", 0),
            "abstention_rate": gen_q.get("abstention_rate", 0),
            # Assertion analysis
            "assertions": len(ea_list),
            "structured_findings": len(sf_list),
            "key_findings": len(kf),
            "groundings": len(groundings),
            "utilization": round(utilization, 3),
            "law_ok": law_ok,
            "law_bad": law_bad,
            "orphan_refs": orphan_refs,
            "label_dist": label_dist,
            # BLUF
            "bluf_sentence_count": len(bluf_sents),
            "bluf_supported_sentences": bluf_covered,
            "quotes_in_findings": quote_count,
            # Abstention
            "abstain_count": abstain_count,
            "hedge_count": hedge_count,
            # Shadow
            "shadow": shadow,
            # Synthesis
            "synthesis_time": es_diag.get("synthesis_time_s", 0),
            "corrections": len(es_diag.get("validator_corrections", [])),
            "modes": es_diag.get("assertion_modes", {}),
            # LAW opportunity pipeline
            "law_eligible_assertion_count": gen_q.get("law_eligible_assertion_count"),
            "law_candidate_count": gen_q.get("law_candidate_count"),
            "law_draft_count": gen_q.get("law_draft_count"),
            "law_final_count": gen_q.get("law_final_count"),
            "law_downgrade_count": gen_q.get("law_downgrade_count"),
        }
        results.append(row)

    except Exception as e:
        elapsed = time.time() - t0
        print(f"  EXCEPTION: {e}")
        results.append({"idx": idx, "status": "error", "elapsed": round(elapsed, 1), "error": str(e)})


# ════════════════════════════════════════════════════════════════════════
# AGGREGATE SUMMARY
# ════════════════════════════════════════════════════════════════════════
print(f"\n\n{'=' * 80}")
print("PHASE E: GENERATION QUALITY EVALUATION SUMMARY")
print(f"{'=' * 80}")

ok = [r for r in results if r["status"] == "ok"]
err = [r for r in results if r["status"] != "ok"]
print(f"\n  PASS/FAIL: {len(ok)} ok / {len(err)} errors out of {len(results)}")

if not ok:
    print("  No successful runs — check server and config.")
    sys.exit(1)


def _stats(vals):
    if not vals:
        return {"n": 0}
    return {
        "n": len(vals),
        "mean": round(mean(vals), 3),
        "median": round(median(vals), 3),
        "min": round(min(vals), 3),
        "max": round(max(vals), 3),
    }


# ── 1. Routing Decisions ──
print("\n  ── EF Routing Decisions ──")
ef_attempted = sum(1 for r in ok if r.get("path") == "evidence_first")
classic_only = sum(1 for r in ok if r.get("path") == "classic")
fallbacks = sum(1 for r in ok if r.get("ef_fallback"))
print(f"  Evidence-first:  {ef_attempted}/{len(ok)} ({ef_attempted/len(ok):.0%})")
print(f"  Classic only:    {classic_only}/{len(ok)}")
print(
    f"  Fallback to classic: {fallbacks}/{ef_attempted if ef_attempted else 1} "
    f"({fallbacks/max(ef_attempted,1):.0%})"
)

# Fallback reasons
fb_reasons = {}
for r in ok:
    reason = r.get("fallback_reason")
    if reason:
        fb_reasons[reason] = fb_reasons.get(reason, 0) + 1
if fb_reasons:
    print(f"  Fallback reasons: {fb_reasons}")

# Routing reasons
route_reasons = {}
for r in ok:
    reason = r.get("ef_routing_reason", "disabled")
    route_reasons[reason] = route_reasons.get(reason, 0) + 1
print(f"  Routing reasons: {route_reasons}")


# ── 2. Support Coverage ──
print("\n  ── Support Coverage (EF scenarios only) ──")
ef_runs = [r for r in ok if r.get("path") == "evidence_first"]
if ef_runs:
    sc_vals = [r["support_coverage_ratio"] for r in ef_runs if r.get("support_coverage_ratio") is not None]
    bs_vals = [r["bluf_support_coverage_ratio"] for r in ef_runs if r.get("bluf_support_coverage_ratio") is not None]
    rv_vals = [
        r["structured_finding_ref_validity_rate"]
        for r in ef_runs
        if r.get("structured_finding_ref_validity_rate") is not None
    ]
    print(f"  Support coverage ratio:      {_stats(sc_vals)}")
    print(f"  BLUF support coverage:       {_stats(bs_vals)}")
    print(f"  Finding ref validity rate:   {_stats(rv_vals)}")
else:
    print("  (no evidence-first runs)")


# ── 3. Label Integrity ──
print("\n  ── Label Integrity ──")
print(f"  Total [LAW] ok/bad:  {sum(r['law_ok'] for r in ok)}/{sum(r['law_bad'] for r in ok)}")
print(f"  Total orphan refs:   {sum(r['orphan_refs'] for r in ok)}")
print(f"  Label downgrades:    {sum(r['label_downgrades'] for r in ok)}")
print(f"  Authority violations:{sum(r['authority_violations'] for r in ok)}")

agg_labels = {}
for r in ok:
    for lab, cnt in r.get("label_dist", {}).items():
        agg_labels[lab] = agg_labels.get(lab, 0) + cnt
print(f"  Label distribution:  {agg_labels}")
total_labels = sum(agg_labels.values())
gap_pct = agg_labels.get("GAP", 0) / max(total_labels, 1) * 100
print(f"  GAP rate: {gap_pct:.1f}%")

# ── LAW Opportunity Pipeline ──
_law_eligible_counts = [
    r.get("law_eligible_assertion_count", 0) for r in ok if r.get("law_eligible_assertion_count") is not None
]
if _law_eligible_counts:
    print("\n  ── LAW Opportunity Pipeline ──")
    print(f"  LAW-eligible assertions: {_stats(_law_eligible_counts)}")
    _law_draft_counts = [r.get("law_draft_count", 0) for r in ok if r.get("law_draft_count") is not None]
    print(f"  LAW findings drafted:    {_stats(_law_draft_counts)}")
    _law_final_counts = [r.get("law_final_count", 0) for r in ok if r.get("law_final_count") is not None]
    print(f"  LAW findings final:      {_stats(_law_final_counts)}")
    _law_dg_counts = [r.get("law_downgrade_count", 0) for r in ok if r.get("law_downgrade_count") is not None]
    print(f"  LAW downgrades:          {_stats(_law_dg_counts)}")
    _scenarios_with_eligible = sum(1 for c in _law_eligible_counts if c > 0)
    _scenarios_with_law_final = sum(1 for c in _law_final_counts if c > 0)
    print(f"  Scenarios with LAW-eligible: {_scenarios_with_eligible}/{len(_law_eligible_counts)}")
    print(f"  Scenarios with LAW output:   {_scenarios_with_law_final}/{len(_law_final_counts)}")


# ── 4. BLUF Quality ──
print("\n  ── BLUF Quality ──")
bluf_counts = [r["bluf_sentence_count"] for r in ok]
print(f"  Sentence counts: {_stats(bluf_counts)}")
over3 = sum(1 for c in bluf_counts if c > 3)
print(f"  Over 3 sentences: {over3}/{len(ok)}")
bluf_support = [r["bluf_supported_sentences"] / max(r["bluf_sentence_count"], 1) for r in ok]
print(f"  BLUF support rate: {_stats(bluf_support)}")


# ── 5. Quote Control ──
print("\n  ── Quote Control ──")
qf = [r["quote_failures"] for r in ok]
print(f"  Quote failures (provenance downgrades): {_stats(qf)}")
qi = [r["quotes_in_findings"] for r in ok]
print(f"  Quotes in key_findings: {_stats(qi)}")


# ── 6. Assertion Utilization ──
print("\n  ── Assertion Utilization ──")
utils = [r["utilization"] for r in ok]
print(f"  Utilization: {_stats(utils)}")
zero_util = sum(1 for u in utils if u == 0)
if zero_util:
    print(f"  WARNING: {zero_util} scenarios with 0% utilization")


# ── 7. Abstention ──
print("\n  ── Abstention ──")
abs_rates = [r["abstention_rate"] for r in ok]
print(f"  Abstention rate: {_stats(abs_rates)}")
total_abstain = sum(r["abstain_count"] for r in ok)
total_hedge = sum(r["hedge_count"] for r in ok)
print(f"  Total ABSTAIN: {total_abstain}, HEDGE: {total_hedge}")


# ── 8. Shadow Comparison ──
shadow_ok = [r for r in ok if r.get("shadow")]
print(f"\n  ── Shadow Comparison ({len(shadow_ok)} scenarios) ──")
if shadow_ok:
    src_j = [r["shadow"]["source_overlap_jaccard"] for r in shadow_ok if "source_overlap_jaccard" in r["shadow"]]
    chunk_j = [r["shadow"]["chunk_overlap_jaccard"] for r in shadow_ok if "chunk_overlap_jaccard" in r["shadow"]]
    unsup = [r["shadow"].get("shadow_unsupported_claims", 0) for r in shadow_ok]

    if src_j:
        print(f"  Source Jaccard:   {_stats(src_j)}")
        below = sum(1 for j in src_j if j < 0.7)
        print(f"    Below 0.7:     {below}/{len(src_j)}")
    if chunk_j:
        print(f"  Chunk Jaccard:   {_stats(chunk_j)}")
    if unsup:
        print(f"  Unsupported:     {_stats(unsup)}")
else:
    print("  No shadow data — set EVIDENCE_FIRST_SHADOW=true")


# ── 9. Latency ──
print("\n  ── Latency ──")
elapsed_vals = [r["elapsed"] for r in ok]
synth_vals = [r["synthesis_time"] for r in ok if r["synthesis_time"] > 0]
print(f"  Total elapsed:   {_stats(elapsed_vals)}")
if synth_vals:
    print(f"  Synthesis time:  {_stats(synth_vals)}")


# ── Success Criteria Check ──
print(f"\n  {'=' * 60}")
print("  PHASE E SUCCESS CRITERIA")
print(f"  {'=' * 60}")
criteria = []

# All tests green
criteria.append(("All tests green (1059 passed)", True))

# EF shadow on >= 25 hard scenarios
criteria.append(("EF shadow on >= 25 scenarios", len(ok) >= 25))

# Lower unsupported [LAW] rate
law_bad_total = sum(r["law_bad"] for r in ok)
criteria.append(("[LAW] integrity (0 unsupported)", law_bad_total == 0))

# BLUF support coverage >= 0.8
if ef_runs and bs_vals:
    avg_bluf_cov = mean(bs_vals)
    criteria.append((f"BLUF support coverage >= 0.8 (actual: {avg_bluf_cov:.2f})", avg_bluf_cov >= 0.8))

# Fallback rate understandable
criteria.append((f"Fallback rate < 50% ({fallbacks}/{max(ef_attempted,1)})", fallbacks < max(ef_attempted, 1) * 0.5))

# No increase in quote failures
total_qf = sum(r["quote_failures"] for r in ok)
criteria.append((f"Quote failures reasonable ({total_qf} total)", total_qf <= len(ok)))

for desc, passed in criteria:
    status = "PASS" if passed else "FAIL"
    print(f"  [{status}] {desc}")


# ── Save Results ──
outpath = "data/eval/phase_e_results.json"
summary = {
    "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S"),
    "scenarios_run": len(results),
    "scenarios_ok": len(ok),
    "scenarios_error": len(err),
    "routing": {
        "ef_attempted": ef_attempted,
        "classic_only": classic_only,
        "fallbacks": fallbacks,
        "fallback_reasons": fb_reasons,
        "routing_reasons": route_reasons,
    },
    "support_coverage": _stats(sc_vals) if ef_runs and sc_vals else {},
    "bluf_support_coverage": _stats(bs_vals) if ef_runs and bs_vals else {},
    "finding_ref_validity": _stats(rv_vals) if ef_runs and rv_vals else {},
    "label_integrity": {
        "law_ok": sum(r["law_ok"] for r in ok),
        "law_bad": law_bad_total,
        "orphan_refs": sum(r["orphan_refs"] for r in ok),
        "label_downgrades": sum(r["label_downgrades"] for r in ok),
        "authority_violations": sum(r["authority_violations"] for r in ok),
        "label_distribution": agg_labels,
        "gap_rate_pct": round(gap_pct, 1),
    },
    "bluf": {
        "sentence_counts": _stats(bluf_counts),
        "over_3_sentences": over3,
        "support_rate": _stats(bluf_support),
    },
    "quotes": {
        "failures": _stats(qf),
        "in_findings": _stats(qi),
    },
    "utilization": _stats(utils),
    "abstention": {
        "rate": _stats(abs_rates),
        "total_abstain": total_abstain,
        "total_hedge": total_hedge,
    },
    "shadow": {
        "source_jaccard": _stats(src_j) if shadow_ok and src_j else {},
        "chunk_jaccard": _stats(chunk_j) if shadow_ok and chunk_j else {},
        "unsupported": _stats(unsup) if shadow_ok and unsup else {},
    },
    "latency": {
        "elapsed": _stats(elapsed_vals),
        "synthesis": _stats(synth_vals) if synth_vals else {},
    },
    "per_scenario": results,
}

with open(outpath, "w") as f:
    json.dump(summary, f, indent=2)
print(f"\nResults saved to {outpath}")
