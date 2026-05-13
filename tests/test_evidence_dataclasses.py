"""Tests for evidence-first dataclasses and deterministic logic in app/evidence.py."""

from app.evidence import (
    compute_eligible_labels,
    normalize_assertion_confidence,
    validate_assertion,
    _token_overlap_ratio,
    EvidenceAssertion,
    EvidenceBundle,
    StructuredFinding,
)


class TestComputeEligibleLabels:
    """Test the deterministic label eligibility function."""

    def test_law_requires_1a_direct_non_inferential(self):
        labels = compute_eligible_labels("1A", "direct", "quoted_proposition")
        assert "LAW" in labels
        assert "POLICY" in labels
        assert "FACT" in labels
        assert "INFERENCE" in labels

    def test_law_with_near_paraphrase(self):
        labels = compute_eligible_labels("1A", "direct", "near_paraphrase")
        assert "LAW" in labels

    def test_no_law_with_inference_mode(self):
        labels = compute_eligible_labels("1A", "direct", "inference")
        assert "LAW" not in labels
        assert "POLICY" in labels

    def test_no_law_with_1b(self):
        labels = compute_eligible_labels("1B", "direct", "quoted_proposition")
        assert "LAW" not in labels
        assert "POLICY" in labels

    def test_no_law_with_partial_support(self):
        labels = compute_eligible_labels("1A", "partial", "quoted_proposition")
        assert "LAW" not in labels
        assert "POLICY" in labels

    def test_tier3_only_gets_fact_and_inference(self):
        labels = compute_eligible_labels("3", "direct", "inference")
        assert "LAW" not in labels
        assert "POLICY" not in labels
        assert "FACT" in labels
        assert "INFERENCE" in labels

    def test_inferred_support_only_gets_inference(self):
        labels = compute_eligible_labels("1A", "inferred", "inference")
        assert labels == ["INFERENCE"]

    def test_tier2_partial_gets_policy_fact_inference(self):
        labels = compute_eligible_labels("2", "partial", "near_paraphrase")
        assert "LAW" not in labels
        assert "POLICY" in labels
        assert "FACT" in labels
        assert "INFERENCE" in labels


class TestNormalizeAssertionConfidence:
    """Test confidence normalization with clamping and adjustments."""

    def test_clamps_to_range(self):
        ea = EvidenceAssertion(
            assertion_id="ea_0",
            assertion_text="test",
            assertion_mode="quoted_proposition",
            evidence_spans=[],
            best_authority_sub_tier="1A",
            authority_mix={"1A": 1},
            support_type="direct",
            confidence=1.0,
            raw_confidence=1.0,
            topic_cluster="test",
        )
        result = normalize_assertion_confidence(1.0, ea)
        assert 0.05 <= result <= 0.99

    def test_low_raw_stays_low(self):
        ea = EvidenceAssertion(
            assertion_id="ea_0",
            assertion_text="test",
            assertion_mode="inference",
            evidence_spans=[],
            best_authority_sub_tier="3",
            authority_mix={"3": 1},
            support_type="inferred",
            confidence=0.1,
            raw_confidence=0.1,
            topic_cluster="test",
        )
        result = normalize_assertion_confidence(0.1, ea)
        assert result < 0.5

    def test_high_tier_gets_boost(self):
        ea_high = EvidenceAssertion(
            assertion_id="ea_0",
            assertion_text="test",
            assertion_mode="quoted_proposition",
            evidence_spans=[
                {
                    "source_id": "S001",
                    "chunk_id": "C001_0",
                    "text": "span",
                    "authority_sub_tier": "1A",
                }
            ],
            best_authority_sub_tier="1A",
            authority_mix={"1A": 1},
            support_type="direct",
            confidence=0.7,
            raw_confidence=0.7,
            topic_cluster="test",
        )
        ea_low = EvidenceAssertion(
            assertion_id="ea_1",
            assertion_text="test",
            assertion_mode="inference",
            evidence_spans=[
                {
                    "source_id": "S002",
                    "chunk_id": "C002_0",
                    "text": "span",
                    "authority_sub_tier": "3",
                }
            ],
            best_authority_sub_tier="3",
            authority_mix={"3": 1},
            support_type="inferred",
            confidence=0.7,
            raw_confidence=0.7,
            topic_cluster="test",
        )
        high_result = normalize_assertion_confidence(0.7, ea_high)
        low_result = normalize_assertion_confidence(0.7, ea_low)
        assert high_result > low_result


class TestTokenOverlapRatio:
    """Test token-level overlap for near_paraphrase strictness."""

    def test_identical_strings(self):
        ratio = _token_overlap_ratio("the quick brown fox", "the quick brown fox")
        assert ratio == 1.0

    def test_no_overlap(self):
        ratio = _token_overlap_ratio("alpha beta gamma", "delta epsilon zeta")
        assert ratio == 0.0

    def test_partial_overlap(self):
        ratio = _token_overlap_ratio("the quick brown fox", "the slow brown fox")
        assert 0.0 < ratio < 1.0

    def test_empty_strings(self):
        ratio = _token_overlap_ratio("", "")
        assert ratio == 0.0

    def test_one_empty(self):
        ratio = _token_overlap_ratio("hello world", "")
        assert ratio == 0.0


class TestValidateAssertion:
    """Test pre-composition assertion validation."""

    def test_near_paraphrase_demotion_on_low_overlap(self):
        ea = EvidenceAssertion(
            assertion_id="ea_0",
            assertion_text="apples bananas cherries dragonfruit elderberry",
            assertion_mode="near_paraphrase",
            evidence_spans=[
                {
                    "text": "zebras yaks wolves vultures unicorns",
                    "authority_sub_tier": "1A",
                }
            ],
            best_authority_sub_tier="1A",
            authority_mix={"1A": 1},
            support_type="direct",
            confidence=0.8,
            raw_confidence=0.8,
            topic_cluster="test",
        )
        corrections = validate_assertion(ea)
        # Should demote due to zero token overlap
        assert ea.assertion_mode == "inference"
        assert len(corrections) > 0

    def test_valid_quoted_proposition_no_corrections(self):
        text = "vessels shall comply with notification requirements"
        ea = EvidenceAssertion(
            assertion_id="ea_0",
            assertion_text=text,
            assertion_mode="quoted_proposition",
            evidence_spans=[{"text": text, "authority_sub_tier": "1A"}],
            best_authority_sub_tier="1A",
            authority_mix={"1A": 1},
            support_type="direct",
            confidence=0.9,
            raw_confidence=0.9,
            topic_cluster="test",
        )
        validate_assertion(ea)
        # Exact match should pass
        assert ea.assertion_mode == "quoted_proposition"


class TestEvidenceBundle:
    """Test EvidenceBundle container methods."""

    def _make_bundle(self):
        assertions = [
            EvidenceAssertion(
                assertion_id=f"ea_{i}",
                assertion_text=f"assertion {i}",
                assertion_mode="inference",
                evidence_spans=[],
                best_authority_sub_tier="3",
                authority_mix={"3": 1},
                support_type="direct",
                confidence=0.5,
                raw_confidence=0.5,
                topic_cluster="test",
            )
            for i in range(3)
        ]
        return EvidenceBundle(
            assertions=assertions, gap_topics=["missing_topic"], diagnostics={}
        )

    def test_assertion_by_id_found(self):
        bundle = self._make_bundle()
        assert bundle.assertion_by_id("ea_1") is not None
        assert bundle.assertion_by_id("ea_1").assertion_text == "assertion 1"

    def test_assertion_by_id_not_found(self):
        bundle = self._make_bundle()
        assert bundle.assertion_by_id("ea_999") is None

    def test_recompute_all_labels(self):
        bundle = self._make_bundle()
        bundle.recompute_all_labels()
        for ea in bundle.assertions:
            assert hasattr(ea, "eligible_labels")

    def test_to_dict(self):
        bundle = self._make_bundle()
        d = bundle.to_dict()
        assert "assertions" in d
        assert "gap_topics" in d
        assert len(d["assertions"]) == 3


class TestStructuredFinding:
    """Test StructuredFinding utility methods."""

    def test_derive_authority_requirement_legal(self):
        req = StructuredFinding.derive_authority_requirement("law")
        assert req == "binding_required"

    def test_derive_authority_requirement_policy(self):
        req = StructuredFinding.derive_authority_requirement("policy")
        assert req == "official_required"

    def test_derive_authority_requirement_operational(self):
        req = StructuredFinding.derive_authority_requirement("operational")
        assert req == "any_supported"

    def test_derive_authority_requirement_risk(self):
        req = StructuredFinding.derive_authority_requirement("risk")
        assert req == "any_supported"
