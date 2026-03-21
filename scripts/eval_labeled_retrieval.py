#!/usr/bin/env python3
"""Golden-query retrieval evaluation harness.

Runs retrieval-only (no LLM answer generation) against eval/golden_queries.jsonl
and computes source-hit rate, evidence-hit rate, unique sources, gate status,
and retrieval latency for each query.

Modes:
    --offline (default): No OpenAI calls. Uses BM25-only retrieval with
        rule-based query rewriting.  Safe to run without OPENAI_API_KEY.
    --online:  Full pipeline including LLM query understanding + vector search.

Usage:
    python scripts/eval_labeled_retrieval.py
    python scripts/eval_labeled_retrieval.py --online
    python scripts/eval_labeled_retrieval.py --db-path data/curated.db --k 12
"""

import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path

# ── Parse --offline / --online BEFORE importing app modules ──
# Env vars must be set before app.config is imported.
_pre_parser = argparse.ArgumentParser(add_help=False)
_pre_parser.add_argument("--online", action="store_true", default=False)
_pre_args, _ = _pre_parser.parse_known_args()

if not _pre_args.online:
    # Offline mode: disable LLM-dependent features via env vars.
    # Must be set BEFORE importing app modules (config reads at import time).
    from scripts.eval_config import apply_offline_ablations

    apply_offline_ablations()

# Ensure project root is on path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from app.retrievers.curated_sqlite import curated_retrieve


def _keyword_in_texts(keyword: str, texts: list[str]) -> bool:
    """Case-insensitive keyword search across a list of texts."""
    kw = keyword.lower()
    return any(kw in t.lower() for t in texts)


def _get_authority_tiers(db_path: str, source_ids: list[str]) -> dict[str, int]:
    """Look up authority_tier for given source_ids from the database."""
    if not source_ids:
        return {}
    import sqlite3

    con = sqlite3.connect(db_path)
    con.row_factory = sqlite3.Row
    ph = ",".join("?" * len(source_ids))
    rows = con.execute(
        f"SELECT source_id, authority_tier FROM sources WHERE source_id IN ({ph})",
        source_ids,
    ).fetchall()
    con.close()
    return {r["source_id"]: r["authority_tier"] or 3 for r in rows}


def evaluate_query(db_path: str, entry: dict, k: int) -> dict:
    """Run retrieval for one golden query and compute metrics."""
    query = entry["query"]
    country_filter = entry.get("country_filter")

    t0 = time.perf_counter()
    try:
        pack = curated_retrieve(db_path, query, k=k, country_filter=country_filter)
    except Exception as e:
        return {
            "id": entry["id"],
            "error": str(e),
            "source_hit_rate": 0.0,
            "evidence_hit_rate": 0.0,
            "unique_sources": 0,
            "top_rrf_score": 0.0,
            "gate_status": "error",
            "retrieval_time_ms": 0,
            "mrr": 0.0,
            "authority_at_k": 0.0,
        }
    elapsed_ms = int((time.perf_counter() - t0) * 1000)

    # Source identifiers: title + URL (legal docs often have formal titles
    # that don't contain common acronyms like "UNCLOS", "Polar Code", etc.)
    source_texts = [s.title for s in pack.sources]
    source_texts += [s.canonical_url for s in pack.sources if s.canonical_url]
    # Chunk texts
    chunk_texts = [c.text for c in pack.chunks]

    # Source hit rate
    expected_src = entry.get("expected_sources_contain", [])
    if expected_src:
        src_hits = sum(1 for kw in expected_src if _keyword_in_texts(kw, source_texts))
        source_hit_rate = src_hits / len(expected_src)
    else:
        source_hit_rate = 1.0

    # Evidence hit rate
    expected_ev = entry.get("expected_evidence_contain", [])
    if expected_ev:
        ev_hits = sum(1 for kw in expected_ev if _keyword_in_texts(kw, chunk_texts))
        evidence_hit_rate = ev_hits / len(expected_ev)
    else:
        evidence_hit_rate = 1.0

    # Unique sources
    unique_sources = len(set(c.source_id for c in pack.chunks))

    # Top RRF score (from diagnostics or approximated)
    top_chunks = pack.diagnostics.get("top_chunks", [])
    if top_chunks and isinstance(top_chunks[0], dict):
        top_rrf_score = top_chunks[0].get("score", 0.0)
    else:
        top_rrf_score = 0.0

    # Gate status
    gate_reason = pack.diagnostics.get("gate_reason", "ok")
    gate_status = "insufficient" if gate_reason and gate_reason != "ok" else "ok"

    # ── MRR (Mean Reciprocal Rank) ──
    # Find the first rank (1-based) where any expected source keyword appears
    # Checks both title and URL to handle legal docs with formal titles
    mrr = 0.0
    if expected_src:
        for rank, source in enumerate(pack.sources, 1):
            source_id_texts = [source.title.lower()]
            if source.canonical_url:
                source_id_texts.append(source.canonical_url.lower())
            if any(kw.lower() in t for kw in expected_src for t in source_id_texts):
                mrr = 1.0 / rank
                break

    # ── Authority@K ──
    # Fraction of unique sources in top-K that are tier-1 or tier-2 (authoritative)
    chunk_source_ids = list(set(c.source_id for c in pack.chunks))
    authority_at_k = 0.0
    if chunk_source_ids:
        tier_map = _get_authority_tiers(db_path, chunk_source_ids)
        tier12_count = sum(1 for sid in chunk_source_ids if tier_map.get(sid, 3) <= 2)
        authority_at_k = tier12_count / len(chunk_source_ids)

    return {
        "id": entry["id"],
        "query": query[:80],
        "query_type": entry.get("query_type", "unknown"),
        "source_hit_rate": round(source_hit_rate, 3),
        "evidence_hit_rate": round(evidence_hit_rate, 3),
        "unique_sources": unique_sources,
        "top_rrf_score": round(top_rrf_score, 4),
        "gate_status": gate_status,
        "retrieval_time_ms": elapsed_ms,
        "chunks_retrieved": len(pack.chunks),
        "mrr": round(mrr, 4),
        "authority_at_k": round(authority_at_k, 3),
    }


def _diff_report(current: dict, baseline: dict) -> str:
    """Generate a human-readable diff between current and baseline eval runs."""
    lines = []
    lines.append("")
    lines.append("=" * 70)
    lines.append("REGRESSION DIFF vs BASELINE")
    lines.append("=" * 70)
    lines.append(f"  Baseline: {baseline.get('timestamp', '?')}")
    lines.append(f"  Current:  {current.get('timestamp', '?')}")
    cur_rm = current.get("run_mode", {})
    base_rm = baseline.get("run_mode", {})
    if cur_rm:
        on = [k for k, v in cur_rm.items() if v]
        lines.append(f"  Run mode: {', '.join(on)} ON")
    if base_rm and base_rm != cur_rm:
        on = [k for k, v in base_rm.items() if v]
        lines.append(f"  Baseline mode: {', '.join(on)} ON")
    lines.append("")

    # Aggregate metric deltas
    metrics = [
        ("Source hit rate", "avg_source_hit_rate", "%"),
        ("Evidence hit rate", "avg_evidence_hit_rate", "%"),
        ("MRR (source)", "avg_mrr", ""),
        ("Authority@K", "avg_authority_at_k", "%"),
        ("Avg unique sources", "avg_unique_sources", ""),
        ("Gate pass rate", "gate_pass_rate", "%"),
        ("Avg retrieval time", "avg_retrieval_time_ms", " ms"),
    ]
    regressions = []
    for label, key, suffix in metrics:
        cur_val = current.get(key, 0)
        base_val = baseline.get(key, 0)
        delta = cur_val - base_val
        if suffix == "%":
            delta_str = f"{delta:+.1%}" if abs(delta) > 0.001 else "  0.0%"
            arrow = "↑" if delta > 0.001 else ("↓" if delta < -0.001 else "=")
        elif suffix == " ms":
            delta_str = f"{delta:+.0f}{suffix}"
            # For latency, lower is better
            arrow = "↓" if delta < -1 else ("↑" if delta > 1 else "=")
        else:
            delta_str = f"{delta:+.1f}{suffix}"
            arrow = "↑" if delta > 0.01 else ("↓" if delta < -0.01 else "=")
        lines.append(
            f"  {label:22s}  {base_val:.3f} → {cur_val:.3f}  {arrow} {delta_str}"
        )

        # Track regressions (quality metrics going down, latency going up)
        if key == "avg_retrieval_time_ms":
            if delta > 50:  # >50ms regression
                regressions.append(f"{label}: +{delta:.0f}ms")
        elif delta < -0.02:  # >2pp drop
            regressions.append(f"{label}: {delta:+.1%}")

    # Per-query diff
    base_by_id = {r["id"]: r for r in baseline.get("results", [])}
    cur_by_id = {r["id"]: r for r in current.get("results", [])}

    common_ids = sorted(set(base_by_id.keys()) & set(cur_by_id.keys()))
    degraded = []
    improved = []
    for qid in common_ids:
        b = base_by_id[qid]
        c = cur_by_id[qid]
        src_delta = c["source_hit_rate"] - b["source_hit_rate"]
        ev_delta = c["evidence_hit_rate"] - b["evidence_hit_rate"]
        if src_delta < -0.01 or ev_delta < -0.01:
            degraded.append((qid, src_delta, ev_delta))
        elif src_delta > 0.01 or ev_delta > 0.01:
            improved.append((qid, src_delta, ev_delta))

    lines.append("")
    if degraded:
        lines.append(f"  DEGRADED queries ({len(degraded)}):")
        for qid, sd, ed in degraded:
            lines.append(f"    {qid:12s}  src={sd:+.0%}  ev={ed:+.0%}")
        regressions.append(f"{len(degraded)} degraded queries")
    else:
        lines.append("  No degraded queries ✓")

    if improved:
        lines.append(f"  IMPROVED queries ({len(improved)}):")
        for qid, sd, ed in improved:
            lines.append(f"    {qid:12s}  src={sd:+.0%}  ev={ed:+.0%}")

    # Verdict
    lines.append("")
    if regressions:
        lines.append(f"  ⚠ REGRESSIONS DETECTED: {'; '.join(regressions)}")
    else:
        lines.append("  ✅ NO REGRESSIONS — safe to merge")

    lines.append("=" * 70)
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description="Golden-query retrieval evaluation")
    parser.add_argument(
        "--db-path",
        default=str(PROJECT_ROOT / "data" / "curated.db"),
        help="Path to curated SQLite database",
    )
    parser.add_argument(
        "--k", type=int, default=12, help="Number of chunks to retrieve"
    )
    parser.add_argument(
        "--queries",
        default=str(PROJECT_ROOT / "eval" / "golden_queries.jsonl"),
        help="Path to golden queries JSONL",
    )
    parser.add_argument(
        "--baseline",
        default=None,
        help="Path to baseline eval JSON for regression diff",
    )
    parser.add_argument(
        "--save-baseline",
        action="store_true",
        help="Also save this run as eval_runs/baseline.json",
    )
    parser.add_argument(
        "--online",
        action="store_true",
        default=False,
        help="Enable LLM query understanding + vector search (requires OPENAI_API_KEY)",
    )
    args = parser.parse_args()

    eval_mode = "online" if args.online else "offline"

    # ── Build run_mode descriptor (appears in JSON + console) ──
    run_mode = {
        "offline": not args.online,
        "bm25": True,
        "vector": args.online,
        "query_understanding": args.online,
        "rerank": args.online,
    }

    # ── Fail loudly if DB is missing or has no chunks ──
    db_path = Path(args.db_path)
    if not db_path.exists():
        print(f"ERROR: Database not found at {db_path}")
        sys.exit(1)

    import sqlite3

    _check_con = sqlite3.connect(str(db_path))
    try:
        chunk_count = _check_con.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
        source_count = _check_con.execute("SELECT COUNT(*) FROM sources").fetchone()[0]
    except Exception as e:
        print(f"ERROR: Database at {db_path} is missing required tables: {e}")
        sys.exit(1)
    finally:
        _check_con.close()

    if chunk_count == 0:
        print("ERROR: Database has 0 chunks — nothing to evaluate against")
        sys.exit(1)

    # Load queries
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

    print(f"Loaded {len(entries)} golden queries from {queries_path}")
    print(f"Database: {args.db_path} ({source_count} sources, {chunk_count} chunks)")
    print(f"k={args.k}  mode={eval_mode}")
    enabled = [k for k, v in run_mode.items() if v]
    disabled = [k for k, v in run_mode.items() if not v]
    print(f"  run_mode: {', '.join(enabled)} ON  |  {', '.join(disabled)} OFF")
    print()

    # Run evaluation
    results = []
    for i, entry in enumerate(entries, 1):
        print(
            f"  [{i:2d}/{len(entries)}] {entry['id']} — {entry['query'][:60]}...",
            end=" ",
            flush=True,
        )
        result = evaluate_query(args.db_path, entry, args.k)
        results.append(result)
        status = "OK" if result["gate_status"] == "ok" else "GATE"
        print(
            f"src={result['source_hit_rate']:.0%} ev={result['evidence_hit_rate']:.0%} "
            f"srcs={result['unique_sources']} {status} {result['retrieval_time_ms']}ms"
        )

    # Aggregate metrics
    n = len(results)
    avg_src_hit = sum(r["source_hit_rate"] for r in results) / n
    avg_ev_hit = sum(r["evidence_hit_rate"] for r in results) / n
    avg_sources = sum(r["unique_sources"] for r in results) / n
    avg_time = sum(r["retrieval_time_ms"] for r in results) / n
    gate_ok = sum(1 for r in results if r["gate_status"] == "ok")
    perfect_src = sum(1 for r in results if r["source_hit_rate"] == 1.0)
    perfect_ev = sum(1 for r in results if r["evidence_hit_rate"] == 1.0)

    # MRR and Authority@K
    avg_mrr = sum(r.get("mrr", 0.0) for r in results) / n
    avg_authority = sum(r.get("authority_at_k", 0.0) for r in results) / n

    # By query type
    by_type: dict[str, list] = {}
    for r in results:
        by_type.setdefault(r.get("query_type", "unknown"), []).append(r)

    summary = {
        "timestamp": datetime.now().isoformat(),
        "db_path": args.db_path,
        "k": args.k,
        "eval_mode": eval_mode,
        "run_mode": run_mode,
        "n_queries": n,
        "avg_source_hit_rate": round(avg_src_hit, 3),
        "avg_evidence_hit_rate": round(avg_ev_hit, 3),
        "avg_unique_sources": round(avg_sources, 1),
        "avg_retrieval_time_ms": round(avg_time, 0),
        "gate_pass_rate": round(gate_ok / n, 3),
        "avg_mrr": round(avg_mrr, 3),
        "avg_authority_at_k": round(avg_authority, 3),
        "perfect_source_hit": perfect_src,
        "perfect_evidence_hit": perfect_ev,
        "by_type": {
            qt: {
                "n": len(rs),
                "avg_source_hit": round(
                    sum(r["source_hit_rate"] for r in rs) / len(rs), 3
                ),
                "avg_evidence_hit": round(
                    sum(r["evidence_hit_rate"] for r in rs) / len(rs), 3
                ),
                "avg_mrr": round(sum(r.get("mrr", 0.0) for r in rs) / len(rs), 3),
                "avg_authority": round(
                    sum(r.get("authority_at_k", 0.0) for r in rs) / len(rs), 3
                ),
            }
            for qt, rs in by_type.items()
        },
        "results": results,
    }

    # Save
    out_dir = PROJECT_ROOT / "eval_runs"
    out_dir.mkdir(exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_path = out_dir / f"golden_{ts}.json"
    with open(out_path, "w") as f:
        json.dump(summary, f, indent=2)

    # Print summary
    print()
    print("=" * 70)
    print(f"GOLDEN EVALUATION SUMMARY ({n} queries)")
    print("=" * 70)
    print(f"  Source hit rate:    {avg_src_hit:6.1%}  (perfect: {perfect_src}/{n})")
    print(f"  Evidence hit rate:  {avg_ev_hit:6.1%}  (perfect: {perfect_ev}/{n})")
    print(f"  MRR (source):       {avg_mrr:6.3f}")
    print(f"  Authority@K:        {avg_authority:6.1%}")
    print(f"  Avg unique sources: {avg_sources:5.1f}")
    print(f"  Gate pass rate:     {gate_ok}/{n} ({gate_ok / n:.0%})")
    print(f"  Avg retrieval time: {avg_time:.0f} ms")
    print()
    print("  By query type:")
    for qt, info in summary["by_type"].items():
        print(
            f"    {qt:20s}  n={info['n']:2d}  src={info['avg_source_hit']:.0%}  ev={info['avg_evidence_hit']:.0%}  mrr={info['avg_mrr']:.2f}  auth={info['avg_authority']:.0%}"
        )
    print()
    print(f"  Results saved to: {out_path}")

    # Save as baseline if requested
    if args.save_baseline:
        baseline_path = out_dir / "baseline.json"
        with open(baseline_path, "w") as f:
            json.dump(summary, f, indent=2)
        print(f"  Baseline saved to: {baseline_path}")

    # Regression diff against baseline
    baseline_path = args.baseline
    if not baseline_path:
        # Auto-detect baseline.json in eval_runs/
        auto_baseline = out_dir / "baseline.json"
        if auto_baseline.exists() and str(auto_baseline) != str(out_path):
            baseline_path = str(auto_baseline)

    if baseline_path:
        try:
            with open(baseline_path) as f:
                baseline_data = json.load(f)
            diff_text = _diff_report(summary, baseline_data)
            print(diff_text)

            # Also save diff to file
            diff_path = out_dir / f"diff_{ts}.txt"
            with open(diff_path, "w") as f:
                f.write(diff_text)
            print(f"\n  Diff saved to: {diff_path}")
        except Exception as e:
            print(f"\n  Warning: could not load baseline for diff: {e}")


    # ── Threshold enforcement ─────────────────────────────────────────
    failures = []
    if avg_src_hit < 0.50:
        failures.append(f"Source hit rate: {avg_src_hit:.1%} (threshold: >= 50%)")
    if avg_ev_hit < 0.30:
        failures.append(f"Evidence hit rate: {avg_ev_hit:.1%} (threshold: >= 30%)")
    if avg_authority < 0.40:
        failures.append(f"Authority@K: {avg_authority:.1%} (threshold: >= 40%)")

    if failures:
        print()
        print("THRESHOLD FAILURES (exit 1)")
        for f in failures:
            print(f"  ✗ {f}")
        raise SystemExit(1)
    else:
        print("\n  All quality thresholds passed.")


if __name__ == "__main__":
    main()
