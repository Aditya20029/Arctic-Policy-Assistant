"""Tests for RSS/Atom feed ingestion pipeline."""

from scripts.rss_ingest import (
    parse_feed,
    canonicalize_url,
    _content_hash,
    _source_id,
    _parse_published_year,
    _chunk_text,
)


# Sample RSS 2.0 feed
SAMPLE_RSS = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
  <channel>
    <title>Arctic Policy News</title>
    <item>
      <title>New Arctic Shipping Route Opens</title>
      <link>https://example.com/arctic-shipping-2024</link>
      <pubDate>Mon, 15 Jan 2024 10:00:00 GMT</pubDate>
      <description>A new shipping route through the Arctic has been announced.</description>
    </item>
    <item>
      <title>UNCLOS Update on Continental Shelf</title>
      <link>https://example.com/unclos-shelf</link>
      <pubDate>Tue, 20 Feb 2024 14:30:00 GMT</pubDate>
      <description>Updates to UNCLOS continental shelf submissions.</description>
    </item>
  </channel>
</rss>"""

# Sample Atom feed
SAMPLE_ATOM = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <title>Arctic Council Updates</title>
  <entry>
    <title>Arctic Council Meeting Summary</title>
    <link rel="alternate" href="https://arctic-council.org/meeting-2024"/>
    <published>2024-03-01T09:00:00Z</published>
    <summary>Summary of the latest Arctic Council ministerial meeting.</summary>
  </entry>
</feed>"""


class TestParseFeed:
    """Test RSS/Atom feed parsing."""

    def test_rss_parsing(self):
        entries = parse_feed(SAMPLE_RSS)
        assert len(entries) == 2
        assert entries[0]["title"] == "New Arctic Shipping Route Opens"
        assert entries[0]["url"] == "https://example.com/arctic-shipping-2024"
        assert entries[0]["published"] is not None

    def test_atom_parsing(self):
        entries = parse_feed(SAMPLE_ATOM)
        assert len(entries) == 1
        assert entries[0]["title"] == "Arctic Council Meeting Summary"
        assert "arctic-council.org" in entries[0]["url"]

    def test_invalid_xml_returns_empty(self):
        entries = parse_feed("not valid xml at all")
        assert entries == []

    def test_empty_feed(self):
        xml = '<?xml version="1.0"?><rss version="2.0"><channel></channel></rss>'
        entries = parse_feed(xml)
        assert entries == []


class TestCanonicalizeUrl:
    """Test URL canonicalization."""

    def test_strips_utm_params(self):
        url = "https://example.com/article?utm_source=twitter&utm_medium=social&id=123"
        result = canonicalize_url(url)
        assert "utm_source" not in result
        assert "utm_medium" not in result
        assert "id=123" in result

    def test_strips_trailing_slash(self):
        assert (
            canonicalize_url("https://example.com/path/") == "https://example.com/path"
        )

    def test_preserves_root_slash(self):
        result = canonicalize_url("https://example.com/")
        assert result.endswith("/")

    def test_lowercases_host(self):
        result = canonicalize_url("https://EXAMPLE.COM/Path")
        assert "example.com" in result

    def test_no_query_string(self):
        result = canonicalize_url("https://example.com/article")
        assert result == "https://example.com/article"


class TestContentHash:
    """Test content hashing for deduplication."""

    def test_deterministic(self):
        assert _content_hash("hello world") == _content_hash("hello world")

    def test_different_content_different_hash(self):
        assert _content_hash("hello") != _content_hash("world")

    def test_returns_short_hash(self):
        result = _content_hash("some content")
        assert len(result) == 16


class TestSourceId:
    """Test source ID generation."""

    def test_deterministic(self):
        assert _source_id("https://example.com") == _source_id("https://example.com")

    def test_starts_with_c(self):
        assert _source_id("https://example.com").startswith("C")


class TestParsePublishedYear:
    """Test date parsing from RSS entries."""

    def test_rss_date_format(self):
        assert _parse_published_year("Mon, 15 Jan 2024 10:00:00 GMT") == 2024

    def test_iso_date_format(self):
        assert _parse_published_year("2025-03-01T09:00:00Z") == 2025

    def test_none_input(self):
        assert _parse_published_year(None) is None

    def test_no_year_found(self):
        assert _parse_published_year("no date here") is None


class TestChunkText:
    """Test text chunking."""

    def test_short_text_single_chunk(self):
        chunks = _chunk_text("Short text.", max_chars=100)
        assert len(chunks) == 1

    def test_long_text_splits(self):
        text = "This is a sentence. " * 100
        chunks = _chunk_text(text, max_chars=200, overlap_chars=50)
        assert len(chunks) > 1

    def test_empty_text(self):
        assert _chunk_text("") == []
        assert _chunk_text(None) == []

    def test_respects_max_chars(self):
        text = "Word. " * 500
        chunks = _chunk_text(text, max_chars=300, overlap_chars=50)
        for chunk in chunks:
            # Allow some overflow for sentence boundary alignment
            assert len(chunk) < 600
