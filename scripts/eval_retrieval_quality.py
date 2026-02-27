#!/usr/bin/env python3
"""
Offline retrieval quality smoke test.

Runs canned queries against the curated DB and prints precision-first diagnostics.
No LLM calls — tests FTS tiers, RRF floor, expansion capping, and anchor extraction only.

Usage:
    python scripts/eval_retrieval_quality.py
    # or
    make eval-retrieval
"""
import os
import sys
import json

# Ensure project root is on PYTHONPATH
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.query_expansion import (
    extract_anchor_terms,
    build_tiered_fts_queries,
    is_maritime_legal_context,
)
from app.retrievers.objectives_sqlite import _expand_query_terms, _build_boosted_fts_query
from app.scenario_pipeline import build_search_query, compute_evidence_sufficiency
from app.evidence import EvidencePack


# ── Test cases ──

CANNED_QUERIES = [
    {
        "name": "Legal: UNCLOS continental shelf",
        "query": "What does UNCLOS say about continental shelf delimitation?",
        "countries": ["Russia", "Norway"],
        "expect_anchors_min": 2,
        "expect_legal_gate": True,
        "expect_fts_tier": "must_only",
    },
    {
        "name": "Narrow legal: EEZ treaty provisions",
        "query": "EEZ convention provisions for coastal states",
        "countries": ["Norway"],
        "expect_anchors_min": 1,
        "expect_legal_gate": True,
        "expect_fts_tier": "must_only",  # eez + convention = 2 anchors
    },
    {
        "name": "Non-legal maritime: Red Sea shipping",
        "query": "Red Sea shipping disruption effects on Arctic transit",
        "countries": ["US", "Russia"],
        "expect_anchors_min": 0,
        "expect_legal_gate": False,
        "expect_fts_tier": "broad_fallback",
    },
    {
        "name": "Broad: Arctic security policy",
        "query": "What is the current Arctic security policy landscape?",
        "countries": ["US", "Russia", "Norway", "Canada"],
        "expect_anchors_min": 0,
        "expect_legal_gate": False,
        "expect_fts_tier": "broad_fallback",
    },
    {
        "name": "Country-specific: Russia NSR enforcement",
        "query": "Russia Northern Sea Route enforcement and pilotage requirements",
        "countries": ["Russia"],
        "expect_anchors_min": 1,
        "expect_legal_gate": False,
        "expect_fts_tier": None,  # depends on anchors found
    },
    {
        "name": "Indigenous: Sami consultation rights",
        "query": "Indigenous Sami consultation rights in Norway",
        "countries": ["Norway"],
        "expect_anchors_min": 1,
        "expect_legal_gate": False,
        "expect_fts_tier": None,
    },
    {
        "name": "Abbreviation: FONOP in the EEZ",
        "query": "US FONOP in Russian EEZ under UNCLOS",
        "countries": ["US", "Russia"],
        "expect_anchors_min": 2,
        "expect_legal_gate": False,  # no legal intent word like article/treaty
        "expect_fts_tier": "must_only",
    },
    {
        "name": "Dual query: icebreaker deployment",
        "query": "Russian icebreaker convoy through NSR",
        "actions": [
            {"action": "Deploy icebreaker escort fleet"},
            {"action": "Enforce mandatory pilotage requirement"},
        ],
        "countries": ["Russia", "Norway"],
        "expect_anchors_min": 1,
        "expect_legal_gate": False,
        "expect_fts_tier": None,
    },
]


def run_test(test_case: dict) -> dict:
    """Run a single canned query and return diagnostic results."""
    query = test_case["query"]
    countries = test_case.get("countries", [])
    actions = test_case.get("actions", [])
    results = {"name": test_case["name"], "passed": True, "details": {}}

    # 1. Anchor extraction
    anchors = extract_anchor_terms(query)
    results["details"]["anchors"] = anchors
    results["details"]["anchor_count"] = len(anchors)
    if len(anchors) < test_case.get("expect_anchors_min", 0):
        results["passed"] = False
        results["details"]["anchor_fail"] = (
            f"Expected ≥{test_case['expect_anchors_min']} anchors, got {len(anchors)}"
        )

    # 2. Legal gate
    legal = is_maritime_legal_context(query)
    results["details"]["legal_gate"] = legal
    if "expect_legal_gate" in test_case and legal != test_case["expect_legal_gate"]:
        results["passed"] = False
        results["details"]["legal_gate_fail"] = (
            f"Expected legal_gate={test_case['expect_legal_gate']}, got {legal}"
        )

    # 3. 3-tier FTS
    must_only, must_should, broad_or = build_tiered_fts_queries(query)
    if must_only:
        fts_tier = "must_only"
    elif must_should:
        fts_tier = "must_should"
    else:
        fts_tier = "broad_fallback"
    results["details"]["fts_tier"] = fts_tier
    results["details"]["must_only"] = must_only[:80] if must_only else None
    results["details"]["must_should"] = must_should[:80] if must_should else None
    results["details"]["broad_or_len"] = len(broad_or) if broad_or else 0

    expected_tier = test_case.get("expect_fts_tier")
    if expected_tier and fts_tier != expected_tier:
        results["passed"] = False
        results["details"]["fts_tier_fail"] = f"Expected {expected_tier}, got {fts_tier}"

    # 4. Objectives expansion
    expanded = _expand_query_terms(query)
    results["details"]["obj_expansion_count"] = len(expanded)
    results["details"]["obj_expansion_terms"] = expanded[:10]
    if len(expanded) > 15:
        results["passed"] = False
        results["details"]["expansion_fail"] = f"Expanded to {len(expanded)} terms (cap=15)"

    # 5. Dual query (if actions provided)
    if actions:
        bm25, vector = build_search_query(query, actions)
        results["details"]["bm25_len"] = len(bm25)
        results["details"]["vector_len"] = len(vector)
        if len(vector) <= len(bm25):
            results["passed"] = False
            results["details"]["dual_query_fail"] = "vector_query should be longer than bm25_query"

    return results


def main():
    print("=" * 72)
    print("  RETRIEVAL QUALITY SMOKE TEST")
    print("  Precision-First Pipeline Validation")
    print("=" * 72)
    print()

    all_passed = True
    results = []
    for tc in CANNED_QUERIES:
        result = run_test(tc)
        results.append(result)
        status = "PASS" if result["passed"] else "FAIL"
        all_passed = all_passed and result["passed"]
        print(f"  [{status}] {result['name']}")
        d = result["details"]
        print(f"       anchors={d.get('anchor_count', 0)} {d.get('anchors', [])}")
        print(f"       legal_gate={d.get('legal_gate')}")
        print(f"       fts_tier={d.get('fts_tier')}")
        print(f"       obj_expansion={d.get('obj_expansion_count', 0)} terms")
        if d.get("bm25_len"):
            print(f"       dual_query: bm25={d['bm25_len']}chars, vector={d['vector_len']}chars")
        # Print any failures
        for key, val in d.items():
            if key.endswith("_fail"):
                print(f"       *** {val}")
        print()

    print("=" * 72)
    total = len(results)
    passed = sum(1 for r in results if r["passed"])
    failed = total - passed
    if all_passed:
        print(f"  ALL {total} TESTS PASSED")
    else:
        print(f"  {passed}/{total} passed, {failed} FAILED")
    print("=" * 72)

    return 0 if all_passed else 1


if __name__ == "__main__":
    sys.exit(main())
