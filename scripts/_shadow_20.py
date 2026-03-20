"""DEPRECATED: Shadow mode (EVIDENCE_FIRST_SHADOW) was removed. This script
will not produce meaningful output. Kept for historical reference only.

20-scenario shadow comparison: evidence-first vs classic audit path.

Tracks:
  - Shadow exit criteria (unsupported miss rate, label disagreement, grounding overlap, downgrade disagreement)
  - Synthesis latency breakdown (clustering, extraction, total)
  - Assertion utilization (synthesized vs referenced by findings)
  - Per-scenario detail for manual inspection
"""

import json
import sys
import requests
import time

N = int(sys.argv[1]) if len(sys.argv) > 1 else 20
START = int(sys.argv[2]) if len(sys.argv) > 2 else 0

with open("scripts/eval_100_scenarios.json") as f:
    scenarios = json.load(f)

results = []

for idx in range(START, min(START + N, len(scenarios))):
    scenario = scenarios[idx]["scenario"]
    print(f"\n{'=' * 80}")
    print(f"[{idx}] {scenario[:100]}...")
    print(f"{'=' * 80}")
    t0 = time.time()
    try:
        resp = requests.post(
            "http://127.0.0.1:8000/scenario/analyze",
            json={"scenario_text": scenario, "use_web": True, "include_evidence": True},
            timeout=360,
        )
        elapsed = time.time() - t0
        if resp.status_code != 200:
            print(f"  ERROR {resp.status_code}: {resp.text[:200]}")
            results.append({"idx": idx, "status": "error", "elapsed": elapsed})
            continue

        data = resp.json()
        diag = data.get("diagnostics", {})
        es_diag = diag.get("evidence_synthesis", {})
        shadow = diag.get("shadow_audit_comparison", {})

        ea_list = data.get("evidence_assertions", [])
        sf_list = data.get("structured_findings", [])
        kf = data.get("key_findings", [])
        groundings = data.get("claim_groundings", [])

        # ── Assertion utilization ──
        all_ea_ids = {ea["assertion_id"] for ea in ea_list}
        referenced_ea_ids = set()
        for sf in sf_list:
            for eid in sf.get("evidence_ids", []):
                if eid in all_ea_ids:
                    referenced_ea_ids.add(eid)
        utilization = len(referenced_ea_ids) / len(all_ea_ids) if all_ea_ids else 0.0

        # ── Label checks ──
        ea_by_id = {ea["assertion_id"]: ea for ea in ea_list}
        law_findings = [sf for sf in sf_list if sf.get("draft_label") == "LAW"]
        law_ok = law_bad = 0
        for sf in law_findings:
            has_law_eligible = any(
                "LAW" in ea_by_id.get(eid, {}).get("eligible_labels", [])
                for eid in sf.get("evidence_ids", [])
            )
            if has_law_eligible:
                law_ok += 1
            else:
                law_bad += 1

        # ── Orphan refs ──
        orphan_refs = sum(
            1
            for sf in sf_list
            for eid in sf.get("evidence_ids", [])
            if eid not in all_ea_ids
        )

        # ── Label distribution ──
        label_dist = {}
        for sf in sf_list:
            lab = sf.get("draft_label", "?")
            label_dist[lab] = label_dist.get(lab, 0) + 1

        # ── Latency breakdown ──
        cluster_time = es_diag.get("cluster_time_s", 0)
        extraction_time = es_diag.get("extraction_time_s", 0)
        synthesis_time = es_diag.get("synthesis_time_s", 0)
        n_clusters = es_diag.get("total_clusters", 0)

        # ── Print compact summary ──
        print(
            f"  assertions={len(ea_list)} | findings={len(sf_list)} | groundings={len(groundings)}"
        )
        print(
            f"  utilization={utilization:.0%} ({len(referenced_ea_ids)}/{len(all_ea_ids)})"
        )
        print(f"  labels={label_dist}")
        print(f"  law_ok/bad={law_ok}/{law_bad} | orphans={orphan_refs}")
        print(
            f"  latency: total={elapsed:.0f}s synth={synthesis_time:.1f}s (cluster={cluster_time:.1f}s extract={extraction_time:.1f}s) clusters={n_clusters}"
        )
        print(f"  corrections={len(es_diag.get('validator_corrections', []))}")
        if shadow:
            src_j = shadow.get("source_overlap_jaccard", "?")
            chunk_j = shadow.get(
                "chunk_overlap_jaccard", shadow.get("grounding_overlap_jaccard", "?")
            )
            print(
                f"  SHADOW: unsupported={shadow.get('shadow_unsupported_claims', '?')} "
                f"ef_ground={shadow.get('ef_grounding_count', '?')} "
                f"shadow_ground={shadow.get('shadow_grounding_count', '?')} "
                f"src_jaccard={src_j} chunk_jaccard={chunk_j}"
            )
            ns = shadow.get("chunk_namespace", {})
            if ns:
                print(
                    f"    namespaces: ef={ns.get('ef', {})} shadow={ns.get('shadow', {})}"
                )
            src_detail = shadow.get("source_overlap_detail", {})
            if src_detail:
                inter = src_detail.get("intersection", [])
                print(f"    source intersection: {len(inter)} sources")
        else:
            print("  SHADOW: not available")

        row = {
            "idx": idx,
            "status": "ok",
            "elapsed": round(elapsed, 1),
            "assertions": len(ea_list),
            "structured_findings": len(sf_list),
            "key_findings": len(kf),
            "groundings": len(groundings),
            "utilization": round(utilization, 3),
            "referenced_assertions": len(referenced_ea_ids),
            "label_dist": label_dist,
            "law_ok": law_ok,
            "law_bad": law_bad,
            "orphan_refs": orphan_refs,
            "synthesis_time": synthesis_time,
            "cluster_time": cluster_time,
            "extraction_time": extraction_time,
            "n_clusters": n_clusters,
            "corrections": len(es_diag.get("validator_corrections", [])),
            "modes": es_diag.get("assertion_modes", {}),
            "tiers": es_diag.get("assertion_tiers", {}),
            "shadow": shadow,
        }
        results.append(row)

    except Exception as e:
        elapsed = time.time() - t0
        print(f"  EXCEPTION: {e}")
        results.append(
            {"idx": idx, "status": "error", "elapsed": elapsed, "error": str(e)}
        )

# ── Aggregate Summary ──
print(f"\n\n{'=' * 80}")
print("20-SCENARIO SHADOW COMPARISON SUMMARY")
print(f"{'=' * 80}")

ok = [r for r in results if r["status"] == "ok"]
err = [r for r in results if r["status"] != "ok"]
print(f"\n  PASS/FAIL: {len(ok)} ok / {len(err)} errors out of {len(results)}")

if ok:
    # Basic stats
    print("\n  ── Assertions & Findings ──")
    print(
        f"  Avg assertions:          {sum(r['assertions'] for r in ok) / len(ok):.1f}"
    )
    print(
        f"  Avg structured findings: {sum(r['structured_findings'] for r in ok) / len(ok):.1f}"
    )
    print(
        f"  Avg groundings:          {sum(r['groundings'] for r in ok) / len(ok):.1f}"
    )

    # Assertion utilization
    print("\n  ── Assertion Utilization ──")
    utils = [r["utilization"] for r in ok]
    print(f"  Avg utilization:  {sum(utils) / len(utils):.1%}")
    print(f"  Min utilization:  {min(utils):.1%}")
    print(f"  Max utilization:  {max(utils):.1%}")
    zero_util = sum(1 for u in utils if u == 0)
    if zero_util:
        print(f"  WARNING: {zero_util} scenarios with 0% utilization")

    # Label integrity
    print("\n  ── Label Integrity ──")
    print(
        f"  Total [LAW] ok/bad:  {sum(r['law_ok'] for r in ok)}/{sum(r['law_bad'] for r in ok)}"
    )
    print(f"  Total orphan refs:   {sum(r['orphan_refs'] for r in ok)}")
    print(f"  Total corrections:   {sum(r['corrections'] for r in ok)}")

    # Aggregate label distribution
    agg_labels = {}
    for r in ok:
        for lab, cnt in r.get("label_dist", {}).items():
            agg_labels[lab] = agg_labels.get(lab, 0) + cnt
    print(f"  Label distribution:  {agg_labels}")

    # Latency breakdown
    print("\n  ── Latency Breakdown ──")
    print(f"  Avg total elapsed:   {sum(r['elapsed'] for r in ok) / len(ok):.0f}s")
    print(
        f"  Avg synthesis:       {sum(r['synthesis_time'] for r in ok) / len(ok):.1f}s"
    )
    print(f"  Avg clustering:      {sum(r['cluster_time'] for r in ok) / len(ok):.1f}s")
    print(
        f"  Avg extraction:      {sum(r['extraction_time'] for r in ok) / len(ok):.1f}s"
    )
    print(f"  Avg clusters:        {sum(r['n_clusters'] for r in ok) / len(ok):.1f}")

    # Shadow comparison metrics (exit criteria)
    shadow_ok = [r for r in ok if r.get("shadow")]
    if shadow_ok:
        print(
            f"\n  ── Shadow Exit Criteria ({len(shadow_ok)} scenarios with shadow data) ──"
        )

        # 1. Unsupported-claim miss rate: % of shadow-flagged unsupported that EF produced with a label
        shadow_unsupported_total = sum(
            r["shadow"].get("shadow_unsupported_claims", 0) for r in shadow_ok
        )
        # EF-produced findings count (all have labels by construction)
        ef_finding_total = sum(r["structured_findings"] for r in shadow_ok)
        print(f"  Shadow unsupported total:    {shadow_unsupported_total}")
        print(f"  EF structured findings:      {ef_finding_total}")

        # 2. Grounding overlap (Jaccard) — chunk-level and source-level
        jaccards = [
            r["shadow"].get(
                "chunk_overlap_jaccard", r["shadow"].get("grounding_overlap_jaccard")
            )
            for r in shadow_ok
            if "chunk_overlap_jaccard" in r["shadow"]
            or "grounding_overlap_jaccard" in r["shadow"]
        ]
        src_jaccards = [
            r["shadow"]["source_overlap_jaccard"]
            for r in shadow_ok
            if "source_overlap_jaccard" in r["shadow"]
        ]
        if jaccards:
            avg_jaccard = sum(jaccards) / len(jaccards)
            min_jaccard = min(jaccards)
            print(
                f"  Chunk overlap (Jaccard):     avg={avg_jaccard:.3f} min={min_jaccard:.3f} (target >0.7)"
            )
            below_threshold = sum(1 for j in jaccards if j < 0.7)
            print(f"    Scenarios below 0.7:       {below_threshold}/{len(jaccards)}")
        if src_jaccards:
            avg_src = sum(src_jaccards) / len(src_jaccards)
            min_src = min(src_jaccards)
            print(
                f"  Source overlap (Jaccard):     avg={avg_src:.3f} min={min_src:.3f}"
            )
            below_src = sum(1 for j in src_jaccards if j < 0.7)
            print(f"    Scenarios below 0.7:       {below_src}/{len(src_jaccards)}")

        # 3. EF vs shadow grounding counts
        ef_grounds = [r["shadow"].get("ef_grounding_count", 0) for r in shadow_ok]
        sh_grounds = [r["shadow"].get("shadow_grounding_count", 0) for r in shadow_ok]
        print(
            f"  EF grounding count:          avg={sum(ef_grounds) / len(ef_grounds):.1f}"
        )
        print(
            f"  Shadow grounding count:      avg={sum(sh_grounds) / len(sh_grounds):.1f}"
        )
    else:
        print("\n  ── Shadow: NO shadow data available ──")
        print("  Note: EVIDENCE_FIRST_SHADOW was removed. This script is deprecated.")

    # Assertion mode distribution
    print("\n  ── Assertion Mode Distribution ──")
    agg_modes = {}
    for r in ok:
        for mode, cnt in r.get("modes", {}).items():
            agg_modes[mode] = agg_modes.get(mode, 0) + cnt
    total_assertions = sum(agg_modes.values())
    for mode, cnt in sorted(agg_modes.items(), key=lambda x: -x[1]):
        print(
            f"  {mode:25s}: {cnt:4d} ({cnt / total_assertions:.0%})"
            if total_assertions
            else f"  {mode}: {cnt}"
        )

    # Tier distribution
    print("\n  ── Authority Tier Distribution ──")
    agg_tiers = {}
    for r in ok:
        for tier, cnt in r.get("tiers", {}).items():
            agg_tiers[tier] = agg_tiers.get(tier, 0) + cnt
    for tier, cnt in sorted(agg_tiers.items()):
        print(
            f"  Tier {tier:4s}: {cnt:4d} ({cnt / total_assertions:.0%})"
            if total_assertions
            else f"  Tier {tier}: {cnt}"
        )

# Save detailed results
outpath = "data/eval/shadow_20_results.json"
with open(outpath, "w") as f:
    json.dump(results, f, indent=2)
print(f"\nDetailed results saved to {outpath}")
