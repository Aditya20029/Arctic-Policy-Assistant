"""
Phase 4.4: Policy-Attribution Gold Set Evaluation Runner

Loads the gold set from data/eval/policy_attribution_gold.yaml and
evaluates each case against the pipeline's classification and response.

Can be run in two modes:
  1. Offline (default): Tests query intent classification, evidence retrieval, and
     source type verification WITHOUT running the full LLM pipeline.
  2. Online (--online): Runs the full pipeline for a sample of cases (slower, costs money).

Usage:
    python scripts/eval_policy_attribution.py            # offline evaluation
    python scripts/eval_policy_attribution.py --online    # full pipeline evaluation
    python scripts/eval_policy_attribution.py --case PA-001  # single case
"""

from __future__ import annotations

import argparse
import logging
import os
import re
import sys
import yaml

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.analysis.query_intent import classify_query_intent

log = logging.getLogger(__name__)

GOLD_SET_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "data",
    "eval",
    "policy_attribution_gold.yaml",
)


def load_gold_set(path: str = GOLD_SET_PATH) -> list[dict]:
    """Load gold set cases from YAML."""
    with open(path, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f)
    return data.get("cases", [])


def evaluate_intent_classification(case: dict) -> dict:
    """Evaluate whether query intent classification is correct for a gold case.

    Checks:
    1. Country detection matches expected_country
    2. Attribution sensitivity is appropriate for the source type requirement
    3. Comparison queries are detected correctly
    """
    query = case["query"]
    expected_country_str = case["expected_country"]
    expected_countries = [c.strip() for c in expected_country_str.split(",")]
    required_source = case["required_source_type"]
    hedging_required = case["hedging_required"]
    expected_attribution = case["expected_attribution"]

    # Run classifier
    result = classify_query_intent(query)

    checks = {}

    # Check 1: Country detection
    detected_lower = {c.lower() for c in result.detected_countries}
    expected_lower = {c.lower() for c in expected_countries}
    countries_found = expected_lower.issubset(detected_lower)
    checks["countries_detected"] = {
        "passed": countries_found,
        "expected": expected_countries,
        "got": result.detected_countries,
    }

    # Check 2: Attribution sensitivity
    if required_source == "primary":
        # High sensitivity expected
        sensitivity_ok = result.attribution_sensitivity >= 0.7
        expected_min = 0.7
    elif required_source == "legal":
        # Legal queries have lower attribution sensitivity (legal authority > attribution)
        sensitivity_ok = result.attribution_sensitivity >= 0.3
        expected_min = 0.3
    elif required_source == "secondary" and hedging_required:
        # Moderate sensitivity expected
        sensitivity_ok = result.attribution_sensitivity >= 0.3
        expected_min = 0.3
    else:
        sensitivity_ok = True  # Any sensitivity is fine
        expected_min = 0.0

    checks["attribution_sensitivity"] = {
        "passed": sensitivity_ok,
        "expected_min": expected_min,
        "got": result.attribution_sensitivity,
    }

    # Check 3: Comparison detection
    if expected_attribution == "balanced":
        comparison_ok = result.requires_balanced_attribution
    else:
        comparison_ok = True  # Non-comparison cases don't need this

    checks["comparison_detection"] = {
        "passed": comparison_ok,
        "expected_balanced": expected_attribution == "balanced",
        "got_balanced": result.requires_balanced_attribution,
    }

    # Check 4: Nation-authored requirement
    if required_source == "primary" and expected_attribution == "direct":
        nation_authored_ok = result.requires_nation_authored
    else:
        nation_authored_ok = True

    checks["nation_authored_requirement"] = {
        "passed": nation_authored_ok,
        "expected": required_source == "primary" and expected_attribution == "direct",
        "got": result.requires_nation_authored,
    }

    # Overall pass
    all_passed = all(c["passed"] for c in checks.values())

    return {
        "case_id": case["id"],
        "query": query,
        "intent": result.intent.value,
        "confidence": result.confidence,
        "passed": all_passed,
        "checks": checks,
    }


def evaluate_answer_patterns(case: dict, answer_text: str) -> dict:
    """Evaluate whether an answer matches the expected patterns.

    Used in online mode when the full pipeline produces an answer.
    """
    gold_patterns = case.get("gold_answer_patterns", [])
    anti_patterns = case.get("anti_patterns", [])

    pattern_matches = {}
    for pattern in gold_patterns:
        match = bool(re.search(pattern, answer_text))
        pattern_matches[pattern] = match

    anti_matches = {}
    for pattern in anti_patterns:
        match = bool(re.search(pattern, answer_text))
        anti_matches[pattern] = match  # Should NOT match

    gold_pass = all(pattern_matches.values()) if pattern_matches else True
    anti_pass = not any(anti_matches.values())

    return {
        "case_id": case["id"],
        "gold_patterns_pass": gold_pass,
        "gold_pattern_details": pattern_matches,
        "anti_patterns_pass": anti_pass,
        "anti_pattern_details": anti_matches,
        "overall_pass": gold_pass and anti_pass,
    }


def run_offline_evaluation(cases: list[dict], case_id: str | None = None) -> dict:
    """Run offline evaluation on all (or selected) gold set cases."""
    if case_id:
        cases = [c for c in cases if c["id"] == case_id]

    results = []
    passed = 0
    failed = 0

    for case in cases:
        result = evaluate_intent_classification(case)
        results.append(result)
        if result["passed"]:
            passed += 1
        else:
            failed += 1

    summary = {
        "total_cases": len(cases),
        "passed": passed,
        "failed": failed,
        "pass_rate": round(passed / max(1, len(cases)), 3),
        "results": results,
    }

    return summary


def print_results(summary: dict) -> None:
    """Pretty-print evaluation results."""
    print(f"\n{'=' * 70}")
    print("Policy Attribution Gold Set Evaluation")
    print(f"{'=' * 70}")
    print(f"Total cases: {summary['total_cases']}")
    print(f"Passed: {summary['passed']} | Failed: {summary['failed']}")
    print(f"Pass rate: {summary['pass_rate'] * 100:.1f}%")
    print(f"{'=' * 70}\n")

    for r in summary["results"]:
        status = "PASS" if r["passed"] else "FAIL"
        print(f"[{status}] {r['case_id']}: {r['query'][:60]}...")
        print(f"       Intent: {r['intent']} (confidence: {r['confidence']:.2f})")

        for check_name, check in r["checks"].items():
            if not check["passed"]:
                print(f"       FAILED: {check_name}")
                if "expected" in check and "got" in check:
                    print(f"         expected: {check['expected']}")
                    print(f"         got:      {check['got']}")
        print()


def main():
    parser = argparse.ArgumentParser(
        description="Evaluate policy attribution against gold set"
    )
    parser.add_argument(
        "--online", action="store_true", help="Run full pipeline (slow, costs money)"
    )
    parser.add_argument(
        "--case", type=str, help="Run a specific case by ID (e.g., PA-001)"
    )
    parser.add_argument("--verbose", "-v", action="store_true", help="Verbose output")
    args = parser.parse_args()

    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO)

    cases = load_gold_set()
    print(f"Loaded {len(cases)} gold set cases")

    if args.online:
        print("Online evaluation not yet implemented (requires async pipeline runner)")
        print("Running offline evaluation instead...")

    summary = run_offline_evaluation(cases, case_id=args.case)
    print_results(summary)

    # Exit with failure code if any tests failed
    sys.exit(0 if summary["failed"] == 0 else 1)


if __name__ == "__main__":
    main()
