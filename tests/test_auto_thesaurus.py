"""Tests for auto-thesaurus extraction from corpus text."""
import pytest
from scripts.build_auto_thesaurus import extract_acronyms_from_text, _stopword_ratio


class TestExtractAcronyms:
    """Test acronym/alias pattern extraction."""

    def test_standard_acronym_pattern(self):
        text = "The Northern Sea Route (NSR) is a major Arctic shipping lane."
        pairs = extract_acronyms_from_text(text)
        acronyms = {p[0] for p in pairs}
        expansions = {p[1] for p in pairs}
        assert "NSR" in acronyms
        # Expansion may capture "The Northern Sea Route" (with leading article)
        assert any("Northern Sea Route" in e for e in expansions)

    def test_inverse_acronym_pattern(self):
        text = "UNCLOS (United Nations Convention on the Law of the Sea) was signed."
        pairs = extract_acronyms_from_text(text)
        acronyms = {p[0] for p in pairs}
        assert "UNCLOS" in acronyms

    def test_also_known_as_pattern(self):
        text = "The Spitsbergen Treaty, also known as the Svalbard Treaty, governs the area."
        pairs = extract_acronyms_from_text(text)
        assert len(pairs) > 0
        names = {p[0] for p in pairs}
        aliases = {p[1] for p in pairs}
        assert "The Spitsbergen Treaty" in names or "Svalbard Treaty" in aliases

    def test_blocklisted_acronyms_excluded(self):
        text = "Available in PDF (Portable Document Format) and HTML (HyperText Markup Language)."
        pairs = extract_acronyms_from_text(text)
        acronyms = {p[0] for p in pairs}
        assert "PDF" not in acronyms
        assert "HTML" not in acronyms

    def test_short_expansion_rejected(self):
        text = "The AB (Hi) is something."
        pairs = extract_acronyms_from_text(text)
        # "Hi" is only 2 chars, expansion should be filtered
        assert len(pairs) == 0

    def test_multiple_extractions(self):
        text = (
            "The International Maritime Organization (IMO) and the "
            "Arctic Council Working Group (ACWG) collaborate on policy."
        )
        pairs = extract_acronyms_from_text(text)
        acronyms = {p[0] for p in pairs}
        # IMO is in manual thesaurus, but extraction should still find it
        assert "IMO" in acronyms or "ACWG" in acronyms

    def test_no_matches_in_plain_text(self):
        text = "The arctic region has experienced significant warming over the past decades."
        pairs = extract_acronyms_from_text(text)
        assert len(pairs) == 0


class TestStopwordRatio:
    """Test stopword ratio computation."""

    def test_all_stopwords(self):
        ratio = _stopword_ratio("the is a of in for")
        assert ratio > 0.8

    def test_no_stopwords(self):
        ratio = _stopword_ratio("arctic shipping icebreaker fleet")
        assert ratio < 0.2

    def test_empty_string(self):
        ratio = _stopword_ratio("")
        assert ratio == 1.0

    def test_mixed(self):
        ratio = _stopword_ratio("the arctic shipping of the fleet")
        # "the" x2, "of" = 3 stopwords out of 6 = 0.5
        assert 0.3 < ratio < 0.7
