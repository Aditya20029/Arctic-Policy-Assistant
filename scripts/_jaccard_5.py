"""DEPRECATED: Shadow mode (EVIDENCE_FIRST_SHADOW) was removed. This script
will not produce meaningful output. Kept for historical reference only.

Targeted 5-scenario source-level Jaccard test.

Picks specific scenario indices to test:
  - High assertion counts (0, 1)
  - Low utilization (4, 5)
  - GAP-present / lower count (6)
"""

import json
import sys
import requests
import time

INDICES = [0, 1, 4, 5, 6]
if len(sys.argv) > 1:
    INDICES = [int(x) for x in sys.argv[1:]]

with open("scripts/eval_100_scenarios.json") as f:
    scenarios = json.load(f)

results = []

for idx in INDICES:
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
        shadow = diag.get("shadow_audit_comparison", {})
        es_diag = diag.get("evidence_synthesis", {})

        ea_list = data.get("evidence_assertions", [])
        sf_list = data.get("structured_findings", [])

        # Assertion utilization
        all_ea_ids = {ea["assertion_id"] for ea in ea_list}
        referenced_ea_ids = set()
        for sf in sf_list:
            for eid in sf.get("evidence_ids", []):
                if eid in all_ea_ids:
                    referenced_ea_ids.add(eid)
        utilization = len(referenced_ea_ids) / len(all_ea_ids) if all_ea_ids else 0.0

        # Print key metrics
        print(
            f"  assertions={len(ea_list)} | findings={len(sf_list)} | util={utilization:.0%}"
        )
        print(
            f"  synthesis={es_diag.get('synthesis_time_s', '?')}s | clusters={es_diag.get('total_clusters', '?')}"
        )

        if shadow:
            chunk_j = shadow.get("grounding_overlap_jaccard", "?")
            src_j = shadow.get("source_overlap_jaccard", "?")
            print("\n  JACCARD COMPARISON:")
            print(f"    chunk_jaccard  = {chunk_j}")
            print(f"    source_jaccard = {src_j}")
            print(f"    ef_groundings  = {shadow.get('ef_grounding_count', '?')}")
            print(f"    shadow_grounds = {shadow.get('shadow_grounding_count', '?')}")
            print(
                f"    unsupported    = {shadow.get('shadow_unsupported_claims', '?')}"
            )

            ef_chunks = shadow.get("ef_chunk_ids_sample", [])
            sh_chunks = shadow.get("shadow_chunk_ids_sample", [])
            if ef_chunks or sh_chunks:
                print("\n  CHUNK ID SAMPLES:")
                print(f"    EF:     {ef_chunks[:5]}")
                print(f"    Shadow: {sh_chunks[:5]}")
        else:
            print("\n  SHADOW: not available")

        results.append(
            {
                "idx": idx,
                "status": "ok",
                "elapsed": round(elapsed, 1),
                "assertions": len(ea_list),
                "findings": len(sf_list),
                "utilization": round(utilization, 3),
                "chunk_jaccard": shadow.get("grounding_overlap_jaccard")
                if shadow
                else None,
                "source_jaccard": shadow.get("source_overlap_jaccard")
                if shadow
                else None,
                "ef_groundings": shadow.get("ef_grounding_count") if shadow else None,
                "shadow_groundings": shadow.get("shadow_grounding_count")
                if shadow
                else None,
                "unsupported": shadow.get("shadow_unsupported_claims")
                if shadow
                else None,
                "ef_chunk_sample": shadow.get("ef_chunk_ids_sample", [])
                if shadow
                else [],
                "shadow_chunk_sample": shadow.get("shadow_chunk_ids_sample", [])
                if shadow
                else [],
            }
        )

    except Exception as e:
        elapsed = time.time() - t0
        print(f"  EXCEPTION: {e}")
        results.append(
            {"idx": idx, "status": "error", "elapsed": elapsed, "error": str(e)}
        )

# Summary
print(f"\n\n{'=' * 80}")
print("SOURCE-LEVEL JACCARD TEST SUMMARY")
print(f"{'=' * 80}")
ok = [r for r in results if r["status"] == "ok"]
print(f"  Completed: {len(ok)}/{len(results)}")

if ok:
    chunk_js = [r["chunk_jaccard"] for r in ok if r.get("chunk_jaccard") is not None]
    src_js = [r["source_jaccard"] for r in ok if r.get("source_jaccard") is not None]

    if chunk_js:
        print(
            f"\n  Chunk-level Jaccard:  avg={sum(chunk_js) / len(chunk_js):.3f}  per-scenario={[round(j, 3) for j in chunk_js]}"
        )
    if src_js:
        print(
            f"  Source-level Jaccard: avg={sum(src_js) / len(src_js):.3f}  per-scenario={[round(j, 3) for j in src_js]}"
        )

    if chunk_js and src_js:
        improvement = (sum(src_js) / len(src_js)) / max(
            sum(chunk_js) / len(chunk_js), 0.001
        )
        print(f"  Source/chunk ratio:   {improvement:.1f}x")

    print(f"\n  Avg utilization: {sum(r['utilization'] for r in ok) / len(ok):.0%}")
    print(f"  Unsupported total: {sum(r.get('unsupported', 0) or 0 for r in ok)}")

with open("data/eval/jaccard_5_results.json", "w") as f:
    json.dump(results, f, indent=2)
print("\nResults saved to data/eval/jaccard_5_results.json")
