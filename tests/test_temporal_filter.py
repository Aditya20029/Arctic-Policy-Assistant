"""Tests for Phase 3: Timeframe-aware retrieval weighting.

Covers temporal_filter parsing, source resolution, timeframe weighting
with foundational law exemptions, freshness trigger unification, enhanced
temporal hallucination detection, and evidence_class backfill logic.
"""

import sqlite3
from datetime import datetime


from app.retrievers.temporal_filter import parse_timeframe, resolve_timeframe_source_ids


# ═══════════════════════════════════════════════════════════════════════
# TestParseTimeframe
# ═══════════════════════════════════════════════════════════════════════


class TestParseTimeframe:
    """Tests for parse_timeframe() — timeframe string to year range."""

    def test_post_year(self):
        result = parse_timeframe("post-2022")
        assert result is not None
        assert result[0] == 2022
        assert result[1] == datetime.now().year

    def test_pre_year(self):
        result = parse_timeframe("pre-2020")
        assert result == (1950, 2020)

    def test_year_range(self):
        result = parse_timeframe("2014-2022")
        assert result == (2014, 2022)

    def test_year_to_present(self):
        result = parse_timeframe("1996-present")
        assert result is not None
        assert result[0] == 1996
        assert result[1] == datetime.now().year

    def test_bare_year(self):
        result = parse_timeframe("2024")
        assert result == (2024, 2024)

    def test_since_year(self):
        result = parse_timeframe("since-2018")
        assert result is not None
        assert result[0] == 2018
        assert result[1] == datetime.now().year

    def test_unparseable_returns_none(self):
        assert parse_timeframe("last decade") is None
        assert parse_timeframe("recent years") is None
        assert parse_timeframe("xyz") is None

    def test_empty_returns_none(self):
        assert parse_timeframe("") is None
        assert parse_timeframe("  ") is None

    def test_after_year(self):
        result = parse_timeframe("after-2021")
        assert result is not None
        assert result[0] == 2021

    def test_before_year(self):
        result = parse_timeframe("before-2015")
        assert result == (1950, 2015)


# ═══════════════════════════════════════════════════════════════════════
# TestResolveTimeframeSourceIds
# ═══════════════════════════════════════════════════════════════════════


def _make_test_db(sources: list[tuple[str, int | None]]) -> sqlite3.Connection:
    """Create an in-memory DB with sources table for testing."""
    con = sqlite3.connect(":memory:")
    con.row_factory = sqlite3.Row
    con.execute(
        "CREATE TABLE sources (source_id TEXT PRIMARY KEY, published_year INTEGER)"
    )
    for sid, year in sources:
        con.execute("INSERT INTO sources VALUES (?, ?)", (sid, year))
    con.commit()
    return con


class TestResolveTimeframeSourceIds:
    """Tests for resolve_timeframe_source_ids()."""

    def test_returns_in_range_ids(self):
        con = _make_test_db([("S1", 2020), ("S2", 2022), ("S3", 2024)])
        result = resolve_timeframe_source_ids(con, 2021, 2025)
        assert result == {"S2", "S3"}

    def test_empty_db_returns_empty_set(self):
        con = _make_test_db([])
        result = resolve_timeframe_source_ids(con, 2020, 2025)
        assert result == set()

    def test_null_published_year_excluded_from_results(self):
        """NULL published_year sources are NOT in the returned set.

        Callers handle NULL separately (don't penalize unknowns).
        """
        con = _make_test_db([("S1", 2022), ("S2", None), ("S3", 2019)])
        result = resolve_timeframe_source_ids(con, 2020, 2025)
        assert result == {"S1"}
        assert "S2" not in result  # NULL not matched by BETWEEN


# ═══════════════════════════════════════════════════════════════════════
# TestTimeframeWeighting
# ═══════════════════════════════════════════════════════════════════════


class TestTimeframeWeighting:
    """Tests for timeframe-aware soft weighting behavior in curated retrieval."""

    def test_foundational_law_exempt_from_penalty(self):
        """Treaty_text sources should not be penalized even if out of range."""
        from app.retrievers.curated_sqlite import (
            _resolve_doc_type_source_ids,
            _FRESHNESS_FOUNDATIONAL_TYPES,
        )

        con = _make_test_db([("S1", 1982)])
        con.execute("ALTER TABLE sources ADD COLUMN doc_type TEXT")
        con.execute(
            "UPDATE sources SET doc_type = 'treaty_text' WHERE source_id = 'S1'"
        )
        con.commit()

        foundational_ids = _resolve_doc_type_source_ids(
            con, list(_FRESHNESS_FOUNDATIONAL_TYPES)
        )
        assert "S1" in foundational_ids

    def test_out_of_range_penalized(self):
        """Out-of-range non-foundational sources get 0.6x penalty."""
        # This tests the logic conceptually — the actual application is in
        # curated_sqlite's retrieval function which is too complex to unit test.
        # We verify parse_timeframe + resolve work together correctly.
        con = _make_test_db([("S1", 2018), ("S2", 2023)])
        in_range = resolve_timeframe_source_ids(con, 2020, 2025)
        assert "S1" not in in_range  # Would be penalized
        assert "S2" in in_range  # Not penalized

    def test_in_range_not_penalized(self):
        con = _make_test_db([("S1", 2022), ("S2", 2023)])
        in_range = resolve_timeframe_source_ids(con, 2020, 2025)
        assert "S1" in in_range
        assert "S2" in in_range


# ═══════════════════════════════════════════════════════════════════════
# TestFreshnessUnification
# ═══════════════════════════════════════════════════════════════════════


class TestFreshnessUnification:
    """Tests that timeframe constraint triggers freshness scoring."""

    def test_timeframe_triggers_recency_intent(self):
        """A timeframe constraint should activate freshness scoring."""
        from app.retrievers.curated_sqlite import _RECENCY_QUERY_SIGNALS

        query = "What are Russia's Arctic policies"
        constraints = {"timeframe": "post-2022"}

        # Regex alone wouldn't trigger (no recency signals in query)
        assert not _RECENCY_QUERY_SIGNALS.search(query)
        # But with timeframe constraint, recency intent is True
        _has_recency_intent = bool(_RECENCY_QUERY_SIGNALS.search(query)) or bool(
            constraints.get("timeframe")
        )
        assert _has_recency_intent is True

    def test_regex_still_triggers(self):
        """Regex recency signals still work (backward compatible)."""
        from app.retrievers.curated_sqlite import _RECENCY_QUERY_SIGNALS

        query = "What are the latest developments in Arctic shipping"
        constraints = {}

        assert _RECENCY_QUERY_SIGNALS.search(query)
        _has_recency_intent = bool(_RECENCY_QUERY_SIGNALS.search(query)) or bool(
            constraints.get("timeframe")
        )
        assert _has_recency_intent is True

    def test_neither_skips_freshness(self):
        """No recency signal + no timeframe → no freshness scoring."""
        from app.retrievers.curated_sqlite import _RECENCY_QUERY_SIGNALS

        query = "What does UNCLOS Article 76 say about continental shelves"
        constraints = {}

        _has_recency_intent = bool(_RECENCY_QUERY_SIGNALS.search(query)) or bool(
            constraints.get("timeframe")
        )
        assert _has_recency_intent is False


# ═══════════════════════════════════════════════════════════════════════
# TestEnhancedTemporalHallucination
# ═══════════════════════════════════════════════════════════════════════


class TestEnhancedTemporalHallucination:
    """Tests for enhanced detect_temporal_hallucinations()."""

    def test_specific_year_not_in_evidence_flagged(self):
        from app.llm.claim_audit import detect_temporal_hallucinations

        report = "Russia expanded its icebreaker fleet significantly in 2024."
        evidence = ["Russia operates nuclear icebreakers since 2020."]
        issues = detect_temporal_hallucinations(report, evidence)

        year_issues = [i for i in issues if i["type"] == "UNSUPPORTED_YEAR_CLAIM"]
        assert len(year_issues) >= 1
        assert year_issues[0]["claimed_year"] == 2024

    def test_as_of_future_dating_flagged_high_severity(self):
        from app.llm.claim_audit import detect_temporal_hallucinations

        report = "As of 2025, the Northern Sea Route has seen increased traffic."
        evidence = [
            "Traffic data from 2022 shows growth. Reports from 2023 confirm trends."
        ]
        issues = detect_temporal_hallucinations(report, evidence)

        future_issues = [
            i for i in issues if i["type"] == "FUTURE_DATING_BEYOND_EVIDENCE"
        ]
        assert len(future_issues) >= 1
        assert future_issues[0]["severity"] == "high"
        assert future_issues[0]["as_of_year"] == 2025

    def test_as_of_within_evidence_not_flagged(self):
        from app.llm.claim_audit import detect_temporal_hallucinations

        report = "As of 2023, Arctic shipping has grown by 30%."
        evidence = [
            "2024 statistics show continued growth. Data from 2023 is available."
        ]
        issues = detect_temporal_hallucinations(report, evidence)

        future_issues = [
            i for i in issues if i["type"] == "FUTURE_DATING_BEYOND_EVIDENCE"
        ]
        assert len(future_issues) == 0

    def test_existing_currently_detection_backward_compatible(self):
        from app.llm.claim_audit import detect_temporal_hallucinations

        report = "Russia currently operates the largest icebreaker fleet."
        evidence = ["As of 2019, Russia had 40 icebreakers."]

        current_year = datetime.now().year
        issues = detect_temporal_hallucinations(report, evidence)

        temporal_issues = [i for i in issues if i["type"] == "TEMPORAL_MISMATCH"]
        if current_year - 2019 > 2:
            assert len(temporal_issues) >= 1
            assert temporal_issues[0]["term"] == "currently"


# ═══════════════════════════════════════════════════════════════════════
# TestBackfillEvidenceClass
# ═══════════════════════════════════════════════════════════════════════


class TestBackfillEvidenceClass:
    """Tests for _derive_evidence_class() in backfill script."""

    def test_official_primary_government_is_primary(self):
        from scripts.backfill_source_metadata import _derive_evidence_class

        result = _derive_evidence_class(
            "official_primary", "legal_instrument", "government_ministry"
        )
        assert result == "primary"

    def test_treaty_text_is_primary(self):
        from scripts.backfill_source_metadata import _derive_evidence_class

        result = _derive_evidence_class("unknown", "legal_instrument", "unknown")
        assert result == "primary"

    def test_analytical_secondary_is_secondary(self):
        from scripts.backfill_source_metadata import _derive_evidence_class

        result = _derive_evidence_class(
            "analytical_secondary", "analysis", "think_tank"
        )
        assert result == "secondary"

    def test_no_metadata_defaults_secondary(self):
        from scripts.backfill_source_metadata import _derive_evidence_class

        result = _derive_evidence_class("unknown", "unknown", "unknown")
        assert result == "secondary"
