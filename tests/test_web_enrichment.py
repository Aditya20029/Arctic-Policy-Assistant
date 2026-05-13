"""Tests for app.retrievers.web_enrichment — domain registry + source enrichment."""

from app.retrievers.web_enrichment import (
    normalize_domain,
    extract_domain,
    domain_country,
    domain_publisher_type,
    enrich_web_source,
)
from app.evidence import Source


# ── normalize_domain ──


class TestNormalizeDomain:
    """Shared domain normalizer must handle subdomains, version prefixes, and public suffixes."""

    def test_strips_www(self):
        assert normalize_domain("www.state.gov") == "state.gov"

    def test_strips_version_prefix(self):
        assert normalize_domain("2021-2025.state.gov") == "state.gov"

    def test_strips_year_only_prefix(self):
        assert normalize_domain("2009.state.gov") == "state.gov"

    def test_www_and_version_combined(self):
        # www. is stripped first, then version prefix wouldn't match (no version in result)
        assert normalize_domain("www.state.gov") == "state.gov"

    def test_preserves_gov_uk(self):
        """gov.uk is a public suffix — must not collapse further."""
        result = normalize_domain("www.gov.uk")
        assert "gov.uk" in result

    def test_preserves_parliament_uk(self):
        result = normalize_domain("committees.parliament.uk")
        assert "parliament.uk" in result

    def test_preserves_gc_ca(self):
        result = normalize_domain("www.rcaanc-cirnac.gc.ca")
        assert "gc.ca" in result

    def test_preserves_gov_cn(self):
        result = normalize_domain("english.www.gov.cn")
        # Should contain gov.cn
        assert "gov.cn" in result

    def test_plain_domain_unchanged(self):
        assert normalize_domain("arctic-council.org") == "arctic-council.org"

    def test_empty_string(self):
        assert normalize_domain("") == ""

    def test_lowercase(self):
        assert normalize_domain("WWW.STATE.GOV") == "state.gov"

    def test_collapses_subdomain_gov(self):
        """home.treasury.gov → treasury.gov (subdomain collapsed to registrable root)."""
        assert normalize_domain("home.treasury.gov") == "treasury.gov"

    def test_collapses_gc_noaa_gov(self):
        """gc.noaa.gov → noaa.gov."""
        assert normalize_domain("gc.noaa.gov") == "noaa.gov"

    def test_collapses_pubs_usgs_gov(self):
        """pubs.usgs.gov → usgs.gov."""
        assert normalize_domain("pubs.usgs.gov") == "usgs.gov"

    def test_collapses_dod_defense_gov(self):
        """dod.defense.gov → defense.gov."""
        assert normalize_domain("dod.defense.gov") == "defense.gov"

    def test_collapses_nsr_rosatom_ru(self):
        """nsr.rosatom.ru → rosatom.ru."""
        assert normalize_domain("nsr.rosatom.ru") == "rosatom.ru"

    def test_collapses_oaarchive_arctic_council(self):
        """oaarchive.arctic-council.org → arctic-council.org."""
        assert normalize_domain("oaarchive.arctic-council.org") == "arctic-council.org"

    def test_preserves_two_label_domain(self):
        """Two-label domains shouldn't be collapsed further."""
        assert normalize_domain("csis.org") == "csis.org"


# ── extract_domain ──


class TestExtractDomain:
    def test_https_url(self):
        assert extract_domain("https://www.state.gov/arctic-policy") == "state.gov"

    def test_http_url(self):
        assert extract_domain("http://arctic-council.org/page") == "arctic-council.org"

    def test_invalid_url(self):
        assert extract_domain("not-a-url") == ""

    def test_empty(self):
        assert extract_domain("") == ""


# ── domain_country ──


class TestDomainCountry:
    def test_us_gov(self):
        assert domain_country("state.gov") == "US"

    def test_us_gov_url(self):
        assert domain_country("https://www.state.gov/page") == "US"

    def test_norway(self):
        assert domain_country("regjeringen.no") == "Norway"

    def test_russia(self):
        assert domain_country("kremlin.ru") == "Russia"

    def test_international_org(self):
        """IOs have country=None."""
        assert domain_country("arctic-council.org") is None

    def test_unknown_domain(self):
        assert domain_country("example.com") is None

    def test_subdomain_suffix_match(self):
        """Subdomain of a known domain should still match."""
        assert domain_country("www.gc.noaa.gov") == "US"

    def test_canada_gc_ca(self):
        assert domain_country("www.rcaanc-cirnac.gc.ca") == "Canada"

    def test_epa_domain(self):
        assert domain_country("www.epa.gov") == "US"

    def test_norwegian_space_agency_domain(self):
        assert domain_country("spaceagency.no") == "Norway"


# ── domain_publisher_type ──


class TestDomainPublisherType:
    def test_government(self):
        assert domain_publisher_type("state.gov") == "government_ministry"

    def test_military(self):
        assert domain_publisher_type("army.mil") == "military"

    def test_parliament(self):
        assert domain_publisher_type("congress.gov") == "parliament"

    def test_io(self):
        assert domain_publisher_type("nato.int") == "io"

    def test_think_tank(self):
        assert domain_publisher_type("csis.org") == "think_tank"

    def test_academic_edu(self):
        assert domain_publisher_type("jsis.washington.edu") == "academic"

    def test_academic_ac_uk(self):
        assert domain_publisher_type("www.bas.ac.uk") == "academic"

    def test_unknown(self):
        assert domain_publisher_type("example.com") is None


# ── enrich_web_source ──


class TestEnrichWebSource:
    def _make_source(self, url: str, title: str = "Test") -> Source:
        return Source(source_id="W-test", title=title, canonical_url=url, tier="web")

    def test_government_domain(self):
        s = self._make_source("https://www.state.gov/arctic-strategy")
        s = enrich_web_source(s)
        assert s.publisher_type == "government_ministry"
        assert s.source_country == "US"
        assert s.source_perspective == "official_primary"
        assert s.evidence_class == "primary"
        assert s.authorship_role == "primary_policy_issuer"
        assert s.publisher_entity == "Department of State"

    def test_military_domain(self):
        s = self._make_source("https://www.army.mil/article/123")
        s = enrich_web_source(s)
        assert s.publisher_type == "military"
        assert s.source_country == "US"

    def test_epa_domain(self):
        s = self._make_source("https://www.epa.gov/international-cooperation")
        s = enrich_web_source(s)
        assert s.publisher_type == "government_ministry"
        assert s.source_country == "US"
        assert s.publisher_entity == "Environmental Protection Agency"

    def test_norwegian_space_agency_domain(self):
        s = self._make_source("https://spaceagency.no/arctic-access")
        s = enrich_web_source(s)
        assert s.publisher_type == "government_ministry"
        assert s.source_country == "Norway"
        assert s.publisher_entity == "Norwegian Space Agency"

    def test_think_tank_domain(self):
        s = self._make_source("https://www.csis.org/analysis/arctic")
        s = enrich_web_source(s)
        assert s.publisher_type == "think_tank"
        assert s.publisher_entity == "CSIS"
        assert s.source_perspective == "analytical_secondary"
        assert s.evidence_class == "secondary"

    def test_academic_domain(self):
        s = self._make_source("https://jsis.washington.edu/research/arctic")
        s = enrich_web_source(s)
        assert s.publisher_type == "academic"
        assert s.source_perspective == "academic_research"

    def test_unknown_domain_no_tiered(self):
        s = self._make_source("https://example.com/page")
        s = enrich_web_source(s)
        # Should not crash; fields stay at defaults
        assert s.publisher_type is None
        assert s.source_perspective == "unknown"

    def test_unknown_domain_with_tiered_fallback(self):
        from app.config import TieredAllowlist

        tiered = TieredAllowlist(
            official_primary=["example.com"],
            trusted_secondary=[],
            disallowed=[],
            _domain_to_tier={"example.com": "official_primary"},
            _domain_to_weight={"example.com": 1.0},
        )
        s = self._make_source("https://example.com/page")
        s = enrich_web_source(s, tiered)
        assert s.source_perspective == "official_primary"
        assert s.evidence_class == "primary"

    def test_mutates_in_place(self):
        s = self._make_source("https://www.state.gov/page")
        s2 = enrich_web_source(s)
        assert s is s2  # same object

    def test_empty_url(self):
        s = self._make_source("")
        s = enrich_web_source(s)
        assert s.publisher_type is None  # no crash
