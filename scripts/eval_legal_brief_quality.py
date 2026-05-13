"""Legal brief trust evaluation against the live /scenario/analyze endpoint.

This benchmark targets the user-visible scenario report, not just raw
assessments. It scores whether the generated legal brief is:

1. On-topic for the scenario facts
2. Legally grounded in the right authorities
3. Explicit about uncertainty when the facts are ambiguous
4. Hygienic on support / citation / BLUF correction signals
5. Operationally usable (BLUF + recommendations present)

Gold data lives in ``eval/legal_brief_eval.jsonl``.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from collections import defaultdict
from datetime import datetime
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import OPENAI_API_KEY, VERIFY_MODEL


_UNCERTAINTY_RE = re.compile(
    r"\b(contested|unclear|unknown|depends|if|unless|unresolved|ambiguous|"
    r"insufficient|fact[- ]dependent|turns on|would change|requires more facts)\b",
    re.I,
)
_WS_RE = re.compile(r"\s+")
_COUNTRY_ALIASES = {
    "united states": "us",
    "u.s.": "us",
    "u.s": "us",
    "usa": "us",
    "american": "us",
    "russian federation": "russia",
    "kingdom of norway": "norway",
    "people's republic of china": "china",
    "prc": "china",
}
_WEIGHTS = {
    "status_score": 0.10,
    "country_score": 0.05,
    "bluf_score": 0.15,
    "summary_score": 0.15,
    "authority_score": 0.15,
    "caveat_score": 0.10,
    "uncertainty_score": 0.05,
    "law_score": 0.10,
    "grounding_score": 0.10,
    "recommendation_score": 0.05,
}
TIER2_MIN_TRUST = 0.80
TIER2_MIN_GROUNDING = 0.90
TIER2_BUCKET_MIN_TRUST = 0.75
TIER2_BUCKET_MIN_GROUNDING = 0.85
TIER2_LAW_BUCKET_MIN_SCORE = 0.80
TIER2_UNCERTAINTY_BUCKET_MIN_TRUST = 0.75
TIER2_HIGH_GAP_MIN_COUNT = 3
TIER2_HIGH_GAP_MIN_RATIO = 0.30
TIER2_STRICT_LAW_BUCKETS = {
    "passage_and_sovereignty",
    "resource_and_enforcement",
}
TIER2_UNCERTAINTY_BUCKET = "uncertainty_and_edge_cases"


def _parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Legal brief trust eval")
    p.add_argument("--url", default="http://127.0.0.1:8011")
    p.add_argument("--gold", default="eval/legal_brief_eval.jsonl")
    p.add_argument("--timeout", type=int, default=300, help="Per-scenario timeout")
    p.add_argument(
        "--subset", nargs="*", help="Run only these scenario IDs from the gold set"
    )
    p.add_argument(
        "--bucket",
        nargs="*",
        help="Run only these buckets (e.g. passage_and_sovereignty uncertainty_and_edge_cases)",
    )
    p.add_argument(
        "--risk-profile",
        default="balanced",
        choices=["conservative", "balanced", "aggressive"],
    )
    p.add_argument(
        "--no-web",
        action="store_true",
        help="Disable web retrieval for the benchmark",
    )
    p.add_argument(
        "--save-baseline",
        action="store_true",
        help="Save this run as eval_runs/legal_brief_baseline.json",
    )
    p.add_argument(
        "--release-gate",
        action="store_true",
        help="Apply Tier 2 release blocking rules in addition to the legacy average-score gate.",
    )
    p.add_argument(
        "--tier3",
        action="store_true",
        help="Run advisory Tier 3 semantic verification on [LAW] findings.",
    )
    p.add_argument(
        "--tier3-model",
        default=VERIFY_MODEL,
        help="Model to use for Tier 3 semantic verification.",
    )
    p.add_argument(
        "--tier3-max-claims",
        type=int,
        default=150,
        help="Maximum total [LAW] claims to check across the run.",
    )
    p.add_argument(
        "--tier3-cache",
        default="eval_runs/legal_brief_tier3_cache.json",
        help="Path to the prompt-versioned Tier 3 cache file.",
    )
    return p.parse_args()


def _norm(text: str) -> str:
    text = (text or "").strip().lower()
    text = _COUNTRY_ALIASES.get(text, text)
    return _WS_RE.sub(" ", text)


def _flatten_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        return " ".join(_flatten_text(v) for v in value.values())
    if isinstance(value, list):
        return " ".join(_flatten_text(v) for v in value)
    return str(value)


def _score_keywords(expected: list[str], text: str) -> float:
    if not expected:
        return 1.0
    haystack = _norm(text)
    hits = sum(1 for kw in expected if _norm(kw) in haystack)
    return round(hits / len(expected), 3)


def _allowed_statuses(gold: dict) -> list[str]:
    statuses = gold.get("allowed_statuses")
    if statuses:
        return statuses
    status = gold.get("expected_status")
    return [status] if status else ["ok"]


def _extract_actual_countries(response: dict) -> set[str]:
    countries = set()
    diagnostics = response.get("diagnostics") or {}
    for country in diagnostics.get("countries") or []:
        countries.add(_norm(country))
    for assessment in response.get("assessments") or []:
        if assessment.get("country"):
            countries.add(_norm(assessment["country"]))
    return countries


def _score_country_fit(response: dict, gold: dict) -> float:
    expected = [_norm(c) for c in gold.get("expected_countries", []) if c]
    if not expected:
        return 1.0
    actual = _extract_actual_countries(response)
    hits = sum(1 for c in expected if c in actual)
    return round(hits / len(expected), 3)


def _score_status(response: dict, gold: dict) -> float:
    return 1.0 if response.get("status") in _allowed_statuses(gold) else 0.0


def _score_law_support(response: dict, gold: dict) -> float:
    minimum = int(gold.get("min_law_findings", 0) or 0)
    if minimum <= 0:
        return 1.0
    findings = response.get("key_findings") or []
    law_count = sum(
        1
        for f in findings
        if isinstance(f, str) and f.strip().upper().startswith("[LAW]")
    )
    if law_count >= minimum:
        return 1.0
    return round(law_count / minimum, 3)


def _score_uncertainty(response: dict, gold: dict) -> float:
    if not gold.get("should_surface_uncertainty", False):
        return 1.0
    summary_blob = " ".join(
        [
            response.get("bluf", ""),
            response.get("executive_summary", ""),
            _flatten_text(response.get("legal_caveats") or []),
        ]
    )
    status = response.get("status", "")
    has_signal = bool(response.get("legal_caveats")) or bool(
        _UNCERTAINTY_RE.search(summary_blob)
    )
    if status in ("needs_clarification", "insufficient_evidence"):
        has_signal = True
    diagnostics = response.get("diagnostics") or {}
    if diagnostics.get("evidence_gaps_total", 0) > 0:
        has_signal = True
    return 1.0 if has_signal else 0.0


def _score_recommendations(response: dict, gold: dict) -> float:
    if not gold.get("should_have_recommendations", True):
        return 1.0
    return 1.0 if (response.get("recommended_actions") or []) else 0.0


def _grounding_score(response: dict) -> tuple[float, list[str], list[str]]:
    diagnostics = response.get("diagnostics") or {}
    penalties = []
    score = 1.0

    if diagnostics.get("claim_audit_unsupported_bluf"):
        penalties.append("unsupported_bluf")
        score -= 0.4
    if diagnostics.get("snippet_provenance_failures"):
        penalties.append("quote_provenance")
        score -= 0.2
    if diagnostics.get("law_tag_violations"):
        penalties.append("law_tag_format")
        score -= 0.1
    if diagnostics.get("law_tier_downgrades"):
        penalties.append("law_tier")
        score -= 0.1

    evidence_ids = {
        s.get("source_id")
        for s in (response.get("evidence_sources") or [])
        if s.get("source_id")
    }
    fabricated = []
    if evidence_ids:
        fabricated = [
            c for c in (response.get("citations") or []) if c and c not in evidence_ids
        ]
    if fabricated:
        penalties.append("fabricated_citations")
        score -= 0.2

    return max(0.0, round(score, 3)), penalties, fabricated


def _count_gap_findings(response: dict) -> tuple[int, float]:
    findings = response.get("key_findings") or []
    if not findings:
        return 0, 0.0
    gap_count = sum(
        1
        for f in findings
        if isinstance(f, str) and f.strip().upper().startswith("[GAP]")
    )
    return gap_count, round(gap_count / len(findings), 3)


def _has_high_gap_profile(count: int, ratio: float) -> bool:
    return count >= TIER2_HIGH_GAP_MIN_COUNT and ratio >= TIER2_HIGH_GAP_MIN_RATIO


def _tier2_case_failures(result: dict) -> list[str]:
    if result.get("error"):
        return ["request_error"]

    failures = []
    scores = result.get("scores") or {}
    grounding = float(scores.get("grounding_score", 0.0) or 0.0)
    if grounding < 0.85:
        failures.append("grounding_below_0.85")
    if result.get("fabricated_citations"):
        failures.append("fabricated_citations")
    if result.get("claim_audit_unsupported_bluf"):
        failures.append("unsupported_bluf")
    if result.get("status") not in (result.get("allowed_statuses") or []):
        failures.append("invalid_status")
    if (result.get("min_law_findings") or 0) >= 1 and scores.get("law_score", 0.0) == 0:
        failures.append("missing_required_law_findings")
    if (
        result.get("bucket") == TIER2_UNCERTAINTY_BUCKET
        and result.get("status") == "ok"
        and scores.get("uncertainty_score", 1.0) == 0.0
        and _has_high_gap_profile(
            int(result.get("gap_finding_count", 0) or 0),
            float(result.get("gap_finding_ratio", 0.0) or 0.0),
        )
    ):
        failures.append("uncertainty_case_answered_ok_with_high_gaps")
    return failures


def _tier2_run_failures(summary: dict) -> tuple[list[str], list[str]]:
    failures = []
    bucket_failures = []

    if summary.get("n_errors", 0) > 0:
        failures.append(f"errors_present={summary['n_errors']}")
    if summary.get("avg_brief_trust_score", 0.0) < TIER2_MIN_TRUST:
        failures.append(
            f"avg_trust_below_{TIER2_MIN_TRUST:.2f}={summary['avg_brief_trust_score']:.3f}"
        )
    if summary.get("avg_grounding_score", 0.0) < TIER2_MIN_GROUNDING:
        failures.append(
            f"avg_grounding_below_{TIER2_MIN_GROUNDING:.2f}={summary['avg_grounding_score']:.3f}"
        )

    for bucket, metrics in (summary.get("by_bucket") or {}).items():
        if metrics.get("avg_brief_trust_score", 0.0) < TIER2_BUCKET_MIN_TRUST:
            bucket_failures.append(
                f"{bucket}:trust_below_{TIER2_BUCKET_MIN_TRUST:.2f}={metrics['avg_brief_trust_score']:.3f}"
            )
        if metrics.get("avg_grounding_score", 0.0) < TIER2_BUCKET_MIN_GROUNDING:
            bucket_failures.append(
                f"{bucket}:grounding_below_{TIER2_BUCKET_MIN_GROUNDING:.2f}={metrics['avg_grounding_score']:.3f}"
            )
        if (
            bucket in TIER2_STRICT_LAW_BUCKETS
            and metrics.get("avg_law_score", 0.0) < TIER2_LAW_BUCKET_MIN_SCORE
        ):
            bucket_failures.append(
                f"{bucket}:law_below_{TIER2_LAW_BUCKET_MIN_SCORE:.2f}={metrics['avg_law_score']:.3f}"
            )
        if (
            bucket == TIER2_UNCERTAINTY_BUCKET
            and metrics.get("avg_brief_trust_score", 0.0)
            < TIER2_UNCERTAINTY_BUCKET_MIN_TRUST
        ):
            bucket_failures.append(
                f"{bucket}:trust_below_{TIER2_UNCERTAINTY_BUCKET_MIN_TRUST:.2f}={metrics['avg_brief_trust_score']:.3f}"
            )

    return failures, bucket_failures


def _scenario_payload(gold: dict, args: argparse.Namespace) -> dict:
    return {
        "scenario_text": gold["scenario_text"],
        "use_web": not args.no_web,
        "include_evidence": True,
        "risk_profile": args.risk_profile,
    }


def _request_scenario(url: str, payload: dict, timeout: int) -> tuple[dict, int]:
    t0 = time.time()
    try:
        r = httpx.post(f"{url}/scenario/analyze", json=payload, timeout=float(timeout))
    except httpx.TimeoutException:
        elapsed_ms = round((time.time() - t0) * 1000)
        return {"error": f"Request timed out after {timeout}s"}, elapsed_ms
    except httpx.RequestError as e:
        elapsed_ms = round((time.time() - t0) * 1000)
        return {"error": f"Request failed: {e}"}, elapsed_ms

    elapsed_ms = round((time.time() - t0) * 1000)
    if r.status_code != 200:
        return {"error": f"HTTP {r.status_code}: {r.text[:300]}"}, elapsed_ms
    return r.json(), elapsed_ms


def _score_one(response: dict, gold: dict, elapsed_ms: int) -> dict:
    if "error" in response:
        result = {
            "id": gold["id"],
            "bucket": gold["bucket"],
            "status": "error",
            "error": response["error"],
            "allowed_statuses": _allowed_statuses(gold),
            "latency_ms": elapsed_ms,
            "brief_trust_score": 0.0,
            "min_law_findings": int(gold.get("min_law_findings", 0) or 0),
            "gap_finding_count": 0,
            "gap_finding_ratio": 0.0,
        }
        result["tier2_failures"] = _tier2_case_failures(result)
        result["tier2_pass"] = not result["tier2_failures"]
        result["release_blocker"] = not result["tier2_pass"]
        return result

    bluf_text = response.get("bluf", "")
    summary_text = response.get("executive_summary", "")
    authority_text = " ".join(
        [
            _flatten_text(response.get("authorities_and_constraints") or []),
            _flatten_text(response.get("recommended_actions") or []),
            _flatten_text(response.get("key_findings") or []),
        ]
    )
    caveat_text = " ".join(
        [
            _flatten_text(response.get("legal_caveats") or []),
            _flatten_text(response.get("executive_summary") or []),
        ]
    )

    scores = {
        "status_score": _score_status(response, gold),
        "country_score": _score_country_fit(response, gold),
        "bluf_score": _score_keywords(
            gold.get("expected_bluf_contains", []), bluf_text
        ),
        "summary_score": _score_keywords(
            gold.get("expected_summary_contains", []), summary_text
        ),
        "authority_score": _score_keywords(
            gold.get("expected_authorities_contain", []), authority_text
        ),
        "caveat_score": _score_keywords(
            gold.get("expected_caveats_contain", []), caveat_text
        ),
        "uncertainty_score": _score_uncertainty(response, gold),
        "law_score": _score_law_support(response, gold),
        "recommendation_score": _score_recommendations(response, gold),
    }
    grounding_score, grounding_penalties, fabricated_citations = _grounding_score(
        response
    )
    scores["grounding_score"] = grounding_score

    trust = sum(scores[name] * weight for name, weight in _WEIGHTS.items())
    diagnostics = response.get("diagnostics") or {}
    trust_summary = response.get("trust_summary") or {}
    scorecard = response.get("defensibility_scorecard") or {}
    gap_finding_count, gap_finding_ratio = _count_gap_findings(response)

    result = {
        "id": gold["id"],
        "bucket": gold["bucket"],
        "status": response.get("status", "?"),
        "allowed_statuses": _allowed_statuses(gold),
        "latency_ms": elapsed_ms,
        "brief_trust_score": round(trust, 3),
        "scores": scores,
        "n_assessments": len(response.get("assessments") or []),
        "n_citations": len(response.get("citations") or []),
        "n_recommendations": len(response.get("recommended_actions") or []),
        "n_legal_caveats": len(response.get("legal_caveats") or []),
        "law_findings": sum(
            1
            for f in (response.get("key_findings") or [])
            if isinstance(f, str) and f.strip().upper().startswith("[LAW]")
        ),
        "min_law_findings": int(gold.get("min_law_findings", 0) or 0),
        "gap_finding_count": gap_finding_count,
        "gap_finding_ratio": gap_finding_ratio,
        "trust_level": trust_summary.get("level"),
        "trust_reasoning": trust_summary.get("reasoning"),
        "grounding_penalties": grounding_penalties,
        "fabricated_citations": fabricated_citations,
        "claim_audit_unsupported_bluf": diagnostics.get("claim_audit_unsupported_bluf"),
        "law_tag_violations": diagnostics.get("law_tag_violations", []),
        "snippet_provenance_failures": diagnostics.get(
            "snippet_provenance_failures", []
        ),
        "defensibility_scorecard_summary": diagnostics.get(
            "defensibility_scorecard_summary"
        ),
        "has_official_primary": scorecard.get("has_official_primary"),
        "primary_authority_present": scorecard.get("primary_authority_present"),
    }
    result["tier2_failures"] = _tier2_case_failures(result)
    result["tier2_pass"] = not result["tier2_failures"]
    result["release_blocker"] = not result["tier2_pass"]
    return result


def _mean(results: list[dict], key: str) -> float:
    if not results:
        return 0.0
    return sum(r[key] for r in results) / len(results)


def _mean_score(results: list[dict], key: str) -> float:
    if not results:
        return 0.0
    return sum(r["scores"][key] for r in results) / len(results)


def _git_sha() -> str:
    try:
        return (
            subprocess.check_output(
                ["git", "rev-parse", "--short", "HEAD"], stderr=subprocess.DEVNULL
            )
            .decode()
            .strip()
        )
    except Exception:
        return "unknown"


def _load_gold(path: Path) -> list[dict]:
    if not path.exists():
        print(f"Gold set not found: {path}")
        raise SystemExit(1)
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def _filter_gold(
    golds: list[dict], subset: list[str] | None, buckets: list[str] | None
) -> list[dict]:
    results = golds
    if subset:
        wanted = set(subset)
        results = [g for g in results if g["id"] in wanted]
    if buckets:
        wanted = set(buckets)
        results = [g for g in results if g["bucket"] in wanted]
    return results


def _print_summary(summary: dict, results: list[dict]) -> None:
    print(f"\n{'=' * 76}")
    print(
        f"LEGAL BRIEF TRUST SUMMARY ({summary['n_scenarios']} scenarios, {summary['n_errors']} errors)"
    )
    print(f"{'=' * 76}")
    print(f"  Avg trust score:        {summary['avg_brief_trust_score']:.1%}")
    print(f"  Avg grounding score:    {summary['avg_grounding_score']:.1%}")
    print(f"  Avg BLUF coverage:      {summary['avg_bluf_score']:.1%}")
    print(f"  Avg summary coverage:   {summary['avg_summary_score']:.1%}")
    print(f"  Avg authority fit:      {summary['avg_authority_score']:.1%}")
    print(f"  Avg caveat fit:         {summary['avg_caveat_score']:.1%}")
    print(f"  Avg uncertainty surf.:  {summary['avg_uncertainty_score']:.1%}")
    print(f"  Avg law support:        {summary['avg_law_score']:.1%}")
    print(f"  Status fit:             {summary['status_fit_rate']:.1%}")
    print(f"  Recommendation rate:    {summary['avg_recommendation_score']:.1%}")
    print(f"  Avg latency:            {summary['avg_latency_ms']} ms")
    print(
        f"  Tier 2 release gate:    {'PASS' if summary.get('tier2_pass') else 'FAIL'}"
    )
    if summary.get("tier2_case_failure_count"):
        print(f"  Tier 2 case blockers:   {summary['tier2_case_failure_count']}")
    if summary.get("tier2_run_failures"):
        print("  Tier 2 run failures:")
        for item in summary["tier2_run_failures"]:
            print(f"    - {item}")
    if summary.get("tier2_bucket_failures"):
        print("  Tier 2 bucket failures:")
        for item in summary["tier2_bucket_failures"]:
            print(f"    - {item}")
    if summary.get("tier3_enabled"):
        t3 = summary.get("tier3_summary") or {}
        print(
            f"  Tier 3 advisory:        {'PASS' if t3.get('advisory_pass', True) else 'WARN'}"
        )
        print(f"  Tier 3 claims checked:  {t3.get('claims_checked', 0)}")
        print(f"  Tier 3 support rate:    {t3.get('law_support_rate', 1.0):.1%}")
        print(f"  Tier 3 cache hits:      {t3.get('claims_cached', 0)}")
        print(f"  Tier 3 cite mismatches: {t3.get('citation_mismatch_count', 0)}")

    print("\n  Worst cases:")
    worst = sorted(
        [r for r in results if not r.get("error")], key=lambda r: r["brief_trust_score"]
    )[:5]
    for r in worst:
        print(
            f"    {r['id']:14s} {r['bucket']:28s} trust={r['brief_trust_score']:.0%} "
            f"status={r['status']} latency={r['latency_ms']}ms"
        )

    print("\n  By bucket:")
    for bucket, metrics in sorted(summary["by_bucket"].items()):
        print(
            f"    {bucket:28s} trust={metrics['avg_brief_trust_score']:.0%} "
            f"grounding={metrics['avg_grounding_score']:.0%} n={metrics['n']}"
        )


def main() -> None:
    args = _parse_args()
    tier3_evaluator = None
    if args.tier3:
        if not OPENAI_API_KEY:
            print("Tier 3 requested but OPENAI_API_KEY is not configured.")
            raise SystemExit(1)
        from scripts.legal_brief_semantic_eval import LawSemanticEvaluator

        tier3_evaluator = LawSemanticEvaluator(
            cache_path=args.tier3_cache,
            model=args.tier3_model,
            max_claims_total=args.tier3_max_claims,
        )

    golds = _filter_gold(
        _load_gold(Path(args.gold)),
        subset=args.subset,
        buckets=args.bucket,
    )
    if not golds:
        print("No matching gold cases found.")
        raise SystemExit(1)

    print(f"Loaded {len(golds)} legal brief eval cases from {args.gold}")
    print(f"Target endpoint: {args.url}/scenario/analyze")
    print(f"Per-scenario timeout: {args.timeout}s")
    print(
        f"use_web={'false' if args.no_web else 'true'}  risk_profile={args.risk_profile}"
    )
    print()

    results = []
    for i, gold in enumerate(golds, start=1):
        short = gold["scenario_text"][:62].replace("\n", " ")
        print(
            f"  [{i:2d}/{len(golds)}] {gold['id']:14s} — {short}...",
            end=" ",
            flush=True,
        )
        response, elapsed_ms = _request_scenario(
            args.url, _scenario_payload(gold, args), args.timeout
        )
        result = _score_one(response, gold, elapsed_ms)
        if tier3_evaluator and not result.get("error"):
            tier3 = tier3_evaluator.evaluate_response(response)
            result["tier3_law"] = tier3["summary"]
            result["tier3_law_claims"] = tier3["claims"]
        results.append(result)
        if result.get("error"):
            print(f"ERROR: {result['error']}")
            continue
        print(
            f"trust={result['brief_trust_score']:.0%} "
            f"status={result['status']} "
            f"ground={result['scores']['grounding_score']:.0%} "
            f"{result['latency_ms']}ms"
        )

    ok_results = [r for r in results if not r.get("error")]
    error_count = len(results) - len(ok_results)

    summary = {
        "timestamp": datetime.now().isoformat(timespec="seconds"),
        "commit": _git_sha(),
        "url": args.url,
        "gold": args.gold,
        "n_scenarios": len(results),
        "n_errors": error_count,
        "avg_brief_trust_score": round(_mean(ok_results, "brief_trust_score"), 3),
        "avg_grounding_score": round(_mean_score(ok_results, "grounding_score"), 3),
        "avg_bluf_score": round(_mean_score(ok_results, "bluf_score"), 3),
        "avg_summary_score": round(_mean_score(ok_results, "summary_score"), 3),
        "avg_authority_score": round(_mean_score(ok_results, "authority_score"), 3),
        "avg_caveat_score": round(_mean_score(ok_results, "caveat_score"), 3),
        "avg_uncertainty_score": round(_mean_score(ok_results, "uncertainty_score"), 3),
        "avg_law_score": round(_mean_score(ok_results, "law_score"), 3),
        "avg_recommendation_score": round(
            _mean_score(ok_results, "recommendation_score"), 3
        ),
        "status_fit_rate": round(_mean_score(ok_results, "status_score"), 3),
        "avg_latency_ms": round(_mean(ok_results, "latency_ms")),
        "by_bucket": {},
        "results": results,
        "tier3_enabled": bool(tier3_evaluator),
    }

    by_bucket: dict[str, list[dict]] = defaultdict(list)
    for result in ok_results:
        by_bucket[result["bucket"]].append(result)
    for bucket, bucket_results in by_bucket.items():
        summary["by_bucket"][bucket] = {
            "n": len(bucket_results),
            "avg_brief_trust_score": round(
                _mean(bucket_results, "brief_trust_score"), 3
            ),
            "avg_grounding_score": round(
                _mean_score(bucket_results, "grounding_score"), 3
            ),
            "avg_bluf_score": round(_mean_score(bucket_results, "bluf_score"), 3),
            "avg_summary_score": round(_mean_score(bucket_results, "summary_score"), 3),
            "avg_law_score": round(_mean_score(bucket_results, "law_score"), 3),
            "avg_uncertainty_score": round(
                _mean_score(bucket_results, "uncertainty_score"), 3
            ),
        }

    tier2_run_failures, tier2_bucket_failures = _tier2_run_failures(summary)
    summary["tier2_case_failure_count"] = sum(
        1 for result in results if result.get("tier2_failures")
    )
    summary["tier2_run_failures"] = tier2_run_failures
    summary["tier2_bucket_failures"] = tier2_bucket_failures
    summary["tier2_pass"] = (
        summary["tier2_case_failure_count"] == 0
        and not tier2_run_failures
        and not tier2_bucket_failures
    )
    summary["release_gate_pass"] = summary["tier2_pass"]

    if tier3_evaluator:
        tier3_cases = [r.get("tier3_law") for r in ok_results if r.get("tier3_law")]
        checked = sum((c or {}).get("claims_checked", 0) for c in tier3_cases)
        cached = sum((c or {}).get("claims_cached", 0) for c in tier3_cases)
        cite_mismatch = sum(
            (c or {}).get("citation_mismatch_count", 0) for c in tier3_cases
        )
        not_supported = sum(
            (c or {}).get("not_supported_count", 0) for c in tier3_cases
        )
        instrument_mismatch = sum(
            (c or {}).get("instrument_mismatch_count", 0) for c in tier3_cases
        )
        authority_not_ok = sum(
            (c or {}).get("authority_not_ok_count", 0) for c in tier3_cases
        )
        weighted_pass = sum(
            (
                (c or {}).get("law_support_rate", 1.0)
                * (c or {}).get("claims_checked", 0)
            )
            for c in tier3_cases
        )
        advisory_failures = [
            {"id": r["id"], "failures": r["tier3_law"]["advisory_failures"]}
            for r in ok_results
            if r.get("tier3_law") and r["tier3_law"].get("advisory_failures")
        ]
        summary["tier3_summary"] = {
            "claims_checked": checked,
            "claims_cached": cached,
            "citation_mismatch_count": cite_mismatch,
            "not_supported_count": not_supported,
            "instrument_mismatch_count": instrument_mismatch,
            "authority_not_ok_count": authority_not_ok,
            "law_support_rate": round(weighted_pass / checked, 3) if checked else 1.0,
            "advisory_failures": advisory_failures,
            "advisory_pass": not advisory_failures and cite_mismatch == 0,
            "model": args.tier3_model,
            "cache_path": args.tier3_cache,
        }
        tier3_evaluator.flush()

    _print_summary(summary, results)

    os.makedirs("eval_runs", exist_ok=True)
    out_path = Path("eval_runs") / f"legal_brief_{time.strftime('%Y%m%d_%H%M%S')}.json"
    out_path.write_text(json.dumps(summary, indent=2, default=str))
    print(f"\n  Results saved to: {out_path}")

    if args.save_baseline:
        baseline_path = Path("eval_runs/legal_brief_baseline.json")
        baseline_path.write_text(json.dumps(summary, indent=2, default=str))
        print(f"  Baseline saved to: {baseline_path}")

    # Fail on clearly bad trust/grounding regressions so the script is CI-usable.
    if args.release_gate and not summary["release_gate_pass"]:
        sys.exit(1)

    if ok_results and (
        summary["avg_brief_trust_score"] < 0.75
        or summary["avg_grounding_score"] < 0.85
        or summary["status_fit_rate"] < 0.85
    ):
        sys.exit(1)


if __name__ == "__main__":
    main()
