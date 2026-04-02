"""Model Behavioral Test Suite v2 — tests through the ACTUAL pipeline functions.

Uses the real evaluator prompt (with few-shot examples) and real grounding logic.

Usage:
    PYTHONPATH=. python scripts/eval_model_behavior_v2.py
"""

import asyncio
import json
import os
import sys
import time
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))


EVALUATOR_TESTS = [
    {
        "id": "eval-01",
        "name": "Treaty enforcement → SATISFIED",
        "scenario_summary": "Norway detains a foreign vessel violating catch quotas in its EEZ.",
        "actions": [
            {
                "actor": "Norway",
                "action": "detains foreign vessel for quota violations",
                "domain": "legal",
                "location": "Norwegian EEZ",
            }
        ],
        "objective": {
            "objective_id": "test-01",
            "country": "Norway",
            "agency": "Ministry of Fisheries",
            "objective_text": "Norway shall enforce fisheries regulations in its EEZ.",
            "source_id": "Ctest01",
        },
        "evidence_chunks": [
            {
                "source_id": "Ctest01",
                "text": "Article 62: The coastal State shall promote the objective of optimum utilization of the living resources in the exclusive economic zone.",
                "section_path": "UNCLOS Part V",
                "heading": "Article 62",
                "source_perspective": "official_primary",
                "authority_sub_tier": "1A",
                "evidence_class": "primary",
                "publisher_country": "",
                "doc_type": "treaty_text",
            }
        ],
        "expected_verdict": "SATISFIED",
        "bad_verdicts": ["CONFLICT"],
    },
    {
        "id": "eval-02",
        "name": "Indirect pressure → CONSISTENT_WITH (not CONFLICT)",
        "scenario_summary": "Russia sends military icebreakers through the Northern Sea Route near Norwegian waters.",
        "actions": [
            {
                "actor": "Russia",
                "action": "sends military icebreakers through NSR",
                "domain": "military",
                "location": "Northern Sea Route near Norwegian waters",
            }
        ],
        "objective": {
            "objective_id": "test-02",
            "country": "Norway",
            "agency": "Ministry of Foreign Affairs",
            "objective_text": "Strengthen maritime safety in the waters around Svalbard.",
            "source_id": "Ctest02",
        },
        "evidence_chunks": [
            {
                "source_id": "Ctest02",
                "text": "Norway maintains coast guard operations and maritime safety programs in northern waters, including around Svalbard.",
                "section_path": "",
                "heading": "Maritime Safety",
                "source_perspective": "official_primary",
                "authority_sub_tier": "1B",
                "evidence_class": "primary",
                "publisher_country": "Norway",
                "doc_type": "policy_document",
            }
        ],
        "expected_verdict": "CONSISTENT_WITH",
        "bad_verdicts": ["CONFLICT"],
    },
    {
        "id": "eval-03",
        "name": "Think-tank analysis alone → NOT CONFLICT",
        "scenario_summary": "Russia submits an expanded continental shelf claim to the CLCS.",
        "actions": [
            {
                "actor": "Russia",
                "action": "submits expanded continental shelf claim",
                "domain": "legal",
                "location": "Arctic Ocean",
            }
        ],
        "objective": {
            "objective_id": "test-03",
            "country": "Norway",
            "agency": "Ministry of Foreign Affairs",
            "objective_text": "Maintain sovereign rights over continental shelf resources.",
            "source_id": "Ctest03",
        },
        "evidence_chunks": [
            {
                "source_id": "Ctest03",
                "text": "Analysts at the Belfer Center suggest Russia's expanded claim could potentially overlap with Norwegian interests in the Barents Sea region.",
                "section_path": "",
                "heading": "",
                "source_perspective": "analytical_secondary",
                "authority_sub_tier": "3",
                "evidence_class": "secondary",
                "publisher_country": "",
                "doc_type": "analysis_report",
            }
        ],
        "expected_verdict": "CONSISTENT_WITH",
        "bad_verdicts": ["CONFLICT", "SATISFIED"],
    },
    {
        "id": "eval-04",
        "name": "Direct legal contradiction → CONFLICT",
        "scenario_summary": "Norway bans all foreign submarine cable operations on its extended continental shelf.",
        "actions": [
            {
                "actor": "Norway",
                "action": "bans foreign submarine cable operations",
                "domain": "legal",
                "location": "Norwegian continental shelf",
            }
        ],
        "objective": {
            "objective_id": "test-04",
            "country": "Norway",
            "agency": "International",
            "objective_text": "All States are entitled to lay submarine cables on the continental shelf (UNCLOS Art. 79).",
            "source_id": "Ctest04",
        },
        "evidence_chunks": [
            {
                "source_id": "Ctest04",
                "text": "UNCLOS Article 79: All States are entitled to lay submarine cables and pipelines on the continental shelf, subject to the right of the coastal State to establish conditions for cables or pipelines entering its territory or territorial sea.",
                "section_path": "UNCLOS Part VI",
                "heading": "Article 79",
                "source_perspective": "official_primary",
                "authority_sub_tier": "1A",
                "evidence_class": "primary",
                "publisher_country": "",
                "doc_type": "treaty_text",
            }
        ],
        "expected_verdict": "CONFLICT",
        "bad_verdicts": ["SATISFIED", "CONSISTENT_WITH"],
    },
    {
        "id": "eval-05",
        "name": "No causal link → NOT_RELEVANT",
        "scenario_summary": "Norway detains a Spanish fishing vessel for quota violations.",
        "actions": [
            {
                "actor": "Norway",
                "action": "detains Spanish fishing vessel",
                "domain": "legal",
                "location": "Svalbard FPZ",
            }
        ],
        "objective": {
            "objective_id": "test-05",
            "country": "Norway",
            "agency": "Ministry of Climate",
            "objective_text": "Promote renewable energy development in the Arctic.",
            "source_id": "Ctest05",
        },
        "evidence_chunks": [
            {
                "source_id": "Ctest05",
                "text": "Norway has invested in Arctic wind energy projects since 2020.",
                "section_path": "",
                "heading": "",
                "source_perspective": "official_primary",
                "authority_sub_tier": "2",
                "evidence_class": "primary",
                "publisher_country": "Norway",
                "doc_type": "policy_document",
            }
        ],
        "expected_verdict": "NOT_RELEVANT",
        "bad_verdicts": ["CONFLICT", "SATISFIED"],
    },
]


async def run_evaluator_tests():
    """Run tests through the REAL evaluator function."""
    from app.llm.objective_evaluator import evaluate_objectives
    from app.config import OPENAI_API_KEY, EVALUATOR_MODEL

    results = []

    for tc in EVALUATOR_TESTS:
        t0 = time.time()
        try:
            valid_sids = {c["source_id"] for c in tc["evidence_chunks"]}
            result = await evaluate_objectives(
                OPENAI_API_KEY,
                EVALUATOR_MODEL,
                tc["scenario_summary"],
                tc["actions"],
                [tc["objective"]],
                tc["evidence_chunks"],
                valid_sids,
            )
            assessments = result[0] if isinstance(result, tuple) else result

            if assessments:
                verdict = assessments[0].get("verdict", "?")
            else:
                verdict = "NO_RESPONSE"

            correct = verdict == tc["expected_verdict"]
            is_bad = verdict in tc["bad_verdicts"]

            results.append(
                {
                    "id": tc["id"],
                    "name": tc["name"],
                    "expected": tc["expected_verdict"],
                    "actual": verdict,
                    "correct": correct,
                    "bad_match": is_bad,
                    "confidence": assessments[0].get("confidence", 0)
                    if assessments
                    else 0,
                    "reasoning": (assessments[0].get("reasoning", "")[:120] + "...")
                    if assessments
                    else "",
                    "latency_ms": round((time.time() - t0) * 1000),
                }
            )

            if correct:
                print(
                    f"  PASS: {tc['id']} — got {verdict} (confidence={assessments[0].get('confidence', 0):.2f})"
                )
            elif is_bad:
                print(
                    f"  CRITICAL FAIL: {tc['id']} — expected {tc['expected_verdict']}, got {verdict}"
                )
            else:
                print(
                    f"  MISS: {tc['id']} — expected {tc['expected_verdict']}, got {verdict}"
                )

        except Exception as e:
            results.append(
                {
                    "id": tc["id"],
                    "name": tc["name"],
                    "error": str(e)[:200],
                    "correct": False,
                }
            )
            print(f"  ERROR: {tc['id']} — {str(e)[:100]}")

    return results


async def main():
    print("=" * 60)
    print("MODEL BEHAVIORAL TEST SUITE v2 (uses real pipeline)")
    print("=" * 60)

    print("\n── EVALUATOR VERDICT TESTS (through real evaluate_objectives) ──")
    eval_results = await run_evaluator_tests()

    correct = sum(1 for r in eval_results if r.get("correct"))
    bad = sum(1 for r in eval_results if r.get("bad_match"))
    total = len(eval_results)

    print(f"\n  Correct: {correct}/{total} ({round(correct / max(1, total) * 100)}%)")
    print(f"  Critical fails (bad verdict): {bad}/{total}")

    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    output_path = f"eval_runs/behavior_v2_{ts}.json"
    os.makedirs("eval_runs", exist_ok=True)
    with open(output_path, "w") as f:
        json.dump({"timestamp": ts, "evaluator": eval_results}, f, indent=2)
    print(f"\nResults saved to: {output_path}")


if __name__ == "__main__":
    asyncio.run(main())
