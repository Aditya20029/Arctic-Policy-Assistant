"""Unit tests for deterministic functions in app/llm/claim_audit.py."""

import pytest

from app.llm.claim_audit import (
    _extract_claims,
    validate_numerical_claims,
    detect_temporal_hallucinations,
    correct_unsupported_findings,
    build_groundings_from_structured_findings,
    _claim_section,
)


class TestExtractClaims:
    def test_basic_bluf_extraction(self):
        report = {
            "bluf": "Russia controls the NSR. US vessels must comply with UNCLOS.",
            "key_findings": [],
        }
        claims = _extract_claims(report)
        assert len(claims) == 2

    def test_key_findings_extraction(self):
        report = {
            "bluf": "",
            "key_findings": [
                "[LAW] UNCLOS Art. 87 guarantees freedom of navigation on the high seas.",
                "[FACT] Russia operates 40+ icebreakers in Arctic waters.",
            ],
        }
        claims = _extract_claims(report)
        assert len(claims) == 2

    def test_dict_findings(self):
        report = {
            "bluf": "",
            "key_findings": [
                {
                    "finding": "Russia's NSR policy requires advance notification for transit."
                },
            ],
        }
        claims = _extract_claims(report)
        assert len(claims) >= 1

    def test_caps_at_15(self):
        report = {
            "bluf": ". ".join([f"Claim number {i} is important" for i in range(20)])
            + ".",
            "key_findings": [],
        }
        claims = _extract_claims(report)
        assert len(claims) <= 15

    def test_empty_report(self):
        claims = _extract_claims({"bluf": "", "key_findings": []})
        assert len(claims) == 0

    def test_short_sentences_filtered(self):
        report = {
            "bluf": "Yes. No. OK. This is a sufficiently long claim to be extracted.",
            "key_findings": [],
        }
        claims = _extract_claims(report)
        assert len(claims) == 1  # Only the long one


class TestValidateNumericalClaims:
    def test_number_found_in_evidence(self):
        issues = validate_numerical_claims(
            "Russia operates 40 icebreakers in the Arctic.",
            ["Russia operates 40 icebreakers in the region."],
        )
        assert len(issues) == 0

    def test_number_not_in_evidence(self):
        issues = validate_numerical_claims(
            "Russia operates 75 icebreakers in the Arctic.",
            ["Russia has a large icebreaker fleet."],
        )
        assert len(issues) >= 1
        assert issues[0]["type"] == "UNVERIFIED_STATISTIC"

    def test_article_numbers_skipped(self):
        issues = validate_numerical_claims(
            "Article 234 of UNCLOS applies to ice-covered areas.",
            ["UNCLOS provisions apply."],
        )
        assert len(issues) == 0


class TestDetectTemporalHallucinations:
    def test_no_recency_language(self):
        issues = detect_temporal_hallucinations(
            "Russia operated icebreakers in 2020.",
            ["Fleet data from 2020."],
        )
        assert len(issues) == 0

    def test_recency_with_old_evidence(self):
        issues = detect_temporal_hallucinations(
            "Russia currently operates a large fleet.",
            ["Fleet statistics from 2018 show capabilities."],
        )
        assert len(issues) >= 1
        assert issues[0]["type"] == "TEMPORAL_MISMATCH"

    def test_recency_with_recent_evidence(self):
        from datetime import datetime

        current_year = datetime.now().year
        issues = detect_temporal_hallucinations(
            "Russia currently operates a large fleet.",
            [f"Fleet statistics from {current_year} show capabilities."],
        )
        assert len(issues) == 0


class TestCorrectUnsupportedFindings:
    def test_retags_unsupported(self):
        report = {
            "bluf": "Short BLUF sentence here.",
            "key_findings": [
                "[LAW] This finding is not supported by evidence.",
                "[FACT] This finding is supported.",
            ],
            "legal_caveats": [],
        }
        audit_result = {
            "claim_verdicts": [
                {"claim_index": 0, "verdict": "SUPPORTED", "reason": "ok"},  # BLUF
                {"claim_index": 1, "verdict": "NOT_SUPPORTED", "reason": "no evidence"},
                {"claim_index": 2, "verdict": "SUPPORTED", "reason": "ok"},
            ],
        }
        result = correct_unsupported_findings(
            report, audit_result, original_bluf_sentence_count=1
        )
        assert result["findings_corrected"] == 1
        assert report["key_findings"][0].startswith("[GAP]")

    def test_no_corrections_when_all_supported(self):
        report = {
            "bluf": "BLUF here.",
            "key_findings": ["[FACT] Supported finding."],
            "legal_caveats": [],
        }
        audit_result = {
            "claim_verdicts": [
                {"claim_index": 0, "verdict": "SUPPORTED", "reason": "ok"},
                {"claim_index": 1, "verdict": "SUPPORTED", "reason": "ok"},
            ],
        }
        result = correct_unsupported_findings(
            report, audit_result, original_bluf_sentence_count=1
        )
        assert result["findings_corrected"] == 0

    def test_skips_unreliable_audit(self):
        report = {
            "bluf": "BLUF here.",
            "key_findings": ["[LAW] Finding should remain unchanged."],
            "legal_caveats": [],
        }
        audit_result = {
            "audit_reliable": False,
            "claim_verdicts": [
                {"claim_index": 1, "verdict": "NOT_SUPPORTED", "reason": "bad audit"}
            ],
        }
        result = correct_unsupported_findings(
            report, audit_result, original_bluf_sentence_count=1
        )
        assert result["findings_corrected"] == 0
        assert report["key_findings"][0].startswith("[LAW]")
        assert report["legal_caveats"] == []


@pytest.mark.asyncio
async def test_audit_claims_malformed_json_marks_audit_unavailable(monkeypatch):
    from app.evidence import EvidencePack, Source, Chunk
    from app.llm import claim_audit

    async def _fake_llm_call_with_retry(_callable):
        return object()

    monkeypatch.setattr(claim_audit, "get_openai_client", lambda _key: object())
    monkeypatch.setattr(claim_audit, "llm_call_with_retry", _fake_llm_call_with_retry)
    monkeypatch.setattr(
        claim_audit, "record_usage", lambda _resp, _model, stage="": None
    )
    monkeypatch.setattr(claim_audit, "extract_response_text", lambda _resp: "{bad json")

    pack = EvidencePack(
        sources=[
            Source(
                source_id="src-001",
                title="UNCLOS",
                canonical_url="https://example.com/unclos",
                tier="curated",
                source_perspective="official_primary",
            )
        ],
        chunks=[
            Chunk(
                source_id="src-001",
                chunk_id="chk-001",
                text="Article 234 addresses ice-covered areas in the exclusive economic zone.",
                location={"type": "html"},
            )
        ],
        diagnostics={},
    )
    report = {
        "bluf": "UNCLOS Article 234 governs navigation in ice-covered areas.",
        "key_findings": [],
    }

    result = await claim_audit.audit_claims("test-key", report, pack)

    assert result["claim_verdicts"] == []
    assert result["any_unsupported_bluf"] is False
    assert result["audit_reliable"] is False
    assert result["audit_error"] == "malformed_json"
    assert result["audit_summary"] == "audit unavailable (malformed audit response)"
    assert isinstance(result["numerical_issues"], list)
    assert isinstance(result["temporal_issues"], list)


class TestClaimSection:
    def test_bluf_section(self):
        # Sentences must be >20 chars to count as BLUF claims
        report = {
            "bluf": "Russia controls the Northern Sea Route passage. US vessels must comply with UNCLOS requirements.",
            "key_findings": ["Finding one.", "Finding two."],
        }
        assert _claim_section(0, report) == "bluf"
        assert _claim_section(1, report) == "bluf"

    def test_key_finding_section(self):
        report = {
            "bluf": "Russia controls the Northern Sea Route passage.",
            "key_findings": [
                "Finding text that is long enough to pass the filter threshold for atomization."
            ],
        }
        assert _claim_section(1, report) == "key_finding"


class TestBuildGroundingsFromStructuredFindings:
    def test_gap_finding_produces_no_evidence(self):
        from app.evidence import EvidenceBundle

        bundle = EvidenceBundle(assertions=[], gap_topics=[], diagnostics={})
        report = {
            "structured_findings": [
                {
                    "claim_id": "sf_0",
                    "claim_text": "gap claim",
                    "draft_label": "GAP",
                    "evidence_ids": [],
                },
            ],
        }
        groundings = build_groundings_from_structured_findings(report, bundle)
        assert len(groundings) == 1
        assert groundings[0].support_type == "NO_EVIDENCE"

    def test_finding_with_valid_assertion(self):
        from app.evidence import EvidenceBundle, EvidenceAssertion

        ea = EvidenceAssertion(
            assertion_id="ea_0",
            assertion_text="test assertion",
            assertion_mode="inference",
            evidence_spans=[
                {"source_id": "C001", "chunk_id": "C001_0", "text": "span text"}
            ],
            best_authority_sub_tier="2",
            authority_mix={"2": 1},
            support_type="direct",
            confidence=0.8,
            raw_confidence=0.8,
            topic_cluster="test",
        )
        bundle = EvidenceBundle(assertions=[ea], gap_topics=[], diagnostics={})
        report = {
            "structured_findings": [
                {
                    "claim_id": "sf_0",
                    "claim_text": "test claim",
                    "draft_label": "FACT",
                    "evidence_ids": ["ea_0"],
                },
            ],
        }
        groundings = build_groundings_from_structured_findings(report, bundle)
        assert len(groundings) == 1
        assert groundings[0].support_type == "SUPPORTS"
        assert groundings[0].source_id == "C001"
