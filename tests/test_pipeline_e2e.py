"""End-to-end pipeline integration tests.

These tests exercise `run_scenario_pipeline()` with real Source/Chunk/EvidencePack
objects, mocking only the LLM boundary (evaluate, compose, summarize, rerank,
audit) and DB retrieval.  This catches silent metadata bugs—like the CRITICAL
issues where source_country, published_year, and source_perspective were always
null/unknown because they were never loaded from the DB or passed through the
data pipeline.

The deterministic analysis stages (quality gates, risk scoring, temporal
intelligence, defensibility scorecard, source manifest) run un-mocked so we
can verify the full metadata flow:

    DB → Source dataclass → EvidencePack → pipeline stages → response dict

This is the regression test that would have caught CRITICALs #1–#3 from the
March 2026 audit.
"""

from copy import deepcopy
from unittest.mock import patch, AsyncMock

import pytest

from app.evidence import Source, Chunk, EvidenceAssertion, EvidenceBundle, EvidencePack
from app.retrievers.objectives_sqlite import Objective

pytestmark = pytest.mark.asyncio


# ── Test fixtures ─────────────────────────────────────────────────────

# Sources matching conftest seed data (source_id, metadata must match DB rows)
_TEST_SOURCES = [
    Source(
        source_id="src-001",
        title="UNCLOS Full Text",
        canonical_url="https://example.com/unclos",
        tier="curated",
        publisher="United Nations",
        publish_date="1982-12-10",
        fetched_at="2024-01-15",
        source_perspective="official_primary",
        source_country="International",
        published_year=1982,
    ),
    Source(
        source_id="src-002",
        title="Norway Arctic Strategy",
        canonical_url="https://example.com/nor-arctic",
        tier="curated",
        publisher="Norwegian MFA",
        publish_date="2021-04-01",
        fetched_at="2024-01-15",
        source_perspective="official_primary",
        source_country="Norway",
        published_year=2021,
    ),
]

# Chunk text must clear the chunk_quality filter's 15-word minimum
# (see app/analysis/chunk_quality.py:_MIN_WORDS). Earlier fixtures were
# 10–14 words each and silently dropped, leaving the pipeline with
# zero evidence and several downstream assertions failing on empty diagnostics.
_TEST_CHUNKS = [
    Chunk(
        source_id="src-001",
        chunk_id="chk-001",
        text=(
            "Article 76 of UNCLOS defines the continental shelf of a coastal "
            "State as comprising the seabed and subsoil of the submarine areas "
            "that extend beyond its territorial sea throughout the natural "
            "prolongation of its land territory."
        ),
        location={"type": "pdf", "page": 1},
        section_path="Part VI, Art 76",
    ),
    Chunk(
        source_id="src-001",
        chunk_id="chk-002",
        text=(
            "The exclusive economic zone shall not extend beyond 200 nautical "
            "miles from the baselines from which the breadth of the territorial "
            "sea is measured, establishing the outer limit for coastal State "
            "sovereign rights over natural resources."
        ),
        location={"type": "pdf", "page": 2},
        section_path="Part V, Art 57",
    ),
    Chunk(
        source_id="src-002",
        chunk_id="chk-003",
        text=(
            "Norway will strengthen its presence in the High North through "
            "diplomatic and military means, including expanded patrols, closer "
            "coordination with NATO allies, and continued investment in Arctic "
            "surveillance capabilities to protect national interests."
        ),
        location={"type": "html"},
        section_path="Ch 3",
    ),
]

_TEST_PACK = EvidencePack(
    sources=_TEST_SOURCES,
    chunks=_TEST_CHUNKS,
    diagnostics={
        "query_type": "geopolitical_scenario",
        "instrument_detected": "UNCLOS",
        "query_constraints": {
            "actors": ["Norway"],
            "timeframe": None,
            "jurisdiction": None,
        },
    },
)

_TEST_OBJECTIVES = [
    Objective(
        objective_id="obj-001",
        country="Norway",
        agency="MFA",
        objective_text="Maintain sovereignty in the High North",
        source_id="src-002",
        chunk_id="chk-003",
        location="Ch 3",
    ),
]

# Mock evaluation output: an assessment that cites both sources
_MOCK_ASSESSMENTS = [
    {
        "objective_id": "obj-001",
        "country": "Norway",
        "agency": "MFA",
        "objective_text": "Maintain sovereignty in the High North",
        "verdict": "SATISFIED",
        "confidence": 0.85,
        "evidence_quote": "Norway will strengthen its presence in the High North",
        "citations": ["src-001", "src-002"],
        "reasoning": "Evidence directly supports Norway's stated policy commitment.",
    },
]

# Mock composer output
_MOCK_REPORT = {
    "status": "ok",
    "bluf": "Norway's sovereignty commitment in the High North is well-supported by UNCLOS and national policy.",
    "executive_summary": "Analysis of Norway's Arctic posture.",
    "cross_country_impacts": [],
    "key_findings": [
        "[LAW] UNCLOS Article 76 defines continental shelf rights applicable to Norway's claims.",
        "[POLICY] Norway's Arctic Strategy commits to strengthening High North presence.",
    ],
    "recommended_actions": [
        {
            "action": "Monitor Norwegian military deployments in the High North.",
            "legal_basis": "UNCLOS Art. 76",
            "risk_level": "low",
            "considerations": "Watch for changes in Norwegian force posture.",
        },
    ],
    "authorities_and_constraints": [
        {
            "authority": "UNCLOS Art. 76 — Continental Shelf",
            "applies_because": "Defines continental shelf rights applicable to Norway's claims.",
            "constraint": "Must not extend beyond 200nm without CLCS recommendation.",
            "status": "established",
        },
    ],
    "decision_matrix": [],
    "legal_caveats": [],
}


# ═══════════════════════════════════════════════════════════════════════
#  PIPELINE E2E — Source metadata flow verification
# ═══════════════════════════════════════════════════════════════════════


class TestPipelineSourceMetadata:
    """Verify that source_country, published_year, and source_perspective
    flow from Source objects through the full pipeline into the response.

    These tests mock LLM calls but let the deterministic analysis stages
    run, verifying the response's source_manifest, defensibility_scorecard,
    and temporal_context contain real values (not null/unknown defaults).
    """

    @pytest.fixture
    def _pipeline_mocks(self):
        """Context manager that patches all LLM + I/O boundaries in the pipeline."""
        from app.llm.client import _reset_circuit_breakers

        _reset_circuit_breakers()
        patches = {}

        # ── LLM boundaries ──
        # retrieve_scenario_evidence → return controlled pack + objectives
        async def _mock_retrieve(*_args, **_kwargs):
            return deepcopy(_TEST_OBJECTIVES), deepcopy(_TEST_PACK)

        mock_retrieve = AsyncMock(side_effect=_mock_retrieve)
        patches["retrieve"] = patch(
            "app.scenario_pipeline.retrieve_scenario_evidence",
            mock_retrieve,
        )

        # rerank_chunks → pass through (return same pack)
        async def _passthrough_rerank(_key, _query, pack, **kw):
            return pack

        patches["rerank"] = patch(
            "app.scenario_pipeline.rerank_chunks",
            side_effect=_passthrough_rerank,
        )

        # evaluate_objectives → return controlled assessments
        async def _mock_evaluate(
            _key, _model, _summary, _actions, batch, _evidence, _valid_ids
        ):
            return (deepcopy(_MOCK_ASSESSMENTS[: len(batch)]), ["Test reasoning"], 0)

        patches["evaluate"] = patch(
            "app.scenario_pipeline.evaluate_objectives",
            side_effect=_mock_evaluate,
        )

        # summarize_evidence_for_country → pass through chunks
        async def _mock_summarize(_key, _summary, _country, evidence):
            return (evidence, ["summarization skipped"])

        patches["summarize"] = patch(
            "app.scenario_pipeline.summarize_evidence_for_country",
            side_effect=_mock_summarize,
        )

        # compose_report → return controlled report
        async def _mock_compose(*_args, **_kwargs):
            return deepcopy(_MOCK_REPORT)

        mock_compose = AsyncMock(side_effect=_mock_compose)
        patches["compose"] = patch(
            "app.scenario_pipeline.compose_report",
            mock_compose,
        )

        # evidence synthesis → return empty bundle so EF routing stays deterministic
        async def _mock_synthesize(*_args, **_kwargs):
            return EvidenceBundle(
                assertions=[],
                gap_topics=[],
                diagnostics={"synthesis_time_s": 0.0, "stubbed": True},
            )

        patches["synthesize"] = patch(
            "app.llm.evidence_synthesis.synthesize_evidence_bundle",
            AsyncMock(side_effect=_mock_synthesize),
        )

        # audit_and_ground_claims → returns dict with 'groundings' key
        mock_audit = AsyncMock(
            return_value={
                "audit_summary": {"unsupported": 0},
                "any_unsupported_bluf": False,
                "claim_verdicts": [],
                "numerical_issues": [],
                "temporal_issues": [],
                "groundings": [],
            }
        )
        patches["audit"] = patch(
            "app.scenario_pipeline.audit_and_ground_claims",
            mock_audit,
        )

        # get_allies_opponents → return empty (DB call)
        patches["stakeholders"] = patch(
            "app.scenario_pipeline.get_allies_opponents",
            return_value={"allies": [], "opponents": []},
        )
        patches["primary_legal_aug"] = patch(
            "app.scenario_pipeline._augment_pack_with_primary_legal_sources",
            AsyncMock(return_value=0),
        )
        patches["law_retrieval_aug"] = patch(
            "app.pipeline.law_pack.augment_pack_with_law_retrieval",
            return_value={"added_sources": 0, "added_chunks": 0},
        )

        # ── I/O boundaries ──
        patches["save_cp"] = patch("app.scenario_pipeline.save_checkpoint")
        patches["del_cp"] = patch("app.scenario_pipeline.delete_checkpoint")
        patches["cleanup_cp"] = patch("app.scenario_pipeline.cleanup_old_checkpoints")
        patches["log_run"] = patch("app.scenario_pipeline.log_run")
        patches["cache_put"] = patch("app.response_cache.put")

        # normalize_agencies_batch → no-op (avoids needing agency normalization data)
        patches["normalize"] = patch("app.scenario_pipeline.normalize_agencies_batch")

        # langfuse observe decorator — make it a passthrough
        patches["observe"] = patch(
            "app.scenario_pipeline.observe", lambda **kw: lambda fn: fn
        )

        # Enter all patches
        mocks = {}
        for key, p in patches.items():
            mocks[key] = p.start()

        yield mocks

        for p in patches.values():
            p.stop()
        _reset_circuit_breakers()

    async def test_source_manifest_has_real_country_coverage(self, _pipeline_mocks):
        """Source manifest should reflect actual source_country values, not 'Unknown'."""
        from app.scenario_pipeline import run_scenario_pipeline

        result = await run_scenario_pipeline(
            scenario_text="Norway deploys vessels to contested waters near the Arctic shelf.",
            scenario_summary="Norway deploys vessels to contested Arctic waters",
            actions=[
                {
                    "actor": "Norway",
                    "action": "deploy vessels",
                    "domain": "military",
                    "location": "Arctic shelf",
                }
            ],
            countries=["Norway"],
            use_web=False,
            include_evidence=True,
            run_id="test-e2e-001",
        )

        assert result["status"] in (
            "ok",
            "needs_clarification",
            "insufficient_evidence",
        )

        manifest = result.get("source_manifest")
        assert manifest is not None, "Response missing source_manifest"
        assert manifest["total_sources"] == 2
        assert manifest["total_chunks"] == 3

        # CRITICAL: country_coverage should have real country names, not just "Unknown"
        coverage = manifest["country_coverage"]
        assert (
            "Unknown" not in coverage
            or coverage.get("Unknown", {}).get("count", 0) == 0
        ), f"Source manifest should not have 'Unknown' country entries: {coverage}"
        assert "Norway" in coverage, (
            f"Expected 'Norway' in country_coverage: {coverage}"
        )
        assert "International" in coverage, (
            f"Expected 'International' in country_coverage: {coverage}"
        )
        assert coverage["Norway"]["count"] == 1
        assert coverage["International"]["count"] == 1

        # CRITICAL: max_evidence_year should be populated from published_year
        assert manifest["max_evidence_year"] is not None, (
            "max_evidence_year should not be None"
        )
        assert manifest["max_evidence_year"] == 2021, (
            f"max_evidence_year should be 2021 (latest source year), got {manifest['max_evidence_year']}"
        )

        # Per-country max_year should also work
        assert coverage["Norway"]["max_year"] == 2021
        assert coverage["International"]["max_year"] == 1982

    async def test_source_manifest_has_correct_perspectives(self, _pipeline_mocks):
        """Source manifest 'sources' list should reflect actual source_perspective values."""
        from app.scenario_pipeline import run_scenario_pipeline

        result = await run_scenario_pipeline(
            scenario_text="Norway deploys vessels to contested waters.",
            scenario_summary="Norway deploys vessels",
            actions=[
                {
                    "actor": "Norway",
                    "action": "deploy vessels",
                    "domain": "military",
                    "location": "Arctic",
                }
            ],
            countries=["Norway"],
            use_web=False,
            include_evidence=True,
            run_id="test-e2e-002",
        )

        manifest = result["source_manifest"]
        sources_list = manifest["sources"]

        # Each source should have a perspective from the Source dataclass, not "unknown"
        perspectives = {s["source_id"]: s["perspective"] for s in sources_list}
        assert perspectives.get("src-001") == "official_primary", (
            f"src-001 perspective should be 'official_primary', got {perspectives.get('src-001')}"
        )
        assert perspectives.get("src-002") == "official_primary", (
            f"src-002 perspective should be 'official_primary', got {perspectives.get('src-002')}"
        )

        # Countries in source list should be real
        countries = {s["source_id"]: s["country"] for s in sources_list}
        assert countries.get("src-001") == "International"
        assert countries.get("src-002") == "Norway"

    async def test_defensibility_scorecard_reflects_perspectives(self, _pipeline_mocks):
        """Defensibility scorecard should count actual source perspectives, not all 'unknown'."""
        from app.scenario_pipeline import run_scenario_pipeline

        result = await run_scenario_pipeline(
            scenario_text="Norway deploys vessels to contested waters.",
            scenario_summary="Norway deploys vessels",
            actions=[
                {
                    "actor": "Norway",
                    "action": "deploy vessels",
                    "domain": "military",
                    "location": "Arctic",
                }
            ],
            countries=["Norway"],
            use_web=False,
            include_evidence=True,
            run_id="test-e2e-003",
        )

        scorecard = result.get("defensibility_scorecard")
        assert scorecard is not None, "Response missing defensibility_scorecard"

        # source_perspective_mix should show 'official_primary', NOT all 'unknown'
        perspective_mix = scorecard["source_perspective_mix"]
        assert perspective_mix.get("official_primary", 0) == 2, (
            f"Expected 2 official_primary sources in perspective mix, got {perspective_mix}"
        )
        assert perspective_mix.get("unknown", 0) == 0, (
            f"Should have 0 'unknown' perspectives, got {perspective_mix}"
        )
        assert scorecard["has_official_primary"] is True

    async def test_temporal_context_has_dates(self, _pipeline_mocks):
        """Temporal context should detect non-null dates from source publish_date fields."""
        from app.scenario_pipeline import run_scenario_pipeline

        result = await run_scenario_pipeline(
            scenario_text="In 2024, Norway deploys vessels near the Arctic continental shelf.",
            scenario_summary="Norway deploys vessels (2024)",
            actions=[
                {
                    "actor": "Norway",
                    "action": "deploy vessels",
                    "domain": "military",
                    "location": "Arctic shelf",
                }
            ],
            countries=["Norway"],
            use_web=False,
            include_evidence=True,
            run_id="test-e2e-004",
        )

        temporal = result.get("temporal_context")
        assert temporal is not None, "Response missing temporal_context"
        assert isinstance(temporal, dict)

        # Temporal analysis should detect dates in the scenario and evidence
        # It should NOT return an empty dict (which happened before the fix)
        assert "recency_score" in temporal, (
            f"temporal_context should have recency_score: {temporal}"
        )

    async def test_citation_details_populated(self, _pipeline_mocks):
        """Citation details should be populated from evidence pack sources."""
        from app.scenario_pipeline import run_scenario_pipeline

        result = await run_scenario_pipeline(
            scenario_text="Norway deploys vessels near Arctic shelf.",
            scenario_summary="Norway deploys vessels",
            actions=[
                {
                    "actor": "Norway",
                    "action": "deploy vessels",
                    "domain": "military",
                    "location": "Arctic",
                }
            ],
            countries=["Norway"],
            use_web=False,
            include_evidence=True,
            run_id="test-e2e-005",
        )

        # citations should include our source IDs
        citations = result.get("citations", [])
        assert len(citations) > 0, "Should have at least one citation"

        # citation_details should have source metadata
        details = result.get("citation_details", [])
        assert len(details) > 0, "Should have citation details"

        # Verify detail entries have actual metadata
        for d in details:
            assert "source_id" in d
            assert "title" in d

    async def test_full_response_structure(self, _pipeline_mocks):
        """Pipeline response should have all required top-level keys."""
        from app.scenario_pipeline import run_scenario_pipeline

        result = await run_scenario_pipeline(
            scenario_text="Norway deploys vessels near Arctic shelf.",
            scenario_summary="Norway deploys vessels",
            actions=[
                {
                    "actor": "Norway",
                    "action": "deploy vessels",
                    "domain": "military",
                    "location": "Arctic",
                }
            ],
            countries=["Norway"],
            use_web=False,
            include_evidence=True,
            run_id="test-e2e-006",
        )

        required_keys = [
            "status",
            "scenario_summary",
            "parsed_actions",
            "assessments",
            "violations_by_country",
            "risk",
            "bluf",
            "executive_summary",
            "key_findings",
            "defensibility_scorecard",
            "source_manifest",
            "temporal_context",
            "citations",
            "citation_details",
            "diagnostics",
            "reasoning_trace",
            "evidence_gaps",
            "law_pack",
            "law_pack_validation",
            "policy_attribution_summary",
        ]
        for key in required_keys:
            assert key in result, f"Response missing required key: {key}"

        # Risk should have proper structure
        risk = result["risk"]
        assert "overall" in risk
        assert "overall_score" in risk
        assert "dimensions" in risk

        # Diagnostics should include correct counts
        diag = result["diagnostics"]
        assert diag["evidence_chunks"] == 3
        assert "Norway" in diag["countries"]
        assert diag["law_pack"] == result["law_pack"]
        assert diag["law_pack_validation"] == result["law_pack_validation"]
        assert result["policy_attribution_summary"], (
            "Response should include deterministic policy attribution standards"
        )
        assert result["policy_attribution_summary"][0]["country"] == "Norway"

    async def test_evidence_first_response_includes_support_map(self, _pipeline_mocks):
        """Evidence-first responses should preserve the planner support_map."""
        from app.scenario_pipeline import run_scenario_pipeline

        ef_sources = [
            Source(
                source_id="src-ef-001",
                title="UNCLOS Article 8",
                canonical_url="https://example.com/unclos-art-8",
                tier="curated",
                publisher="United Nations",
                publish_date="1982-12-10",
                fetched_at="2024-01-15",
                source_perspective="official_primary",
                source_country="International",
                published_year=1982,
                authority_sub_tier="1A",
            ),
            Source(
                source_id="src-ef-002",
                title="Norway Arctic Strategy",
                canonical_url="https://example.com/nor-arctic",
                tier="curated",
                publisher="Norwegian MFA",
                publish_date="2021-04-01",
                fetched_at="2024-01-15",
                source_perspective="official_primary",
                source_country="Norway",
                published_year=2021,
                authority_sub_tier="1B",
            ),
        ]
        setattr(ef_sources[0], "instrument", "UNCLOS")

        ef_pack = EvidencePack(
            sources=ef_sources,
            chunks=[
                Chunk(
                    source_id="src-ef-001",
                    chunk_id="chk-ef-001",
                    text="Article 8 provides that waters on the landward side of the baseline form part of the internal waters of the State.",
                    location={"type": "pdf", "page": 1},
                    section_path="Part II, Art 8",
                ),
                Chunk(
                    source_id="src-ef-001",
                    chunk_id="chk-ef-002",
                    text="Where straight baselines enclose areas not previously considered internal waters, a right of innocent passage exists.",
                    location={"type": "pdf", "page": 2},
                    section_path="Part II, Art 8(2)",
                ),
                Chunk(
                    source_id="src-ef-002",
                    chunk_id="chk-ef-003",
                    text=(
                        "Norway will maintain a strong presence in the High "
                        "North through continued investment in coast-guard "
                        "patrols, Arctic surveillance, and close coordination "
                        "with allies on freedom-of-navigation activities."
                    ),
                    location={"type": "html"},
                    section_path="Ch 3",
                ),
                Chunk(
                    source_id="src-ef-002",
                    chunk_id="chk-ef-004",
                    text=(
                        "Norway will coordinate Arctic policy with allies and "
                        "partners, including NATO members and the Nordic "
                        "states, to ensure predictable behaviour and reduce "
                        "the risk of miscalculation in the region."
                    ),
                    location={"type": "html"},
                    section_path="Ch 4",
                ),
                Chunk(
                    source_id="src-ef-002",
                    chunk_id="chk-ef-005",
                    text=(
                        "Norway treats Arctic governance as a core national "
                        "policy priority, with dedicated inter-ministerial "
                        "coordination, annual strategy reviews, and "
                        "parliamentary oversight of high-north funding."
                    ),
                    location={"type": "html"},
                    section_path="Intro",
                ),
            ],
            diagnostics={
                "query_type": "legal_provision",
                "instrument_detected": "UNCLOS",
                "query_constraints": {"actors": ["Norway"]},
            },
        )

        ef_bundle = EvidenceBundle(
            assertions=[
                EvidenceAssertion(
                    assertion_id="ea_0",
                    assertion_text="Waters on the landward side of the baseline form part of the internal waters of the State.",
                    assertion_mode="quoted_proposition",
                    evidence_spans=[
                        {
                            "source_id": "src-ef-001",
                            "chunk_id": "chk-ef-001",
                            "text": "waters on the landward side of the baseline form part of the internal waters of the State",
                            "authority_sub_tier": "1A",
                        }
                    ],
                    best_authority_sub_tier="1A",
                    authority_mix={"1A": 1},
                    support_type="direct",
                    confidence=0.95,
                    raw_confidence=0.95,
                    eligible_labels=["LAW", "POLICY", "FACT", "INFERENCE"],
                    topic_cluster="UNCLOS_baselines",
                ),
                EvidenceAssertion(
                    assertion_id="ea_1",
                    assertion_text="Where straight baselines enclose areas not previously internal waters, a right of innocent passage exists.",
                    assertion_mode="near_paraphrase",
                    evidence_spans=[
                        {
                            "source_id": "src-ef-001",
                            "chunk_id": "chk-ef-002",
                            "text": "Where straight baselines enclose areas not previously considered internal waters, a right of innocent passage exists.",
                            "authority_sub_tier": "1A",
                        }
                    ],
                    best_authority_sub_tier="1A",
                    authority_mix={"1A": 1},
                    support_type="direct",
                    confidence=0.91,
                    raw_confidence=0.91,
                    eligible_labels=["LAW", "POLICY", "FACT", "INFERENCE"],
                    topic_cluster="UNCLOS_baselines",
                ),
                EvidenceAssertion(
                    assertion_id="ea_2",
                    assertion_text="Norway will maintain a strong presence in the High North.",
                    assertion_mode="quoted_proposition",
                    evidence_spans=[
                        {
                            "source_id": "src-ef-002",
                            "chunk_id": "chk-ef-003",
                            "text": "Norway will maintain a strong presence in the High North.",
                            "authority_sub_tier": "1B",
                        }
                    ],
                    best_authority_sub_tier="1B",
                    authority_mix={"1B": 1},
                    support_type="direct",
                    confidence=0.88,
                    raw_confidence=0.88,
                    eligible_labels=["POLICY", "FACT", "INFERENCE"],
                    topic_cluster="Norway_policy",
                ),
            ],
            gap_topics=[],
            diagnostics={"synthesis_time_s": 0.1},
        )

        ef_report = {
            **_MOCK_REPORT,
            "bluf_sentences": [
                "UNCLOS Article 8 provides the baseline internal-waters rule.",
                "Norway's Arctic policy remains relevant to the operational context.",
            ],
            "structured_findings": [
                {
                    "claim_id": "F1",
                    "claim_text": "UNCLOS Article 8 provides that waters landward of the baseline are internal waters.",
                    "claim_type": "law",
                    "support_type": "direct",
                    "authority_requirement": "binding_required",
                    "evidence_ids": ["ea_0"],
                    "draft_label": "LAW",
                    "reasoning_note": "Direct treaty support.",
                },
                {
                    "claim_id": "F2",
                    "claim_text": "Where straight baselines enclose previously non-internal waters, innocent passage remains.",
                    "claim_type": "law",
                    "support_type": "direct",
                    "authority_requirement": "binding_required",
                    "evidence_ids": ["ea_1"],
                    "draft_label": "LAW",
                    "reasoning_note": "Direct treaty support.",
                },
                {
                    "claim_id": "F3",
                    "claim_text": "Norway maintains an Arctic presence as a policy matter.",
                    "claim_type": "policy",
                    "support_type": "direct",
                    "authority_requirement": "official_required",
                    "evidence_ids": ["ea_2"],
                    "draft_label": "POLICY",
                    "reasoning_note": "Official policy support.",
                },
            ],
            "support_map": {
                "bluf_supports": [
                    {"sentence_index": 0, "assertion_ids": ["ea_0"]},
                    {"sentence_index": 1, "assertion_ids": ["ea_2"]},
                ],
                "finding_supports": [
                    {"claim_id": "F1", "assertion_ids": ["ea_0"]},
                    {"claim_id": "F2", "assertion_ids": ["ea_1"]},
                    {"claim_id": "F3", "assertion_ids": ["ea_2"]},
                ],
            },
            "_composition_mode": "plan_then_render",
        }

        with (
            patch(
                "app.scenario_pipeline.retrieve_scenario_evidence",
                AsyncMock(return_value=(_TEST_OBJECTIVES, ef_pack)),
            ),
            patch(
                "app.llm.evidence_synthesis.synthesize_evidence_bundle",
                AsyncMock(return_value=ef_bundle),
            ),
            patch(
                "app.scenario_pipeline.compose_report",
                AsyncMock(return_value=ef_report),
            ),
        ):
            result = await run_scenario_pipeline(
                scenario_text="Norway asserts Arctic baseline-related rights under UNCLOS.",
                scenario_summary="Norway Arctic baseline analysis",
                actions=[
                    {
                        "actor": "Norway",
                        "action": "asserts Arctic rights",
                        "domain": "legal",
                        "location": "Arctic",
                    }
                ],
                countries=["Norway"],
                use_web=False,
                include_evidence=True,
                run_id="test-e2e-support-map",
            )

        assert result["support_map"] == ef_report["support_map"]
        assert result["structured_findings"] == ef_report["structured_findings"]
        assert result["diagnostics"]["composition_mode"] == "plan_then_render"


# ═══════════════════════════════════════════════════════════════════════
#  PIPELINE E2E — is_nation_authored integration
# ═══════════════════════════════════════════════════════════════════════


class TestPipelineNationAuthorship:
    """Verify that is_nation_authored() works correctly when source metadata
    flows through the pipeline, enabling proper evidence gap detection."""

    @pytest.fixture
    def _pipeline_mocks_no_norway_op(self):
        """Same as _pipeline_mocks but with NO Norway-authored official_primary sources.

        Uses source IDs NOT in the conftest seed DB (src-100, src-101) so the
        pipeline's D1 DB lookup returns no rows and falls back to Source object
        metadata.  This isolates the test from seed data.

        src-100 = International OP (not Norway-authored)
        src-101 = US analytical_secondary
        → Norway is discussed but has no nation-authored OP → should trigger gap.
        """
        altered_sources = [
            Source(
                source_id="src-100",
                title="UNCLOS Full Text",
                canonical_url="https://example.com/unclos",
                tier="curated",
                publisher="United Nations",
                publish_date="1982-12-10",
                fetched_at="2024-01-15",
                source_perspective="official_primary",
                source_country="International",
                published_year=1982,
            ),
            Source(
                source_id="src-101",
                title="RAND Arctic Analysis",
                canonical_url="https://example.com/rand-arctic",
                tier="curated",
                publisher="RAND Corporation",
                publish_date="2023-06-01",
                fetched_at="2024-01-15",
                source_perspective="analytical_secondary",
                source_country="US",
                published_year=2023,
            ),
        ]

        altered_chunks = [
            Chunk(
                source_id="src-100",
                chunk_id="chk-100",
                text="Article 76 defines the continental shelf of a coastal State.",
                location={"type": "pdf", "page": 1},
                section_path="Part VI, Art 76",
            ),
            Chunk(
                source_id="src-101",
                chunk_id="chk-101",
                text="Norway will strengthen its presence in the High North through diplomatic means.",
                location={"type": "html"},
                section_path="Ch 3",
            ),
        ]

        altered_pack = EvidencePack(
            sources=altered_sources,
            chunks=altered_chunks,
            diagnostics={
                "query_type": "geopolitical_scenario",
                "instrument_detected": None,
                "query_constraints": {"actors": ["Norway"]},
            },
        )

        altered_assessments = [
            {
                "objective_id": "obj-001",
                "country": "Norway",
                "agency": "MFA",
                "objective_text": "Maintain sovereignty in the High North",
                "verdict": "SATISFIED",
                "confidence": 0.85,
                "evidence_quote": "Norway will strengthen its presence in the High North",
                "citations": ["src-100", "src-101"],
                "reasoning": "Evidence supports Norway's stated policy commitment.",
            },
        ]

        patches = {}
        mock_retrieve = AsyncMock(return_value=(_TEST_OBJECTIVES, altered_pack))
        patches["retrieve"] = patch(
            "app.scenario_pipeline.retrieve_scenario_evidence", mock_retrieve
        )

        async def _passthrough_rerank(_key, _query, pack, **kw):
            return pack

        patches["rerank"] = patch(
            "app.scenario_pipeline.rerank_chunks", side_effect=_passthrough_rerank
        )

        async def _mock_evaluate(
            _key, _model, _summary, _actions, batch, _evidence, _valid_ids
        ):
            return (altered_assessments[: len(batch)], ["Test reasoning"], 0)

        patches["evaluate"] = patch(
            "app.scenario_pipeline.evaluate_objectives", side_effect=_mock_evaluate
        )

        async def _mock_summarize(_key, _summary, _country, evidence):
            return (evidence, [])

        patches["summarize"] = patch(
            "app.scenario_pipeline.summarize_evidence_for_country",
            side_effect=_mock_summarize,
        )

        mock_compose = AsyncMock(return_value=dict(_MOCK_REPORT))
        patches["compose"] = patch("app.scenario_pipeline.compose_report", mock_compose)

        mock_audit = AsyncMock(
            return_value={
                "audit_summary": {"unsupported": 0},
                "any_unsupported_bluf": False,
                "claim_verdicts": [],
                "numerical_issues": [],
                "temporal_issues": [],
                "groundings": [],
            }
        )
        patches["audit"] = patch(
            "app.scenario_pipeline.audit_and_ground_claims", mock_audit
        )

        patches["stakeholders"] = patch(
            "app.scenario_pipeline.get_allies_opponents",
            return_value={"allies": [], "opponents": []},
        )
        patches["save_cp"] = patch("app.scenario_pipeline.save_checkpoint")
        patches["del_cp"] = patch("app.scenario_pipeline.delete_checkpoint")
        patches["cleanup_cp"] = patch("app.scenario_pipeline.cleanup_old_checkpoints")
        patches["log_run"] = patch("app.scenario_pipeline.log_run")
        patches["cache_put"] = patch("app.response_cache.put")
        patches["normalize"] = patch("app.scenario_pipeline.normalize_agencies_batch")
        patches["observe"] = patch(
            "app.scenario_pipeline.observe", lambda **kw: lambda fn: fn
        )

        mocks = {}
        for key, p in patches.items():
            mocks[key] = p.start()
        yield mocks
        for p in patches.values():
            p.stop()

    async def test_evidence_gap_flagged_for_missing_nation_authored(
        self, _pipeline_mocks_no_norway_op
    ):
        """When Norway is discussed but no Norway-authored OP source exists,
        an evidence gap should be flagged."""
        from app.scenario_pipeline import run_scenario_pipeline

        result = await run_scenario_pipeline(
            scenario_text="Norway deploys vessels near Arctic shelf.",
            scenario_summary="Norway deploys vessels",
            actions=[
                {
                    "actor": "Norway",
                    "action": "deploy vessels",
                    "domain": "military",
                    "location": "Arctic",
                }
            ],
            countries=["Norway"],
            use_web=False,
            include_evidence=True,
            run_id="test-e2e-gap-001",
        )

        evidence_gaps = result.get("evidence_gaps", [])
        # Should have at least one gap about Norway lacking nation-authored sources
        norway_gaps = [
            g
            for g in evidence_gaps
            if isinstance(g, dict) and "Norway" in g.get("gap_statement", "")
        ]
        assert len(norway_gaps) > 0, (
            f"Expected evidence gap for Norway (no nation-authored OP), got gaps: {evidence_gaps}"
        )

        # The gap should mention lack of official primary sources
        gap_text = norway_gaps[0]["gap_statement"]
        assert "official primary" in gap_text.lower() or "OP" in gap_text, (
            f"Gap should mention official primary sources: {gap_text}"
        )
