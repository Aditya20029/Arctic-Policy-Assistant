"""Quick smoke check: run one scenario with web and dump diagnostics."""

import json
import sys
import requests
from collections import Counter

idx = int(sys.argv[1]) if len(sys.argv) > 1 else 0

with open("scripts/eval_100_scenarios.json") as f:
    scenarios = json.load(f)

scenario = scenarios[idx]["scenario"]
print(f"Scenario [{idx}]: {scenario[:120]}")
print("Calling API...")

resp = requests.post(
    "http://127.0.0.1:8000/scenario/analyze",
    json={"scenario_text": scenario, "use_web": True, "include_evidence": True},
    timeout=300,
)
print(f"Status: {resp.status_code}  ({resp.elapsed.total_seconds():.1f}s)")

if resp.status_code != 200:
    print("Error:", resp.text[:500])
    raise SystemExit(1)

data = resp.json()
diag = data.get("diagnostics", {})

# Web cascade (inside pack diagnostics, may be nested in evidence data)
wc = diag.get("web_cascade", "NOT IN DIAGNOSTICS")
print("\n=== WEB CASCADE ===")
print(json.dumps(wc, indent=2) if isinstance(wc, dict) else wc)
print(f"multi_query_count: {diag.get('multi_query_count')}")
print(f"multi_query_successful: {diag.get('multi_query_successful')}")

# Sources sub-tier from source_manifest
sm = data.get("source_manifest", {})
sources = sm.get("sources", [])
print(f"\n=== SOURCE SUB-TIERS ({len(sources)} sources) ===")
tiers = Counter(s.get("authority_sub_tier", "none") for s in sources)
print(dict(tiers))
for s in sources[:15]:
    st = s.get("authority_sub_tier") or s.get("sub_tier") or "?"
    ae = s.get("authority_eligible", True)
    sp = s.get("source_perspective") or "?"
    d = (s.get("domain") or "?")[:30]
    t = (s.get("title") or "?")[:55]
    elig = "" if ae else " [NOT ELIGIBLE]"
    print(f"  {st:5s} | {sp:20s} | {d:30s} | {t}{elig}")

# Evidence quality (nested in diagnostics)
eq = diag.get("evidence_quality", {})
print("\n=== EVIDENCE QUALITY ===")
for k in sorted(eq.keys()):
    print(f"  {k}: {eq[k]}")

# Confidence decomposition (top-level, not in diagnostics)
cd = data.get("confidence_decomposition", {})
print("\n=== CONFIDENCE DECOMPOSITION ===")
for k in sorted(cd.keys()):
    v = cd[k]
    if isinstance(v, float):
        print(f"  {k}: {v:.4f}")
    else:
        print(f"  {k}: {v}")

# Law tier gate (in diagnostics)
print("\n=== LAW TIER GATE ===")
print(f"  law_tier_checks: {diag.get('law_tier_checks')}")
print(f"  law_tier_downgrades: {diag.get('law_tier_downgrades')}")
print(
    f"  no_primary_authority_policy_applied: {diag.get('no_primary_authority_policy_applied')}"
)
print(
    f"  no_primary_authority_law_downgrades: {diag.get('no_primary_authority_law_downgrades')}"
)
print(f"  law_tag_downgrades: {diag.get('law_tag_downgrades')}")

# Key findings summary
kf = data.get("key_findings", [])
print(f"\n=== KEY FINDINGS ({len(kf)}) ===")
for f in kf[:5]:
    tag = ""
    if isinstance(f, dict):
        tag = f.get("tag", "")
        text = f.get("finding", str(f))[:100]
    else:
        text = str(f)[:100]
    print(f"  {tag:12s} | {text}")

print("\n=== DONE ===")
