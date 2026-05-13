"""Compare Arm A (from full eval output) and Arm B (from raw JSON).

Arm A data: extracted by re-running the original eval_web_ab.py with use_web=False
Arm B data: loaded from data/eval/web_ab_arm_b_raw.json

This script re-uses the _extract_metrics and comparison logic from eval_web_ab.py.
"""

import json
import re
from statistics import mean, median


# ── Load Arm B raw data ──
with open("data/eval/web_ab_arm_b_raw.json") as f:
    arm_b_raw = json.load(f)


# ── We need Arm A data too. Re-run Arm A quickly? No — just run the full script.
# Instead, let's run Arm A inline (already have it from the earlier full run).
# Actually — let's just re-run the full eval_web_ab.py but make it use saved Arm B data.
# Simplest: run the full A/B using the original script. Arm A takes ~50 min though.
# Better: extract metrics from saved Arm B data, and run Arm A fresh.

# Actually the simplest approach: run the original eval_web_ab.py which does both arms.
# But that takes too long. Let's use a hybrid: run Arm A inline, load Arm B from file.

import requests
import time

N = 25
BASE_URL = "http://127.0.0.1:8000"

with open("scripts/eval_100_scenarios.json") as f:
    scenarios = json.load(f)

HARD_INDICES = [
    0,
    1,
    2,
    4,
    5,
    6,
    8,
    10,
    12,
    15,
    18,
    20,
    22,
    25,
    28,
    30,
    33,
    35,
    38,
    40,
    42,
    45,
    48,
    50,
    55,
]
indices = HARD_INDICES[:N]


def _safe_get(d, *keys, default=None):
    for k in keys:
        if isinstance(d, dict):
            d = d.get(k, default)
        else:
            return default
    return d


def _stats(vals):
    if not vals:
        return {"n": 0, "mean": 0, "median": 0, "min": 0, "max": 0}
    return {
        "n": len(vals),
        "mean": round(mean(vals), 3),
        "median": round(median(vals), 3),
        "min": round(min(vals), 3),
        "max": round(max(vals), 3),
    }


def _extract_metrics(data: dict, idx: int, elapsed: float) -> dict:
    """Extract all relevant metrics from a scenario response."""
    diag = data.get("diagnostics", {})
    gen_q = data.get("generation_quality", {})
    es_diag = diag.get("evidence_synthesis", {})
    manifest = data.get("source_manifest", {})
    run_manifest = data.get("run_manifest", {})

    ea_list = data.get("evidence_assertions", [])
    sf_list = data.get("structured_findings", [])
    kf = data.get("key_findings", [])
    groundings = data.get("claim_groundings", [])
    bluf = data.get("bluf", "")
    support_map = data.get("support_map") or {}
    abstention = data.get("abstention_decisions", [])

    # Source composition
    sources = manifest.get("sources", [])
    source_ids = [s["source_id"] for s in sources]
    web_sources = [s for s in sources if s["source_id"].startswith("W")]
    curated_sources = [s for s in sources if s["source_id"].startswith("C")]
    local_sources = [s for s in sources if s["source_id"].startswith("L")]

    web_tiers = {}
    for ws in web_sources:
        t = ws.get("authority_sub_tier") or "unknown"
        web_tiers[t] = web_tiers.get(t, 0) + 1

    chunk_ids = run_manifest.get("evidence", {}).get("chunk_ids", [])
    web_chunks = [c for c in chunk_ids if c.startswith("W")]
    curated_chunks = [c for c in chunk_ids if c.startswith("C")]

    # Assertion utilization
    all_ea_ids = {ea["assertion_id"] for ea in ea_list}
    referenced_ea_ids = set()
    for sf in sf_list:
        for eid in sf.get("evidence_ids", []):
            if eid in all_ea_ids:
                referenced_ea_ids.add(eid)
    utilization = len(referenced_ea_ids) / len(all_ea_ids) if all_ea_ids else 0.0

    # Label integrity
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

    orphan_refs = sum(
        1
        for sf in sf_list
        for eid in sf.get("evidence_ids", [])
        if eid not in all_ea_ids
    )

    label_dist = {}
    for sf in sf_list:
        lab = sf.get("draft_label", "?")
        label_dist[lab] = label_dist.get(lab, 0) + 1

    # BLUF
    bluf_sentences_arr = data.get("bluf_sentences")
    if isinstance(bluf_sentences_arr, list) and bluf_sentences_arr:
        bluf_sents = bluf_sentences_arr
    else:
        bluf_sents = (
            re.compile(r"(?<=[.!?])\s+").split(bluf.strip()) if bluf.strip() else []
        )
    bluf_supports = support_map.get("bluf_supports", [])
    bluf_covered = sum(1 for bs in bluf_supports if bs.get("assertion_ids"))

    quote_count = sum(1 for f in kf if isinstance(f, str) and '"' in f)

    abstain_count = sum(1 for d in abstention if d.get("level") == "ABSTAIN")
    hedge_count = sum(1 for d in abstention if d.get("level") == "HEDGE")

    # Web-specific
    web_source_id_set = {s["source_id"] for s in web_sources}
    assertions_using_web = 0
    assertions_web_only = 0
    for ea in ea_list:
        spans = ea.get("evidence_spans", [])
        span_sources = {sp.get("source_id", "") for sp in spans}
        uses_web = bool(span_sources & web_source_id_set)
        uses_curated = bool(span_sources - web_source_id_set - {""})
        if uses_web:
            assertions_using_web += 1
        if uses_web and not uses_curated:
            assertions_web_only += 1

    findings_with_web_support = 0
    for sf in sf_list:
        for eid in sf.get("evidence_ids", []):
            ea = ea_by_id.get(eid, {})
            spans = ea.get("evidence_spans", [])
            if any(sp.get("source_id", "") in web_source_id_set for sp in spans):
                findings_with_web_support += 1
                break

    path = gen_q.get("path", "?")
    return {
        "idx": idx,
        "status": "ok",
        "elapsed": round(elapsed, 1),
        "path": path,
        "ef_routing_reason": gen_q.get("ef_routing_reason", ""),
        "ef_fallback": gen_q.get("evidence_first_fallback_to_classic", False),
        "fallback_reason": gen_q.get("fallback_reason", ""),
        "support_coverage_ratio": gen_q.get("support_coverage_ratio"),
        "bluf_support_coverage_ratio": gen_q.get("bluf_support_coverage_ratio"),
        "structured_finding_ref_validity_rate": gen_q.get(
            "structured_finding_ref_validity_rate"
        ),
        "label_downgrades": gen_q.get("label_downgrades", 0),
        "authority_violations": gen_q.get("authority_violations", 0),
        "quote_failures": gen_q.get("quote_failures", 0),
        "unsupported_claims": gen_q.get("unsupported_claims", 0),
        "assertions": len(ea_list),
        "structured_findings": len(sf_list),
        "key_findings": len(kf),
        "groundings": len(groundings),
        "utilization": round(utilization, 3),
        "law_ok": law_ok,
        "law_bad": law_bad,
        "law_final_count": gen_q.get("law_final_count", 0),
        "orphan_refs": orphan_refs,
        "label_dist": label_dist,
        "bluf_sentence_count": len(bluf_sents),
        "bluf_supported_sentences": bluf_covered,
        "quotes_in_findings": quote_count,
        "abstain_count": abstain_count,
        "hedge_count": hedge_count,
        "abstention_rate": gen_q.get("abstention_rate", 0),
        "total_sources": manifest.get("total_sources", 0),
        "total_chunks": manifest.get("total_chunks", 0),
        "web_sources": len(web_sources),
        "curated_sources": len(curated_sources),
        "local_sources": len(local_sources),
        "web_chunks": len(web_chunks),
        "curated_chunks": len(curated_chunks),
        "web_tiers": web_tiers,
        "source_ids": source_ids,
        "assertions_using_web": assertions_using_web,
        "assertions_web_only": assertions_web_only,
        "findings_with_web_support": findings_with_web_support,
        "synthesis_time": es_diag.get("synthesis_time_s", 0),
        "law_eligible_assertion_count": gen_q.get("law_eligible_assertion_count"),
        "law_candidate_count": gen_q.get("law_candidate_count"),
        "law_draft_count": gen_q.get("law_draft_count"),
        "law_downgrade_count": gen_q.get("law_downgrade_count"),
    }


# ── Extract Arm B metrics from saved raw data ──
print("Extracting Arm B metrics from saved data...", flush=True)
arm_b = []
for item in arm_b_raw:
    if "data" in item:
        arm_b.append(_extract_metrics(item["data"], item["idx"], item["elapsed"]))
    else:
        arm_b.append(
            {"idx": item["idx"], "status": "error", "elapsed": item.get("elapsed", 0)}
        )
print(
    f"  Arm B: {len(arm_b)} results ({sum(1 for r in arm_b if r['status'] == 'ok')} ok)",
    flush=True,
)


# ── Run Arm A fresh (no-web) ──
print("\nRunning Arm A (no-web) fresh...", flush=True)
arm_a = []
for i, idx in enumerate(indices):
    scenario = scenarios[idx]["scenario"]
    print(f"  [A no-web][{i + 1}/{N}] idx={idx}: {scenario[:70]}...", flush=True)
    t0 = time.time()
    try:
        resp = requests.post(
            f"{BASE_URL}/scenario/analyze",
            json={
                "scenario_text": scenario,
                "use_web": False,
                "include_evidence": True,
            },
            timeout=420,
        )
        elapsed = time.time() - t0
        if resp.status_code != 200:
            print(f"    ERROR {resp.status_code} ({elapsed:.0f}s)", flush=True)
            arm_a.append({"idx": idx, "status": "error", "elapsed": round(elapsed, 1)})
            continue
        data = resp.json()
        row = _extract_metrics(data, idx, elapsed)
        arm_a.append(row)
        print(f"    OK {elapsed:.0f}s path={row['path']}", flush=True)
    except Exception as e:
        elapsed = time.time() - t0
        print(f"    EXCEPTION: {e} ({elapsed:.0f}s)", flush=True)
        arm_a.append({"idx": idx, "status": "error", "elapsed": round(elapsed, 1)})

print(
    f"  Arm A: {len(arm_a)} results ({sum(1 for r in arm_a if r['status'] == 'ok')} ok)",
    flush=True,
)


# ════════════════════════════════════════════════════════════════════════
# Comparison Report
# ════════════════════════════════════════════════════════════════════════
def _ok(results):
    return [r for r in results if r.get("status") == "ok"]


def _agg_labels(results):
    d = {}
    for r in results:
        for lab, cnt in r.get("label_dist", {}).items():
            d[lab] = d.get(lab, 0) + cnt
    return d


a_ok, b_ok = _ok(arm_a), _ok(arm_b)

print(f"\n\n{'=' * 80}")
print(f"  WEB RETRIEVAL A/B COMPARISON — {N} scenarios")
print(f"{'=' * 80}")
print(f"\n  Successful runs: A={len(a_ok)} | B={len(b_ok)}")


def _compare(label, a_vals, b_vals, fmt=".3f", higher_is_better=True):
    a_stat = _stats(a_vals) if a_vals else {"mean": 0, "n": 0}
    b_stat = _stats(b_vals) if b_vals else {"mean": 0, "n": 0}
    am, bm = a_stat.get("mean", 0), b_stat.get("mean", 0)
    delta = bm - am
    sign = "+" if delta > 0 else ""
    if delta == 0:
        indicator = "="
    elif (delta > 0) == higher_is_better:
        indicator = "✓"
    else:
        indicator = "✗"
    print(
        f"  {label:<45} {am:>12{fmt}} {bm:>12{fmt}} {sign}{delta:>9{fmt}} {indicator}"
    )


def _compare_sum(label, key, a_results, b_results, higher_is_better=True):
    av = sum(r.get(key, 0) for r in a_results)
    bv = sum(r.get(key, 0) for r in b_results)
    delta = bv - av
    sign = "+" if delta > 0 else ""
    if delta == 0:
        indicator = "="
    elif (delta > 0) == higher_is_better:
        indicator = "✓"
    else:
        indicator = "✗"
    print(f"  {label:<45} {av:>12} {bv:>12} {sign}{delta:>9} {indicator}")


# ── Quality ──
print("\n  ── QUALITY METRICS ──")
print(f"  {'Metric':<45} {'A (no-web)':>12} {'B (web)':>12} {'Delta':>10}")
print(f"  {'-' * 79}")

ef_a = sum(1 for r in a_ok if r["path"] == "evidence_first")
ef_b = sum(1 for r in b_ok if r["path"] == "evidence_first")
fb_a = sum(1 for r in a_ok if r.get("ef_fallback"))
fb_b = sum(1 for r in b_ok if r.get("ef_fallback"))
print(f"  {'EF routing':<45} {ef_a}/{len(a_ok):>9} {ef_b}/{len(b_ok):>9}")
print(f"  {'EF fallback':<45} {fb_a}/{max(ef_a, 1):>9} {fb_b}/{max(ef_b, 1):>9}")

sc_a = [
    r["support_coverage_ratio"]
    for r in a_ok
    if r.get("support_coverage_ratio") is not None
]
sc_b = [
    r["support_coverage_ratio"]
    for r in b_ok
    if r.get("support_coverage_ratio") is not None
]
_compare("Support coverage ratio", sc_a, sc_b)

bs_a = [
    r["bluf_support_coverage_ratio"]
    for r in a_ok
    if r.get("bluf_support_coverage_ratio") is not None
]
bs_b = [
    r["bluf_support_coverage_ratio"]
    for r in b_ok
    if r.get("bluf_support_coverage_ratio") is not None
]
_compare("BLUF support coverage", bs_a, bs_b)

_compare_sum("[LAW] ok findings", "law_ok", a_ok, b_ok, higher_is_better=True)
_compare_sum("[LAW] bad findings", "law_bad", a_ok, b_ok, higher_is_better=False)
_compare_sum("[LAW] final count", "law_final_count", a_ok, b_ok, higher_is_better=True)
_compare_sum("Label downgrades", "label_downgrades", a_ok, b_ok, higher_is_better=False)
_compare_sum(
    "Authority violations", "authority_violations", a_ok, b_ok, higher_is_better=False
)
_compare_sum("Quote failures", "quote_failures", a_ok, b_ok, higher_is_better=False)

bluf_a = [r["bluf_sentence_count"] for r in a_ok]
bluf_b = [r["bluf_sentence_count"] for r in b_ok]
_compare("BLUF sentence count (mean)", bluf_a, bluf_b, fmt=".1f")
over3_a = sum(1 for c in bluf_a if c > 3)
over3_b = sum(1 for c in bluf_b if c > 3)
print(f"  {'BLUF over 3 sentences':<45} {over3_a:>12} {over3_b:>12}")

util_a = [r["utilization"] for r in a_ok if r["path"] == "evidence_first"]
util_b = [r["utilization"] for r in b_ok if r["path"] == "evidence_first"]
_compare("Assertion utilization", util_a, util_b)

print(f"\n  Label distribution A:  {_agg_labels(a_ok)}")
print(f"  Label distribution B:  {_agg_labels(b_ok)}")

# ── Retrieval & Source ──
print("\n  ── RETRIEVAL & SOURCE COMPOSITION ──")
print(f"  {'Metric':<45} {'A (no-web)':>12} {'B (web)':>12} {'Delta':>10}")
print(f"  {'-' * 79}")

src_a = [r["total_sources"] for r in a_ok]
src_b = [r["total_sources"] for r in b_ok]
_compare("Total sources (mean)", src_a, src_b, fmt=".1f")

chk_a = [r["total_chunks"] for r in a_ok]
chk_b = [r["total_chunks"] for r in b_ok]
_compare("Total chunks (mean)", chk_a, chk_b, fmt=".1f")

web_src_b = [r["web_sources"] for r in b_ok]
web_chk_b = [r["web_chunks"] for r in b_ok]
print(f"  {'Web sources in Arm B (mean)':<45} {'n/a':>12} {mean(web_src_b):>12.1f}")
print(f"  {'Web chunks in Arm B (mean)':<45} {'n/a':>12} {mean(web_chk_b):>12.1f}")

web_tier_totals = {}
for r in b_ok:
    for t, c in r.get("web_tiers", {}).items():
        web_tier_totals[t] = web_tier_totals.get(t, 0) + c
print(f"  Web source tiers (B total): {web_tier_totals}")

# ── Web impact ──
print("\n  ── WEB IMPACT (Arm B only) ──")
scenarios_with_web = sum(1 for r in b_ok if r["web_sources"] > 0)
total_assertions_b = sum(r["assertions"] for r in b_ok)
total_web_assertions = sum(r["assertions_using_web"] for r in b_ok)
total_web_only = sum(r["assertions_web_only"] for r in b_ok)
total_findings_b = sum(r["structured_findings"] for r in b_ok)
total_web_findings = sum(r["findings_with_web_support"] for r in b_ok)

print(f"  Scenarios where web added sources:   {scenarios_with_web}/{len(b_ok)}")
print(
    f"  Assertions using web sources:        {total_web_assertions}/{total_assertions_b} ({total_web_assertions / max(total_assertions_b, 1):.0%})"
)
print(
    f"  Assertions from web ONLY:            {total_web_only}/{total_assertions_b} ({total_web_only / max(total_assertions_b, 1):.0%})"
)
print(
    f"  Findings with web support:           {total_web_findings}/{total_findings_b} ({total_web_findings / max(total_findings_b, 1):.0%})"
)

# ── Per-scenario comparison ──
print("\n  ── Per-Scenario Web Impact (B vs A) ──")
helped = neutral = hurt = 0
per_scenario_details = []
for ra, rb in zip(a_ok, b_ok):
    if ra["idx"] != rb["idx"]:
        continue
    # Compare: support coverage, EF routing, LAW
    a_sc = ra.get("support_coverage_ratio") or 0
    b_sc = rb.get("support_coverage_ratio") or 0
    a_ef = 1 if ra["path"] == "evidence_first" else 0
    b_ef = 1 if rb["path"] == "evidence_first" else 0
    a_law = ra["law_ok"]
    b_law = rb["law_ok"]

    score_a = a_sc + a_ef + a_law
    score_b = b_sc + b_ef + b_law

    if score_b > score_a + 0.1:
        helped += 1
        verdict = "HELPED"
    elif score_a > score_b + 0.1:
        hurt += 1
        verdict = "HURT"
    else:
        neutral += 1
        verdict = "NEUTRAL"

    per_scenario_details.append(
        {
            "idx": ra["idx"],
            "verdict": verdict,
            "a_path": ra["path"],
            "b_path": rb["path"],
            "a_sc": a_sc,
            "b_sc": b_sc,
            "b_web_sources": rb["web_sources"],
        }
    )

print(f"  Web HELPED:   {helped}/{len(per_scenario_details)}")
print(f"  Web HURT:     {hurt}/{len(per_scenario_details)}")
print(f"  Web NEUTRAL:  {neutral}/{len(per_scenario_details)}")

if helped > 0:
    print("\n  Scenarios where web HELPED:")
    for d in per_scenario_details:
        if d["verdict"] == "HELPED":
            sc = scenarios[d["idx"]]["scenario"][:80]
            print(f"    idx={d['idx']}: {sc}...")
            print(
                f"      A: path={d['a_path']} sc={d['a_sc']:.2f} → B: path={d['b_path']} sc={d['b_sc']:.2f} web_src={d['b_web_sources']}"
            )

if hurt > 0:
    print("\n  Scenarios where web HURT:")
    for d in per_scenario_details:
        if d["verdict"] == "HURT":
            sc = scenarios[d["idx"]]["scenario"][:80]
            print(f"    idx={d['idx']}: {sc}...")
            print(
                f"      A: path={d['a_path']} sc={d['a_sc']:.2f} → B: path={d['b_path']} sc={d['b_sc']:.2f} web_src={d['b_web_sources']}"
            )

# ── Latency ──
print("\n  ── LATENCY ──")
print(f"  {'Metric':<45} {'A (no-web)':>12} {'B (web)':>12} {'Delta':>10}")
print(f"  {'-' * 79}")

lat_a = [r["elapsed"] for r in a_ok]
lat_b = [r["elapsed"] for r in b_ok]
_compare("Total latency mean (s)", lat_a, lat_b, fmt=".1f", higher_is_better=False)

if lat_a:
    sorted_a = sorted(lat_a)
    p50_a = sorted_a[len(sorted_a) // 2]
    p95_a = sorted_a[int(len(sorted_a) * 0.95)]
else:
    p50_a = p95_a = 0
if lat_b:
    sorted_b = sorted(lat_b)
    p50_b = sorted_b[len(sorted_b) // 2]
    p95_b = sorted_b[int(len(sorted_b) * 0.95)]
else:
    p50_b = p95_b = 0
print(
    f"  {'p50 latency (s)':<45} {p50_a:>12.1f} {p50_b:>12.1f}   {p50_b - p50_a:>+7.1f}"
)
print(
    f"  {'p95 latency (s)':<45} {p95_a:>12.1f} {p95_b:>12.1f}   {p95_b - p95_a:>+7.1f}"
)

syn_a = [r["synthesis_time"] for r in a_ok if r["path"] == "evidence_first"]
syn_b = [r["synthesis_time"] for r in b_ok if r["path"] == "evidence_first"]
_compare("Synthesis time mean (s)", syn_a, syn_b, fmt=".1f", higher_is_better=False)

over300_a = sum(1 for t in lat_a if t > 300)
over300_b = sum(1 for t in lat_b if t > 300)
print(f"  {'Scenarios > 300s':<45} {over300_a:>12} {over300_b:>12}")

# ── Abstention ──
print("\n  ── ABSTENTION ──")
_compare_sum("Total ABSTAIN", "abstain_count", a_ok, b_ok)
_compare_sum("Total HEDGE", "hedge_count", a_ok, b_ok)
_compare(
    "Abstention rate",
    [r["abstention_rate"] for r in a_ok],
    [r["abstention_rate"] for r in b_ok],
)

# ── Verdict ──
print(f"\n  {'=' * 60}")
print("  VERDICT SUMMARY")
print(f"  {'=' * 60}")
print(f"  EF routing:       A={ef_a}/{len(a_ok)} vs B={ef_b}/{len(b_ok)}")
print(f"  EF fallback:      A={fb_a} vs B={fb_b}")
print(
    f"  Support coverage: A={mean(sc_a) if sc_a else 0:.3f} vs B={mean(sc_b) if sc_b else 0:.3f}"
)
print(
    f"  LAW ok/bad:       A={sum(r['law_ok'] for r in a_ok)}/{sum(r['law_bad'] for r in a_ok)} vs B={sum(r['law_ok'] for r in b_ok)}/{sum(r['law_bad'] for r in b_ok)}"
)
print(
    f"  Latency mean:     A={mean(lat_a) if lat_a else 0:.1f}s vs B={mean(lat_b) if lat_b else 0:.1f}s (+{mean(lat_b) - mean(lat_a):.1f}s)"
)
print(f"  Web helped/hurt:  {helped} helped / {hurt} hurt / {neutral} neutral")
print(f"  Web adds sources: {scenarios_with_web}/{len(b_ok)} scenarios")

# ── Save results ──
results = {
    "arm_a": arm_a,
    "arm_b": arm_b,
    "summary": {
        "n_scenarios": N,
        "a_ok": len(a_ok),
        "b_ok": len(b_ok),
        "ef_routing": {"a": ef_a, "b": ef_b},
        "ef_fallback": {"a": fb_a, "b": fb_b},
        "support_coverage_mean": {
            "a": mean(sc_a) if sc_a else 0,
            "b": mean(sc_b) if sc_b else 0,
        },
        "bluf_support_mean": {
            "a": mean(bs_a) if bs_a else 0,
            "b": mean(bs_b) if bs_b else 0,
        },
        "law_ok": {
            "a": sum(r["law_ok"] for r in a_ok),
            "b": sum(r["law_ok"] for r in b_ok),
        },
        "law_bad": {
            "a": sum(r["law_bad"] for r in a_ok),
            "b": sum(r["law_bad"] for r in b_ok),
        },
        "latency_mean": {
            "a": round(mean(lat_a), 1) if lat_a else 0,
            "b": round(mean(lat_b), 1) if lat_b else 0,
        },
        "web_helped": helped,
        "web_hurt": hurt,
        "web_neutral": neutral,
        "scenarios_with_web_sources": scenarios_with_web,
        "label_dist_a": _agg_labels(a_ok),
        "label_dist_b": _agg_labels(b_ok),
    },
    "per_scenario": per_scenario_details,
}

with open("data/eval/web_ab_comparison.json", "w") as f:
    json.dump(results, f, indent=2, default=str)
print("\n  Results saved to data/eval/web_ab_comparison.json")
