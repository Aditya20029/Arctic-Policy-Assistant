"""Run N scenarios with web and dump cascade + legal_anchor diagnostics."""

import json
import sys
import requests
import time
from collections import Counter

start = int(sys.argv[1]) if len(sys.argv) > 1 else 0
end = int(sys.argv[2]) if len(sys.argv) > 2 else 20

with open("scripts/eval_100_scenarios.json") as f:
    scenarios = json.load(f)

results = []

for idx in range(start, min(end, len(scenarios))):
    scenario = scenarios[idx]["scenario"]
    print(f"\n[{idx}] {scenario[:100]}...")
    t0 = time.time()
    try:
        resp = requests.post(
            "http://127.0.0.1:8000/scenario/analyze",
            json={"scenario_text": scenario, "use_web": True, "include_evidence": True},
            timeout=300,
        )
        elapsed = time.time() - t0
        if resp.status_code != 200:
            print(f"  ERROR {resp.status_code}: {resp.text[:200]}")
            results.append({"idx": idx, "status": "error", "elapsed": elapsed})
            continue

        data = resp.json()
        diag = data.get("diagnostics", {})
        eq = diag.get("evidence_quality", {})
        am = eq.get("authority_mix", {})
        cd = data.get("confidence_decomposition", {})
        wc = diag.get("web_cascade", {})

        # Per-source sub-tiers from manifest
        sm = data.get("source_manifest", {})
        sources = sm.get("sources", [])
        src_tiers = Counter(s.get("authority_sub_tier", "none") for s in sources)

        row = {
            "idx": idx,
            "status": "ok",
            "elapsed": round(elapsed, 1),
            "cascade_passes": wc.get("passes_executed", []),
            "cascade_calls": wc.get("total_api_calls", 0),
            "cascade_reason": wc.get("cascade_reason", ""),
            "query_type": wc.get("query_type", ""),
            "tier1a": am.get("tier1a", 0),
            "tier1b": am.get("tier1b", 0),
            "tier1": am.get("tier1", 0),
            "tier2": am.get("tier2", 0),
            "tier3": am.get("tier3", 0),
            "institutions": len(eq.get("distinct_institutions", [])),
            "auth_types": len(eq.get("distinct_authority_types", [])),
            "countries": len(eq.get("distinct_countries", [])),
            "binding": eq.get("binding_authority_present", False),
            "legal_anchor": cd.get("legal_anchor", None),
            "diversity": cd.get("diversity", None),
            "composite": cd.get("composite", None),
            "law_downgrades": diag.get("law_tag_downgrades", 0),
            "tier_downgrades": diag.get("law_tier_downgrades", 0),
            "no_primary_applied": diag.get(
                "no_primary_authority_policy_applied", False
            ),
            "src_sub_tiers": dict(src_tiers),
            "total_sources": sm.get("total_sources", 0),
        }
        results.append(row)

        passes = ",".join(wc.get("passes_executed", []))
        print(
            f"  OK {elapsed:.0f}s | cascade={passes}({wc.get('total_api_calls', 0)} calls) | "
            f"1a={am.get('tier1a', 0)} 1b={am.get('tier1b', 0)} | "
            f"inst={len(eq.get('distinct_institutions', []))} | "
            f"legal_anchor={cd.get('legal_anchor', '?')} | "
            f"law_dg={diag.get('law_tag_downgrades', 0)}"
        )

    except Exception as e:
        elapsed = time.time() - t0
        print(f"  EXCEPTION: {e}")
        results.append(
            {"idx": idx, "status": "error", "elapsed": elapsed, "error": str(e)}
        )

# Summary table
print("\n\n" + "=" * 120)
print("SUMMARY")
print("=" * 120)
print(
    f"{'#':>3} | {'cascade':>8} | {'calls':>5} | {'1a':>3} | {'1b':>3} | {'t2':>3} | {'t3':>3} | {'inst':>4} | {'legal_anch':>10} | {'diversity':>9} | {'composite':>9} | {'law_dg':>6} | {'reason':>25}"
)
print("-" * 120)

legal_anchors = []
for r in results:
    if r["status"] != "ok":
        print(f"{r['idx']:>3} | ERROR")
        continue
    passes = ",".join(r["cascade_passes"])
    la = r["legal_anchor"]
    if la is not None:
        legal_anchors.append(la)
    print(
        f"{r['idx']:>3} | {passes:>8} | {r['cascade_calls']:>5} | {r['tier1a']:>3} | {r['tier1b']:>3} | {r['tier2']:>3} | {r['tier3']:>3} | {r['institutions']:>4} | {la if la else '?':>10} | {r['diversity'] if r['diversity'] else '?':>9} | {r['composite'] if r['composite'] else '?':>9} | {r['law_downgrades']:>6} | {r['cascade_reason']:>25}"
    )

print("-" * 120)
if legal_anchors:
    print(f"\nLegal anchor distribution (n={len(legal_anchors)}):")
    print(
        f"  min={min(legal_anchors):.3f}  max={max(legal_anchors):.3f}  mean={sum(legal_anchors) / len(legal_anchors):.3f}"
    )
    print(f"  median={sorted(legal_anchors)[len(legal_anchors) // 2]:.3f}")
    # Buckets
    buckets = {"<0.50": 0, "0.50-0.70": 0, "0.70-0.85": 0, "0.85-0.95": 0, "=0.95": 0}
    for la in legal_anchors:
        if la < 0.50:
            buckets["<0.50"] += 1
        elif la < 0.70:
            buckets["0.50-0.70"] += 1
        elif la < 0.85:
            buckets["0.70-0.85"] += 1
        elif la < 0.95:
            buckets["0.85-0.95"] += 1
        else:
            buckets["=0.95"] += 1
    for k, v in buckets.items():
        bar = "#" * v
        print(f"  {k:>9}: {v:>3} {bar}")

# Cascade stats
ok_results = [r for r in results if r["status"] == "ok"]
if ok_results:
    print(f"\nCascade stats (n={len(ok_results)}):")
    reasons = Counter(r["cascade_reason"] for r in ok_results)
    for reason, count in reasons.most_common():
        print(f"  {reason}: {count}")
    total_calls = sum(r["cascade_calls"] for r in ok_results)
    print(
        f"  Total API calls: {total_calls} (avg {total_calls / len(ok_results):.1f}/scenario)"
    )

# Save raw results
with open("data/eval/smoke_batch_results.json", "w") as f:
    json.dump(results, f, indent=2)
print("\nRaw results saved to data/eval/smoke_batch_results.json")
