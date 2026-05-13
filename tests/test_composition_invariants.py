"""Report composition structural invariants.

Tests contracts of the composition and claim audit subsystems:
- Claim extraction caps at 15
- Claims have non-empty text
- Numerical validation skips article references
- Temporal hallucination detection flags old evidence with recency language
- Finding label tags are valid
- Verdict set is documented
"""

import pytest
from app.llm.claim_audit import (
    _extract_claims,
    apply_bluf_rewrite,
    deterministic_bluf_rewrite,
    validate_numerical_claims,
    detect_temporal_hallucinations,
)


# ── Claim extraction invariants ─────────────────────────────────


class TestClaimExtraction:
    """Claims extracted from a report must follow the documented rules."""

    def _make_report(
        self, bluf="", key_findings=None, recommended_actions=None, authorities=None
    ):
        return {
            "bluf": bluf,
            "key_findings": key_findings or [],
            "recommended_actions": recommended_actions or [],
            "authorities_and_constraints": authorities or [],
        }

    def test_claims_capped_at_15(self):
        """Claim extraction must not exceed 15 claims."""
        report = self._make_report(
            bluf="Arctic sovereignty is contested. Multiple nations assert overlapping claims. Treaties are disputed.",
            key_findings=[
                f"[FACT] Finding number {i} about Arctic policy and law."
                for i in range(25)
            ],
            recommended_actions=[
                {
                    "action": f"Action {i}",
                    "legal_basis": f"Legal basis {i} regarding Arctic operations and policy.",
                }
                for i in range(10)
            ],
        )
        claims = _extract_claims(report)
        assert len(claims) <= 15, f"Extracted {len(claims)} claims, expected <= 15"

    def test_claims_are_strings(self):
        """Each extracted claim must be a string."""
        report = self._make_report(
            bluf="Arctic territorial waters are disputed under UNCLOS.",
            key_findings=["[LAW] UNCLOS Article 76 governs continental shelf claims."],
        )
        claims = _extract_claims(report)
        for claim in claims:
            assert isinstance(claim, str)
            assert len(claim) > 0

    def test_short_sentences_filtered(self):
        """Sentences <= 20 chars should be excluded."""
        report = self._make_report(
            bluf="Short. This is a sufficiently long sentence about Arctic policy.",
        )
        claims = _extract_claims(report)
        for claim in claims:
            assert len(claim) > 20

    def test_empty_report_zero_claims(self):
        report = self._make_report()
        claims = _extract_claims(report)
        assert len(claims) == 0

    def test_dict_findings_extracted(self):
        """key_findings can be dicts with 'finding' or 'description' keys."""
        report = self._make_report(
            key_findings=[
                {
                    "finding": "Russia maintains Arctic military bases for sovereignty enforcement."
                },
                {"description": "UNCLOS Article 234 governs ice-covered waters."},
            ],
        )
        claims = _extract_claims(report)
        assert len(claims) >= 2

    def test_authority_claims_not_extracted(self):
        """Authority descriptions are NOT extracted — they're operational guidance, not evidence claims."""
        report = self._make_report(
            authorities=[
                {
                    "authority": "UNCLOS Article 76 on continental shelf extension",
                    "applies_because": "The Arctic continental shelf extends beyond 200 nautical miles.",
                }
            ],
        )
        claims = _extract_claims(report)
        # Authorities are excluded from grounding — they describe legal framework, not evidence-backed assertions
        assert len(claims) == 0


class TestDeterministicBlufRewrite:
    """BLUF fallback repair should remove unsupported sentences deterministically."""

    def test_rewrite_drops_not_supported_bluf_sentences(self):
        report = {
            "bluf": (
                "Russia imposed a bond on LNG carriers. "
                "The bond is definitively lawful under UNCLOS. "
                "China says the measure restricts navigation."
            )
        }
        audit_result = {
            "claim_verdicts": [
                {"claim_index": 0, "verdict": "SUPPORTED", "reason": ""},
                {
                    "claim_index": 1,
                    "verdict": "NOT_SUPPORTED",
                    "reason": "No cited authority supports that legal conclusion.",
                },
                {"claim_index": 2, "verdict": "PARTIAL", "reason": ""},
            ]
        }

        rewrite = deterministic_bluf_rewrite(report, audit_result)

        assert "Russia imposed a bond on LNG carriers." in rewrite["bluf_rewritten"]
        assert (
            "China says the measure restricts navigation." in rewrite["bluf_rewritten"]
        )
        assert "definitively lawful under UNCLOS" not in rewrite["bluf_rewritten"]
        assert len(rewrite["evidence_gaps"]) == 1
        assert "definitively lawful under UNCLOS" in rewrite["evidence_gaps"][0]

    def test_apply_rewrite_clears_unsupported_flag(self):
        report = {
            "bluf": "Original BLUF sentence.",
            "legal_caveats": ["Existing caveat."],
        }
        audit_result = {"any_unsupported_bluf": True}
        rewrite = {
            "bluf_rewritten": "Rewritten BLUF sentence.",
            "evidence_gaps": ["Missing support for the original legal claim."],
        }

        gap_count = apply_bluf_rewrite(report, audit_result, rewrite)

        assert gap_count == 1
        assert report["bluf_original"] == "Original BLUF sentence."
        assert report["bluf"] == "Rewritten BLUF sentence."
        # Gaps now route to structured_gaps only, not legal_caveats
        assert len(report["legal_caveats"]) == 1
        assert report["legal_caveats"][0] == "Existing caveat."
        assert audit_result["any_unsupported_bluf"] is False


# ── Numerical validation invariants ─────────────────────────────


class TestNumericalValidation:
    """Numerical claim detection must flag unverified statistics."""

    def test_article_numbers_not_flagged(self):
        """Legal article references (Article 76, Article 234) should not be flagged."""
        issues = validate_numerical_claims(
            "Under Article 76 of UNCLOS, the continental shelf extends to 200 nautical miles.",
            [
                "Article 76 of UNCLOS defines continental shelf boundaries up to 200 nautical miles."
            ],
        )
        # Article references should be skipped by the _SKIP_NUMERICAL_CONTEXTS regex
        article_flagged = [i for i in issues if "76" in i.get("number", "")]
        assert len(article_flagged) == 0, (
            "Article 76 should not be flagged as unverified"
        )

    def test_unsupported_statistic_flagged(self):
        """A specific number not found in evidence should be flagged."""
        issues = validate_numerical_claims(
            "Russia has deployed 47 icebreakers to the Arctic region.",
            ["Russia maintains a fleet of icebreakers for Arctic operations."],
        )
        flagged_numbers = [i["number"] for i in issues]
        assert "47" in flagged_numbers, "47 should be flagged as unverified"

    def test_supported_statistic_not_flagged(self):
        """Numbers present in evidence should not be flagged."""
        issues = validate_numerical_claims(
            "Russia has deployed 47 icebreakers to the Arctic.",
            ["Russia has 47 operational icebreakers in the Arctic fleet."],
        )
        flagged_numbers = [i["number"] for i in issues]
        assert "47" not in flagged_numbers

    def test_returns_list(self):
        """Should always return a list."""
        result = validate_numerical_claims("No numbers here.", ["No numbers."])
        assert isinstance(result, list)


# ── Temporal hallucination invariants ───────────────────────────


class TestTemporalHallucination:
    """Recency language with old evidence should be flagged."""

    def test_old_evidence_with_recency_flagged(self):
        """'Currently' + old evidence (>2 years) should produce TEMPORAL_MISMATCH."""
        issues = detect_temporal_hallucinations(
            "Russia currently maintains military bases in the Arctic.",
            ["In 2020, Russia operated Arctic military installations."],
        )
        temporal_issues = [i for i in issues if i.get("type") == "TEMPORAL_MISMATCH"]
        assert len(temporal_issues) >= 1

    def test_recent_evidence_not_flagged(self):
        """Recent evidence should not produce temporal mismatch issues."""
        issues = detect_temporal_hallucinations(
            "Russia currently maintains military bases in the Arctic.",
            ["In 2026, Russia continues Arctic military base operations."],
        )
        temporal_issues = [i for i in issues if i.get("type") == "TEMPORAL_MISMATCH"]
        assert len(temporal_issues) == 0

    def test_no_recency_language_not_flagged(self):
        """Without recency language, no temporal mismatch from recency check."""
        issues = detect_temporal_hallucinations(
            "Russia maintained Arctic military bases in 2020.",
            ["In 2020, Russia operated Arctic military installations."],
        )
        temporal_issues = [i for i in issues if i.get("type") == "TEMPORAL_MISMATCH"]
        assert len(temporal_issues) == 0

    def test_returns_list(self):
        """Should always return a list."""
        result = detect_temporal_hallucinations("No recency.", ["Some evidence."])
        assert isinstance(result, list)


# ── Finding label invariants ────────────────────────────────────


class TestFindingLabels:
    """Key findings must use valid label tags."""

    VALID_TAGS = {"[LAW]", "[POLICY]", "[FACT]", "[INFERENCE]", "[GAP]"}

    @pytest.mark.parametrize(
        "tag", ["[LAW]", "[POLICY]", "[FACT]", "[INFERENCE]", "[GAP]"]
    )
    def test_valid_tags_recognized(self, tag):
        """Each valid tag should be a recognized prefix."""
        finding = f"{tag} This is a test finding about Arctic law."
        found_tag = None
        for t in self.VALID_TAGS:
            if finding.startswith(t):
                found_tag = t
                break
        assert found_tag == tag


# ── Verdict set invariant ───────────────────────────────────────


class TestVerdictSet:
    """Claim audit verdicts must be from the allowed set."""

    ALLOWED_VERDICTS = {"SUPPORTED", "PARTIAL", "NOT_SUPPORTED"}

    def test_verdict_values_documented(self):
        """The allowed verdict values should cover all outcomes."""
        assert len(self.ALLOWED_VERDICTS) == 3
        assert "SUPPORTED" in self.ALLOWED_VERDICTS
        assert "NOT_SUPPORTED" in self.ALLOWED_VERDICTS
