"""Tests for confidence_labels.py — real corroboration + real freshness drivers."""

from __future__ import annotations

from datetime import datetime


from app.analysis.confidence_labels import (
    _classify_freshness_single,
    _compute_freshness,
    compute_trust_summary,
    confidence_drivers,
    confidence_label,
    enrich_assessments_with_labels,
    evidence_strength,
)


# ── confidence_label / evidence_strength basic ─────────────────────


class TestConfidenceLabel:
    def test_high(self):
        assert confidence_label(0.85) == "High"

    def test_medium(self):
        assert confidence_label(0.60) == "Medium"

    def test_low(self):
        assert confidence_label(0.40) == "Low"

    def test_boundary_high(self):
        assert confidence_label(0.80) == "High"

    def test_boundary_medium(self):
        assert confidence_label(0.55) == "Medium"

    def test_zero(self):
        assert confidence_label(0.0) == "Low"


class TestEvidenceStrength:
    def test_strong(self):
        assert evidence_strength(0.90) == "Strong"

    def test_mixed(self):
        assert evidence_strength(0.65) == "Mixed"

    def test_weak(self):
        assert evidence_strength(0.30) == "Weak"


# ── _classify_freshness_single ──────────────────────────────────────


class TestClassifyFreshnessSingle:
    def test_fresh_recent_date(self):
        now = datetime(2026, 3, 4)
        assert _classify_freshness_single("2025-09-15", now) == "Fresh"

    def test_aging_two_years(self):
        now = datetime(2026, 3, 4)
        assert _classify_freshness_single("2024-01-01", now) == "Aging"

    def test_stale_five_years(self):
        now = datetime(2026, 3, 4)
        assert _classify_freshness_single("2021-01-01", now) == "Stale"

    def test_iso_format(self):
        now = datetime(2026, 3, 4)
        assert _classify_freshness_single("2025-12-01T10:30:00", now) == "Fresh"

    def test_year_only(self):
        now = datetime(2026, 3, 4)
        # "2026" → Jan 1 2026 → ~63 days old → Fresh
        assert _classify_freshness_single("2026", now) == "Fresh"

    def test_unparseable_returns_aging(self):
        assert _classify_freshness_single("unknown-date") == "Aging"

    def test_future_date_is_fresh(self):
        now = datetime(2026, 3, 4)
        assert _classify_freshness_single("2027-01-01", now) == "Fresh"


# ── _compute_freshness ──────────────────────────────────────────────


class TestComputeFreshness:
    NOW = datetime(2026, 3, 4)

    def test_no_dates_returns_aging(self):
        assert _compute_freshness(["C001"], None, self.NOW) == "Aging"

    def test_no_citations_returns_aging(self):
        assert _compute_freshness([], {"C001": "2026-01-01"}, self.NOW) == "Aging"

    def test_single_fresh_source(self):
        dates = {"C001": "2025-09-01"}
        assert _compute_freshness(["C001"], dates, self.NOW) == "Fresh"

    def test_single_stale_source(self):
        dates = {"C001": "2018-01-01"}
        assert _compute_freshness(["C001"], dates, self.NOW) == "Stale"

    def test_best_of_wins(self):
        """If one source is fresh and another stale, best-of → Fresh."""
        dates = {"C001": "2018-01-01", "C002": "2025-12-01"}
        assert _compute_freshness(["C001", "C002"], dates, self.NOW) == "Fresh"

    def test_all_stale(self):
        dates = {"C001": "2015-01-01", "C002": "2016-01-01"}
        assert _compute_freshness(["C001", "C002"], dates, self.NOW) == "Stale"

    def test_citation_not_in_dates_returns_aging(self):
        """Citation refers to source not in dates map → conservative Aging."""
        dates = {"C999": "2025-01-01"}
        assert _compute_freshness(["C001"], dates, self.NOW) == "Aging"


# ── confidence_drivers (agreement / corroboration) ──────────────────


class TestCorroboration:
    """Verify the agreement signal uses real corroboration, not citation count."""

    TIERS = {"C001": 1, "C002": 2, "C003": 3, "C004": 3}

    def test_high_two_sources_with_authority(self):
        """≥2 unique sources AND tier 1/2 → High."""
        a = {"confidence": 0.8, "citations": ["C001", "C003"]}
        d = confidence_drivers(a, self.TIERS)
        assert d["agreement"] == "High"

    def test_medium_two_sources_no_authority(self):
        """≥2 unique sources but no tier 1/2 → Medium."""
        a = {"confidence": 0.8, "citations": ["C003", "C004"]}
        d = confidence_drivers(a, self.TIERS)
        assert d["agreement"] == "Medium"

    def test_medium_single_source_with_authority(self):
        """1 source with tier 1/2 → Medium."""
        a = {"confidence": 0.8, "citations": ["C001"]}
        d = confidence_drivers(a, self.TIERS)
        assert d["agreement"] == "Medium"

    def test_low_single_tier3(self):
        """Single tier 3 source → Low."""
        a = {"confidence": 0.8, "citations": ["C003"]}
        d = confidence_drivers(a, self.TIERS)
        assert d["agreement"] == "Low"

    def test_low_no_citations(self):
        """No citations at all → Low."""
        a = {"confidence": 0.8, "citations": []}
        d = confidence_drivers(a, self.TIERS)
        assert d["agreement"] == "Low"

    def test_duplicate_citation_same_source_is_not_corroboration(self):
        """Same source cited twice should NOT count as 2 unique sources."""
        a = {"confidence": 0.8, "citations": ["C003", "C003"]}
        d = confidence_drivers(a, self.TIERS)
        # 1 unique source, tier 3 → Low
        assert d["agreement"] == "Low"

    def test_duplicate_citation_same_authority_source(self):
        """Same tier 1 source cited twice → 1 unique + authority → Medium, not High."""
        a = {"confidence": 0.8, "citations": ["C001", "C001"]}
        d = confidence_drivers(a, self.TIERS)
        assert d["agreement"] == "Medium"

    def test_tier_diversity_in_tooltip(self):
        """Multi-tier corroboration should show '(multi-tier)' in tooltip."""
        a = {"confidence": 0.8, "citations": ["C001", "C003"]}
        d = confidence_drivers(a, self.TIERS)
        assert "(multi-tier)" in d["tooltip"]

    def test_no_tier_diversity_in_tooltip(self):
        """Same-tier corroboration should NOT show '(multi-tier)'."""
        a = {"confidence": 0.8, "citations": ["C003", "C004"]}
        d = confidence_drivers(a, self.TIERS)
        assert "(multi-tier)" not in d["tooltip"]


# ── confidence_drivers (freshness integration) ──────────────────────


class TestFreshnessInDrivers:
    NOW = datetime(2026, 3, 4)

    def test_freshness_from_dates(self):
        dates = {"C001": "2025-12-01"}
        a = {"confidence": 0.8, "citations": ["C001"]}
        d = confidence_drivers(a, source_dates=dates)
        assert d["freshness"] == "Fresh"

    def test_freshness_stale_when_old(self):
        dates = {"C001": "2015-01-01"}
        a = {"confidence": 0.8, "citations": ["C001"]}
        d = confidence_drivers(a, source_dates=dates)
        assert d["freshness"] == "Stale"

    def test_freshness_aging_no_dates(self):
        """No source_dates → conservative Aging default."""
        a = {"confidence": 0.8, "citations": ["C001"]}
        d = confidence_drivers(a)
        assert d["freshness"] == "Aging"

    def test_freshness_in_tooltip(self):
        dates = {"C001": "2025-12-01"}
        a = {"confidence": 0.8, "citations": ["C001"]}
        d = confidence_drivers(a, source_dates=dates)
        assert "Recency: fresh" in d["tooltip"]


# ── confidence_drivers (authority + coverage unchanged) ─────────────


class TestAuthorityAndCoverage:
    TIERS = {"C001": 1, "C003": 3}

    def test_authority_true_with_tier1(self):
        a = {"confidence": 0.8, "citations": ["C001"]}
        d = confidence_drivers(a, self.TIERS)
        assert d["authority"] is True

    def test_authority_false_with_tier3_only(self):
        a = {"confidence": 0.8, "citations": ["C003"]}
        d = confidence_drivers(a, self.TIERS)
        assert d["authority"] is False

    def test_coverage_true_with_quote(self):
        a = {
            "confidence": 0.8,
            "citations": [],
            "evidence_quote": "Article 234 states...",
        }
        d = confidence_drivers(a)
        assert d["coverage"] is True

    def test_coverage_false_no_quote(self):
        a = {"confidence": 0.8, "citations": []}
        d = confidence_drivers(a)
        assert d["coverage"] is False


# ── enrich_assessments_with_labels ──────────────────────────────────


class TestEnrichAssessments:
    def test_adds_label_and_drivers(self):
        assessments = [
            {"confidence": 0.85, "citations": ["C001"], "evidence_quote": "test"}
        ]
        tiers = {"C001": 1}
        dates = {"C001": "2025-12-01"}
        result = enrich_assessments_with_labels(assessments, tiers, dates)
        assert result[0]["confidence_label"] == "High"
        assert result[0]["confidence_drivers"]["authority"] is True
        assert result[0]["confidence_drivers"]["freshness"] == "Fresh"

    def test_does_not_mutate_confidence_score(self):
        assessments = [{"confidence": 0.85, "citations": []}]
        enrich_assessments_with_labels(assessments)
        assert assessments[0]["confidence"] == 0.85

    def test_multiple_assessments(self):
        assessments = [
            {"confidence": 0.85, "citations": ["C001"]},
            {"confidence": 0.40, "citations": []},
        ]
        tiers = {"C001": 1}
        result = enrich_assessments_with_labels(assessments, tiers)
        assert result[0]["confidence_label"] == "High"
        assert result[1]["confidence_label"] == "Low"

    def test_backward_compatible_no_dates(self):
        """Calling without source_dates should still work (backward compat)."""
        assessments = [{"confidence": 0.70, "citations": ["C001"]}]
        tiers = {"C001": 2}
        result = enrich_assessments_with_labels(assessments, tiers)
        assert result[0]["confidence_drivers"]["freshness"] == "Aging"
        assert result[0]["confidence_drivers"]["agreement"] == "Medium"


# ── compute_trust_summary ────────────────────────────────────────────


def _make_enriched(
    authority: bool, agreement: str, freshness: str, coverage: bool, conf: float = 0.8
) -> dict:
    """Helper to create an assessment with pre-built confidence_drivers."""
    return {
        "confidence": conf,
        "confidence_drivers": {
            "authority": authority,
            "agreement": agreement,
            "freshness": freshness,
            "coverage": coverage,
        },
    }


class TestTrustSummary:
    def test_empty_assessments_is_weak(self):
        result = compute_trust_summary([])
        assert result["level"] == "Weak"

    def test_strong_all_good_signals(self):
        """High authority, good corroboration, fresh, covered → Strong."""
        assessments = [
            _make_enriched(True, "High", "Fresh", True),
            _make_enriched(True, "Medium", "Fresh", True),
            _make_enriched(False, "High", "Aging", True),
            _make_enriched(True, "Medium", "Fresh", False),
            _make_enriched(True, "High", "Fresh", True),
        ]
        result = compute_trust_summary(assessments)
        assert result["level"] == "Strong"

    def test_weak_no_authority_no_coverage(self):
        """No authority, no coverage → Weak."""
        assessments = [
            _make_enriched(False, "Low", "Stale", False),
            _make_enriched(False, "Low", "Aging", False),
            _make_enriched(False, "Low", "Stale", False),
        ]
        result = compute_trust_summary(assessments)
        assert result["level"] == "Weak"

    def test_mixed_partial_signals(self):
        """Some authority, some corroboration, mixed coverage → Mixed."""
        assessments = [
            _make_enriched(True, "High", "Fresh", True),
            _make_enriched(False, "Low", "Stale", False),
            _make_enriched(False, "Medium", "Aging", True),
            _make_enriched(True, "Low", "Fresh", False),
        ]
        result = compute_trust_summary(assessments)
        assert result["level"] == "Mixed"

    def test_returns_all_fields(self):
        assessments = [_make_enriched(True, "High", "Fresh", True)]
        result = compute_trust_summary(assessments)
        assert "level" in result
        assert "authority_pct" in result
        assert "corroboration" in result
        assert "freshness" in result
        assert "coverage_pct" in result
        assert "tooltip" in result

    def test_authority_pct_correct(self):
        assessments = [
            _make_enriched(True, "High", "Fresh", True),
            _make_enriched(False, "High", "Fresh", True),
        ]
        result = compute_trust_summary(assessments)
        assert result["authority_pct"] == 0.5

    def test_coverage_pct_correct(self):
        assessments = [
            _make_enriched(True, "High", "Fresh", True),
            _make_enriched(True, "High", "Fresh", False),
            _make_enriched(True, "High", "Fresh", True),
        ]
        result = compute_trust_summary(assessments)
        assert abs(result["coverage_pct"] - 0.667) < 0.01

    def test_corroboration_counts(self):
        assessments = [
            _make_enriched(True, "High", "Fresh", True),
            _make_enriched(True, "Medium", "Fresh", True),
            _make_enriched(True, "Low", "Fresh", True),
        ]
        result = compute_trust_summary(assessments)
        assert result["corroboration"] == {"High": 1, "Medium": 1, "Low": 1}

    def test_freshness_counts(self):
        assessments = [
            _make_enriched(True, "High", "Fresh", True),
            _make_enriched(True, "High", "Aging", True),
            _make_enriched(True, "High", "Stale", True),
        ]
        result = compute_trust_summary(assessments)
        assert result["freshness"] == {"Fresh": 1, "Aging": 1, "Stale": 1}

    def test_assessments_without_drivers_counted_as_low(self):
        """Assessments missing confidence_drivers → counted as Low/Aging."""
        assessments = [
            {"confidence": 0.8},  # no confidence_drivers key
            _make_enriched(True, "High", "Fresh", True),
        ]
        result = compute_trust_summary(assessments)
        assert result["corroboration"]["Low"] == 1
        assert result["freshness"]["Aging"] == 1

    def test_tooltip_has_all_four_signals(self):
        assessments = [_make_enriched(True, "High", "Fresh", True)]
        result = compute_trust_summary(assessments)
        assert "Authority" in result["tooltip"]
        assert "Corroboration" in result["tooltip"]
        assert "Freshness" in result["tooltip"]
        assert "coverage" in result["tooltip"].lower()
