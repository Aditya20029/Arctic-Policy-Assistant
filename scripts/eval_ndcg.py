#!/usr/bin/env python3
"""MVP #6: nDCG-lite evaluation and parameter tuning harness.

Computes per-query graded relevance from keyword overlap + authority tier,
then reports nDCG@5, Precision@5, Authority@5, truncation pressure,
and primary-authority-present — split by query type.

Also supports parameter sweeps (lane weights, sub-query weights) with
tuning guardrails that veto changes degrading authority or spiking
truncation pressure.

Relevance grading (automated, no manual labels needed):
  2 = highly relevant:  chunk matches 60%+ of expected evidence keywords
                        AND source matches any expected source keyword
  1 = partially relevant: chunk matches 30%+ of evidence keywords
                          OR source matches any expected source keyword
  0 = not relevant:    neither condition met

Usage:
    # Baseline run (saves to eval_runs/)
    python scripts/eval_ndcg.py --save-baseline

    # Compare against baseline
    python scripts/eval_ndcg.py

    # Lane weight sweep
    python scripts/eval_ndcg.py --sweep lane_weight

    # Sub-query weight sweep
    python scripts/eval_ndcg.py --sweep sub_weight

    # Full sweep (both)
    python scripts/eval_ndcg.py --sweep all
"""

import argparse
import json
import math
import os
import sqlite3
import sys
import time
from datetime import datetime
from pathlib import Path

# ── Parse --offline / --online BEFORE importing app modules ──
_pre_parser = argparse.ArgumentParser(add_help=False)
_pre_parser.add_argument("--online", action="store_true", default=False)
_pre_args, _ = _pre_parser.parse_known_args()

if not _pre_args.online:
    from scripts.eval_config import apply_offline_ablations

    apply_offline_ablations()

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from app.retrievers.curated_sqlite import curated_retrieve


# ═══════════════════════════════════════════════════════════════════════════
# Relevance grading
# ═══════════════════════════════════════════════════════════════════════════


def _keyword_in_text(keyword: str, text: str) -> bool:
    return keyword.lower() in text.lower()


def _grade_chunk(
    chunk_text: str,
    source_title: str,
    source_url: str,
    entry: dict,
) -> int:
    """Grade a chunk's relevance: 2=highly, 1=partial, 0=none."""
    ev_keywords = entry.get("expected_evidence_keywords", [])
    src_keywords = entry.get("expected_source_keywords", [])

    # Evidence keyword match rate
    if ev_keywords:
        ev_hits = sum(1 for kw in ev_keywords if _keyword_in_text(kw, chunk_text))
        ev_rate = ev_hits / len(ev_keywords)
    else:
        ev_rate = 0.0

    # Source keyword match (title + URL)
    source_text = f"{source_title} {source_url or ''}"
    src_match = (
        any(_keyword_in_text(kw, source_text) for kw in src_keywords)
        if src_keywords
        else False
    )

    # Graded relevance
    if ev_rate >= 0.6 and src_match:
        return 2  # highly relevant
    elif ev_rate >= 0.3 or src_match:
        return 1  # partially relevant
    else:
        return 0  # not relevant


# ═══════════════════════════════════════════════════════════════════════════
# Metrics
# ═══════════════════════════════════════════════════════════════════════════


def _dcg(relevances: list[int], k: int = 5) -> float:
    """Discounted Cumulative Gain at k."""
    total = 0.0
    for i, rel in enumerate(relevances[:k]):
        total += rel / math.log2(i + 2)  # i+2 because log2(1)=0
    return total


def _ndcg(relevances: list[int], k: int = 5) -> float:
    """Normalized DCG at k."""
    dcg_val = _dcg(relevances, k)
    ideal = _dcg(sorted(relevances, reverse=True), k)
    return dcg_val / ideal if ideal > 0 else 0.0


def _precision_at_k(relevances: list[int], k: int = 5) -> float:
    """Precision@k — fraction of top-k chunks with relevance >= 1."""
    top_k = relevances[:k]
    if not top_k:
        return 0.0
    return sum(1 for r in top_k if r >= 1) / len(top_k)


# Authority tier factors for authority-weighted nDCG
_AUTHORITY_TIER_FACTOR = {1: 1.0, 2: 0.9, 3: 0.75}


def _authority_weighted_dcg(
    relevances: list[int],
    tiers: list[int],
    k: int = 5,
) -> float:
    """DCG where gain is multiplied by authority tier factor.

    Detects regressions where relevance stays high but authority quietly erodes.
    """
    total = 0.0
    for i, (rel, tier) in enumerate(zip(relevances[:k], tiers[:k])):
        factor = _AUTHORITY_TIER_FACTOR.get(tier, 0.75)
        total += (rel * factor) / math.log2(i + 2)
    return total


def _authority_weighted_ndcg(
    relevances: list[int],
    tiers: list[int],
    k: int = 5,
) -> float:
    """nDCG with authority-weighted gains.

    Ideal ordering: sort by (relevance * authority_factor) descending.
    """
    aw_dcg = _authority_weighted_dcg(relevances, tiers, k)
    # Ideal: pair up, sort by weighted gain descending
    pairs = list(zip(relevances, tiers))
    ideal_pairs = sorted(
        pairs, key=lambda p: p[0] * _AUTHORITY_TIER_FACTOR.get(p[1], 0.75), reverse=True
    )
    ideal_rels = [p[0] for p in ideal_pairs]
    ideal_tiers = [p[1] for p in ideal_pairs]
    ideal_dcg = _authority_weighted_dcg(ideal_rels, ideal_tiers, k)
    return aw_dcg / ideal_dcg if ideal_dcg > 0 else 0.0


def _get_authority_tiers(db_path: str, source_ids: list[str]) -> dict[str, int]:
    if not source_ids:
        return {}
    con = sqlite3.connect(db_path)
    con.row_factory = sqlite3.Row
    ph = ",".join("?" * len(source_ids))
    rows = con.execute(
        f"SELECT source_id, authority_tier FROM sources WHERE source_id IN ({ph})",
        source_ids,
    ).fetchall()
    con.close()
    return {r["source_id"]: r["authority_tier"] or 3 for r in rows}


def _get_source_info(db_path: str, source_ids: list[str]) -> dict[str, dict]:
    """Get title, URL, authority_tier, doc_type for sources."""
    if not source_ids:
        return {}
    con = sqlite3.connect(db_path)
    con.row_factory = sqlite3.Row
    ph = ",".join("?" * len(source_ids))
    rows = con.execute(
        f"SELECT source_id, title, canonical_url, authority_tier, doc_type FROM sources WHERE source_id IN ({ph})",
        source_ids,
    ).fetchall()
    con.close()
    return {
        r["source_id"]: {
            "title": r["title"] or "",
            "url": r["canonical_url"] or "",
            "tier": r["authority_tier"] or 3,
            "doc_type": r["doc_type"] or "unknown",
        }
        for r in rows
    }


def _primary_authority_present(
    chunks: list,
    source_info: dict[str, dict],
    entry: dict,
    k: int = 5,
) -> bool | None:
    """Check if a primary authority source is present in top-k chunks.

    For legal_provision queries, we need the actual treaty/statute text, not
    just commentary about it. Uses primary_authority_keywords from the label.

    Returns None when the check is not applicable (no primary_authority_keywords).
    """
    pa_keywords = entry.get("primary_authority_keywords", [])
    if not pa_keywords:
        return None  # not applicable — don't count in aggregation

    for chunk in chunks[:k]:
        info = source_info.get(chunk.source_id, {})
        tier = info.get("tier", 3)
        if tier > 2:
            continue  # must be tier 1 or 2
        title = info.get("title", "")
        url = info.get("url", "")
        source_text = f"{title} {url}"
        if any(_keyword_in_text(kw, source_text) for kw in pa_keywords):
            return True
    return False


# ═══════════════════════════════════════════════════════════════════════════
# Per-query evaluation
# ═══════════════════════════════════════════════════════════════════════════


def evaluate_query(db_path: str, entry: dict, k: int = 12) -> dict:
    """Run retrieval for one golden query and compute nDCG metrics."""
    query = entry["query"]
    query_id = entry["query_id"]
    country_filter = entry.get("country_filter")

    t0 = time.perf_counter()
    try:
        pack = curated_retrieve(db_path, query, k=k, country_filter=country_filter)
    except Exception as e:
        pa_keywords = entry.get("primary_authority_keywords", [])
        return {
            "query_id": query_id,
            "query_type": entry.get("query_type", "unknown"),
            "error": str(e),
            "ndcg_5": 0.0,
            "aw_ndcg_5": 0.0,
            "precision_5": 0.0,
            "authority_5": 0.0,
            "primary_authority_present": False if pa_keywords else None,
            "truncation_pressure": 0.0,
            "best_dropped_score": 0.0,
            "retrieval_time_ms": 0,
            "n_chunks": 0,
            "relevances": [],
            "chunk_tiers": [],
        }
    elapsed_ms = int((time.perf_counter() - t0) * 1000)

    # Get source info for grading
    chunk_sids = list(set(c.source_id for c in pack.chunks))
    source_info = _get_source_info(db_path, chunk_sids)

    # Grade each chunk
    relevances = []
    for chunk in pack.chunks:
        info = source_info.get(chunk.source_id, {})
        grade = _grade_chunk(
            chunk.text,
            info.get("title", ""),
            info.get("url", ""),
            entry,
        )
        relevances.append(grade)

    # Metrics
    ndcg_5 = _ndcg(relevances, 5)
    precision_5 = _precision_at_k(relevances, 5)

    # Authority@5: fraction of top-5 chunk sources that are tier 1 or 2
    top5_sids = list(dict.fromkeys(c.source_id for c in pack.chunks[:5]))
    tier_map = _get_authority_tiers(db_path, top5_sids)
    tier12 = sum(1 for sid in top5_sids if tier_map.get(sid, 3) <= 2)
    authority_5 = tier12 / len(top5_sids) if top5_sids else 0.0

    # Per-chunk tiers for authority-weighted nDCG
    chunk_tiers = [source_info.get(c.source_id, {}).get("tier", 3) for c in pack.chunks]
    aw_ndcg_5 = _authority_weighted_ndcg(relevances, chunk_tiers, 5)

    # Primary authority present (None = not applicable for this query)
    pa_present = _primary_authority_present(pack.chunks, source_info, entry, k=5)

    # Truncation pressure (from diagnostics if available)
    trunc_pressure = pack.diagnostics.get("post_rerank_truncation_pressure", 0.0)

    # Best dropped score (from truncation events)
    trunc_events = pack.diagnostics.get("post_rerank_truncation_events", [])
    best_dropped = max(
        (e.get("best_dropped_score", 0.0) for e in trunc_events),
        default=0.0,
    )

    # Gate info
    gate_reason = pack.diagnostics.get("gate_reason", "ok")

    return {
        "query_id": query_id,
        "query_type": entry.get("query_type", "unknown"),
        "ndcg_5": round(ndcg_5, 4),
        "aw_ndcg_5": round(aw_ndcg_5, 4),
        "precision_5": round(precision_5, 4),
        "authority_5": round(authority_5, 3),
        "primary_authority_present": pa_present,
        "truncation_pressure": round(trunc_pressure, 3),
        "best_dropped_score": round(best_dropped, 4),
        "retrieval_time_ms": elapsed_ms,
        "n_chunks": len(pack.chunks),
        "gate_status": "insufficient" if gate_reason != "ok" else "ok",
        "relevances": relevances[:5],
        "chunk_tiers": chunk_tiers[:5],
    }


# ═══════════════════════════════════════════════════════════════════════════
# Aggregation & reporting
# ═══════════════════════════════════════════════════════════════════════════


def aggregate(results: list[dict]) -> dict:
    """Compute aggregate metrics from per-query results."""
    n = len(results)
    if n == 0:
        return {}

    by_type: dict[str, list] = {}
    for r in results:
        by_type.setdefault(r["query_type"], []).append(r)

    def _avg(rs, key):
        vals = [r[key] for r in rs if key in r and r[key] is not None]
        return round(sum(vals) / len(vals), 4) if vals else 0.0

    def _pa_rate(rs):
        """Primary authority rate — only count queries where the check applies (not None)."""
        applicable = [r for r in rs if r.get("primary_authority_present") is not None]
        if not applicable:
            return None  # no queries with primary authority keywords
        return round(
            sum(1 for r in applicable if r["primary_authority_present"])
            / len(applicable),
            3,
        )

    per_type = {}
    for qt, rs in by_type.items():
        pa = _pa_rate(rs)
        per_type[qt] = {
            "n": len(rs),
            "ndcg_5": _avg(rs, "ndcg_5"),
            "aw_ndcg_5": _avg(rs, "aw_ndcg_5"),
            "precision_5": _avg(rs, "precision_5"),
            "authority_5": _avg(rs, "authority_5"),
            "primary_authority_rate": pa,
            "truncation_pressure": _avg(rs, "truncation_pressure"),
            "avg_time_ms": round(_avg(rs, "retrieval_time_ms"), 0),
        }

    pa_overall = _pa_rate(results)
    return {
        "n_queries": n,
        "ndcg_5": _avg(results, "ndcg_5"),
        "aw_ndcg_5": _avg(results, "aw_ndcg_5"),
        "precision_5": _avg(results, "precision_5"),
        "authority_5": _avg(results, "authority_5"),
        "primary_authority_rate": pa_overall,
        "truncation_pressure": _avg(results, "truncation_pressure"),
        "avg_time_ms": round(_avg(results, "retrieval_time_ms"), 0),
        "gate_pass_rate": round(
            sum(1 for r in results if r.get("gate_status") == "ok") / n, 3
        ),
        "by_type": per_type,
    }


def print_report(agg: dict, label: str = "EVALUATION"):
    """Print a formatted report."""
    print()
    print("=" * 70)
    print(f"nDCG-LITE {label} ({agg['n_queries']} queries)")
    print("=" * 70)
    print(f"  nDCG@5:              {agg['ndcg_5']:.4f}")
    print(f"  AW-nDCG@5:           {agg['aw_ndcg_5']:.4f}")
    print(f"  Precision@5:         {agg['precision_5']:.4f}")
    print(f"  Authority@5:         {agg['authority_5']:.1%}")
    pa = agg.get("primary_authority_rate")
    pa_n = (
        sum(
            1
            for r in agg.get("_results_raw", [])
            if r.get("primary_authority_present") is not None
        )
        if "_results_raw" in agg
        else "?"
    )
    if pa is not None:
        print(f"  Primary auth rate:   {pa:.0%}  (n={pa_n} applicable queries)")
    else:
        print(
            "  Primary auth rate:   N/A  (no queries with primary authority keywords)"
        )
    print(f"  Truncation pressure: {agg['truncation_pressure']:.4f}")
    print(f"  Gate pass rate:      {agg['gate_pass_rate']:.0%}")
    print(f"  Avg retrieval time:  {agg['avg_time_ms']:.0f} ms")
    print()
    print("  By query type:")
    for qt, info in agg["by_type"].items():
        pa_str = (
            f"{info['primary_authority_rate']:.0%}"
            if info["primary_authority_rate"] is not None
            else "N/A"
        )
        print(
            f"    {qt:20s}  n={info['n']:2d}  "
            f"nDCG={info['ndcg_5']:.3f}  "
            f"AW={info['aw_ndcg_5']:.3f}  "
            f"P@5={info['precision_5']:.3f}  "
            f"auth={info['authority_5']:.0%}  "
            f"PA={pa_str:>4s}  "
            f"trunc={info['truncation_pressure']:.3f}"
        )


def diff_report(current: dict, baseline: dict) -> str:
    """Generate regression diff between current and baseline."""
    lines = ["", "=" * 70, "REGRESSION DIFF vs BASELINE", "=" * 70]

    metrics = [
        ("nDCG@5", "ndcg_5", False),
        ("AW-nDCG@5", "aw_ndcg_5", False),
        ("Precision@5", "precision_5", False),
        ("Authority@5", "authority_5", False),
        ("Truncation pressure", "truncation_pressure", True),  # lower is better
        ("Gate pass rate", "gate_pass_rate", False),
    ]

    regressions = []
    for label, key, lower_better in metrics:
        cur = current.get(key, 0)
        base = baseline.get(key, 0)
        delta = cur - base
        if lower_better:
            arrow = "+" if delta > 0.001 else ("-" if delta < -0.001 else "=")
            is_regression = delta > 0.02
        else:
            arrow = "+" if delta > 0.001 else ("-" if delta < -0.001 else "=")
            is_regression = delta < -0.02
        lines.append(f"  {label:22s}  {base:.4f} -> {cur:.4f}  ({arrow}{delta:+.4f})")
        if is_regression:
            regressions.append(f"{label}: {delta:+.4f}")

    # Per-type comparison
    lines.append("")
    lines.append("  Per-type nDCG@5 changes:")
    base_types = baseline.get("by_type", {})
    cur_types = current.get("by_type", {})
    for qt in sorted(set(list(base_types.keys()) + list(cur_types.keys()))):
        b_ndcg = base_types.get(qt, {}).get("ndcg_5", 0)
        c_ndcg = cur_types.get(qt, {}).get("ndcg_5", 0)
        delta = c_ndcg - b_ndcg
        lines.append(f"    {qt:20s}  {b_ndcg:.4f} -> {c_ndcg:.4f}  ({delta:+.4f})")

    lines.append("")
    if regressions:
        lines.append(f"  WARNING: REGRESSIONS: {'; '.join(regressions)}")
    else:
        lines.append("  NO REGRESSIONS — safe to merge")
    lines.append("=" * 70)
    return "\n".join(lines)


# ═══════════════════════════════════════════════════════════════════════════
# Parameter sweep
# ═══════════════════════════════════════════════════════════════════════════


def _run_sweep(
    db_path: str,
    entries: list[dict],
    k: int,
    param_name: str,
    param_values: list[float],
    env_var: str,
    baseline_agg: dict | None = None,
) -> list[dict]:
    """Run evaluation across a range of parameter values."""
    sweep_results = []
    for val in param_values:
        print(f"\n--- {param_name} = {val} ---")
        os.environ[env_var] = str(val)

        # Force reimport to pick up env var changes
        import importlib
        import app.retrievers.curated_sqlite as _mod

        importlib.reload(_mod)
        # Rebind the global so evaluate_query() picks up new constants
        global curated_retrieve
        curated_retrieve = _mod.curated_retrieve

        results = []
        for entry in entries:
            r = evaluate_query(db_path, entry, k)
            results.append(r)

        agg = aggregate(results)
        agg["param_name"] = param_name
        agg["param_value"] = val

        # Guardrail check
        passed_guardrails = True
        guardrail_failures = []

        if baseline_agg:
            # Authority@5 for legal_provision must not drop > 10pp
            base_lp_auth = (
                baseline_agg.get("by_type", {})
                .get("legal_provision", {})
                .get("authority_5", 0)
            )
            cur_lp_auth = (
                agg.get("by_type", {}).get("legal_provision", {}).get("authority_5", 0)
            )
            if base_lp_auth - cur_lp_auth > 0.10:
                passed_guardrails = False
                guardrail_failures.append(
                    f"legal_provision authority dropped {base_lp_auth:.0%} -> {cur_lp_auth:.0%}"
                )

            # Primary authority rate must not drop > 15pp (only if applicable)
            base_pa = baseline_agg.get("primary_authority_rate")
            cur_pa = agg.get("primary_authority_rate")
            if base_pa is not None and cur_pa is not None and base_pa - cur_pa > 0.15:
                passed_guardrails = False
                guardrail_failures.append(
                    f"primary authority rate dropped {base_pa:.0%} -> {cur_pa:.0%}"
                )

            # Truncation pressure must not spike > 0.15
            base_tp = baseline_agg.get("truncation_pressure", 0)
            cur_tp = agg.get("truncation_pressure", 0)
            if cur_tp - base_tp > 0.15:
                passed_guardrails = False
                guardrail_failures.append(
                    f"truncation pressure spiked {base_tp:.3f} -> {cur_tp:.3f}"
                )

        agg["passed_guardrails"] = passed_guardrails
        agg["guardrail_failures"] = guardrail_failures

        status = "PASS" if passed_guardrails else "FAIL"
        print(
            f"  nDCG@5={agg['ndcg_5']:.4f}  P@5={agg['precision_5']:.4f}  "
            f"auth={agg['authority_5']:.0%}  trunc={agg['truncation_pressure']:.3f}  "
            f"guardrails={status}"
        )
        if guardrail_failures:
            for gf in guardrail_failures:
                print(f"    GUARDRAIL FAIL: {gf}")

        sweep_results.append(agg)

    # Clean up env var
    if env_var in os.environ:
        del os.environ[env_var]

    return sweep_results


def print_sweep_summary(sweep_results: list[dict]):
    """Print a sweep comparison table."""
    if not sweep_results:
        return
    param_name = sweep_results[0].get("param_name", "?")
    print(f"\n{'=' * 70}")
    print(f"SWEEP SUMMARY: {param_name}")
    print(f"{'=' * 70}")
    print(
        f"  {'Value':>8s}  {'nDCG@5':>8s}  {'AW-nDCG':>8s}  {'P@5':>8s}  {'Auth@5':>8s}  {'PA%':>6s}  {'Trunc':>8s}  {'Guard':>6s}"
    )
    print(
        f"  {'-' * 8}  {'-' * 8}  {'-' * 8}  {'-' * 8}  {'-' * 8}  {'-' * 6}  {'-' * 8}  {'-' * 6}"
    )

    best_ndcg = max(r["ndcg_5"] for r in sweep_results)
    for r in sweep_results:
        marker = " *" if r["ndcg_5"] == best_ndcg and r["passed_guardrails"] else ""
        guard = "PASS" if r["passed_guardrails"] else "FAIL"
        pa = r.get("primary_authority_rate")
        pa_str = f"{pa:5.0%}" if pa is not None else "  N/A"
        print(
            f"  {r['param_value']:8.2f}  {r['ndcg_5']:8.4f}  {r['aw_ndcg_5']:8.4f}  {r['precision_5']:8.4f}  "
            f"{r['authority_5']:7.0%}  {pa_str}  "
            f"{r['truncation_pressure']:8.4f}  {guard:>6s}{marker}"
        )

    # Best passing
    passing = [r for r in sweep_results if r["passed_guardrails"]]
    if passing:
        best = max(passing, key=lambda r: r["ndcg_5"])
        print(
            f"\n  Best (guardrails pass): {param_name}={best['param_value']:.2f} "
            f"nDCG@5={best['ndcg_5']:.4f}  AW-nDCG@5={best['aw_ndcg_5']:.4f}"
        )
    else:
        print("\n  WARNING: No values passed guardrails!")
    print("=" * 70)


# ═══════════════════════════════════════════════════════════════════════════
# Main
# ═══════════════════════════════════════════════════════════════════════════


def main():
    parser = argparse.ArgumentParser(
        description="nDCG-lite evaluation harness (MVP #6)"
    )
    parser.add_argument("--db-path", default=str(PROJECT_ROOT / "data" / "curated.db"))
    parser.add_argument("--k", type=int, default=12)
    parser.add_argument(
        "--queries", default=str(PROJECT_ROOT / "eval" / "golden_labels.jsonl")
    )
    parser.add_argument("--save-baseline", action="store_true")
    parser.add_argument("--baseline", default=None)
    parser.add_argument(
        "--sweep", choices=["lane_weight", "sub_weight", "all"], default=None
    )
    parser.add_argument("--online", action="store_true", default=False)
    args = parser.parse_args()

    # Validate DB
    db_path = Path(args.db_path)
    if not db_path.exists():
        print(f"ERROR: Database not found at {db_path}")
        sys.exit(1)

    # Load golden labels
    queries_path = Path(args.queries)
    if not queries_path.exists():
        print(f"ERROR: {queries_path} not found")
        sys.exit(1)

    entries = []
    with open(queries_path) as f:
        for line in f:
            line = line.strip()
            if line:
                entries.append(json.loads(line))

    eval_mode = "online" if args.online else "offline"
    print(f"nDCG-lite eval: {len(entries)} queries, k={args.k}, mode={eval_mode}")
    print()

    # ── Baseline run ──
    results = []
    for i, entry in enumerate(entries, 1):
        print(
            f"  [{i:2d}/{len(entries)}] {entry['query_id']} — {entry['query'][:55]}...",
            end=" ",
            flush=True,
        )
        r = evaluate_query(str(db_path), entry, args.k)
        results.append(r)
        print(
            f"nDCG={r['ndcg_5']:.3f} P@5={r['precision_5']:.2f} "
            f"auth={r['authority_5']:.0%} {r['gate_status']} {r['retrieval_time_ms']}ms"
        )

    agg = aggregate(results)
    print_report(agg, "BASELINE" if args.save_baseline else "CURRENT")

    # Save results
    out_dir = PROJECT_ROOT / "eval_runs"
    out_dir.mkdir(exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_data = {
        "timestamp": datetime.now().isoformat(),
        "eval_mode": eval_mode,
        "k": args.k,
        **agg,
        "results": results,
    }

    out_path = out_dir / f"ndcg_{ts}.json"
    with open(out_path, "w") as f:
        json.dump(out_data, f, indent=2)
    print(f"\n  Results saved to: {out_path}")

    if args.save_baseline:
        baseline_path = out_dir / "ndcg_baseline.json"
        with open(baseline_path, "w") as f:
            json.dump(out_data, f, indent=2)
        print(f"  Baseline saved to: {baseline_path}")

    # ── Regression diff ──
    baseline_path = args.baseline
    if not baseline_path:
        auto_baseline = out_dir / "ndcg_baseline.json"
        if auto_baseline.exists() and str(auto_baseline) != str(out_path):
            baseline_path = str(auto_baseline)

    if baseline_path and not args.save_baseline:
        try:
            with open(baseline_path) as f:
                baseline_data = json.load(f)
            diff_text = diff_report(agg, baseline_data)
            print(diff_text)
        except Exception as e:
            print(f"\n  Warning: could not load baseline: {e}")

    # ── Parameter sweep ──
    if args.sweep:
        baseline_agg = agg  # use current run as sweep baseline

        if args.sweep in ("lane_weight", "all"):
            print("\n\n" + "=" * 70)
            print("SWEEP: Lane weight (vector)")
            print("=" * 70)
            sweep = _run_sweep(
                str(db_path),
                entries,
                args.k,
                "LANE_WEIGHT_VEC",
                [0.8, 1.0, 1.2, 1.4],
                "LANE_WEIGHT_VEC_OVERRIDE",
                baseline_agg,
            )
            print_sweep_summary(sweep)

            # Save sweep
            sweep_path = out_dir / f"sweep_lane_{ts}.json"
            with open(sweep_path, "w") as f:
                json.dump(sweep, f, indent=2, default=str)
            print(f"  Sweep saved to: {sweep_path}")

        if args.sweep in ("sub_weight", "all"):
            print("\n\n" + "=" * 70)
            print("SWEEP: Sub-query weight")
            print("=" * 70)
            sweep = _run_sweep(
                str(db_path),
                entries,
                args.k,
                "SUB_Q_WEIGHT",
                [0.25, 0.35, 0.45, 0.55],
                "SUB_Q_WEIGHT_OVERRIDE",
                baseline_agg,
            )
            print_sweep_summary(sweep)

            sweep_path = out_dir / f"sweep_subq_{ts}.json"
            with open(sweep_path, "w") as f:
                json.dump(sweep, f, indent=2, default=str)
            print(f"  Sweep saved to: {sweep_path}")


if __name__ == "__main__":
    main()
