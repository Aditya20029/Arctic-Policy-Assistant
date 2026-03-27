import pytest
from types import SimpleNamespace

from app.llm.claim_audit import validate_numerical_claims
from app.guardrails.legal_anchor_gate import check_legal_anchors
from app.llm.report_gates import verify_snippet_provenance, verify_law_authority_tier
from app.llm.report_composer import (
    _build_evidence_pattern_section,
    _postprocess_report,
)
from app.evidence import Chunk, EvidencePack, Source
from app.pipeline.law_pack import (
    LegalAnchorPlan,
    LawPack,
    augment_pack_with_law_retrieval,
    extract_law_pack,
    validate_law_citations,
)
from app.pipeline.fact_sheet import extract_fact_sheet, validate_summary_coverage
from app.pipeline.helpers import (
    infer_legal_instrument_hint,
    infer_legal_reference_hints,
    select_best_law_source_id,
)
from app.scenario_pipeline import (
    _apply_summary_repair,
    _augment_pack_with_primary_legal_sources,
    _ensure_law_findings_cite_law_pack,
    _preserve_one_law_finding,
)
from app.retrievers.reranker import _preserve_legal_anchor_chunks


def test_infer_legal_instrument_hint_detects_polar_code_from_nsr_bond():
    text = (
        "Russia imposes an environmental bond on foreign LNG carriers using the "
        "Northern Sea Route to cover ice response and pollution cleanup."
    )
    assert infer_legal_instrument_hint(text) == "Polar Code"


def test_infer_legal_instrument_hint_detects_unclos_from_cable_eez():
    text = (
        "A cable repair ship operates near Norway's Arctic EEZ and disputes over "
        "freedom of navigation and coastal-state regulation follow."
    )
    assert infer_legal_instrument_hint(text) == "UNCLOS"


def test_infer_legal_instrument_hint_detects_un_charter_from_armed_attack():
    text = (
        "Russia jams GPS during a naval exercise and Norway asks what responses "
        "are defensible below the threshold of armed attack."
    )
    assert infer_legal_instrument_hint(text) == "UN Charter"


def test_infer_legal_reference_hints_detects_article_234_from_nsr_bond():
    text = (
        "Russia imposes an environmental bond on foreign LNG carriers using the "
        "Northern Sea Route to cover ice-response and pollution-control costs."
    )
    assert "Article 234" in infer_legal_reference_hints(text)


def test_infer_legal_reference_hints_detects_baseline_and_strait_articles():
    text = (
        "Canada publishes new straight baselines and says the route is internal "
        "waters, while the United States argues the passage remains an "
        "international strait."
    )
    refs = infer_legal_reference_hints(text)
    assert "Article 7" in refs
    assert "Article 8" in refs
    assert "Article 37" in refs
    assert "Article 38" in refs


def test_infer_legal_reference_hints_detects_passage_fee_articles():
    text = (
        "A merchant vessel refuses to pay a pilotage fee for escort services and "
        "argues that the charge unlawfully burdens navigation."
    )
    refs = infer_legal_reference_hints(text)
    assert "Article 26" in refs


def test_select_best_law_source_id_prefers_matching_instrument():
    pack_sources = [
        SimpleNamespace(
            source_id="Cpolicy",
            title="Policy analysis of Russian NSR controls",
            instrument="",
            doc_type="official_policy_strategy",
            authority_tier=1,
            authority_sub_tier="1B",
        ),
        SimpleNamespace(
            source_id="Ctreaty",
            title="United Nations Convention on the Law of the Sea",
            instrument="UNCLOS",
            doc_type="treaty_text",
            authority_tier=1,
            authority_sub_tier="1A",
        ),
    ]
    source_meta_by_id = {
        "Cpolicy": {
            "source_id": "Cpolicy",
            "title": "Policy analysis of Russian NSR controls",
            "instrument": "",
            "doc_type": "official_policy_strategy",
            "authority_tier": 1,
        },
        "Ctreaty": {
            "source_id": "Ctreaty",
            "title": "United Nations Convention on the Law of the Sea",
            "instrument": "UNCLOS",
            "doc_type": "treaty_text",
            "authority_tier": 1,
        },
    }
    finding = "[LAW] UNCLOS Art. 87 protects freedom of navigation."
    chosen = select_best_law_source_id(
        finding,
        {"Cpolicy"},
        source_meta_by_id,
        pack_sources,
    )
    assert chosen == "Ctreaty"


def test_build_evidence_pattern_section_surfaces_web_and_mirror_families():
    pack = EvidencePack(
        sources=[
            Source(
                source_id="C1",
                title="The Norwegian Government's Arctic Policy - regjeringen.no",
                canonical_url="https://www.regjeringen.no/en/documents/arctic_policy/id2830120",
                tier="curated",
                source_perspective="official_primary",
                publisher_country="Norway",
            ),
            Source(
                source_id="W1",
                title="The Norwegian Government's Arctic Policy - regjeringen.no",
                canonical_url="https://www.regjeringen.no/en/documents/arctic_policy/id2830120/?cedit=true",
                tier="web",
                source_perspective="official_primary",
                publisher_country="Norway",
            ),
            Source(
                source_id="W2",
                title="China's View on Arctic Cooperation",
                canonical_url="https://www.fmprc.gov.cn/example",
                tier="web",
                source_perspective="official_primary",
                publisher_country="China",
            ),
            Source(
                source_id="L1",
                title="The Snow Crab Dispute in Svalbard | ASIL",
                canonical_url="file://local/asil.html",
                tier="curated",
                source_perspective="analytical_secondary",
                publisher_country="International",
            ),
        ],
        chunks=[],
        diagnostics={},
    )

    section = _build_evidence_pattern_section(evidence_pack=pack)

    assert "Unique sources in evidence pool: 4" in section
    assert "Web retrieval contributed 2 source(s)" in section
    assert "Norway: 2" in section
    assert "China: 1" in section
    assert "The Norwegian Government's Arctic Policy - regjeringen.no x2" in section


def test_build_evidence_pattern_section_falls_back_to_chunk_metadata():
    section = _build_evidence_pattern_section(
        evidence_chunks=[
            {
                "source_id": "src-1",
                "title": "Official Arctic Policy",
                "canonical_url": "https://example.com/policy",
                "tier": "web",
                "source_perspective": "official_primary",
                "publisher_country": "Norway",
            },
            {
                "source_id": "src-1",
                "title": "Official Arctic Policy",
                "canonical_url": "https://example.com/policy?dup=1",
                "tier": "web",
                "source_perspective": "official_primary",
                "publisher_country": "Norway",
            },
            {
                "source_id": "src-2",
                "title": "Independent analysis",
                "canonical_url": "https://example.org/analysis",
                "tier": "curated",
                "source_perspective": "analytical_secondary",
                "publisher_country": "International",
            },
        ]
    )

    assert "Unique sources in evidence pool: 2" in section
    assert "Web retrieval contributed 1 source(s)" in section
    assert "Perspective mix: official_primary: 1, analytical_secondary: 1" in section


def test_select_best_law_source_id_fallback_prefers_official_legal_doc():
    pack_sources = [
        SimpleNamespace(
            source_id="Canalysis",
            title="Policy analysis of NSR environmental bond",
            instrument="Polar Code",
            doc_type="report",
            authority_tier=2,
            authority_sub_tier="2",
        ),
        SimpleNamespace(
            source_id="Cofficial",
            title="International Code for Ships Operating in Polar Waters",
            instrument="Polar Code",
            doc_type="treaty_text",
            authority_tier=1,
            authority_sub_tier="1A",
        ),
    ]
    chosen = select_best_law_source_id(
        "[LAW] Polar Code pollution-control rules can support vessel safety measures.",
        None,
        {},
        pack_sources,
    )
    assert chosen == "Cofficial"


def test_extract_law_pack_filters_to_plan_relevant_sources():
    pack = EvidencePack(
        sources=[
            Source(
                source_id="Cunclos",
                title="United Nations Convention on the Law of the Sea",
                canonical_url="https://example.test/unclos",
                tier="curated",
            ),
            Source(
                source_id="Csval",
                title="Svalbard Treaty",
                canonical_url="https://example.test/svalbard",
                tier="curated",
            ),
        ],
        chunks=[
            Chunk(
                source_id="Cunclos",
                chunk_id="Cunclos_1",
                text="Article 87 preserves freedom of navigation on the high seas.",
                location={"type": "html"},
                heading="Article 87",
            ),
            Chunk(
                source_id="Csval",
                chunk_id="Csval_1",
                text="Article 2 establishes equal access to fisheries around Svalbard.",
                location={"type": "html"},
                heading="Article 2",
            ),
        ],
        diagnostics={},
    )
    plan = LegalAnchorPlan(
        instruments=["UNCLOS"],
        article_hints=["Article 87"],
        law_query_terms=["freedom of navigation"],
    )
    source_meta = {
        "Cunclos": {
            "source_id": "Cunclos",
            "title": "United Nations Convention on the Law of the Sea",
            "instrument": "UNCLOS",
            "doc_type": "treaty_text",
        },
        "Csval": {
            "source_id": "Csval",
            "title": "Svalbard Treaty",
            "instrument": "Svalbard Treaty",
            "doc_type": "treaty_text",
        },
    }

    law_pack = extract_law_pack(pack, plan, source_meta)

    assert law_pack.source_ids == {"Cunclos"}
    assert law_pack.chunk_ids == {"Cunclos_1"}


def test_validate_law_citations_rejects_sources_outside_relevant_law_pack():
    report = {
        "key_findings": [
            "[LAW] A fisheries restriction is lawful under UNCLOS Article 87. [Ca123sval]"
        ]
    }
    law_pack = LawPack(source_ids={"Cunclos"}, chunk_ids={"Cunclos_1"})

    validation = validate_law_citations(report, law_pack)

    assert validation["law_findings_total"] == 1
    assert validation["law_findings_in_pack"] == 0
    assert validation["law_findings_outside_pack"] == [
        {
            "index": 0,
            "reason": "citation_not_in_law_pack",
            "cited": ["Ca123sval"],
        }
    ]


def test_ensure_law_findings_cite_law_pack_appends_binding_source():
    report = {
        "key_findings": [
            "[LAW] Coastal-state consent may be required for marine scientific research in the EEZ. [Le45cc9d3fd]"
        ]
    }
    law_pack = LawPack(source_ids={"Lf59b6554e9"}, chunk_ids={"Lf59b6554e9:C1"})
    pack_sources = [
        SimpleNamespace(
            source_id="Le45cc9d3fd",
            title="Marine scientific research consent analysis",
            instrument="UNCLOS",
            doc_type="report",
            authority_tier=3,
            authority_sub_tier="3",
        ),
        SimpleNamespace(
            source_id="Lf59b6554e9",
            title="United Nations Convention on the Law of the Sea - Part XIII",
            instrument="UNCLOS",
            doc_type="treaty_text",
            authority_tier=1,
            authority_sub_tier="1A",
        ),
    ]
    source_meta_by_id = {
        "Le45cc9d3fd": {
            "source_id": "Le45cc9d3fd",
            "title": "Marine scientific research consent analysis",
            "instrument": "UNCLOS",
            "doc_type": "report",
            "authority_tier": 3,
            "authority_sub_tier": "3",
        },
        "Lf59b6554e9": {
            "source_id": "Lf59b6554e9",
            "title": "United Nations Convention on the Law of the Sea - Part XIII",
            "instrument": "UNCLOS",
            "doc_type": "treaty_text",
            "authority_tier": 1,
            "authority_sub_tier": "1A",
        },
    }

    added = _ensure_law_findings_cite_law_pack(
        report,
        law_pack,
        source_meta_by_id,
        pack_sources,
    )

    assert added == 1
    assert "[Lf59b6554e9]" in report["key_findings"][0]


def test_augment_pack_with_law_retrieval_merges_retrieved_sources(monkeypatch):
    rows = [
        {
            "chunk_id": "Cunclos_246",
            "source_id": "Cunclos",
            "text": "Article 246 requires coastal-state consent for marine scientific research in the EEZ.",
            "location": '{"type":"html"}',
            "section_path": "Part XIII",
            "heading": "Article 246",
            "title": "United Nations Convention on the Law of the Sea",
            "canonical_url": "https://example.test/unclos",
            "doc_type": "treaty_text",
            "instrument": "UNCLOS",
            "authority_tier": 1,
            "source_perspective": "official_primary",
            "country": None,
            "policy_expression_type": "legal_instrument",
        }
    ]
    monkeypatch.setattr(
        "app.pipeline.law_pack.retrieve_law_chunks",
        lambda db_path, plan, max_chunks=20: rows,
    )

    pack = EvidencePack(sources=[], chunks=[], diagnostics={})
    plan = LegalAnchorPlan(
        instruments=["UNCLOS"],
        article_hints=["Article 246"],
        law_query_terms=["marine scientific research"],
    )
    source_meta = {}

    result = augment_pack_with_law_retrieval(pack, plan, source_meta, "fake.db")

    assert result == {"added_sources": 1, "added_chunks": 1}
    assert {s.source_id for s in pack.sources} == {"Cunclos"}
    assert {c.chunk_id for c in pack.chunks} == {"Cunclos_246"}
    assert source_meta["Cunclos"]["instrument"] == "UNCLOS"


def test_summary_validator_uses_exact_unresolved_terms():
    text = (
        "A cable repair ship operates near Norway's Arctic EEZ, but its ownership "
        "chain runs through shell companies and the mission purpose is disputed. "
        "Norway must decide whether to keep allowing the work."
    )
    sheet = extract_fact_sheet(text, [])
    result = validate_summary_coverage(
        "Norway can regulate activity in its EEZ, but shell companies and the mission purpose remain unresolved.",
        sheet,
    )
    assert result["missing_unresolved"] is False
    assert "shell companies" in sheet.unresolved_terms


def test_summary_validator_requires_multiple_named_unresolved_terms():
    text = (
        "A cable repair ship operates near Norway's Arctic EEZ, but its ownership "
        "chain runs through shell companies and the mission purpose is disputed. "
        "Norway must decide whether to keep allowing the work."
    )
    sheet = extract_fact_sheet(text, [])
    result = validate_summary_coverage(
        "Norway is assessing the vessel's ownership and disputed purpose before deciding whether repairs can continue.",
        sheet,
    )
    assert result["missing_unresolved"] is True
    assert "shell companies" in result["missing_unresolved_terms"]
    assert any(
        "shell companies" in hint and "mission purpose" in hint
        for hint in result["repair_hints"]
    )


def test_apply_summary_repair_appends_missing_unresolved_terms():
    report = {
        "executive_summary": (
            "A cable-repair vessel of opaque ownership is operating near Norway's "
            "Arctic EEZ while Russian media question the mission."
        ),
        "structured_findings": [],
    }
    scenario_text = (
        "A cable repair ship operates near Norway's Arctic EEZ, but its ownership "
        "chain runs through shell companies and the mission purpose is disputed by "
        "Russian media. Norway wants to know what it can lawfully demand before "
        "allowing the work to continue."
    )
    actions = [
        {
            "actor": "Cable repair ship",
            "action": "operates near Norway's Arctic EEZ",
            "domain": "infrastructure",
        }
    ]

    _apply_summary_repair(report, scenario_text, actions)

    summary = report["executive_summary"]
    assert "shell companies" in summary
    assert "mission purpose" in summary


def test_extract_fact_sheet_adds_inferred_un_charter_anchor():
    text = (
        "Russia jams GPS and some communications during an allied naval exercise "
        "in the Norwegian Sea. Norway asks what responses are defensible if the "
        "interference remains below the threshold of armed attack."
    )
    sheet = extract_fact_sheet(text, [])
    assert "UN Charter" in sheet.legal_anchors


@pytest.mark.asyncio
async def test_augment_pack_with_primary_legal_sources_adds_article_234_source(
    monkeypatch,
):
    pack = EvidencePack(
        sources=[
            Source(
                source_id="Lf029abc90d",
                title="Northern Sea Route. RIAC reader",
                canonical_url="https://example.com/riac",
                tier="curated",
            )
        ],
        chunks=[],
        diagnostics={"instrument_detected": "UNCLOS"},
    )

    def _fake_fetch(instrument_hint, reference_hints, limit):
        assert instrument_hint == "UNCLOS"
        assert "Article 234" in reference_hints
        return [
            {
                "source_id": "Lf59b6554e9",
                "title": "Article 234 of the 1982 United Nations Convention on the law of the sea",
                "canonical_url": "https://example.com/article-234",
                "tier": "curated",
                "authority_tier": 1,
                "instrument": "UNCLOS",
                "source_perspective": "official_primary",
                "country": "",
                "doc_type": "treaty_text",
                "policy_expression_type": "legal_instrument",
            }
        ]

    def _fake_fetch_chunks(source_ids, limit_per_source, reference_hints):
        assert source_ids == ["Lf59b6554e9"]
        assert limit_per_source == 1
        assert "Article 234" in reference_hints
        return [
            {
                "source_id": "Lf59b6554e9",
                "chunk_id": "Lf59b6554e9:C1",
                "text": "Article 234 allows coastal states to adopt non-discriminatory laws in ice-covered areas.",
                "section_path": "Article 234",
                "heading": "Ice-covered areas",
            }
        ]

    monkeypatch.setattr(
        "app.scenario_pipeline._sync_find_primary_legal_source_rows",
        _fake_fetch,
    )
    monkeypatch.setattr(
        "app.scenario_pipeline._sync_fetch_chunk_rows_for_sources",
        _fake_fetch_chunks,
    )

    added = await _augment_pack_with_primary_legal_sources(
        pack,
        (
            "Russia imposes an environmental bond on foreign LNG carriers using "
            "the Northern Sea Route, citing ice-response and pollution-control costs."
        ),
        "",
    )

    assert added == 1
    assert any(s.source_id == "Lf59b6554e9" for s in pack.sources)
    assert any(c.source_id == "Lf59b6554e9" for c in pack.chunks)


def test_legal_anchor_gate_rejects_modal_text_from_non_anchor_source():
    pack = EvidencePack(
        sources=[
            Source(
                source_id="Lanalysis",
                title="RIAC reader on the Northern Sea Route",
                canonical_url="https://example.com/riac",
                tier="curated",
                authority_sub_tier="2",
            )
        ],
        chunks=[
            Chunk(
                source_id="Lanalysis",
                chunk_id="Lanalysis:C1",
                text="In April 2013 the rules established an authorization procedure and vessels must apply before entry.",
                location={"type": "html"},
            )
        ],
        diagnostics={},
    )
    setattr(pack.sources[0], "doc_type", "report")
    result = check_legal_anchors(pack, query_type="legal_provision", min_anchors=1)
    assert result["sufficient"] is False


def test_legal_anchor_gate_accepts_authoritative_legal_source():
    pack = EvidencePack(
        sources=[
            Source(
                source_id="Cofficial",
                title="United Nations Convention on the Law of the Sea",
                canonical_url="https://example.com/unclos",
                tier="curated",
                authority_sub_tier="1A",
            )
        ],
        chunks=[
            Chunk(
                source_id="Cofficial",
                chunk_id="Cofficial:C1",
                text="Article 234 provides that coastal States may adopt and enforce non-discriminatory laws to prevent pollution in ice-covered areas.",
                location={"type": "html"},
            )
        ],
        diagnostics={},
    )
    setattr(pack.sources[0], "doc_type", "treaty_text")
    result = check_legal_anchors(pack, query_type="legal_provision", min_anchors=1)
    assert result["sufficient"] is True
    assert result["anchor_chunk_ids"] == ["Cofficial:C1"]


def test_numerical_validator_skips_article_refs_without_space():
    issues = validate_numerical_claims(
        "UNCLOS Art.56 and Arts.192-194 shape coastal-state powers in the EEZ.",
        ["UNCLOS Art.56 and Arts.192-194 shape coastal-state powers in the EEZ."],
    )
    flagged = {issue["number"] for issue in issues}
    assert "56" not in flagged
    assert "192" not in flagged
    assert "194" not in flagged


def test_postprocess_report_sanitizes_nested_control_chars():
    parsed = {
        "status": "ok",
        "bluf": "Norway can regulate cable work.",
        "executive_summary": "Summary",
        "bluf_sentences": ["Norway can regulate cable work."],
        "key_findings": ["[FACT] A vessel is present."],
        "legal_caveats": ["Ownership \x02 remains unclear."],
        "authorities_and_constraints": [
            {
                "authority": "UNCLOS Art.56 \x02",
                "applies_because": "Applies in the EEZ \x02",
                "constraint": "No full sovereignty \x02",
                "status": "established",
            }
        ],
        "recommended_actions": [
            {
                "action": "Request registry records \x02",
                "legal_basis": "UNCLOS Art.56 \x02",
                "risk_level": "low",
                "considerations": "Need exact location \x02",
            }
        ],
        "cross_country_impacts": [],
        "decision_matrix": [],
        "structured_findings": [
            {"draft_label": "FACT", "claim_text": "A vessel is present."}
        ],
    }
    result = _postprocess_report(parsed, [], False)
    assert "\x02" not in result["authorities_and_constraints"][0]["authority"]
    assert "\x02" not in result["legal_caveats"][0]
    assert "\x02" not in result["recommended_actions"][0]["action"]


def test_preserve_legal_anchor_chunks_restores_missing_anchor():
    original = [
        Chunk(
            "Cofficial", "Cofficial:C1", "Article 234 shall apply.", {"type": "html"}
        ),
        Chunk("Canalysis", "Canalysis:C1", "Analytical discussion", {"type": "html"}),
    ]
    reranked = [original[1]]
    restored, rescued = _preserve_legal_anchor_chunks(
        reranked,
        original,
        {"Cofficial:C1"},
        {0: 0.91, 1: 0.95},
        source_authority_meta={
            "Cofficial": {"authority_tier": 1, "doc_type": "treaty_text"}
        },
    )
    assert rescued == 1
    assert restored[0].chunk_id == "Cofficial:C1"


def test_verify_snippet_provenance_dequotes_instead_of_downgrading():
    report = {
        "key_findings": [
            '[LAW] "Environmental protection has been part of Russia rhetoric" but the legal basis remains contested. [Ca579680c21]'
        ],
        "structured_findings": [
            {"draft_label": "LAW", "claim_text": "Environmental protection basis."}
        ],
    }
    chunks = [
        {
            "source_id": "Ca579680c21",
            "text": "Russia asserts environmental measures in the Arctic, but the exact quoted phrase differs.",
        }
    ]
    result = verify_snippet_provenance(report, chunks)
    assert result["provenance_downgrades"] == 0
    assert result["provenance_failures"] == []
    assert report["key_findings"][0].startswith("[LAW] Environmental protection")


def test_verify_law_authority_tier_accepts_1a_subtier_even_if_numeric_tier_is_3():
    report = {
        "key_findings": ["[LAW] UNCLOS rights apply here. [Wabc123def]"],
        "structured_findings": [{"draft_label": "LAW", "claim_text": "UNCLOS rights."}],
    }
    result = verify_law_authority_tier(
        report,
        authority_tiers={"Wabc123def": 3},
        authority_sub_tiers={"Wabc123def": "1A"},
    )
    assert result["tier_downgrades"] == 0
    assert report["key_findings"][0].startswith("[LAW]")


def test_preserve_one_law_finding_promotes_law_supported_inference():
    pack = EvidencePack(
        sources=[
            Source(
                source_id="Lf59b6554e9",
                title="Article 234 of the 1982 United Nations Convention on the law of the sea",
                canonical_url="https://example.com/article-234",
                tier="curated",
            )
        ],
        chunks=[],
        diagnostics={"query_type": "legal_provision"},
    )
    setattr(pack.sources[0], "doc_type", "treaty_text")
    setattr(pack.sources[0], "authority_tier", 1)
    setattr(pack.sources[0], "authority_sub_tier", "1A")
    setattr(pack.sources[0], "instrument", "UNCLOS")

    report = {
        "key_findings": [
            "[INFERENCE] Russia can justify pollution-control measures in ice-covered waters."
        ],
        "structured_findings": [
            {
                "claim_id": "f1",
                "claim_text": "Article 234 can support coastal-state pollution measures in ice-covered waters.",
                "draft_label": "INFERENCE",
                "evidence_ids": ["ea1"],
            }
        ],
        "support_map": {
            "finding_supports": [{"claim_id": "f1", "assertion_ids": ["ea1"]}]
        },
    }
    evidence_bundle = SimpleNamespace(
        assertions=[
            SimpleNamespace(
                assertion_id="ea1",
                eligible_labels=["LAW", "POLICY"],
                evidence_spans=[{"source_id": "Lf59b6554e9"}],
            )
        ]
    )

    changed = _preserve_one_law_finding(
        report,
        "Russia imposes an environmental bond on foreign LNG carriers using the Northern Sea Route, citing pollution-control costs.",
        pack,
        {
            "Lf59b6554e9": {
                "source_id": "Lf59b6554e9",
                "title": "Article 234 of the 1982 United Nations Convention on the law of the sea",
                "instrument": "UNCLOS",
                "doc_type": "treaty_text",
                "authority_tier": 1,
                "authority_sub_tier": "1A",
            }
        },
        evidence_bundle=evidence_bundle,
    )

    assert changed is True
    assert report["structured_findings"][0]["draft_label"] == "LAW"
    assert report["key_findings"][0].startswith("[LAW]")
    assert "[Lf59b6554e9]" in report["key_findings"][0]


def test_preserve_one_law_finding_skips_non_legal_query():
    pack = EvidencePack(
        sources=[
            Source(
                source_id="Lf59b6554e9",
                title="Article 234 of the 1982 United Nations Convention on the law of the sea",
                canonical_url="https://example.com/article-234",
                tier="curated",
            )
        ],
        chunks=[],
        diagnostics={"query_type": "analytical"},
    )
    setattr(pack.sources[0], "doc_type", "treaty_text")
    setattr(pack.sources[0], "authority_tier", 1)
    setattr(pack.sources[0], "authority_sub_tier", "1A")
    setattr(pack.sources[0], "instrument", "UNCLOS")

    report = {
        "key_findings": ["[INFERENCE] This looks like a policy dispute."],
        "structured_findings": [
            {
                "claim_id": "f1",
                "claim_text": "This looks like a policy dispute.",
                "draft_label": "INFERENCE",
            }
        ],
    }

    changed = _preserve_one_law_finding(
        report,
        "A policy dispute emerges over Arctic shipping coordination.",
        pack,
        {
            "Lf59b6554e9": {
                "source_id": "Lf59b6554e9",
                "title": "Article 234 of the 1982 United Nations Convention on the law of the sea",
                "instrument": "UNCLOS",
                "doc_type": "treaty_text",
                "authority_tier": 1,
                "authority_sub_tier": "1A",
            }
        },
        evidence_bundle=None,
    )

    assert changed is False
    assert report["structured_findings"][0]["draft_label"] == "INFERENCE"


def test_preserve_one_law_finding_promotes_baseline_internal_waters_dispute():
    pack = EvidencePack(
        sources=[
            Source(
                source_id="Leebf4f6a2d",
                title="United Nations Convention on the Law of the Sea - Article 8",
                canonical_url="https://example.com/unclos-art-8",
                tier="curated",
            )
        ],
        chunks=[],
        diagnostics={"query_type": "legal_provision"},
    )
    setattr(pack.sources[0], "doc_type", "treaty_text")
    setattr(pack.sources[0], "authority_tier", 1)
    setattr(pack.sources[0], "authority_sub_tier", "1A")
    setattr(pack.sources[0], "instrument", "UNCLOS")

    report = {
        "key_findings": [
            "[INFERENCE] Canada's straight-baseline revision cannot by itself convert the route into internal waters without preserving passage rights."
        ],
        "structured_findings": [
            {
                "claim_id": "f1",
                "claim_text": "Canada's straight-baseline revision cannot by itself convert the route into internal waters without preserving passage rights.",
                "draft_label": "INFERENCE",
            }
        ],
        "support_map": {"finding_supports": [{"claim_id": "f1", "assertion_ids": []}]},
    }

    changed = _preserve_one_law_finding(
        report,
        (
            "Canada responds to a recent foreign naval transit by publishing new "
            "straight baselines around parts of the Arctic archipelago and "
            "announcing tighter reporting requirements. The United States states "
            "that the baseline revision cannot convert an international route into "
            "internal waters."
        ),
        pack,
        {
            "Leebf4f6a2d": {
                "source_id": "Leebf4f6a2d",
                "title": "United Nations Convention on the Law of the Sea - Article 8",
                "instrument": "UNCLOS",
                "doc_type": "treaty_text",
                "authority_tier": 1,
                "authority_sub_tier": "1A",
            }
        },
        evidence_bundle=None,
    )

    assert changed is True
    assert report["structured_findings"][0]["draft_label"] == "LAW"
    assert report["key_findings"][0].startswith("[LAW]")
    assert "[Leebf4f6a2d]" in report["key_findings"][0]
