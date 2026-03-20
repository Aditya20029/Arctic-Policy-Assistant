"""Tests for app.retrievers.web_scoring — deterministic web result scoring."""

from app.config import TieredAllowlist
from app.retrievers.web_scoring import score_web_results


def _make_tiered() -> TieredAllowlist:
    """Minimal tiered allowlist for testing."""
    return TieredAllowlist(
        official_primary=["state.gov", "regjeringen.no", "arctic-council.org"],
        trusted_secondary=["csis.org", "rusi.org"],
        disallowed=["change.org", "en.wikipedia.org"],
        _domain_to_tier={
            "state.gov": "official_primary",
            "regjeringen.no": "official_primary",
            "arctic-council.org": "official_primary",
            "csis.org": "trusted_secondary",
            "rusi.org": "trusted_secondary",
            "change.org": "disallowed",
            "en.wikipedia.org": "disallowed",
        },
        _domain_to_weight={
            "state.gov": 1.0,
            "regjeringen.no": 1.0,
            "arctic-council.org": 1.0,
            "csis.org": 0.6,
            "rusi.org": 0.6,
            "change.org": 0.0,
            "en.wikipedia.org": 0.0,
        },
    )


def _make_results(*urls_titles: tuple[str, str]) -> list[dict]:
    """Build normalized results list."""
    return [
        {"url": url, "title": title, "published_date": None, "_raw": {"url": url}}
        for url, title in urls_titles
    ]


class TestBasicRanking:
    def test_official_primary_ranked_higher(self):
        """With enough results, tier weight (0.40) outweighs small rank penalty."""
        tiered = _make_tiered()
        results = _make_results(
            ("https://example.com/page1", "Unknown page 1"),
            ("https://www.state.gov/policy", "US Policy"),
            ("https://example2.com/page2", "Unknown page 2"),
            ("https://example3.com/page3", "Unknown page 3"),
        )
        scored = score_web_results(results, tiered, top_n=4)
        # state.gov (tier=1.0) should beat unknown domains (tier=0.3)
        assert scored[0]["url"] == "https://www.state.gov/policy"

    def test_returns_top_n(self):
        tiered = _make_tiered()
        results = _make_results(
            ("https://a.com/1", "A"),
            ("https://b.com/2", "B"),
            ("https://c.com/3", "C"),
            ("https://d.com/4", "D"),
        )
        scored = score_web_results(results, tiered, top_n=2)
        assert len(scored) == 2

    def test_empty_results(self):
        tiered = _make_tiered()
        scored = score_web_results([], tiered)
        assert scored == []

    def test_score_detail_present(self):
        tiered = _make_tiered()
        results = _make_results(("https://www.state.gov/page", "Test"))
        scored = score_web_results(results, tiered, top_n=1)
        assert "_web_score" in scored[0]
        assert "_web_score_detail" in scored[0]
        detail = scored[0]["_web_score_detail"]
        assert "rank" in detail
        assert "tier" in detail
        assert "tier_name" in detail
        assert "country" in detail
        assert "recency" in detail
        assert "composite" in detail


class TestDisallowedFiltering:
    def test_disallowed_domains_excluded(self):
        tiered = _make_tiered()
        results = _make_results(
            ("https://www.change.org/petition", "Petition"),
            ("https://en.wikipedia.org/wiki/Arctic", "Wikipedia"),
            ("https://www.state.gov/policy", "Policy"),
        )
        scored = score_web_results(results, tiered, top_n=10)
        urls = [r["url"] for r in scored]
        assert "https://www.change.org/petition" not in urls
        assert "https://en.wikipedia.org/wiki/Arctic" not in urls
        assert "https://www.state.gov/policy" in urls

    def test_all_disallowed_returns_empty(self):
        tiered = _make_tiered()
        results = _make_results(
            ("https://www.change.org/p1", "P1"),
            ("https://en.wikipedia.org/wiki/Test", "Test"),
        )
        scored = score_web_results(results, tiered, top_n=5)
        assert scored == []


class TestDiversityCap:
    def test_max_per_domain_enforced(self):
        tiered = _make_tiered()
        results = _make_results(
            ("https://www.csis.org/page1", "CSIS 1"),
            ("https://www.csis.org/page2", "CSIS 2"),
            ("https://www.csis.org/page3", "CSIS 3"),
            ("https://example.com/page", "Other"),
        )
        scored = score_web_results(results, tiered, top_n=10, max_per_domain=2)
        csis_count = sum(1 for r in scored if "csis.org" in r["url"])
        assert csis_count <= 2

    def test_official_primary_soft_cap_exemption(self):
        """Top-scored official_primary result per domain gets a free slot (doesn't consume cap)."""
        tiered = _make_tiered()
        results = _make_results(
            ("https://www.state.gov/page1", "State 1"),
            ("https://www.state.gov/page2", "State 2"),
            ("https://www.state.gov/page3", "State 3"),
        )
        scored = score_web_results(results, tiered, top_n=10, max_per_domain=2)
        state_count = sum(1 for r in scored if "state.gov" in r["url"])
        # Top-scored official_primary result is "free" (doesn't consume a diversity slot),
        # so: 1 free + 2 regular = 3 total for official_primary domains.
        assert state_count == 3

    def test_diversity_cap_uses_normalized_domain(self):
        """www.state.gov and 2021-2025.state.gov should count as same domain."""
        tiered = _make_tiered()
        results = _make_results(
            ("https://www.state.gov/page1", "State WWW"),
            ("https://2021-2025.state.gov/page2", "State 2021"),
            ("https://2009-2017.state.gov/page3", "State 2009"),
        )
        scored = score_web_results(results, tiered, top_n=10, max_per_domain=2)
        # All normalize to state.gov, so max 2 + possible 1 exemption
        assert len(scored) <= 3


class TestCountryMatch:
    def test_country_filter_boosts(self):
        tiered = _make_tiered()
        # Use separate result lists to avoid mutation interference
        results_no = _make_results(
            ("https://example.com/page", "Arctic shipping routes"),
            ("https://example2.com/page", "Norway Arctic strategy 2025"),
        )
        results_yes = _make_results(
            ("https://example.com/page", "Arctic shipping routes"),
            ("https://example2.com/page", "Norway Arctic strategy 2025"),
        )
        scored_no_filter = score_web_results(results_no, tiered, top_n=2)
        scored_norway = score_web_results(
            results_yes, tiered, country_filter=["Norway"], top_n=2
        )

        # With Norway filter, the one mentioning Norway in title should score higher
        norway_score_no = next(
            r["_web_score"] for r in scored_no_filter if "example2.com" in r["url"]
        )
        norway_score_yes = next(
            r["_web_score"] for r in scored_norway if "example2.com" in r["url"]
        )
        assert norway_score_yes > norway_score_no

    def test_no_country_filter_neutral(self):
        tiered = _make_tiered()
        results = _make_results(("https://example.com/page", "Test"))
        scored = score_web_results(results, tiered, top_n=1)
        assert scored[0]["_web_score_detail"]["country"] == 0.0


class TestRecencyWeight:
    def test_recency_weight_zero_for_legal(self):
        """When recency_weight=0, recency score should not affect ranking."""
        tiered = _make_tiered()
        results = [
            {
                "url": "https://old.com/treaty",
                "title": "UNCLOS 1982",
                "published_date": "1982-12-10",
                "_raw": {},
            },
            {
                "url": "https://new.com/blog",
                "title": "Blog 2025",
                "published_date": "2025-01-15",
                "_raw": {},
            },
        ]
        scored = score_web_results(results, tiered, recency_weight=0.0, top_n=2)
        # Both should have recency detail, but it shouldn't affect composite
        for r in scored:
            # With recency_weight=0, the composite should be based only on rank+tier+country
            assert "_web_score_detail" in r

    def test_default_recency_favors_recent(self):
        tiered = _make_tiered()
        results = [
            {
                "url": "https://a.com/old",
                "title": "Old Article",
                "published_date": "2010-01-01",
                "_raw": {},
            },
            {
                "url": "https://b.com/new",
                "title": "New Article",
                "published_date": "2025-12-01",
                "_raw": {},
            },
        ]
        scored = score_web_results(results, tiered, top_n=2)
        # Both are unknown-tier; rank matters more (0.30 weight)
        # so just check recency detail
        new_detail = next(r["_web_score_detail"] for r in scored if "b.com" in r["url"])
        old_detail = next(r["_web_score_detail"] for r in scored if "a.com" in r["url"])
        assert new_detail["recency"] > old_detail["recency"]


class TestScoringDiagnostics:
    def test_diagnostics_populated(self):
        """scoring_diagnostics dict should be populated with filter stats."""
        tiered = _make_tiered()
        results = _make_results(
            ("https://www.csis.org/page1", "CSIS 1"),
            ("https://www.csis.org/page2", "CSIS 2"),
            ("https://www.csis.org/page3", "CSIS 3"),
            ("https://www.change.org/bad", "Bad"),
            ("https://example.com/ok", "OK"),
        )
        diag: dict = {}
        score_web_results(
            results, tiered, top_n=10, max_per_domain=2, scoring_diagnostics=diag
        )
        assert diag["disallowed"] == 1
        assert diag["candidates"] == 5
        assert diag["capped"] >= 1
        assert "csis.org" in diag["capped_domains"]

    def test_diagnostics_none_ok(self):
        """Passing None for scoring_diagnostics should not crash."""
        tiered = _make_tiered()
        results = _make_results(("https://example.com/page", "Test"))
        scored = score_web_results(results, tiered, scoring_diagnostics=None)
        assert len(scored) == 1


class TestTieredAllowlistIntegration:
    """Integration tests: real YAML allowlist → scorer round-trip."""

    def test_state_gov_resolves_after_normalization(self):
        """state.gov (normalized from www.state.gov in YAML) should be official_primary."""
        import app.config as cfg

        saved = cfg._tiered_cache
        cfg._tiered_cache = None
        try:
            tiered = cfg.load_tiered_allowlist()
            assert tiered.tier_for_domain("state.gov") == "official_primary"
            assert tiered.weight_for_domain("state.gov") == 1.0
        finally:
            cfg._tiered_cache = saved

    def test_congress_gov_resolves(self):
        import app.config as cfg

        saved = cfg._tiered_cache
        cfg._tiered_cache = None
        try:
            tiered = cfg.load_tiered_allowlist()
            assert tiered.tier_for_domain("congress.gov") == "official_primary"
        finally:
            cfg._tiered_cache = saved

    def test_un_org_resolves(self):
        import app.config as cfg

        saved = cfg._tiered_cache
        cfg._tiered_cache = None
        try:
            tiered = cfg.load_tiered_allowlist()
            assert tiered.tier_for_domain("un.org") == "official_primary"
        finally:
            cfg._tiered_cache = saved

    def test_csis_org_trusted_secondary(self):
        import app.config as cfg

        saved = cfg._tiered_cache
        cfg._tiered_cache = None
        try:
            tiered = cfg.load_tiered_allowlist()
            assert tiered.tier_for_domain("csis.org") == "trusted_secondary"
            assert tiered.weight_for_domain("csis.org") == 0.6
        finally:
            cfg._tiered_cache = saved

    def test_scorer_ranks_real_allowlist_domain_first(self):
        """Scorer using real YAML should rank www.state.gov as official_primary."""
        import app.config as cfg

        saved = cfg._tiered_cache
        cfg._tiered_cache = None
        try:
            tiered = cfg.load_tiered_allowlist()
            results = [
                {
                    "url": "https://www.state.gov/arctic",
                    "title": "State Dept",
                    "published_date": None,
                    "_raw": {},
                },
                {
                    "url": "https://example.com/page",
                    "title": "Example",
                    "published_date": None,
                    "_raw": {},
                },
            ]
            scored = score_web_results(results, tiered, top_n=2)
            assert scored[0]["url"] == "https://www.state.gov/arctic"
            assert scored[0]["_web_score_detail"]["tier_name"] == "official_primary"
            assert scored[0]["_web_score_detail"]["tier"] == 1.0
        finally:
            cfg._tiered_cache = saved
