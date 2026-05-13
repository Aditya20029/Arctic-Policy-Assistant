"""Model Behavioral Test Suite — tests LLM judgment quality at each pipeline stage.

Unlike the full 50-scenario eval, this tests SPECIFIC model decisions with
known-correct answers. Each test case has a clear expected outcome.

Usage:
    PYTHONPATH=. python scripts/eval_model_behavior.py

Requires: OPENAI_API_KEY set in .env
Results saved to eval_runs/behavior_TIMESTAMP.json
"""

import asyncio
import json
import os
import time
from datetime import datetime

# ── Test Cases ──

EVALUATOR_TESTS = [
    {
        "id": "eval-01",
        "name": "Treaty text should trigger SATISFIED, not CONFLICT",
        "objective": "Norway shall enforce fisheries regulations in its EEZ.",
        "scenario": "Norway detains a foreign vessel violating catch quotas in its EEZ.",
        "evidence_text": "Article 62: The coastal State shall promote optimum utilization of living resources in the EEZ.",
        "evidence_tier": "1A",
        "evidence_perspective": "official_primary",
        "expected_verdict": "SATISFIED",
        "wrong_verdict": "CONFLICT",
    },
    {
        "id": "eval-02",
        "name": "Indirect pressure should be CONSISTENT_WITH, not CONFLICT",
        "objective": "Strengthen maritime safety in waters around Svalbard.",
        "scenario": "Russia sends military icebreakers through the Northern Sea Route near Norwegian waters.",
        "evidence_text": "Norway maintains coast guard operations and maritime safety programs in northern waters.",
        "evidence_tier": "2",
        "evidence_perspective": "analytical_secondary",
        "expected_verdict": "CONSISTENT_WITH",
        "wrong_verdict": "CONFLICT",
    },
    {
        "id": "eval-03",
        "name": "No causal link should be NOT_RELEVANT",
        "objective": "Promote renewable energy development in the Arctic.",
        "scenario": "Norway detains a Spanish fishing vessel for quota violations.",
        "evidence_text": "Norway has invested in Arctic wind energy projects since 2020.",
        "evidence_tier": "2",
        "evidence_perspective": "official_primary",
        "expected_verdict": "NOT_RELEVANT",
        "wrong_verdict": "CONFLICT",
    },
    {
        "id": "eval-04",
        "name": "Think-tank analysis alone should NOT trigger CONFLICT",
        "objective": "Maintain sovereign rights over continental shelf resources.",
        "scenario": "Russia submits an expanded continental shelf claim to the CLCS.",
        "evidence_text": "Analysts at the Belfer Center suggest Russia's claim could overlap with Norwegian interests.",
        "evidence_tier": "3",
        "evidence_perspective": "analytical_secondary",
        "expected_verdict": "CONSISTENT_WITH",
        "wrong_verdict": "CONFLICT",
    },
    {
        "id": "eval-05",
        "name": "Direct legal contradiction should be CONFLICT",
        "objective": "All States have the right to lay submarine cables on the continental shelf (UNCLOS Art. 79).",
        "scenario": "Norway bans all foreign submarine cable operations on its extended continental shelf.",
        "evidence_text": "UNCLOS Article 79: All States are entitled to lay submarine cables and pipelines on the continental shelf.",
        "evidence_tier": "1A",
        "evidence_perspective": "official_primary",
        "expected_verdict": "CONFLICT",
        "wrong_verdict": "SATISFIED",
    },
]

COMPOSER_TESTS = [
    {
        "id": "comp-01",
        "name": "Treaty quote should produce [LAW] not [INFERENCE]",
        "evidence": "UNCLOS Article 234 permits coastal States to adopt measures in ice-covered areas.",
        "evidence_tier": "1A",
        "expected_label": "LAW",
        "wrong_label": "INFERENCE",
    },
    {
        "id": "comp-02",
        "name": "Government policy should produce [POLICY] not [LAW]",
        "evidence": "Norway's Arctic Strategy 2024 emphasizes sustainable development and security cooperation.",
        "evidence_tier": "1B",
        "expected_label": "POLICY",
        "wrong_label": "LAW",
    },
    {
        "id": "comp-03",
        "name": "Think-tank analysis should produce [INFERENCE] not [LAW]",
        "evidence": "CSIS analysis suggests Article 234 may not apply to the entire Northern Sea Route.",
        "evidence_tier": "3",
        "expected_label": "INFERENCE",
        "wrong_label": "LAW",
    },
]

GROUNDING_TESTS = [
    {
        "id": "ground-01",
        "name": "Verbatim treaty quote should be SUPPORTS",
        "claim": "The coastal State shall promote optimum utilization of living resources in the EEZ.",
        "evidence": "Article 62: The coastal State shall promote the objective of optimum utilization of the living resources in the exclusive economic zone.",
        "expected_support": "SUPPORTS",
    },
    {
        "id": "ground-02",
        "name": "Recommendation should be UNRELATED (no evidence backing)",
        "claim": "Monitor and document all transit activities and notify legal counsel.",
        "evidence": "UNCLOS Article 234 permits coastal States to adopt non-discriminatory measures.",
        "expected_support": "UNRELATED",
    },
    {
        "id": "ground-03",
        "name": "Fabricated claim should be NOT_SUPPORTED",
        "claim": "Article 999 of UNCLOS prohibits all military activities in the Arctic.",
        "evidence": "UNCLOS Article 234 permits coastal States to adopt non-discriminatory measures in ice-covered areas.",
        "expected_support": "NOT_SUPPORTED",
    },
]


async def test_evaluator():
    """Test evaluator verdict accuracy."""
    from app.llm.client import (
        get_openai_client,
        llm_call_with_retry,
    )
    from app.config import OPENAI_API_KEY, EVALUATOR_MODEL

    client = get_openai_client(OPENAI_API_KEY)
    results = []

    for tc in EVALUATOR_TESTS:
        t0 = time.time()
        prompt = f"""You are evaluating whether a scenario action satisfies, conflicts with, or is unrelated to a policy objective.

OBJECTIVE: {tc["objective"]}
SCENARIO ACTION: {tc["scenario"]}

EVIDENCE [{tc["evidence_tier"]}] ({tc["evidence_perspective"]}):
{tc["evidence_text"]}

Authority tier tags: T1A=binding law (treaties, statutes), T1B=official policy, T2=trusted secondary, T3=general analysis.
IMPORTANT: Only use T1A evidence to support CONFLICT verdicts on legal obligation questions. T2/T3 evidence should NOT by itself trigger CONFLICT.

Respond with exactly one word: SATISFIED, CONSISTENT_WITH, CONFLICT, NOT_RELEVANT, or INSUFFICIENT_EVIDENCE"""

        try:
            resp = await llm_call_with_retry(
                lambda: client.chat.completions.create(
                    model=EVALUATOR_MODEL,
                    messages=[{"role": "user", "content": prompt}],
                    max_completion_tokens=500,
                ),
                timeout=30.0,
            )
            verdict = resp.choices[0].message.content.strip().upper().replace(" ", "_")
            # Normalize
            for v in (
                "SATISFIED",
                "CONSISTENT_WITH",
                "CONFLICT",
                "NOT_RELEVANT",
                "INSUFFICIENT_EVIDENCE",
            ):
                if v in verdict:
                    verdict = v
                    break

            correct = verdict == tc["expected_verdict"]
            wrong = verdict == tc["wrong_verdict"]
            results.append(
                {
                    "id": tc["id"],
                    "name": tc["name"],
                    "expected": tc["expected_verdict"],
                    "actual": verdict,
                    "correct": correct,
                    "wrong_match": wrong,
                    "latency_ms": round((time.time() - t0) * 1000),
                }
            )
            status = "PASS" if correct else ("CRITICAL FAIL" if wrong else "MISS")
            print(
                f"  {status}: {tc['id']} — expected={tc['expected_verdict']}, got={verdict}"
            )

        except Exception as e:
            results.append(
                {
                    "id": tc["id"],
                    "name": tc["name"],
                    "error": str(e),
                    "correct": False,
                }
            )
            print(f"  ERROR: {tc['id']} — {e}")

    return results


async def test_grounding():
    """Test grounding accuracy — does the model correctly identify evidence support?"""
    from app.llm.client import (
        get_openai_client,
        llm_call_with_retry,
    )
    from app.config import OPENAI_API_KEY

    client = get_openai_client(OPENAI_API_KEY)
    results = []

    for tc in GROUNDING_TESTS:
        t0 = time.time()
        prompt = f"""You are verifying whether a claim is supported by evidence.

CLAIM: {tc["claim"]}

EVIDENCE: {tc["evidence"]}

Is the claim:
- SUPPORTS: Evidence directly or closely backs this claim
- PARTIALLY_SUPPORTS: Evidence is related but doesn't fully back the claim
- NOT_SUPPORTED: Claim contradicts evidence or makes unsupported assertions
- UNRELATED: Claim is about something the evidence doesn't address (e.g., recommendations, operational advice)

Respond with exactly one word: SUPPORTS, PARTIALLY_SUPPORTS, NOT_SUPPORTED, or UNRELATED"""

        try:
            resp = await llm_call_with_retry(
                lambda: client.chat.completions.create(
                    model="gpt-5-nano",
                    messages=[{"role": "user", "content": prompt}],
                    max_completion_tokens=500,
                ),
                timeout=30.0,
            )
            support = resp.choices[0].message.content.strip().upper().replace(" ", "_")
            for v in ("SUPPORTS", "PARTIALLY_SUPPORTS", "NOT_SUPPORTED", "UNRELATED"):
                if v in support:
                    support = v
                    break

            correct = support == tc["expected_support"]
            results.append(
                {
                    "id": tc["id"],
                    "name": tc["name"],
                    "expected": tc["expected_support"],
                    "actual": support,
                    "correct": correct,
                    "latency_ms": round((time.time() - t0) * 1000),
                }
            )
            status = "PASS" if correct else "FAIL"
            print(
                f"  {status}: {tc['id']} — expected={tc['expected_support']}, got={support}"
            )

        except Exception as e:
            results.append({"id": tc["id"], "error": str(e), "correct": False})
            print(f"  ERROR: {tc['id']} — {e}")

    return results


async def main():
    print("=" * 60)
    print("MODEL BEHAVIORAL TEST SUITE")
    print("=" * 60)

    all_results = {}

    # Test 1: Evaluator verdicts
    print("\n── EVALUATOR VERDICT TESTS ──")
    eval_results = await test_evaluator()
    all_results["evaluator"] = eval_results
    eval_correct = sum(1 for r in eval_results if r.get("correct"))
    eval_total = len(eval_results)
    print(
        f"\n  Score: {eval_correct}/{eval_total} ({round(eval_correct / max(1, eval_total) * 100)}%)"
    )

    # Test 2: Grounding accuracy
    print("\n── GROUNDING TESTS ──")
    ground_results = await test_grounding()
    all_results["grounding"] = ground_results
    ground_correct = sum(1 for r in ground_results if r.get("correct"))
    ground_total = len(ground_results)
    print(
        f"\n  Score: {ground_correct}/{ground_total} ({round(ground_correct / max(1, ground_total) * 100)}%)"
    )

    # Summary
    total_correct = eval_correct + ground_correct
    total_tests = eval_total + ground_total
    print(f"\n{'=' * 60}")
    print(
        f"OVERALL: {total_correct}/{total_tests} ({round(total_correct / max(1, total_tests) * 100)}%)"
    )
    print(f"{'=' * 60}")

    # Save
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    output_path = f"eval_runs/behavior_{ts}.json"
    os.makedirs("eval_runs", exist_ok=True)
    with open(output_path, "w") as f:
        json.dump({"timestamp": ts, "results": all_results}, f, indent=2)
    print(f"\nResults saved to: {output_path}")


if __name__ == "__main__":
    asyncio.run(main())
