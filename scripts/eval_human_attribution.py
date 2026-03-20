"""
Phase 4.5: Human-Judged Attribution Evaluation

Processes human evaluation judgments and computes attribution quality metrics.

Reads judgment files from data/eval/human_judgments/ and produces:
  - Per-dimension score distributions
  - Inter-annotator agreement (if multiple evaluators)
  - Aggregate attribution quality metrics
  - Comparison with system confidence scores

Usage:
    python scripts/eval_human_attribution.py                    # process all judgments
    python scripts/eval_human_attribution.py --summary          # print summary only
    python scripts/eval_human_attribution.py --create-blank PA-001  # create blank judgment form
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from pathlib import Path

import yaml

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

log = logging.getLogger(__name__)

EVAL_DIR = (
    Path(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))) / "data" / "eval"
)
JUDGMENTS_DIR = EVAL_DIR / "human_judgments"
TEMPLATE_PATH = EVAL_DIR / "human_attribution_eval_template.yaml"

# Score dimensions from the rubric
DIMENSIONS = [
    "attribution_accuracy",
    "source_appropriateness",
    "hedging_quality",
    "factual_accuracy",
    "citation_traceability",
]


def load_template() -> dict:
    """Load the evaluation rubric template."""
    with open(TEMPLATE_PATH, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def create_blank_judgment(scenario_id: str, claims: list[dict] | None = None) -> dict:
    """Create a blank judgment form for a scenario.

    Args:
        scenario_id: ID of the scenario being evaluated.
        claims: Optional list of claims to pre-populate (from pipeline output).

    Returns:
        Blank judgment dict ready for evaluator to fill in.
    """
    judgment = {
        "scenario_id": scenario_id,
        "evaluator_id": "",
        "timestamp": "",
        "overall_attribution_quality": 0,  # 1-5
        "overall_source_quality": 0,  # 1-5
        "balance_across_countries": 0,  # 1-5
        "evaluator_comments": "",
        "missing_perspectives": [],
        "over_represented": [],
        "claim_judgments": [],
    }

    if claims:
        for i, claim in enumerate(claims):
            judgment["claim_judgments"].append(
                {
                    "claim_id": claim.get("claim_id", f"claim-{i + 1}"),
                    "claim_text": claim.get("text", ""),
                    "attributed_to": claim.get("attributed_to", ""),
                    "source_cited": claim.get("source_id", ""),
                    "attribution_accuracy": 0,
                    "source_appropriateness": 0,
                    "hedging_quality": 0,
                    "factual_accuracy": 0,
                    "citation_traceability": 0,
                    "evaluator_notes": "",
                    "correct_attribution": "",
                    "suggested_source": "",
                    "severity": "",
                }
            )
    else:
        # Single placeholder claim for manual population
        judgment["claim_judgments"].append(
            {
                "claim_id": "claim-1",
                "claim_text": "[PASTE CLAIM TEXT HERE]",
                "attributed_to": "",
                "source_cited": "",
                "attribution_accuracy": 0,
                "source_appropriateness": 0,
                "hedging_quality": 0,
                "factual_accuracy": 0,
                "citation_traceability": 0,
                "evaluator_notes": "",
            }
        )

    return judgment


def load_judgments() -> list[dict]:
    """Load all judgment files from the judgments directory."""
    if not JUDGMENTS_DIR.exists():
        return []

    judgments = []
    for fpath in sorted(JUDGMENTS_DIR.glob("*.yaml")) + sorted(
        JUDGMENTS_DIR.glob("*.json")
    ):
        try:
            with open(fpath, "r", encoding="utf-8") as f:
                if fpath.suffix == ".json":
                    data = json.load(f)
                else:
                    data = yaml.safe_load(f)
            if data:
                data["_file"] = str(fpath)
                judgments.append(data)
        except Exception as e:
            log.warning("Failed to load judgment file %s: %s", fpath, e)

    return judgments


def compute_claim_metrics(judgments: list[dict]) -> dict:
    """Compute aggregate metrics across all claim judgments.

    Returns:
        Dict with per-dimension averages, distributions, and aggregate scores.
    """
    all_claims = []
    for j in judgments:
        for cj in j.get("claim_judgments", []):
            all_claims.append(cj)

    if not all_claims:
        return {"total_claims": 0, "dimensions": {}}

    metrics = {
        "total_claims": len(all_claims),
        "dimensions": {},
    }

    for dim in DIMENSIONS:
        scores = [cj.get(dim, 0) for cj in all_claims if cj.get(dim, 0) > 0]
        if scores:
            metrics["dimensions"][dim] = {
                "mean": round(sum(scores) / len(scores), 2),
                "min": min(scores),
                "max": max(scores),
                "count": len(scores),
                "distribution": {s: sum(1 for x in scores if x == s) for s in range(4)},
            }
        else:
            metrics["dimensions"][dim] = {"mean": 0, "count": 0}

    # Composite score per claim
    claim_composites = []
    for cj in all_claims:
        dim_scores = [cj.get(d, 0) for d in DIMENSIONS]
        active_scores = [s for s in dim_scores if s > 0]
        if active_scores:
            claim_composites.append(sum(active_scores) / len(active_scores))

    if claim_composites:
        metrics["composite_mean"] = round(
            sum(claim_composites) / len(claim_composites), 2
        )
        metrics["composite_min"] = round(min(claim_composites), 2)
        metrics["composite_max"] = round(max(claim_composites), 2)

    return metrics


def compute_report_metrics(judgments: list[dict]) -> dict:
    """Compute aggregate report-level metrics."""
    if not judgments:
        return {}

    overall_attr = [
        j.get("overall_attribution_quality", 0)
        for j in judgments
        if j.get("overall_attribution_quality")
    ]
    overall_src = [
        j.get("overall_source_quality", 0)
        for j in judgments
        if j.get("overall_source_quality")
    ]
    balance = [
        j.get("balance_across_countries", 0)
        for j in judgments
        if j.get("balance_across_countries")
    ]

    return {
        "reports_evaluated": len(judgments),
        "overall_attribution_quality": {
            "mean": round(sum(overall_attr) / len(overall_attr), 2)
            if overall_attr
            else 0,
            "count": len(overall_attr),
        },
        "overall_source_quality": {
            "mean": round(sum(overall_src) / len(overall_src), 2) if overall_src else 0,
            "count": len(overall_src),
        },
        "balance_across_countries": {
            "mean": round(sum(balance) / len(balance), 2) if balance else 0,
            "count": len(balance),
        },
    }


def compute_inter_annotator_agreement(judgments: list[dict]) -> dict | None:
    """Compute inter-annotator agreement if multiple evaluators rated same scenarios.

    Uses simple percent agreement (not Cohen's kappa) for simplicity.
    """
    # Group by scenario
    by_scenario: dict[str, list[dict]] = {}
    for j in judgments:
        sid = j.get("scenario_id", "unknown")
        by_scenario.setdefault(sid, []).append(j)

    # Find scenarios with multiple evaluators
    multi = {k: v for k, v in by_scenario.items() if len(v) >= 2}
    if not multi:
        return None

    agreements = []
    for sid, evals in multi.items():
        # Compare first two evaluators on claim-level dimensions
        eval_a = evals[0].get("claim_judgments", [])
        eval_b = evals[1].get("claim_judgments", [])

        for ca, cb in zip(eval_a, eval_b):
            for dim in DIMENSIONS:
                sa = ca.get(dim, -1)
                sb = cb.get(dim, -1)
                if sa >= 0 and sb >= 0:
                    agreements.append(1 if sa == sb else 0)

    if not agreements:
        return None

    return {
        "scenarios_with_multiple_evaluators": len(multi),
        "total_comparisons": len(agreements),
        "exact_agreement_rate": round(sum(agreements) / len(agreements), 3),
    }


def print_summary(judgments: list[dict]) -> None:
    """Print a formatted summary of evaluation results."""
    claim_metrics = compute_claim_metrics(judgments)
    report_metrics = compute_report_metrics(judgments)
    iaa = compute_inter_annotator_agreement(judgments)

    print(f"\n{'=' * 70}")
    print("Human-Judged Attribution Evaluation Summary")
    print(f"{'=' * 70}")
    print(f"Judgment files loaded: {len(judgments)}")
    print(f"Total claims evaluated: {claim_metrics.get('total_claims', 0)}")
    print()

    if claim_metrics.get("dimensions"):
        print("Claim-Level Dimension Scores (0-3 scale):")
        print(f"  {'Dimension':<30} {'Mean':>6} {'Count':>6}")
        print(f"  {'-' * 44}")
        for dim in DIMENSIONS:
            d = claim_metrics["dimensions"].get(dim, {})
            mean = d.get("mean", 0)
            count = d.get("count", 0)
            print(f"  {dim:<30} {mean:>6.2f} {count:>6}")

        if "composite_mean" in claim_metrics:
            print(
                f"\n  Composite: {claim_metrics['composite_mean']:.2f} "
                f"(min={claim_metrics['composite_min']:.2f}, max={claim_metrics['composite_max']:.2f})"
            )

    if report_metrics:
        print("\nReport-Level Scores (1-5 scale):")
        for key in (
            "overall_attribution_quality",
            "overall_source_quality",
            "balance_across_countries",
        ):
            d = report_metrics.get(key, {})
            print(f"  {key:<35} mean={d.get('mean', 0):.2f} (n={d.get('count', 0)})")

    if iaa:
        print("\nInter-Annotator Agreement:")
        print(
            f"  Scenarios with 2+ evaluators: {iaa['scenarios_with_multiple_evaluators']}"
        )
        print(f"  Exact agreement rate: {iaa['exact_agreement_rate']:.1%}")

    if not judgments:
        print("\nNo judgments found. Create blank forms with:")
        print("  python scripts/eval_human_attribution.py --create-blank <scenario_id>")

    print(f"\n{'=' * 70}")


def main():
    parser = argparse.ArgumentParser(description="Process human attribution judgments")
    parser.add_argument("--summary", action="store_true", help="Print summary only")
    parser.add_argument(
        "--create-blank",
        type=str,
        metavar="SCENARIO_ID",
        help="Create a blank judgment form for a scenario",
    )
    parser.add_argument("--output", type=str, help="Output directory for results")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO)

    if args.create_blank:
        JUDGMENTS_DIR.mkdir(parents=True, exist_ok=True)
        judgment = create_blank_judgment(args.create_blank)
        out_path = JUDGMENTS_DIR / f"{args.create_blank}_blank.yaml"
        with open(out_path, "w", encoding="utf-8") as f:
            yaml.dump(judgment, f, default_flow_style=False, sort_keys=False)
        print(f"Created blank judgment form: {out_path}")
        return

    judgments = load_judgments()
    print_summary(judgments)

    # Optionally save metrics
    if args.output:
        os.makedirs(args.output, exist_ok=True)
        metrics = {
            "claim_metrics": compute_claim_metrics(judgments),
            "report_metrics": compute_report_metrics(judgments),
            "inter_annotator": compute_inter_annotator_agreement(judgments),
        }
        out_path = os.path.join(args.output, "attribution_eval_metrics.json")
        with open(out_path, "w") as f:
            json.dump(metrics, f, indent=2)
        print(f"Saved metrics to {out_path}")


if __name__ == "__main__":
    main()
