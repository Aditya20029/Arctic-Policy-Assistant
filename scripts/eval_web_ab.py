"""Web Retrieval A/B Evaluation: curated-only vs curated+web.

Runs the same N scenarios twice with identical pipeline settings except use_web:
  Arm A: use_web=False (curated corpus only)
  Arm B: use_web=True  (curated + Exa web search)

Measures: generation quality, retrieval behavior, source composition, latency.

Usage:
  python scripts/eval_web_ab.py [N] [START]
  python scripts/eval_web_ab.py 25       # 25 scenarios from hard-scenario list
  python scripts/eval_web_ab.py 10 5     # 10 scenarios starting at index 5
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
indices = (
    HARD_INDICES[:N]
    if START == 0 and N <= len(HARD_INDICES)
    else list(range(START, min(START + N, len(scenarios))))
)


def _safe_get(d, *keys, default=None):
    for k in keys:
        if isinstance(d, dict):
            d = d.get(k, default)
        else:
            return default
    return d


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


# ════════════════════════════════════════════════════════════════════════
# Run one arm
# ════════════════════════════════════════════════════════════════════════
def run_arm(arm_label: str, use_web: bool) -> list[dict]:
    print(f"\n\n{'#' * 80}")
    print(f"  ARM {arm_label}: use_web={use_web}")
    print(f"{'#' * 80}")
    results = []
    for i, idx in enumerate(indices):
        if idx >= len(scenarios):
            break
        scenario = scenarios[idx]["scenario"]
        print(
            f"\n  [{arm_label}][{i + 1}/{len(indices)}] idx={idx}: {scenario[:80]}..."
        )
        t0 = time.time()
        try:
            resp = requests.post(
                f"{BASE_URL}/scenario/analyze",
                json={
                    "scenario_text": scenario,
                    "use_web": use_web,
                    "include_evidence": True,
                },
                timeout=420,
            )
            elapsed = time.time() - t0

            if resp.status_code != 200:
                print(f"    ERROR {resp.status_code}: {resp.text[:200]}")
                results.append(
                    {"idx": idx, "status": "error", "elapsed": round(elapsed, 1)}
                )
                continue

            data = resp.json()
            row = _extract_metrics(data, idx, elapsed)
            results.append(row)

            # Compact log
            path = row["path"]
            n_src = row["total_sources"]
            n_web = row["web_sources"]
            n_cur = row["curated_sources"]
            n_loc = row["local_sources"]
            law_ok = row["law_ok"]
            law_bad = row["law_bad"]
            sc = row.get("support_coverage_ratio", "?")
            print(
                f"    path={path} | src={n_src}(C{n_cur}+W{n_web}+L{n_loc}) | "
                f"law={law_ok}ok/{law_bad}bad | "
                f"support_cov={sc} | {elapsed:.0f}s"
            )

        except Exception as e:
            elapsed = time.time() - t0
            print(f"    EXCEPTION: {e}")
            results.append(
                {
                    "idx": idx,
                    "status": "error",
                    "elapsed": round(elapsed, 1),
                    "error": str(e),
                }
            )

    return results


def _extract_metrics(data: dict, idx: int, elapsed: float) -> dict:
    """Extract all relevant metrics from a scenario response."""
    import re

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

    # ── Source composition ──
    sources = manifest.get("sources", [])
    source_ids = [s["source_id"] for s in sources]
    web_sources = [s for s in sources if s["source_id"].startswith("W")]
    curated_sources = [s for s in sources if s["source_id"].startswith("C")]
    local_sources = [s for s in sources if s["source_id"].startswith("L")]

    # Web source tiers
    web_tiers = {}
    for ws in web_sources:
        t = ws.get("authority_sub_tier") or "unknown"
        web_tiers[t] = web_tiers.get(t, 0) + 1

    # Chunk composition
    chunk_ids = run_manifest.get("evidence", {}).get("chunk_ids", [])
    web_chunks = [c for c in chunk_ids if c.startswith("W")]
    curated_chunks = [c for c in chunk_ids if c.startswith("C")]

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

    # ── Label distribution ──
    label_dist = {}
    for sf in sf_list:
        lab = sf.get("draft_label", "?")
        label_dist[lab] = label_dist.get(lab, 0) + 1

    # ── BLUF ──
    bluf_sentences_arr = data.get("bluf_sentences")
    if isinstance(bluf_sentences_arr, list) and bluf_sentences_arr:
        bluf_sents = bluf_sentences_arr
    else:
        bluf_sents = (
            re.compile(r"(?<=[.!?])\s+").split(bluf.strip()) if bluf.strip() else []
        )
    bluf_supports = support_map.get("bluf_supports", [])
    bluf_covered = sum(1 for bs in bluf_supports if bs.get("assertion_ids"))

    # ── Quotes ──
    quote_count = sum(1 for f in kf if isinstance(f, str) and '"' in f)

    # ── Abstention ──
    abstain_count = sum(1 for d in abstention if d.get("level") == "ABSTAIN")
    hedge_count = sum(1 for d in abstention if d.get("level") == "HEDGE")

    # ── Web-specific: which assertions use web sources? ──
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

    # ── Findings referencing web-sourced assertions ──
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
        # Pipeline
        "path": path,
        "ef_routing_reason": gen_q.get("ef_routing_reason", ""),
        "ef_fallback": gen_q.get("evidence_first_fallback_to_classic", False),
        "fallback_reason": gen_q.get("fallback_reason", ""),
        # Support
        "support_coverage_ratio": gen_q.get("support_coverage_ratio"),
        "bluf_support_coverage_ratio": gen_q.get("bluf_support_coverage_ratio"),
        "structured_finding_ref_validity_rate": gen_q.get(
            "structured_finding_ref_validity_rate"
        ),
        "label_downgrades": gen_q.get("label_downgrades", 0),
        "authority_violations": gen_q.get("authority_violations", 0),
        "quote_failures": gen_q.get("quote_failures", 0),
        "unsupported_claims": gen_q.get("unsupported_claims", 0),
        # Assertions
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
        # BLUF
        "bluf_sentence_count": len(bluf_sents),
        "bluf_supported_sentences": bluf_covered,
        "quotes_in_findings": quote_count,
        # Abstention
        "abstain_count": abstain_count,
        "hedge_count": hedge_count,
        "abstention_rate": gen_q.get("abstention_rate", 0),
        # Source composition
        "total_sources": manifest.get("total_sources", 0),
        "total_chunks": manifest.get("total_chunks", 0),
        "web_sources": len(web_sources),
        "curated_sources": len(curated_sources),
        "local_sources": len(local_sources),
        "web_chunks": len(web_chunks),
        "curated_chunks": len(curated_chunks),
        "web_tiers": web_tiers,
        "source_ids": source_ids,
        # Web impact
        "assertions_using_web": assertions_using_web,
        "assertions_web_only": assertions_web_only,
        "findings_with_web_support": findings_with_web_support,
        # Synthesis
        "synthesis_time": es_diag.get("synthesis_time_s", 0),
        # LAW pipeline
        "law_eligible_assertion_count": gen_q.get("law_eligible_assertion_count"),
        "law_candidate_count": gen_q.get("law_candidate_count"),
        "law_draft_count": gen_q.get("law_draft_count"),
        "law_downgrade_count": gen_q.get("law_downgrade_count"),
    }


# ════════════════════════════════════════════════════════════════════════
# Run both arms
# ════════════════════════════════════════════════════════════════════════
arm_a = run_arm("A (no-web)", use_web=False)
arm_b = run_arm("B (web)", use_web=True)


# ════════════════════════════════════════════════════════════════════════
# A/B Comparison Report
# ════════════════════════════════════════════════════════════════════════
def _ok(results):
    return [r for r in results if r["status"] == "ok"]


def _agg_labels(results):
    d = {}
    for r in results:
        for lab, cnt in r.get("label_dist", {}).items():
            d[lab] = d.get(lab, 0) + cnt
    return d


a_ok, b_ok = _ok(arm_a), _ok(arm_b)

print(f"\n\n{'=' * 80}")
print(f"  WEB RETRIEVAL A/B COMPARISON — {len(indices)} scenarios")
print(f"{'=' * 80}")

print(f"\n  Successful runs: A={len(a_ok)} | B={len(b_ok)}")

# ── 1. Quality Metrics ──
print("\n  ── QUALITY METRICS ──")
print(f"  {'Metric':<45} {'A (no-web)':>12} {'B (web)':>12} {'Delta':>10}")
print(f"  {'-' * 79}")


def _compare(label, a_vals, b_vals, fmt=".3f", higher_is_better=True):
    a_stat = _stats(a_vals) if a_vals else {"mean": 0, "n": 0}
    b_stat = _stats(b_vals) if b_vals else {"mean": 0, "n": 0}
    am, bm = a_stat.get("mean", 0), b_stat.get("mean", 0)
    delta = bm - am
    sign = "+" if delta > 0 else ""
    # Color hint
    if delta == 0:
        indicator = "="
    elif (delta > 0) == higher_is_better:
        indicator = "✓"
    else:
        indicator = "✗"
    print(
        f"  {label:<45} {am:>{len(fmt) + 8}{fmt}} {bm:>{len(fmt) + 8}{fmt}} {sign}{delta:>{len(fmt) + 5}{fmt}} {indicator}"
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


def _compare_rate(
    label, num_key_or_fn, den_key_or_fn, a_results, b_results, higher_is_better=True
):
    if callable(num_key_or_fn):
        an = num_key_or_fn(a_results)
        bn = num_key_or_fn(b_results)
    else:
        an = sum(r.get(num_key_or_fn, 0) for r in a_results)
        bn = sum(r.get(num_key_or_fn, 0) for r in b_results)
    if callable(den_key_or_fn):
        ad = den_key_or_fn(a_results)
        bd = den_key_or_fn(b_results)
    else:
        ad = len(a_results)
        bd = len(b_results)
    ar = an / max(ad, 1)
    br = bn / max(bd, 1)
    delta = br - ar
    sign = "+" if delta > 0 else ""
    if delta == 0:
        indicator = "="
    elif (delta > 0) == higher_is_better:
        indicator = "✓"
    else:
        indicator = "✗"
    print(
        f"  {label:<45} {an}/{ad} ({ar:.0%}){' ':>2} {bn}/{bd} ({br:.0%}){' ':>2} {sign}{delta:>+.0%} {indicator}"
    )


# EF routing
ef_a = sum(1 for r in a_ok if r["path"] == "evidence_first")
ef_b = sum(1 for r in b_ok if r["path"] == "evidence_first")
fb_a = sum(1 for r in a_ok if r.get("ef_fallback"))
fb_b = sum(1 for r in b_ok if r.get("ef_fallback"))
print(f"  {'EF routing':<45} {ef_a}/{len(a_ok)}{' ':>7} {ef_b}/{len(b_ok)}{' ':>7}")
print(
    f"  {'EF fallback':<45} {fb_a}/{max(ef_a, 1)}{' ':>7} {fb_b}/{max(ef_b, 1)}{' ':>7}"
)

# Support coverage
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

# LAW
_compare_sum("[LAW] ok findings", "law_ok", a_ok, b_ok, higher_is_better=True)
_compare_sum("[LAW] bad findings", "law_bad", a_ok, b_ok, higher_is_better=False)
_compare_sum("[LAW] final count", "law_final_count", a_ok, b_ok, higher_is_better=True)
_compare_sum("Label downgrades", "label_downgrades", a_ok, b_ok, higher_is_better=False)
_compare_sum(
    "Authority violations", "authority_violations", a_ok, b_ok, higher_is_better=False
)
_compare_sum("Quote failures", "quote_failures", a_ok, b_ok, higher_is_better=False)

# BLUF
bluf_a = [r["bluf_sentence_count"] for r in a_ok]
bluf_b = [r["bluf_sentence_count"] for r in b_ok]
_compare("BLUF sentence count (mean)", bluf_a, bluf_b, fmt=".1f")
over3_a = sum(1 for c in bluf_a if c > 3)
over3_b = sum(1 for c in bluf_b if c > 3)
print(f"  {'BLUF over 3 sentences':<45} {over3_a:>12} {over3_b:>12}")

# Utilization
util_a = [r["utilization"] for r in a_ok]
util_b = [r["utilization"] for r in b_ok]
_compare("Assertion utilization", util_a, util_b)

# Label distribution
a_labels = _agg_labels(a_ok)
b_labels = _agg_labels(b_ok)
print(f"\n  {'Label distribution A:':<45} {a_labels}")
print(f"  {'Label distribution B:':<45} {b_labels}")


# ── 2. Retrieval / Source Composition ──
print("\n  ── RETRIEVAL & SOURCE COMPOSITION ──")
print(f"  {'Metric':<45} {'A (no-web)':>12} {'B (web)':>12} {'Delta':>10}")
print(f"  {'-' * 79}")

src_a = [r["total_sources"] for r in a_ok]
src_b = [r["total_sources"] for r in b_ok]
_compare("Total sources (mean)", src_a, src_b, fmt=".1f")

chunk_a = [r["total_chunks"] for r in a_ok]
chunk_b = [r["total_chunks"] for r in b_ok]
_compare("Total chunks (mean)", chunk_a, chunk_b, fmt=".1f")

web_src_b = [r["web_sources"] for r in b_ok]
print(
    f"  {'Web sources in Arm B (mean)':<45} {'n/a':>12} {_stats(web_src_b).get('mean', 0):>12.1f}"
)
web_chunk_b = [r["web_chunks"] for r in b_ok]
print(
    f"  {'Web chunks in Arm B (mean)':<45} {'n/a':>12} {_stats(web_chunk_b).get('mean', 0):>12.1f}"
)

# Web tier distribution across all B scenarios
agg_web_tiers = {}
for r in b_ok:
    for t, cnt in r.get("web_tiers", {}).items():
        agg_web_tiers[t] = agg_web_tiers.get(t, 0) + cnt
print(f"  {'Web source tiers (B total):':<45} {agg_web_tiers}")


# ── 3. Web Impact ──
print("\n  ── WEB IMPACT (Arm B only) ──")
scenarios_with_web = sum(1 for r in b_ok if r["web_sources"] > 0)
print(f"  Scenarios where web added sources:   {scenarios_with_web}/{len(b_ok)}")

assertions_web = sum(r["assertions_using_web"] for r in b_ok)
assertions_web_only = sum(r["assertions_web_only"] for r in b_ok)
total_assertions_b = sum(r["assertions"] for r in b_ok)
print(
    f"  Assertions using web sources:        {assertions_web}/{total_assertions_b} ({assertions_web / max(total_assertions_b, 1):.0%})"
)
print(
    f"  Assertions from web ONLY:            {assertions_web_only}/{total_assertions_b} ({assertions_web_only / max(total_assertions_b, 1):.0%})"
)

findings_web = sum(r["findings_with_web_support"] for r in b_ok)
total_findings_b = sum(r["structured_findings"] for r in b_ok)
print(
    f"  Findings with web support:           {findings_web}/{total_findings_b} ({findings_web / max(total_findings_b, 1):.0%})"
)

# Per-scenario web impact detail
print("\n  ── Per-Scenario Web Impact (B vs A) ──")
# Match by idx
a_by_idx = {r["idx"]: r for r in a_ok}
b_by_idx = {r["idx"]: r for r in b_ok}
web_helped = web_hurt = web_neutral = 0
finding_changes = []
for idx in sorted(set(a_by_idx.keys()) & set(b_by_idx.keys())):
    ra, rb = a_by_idx[idx], b_by_idx[idx]
    # Compare: did web change findings?
    a_sf = ra["structured_findings"]
    b_sf = rb["structured_findings"]
    a_law = ra["law_ok"]
    b_law = rb["law_ok"]
    web_src = rb["web_sources"]
    sc_diff = (rb.get("support_coverage_ratio") or 0) - (
        ra.get("support_coverage_ratio") or 0
    )

    if web_src == 0:
        web_neutral += 1
        status = "neutral (no web sources)"
    elif sc_diff > 0.05:
        web_helped += 1
        status = f"HELPED (+{sc_diff:.2f} coverage, +{web_src}W)"
    elif sc_diff < -0.05:
        web_hurt += 1
        status = f"HURT ({sc_diff:.2f} coverage, +{web_src}W)"
    else:
        web_neutral += 1
        status = f"neutral ({sc_diff:+.2f} coverage, +{web_src}W)"
    finding_changes.append(
        {
            "idx": idx,
            "status": status,
            "web_sources": web_src,
            "sc_diff": sc_diff,
            "law_a": a_law,
            "law_b": b_law,
        }
    )

print(f"  Web HELPED:   {web_helped}/{len(finding_changes)}")
print(f"  Web HURT:     {web_hurt}/{len(finding_changes)}")
print(f"  Web NEUTRAL:  {web_neutral}/{len(finding_changes)}")

# Show details for helped/hurt
for fc in finding_changes:
    if "HELPED" in fc["status"] or "HURT" in fc["status"]:
        law_note = ""
        if fc["law_b"] != fc["law_a"]:
            law_note = f" | LAW: {fc['law_a']}→{fc['law_b']}"
        print(f"    [{fc['idx']}] {fc['status']}{law_note}")


# ── 4. Latency ──
print("\n  ── LATENCY ──")
print(f"  {'Metric':<45} {'A (no-web)':>12} {'B (web)':>12} {'Delta':>10}")
print(f"  {'-' * 79}")

el_a = [r["elapsed"] for r in a_ok]
el_b = [r["elapsed"] for r in b_ok]
_compare("Total latency mean (s)", el_a, el_b, fmt=".1f", higher_is_better=False)

# p50 / p95
el_a_s = sorted(el_a)
el_b_s = sorted(el_b)
p50_a = el_a_s[len(el_a_s) // 2] if el_a_s else 0
p50_b = el_b_s[len(el_b_s) // 2] if el_b_s else 0
p95_idx_a = int(len(el_a_s) * 0.95) if el_a_s else 0
p95_idx_b = int(len(el_b_s) * 0.95) if el_b_s else 0
p95_a = el_a_s[min(p95_idx_a, len(el_a_s) - 1)] if el_a_s else 0
p95_b = el_b_s[min(p95_idx_b, len(el_b_s) - 1)] if el_b_s else 0
print(
    f"  {'p50 latency (s)':<45} {p50_a:>12.1f} {p50_b:>12.1f} {p50_b - p50_a:>+10.1f}"
)
print(
    f"  {'p95 latency (s)':<45} {p95_a:>12.1f} {p95_b:>12.1f} {p95_b - p95_a:>+10.1f}"
)

synth_a = [r["synthesis_time"] for r in a_ok if r["synthesis_time"] > 0]
synth_b = [r["synthesis_time"] for r in b_ok if r["synthesis_time"] > 0]
if synth_a or synth_b:
    _compare(
        "Synthesis time mean (s)", synth_a, synth_b, fmt=".1f", higher_is_better=False
    )

timeout_a = sum(1 for r in a_ok if r["elapsed"] > 300)
timeout_b = sum(1 for r in b_ok if r["elapsed"] > 300)
print(f"  {'Scenarios > 300s':<45} {timeout_a:>12} {timeout_b:>12}")


# ── 5. Abstention ──
print("\n  ── ABSTENTION ──")
_compare_sum("Total ABSTAIN", "abstain_count", a_ok, b_ok, higher_is_better=False)
_compare_sum("Total HEDGE", "hedge_count", a_ok, b_ok)
abs_a = [r["abstention_rate"] for r in a_ok]
abs_b = [r["abstention_rate"] for r in b_ok]
_compare("Abstention rate", abs_a, abs_b, higher_is_better=False)


# ── Summary Verdict ──
print(f"\n  {'=' * 60}")
print("  VERDICT SUMMARY")
print(f"  {'=' * 60}")

# Compute overall quality delta
sc_mean_a = mean(sc_a) if sc_a else 0
sc_mean_b = mean(sc_b) if sc_b else 0
law_ok_a = sum(r["law_ok"] for r in a_ok)
law_ok_b = sum(r["law_ok"] for r in b_ok)
law_bad_a = sum(r["law_bad"] for r in a_ok)
law_bad_b = sum(r["law_bad"] for r in b_ok)
lat_mean_a = mean(el_a) if el_a else 0
lat_mean_b = mean(el_b) if el_b else 0

verdicts = []
if sc_mean_b > sc_mean_a + 0.02:
    verdicts.append(f"Web IMPROVES support coverage (+{sc_mean_b - sc_mean_a:.3f})")
elif sc_mean_b < sc_mean_a - 0.02:
    verdicts.append(f"Web REDUCES support coverage ({sc_mean_b - sc_mean_a:.3f})")
else:
    verdicts.append("Web has MINIMAL effect on support coverage")

if law_ok_b > law_ok_a:
    verdicts.append(f"Web HELPS LAW findings ({law_ok_a}→{law_ok_b})")
elif law_ok_b < law_ok_a:
    verdicts.append(f"Web HURTS LAW findings ({law_ok_a}→{law_ok_b})")

if law_bad_b > law_bad_a:
    verdicts.append(
        f"WARNING: Web introduces unsupported LAW ({law_bad_a}→{law_bad_b})"
    )

lat_delta = lat_mean_b - lat_mean_a
if lat_delta > 10:
    verdicts.append(f"Web adds significant latency (+{lat_delta:.0f}s mean)")
elif lat_delta > 3:
    verdicts.append(f"Web adds moderate latency (+{lat_delta:.0f}s mean)")
else:
    verdicts.append(f"Web latency impact minimal (+{lat_delta:.1f}s mean)")

if web_helped > web_hurt:
    verdicts.append(f"Net positive: web helped {web_helped} scenarios, hurt {web_hurt}")
elif web_hurt > web_helped:
    verdicts.append(f"Net negative: web helped {web_helped} scenarios, hurt {web_hurt}")
else:
    verdicts.append(f"Inconclusive: web helped {web_helped}, hurt {web_hurt}")

for v in verdicts:
    print(f"  • {v}")

if web_helped > 0 and web_hurt == 0:
    print("\n  RECOMMENDATION: Web retrieval is safe to enable globally.")
elif web_helped > web_hurt * 2:
    print("\n  RECOMMENDATION: Web retrieval net-positive; consider adaptive gating.")
elif web_hurt >= web_helped:
    print(
        "\n  RECOMMENDATION: Web retrieval not justified globally; gate behind evidence gaps."
    )
else:
    print("\n  RECOMMENDATION: Mixed results; adaptive gating recommended.")


# ── Save ──
outpath = "data/eval/web_ab_results.json"
summary = {
    "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S"),
    "scenarios_run": len(indices),
    "arm_a": {
        "label": "no-web (curated only)",
        "use_web": False,
        "ok": len(a_ok),
        "errors": len(arm_a) - len(a_ok),
        "per_scenario": arm_a,
    },
    "arm_b": {
        "label": "web-enabled (curated + Exa)",
        "use_web": True,
        "ok": len(b_ok),
        "errors": len(arm_b) - len(b_ok),
        "per_scenario": arm_b,
    },
    "comparison": {
        "quality": {
            "support_coverage": {"a": _stats(sc_a), "b": _stats(sc_b)},
            "bluf_support": {"a": _stats(bs_a), "b": _stats(bs_b)},
            "law_ok": {"a": law_ok_a, "b": law_ok_b},
            "law_bad": {"a": law_bad_a, "b": law_bad_b},
            "label_dist": {"a": a_labels, "b": b_labels},
        },
        "web_impact": {
            "helped": web_helped,
            "hurt": web_hurt,
            "neutral": web_neutral,
            "scenarios_with_web": scenarios_with_web,
            "assertions_using_web": assertions_web,
            "assertions_web_only": assertions_web_only,
            "findings_with_web_support": findings_web,
        },
        "latency": {
            "mean": {"a": round(lat_mean_a, 1), "b": round(lat_mean_b, 1)},
            "p50": {"a": round(p50_a, 1), "b": round(p50_b, 1)},
            "p95": {"a": round(p95_a, 1), "b": round(p95_b, 1)},
        },
        "verdicts": verdicts,
        "finding_changes": finding_changes,
    },
}

with open(outpath, "w") as f:
    json.dump(summary, f, indent=2)
print(f"\nResults saved to {outpath}")
