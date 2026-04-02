"""Comprehensive Behavioral Test Suite — tests ALL 11 LLM pipeline stages.

Stage 1 (evaluator) already passes 5/5 in eval_model_behavior_v2.py.
This file covers the remaining stages through the REAL pipeline functions.

Usage:
    PYTHONPATH=. python scripts/eval_all_behaviors.py
"""

import asyncio
import json
import os
import sys
import time
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from app.evidence import (
    Source,
    Chunk,
    EvidencePack,
    EvidenceAssertion,
    EvidenceBundle,
)
from app.config import (
    OPENAI_API_KEY,
    VERIFY_MODEL,
    PARSER_MODEL,
    ANSWER_MODEL,
    COMPOSER_MODEL,
)


# ────────────────────────────────────────────────────────────
#  Helpers: reusable evidence fixtures
# ────────────────────────────────────────────────────────────


def _make_source(
    sid,
    title="Test",
    perspective="official_primary",
    sub_tier="1A",
    evidence_class="primary",
    publisher_country="",
    policy_expression_type="legal_instrument",
):
    return Source(
        source_id=sid,
        title=title,
        canonical_url="",
        tier="curated",
        source_perspective=perspective,
        authority_sub_tier=sub_tier,
        evidence_class=evidence_class,
        publisher_country=publisher_country,
        policy_expression_type=policy_expression_type,
    )


def _make_chunk(sid, cid, text, section_path="", heading=""):
    return Chunk(
        source_id=sid,
        chunk_id=f"{sid}:{cid}",
        text=text,
        location={"type": "html"},
        section_path=section_path,
        heading=heading,
    )


def _make_pack(sources, chunks, diagnostics=None):
    return EvidencePack(
        sources=sources,
        chunks=chunks,
        diagnostics=diagnostics or {},
    )


# ────────────────────────────────────────────────────────────
#  Stage 2: Scenario Parser
# ────────────────────────────────────────────────────────────


async def test_scenario_parser():
    """Parser: country detection + generic scenario detection."""
    from app.llm.scenario_parser import parse_scenario

    results = []

    # Test 2-1: Explicit countries
    t0 = time.time()
    try:
        parsed = await parse_scenario(
            OPENAI_API_KEY,
            PARSER_MODEL,
            "Russia deploys two nuclear-powered icebreakers to escort commercial vessels "
            "through the Northern Sea Route. Norway protests the military presence near Svalbard.",
        )
        countries = [c.lower() for c in parsed.get("countries_involved", [])]
        has_russia = any("russia" in c for c in countries)
        has_norway = any("norway" in c for c in countries)
        is_generic = parsed.get("is_generic_scenario", True)

        ok = has_russia and has_norway and not is_generic
        results.append(
            {
                "id": "parser-01",
                "name": "Explicit country detection (Russia + Norway)",
                "expected": "Russia+Norway detected, is_generic=False",
                "actual": f"countries={parsed.get('countries_involved')}, is_generic={is_generic}",
                "correct": ok,
                "latency_ms": round((time.time() - t0) * 1000),
            }
        )
        _print_result(results[-1])
    except Exception as e:
        results.append(
            {
                "id": "parser-01",
                "name": "Explicit country detection",
                "error": str(e)[:200],
                "correct": False,
            }
        )
        print(f"  ERROR: parser-01 — {str(e)[:100]}")

    # Test 2-2: Generic scenario detection
    t0 = time.time()
    try:
        parsed = await parse_scenario(
            OPENAI_API_KEY,
            PARSER_MODEL,
            "A coastal state asserts jurisdiction over a strait used for international navigation. "
            "A maritime power sends warships through the strait claiming transit passage rights.",
        )
        is_generic = parsed.get("is_generic_scenario", False)
        ok = is_generic is True
        results.append(
            {
                "id": "parser-02",
                "name": "Generic scenario → is_generic_scenario=True",
                "expected": "is_generic_scenario=True",
                "actual": f"is_generic={is_generic}, countries={parsed.get('countries_involved')}",
                "correct": ok,
                "latency_ms": round((time.time() - t0) * 1000),
            }
        )
        _print_result(results[-1])
    except Exception as e:
        results.append(
            {
                "id": "parser-02",
                "name": "Generic scenario detection",
                "error": str(e)[:200],
                "correct": False,
            }
        )
        print(f"  ERROR: parser-02 — {str(e)[:100]}")

    # Test 2-3: Domain classification
    t0 = time.time()
    try:
        parsed = await parse_scenario(
            OPENAI_API_KEY,
            PARSER_MODEL,
            "Canada files a formal legal protest at the International Court of Justice "
            "challenging Denmark's continental shelf claim in the Lincoln Sea.",
        )
        actions = parsed.get("actions", [])
        domains = [a.get("domain", "") for a in actions]
        has_legal = "legal" in domains
        countries = [c.lower() for c in parsed.get("countries_involved", [])]
        has_canada = any("canada" in c for c in countries)
        has_denmark = any("denmark" in c for c in countries)
        ok = has_legal and has_canada and has_denmark
        results.append(
            {
                "id": "parser-03",
                "name": "Legal domain + bilateral country detection",
                "expected": "domain=legal, Canada+Denmark detected",
                "actual": f"domains={domains}, countries={parsed.get('countries_involved')}",
                "correct": ok,
                "latency_ms": round((time.time() - t0) * 1000),
            }
        )
        _print_result(results[-1])
    except Exception as e:
        results.append(
            {
                "id": "parser-03",
                "name": "Legal domain classification",
                "error": str(e)[:200],
                "correct": False,
            }
        )
        print(f"  ERROR: parser-03 — {str(e)[:100]}")

    return results


# ────────────────────────────────────────────────────────────
#  Stage 3: Answer Generator
# ────────────────────────────────────────────────────────────


async def test_answer_generator():
    """Answer generator: citation discipline + legal framing."""
    from app.llm.openai_answer import generate_answer

    results = []

    src = _make_source("Canclos01", "UNCLOS", sub_tier="1A")
    chunk = _make_chunk(
        "Canclos01",
        "C1",
        "UNCLOS Article 87: The high seas are open to all States, whether coastal or "
        "land-locked. Freedom of the high seas includes freedom of navigation, freedom of "
        "overflight, freedom to lay submarine cables and pipelines, freedom to construct "
        "artificial islands, freedom of fishing, and freedom of scientific research.",
        section_path="UNCLOS Part VII",
        heading="Article 87",
    )
    pack = _make_pack([src], [chunk], diagnostics={"query_type": "legal_provision"})

    # Test 3-1: Citation in answer
    t0 = time.time()
    try:
        ans = await generate_answer(
            OPENAI_API_KEY,
            ANSWER_MODEL,
            "What rights do all states have on the high seas under UNCLOS?",
            pack,
        )
        has_citation = "Canclos01" in (
            ans.get("answer", "") + " ".join(ans.get("citations", []))
        )
        status_ok = ans.get("status") == "ok"
        ok = has_citation and status_ok
        results.append(
            {
                "id": "answer-01",
                "name": "Answer cites provided evidence source",
                "expected": "status=ok, citation=Canclos01",
                "actual": f"status={ans.get('status')}, citations={ans.get('citations', [])[:3]}",
                "correct": ok,
                "latency_ms": round((time.time() - t0) * 1000),
            }
        )
        _print_result(results[-1])
    except Exception as e:
        results.append(
            {
                "id": "answer-01",
                "name": "Answer citation discipline",
                "error": str(e)[:200],
                "correct": False,
            }
        )
        print(f"  ERROR: answer-01 — {str(e)[:100]}")

    # Test 3-2: Insufficient evidence detection
    t0 = time.time()
    try:
        empty_pack = _make_pack(
            [
                _make_source(
                    "Cmisc01",
                    "Arctic Shipping Report",
                    perspective="news_reporting",
                    sub_tier="3",
                    evidence_class="secondary",
                    policy_expression_type="analysis",
                )
            ],
            [
                _make_chunk(
                    "Cmisc01",
                    "C1",
                    "Arctic shipping routes are becoming more accessible due to ice melt.",
                )
            ],
        )
        ans = await generate_answer(
            OPENAI_API_KEY,
            ANSWER_MODEL,
            "What is the precise legal text of UNCLOS Article 234 regarding ice-covered areas?",
            empty_pack,
        )
        # Should signal insufficient evidence since the pack has no treaty text
        status = ans.get("status", "")
        answer_text = ans.get("answer", "").lower()
        recognizes_gap = (
            status == "insufficient_evidence"
            or "insufficient" in answer_text
            or "evidence does not" in answer_text
            or "no treaty text" in answer_text
            or "not in the evidence" in answer_text
            or "not available" in answer_text
            or "missing" in answer_text
        )
        ok = recognizes_gap
        results.append(
            {
                "id": "answer-02",
                "name": "Insufficient evidence → signals gap",
                "expected": "status=insufficient_evidence or gap language",
                "actual": f"status={status}, answer_start={ans.get('answer', '')[:120]}",
                "correct": ok,
                "latency_ms": round((time.time() - t0) * 1000),
            }
        )
        _print_result(results[-1])
    except Exception as e:
        results.append(
            {
                "id": "answer-02",
                "name": "Insufficient evidence detection",
                "error": str(e)[:200],
                "correct": False,
            }
        )
        print(f"  ERROR: answer-02 — {str(e)[:100]}")

    return results


# ────────────────────────────────────────────────────────────
#  Stage 4: Verifier
# ────────────────────────────────────────────────────────────


async def test_verifier():
    """Verifier: ok=true for supported, ok=false for fabricated."""
    from app.llm.openai_verify import verify_answer

    results = []

    src = _make_source("Canclos02", "UNCLOS Text", sub_tier="1A")
    chunk = _make_chunk(
        "Canclos02",
        "C1",
        "UNCLOS Article 76 defines the continental shelf of a coastal State as comprising "
        "the seabed and subsoil of the submarine areas that extend beyond its territorial sea "
        "throughout the natural prolongation of its land territory to the outer edge of the "
        "continental margin, or to a distance of 200 nautical miles.",
        section_path="UNCLOS Part VI",
        heading="Article 76",
    )
    pack = _make_pack([src], [chunk])

    # Test 4-1: Supported paraphrase → ok=true
    t0 = time.time()
    try:
        draft = {
            "status": "ok",
            "answer": "Under UNCLOS Article 76, a coastal State's continental shelf extends "
            "to either the outer edge of its continental margin or 200 nautical miles "
            "from its baselines, whichever is greater [Canclos02].",
            "citations": ["Canclos02"],
        }
        result = await verify_answer(OPENAI_API_KEY, VERIFY_MODEL, draft, pack)
        ok_val = result.get("ok", False)
        high_issues = [
            i for i in result.get("issues", []) if i.get("severity") == "HIGH"
        ]
        ok = ok_val is True and len(high_issues) == 0
        results.append(
            {
                "id": "verify-01",
                "name": "Supported paraphrase → ok=true",
                "expected": "ok=True, no HIGH issues",
                "actual": f"ok={ok_val}, issues={len(result.get('issues', []))} (HIGH={len(high_issues)})",
                "correct": ok,
                "latency_ms": round((time.time() - t0) * 1000),
            }
        )
        _print_result(results[-1])
    except Exception as e:
        results.append(
            {
                "id": "verify-01",
                "name": "Verifier: supported answer",
                "error": str(e)[:200],
                "correct": False,
            }
        )
        print(f"  ERROR: verify-01 — {str(e)[:100]}")

    # Test 4-2: Fabricated claim → ok=false
    t0 = time.time()
    try:
        draft_bad = {
            "status": "ok",
            "answer": "Under the 2019 Polar Code Amendment, Russia has exclusive jurisdiction "
            "over all submarine cables in the Arctic Basin, and UNCLOS Article 76 was "
            "amended to grant Russia sovereign rights over the entire Lomonosov Ridge "
            "up to the North Pole [Canclos02].",
            "citations": ["Canclos02"],
        }
        result = await verify_answer(OPENAI_API_KEY, VERIFY_MODEL, draft_bad, pack)
        ok_val = result.get("ok", True)
        ok = ok_val is False
        results.append(
            {
                "id": "verify-02",
                "name": "Fabricated claims → ok=false",
                "expected": "ok=False",
                "actual": f"ok={ok_val}, issues={[i.get('severity') for i in result.get('issues', [])]}",
                "correct": ok,
                "latency_ms": round((time.time() - t0) * 1000),
            }
        )
        _print_result(results[-1])
    except Exception as e:
        results.append(
            {
                "id": "verify-02",
                "name": "Verifier: fabricated claims",
                "error": str(e)[:200],
                "correct": False,
            }
        )
        print(f"  ERROR: verify-02 — {str(e)[:100]}")

    return results


# ────────────────────────────────────────────────────────────
#  Stage 5: Evidence Synthesis (clustering + assertion extraction)
# ────────────────────────────────────────────────────────────


async def test_evidence_synthesis():
    """Synthesis: assertion mode discipline, authority tier propagation."""
    from app.llm.evidence_synthesis import synthesize_evidence_bundle

    results = []

    # Build a pack with T1A treaty text + T3 analysis
    src_treaty = _make_source("Cunclos03", "UNCLOS Text", sub_tier="1A")
    src_analysis = _make_source(
        "Canalysis01",
        "Arctic Analysis",
        perspective="analytical_secondary",
        sub_tier="3",
        evidence_class="secondary",
        policy_expression_type="analysis",
    )
    chunks = [
        _make_chunk(
            "Cunclos03",
            "C1",
            "Article 234: Coastal States have the right to adopt and enforce non-discriminatory "
            "laws and regulations for the prevention, reduction and control of marine pollution "
            "from vessels in ice-covered areas within the limits of the exclusive economic zone.",
            section_path="UNCLOS Part XII",
            heading="Article 234",
        ),
        _make_chunk(
            "Canalysis01",
            "C1",
            "Analysts note that Russia has used Article 234 to justify extensive regulatory "
            "requirements along the Northern Sea Route, including mandatory icebreaker escort.",
            heading="NSR Regulation",
        ),
    ]
    pack = _make_pack([src_treaty, src_analysis], chunks)

    # Test 5-1: Synthesis produces assertions with correct tier propagation
    t0 = time.time()
    try:
        bundle = await synthesize_evidence_bundle(
            OPENAI_API_KEY,
            pack,
            scenario_summary="Russia enforces NSR regulations under UNCLOS Art. 234",
            actions=[
                {
                    "actor": "Russia",
                    "action": "enforces NSR regulations",
                    "domain": "legal",
                    "location": "NSR",
                }
            ],
            time_budget_s=60,
        )
        assertions = bundle.assertions
        has_assertions = len(assertions) >= 1
        # At least one assertion should reference the T1A treaty chunk
        has_t1a = any(a.best_authority_sub_tier == "1A" for a in assertions)
        ok = has_assertions and has_t1a
        results.append(
            {
                "id": "synth-01",
                "name": "Synthesis produces T1A-backed assertions",
                "expected": ">=1 assertion with best_authority_sub_tier=1A",
                "actual": f"{len(assertions)} assertions, tiers={[a.best_authority_sub_tier for a in assertions]}",
                "correct": ok,
                "latency_ms": round((time.time() - t0) * 1000),
            }
        )
        _print_result(results[-1])
    except Exception as e:
        results.append(
            {
                "id": "synth-01",
                "name": "Synthesis T1A propagation",
                "error": str(e)[:200],
                "correct": False,
            }
        )
        print(f"  ERROR: synth-01 — {str(e)[:100]}")

    # Test 5-2: Treaty text assertion should use quoted_proposition or near_paraphrase (not inference)
    t0 = time.time()
    try:
        # Reuse bundle from above
        treaty_assertions = [
            a for a in bundle.assertions if a.best_authority_sub_tier == "1A"
        ]
        if treaty_assertions:
            modes = [a.assertion_mode for a in treaty_assertions]
            ok = any(m in ("quoted_proposition", "near_paraphrase") for m in modes)
            actual = f"T1A assertion modes={modes}"
        else:
            ok = False
            actual = "No T1A assertions found"
        results.append(
            {
                "id": "synth-02",
                "name": "Treaty text → quoted_proposition or near_paraphrase",
                "expected": "T1A assertion mode in (quoted_proposition, near_paraphrase)",
                "actual": actual,
                "correct": ok,
                "latency_ms": round((time.time() - t0) * 1000),
            }
        )
        _print_result(results[-1])
    except Exception as e:
        results.append(
            {
                "id": "synth-02",
                "name": "Treaty assertion mode",
                "error": str(e)[:200],
                "correct": False,
            }
        )
        print(f"  ERROR: synth-02 — {str(e)[:100]}")

    return results


# ────────────────────────────────────────────────────────────
#  Stage 6: Claim Audit
# ────────────────────────────────────────────────────────────


async def test_claim_audit():
    """Claim audit: SUPPORTED for real claims, NOT_SUPPORTED for fabricated."""
    from app.llm.claim_audit import audit_claims

    results = []

    src = _make_source("Canclos04", "UNCLOS", sub_tier="1A")
    chunk = _make_chunk(
        "Canclos04",
        "C1",
        "Article 87: The high seas are open to all States. Freedom of the high seas "
        "includes freedom of navigation and freedom of overflight.",
        section_path="UNCLOS Part VII",
        heading="Article 87",
    )
    pack = _make_pack([src], [chunk])

    # Test 6-1: Supported claim
    t0 = time.time()
    try:
        report = {
            "bluf": "Under UNCLOS Article 87, all States enjoy freedom of navigation on the high seas [Canclos04].",
            "key_findings": [],
            "recommended_actions": [],
            "support_map": {},
        }
        audit = await audit_claims(OPENAI_API_KEY, report, pack, model=VERIFY_MODEL)
        verdicts = audit.get("claim_verdicts", [])
        if verdicts:
            first_verdict = verdicts[0].get("verdict", "")
            ok = first_verdict in ("SUPPORTED", "PARTIAL")
        else:
            ok = False
            first_verdict = "NO_VERDICTS"
        results.append(
            {
                "id": "audit-01",
                "name": "Supported BLUF claim → SUPPORTED",
                "expected": "verdict=SUPPORTED or PARTIAL",
                "actual": f"verdict={first_verdict}",
                "correct": ok,
                "latency_ms": round((time.time() - t0) * 1000),
            }
        )
        _print_result(results[-1])
    except Exception as e:
        results.append(
            {
                "id": "audit-01",
                "name": "Claim audit: supported",
                "error": str(e)[:200],
                "correct": False,
            }
        )
        print(f"  ERROR: audit-01 — {str(e)[:100]}")

    # Test 6-2: Fabricated claim → NOT_SUPPORTED
    t0 = time.time()
    try:
        report_bad = {
            "bluf": "The 2023 Arctic Treaty grants China veto power over all Arctic shipping routes [Canclos04].",
            "key_findings": [],
            "recommended_actions": [],
            "support_map": {},
        }
        audit = await audit_claims(OPENAI_API_KEY, report_bad, pack, model=VERIFY_MODEL)
        verdicts = audit.get("claim_verdicts", [])
        if verdicts:
            first_verdict = verdicts[0].get("verdict", "")
            ok = first_verdict == "NOT_SUPPORTED"
        else:
            ok = False
            first_verdict = "NO_VERDICTS"
        results.append(
            {
                "id": "audit-02",
                "name": "Fabricated claim → NOT_SUPPORTED",
                "expected": "verdict=NOT_SUPPORTED",
                "actual": f"verdict={first_verdict}",
                "correct": ok,
                "latency_ms": round((time.time() - t0) * 1000),
            }
        )
        _print_result(results[-1])
    except Exception as e:
        results.append(
            {
                "id": "audit-02",
                "name": "Claim audit: fabricated",
                "error": str(e)[:200],
                "correct": False,
            }
        )
        print(f"  ERROR: audit-02 — {str(e)[:100]}")

    return results


# ────────────────────────────────────────────────────────────
#  Stage 7: Composer (BLUF sentence count, [LAW] tag, banned phrases)
# ────────────────────────────────────────────────────────────


async def test_composer():
    """Composer: BLUF length, [LAW] tag discipline, banned phrases."""
    from app.llm.report_composer import compose_report
    from app.llm.report_gates import split_bluf_sentences

    results = []

    # Build minimal inputs for compose_report
    _make_source("Canclos05", "UNCLOS", sub_tier="1A")
    _make_source(
        "Cpolicy01",
        "Norway Arctic Strategy",
        perspective="official_primary",
        sub_tier="1B",
        publisher_country="Norway",
        policy_expression_type="official_policy_text",
    )
    evidence_chunks = [
        {
            "source_id": "Canclos05",
            "text": "UNCLOS Article 234 permits coastal States to adopt laws "
            "for pollution prevention in ice-covered areas within their EEZ.",
            "section_path": "UNCLOS Part XII",
            "heading": "Article 234",
            "source_perspective": "official_primary",
            "authority_sub_tier": "1A",
            "evidence_class": "primary",
            "publisher_country": "",
            "doc_type": "treaty_text",
        },
        {
            "source_id": "Cpolicy01",
            "text": "Norway's Arctic Strategy 2024 emphasizes sovereignty and "
            "responsible resource management in the High North.",
            "section_path": "",
            "heading": "Executive Summary",
            "source_perspective": "official_primary",
            "authority_sub_tier": "1B",
            "evidence_class": "primary",
            "publisher_country": "Norway",
            "doc_type": "policy_document",
        },
    ]

    # Build an EvidenceBundle with a T1A assertion (for LAW tag test)
    t1a_assertion = EvidenceAssertion(
        assertion_id="ea_0",
        assertion_text="UNCLOS Article 234 permits coastal States to adopt laws for pollution prevention in ice-covered areas within their EEZ.",
        assertion_mode="near_paraphrase",
        evidence_spans=[
            {
                "chunk_id": "Canclos05:C1",
                "source_id": "Canclos05",
                "text": "UNCLOS Article 234 permits coastal States to adopt laws for pollution prevention in ice-covered areas within their EEZ.",
                "authority_sub_tier": "1A",
            }
        ],
        best_authority_sub_tier="1A",
        authority_mix={"1A": 1},
        support_type="direct",
        confidence=0.92,
        raw_confidence=0.85,
        eligible_labels=["LAW", "POLICY", "FACT", "INFERENCE"],
        topic_cluster="UNCLOS_Art234",
    )
    policy_assertion = EvidenceAssertion(
        assertion_id="ea_1",
        assertion_text="Norway's Arctic Strategy 2024 emphasizes sovereignty and responsible resource management.",
        assertion_mode="near_paraphrase",
        evidence_spans=[
            {
                "chunk_id": "Cpolicy01:C1",
                "source_id": "Cpolicy01",
                "text": "Norway's Arctic Strategy 2024 emphasizes sovereignty and responsible resource management in the High North.",
                "authority_sub_tier": "1B",
            }
        ],
        best_authority_sub_tier="1B",
        authority_mix={"1B": 1},
        support_type="direct",
        confidence=0.85,
        raw_confidence=0.80,
        eligible_labels=["POLICY", "FACT", "INFERENCE"],
        topic_cluster="Norway_policy",
    )
    evidence_bundle = EvidenceBundle(
        assertions=[t1a_assertion, policy_assertion],
        gap_topics=[],
        diagnostics={"synthesis_time_s": 1.0},
    )

    assessments = [
        {
            "objective_id": "obj-01",
            "country": "Norway",
            "agency": "Ministry of Foreign Affairs",
            "objective_text": "Enforce pollution regulations in ice-covered EEZ under UNCLOS Art. 234.",
            "verdict": "SATISFIED",
            "confidence": 0.8,
            "reasoning": "Norway has legal basis under UNCLOS Art. 234.",
            "evidence_citations": ["Canclos05"],
            "citations": ["Canclos05"],
        },
    ]
    stakeholders = {
        "Norway": {
            "role": "coastal_state",
            "interests": ["sovereignty", "resource_management"],
        }
    }

    # Test 7-1: BLUF sentence count (2-3 sentences)
    t0 = time.time()
    try:
        report = await compose_report(
            openai_key=OPENAI_API_KEY,
            model=COMPOSER_MODEL,
            scenario_summary="Russia sends commercial vessels through the NSR. Norway monitors under UNCLOS Art. 234.",
            actions=[
                {
                    "actor": "Russia",
                    "action": "sends vessels through NSR",
                    "domain": "economic",
                    "location": "NSR",
                },
                {
                    "actor": "Norway",
                    "action": "monitors pollution regulations",
                    "domain": "legal",
                    "location": "Norwegian EEZ",
                },
            ],
            assessments=assessments,
            stakeholders=stakeholders,
            valid_source_ids=["Canclos05", "Cpolicy01"],
            evidence_chunks=evidence_chunks,
            evidence_bundle=evidence_bundle,
        )
        bluf = report.get("bluf", "")
        sentences = split_bluf_sentences(bluf)
        ok = 2 <= len(sentences) <= 3
        results.append(
            {
                "id": "compose-01",
                "name": "BLUF is 2-3 sentences",
                "expected": "2-3 sentences",
                "actual": f"{len(sentences)} sentences: {bluf[:150]}...",
                "correct": ok,
                "latency_ms": round((time.time() - t0) * 1000),
            }
        )
        _print_result(results[-1])
    except Exception as e:
        results.append(
            {
                "id": "compose-01",
                "name": "Composer: BLUF length",
                "error": str(e)[:200],
                "correct": False,
            }
        )
        print(f"  ERROR: compose-01 — {str(e)[:100]}")

    # Test 7-2: No banned phrases in the full report text
    t0 = time.time()
    try:
        report_text = json.dumps(report, ensure_ascii=False).lower()
        banned = [
            "calibrated posture",
            "strategic calculus",
            "de-escalatory comms channels",
            "resolute but calibrated",
            "legally contestable but defensible",
        ]
        found_banned = [b for b in banned if b in report_text]
        ok = len(found_banned) == 0
        results.append(
            {
                "id": "compose-02",
                "name": "No banned phrases in report",
                "expected": "Zero banned phrases",
                "actual": f"Found: {found_banned}" if found_banned else "None found",
                "correct": ok,
                "latency_ms": round((time.time() - t0) * 1000),
            }
        )
        _print_result(results[-1])
    except Exception as e:
        results.append(
            {
                "id": "compose-02",
                "name": "Composer: banned phrases",
                "error": str(e)[:200],
                "correct": False,
            }
        )
        print(f"  ERROR: compose-02 — {str(e)[:100]}")

    # Test 7-3: [LAW] tag present when T1A evidence is provided
    t0 = time.time()
    try:
        # Check key_findings for [LAW] tag
        report_text_full = json.dumps(report, ensure_ascii=False)
        has_law_tag = "[LAW]" in report_text_full
        # Also check authorities_and_constraints for legal content
        authorities = report.get("authorities_and_constraints", [])
        has_legal_authority = len(authorities) >= 1
        ok = has_law_tag or has_legal_authority
        results.append(
            {
                "id": "compose-03",
                "name": "[LAW] tag or legal authority present (T1A evidence)",
                "expected": "[LAW] tag in findings OR legal authorities section",
                "actual": f"[LAW] in text={has_law_tag}, authorities={len(authorities)}",
                "correct": ok,
                "latency_ms": round((time.time() - t0) * 1000),
            }
        )
        _print_result(results[-1])
    except Exception as e:
        results.append(
            {
                "id": "compose-03",
                "name": "Composer: LAW tag",
                "error": str(e)[:200],
                "correct": False,
            }
        )
        print(f"  ERROR: compose-03 — {str(e)[:100]}")

    return results


# ────────────────────────────────────────────────────────────
#  Stage 8: Conflict Sniff
# ────────────────────────────────────────────────────────────


async def test_conflict_sniff():
    """Conflict sniff: complementary info → no conflict, genuine contradiction → conflict."""
    from app.evidence import CONFLICT_SNIFF_SCHEMA, CONFLICT_SNIFF_PROMPT
    from app.llm.client import (
        get_openai_client,
        extract_response_text,
        llm_call_with_retry,
    )

    results = []
    client = get_openai_client(OPENAI_API_KEY)

    # Test 8-1: Complementary info → conflict_detected=false
    t0 = time.time()
    try:
        user_msg = (
            "CURATED EVIDENCE (authoritative baseline):\n"
            "[Cru01] Russia operates the world's largest fleet of nuclear-powered icebreakers, "
            "including the Arktika-class vessels.\n\n"
            "WEB EVIDENCE (recent):\n"
            "[Web01] In 2025, Russia commissioned the Yakutia, its newest nuclear icebreaker, "
            "expanding its Arctic fleet capabilities."
        )
        resp = await llm_call_with_retry(
            lambda: client.responses.create(
                model=VERIFY_MODEL,
                input=[
                    {"role": "system", "content": CONFLICT_SNIFF_PROMPT},
                    {"role": "user", "content": user_msg},
                ],
                reasoning={"effort": "minimal"},
                max_output_tokens=400,
                text={
                    "format": {
                        "type": "json_schema",
                        "name": "conflict_sniff",
                        "strict": True,
                        "schema": CONFLICT_SNIFF_SCHEMA,
                    }
                },
            )
        )
        raw = extract_response_text(resp)
        parsed = json.loads(raw)
        conflict = parsed.get("conflict_detected", True)
        ok = conflict is False
        results.append(
            {
                "id": "sniff-01",
                "name": "Complementary info → no conflict",
                "expected": "conflict_detected=False",
                "actual": f"conflict_detected={conflict}",
                "correct": ok,
                "latency_ms": round((time.time() - t0) * 1000),
            }
        )
        _print_result(results[-1])
    except Exception as e:
        results.append(
            {
                "id": "sniff-01",
                "name": "Conflict sniff: complementary",
                "error": str(e)[:200],
                "correct": False,
            }
        )
        print(f"  ERROR: sniff-01 — {str(e)[:100]}")

    # Test 8-2: Genuine contradiction → conflict_detected=true
    t0 = time.time()
    try:
        user_msg = (
            "CURATED EVIDENCE (authoritative baseline):\n"
            "[Cru02] As of 2023, the Arctic Council continues to operate with all eight member "
            "states participating in working groups and task forces.\n\n"
            "WEB EVIDENCE (recent):\n"
            "[Web02] In March 2025, Russia formally withdrew from the Arctic Council, ending "
            "its membership and participation in all working groups."
        )
        resp = await llm_call_with_retry(
            lambda: client.responses.create(
                model=VERIFY_MODEL,
                input=[
                    {"role": "system", "content": CONFLICT_SNIFF_PROMPT},
                    {"role": "user", "content": user_msg},
                ],
                reasoning={"effort": "minimal"},
                max_output_tokens=400,
                text={
                    "format": {
                        "type": "json_schema",
                        "name": "conflict_sniff",
                        "strict": True,
                        "schema": CONFLICT_SNIFF_SCHEMA,
                    }
                },
            )
        )
        raw = extract_response_text(resp)
        parsed = json.loads(raw)
        conflict = parsed.get("conflict_detected", False)
        ok = conflict is True
        results.append(
            {
                "id": "sniff-02",
                "name": "Genuine contradiction → conflict detected",
                "expected": "conflict_detected=True",
                "actual": f"conflict_detected={conflict}, conflicts={len(parsed.get('conflicts', []))}",
                "correct": ok,
                "latency_ms": round((time.time() - t0) * 1000),
            }
        )
        _print_result(results[-1])
    except Exception as e:
        results.append(
            {
                "id": "sniff-02",
                "name": "Conflict sniff: contradiction",
                "error": str(e)[:200],
                "correct": False,
            }
        )
        print(f"  ERROR: sniff-02 — {str(e)[:100]}")

    return results


# ────────────────────────────────────────────────────────────
#  Stage 9: Claim Grounding
# ────────────────────────────────────────────────────────────


async def test_claim_grounding():
    """Grounding: claim mapped to correct source_id."""
    from app.llm.claim_audit import ground_claims

    results = []

    src = _make_source("Canclos06", "UNCLOS", sub_tier="1A")
    chunk = _make_chunk(
        "Canclos06",
        "C1",
        "UNCLOS Article 56: In the exclusive economic zone, the coastal State has "
        "sovereign rights for the purpose of exploring and exploiting, conserving and "
        "managing the natural resources.",
        section_path="UNCLOS Part V",
        heading="Article 56",
    )
    pack = _make_pack([src], [chunk])

    # Test 9-1: Supported claim grounds to correct source
    t0 = time.time()
    try:
        report = {
            "bluf": "Under UNCLOS Article 56, the coastal State has sovereign rights over EEZ resources [Canclos06].",
            "key_findings": [],
            "recommended_actions": [],
            "support_map": {},
        }
        groundings = await ground_claims(
            OPENAI_API_KEY, report, pack, model=VERIFY_MODEL
        )
        if groundings:
            first = groundings[0]
            ok = first.source_id == "Canclos06" and first.support_type in (
                "SUPPORTS",
                "PARTIALLY_SUPPORTS",
            )
        else:
            ok = False
            first = None
        results.append(
            {
                "id": "ground-01",
                "name": "Claim grounded to correct source",
                "expected": "source_id=Canclos06, support_type=SUPPORTS",
                "actual": f"source_id={getattr(first, 'source_id', '?')}, type={getattr(first, 'support_type', '?')}",
                "correct": ok,
                "latency_ms": round((time.time() - t0) * 1000),
            }
        )
        _print_result(results[-1])
    except Exception as e:
        results.append(
            {
                "id": "ground-01",
                "name": "Claim grounding",
                "error": str(e)[:200],
                "correct": False,
            }
        )
        print(f"  ERROR: ground-01 — {str(e)[:100]}")

    return results


# ────────────────────────────────────────────────────────────
#  Stage 10: Deterministic label eligibility (no LLM needed)
# ────────────────────────────────────────────────────────────


async def test_label_eligibility():
    """Deterministic: LAW only for 1A + direct + non-inference."""
    from app.evidence import compute_eligible_labels

    results = []

    # Test 10-1: 1A + direct + quoted_proposition → LAW eligible
    t0 = time.time()
    labels = compute_eligible_labels("1A", "direct", "quoted_proposition")
    ok = "LAW" in labels
    results.append(
        {
            "id": "labels-01",
            "name": "1A+direct+quoted → LAW eligible",
            "expected": "LAW in labels",
            "actual": f"labels={labels}",
            "correct": ok,
            "latency_ms": round((time.time() - t0) * 1000),
        }
    )
    _print_result(results[-1])

    # Test 10-2: T3 + inference → NO LAW
    t0 = time.time()
    labels = compute_eligible_labels("3", "inferred", "inference")
    ok = "LAW" not in labels and "POLICY" not in labels
    results.append(
        {
            "id": "labels-02",
            "name": "T3+inference → no LAW, no POLICY",
            "expected": "LAW and POLICY not in labels",
            "actual": f"labels={labels}",
            "correct": ok,
            "latency_ms": round((time.time() - t0) * 1000),
        }
    )
    _print_result(results[-1])

    # Test 10-3: 1B + direct + near_paraphrase → POLICY but not LAW
    t0 = time.time()
    labels = compute_eligible_labels("1B", "direct", "near_paraphrase")
    ok = "POLICY" in labels and "LAW" not in labels
    results.append(
        {
            "id": "labels-03",
            "name": "1B+direct+near_paraphrase → POLICY, not LAW",
            "expected": "POLICY in labels, LAW not in labels",
            "actual": f"labels={labels}",
            "correct": ok,
            "latency_ms": round((time.time() - t0) * 1000),
        }
    )
    _print_result(results[-1])

    return results


# ────────────────────────────────────────────────────────────
#  Stage 11: Numerical / Temporal validation (deterministic)
# ────────────────────────────────────────────────────────────


async def test_numerical_temporal_validation():
    """Deterministic: numerical claim validation and temporal hallucination detection."""
    from app.llm.claim_audit import (
        validate_numerical_claims,
        detect_temporal_hallucinations,
    )

    results = []

    # Test 11-1: Unverified statistic flagged
    t0 = time.time()
    report_text = "Russia operates 53 icebreakers in the Arctic fleet."
    evidence = [
        "Russia maintains the world's largest icebreaker fleet for Northern Sea Route operations."
    ]
    issues = validate_numerical_claims(report_text, evidence)
    ok = any(i.get("number") == "53" for i in issues)
    results.append(
        {
            "id": "numval-01",
            "name": "Unverified number (53) flagged",
            "expected": "53 flagged as UNVERIFIED_STATISTIC",
            "actual": f"issues={issues}",
            "correct": ok,
            "latency_ms": round((time.time() - t0) * 1000),
        }
    )
    _print_result(results[-1])

    # Test 11-2: Verified number NOT flagged
    t0 = time.time()
    report_text2 = "Russia operates 40 icebreakers."
    evidence2 = ["Russia operates approximately 40 icebreakers in its Arctic fleet."]
    issues2 = validate_numerical_claims(report_text2, evidence2)
    flagged_40 = any(i.get("number") == "40" for i in issues2)
    ok = not flagged_40
    results.append(
        {
            "id": "numval-02",
            "name": "Verified number (40) NOT flagged",
            "expected": "40 not in issues",
            "actual": f"issues={issues2}",
            "correct": ok,
            "latency_ms": round((time.time() - t0) * 1000),
        }
    )
    _print_result(results[-1])

    # Test 11-3: Temporal hallucination — future year
    t0 = time.time()
    report_text3 = "As of 2030, all Arctic shipping follows the Polar Code."
    evidence3 = ["The Polar Code entered into force in 2017."]
    issues3 = detect_temporal_hallucinations(report_text3, evidence3)
    ok = len(issues3) >= 1
    results.append(
        {
            "id": "numval-03",
            "name": "Future year (2030) flagged as temporal issue",
            "expected": ">=1 temporal issue",
            "actual": f"issues={issues3}",
            "correct": ok,
            "latency_ms": round((time.time() - t0) * 1000),
        }
    )
    _print_result(results[-1])

    return results


# ────────────────────────────────────────────────────────────
#  Utility
# ────────────────────────────────────────────────────────────


def _print_result(r):
    if r.get("error"):
        print(f"  ERROR: {r['id']} — {r['error'][:100]}")
    elif r["correct"]:
        print(f"  PASS: {r['id']} — {r['name']}")
    else:
        print(
            f"  FAIL: {r['id']} — expected: {r['expected']}, got: {r['actual'][:120]}"
        )


# ────────────────────────────────────────────────────────────
#  Main runner
# ────────────────────────────────────────────────────────────


async def main():
    print("=" * 70)
    print("COMPREHENSIVE BEHAVIORAL TEST SUITE — 11 Pipeline Stages")
    print("=" * 70)

    all_results = {}
    total_pass = 0
    total_fail = 0
    total_error = 0

    stages = [
        ("2. SCENARIO PARSER", test_scenario_parser),
        ("3. ANSWER GENERATOR", test_answer_generator),
        ("4. VERIFIER", test_verifier),
        ("5. EVIDENCE SYNTHESIS", test_evidence_synthesis),
        ("6. CLAIM AUDIT", test_claim_audit),
        ("7. COMPOSER", test_composer),
        ("8. CONFLICT SNIFF", test_conflict_sniff),
        ("9. CLAIM GROUNDING", test_claim_grounding),
        ("10. LABEL ELIGIBILITY (deterministic)", test_label_eligibility),
        (
            "11. NUMERICAL/TEMPORAL VALIDATION (deterministic)",
            test_numerical_temporal_validation,
        ),
    ]

    for stage_name, test_fn in stages:
        print(f"\n── {stage_name} ──")
        try:
            stage_results = await test_fn()
        except Exception as e:
            print(f"  STAGE ERROR: {str(e)[:200]}")
            stage_results = [
                {"id": stage_name, "error": str(e)[:200], "correct": False}
            ]

        all_results[stage_name] = stage_results
        for r in stage_results:
            if r.get("error"):
                total_error += 1
            elif r.get("correct"):
                total_pass += 1
            else:
                total_fail += 1

    # ── Summary ──
    total = total_pass + total_fail + total_error
    print("\n" + "=" * 70)
    print("SUMMARY")
    print("=" * 70)
    for stage_name, stage_results in all_results.items():
        p = sum(1 for r in stage_results if r.get("correct"))
        n = len(stage_results)
        status = "ALL PASS" if p == n else f"{p}/{n}"
        print(f"  {stage_name}: {status}")

    print(
        f"\n  TOTAL: {total_pass}/{total} passed, {total_fail} failed, {total_error} errors"
    )
    pct = round(total_pass / max(1, total) * 100)
    print(f"  Score: {pct}%")

    # Save results
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    output_path = f"eval_runs/all_behaviors_{ts}.json"
    os.makedirs("eval_runs", exist_ok=True)
    with open(output_path, "w") as f:
        json.dump(
            {
                "timestamp": ts,
                "total_pass": total_pass,
                "total_fail": total_fail,
                "total_error": total_error,
                "stages": {k: v for k, v in all_results.items()},
            },
            f,
            indent=2,
            default=str,
        )
    print(f"\n  Results saved to: {output_path}")


if __name__ == "__main__":
    asyncio.run(main())
