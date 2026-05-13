"""Chat answer quality evaluation.

Scores /chat responses on 5 dimensions:
1. Answer correctness (expected keyword coverage)
2. Citation correctness (cited sources match expected patterns)
3. Abstention behavior (abstains when it should, doesn't when it shouldn't)
4. Legal quoting (treaty text quoted for legal_provision queries)
5. Latency

Usage:
    PYTHONPATH=. python scripts/eval_chat_quality.py [--gold eval/chat_gold.jsonl]

Requires OPENAI_API_KEY for LLM calls. Results saved to eval_runs/.
"""

import argparse
import asyncio
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path

# Must set up before app imports
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def _parse_args():
    p = argparse.ArgumentParser(description="Chat answer quality evaluation")
    p.add_argument(
        "--gold", default="eval/chat_gold.jsonl", help="Path to gold set JSONL"
    )
    p.add_argument(
        "--baseline", default=None, help="Path to baseline JSON for regression diff"
    )
    p.add_argument(
        "--save-baseline", action="store_true", help="Save as chat_baseline.json"
    )
    p.add_argument(
        "--timeout", type=int, default=60, help="Per-query timeout in seconds"
    )
    return p.parse_args()


def _score_answer_correctness(response: dict, gold: dict) -> float:
    """Score: fraction of expected_answer_contains keywords found in answer."""
    expected = gold.get("expected_answer_contains", [])
    if not expected:
        return 1.0  # nothing expected = pass
    answer = (response.get("answer") or "").lower()
    found = sum(1 for kw in expected if kw.lower() in answer)
    return found / len(expected)


def _score_citation_correctness(response: dict, gold: dict) -> float:
    """Score: fraction of expected citation patterns found in cited sources."""
    expected = gold.get("expected_citations_match", [])
    if not expected:
        return 1.0
    citation_details = response.get("citation_details", [])
    all_titles = " ".join(
        (d.get("title") or "") + " " + (d.get("source_id") or "")
        for d in citation_details
    ).lower()
    # Also check the citations list
    citations = response.get("citations", [])
    all_cites = all_titles + " " + " ".join(str(c) for c in citations).lower()
    found = sum(1 for kw in expected if kw.lower() in all_cites)
    return found / len(expected)


def _score_abstention(response: dict, gold: dict) -> tuple[float, str]:
    """Score: 1.0 if abstention behavior is correct, 0.0 if wrong.
    Returns (score, detail)."""
    should_abstain = gold.get("should_abstain", False)
    status = response.get("status", "ok")
    answer = (response.get("answer") or "").lower()

    # Status-based abstention is definitive
    has_citations = bool(response.get("citations"))
    if status == "insufficient_evidence":
        is_abstaining = True
    elif status == "ok" and has_citations:
        # System answered with citations — not abstaining, even if the answer
        # text mentions "insufficient" in a substantive context like
        # "insufficient cooperation" or "cannot determine the exact timeline"
        is_abstaining = False
    else:
        # No status signal — fall back to keyword detection for edge cases
        is_abstaining = (
            "don't have enough" in answer
            or ("insufficient" in answer and "evidence" in answer)
            or "no evidence" in answer
            or ("cannot" in answer and "determine" in answer and len(answer) < 200)
        )

    if should_abstain and is_abstaining:
        return 1.0, "correct_abstention"
    elif should_abstain and not is_abstaining:
        return (
            0.0,
            f"should_have_abstained (reason={gold.get('abstention_reason', '?')})",
        )
    elif not should_abstain and is_abstaining:
        return 0.0, "false_abstention"
    else:
        return 1.0, "correct_answer"


def _score_legal_quoting(response: dict, gold: dict) -> float:
    """Score: 1.0 if legal query has quotes, 0.5 if it has citations but no quotes, 0.0 if neither."""
    if not gold.get("should_quote_treaty", False):
        return 1.0  # not applicable
    answer = response.get("answer") or ""
    has_quote = '"' in answer or "\u201c" in answer
    has_citation = bool(response.get("citations"))
    if has_quote and has_citation:
        return 1.0
    elif has_citation:
        return 0.5
    else:
        return 0.0


async def _run_single_query(gold: dict, timeout: int) -> dict:
    """Run a single chat query and score it via HTTP API."""
    import httpx

    query = gold["query"]
    t_start = time.time()
    base_url = os.getenv("EVAL_API_BASE", "http://localhost:8000")
    api_key = os.getenv("API_KEY", "")
    headers = {"x-api-key": api_key} if api_key else {}

    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            r = await client.post(
                f"{base_url}/chat",
                json={"question": query, "use_web": False},
                headers=headers,
            )
            r.raise_for_status()
            response = r.json()
    except asyncio.TimeoutError:
        elapsed_ms = round((time.time() - t_start) * 1000)
        return {
            "id": gold["id"],
            "query": query[:80],
            "error": f"timeout after {timeout}s",
            "latency_ms": elapsed_ms,
            "answer_correctness": 0.0,
            "citation_correctness": 0.0,
            "abstention_score": 0.0,
            "abstention_detail": "timeout",
            "legal_quoting": 0.0,
        }
    except Exception as e:
        elapsed_ms = round((time.time() - t_start) * 1000)
        return {
            "id": gold["id"],
            "query": query[:80],
            "error": f"{type(e).__name__}: {e}",
            "latency_ms": elapsed_ms,
            "answer_correctness": 0.0,
            "citation_correctness": 0.0,
            "abstention_score": 0.0,
            "abstention_detail": "error",
            "legal_quoting": 0.0,
        }

    elapsed_ms = round((time.time() - t_start) * 1000)

    answer_score = _score_answer_correctness(response, gold)
    citation_score = _score_citation_correctness(response, gold)
    abstention_score, abstention_detail = _score_abstention(response, gold)
    legal_score = _score_legal_quoting(response, gold)

    return {
        "id": gold["id"],
        "query": query[:80],
        "query_type": gold.get("query_type", "unknown"),
        "status": response.get("status", "?"),
        "latency_ms": elapsed_ms,
        "answer_correctness": round(answer_score, 3),
        "citation_correctness": round(citation_score, 3),
        "abstention_score": round(abstention_score, 3),
        "abstention_detail": abstention_detail,
        "legal_quoting": round(legal_score, 3),
        "n_citations": len(response.get("citations", [])),
        "answer_length": len(response.get("answer", "")),
        "should_abstain": gold.get("should_abstain", False),
    }


async def main():
    args = _parse_args()

    # Load gold set
    gold_path = Path(args.gold)
    if not gold_path.exists():
        print(f"Gold set not found: {gold_path}")
        sys.exit(1)

    gold_set = [json.loads(line) for line in gold_path.open() if line.strip()]
    print(f"Loaded {len(gold_set)} chat gold queries from {gold_path}")
    print(f"Timeout: {args.timeout}s per query")
    print()

    results = []
    for i, gold in enumerate(gold_set):
        qid = gold["id"]
        query_short = gold["query"][:60]
        print(
            f"  [{i + 1:2d}/{len(gold_set)}] {qid} — {query_short}...",
            end=" ",
            flush=True,
        )

        result = await _run_single_query(gold, args.timeout)
        results.append(result)

        if result.get("error"):
            print(f"ERROR: {result['error']}")
        else:
            print(
                f"ans={result['answer_correctness']:.0%} "
                f"cite={result['citation_correctness']:.0%} "
                f"abst={result['abstention_detail']} "
                f"legal={result['legal_quoting']:.0%} "
                f"{result['latency_ms']}ms"
            )

    # Aggregate
    n = len(results)
    errors = [r for r in results if r.get("error")]
    ok_results = [r for r in results if not r.get("error")]

    def avg(key):
        return sum(r[key] for r in ok_results) / len(ok_results) if ok_results else 0

    avg_latency = avg("latency_ms")

    # Abstention accuracy
    should_abstain = [r for r in results if r.get("should_abstain")]
    should_answer = [r for r in results if not r.get("should_abstain")]
    abstain_correct = sum(1 for r in should_abstain if r["abstention_score"] == 1.0)
    answer_correct = sum(1 for r in should_answer if r["abstention_score"] == 1.0)

    # By query type
    by_type: dict[str, list] = {}
    for r in ok_results:
        by_type.setdefault(r.get("query_type", "unknown"), []).append(r)

    summary = {
        "timestamp": datetime.now().isoformat(),
        "commit": os.popen("git rev-parse --short HEAD 2>/dev/null").read().strip()
        or "unknown",
        "n_queries": n,
        "n_errors": len(errors),
        "avg_answer_correctness": round(avg("answer_correctness"), 3),
        "avg_citation_correctness": round(avg("citation_correctness"), 3),
        "avg_abstention_score": round(avg("abstention_score"), 3),
        "avg_legal_quoting": round(avg("legal_quoting"), 3),
        "avg_latency_ms": round(avg_latency),
        "abstention_accuracy": {
            "should_abstain_n": len(should_abstain),
            "should_abstain_correct": abstain_correct,
            "should_answer_n": len(should_answer),
            "should_answer_correct": answer_correct,
        },
        "by_type": {
            qt: {
                "n": len(rs),
                "avg_answer": round(
                    sum(r["answer_correctness"] for r in rs) / len(rs), 3
                ),
                "avg_citation": round(
                    sum(r["citation_correctness"] for r in rs) / len(rs), 3
                ),
                "avg_legal": round(sum(r["legal_quoting"] for r in rs) / len(rs), 3),
                "avg_latency": round(sum(r["latency_ms"] for r in rs) / len(rs)),
            }
            for qt, rs in sorted(by_type.items())
        },
        "results": results,
    }

    # Print summary
    print()
    print("=" * 70)
    print(f"CHAT QUALITY SUMMARY ({n} queries, {len(errors)} errors)")
    print("=" * 70)
    print(f"  Answer correctness:    {summary['avg_answer_correctness']:.1%}")
    print(f"  Citation correctness:  {summary['avg_citation_correctness']:.1%}")
    print(f"  Abstention accuracy:   {summary['avg_abstention_score']:.1%}")
    print(f"  Legal quoting:         {summary['avg_legal_quoting']:.1%}")
    print(f"  Avg latency:           {summary['avg_latency_ms']} ms")
    print()
    print("  Abstention breakdown:")
    aa = summary["abstention_accuracy"]
    print(
        f"    Should abstain: {aa['should_abstain_correct']}/{aa['should_abstain_n']} correct"
    )
    print(
        f"    Should answer:  {aa['should_answer_correct']}/{aa['should_answer_n']} correct"
    )
    print()
    print("  By query type:")
    for qt, stats in summary["by_type"].items():
        print(
            f"    {qt:20s}  n={stats['n']:2d}  ans={stats['avg_answer']:.0%}  cite={stats['avg_citation']:.0%}  legal={stats['avg_legal']:.0%}  {stats['avg_latency']}ms"
        )

    # Worst queries
    worst = sorted(ok_results, key=lambda r: r["answer_correctness"])[:5]
    if worst:
        print()
        print("  Worst answer correctness:")
        for r in worst:
            print(
                f"    {r['id']} ({r['query_type']}): {r['answer_correctness']:.0%} — {r['query'][:50]}"
            )

    # Save
    out_dir = Path("eval_runs")
    out_dir.mkdir(exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_path = out_dir / f"chat_{ts}.json"
    json.dump(summary, open(out_path, "w"), indent=2, default=str)
    print(f"\n  Results saved to: {out_path}")

    if args.save_baseline:
        baseline_path = out_dir / "chat_baseline.json"
        json.dump(summary, open(baseline_path, "w"), indent=2, default=str)
        print(f"  Baseline saved to: {baseline_path}")

    # Baseline diff
    if args.baseline:
        baseline_path = Path(args.baseline)
        if baseline_path.exists():
            baseline = json.load(open(baseline_path))
            print()
            print("=" * 70)
            print("REGRESSION DIFF vs BASELINE")
            print("=" * 70)
            for key in [
                "avg_answer_correctness",
                "avg_citation_correctness",
                "avg_abstention_score",
                "avg_legal_quoting",
                "avg_latency_ms",
            ]:
                old = baseline.get(key, 0)
                new = summary.get(key, 0)
                delta = new - old
                arrow = "↑" if delta > 0 else "↓" if delta < 0 else "="
                print(f"  {key:30s}  {old:.3f} → {new:.3f}  {arrow} {delta:+.3f}")

    # ── Threshold enforcement ─────────────────────────────────────────
    failures = []
    if summary["avg_answer_correctness"] < 0.50:
        failures.append(
            f"Answer correctness: {summary['avg_answer_correctness']:.1%} (threshold: >= 50%)"
        )
    if summary["avg_citation_correctness"] < 0.70:
        failures.append(
            f"Citation correctness: {summary['avg_citation_correctness']:.1%} (threshold: >= 70%)"
        )

    if failures:
        print()
        print("THRESHOLD FAILURES (exit 1)")
        for f in failures:
            print(f"  ✗ {f}")
        raise SystemExit(1)
    else:
        print("\n  All quality thresholds passed.")


if __name__ == "__main__":
    asyncio.run(main())
