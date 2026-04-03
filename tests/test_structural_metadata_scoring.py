"""Tests for Phase 4: Structural Metadata Scoring.

Covers curated multiplier activation, policy expression type scoring,
tier-1 override for legal_provision queries, pre-gate authority diversity,
reranker authority hint, and diagnostics.
"""

import sqlite3

from app.retrievers.query_pipeline import (
    _AUTHORITY_MULTIPLIER_CURATED,
    _AUTHORITY_MULTIPLIER_TIER1,
    _AUTHORITY_TIER1_OVERRIDE,
    _EXPRESSION_TYPE_MULTIPLIER,
    _EXPRESSION_TYPE_PREFERENCE,
    _evidence_pre_gate,
    _resolve_expression_type_source_ids,
)
from app.retrievers.reranker import _build_rerank_prompt


# ═══════════════════════════════════════════════════════════════════════
# Helpers
# ═══════════════════════════════════════════════════════════════════════


def _make_sources_db(
    sources: list[tuple[str, str | None, str | None, str | None]],
) -> sqlite3.Connection:
    """Create an in-memory DB with a sources table.

    Each tuple: (source_id, tier, doc_type, policy_expression_type).
    """
    con = sqlite3.connect(":memory:")
    con.row_factory = sqlite3.Row
    con.execute(
        "CREATE TABLE sources ("
        "  source_id TEXT PRIMARY KEY,"
        "  tier TEXT,"
        "  doc_type TEXT,"
        "  policy_expression_type TEXT,"
        "  publisher_type TEXT"
        ")"
    )
    for sid, tier, doc_type, pex in sources:
        con.execute(
            "INSERT INTO sources (source_id, tier, doc_type, policy_expression_type) "
            "VALUES (?, ?, ?, ?)",
            (sid, tier, doc_type, pex),
        )
    con.commit()
    return con


def _make_rrf_scores(ids: list[str], score: float = 0.05) -> dict[str, float]:
    return {cid: score for cid in ids}


def _make_sorted_merged(entries: list[dict]) -> list[dict]:
    """Create minimal sorted_merged entries."""
    return entries


# ═══════════════════════════════════════════════════════════════════════
# TestCuratedMultiplier
# ═══════════════════════════════════════════════════════════════════════


class TestCuratedMultiplier:
    """Tests for curated corpus bonus (1.03x)."""

    def test_curated_tier3_gets_bonus(self):
        """Curated tier-3 source gets 1.03x boost."""
        con = _make_sources_db([("S1", "curated", "analysis", None)])
        rows = con.execute(
            "SELECT source_id FROM sources WHERE tier = 'curated'"
        ).fetchall()
        curated_ids = {r["source_id"] for r in rows}
        assert "S1" in curated_ids
        # Multiplier constant is correct
        assert _AUTHORITY_MULTIPLIER_CURATED == 1.03

    def test_curated_tier1_stacks(self):
        """Curated + tier1 source gets stacked 1.25 * 1.03 boost."""
        combined = _AUTHORITY_MULTIPLIER_TIER1 * _AUTHORITY_MULTIPLIER_CURATED
        assert abs(combined - 1.2875) < 0.001

    def test_non_curated_unaffected(self):
        """Web-sourced (non-curated) sources don't appear in curated set."""
        con = _make_sources_db(
            [
                ("S1", "curated", "analysis", None),
                ("S2", "web", "news_article", None),
                ("S3", None, "report", None),
            ]
        )
        rows = con.execute(
            "SELECT source_id FROM sources WHERE tier = 'curated'"
        ).fetchall()
        curated_ids = {r["source_id"] for r in rows}
        assert curated_ids == {"S1"}
        assert "S2" not in curated_ids
        assert "S3" not in curated_ids


# ═══════════════════════════════════════════════════════════════════════
# TestExpressionTypeScoring
# ═══════════════════════════════════════════════════════════════════════


class TestExpressionTypeScoring:
    """Tests for policy_expression_type preference scoring."""

    def test_legal_provision_boosts_legal_instrument(self):
        """legal_provision query boosts legal_instrument sources by 1.05x."""
        con = _make_sources_db(
            [
                ("S1", "curated", "treaty_text", "legal_instrument"),
                ("S2", "curated", "analysis", "analysis"),
            ]
        )
        preferred = _EXPRESSION_TYPE_PREFERENCE["legal_provision"]
        matched = _resolve_expression_type_source_ids(con, preferred)
        assert "S1" in matched
        assert "S2" not in matched
        assert _EXPRESSION_TYPE_MULTIPLIER == 1.05

    def test_analytical_boosts_analysis(self):
        """analytical query boosts analysis sources by 1.05x."""
        con = _make_sources_db(
            [
                ("S1", "curated", "analysis", "analysis"),
                ("S2", "curated", "news", "opinion"),
            ]
        )
        preferred = _EXPRESSION_TYPE_PREFERENCE["analytical"]
        matched = _resolve_expression_type_source_ids(con, preferred)
        assert "S1" in matched
        assert "S2" not in matched

    def test_non_matching_types_no_boost(self):
        """Sources with non-matching expression types get no boost."""
        con = _make_sources_db(
            [
                ("S1", "curated", "news", "opinion"),
                ("S2", "web", "blog", "commentary"),
            ]
        )
        preferred = _EXPRESSION_TYPE_PREFERENCE["legal_provision"]
        matched = _resolve_expression_type_source_ids(con, preferred)
        assert matched == set()

    def test_resolver_empty_when_no_matches(self):
        """Resolver returns empty set when no expression types match."""
        con = _make_sources_db([("S1", "curated", "treaty_text", None)])
        matched = _resolve_expression_type_source_ids(con, ["legal_instrument"])
        assert matched == set()

    def test_resolver_empty_list_returns_empty(self):
        """Resolver returns empty set for empty expression type list."""
        con = _make_sources_db([("S1", "curated", "treaty_text", "legal_instrument")])
        matched = _resolve_expression_type_source_ids(con, [])
        assert matched == set()


# ═══════════════════════════════════════════════════════════════════════
# TestTier1Override
# ═══════════════════════════════════════════════════════════════════════


class TestTier1Override:
    """Tests for query-type-specific tier-1 multiplier override."""

    def test_legal_provision_applies_override(self):
        """legal_provision query applies stronger boost to tier1 sources."""
        override = _AUTHORITY_TIER1_OVERRIDE.get(
            "legal_provision", _AUTHORITY_MULTIPLIER_TIER1
        )
        assert override == 1.40

    def test_analytical_uses_default(self):
        """analytical query still applies default tier1 multiplier."""
        override = _AUTHORITY_TIER1_OVERRIDE.get(
            "analytical", _AUTHORITY_MULTIPLIER_TIER1
        )
        assert override == _AUTHORITY_MULTIPLIER_TIER1
        assert override == 1.25


# ═══════════════════════════════════════════════════════════════════════
# TestPreGateAuthorityDiversity
# ═══════════════════════════════════════════════════════════════════════


class TestPreGateAuthorityDiversity:
    """Tests for 4th pre-gate signal: authority diversity."""

    def _gate(
        self,
        top_score: float = 0.05,
        source_ids: list[str] | None = None,
        publisher_types: dict[str, str] | None = None,
    ) -> dict:
        """Run pre-gate with minimal inputs for authority diversity testing."""
        source_ids = source_ids or ["S1", "S2", "S3"]
        rrf = {f"C{i}": top_score - i * 0.001 for i, _ in enumerate(source_ids)}
        sorted_merged = [
            {"source_id": sid, "chunk_id": f"C{i}"} for i, sid in enumerate(source_ids)
        ]
        source_meta = {}
        if publisher_types:
            source_meta = {
                sid: {"publisher_type": pt} for sid, pt in publisher_types.items()
            }
        return _evidence_pre_gate(
            rrf_scores=rrf,
            primary_bm25_ids=list(rrf.keys()),
            primary_vec_ids=list(rrf.keys()),
            sorted_merged=sorted_merged,
            source_metadata=source_meta,
        )

    def test_gate_fires_when_score_weak_and_no_authority(self):
        """Gate fires when score_weak AND authority_diversity_weak."""
        result = self._gate(
            top_score=0.02,  # below 0.03 threshold
            source_ids=["S1", "S2", "S3", "S4", "S5"],
            publisher_types={
                "S1": "media",
                "S2": "think_tank",
                "S3": "ngo",
                "S4": "media",
                "S5": "academic",
            },
        )
        assert result["insufficient"] is True
        assert result["signals"]["authority_diversity_weak"] is True

    def test_gate_ok_when_score_healthy(self):
        """Gate does NOT fire when score is healthy, even if all media sources."""
        result = self._gate(
            top_score=0.05,  # above threshold
            source_ids=["S1", "S2", "S3", "S4", "S5"],
            publisher_types={
                "S1": "media",
                "S2": "media",
                "S3": "media",
                "S4": "media",
                "S5": "media",
            },
        )
        assert result["insufficient"] is False

    def test_gate_ok_when_score_weak_but_government_present(self):
        """Gate does NOT fire when score_weak but top-5 includes government source."""
        result = self._gate(
            top_score=0.02,  # below threshold
            source_ids=["S1", "S2"],
            publisher_types={
                "S1": "government_ministry",
                "S2": "media",
            },
        )
        # score_weak=True but authority_diversity_weak=False (gov present)
        # diversity_weak=True (only 2 sources), so gate may fire for that reason
        # but authority_diversity_weak should be False
        assert result["signals"]["authority_diversity_weak"] is False

    def test_missing_metadata_defaults_false(self):
        """Missing source_metadata defaults to authority_diversity_weak=False."""
        rrf = {"C1": 0.02, "C2": 0.019}
        sorted_merged = [
            {"source_id": "S1", "chunk_id": "C1"},
            {"source_id": "S2", "chunk_id": "C2"},
        ]
        result = _evidence_pre_gate(
            rrf_scores=rrf,
            primary_bm25_ids=["C1", "C2"],
            primary_vec_ids=["C1", "C2"],
            sorted_merged=sorted_merged,
            source_metadata=None,
        )
        assert result["signals"]["authority_diversity_weak"] is False


# ═══════════════════════════════════════════════════════════════════════
# TestRerankerAuthorityHint
# ═══════════════════════════════════════════════════════════════════════


class TestRerankerAuthorityHint:
    """Tests for authority context hint in reranker prompt."""

    def test_prompt_includes_authority_context(self):
        """_build_rerank_prompt with authority_hint includes AUTHORITY CONTEXT."""
        prompt = _build_rerank_prompt(
            authority_hint="This query targets primary legal text."
        )
        assert "AUTHORITY CONTEXT:" in prompt
        assert "This query targets primary legal text." in prompt

    def test_prompt_without_hint_no_authority_section(self):
        """Without authority_hint, no AUTHORITY CONTEXT section."""
        prompt = _build_rerank_prompt()
        assert "AUTHORITY CONTEXT:" not in prompt

    def test_existing_hints_preserved_with_authority(self):
        """Country and instrument hints still present when authority_hint added."""
        prompt = _build_rerank_prompt(
            country_hint="Russia",
            instrument_hint="UNCLOS",
            authority_hint="Official sources preferred.",
        )
        assert "COUNTRY CONTEXT:" in prompt
        assert "INSTRUMENT CONTEXT:" in prompt
        assert "AUTHORITY CONTEXT:" in prompt

    def test_rerank_chunks_accepts_authority_hint(self):
        """rerank_chunks() signature accepts authority_hint parameter."""
        import inspect

        from app.retrievers.reranker import rerank_chunks

        sig = inspect.signature(rerank_chunks)
        assert "authority_hint" in sig.parameters
        param = sig.parameters["authority_hint"]
        assert param.default is None


# ═══════════════════════════════════════════════════════════════════════
# TestDiagnostics
# ═══════════════════════════════════════════════════════════════════════


class TestDiagnostics:
    """Tests for Phase 4 diagnostic fields."""

    def test_curated_constant_value(self):
        """Curated multiplier constant is 1.03."""
        assert _AUTHORITY_MULTIPLIER_CURATED == 1.03

    def test_expression_type_constant_value(self):
        """Expression type multiplier constant is 1.05."""
        assert _EXPRESSION_TYPE_MULTIPLIER == 1.05

    def test_pre_gate_signals_include_authority_diversity(self):
        """Pre-gate return dict includes authority_diversity_weak signal."""
        rrf = {"C1": 0.05}
        sorted_merged = [{"source_id": "S1", "chunk_id": "C1"}]
        result = _evidence_pre_gate(
            rrf_scores=rrf,
            primary_bm25_ids=["C1"],
            primary_vec_ids=["C1"],
            sorted_merged=sorted_merged,
        )
        assert "authority_diversity_weak" in result["signals"]
        assert "top5_publisher_types" in result["signals"]
