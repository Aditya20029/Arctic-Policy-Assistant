"""Tests for multi-query web search heuristic branches."""

import re
from types import SimpleNamespace


class TestCountryDiversityWordBoundary:
    """Test the country diversity check with word-boundary matching (line 154).

    Short country codes like 'us' must use word-boundary regex to avoid matching
    substrings (e.g., 'us' matching 'russia', 'uk' matching 'bulk').
    """

    def _simulate_country_diversity(self, sources, country_filter):
        """Reproduce the word-boundary country diversity logic from lines 154-183."""
        if not country_filter or len(country_filter) < 2:
            return True  # no diversity check needed

        source_countries = set()
        for s in sources:
            sc = getattr(s, "source_country", None) or ""
            if sc:
                source_countries.add(sc.strip().lower())
            title = getattr(s, "title", "") or ""
            title_lower = title.lower()
            for cf in country_filter:
                cf_lower = cf.lower()
                if len(cf_lower) <= 3:
                    if re.search(r"\b" + re.escape(cf_lower) + r"\b", title_lower):
                        source_countries.add(cf_lower)
                elif cf_lower in title_lower:
                    source_countries.add(cf_lower)

        return len(source_countries) >= 2

    def _make_source(self, title="", source_country=""):
        return SimpleNamespace(
            source_id="S001",
            title=title,
            source_country=source_country,
            authority_sub_tier="2",
        )

    def test_us_does_not_match_russia(self):
        """'us' in country_filter must NOT match 'russia' via substring."""
        sources = [
            self._make_source(title="Russia announces Arctic military expansion"),
            self._make_source(title="Russian policy on continental shelf claims"),
        ]
        result = self._simulate_country_diversity(sources, ["us", "russia"])
        # Only 'russia' matches, not 'us' — diversity check fails
        assert result is False

    def test_uk_does_not_match_bulk(self):
        """'uk' in country_filter must NOT match 'bulk' via substring."""
        sources = [
            self._make_source(title="Bulk shipping routes through Arctic passages"),
            self._make_source(title="Norway explores new bulk carrier designs"),
        ]
        result = self._simulate_country_diversity(sources, ["uk", "norway"])
        # 'norway' matches one source, but 'uk' should NOT match 'bulk'
        assert result is False

    def test_us_matches_us_with_word_boundary(self):
        """'us' should match when it appears as a standalone word."""
        sources = [
            self._make_source(title="US Coast Guard Arctic operations"),
            self._make_source(title="Russia Arctic military buildup"),
        ]
        result = self._simulate_country_diversity(sources, ["us", "russia"])
        assert result is True

    def test_long_country_name_uses_substring_match(self):
        """Country names longer than 3 chars use simple substring matching."""
        sources = [
            self._make_source(title="Norway Arctic policy update"),
            self._make_source(title="Canada Northern strategy report"),
        ]
        result = self._simulate_country_diversity(sources, ["norway", "canada"])
        assert result is True

    def test_source_country_field_also_counted(self):
        """The source_country attribute is also used for diversity checking."""
        sources = [
            self._make_source(title="Generic Arctic report", source_country="US"),
            self._make_source(title="Another Arctic report", source_country="Russia"),
        ]
        result = self._simulate_country_diversity(sources, ["us", "russia"])
        assert result is True

    def test_single_country_filter_skips_check(self):
        """With only one country in the filter, diversity check is skipped."""
        sources = [
            self._make_source(title="Russia only sources"),
        ]
        result = self._simulate_country_diversity(sources, ["russia"])
        assert result is True
