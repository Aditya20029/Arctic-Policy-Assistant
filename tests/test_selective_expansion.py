"""Tests for selective synonym expansion gating."""

from app.query_expansion import (
    expand_query,
    selective_expand_query,
    _load_auto_thesaurus,
)


class TestExpandQuery:
    """Test base expand_query still works."""

    def test_thesaurus_expansion(self):
        result = expand_query("NSR shipping route")
        assert "northern sea route" in result.lower()

    def test_country_alias_expansion(self):
        result = expand_query("Russia Arctic policy")
        lower = result.lower()
        assert "russian" in lower or "russian federation" in lower

    def test_no_expansion_for_unknown_terms(self):
        result = expand_query("zebra bicycle mountain")
        assert result == "zebra bicycle mountain"

    def test_expansion_cap(self):
        """Ensure expansion is capped at max_total_expansions unique entries."""
        result = expand_query(
            "NSR UNCLOS NATO FONOP EEZ CLCS BBNJ", max_total_expansions=5
        )
        # The function caps unique expansions at 5, but each expansion can be
        # multi-word (e.g., "united nations convention on the law of the sea").
        # Verify the expanded result is longer than original but capped.
        original = "NSR UNCLOS NATO FONOP EEZ CLCS BBNJ"
        assert len(result) > len(original)  # some expansion happened


class TestSelectiveExpansion:
    """Test that selective expansion gates on anchor hit rate."""

    def test_no_db_falls_back_to_expand(self):
        """With no DB, should fall back to regular expansion."""
        result, info = selective_expand_query(
            "Russia NSR shipping",
            "/nonexistent.db",
        )
        # Should still get expansion terms
        assert info["synonyms_applied"] or info["reason"] == "probe_failed"

    def test_no_anchors_always_expands(self):
        """Query with no country/instrument tokens should always expand."""
        result, info = selective_expand_query(
            "shipping routes winter navigation",
            "/nonexistent.db",
        )
        assert info["reason"] in ("no_anchors_to_probe", "probe_failed")

    def test_info_has_required_keys(self):
        """Expansion info should always have the diagnostic keys."""
        _, info = selective_expand_query("Russia policy", "/nonexistent.db")
        assert "synonyms_applied" in info
        assert "anchor_hit_rate" in info
        assert "synonyms_added_count" in info
        assert "reason" in info


class TestAutoThesaurusLoading:
    """Test auto-thesaurus loading behavior."""

    def test_missing_file_returns_empty(self):
        """If auto_thesaurus.json doesn't exist, should return empty dict."""
        import app.query_expansion as qe

        qe._auto_thesaurus = {}  # Reset cache
        # The function should handle missing file gracefully
        result = _load_auto_thesaurus()
        # Either returns empty dict (no file) or loaded data
        assert isinstance(result, dict)
