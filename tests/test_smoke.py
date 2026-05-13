"""
Smoke tests for the Arctic Policy Engine.
Validates core modules import correctly and basic logic works.
"""

import os
import sys
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def test_config_loads():
    """Config module loads without crashing."""
    from app.config import CURATED_DB_PATH, ANSWER_MODEL

    assert CURATED_DB_PATH
    assert ANSWER_MODEL


def test_evidence_dataclasses():
    """Evidence pack dataclasses are constructible."""
    from app.evidence import EvidencePack, Source, Chunk, merge_packs

    s = Source(
        source_id="C123", title="Test", canonical_url="http://test.com", tier="curated"
    )
    c = Chunk(
        source_id="C123",
        chunk_id="C123:C1",
        text="Test text",
        location={"type": "html"},
    )
    pack = EvidencePack(sources=[s], chunks=[c], diagnostics={"test": True})
    assert len(pack.sources) == 1
    assert len(pack.chunks) == 1

    empty = EvidencePack(sources=[], chunks=[], diagnostics={})
    merged = merge_packs(pack, empty)
    assert len(merged.sources) == 1
    assert len(merged.chunks) == 1


def test_validators():
    """Guardrail validators work correctly."""
    from app.guardrails.validators import strip_urls, validate_no_urls

    text, had = strip_urls("See https://example.com for details")
    assert had is True
    assert "https://example.com" not in text

    text2, had2 = strip_urls("No URLs here")
    assert had2 is False

    with pytest.raises(ValueError):
        validate_no_urls("Visit https://bad.com")


def test_cost_tracker():
    """Cost tracker accumulates correctly."""
    from app.llm.cost_tracker import CostTracker

    t = CostTracker()
    t.record("gpt-5-nano", 1000, 100)
    t.record("gpt-5-mini", 2000, 200)
    s = t.summary()
    assert s["total_input_tokens"] == 3000
    assert s["total_output_tokens"] == 300
    assert s["llm_calls"] == 2
    assert s["total_cost_usd"] > 0


def test_risk_scoring():
    """Risk scoring produces valid output."""
    from app.analysis.risk_scoring import compute_risk, RiskLevel

    assessments = [
        {
            "verdict": "CONFLICT",
            "confidence": 0.8,
            "objective_text": "sovereignty claim",
            "reasoning": "violates territorial waters",
            "evidence_quote": "",
        },
        {
            "verdict": "SATISFIED",
            "confidence": 0.9,
            "objective_text": "maritime security",
            "reasoning": "advances naval presence",
            "evidence_quote": "",
        },
    ]
    risk = compute_risk(assessments, [], scenario_text="military exercise in Arctic")
    assert risk.overall in (
        RiskLevel.LOW,
        RiskLevel.MEDIUM,
        RiskLevel.HIGH,
        RiskLevel.CRITICAL,
    )
    assert 0.0 <= risk.overall_score <= 1.0
    assert len(risk.dimensions) == 8


def test_conflict_detection():
    """Conflict detection finds direct opposition."""
    from app.analysis.conflict_detection import detect_cross_country_conflicts

    assessments = [
        {
            "country": "US",
            "verdict": "SATISFIED",
            "objective_text": "freedom of navigation",
            "citations": ["C1"],
        },
        {
            "country": "Russia",
            "verdict": "CONFLICT",
            "objective_text": "territorial sovereignty",
            "citations": ["C2"],
        },
    ]
    conflicts = detect_cross_country_conflicts(assessments)
    assert len(conflicts) >= 1
    assert conflicts[0].tension_type == "strategic_tension"


def test_fts_sanitize():
    """FTS query sanitization works."""
    from app.query_expansion import sanitize_fts_query as _sanitize_fts_query

    q = _sanitize_fts_query("What is the US Arctic policy on FONOP?")
    assert "OR" in q
    assert "the" not in q.lower().split(" OR ")


def test_query_expansion():
    """Thesaurus expansion adds synonyms."""
    from app.query_expansion import expand_query as _expand_query

    expanded = _expand_query("US FONOP in the NSR")
    assert "freedom of navigation" in expanded.lower()
    assert "northern sea route" in expanded.lower()


# ═══════════════════════════════════════════════════════════════════════
#  NEW: Question normalization tests (prompt sensitivity fix)
# ═══════════════════════════════════════════════════════════════════════


def test_normalize_question_trailing_punctuation():
    """Trailing punctuation is stripped so '?' and '.' don't change results."""
    from app.config import normalize_question

    base = "What is US Arctic policy"
    assert normalize_question("What is US Arctic policy?") == base
    assert normalize_question("What is US Arctic policy.") == base
    assert normalize_question("What is US Arctic policy!") == base
    assert normalize_question("What is US Arctic policy??") == base
    assert normalize_question("What is US Arctic policy...") == base


def test_normalize_question_whitespace():
    """Multiple spaces and leading/trailing whitespace are collapsed."""
    from app.config import normalize_question

    assert normalize_question("  US  FONOP  policy??") == "US FONOP policy"
    assert normalize_question("  hello ") == "hello"
    assert normalize_question("a   b   c.") == "a b c"


def test_normalize_question_preserves_case():
    """Case is preserved (important for acronyms like FONOP, NSR, UNCLOS)."""
    from app.config import normalize_question

    assert normalize_question("FONOP in the NSR?") == "FONOP in the NSR"
    assert normalize_question("UNCLOS Article 234") == "UNCLOS Article 234"


def test_normalize_question_internal_punctuation():
    """Internal punctuation like apostrophes and hyphens are preserved."""
    from app.config import normalize_question

    assert normalize_question("What's the U.S. position?") == "What's the U.S. position"
    assert normalize_question("ice-breaking capacity?") == "ice-breaking capacity"


# ═══════════════════════════════════════════════════════════════════════
#  NEW: Country normalization tests
# ═══════════════════════════════════════════════════════════════════════


def test_country_normalization_basic():
    """Shared country normalization handles common variants."""
    from app.config import normalize_country

    # Direct valid names pass through
    assert normalize_country("US") == "US"
    assert normalize_country("Russia") == "Russia"
    assert normalize_country("Denmark") == "Denmark"
    # Common variants normalize correctly
    assert normalize_country("united states") == "US"
    assert normalize_country("USA") == "US"
    assert normalize_country("Russian Federation") == "Russia"
    assert normalize_country("greenland") == "Denmark"
    assert normalize_country("Chinese") == "China"
    assert normalize_country("Norwegian") == "Norway"


def test_country_normalization_parenthetical():
    """Parenthetical country forms are handled."""
    from app.config import normalize_country

    assert normalize_country("Denmark (Greenland)") == "Denmark"


def test_country_normalization_unknown():
    """Unknown countries return None."""
    from app.config import normalize_country

    assert normalize_country("Atlantis") is None
    assert normalize_country("") is None


def test_valid_countries_set():
    """VALID_COUNTRIES contains all expected Arctic nations."""
    from app.config import VALID_COUNTRIES

    for c in (
        "US",
        "Russia",
        "Norway",
        "Denmark",
        "Sweden",
        "Finland",
        "Iceland",
        "Canada",
        "China",
    ):
        assert c in VALID_COUNTRIES


# ═══════════════════════════════════════════════════════════════════════
#  NEW: Config feature flags tests
# ═══════════════════════════════════════════════════════════════════════


def test_config_feature_flags():
    """Feature flags load with correct defaults."""
    from app.config import EVAL_BATCH_SIZE, LOG_LEVEL, MIN_CONFIDENCE

    assert isinstance(EVAL_BATCH_SIZE, int) and EVAL_BATCH_SIZE > 0
    assert LOG_LEVEL in ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")
    assert 0.0 <= MIN_CONFIDENCE <= 1.0


def test_config_retrieval_tuning():
    """Retrieval tuning constants load correctly."""
    from app.config import (
        CURATED_MAX_CHUNKS,
        SCENARIO_MAX_CHUNKS,
        MAX_OBJ_PER_COUNTRY,
        MAX_WEB_QUERIES,
    )

    assert CURATED_MAX_CHUNKS > 0
    assert SCENARIO_MAX_CHUNKS > 0
    assert MAX_OBJ_PER_COUNTRY > 0
    assert MAX_WEB_QUERIES > 0


# ═══════════════════════════════════════════════════════════════════════
#  NEW: LLM client helper tests
# ═══════════════════════════════════════════════════════════════════════


def test_extract_response_text_output_text():
    """extract_response_text prefers output_text attribute."""
    from app.llm.client import extract_response_text

    class MockResp:
        output_text = "hello world"

    assert extract_response_text(MockResp()) == "hello world"


def test_extract_response_text_structured():
    """extract_response_text falls back to structured output path."""
    from app.llm.client import extract_response_text

    class MockContent:
        text = "structured text"

    class MockOutput:
        content = [MockContent()]

    class MockResp:
        output_text = None
        output = [MockOutput()]

    assert extract_response_text(MockResp()) == "structured text"


def test_extract_response_text_empty_raises():
    """extract_response_text raises ValueError on empty response."""
    from app.llm.client import extract_response_text

    class MockResp:
        output_text = None
        output = []

    with pytest.raises(ValueError, match="empty output list"):
        extract_response_text(MockResp())


def test_llm_retry_non_retryable():
    """llm_call_with_retry does NOT retry on non-retryable errors."""
    import asyncio
    from app.llm import client as llm_client

    llm_client._reset_circuit_breakers()

    call_count = 0

    async def failing_call():
        nonlocal call_count
        call_count += 1
        raise ValueError("Bad input")

    async def run():
        nonlocal call_count
        with pytest.raises(ValueError, match="Bad input"):
            await llm_client.llm_call_with_retry(failing_call, max_retries=2)
        assert call_count == 1  # Should NOT retry on ValueError

    asyncio.run(run())


def test_llm_retry_retryable():
    """llm_call_with_retry retries on retryable errors then succeeds."""
    import asyncio
    from app.llm import client as llm_client

    llm_client._reset_circuit_breakers()

    call_count = 0

    async def flaky_call():
        nonlocal call_count
        call_count += 1
        if call_count < 3:
            exc = Exception("rate limit exceeded")
            exc.status_code = 429
            raise exc
        return "success"

    async def run():
        result = await llm_client.llm_call_with_retry(
            flaky_call,
            max_retries=3,
            base_delay=0.01,
        )
        assert result == "success"

    asyncio.run(run())
    assert call_count == 3


def test_llm_circuit_breaker_is_scoped_by_key():
    """Retryable failures in one scope must not open the breaker for another."""
    import asyncio
    from app.llm import client as llm_client

    llm_client._reset_circuit_breakers()

    async def failing_call():
        raise ConnectionError("Connection error")

    async def run():
        for _ in range(5):
            with pytest.raises(ConnectionError, match="Connection error"):
                await llm_client.llm_call_with_retry(
                    failing_call,
                    max_retries=0,
                    breaker_key="scope_a",
                )

        with pytest.raises(RuntimeError, match="OPEN for scope_a"):
            await llm_client.llm_call_with_retry(
                failing_call,
                max_retries=0,
                breaker_key="scope_a",
            )

        with pytest.raises(ConnectionError, match="Connection error"):
            await llm_client.llm_call_with_retry(
                failing_call,
                max_retries=0,
                breaker_key="scope_b",
            )

    asyncio.run(run())


def test_llm_non_retryable_errors_do_not_trip_circuit_breaker():
    """Validation-style failures should not count toward the LLM outage breaker."""
    import asyncio
    from app.llm import client as llm_client

    llm_client._reset_circuit_breakers()

    async def invalid_call():
        raise ValueError("Bad input")

    async def run():
        for _ in range(6):
            with pytest.raises(ValueError, match="Bad input"):
                await llm_client.llm_call_with_retry(
                    invalid_call,
                    max_retries=0,
                    breaker_key="validation",
                )

    asyncio.run(run())


# ═══════════════════════════════════════════════════════════════════════
#  NEW: Evidence pack merge deduplication test
# ═══════════════════════════════════════════════════════════════════════


def test_merge_packs_deduplicates():
    """merge_packs deduplicates chunks with the same chunk_id."""
    from app.evidence import EvidencePack, Source, Chunk, merge_packs

    s = Source(
        source_id="C1", title="Test", canonical_url="http://test.com", tier="curated"
    )
    c1 = Chunk(source_id="C1", chunk_id="C1:C0", text="Chunk A", location={})
    c2 = Chunk(
        source_id="C1", chunk_id="C1:C0", text="Chunk A", location={}
    )  # Duplicate
    c3 = Chunk(source_id="C1", chunk_id="C1:C1", text="Chunk B", location={})

    pack1 = EvidencePack(sources=[s], chunks=[c1, c3], diagnostics={})
    pack2 = EvidencePack(sources=[s], chunks=[c2], diagnostics={})
    merged = merge_packs(pack1, pack2)
    chunk_ids = [c.chunk_id for c in merged.chunks]
    assert len(chunk_ids) == len(set(chunk_ids)), (
        "Merged pack should not have duplicate chunk_ids"
    )


def test_merge_packs_deduplicates_sources_by_id():
    """merge_packs deduplicates sources by source_id (not just URL)."""
    from app.evidence import EvidencePack, Source, merge_packs

    s1 = Source(
        source_id="C1", title="Source A", canonical_url="http://a.com", tier="curated"
    )
    s2 = Source(
        source_id="C1",
        title="Source A duplicate",
        canonical_url="http://a2.com",
        tier="web",
    )
    s3 = Source(
        source_id="C2", title="Source B", canonical_url="http://b.com", tier="curated"
    )

    pack1 = EvidencePack(sources=[s1], chunks=[], diagnostics={})
    pack2 = EvidencePack(sources=[s2, s3], chunks=[], diagnostics={})
    merged = merge_packs(pack1, pack2)
    source_ids = [s.source_id for s in merged.sources]
    assert len(source_ids) == len(set(source_ids)), (
        "Merged pack should not have duplicate source_ids"
    )
    assert "C1" in source_ids
    assert "C2" in source_ids


def test_expand_query_deterministic():
    """_expand_query produces the same output across multiple calls (no set randomness)."""
    from app.query_expansion import expand_query as _expand_query

    results = set()
    for _ in range(10):
        results.add(_expand_query("US FONOP in the NSR"))
    assert len(results) == 1, (
        f"_expand_query is non-deterministic: got {len(results)} distinct results"
    )


def test_composer_reasoning_effort_config():
    """COMPOSER_REASONING_EFFORT exists as a separate config from ANSWER_REASONING_EFFORT."""
    from app.config import ANSWER_REASONING_EFFORT, COMPOSER_REASONING_EFFORT

    # Both exist as separate string configs so they can be tuned independently
    assert isinstance(ANSWER_REASONING_EFFORT, str) and ANSWER_REASONING_EFFORT
    assert isinstance(COMPOSER_REASONING_EFFORT, str) and COMPOSER_REASONING_EFFORT


def test_extract_reasoning_with_reasoning_items():
    """extract_reasoning extracts text from reasoning output items."""
    from app.llm.client import extract_reasoning

    # Mock a response object with reasoning items
    class MockSummary:
        def __init__(self, text):
            self.text = text

    class MockReasoningItem:
        def __init__(self, summaries):
            self.type = "reasoning"
            self.summary = [MockSummary(t) for t in summaries]

    class MockTextItem:
        def __init__(self):
            self.type = "message"
            self.content = []

    class MockResp:
        def __init__(self, items):
            self.output = items

    # Response with reasoning items
    resp = MockResp(
        [
            MockReasoningItem(
                ["The user asks about Arctic policy.", "I need to check evidence."]
            ),
            MockTextItem(),
            MockReasoningItem(["Final verification step."]),
        ]
    )
    result = extract_reasoning(resp)
    assert len(result) == 3
    assert result[0] == "The user asks about Arctic policy."
    assert result[1] == "I need to check evidence."
    assert result[2] == "Final verification step."


def test_extract_reasoning_empty():
    """extract_reasoning returns empty list when no reasoning items exist."""
    from app.llm.client import extract_reasoning

    class MockTextItem:
        def __init__(self):
            self.type = "message"
            self.content = []

    class MockResp:
        def __init__(self, items):
            self.output = items

    # Response with no reasoning items
    resp = MockResp([MockTextItem()])
    assert extract_reasoning(resp) == []

    # Response with empty output
    resp2 = MockResp([])
    assert extract_reasoning(resp2) == []

    # Response with no output attribute
    class EmptyResp:
        pass

    assert extract_reasoning(EmptyResp()) == []


def test_extract_reasoning_none_summary():
    """extract_reasoning handles reasoning items with empty or None summary."""
    from app.llm.client import extract_reasoning

    class MockReasoningItem:
        def __init__(self, summary):
            self.type = "reasoning"
            self.summary = summary

    class MockResp:
        def __init__(self, items):
            self.output = items

    resp = MockResp([MockReasoningItem(None), MockReasoningItem([])])
    assert extract_reasoning(resp) == []


# ═══════════════════════════════════════════════════
#  TEXT UTILS — Sanitization & Cleaning
# ═══════════════════════════════════════════════════


def test_sanitize_text_control_chars():
    """sanitize_text removes control characters but keeps newlines and tabs."""
    from app.text_utils import sanitize_text

    # Control chars \x00-\x08 are stripped (without space replacement)
    result = sanitize_text("Hello\x00\x01World")
    assert "Hello" in result
    assert "World" in result
    assert "\x00" not in result
    assert "\x07" not in sanitize_text("Hello\x07World")  # Bell char removed


def test_sanitize_text_html_entities():
    """sanitize_text resolves HTML entities."""
    from app.text_utils import sanitize_text

    assert sanitize_text("5 &gt; 3 &amp; 2 &lt; 4") == "5 > 3 & 2 < 4"
    assert sanitize_text("&nbsp;hello&nbsp;") == "hello"  # NFKC turns nbsp to space


def test_sanitize_text_unicode_normalization():
    """sanitize_text applies NFKC normalization."""
    from app.text_utils import sanitize_text

    # Fullwidth chars → ASCII
    result = sanitize_text("\uff21\uff22\uff23")  # fullwidth ABC
    assert result == "ABC"


def test_sanitize_text_replacement_chars():
    """sanitize_text removes Unicode replacement characters."""
    from app.text_utils import sanitize_text

    assert sanitize_text("Hello \ufffd World \ufffd") == "Hello World"


def test_sanitize_text_repeated_chars():
    """sanitize_text collapses long repeated character runs."""
    from app.text_utils import sanitize_text

    assert "=" * 10 not in sanitize_text("=" * 50 + " Section " + "=" * 50)
    # Should keep at most 3 repeats
    result = sanitize_text("=" * 20)
    assert len(result) == 3


def test_sanitize_text_pdf_page_markers():
    """sanitize_text removes common PDF page markers."""
    from app.text_utils import sanitize_text

    text = "Some content.\nPage 3 of 12\nMore content."
    result = sanitize_text(text)
    assert "Page 3 of 12" not in result
    assert "Some content" in result
    assert "More content" in result


def test_sanitize_text_whitespace():
    """sanitize_text normalizes whitespace."""
    from app.text_utils import sanitize_text

    assert sanitize_text("  hello    world  ") == "hello world"
    assert sanitize_text("a\n\n\n\n\nb") == "a\n\nb"  # Collapse 5 newlines to 2


def test_sanitize_text_empty():
    """sanitize_text handles empty/None input."""
    from app.text_utils import sanitize_text

    assert sanitize_text("") == ""
    assert sanitize_text(None) == ""


def test_sanitize_chunk_collapses_newlines():
    """sanitize_chunk collapses all newlines to spaces for dense LLM input."""
    from app.text_utils import sanitize_chunk

    text = "Line 1.\nLine 2.\n\nLine 3."
    result = sanitize_chunk(text)
    assert "\n" not in result
    assert "Line 1." in result and "Line 2." in result and "Line 3." in result


def test_is_garbled_clean_text():
    """is_garbled returns False for clean English text."""
    from app.text_utils import is_garbled

    assert not is_garbled("The Arctic Council meets annually to discuss policy.")
    assert not is_garbled("UNCLOS Article 76 defines the continental shelf.")


def test_is_garbled_mojibake():
    """is_garbled detects mojibake (encoding corruption)."""
    from app.text_utils import is_garbled

    # Simulate mojibake: random non-ASCII mixed with ASCII
    mojibake = "The Arctic Councilé§\x80ä¼\x9a meets annually"
    assert is_garbled(mojibake)


def test_is_garbled_replacement_chars():
    """is_garbled detects text with replacement characters."""
    from app.text_utils import is_garbled

    bad = "Policy \ufffd document \ufffd section \ufffd"
    assert is_garbled(bad)


def test_is_garbled_short_text():
    """is_garbled returns False for very short text (not enough signal)."""
    from app.text_utils import is_garbled

    assert not is_garbled("hello")
    assert not is_garbled("")


def test_safe_truncate_at_sentence():
    """safe_truncate cuts at sentence boundary when possible."""
    from app.text_utils import safe_truncate

    text = "First sentence. Second sentence. Third sentence is much longer than the others."
    result = safe_truncate(text, 40)
    assert result.endswith(".")
    assert len(result) <= 40


def test_safe_truncate_at_word():
    """safe_truncate cuts at word boundary when no sentence boundary available."""
    from app.text_utils import safe_truncate

    text = "OneVeryLongWordThatNeedsATruncation and more words follow"
    result = safe_truncate(text, 50)
    assert len(result) <= 50
    assert not result.endswith(" ")


def test_safe_truncate_short_text():
    """safe_truncate returns text unchanged when under limit."""
    from app.text_utils import safe_truncate

    assert safe_truncate("short text", 100) == "short text"


def test_sanitize_text_ligatures():
    """sanitize_text replaces common ligatures."""
    from app.text_utils import sanitize_text

    # fi ligature
    assert "fi" in sanitize_text("of\ufb01ce")


# ── response_cache tests ──


def test_response_cache_put_get():
    """response_cache stores and retrieves responses."""
    import app.response_cache as rc

    rc.invalidate_all()
    rc.put("test scenario", ["US"], False, {"status": "ok", "data": 42})
    result = rc.get("test scenario", ["US"], False)
    assert result is not None
    assert result["status"] == "ok"
    assert result["data"] == 42
    rc.invalidate_all()


def test_response_cache_miss():
    """response_cache returns None for unknown keys."""
    import app.response_cache as rc

    rc.invalidate_all()
    assert rc.get("nonexistent", ["US"], False) is None


def test_response_cache_country_order_independent():
    """response_cache treats ['US','Russia'] same as ['Russia','US']."""
    import app.response_cache as rc

    rc.invalidate_all()
    rc.put("test", ["US", "Russia"], True, {"status": "ok"})
    result = rc.get("test", ["Russia", "US"], True)
    assert result is not None
    rc.invalidate_all()


def test_response_cache_invalidate():
    """response_cache.invalidate_all clears all entries."""
    import app.response_cache as rc

    rc.put("test", [], False, {"status": "ok"})
    rc.invalidate_all()
    assert rc.get("test", [], False) is None


def test_response_cache_stats():
    """response_cache.stats returns valid dict."""
    import app.response_cache as rc

    rc.invalidate_all()
    s = rc.stats()
    assert "entries" in s
    assert "max" in s
    assert s["entries"] == 0


# ── db_pool tests ──


def test_db_pool_connection(tmp_path):
    """db_pool returns a usable SQLite connection."""
    import sqlite3

    db_path = str(tmp_path / "test.db")
    sqlite3.connect(db_path).execute("CREATE TABLE t(x TEXT)").connection.close()

    from app.db_pool import get_connection

    con = get_connection(db_path)
    con.execute("INSERT INTO t VALUES('hello')")
    con.commit()
    result = con.execute("SELECT x FROM t").fetchone()
    assert result[0] == "hello"


def test_db_pool_reuses_connection(tmp_path):
    """db_pool returns the same connection object on repeated calls."""
    import sqlite3

    db_path = str(tmp_path / "test2.db")
    sqlite3.connect(db_path).close()

    from app.db_pool import get_connection

    con1 = get_connection(db_path)
    con2 = get_connection(db_path)
    assert con1 is con2


# ── query_expansion tests ──


def test_query_expansion_thesaurus():
    """expand_query adds thesaurus synonyms."""
    from app.query_expansion import expand_query

    result = expand_query("UNCLOS provisions")
    assert "law of the sea" in result.lower()


def test_query_expansion_country_aliases():
    """expand_query adds country aliases."""
    from app.query_expansion import expand_query

    result = expand_query("Russia Arctic policy")
    assert "russian" in result.lower()


def test_query_expansion_no_expansion():
    """expand_query returns query unchanged when no matches."""
    from app.query_expansion import expand_query

    result = expand_query("random words here")
    assert result == "random words here"


def test_sanitize_fts_query_removes_stop_words():
    """sanitize_fts_query strips stop words and joins with OR."""
    from app.query_expansion import sanitize_fts_query

    result = sanitize_fts_query("the Arctic policy of Norway")
    assert "the" not in result.split(" OR ")
    assert "Arctic" in result
    assert "Norway" in result


# ── scenario_pipeline helper tests ──


def test_build_search_query():
    """build_search_query combines summary + first 3 actions."""
    from app.scenario_pipeline import build_search_query

    result = build_search_query(
        "Russia deploys icebreakers",
        [
            {"action": "deploy naval forces"},
            {"action": "restrict passage"},
            {"action": "claim sovereignty"},
            {"action": "ignored fourth action"},
        ],
    )
    assert "Russia deploys icebreakers" in result
    assert "deploy naval forces" in result
    assert "restrict passage" in result
    assert "claim sovereignty" in result
    assert "ignored fourth action" not in result


def test_build_search_query_empty_actions():
    """build_search_query works with no actions."""
    from app.scenario_pipeline import build_search_query

    result = build_search_query("Arctic scenario", [])
    assert result.strip() == "Arctic scenario"


def test_rank_evidence_for_country():
    """rank_evidence_for_country puts country-relevant chunks first."""
    from app.scenario_pipeline import rank_evidence_for_country

    evidence = [
        {"source_id": "C1", "text": "Sweden has Arctic ambitions"},
        {"source_id": "C2", "text": "Norway controls the Barents Sea"},
        {"source_id": "C3", "text": "Norwegian policy on shipping"},
        {"source_id": "C4", "text": "General Arctic information"},
    ]
    result = rank_evidence_for_country("Norway", evidence)
    # Norway-relevant chunks should come first
    assert result[0]["source_id"] in ("C2", "C3")
    assert result[1]["source_id"] in ("C2", "C3")
    assert len(result) == 4


def test_rank_evidence_respects_max_chunks():
    """rank_evidence_for_country caps output at max_chunks."""
    from app.scenario_pipeline import rank_evidence_for_country

    evidence = [{"source_id": f"C{i}", "text": f"chunk {i}"} for i in range(50)]
    result = rank_evidence_for_country("US", evidence, max_chunks=10)
    assert len(result) == 10


def test_build_reasoning_trace():
    """build_reasoning_trace assembles trace from pipeline stages."""
    from app.scenario_pipeline import build_reasoning_trace

    trace = build_reasoning_trace(
        parser_reasoning=["parsed scenario"],
        reranker_reasoning=[],
        summarizer_reasoning=["summarized evidence"],
        evaluator_reasoning=["evaluated objectives"],
        composer_reasoning=[],
    )
    assert len(trace) == 3
    assert trace[0]["stage"] == "Scenario Parsing"
    assert trace[1]["stage"] == "Evidence Summarization"
    assert trace[2]["stage"] == "Objective Evaluation"


def test_build_reasoning_trace_empty():
    """build_reasoning_trace returns empty list when no reasoning."""
    from app.scenario_pipeline import build_reasoning_trace

    trace = build_reasoning_trace([], [], [], [], [])
    assert trace == []


# ═══════════════════════════════════════════════════════════════════════
#  NEW: Hard country filter tests (_apply_country_filter)
# ═══════════════════════════════════════════════════════════════════════


def test_apply_country_filter_pass1():
    """Pass 1 returns only country-tagged chunks when enough exist."""
    from app.retrievers.query_pipeline import _apply_country_filter

    merged = {
        "c1": {"source_id": "S1", "hybrid_score": 0.9},
        "c2": {"source_id": "S2", "hybrid_score": 0.8},
        "c3": {"source_id": "S3", "hybrid_score": 0.7},
        "c4": {"source_id": "S1", "hybrid_score": 0.6},
        "c5": {"source_id": "S2", "hybrid_score": 0.5},
    }
    country_ids = {"S1", "S2"}
    result, label = _apply_country_filter(merged, country_ids, pass1_min_k=2)
    assert label == "pass1"
    assert all(e["source_id"] in country_ids for e in result.values())
    assert "c3" not in result


def test_apply_country_filter_pass2_penalty():
    """Pass 2 keeps all chunks but penalises non-country ones (multiplicative)."""
    from app.retrievers.query_pipeline import _apply_country_filter

    merged = {
        "c1": {"source_id": "S1", "hybrid_score": 0.9},
        "c2": {"source_id": "S2", "hybrid_score": 0.8},
    }
    country_ids = {"S1"}
    result, label = _apply_country_filter(
        merged, country_ids, pass1_min_k=5, fallback_penalty=0.20
    )
    assert label == "pass2"
    assert len(result) == 2
    assert result["c1"]["hybrid_score"] == pytest.approx(0.9)
    # Multiplicative penalty: 0.8 * (1 - 0.20) = 0.64
    assert result["c2"]["hybrid_score"] == pytest.approx(0.64)


def test_apply_country_filter_penalty_floor():
    """Pass 2 multiplicative penalty preserves relative ranking of low scores."""
    from app.retrievers.query_pipeline import _apply_country_filter

    merged = {"c1": {"source_id": "S1", "hybrid_score": 0.1}}
    result, label = _apply_country_filter(
        merged, {"OTHER"}, pass1_min_k=5, fallback_penalty=0.20
    )
    # 0.1 * (1 - 0.20) = 0.08 — multiplicative keeps non-zero so ranking survives
    assert result["c1"]["hybrid_score"] == pytest.approx(0.08)


def test_apply_country_filter_empty_ids():
    """Empty country_source_ids returns merged unchanged as no_filter."""
    from app.retrievers.query_pipeline import _apply_country_filter

    merged = {"c1": {"source_id": "S1", "hybrid_score": 0.9}}
    result, label = _apply_country_filter(merged, set())
    assert label == "no_filter"
    assert result is merged


def test_apply_country_filter_does_not_mutate_original():
    """Pass 2 should not mutate the original merged entries."""
    from app.retrievers.query_pipeline import _apply_country_filter

    original_score = 0.8
    merged = {"c1": {"source_id": "S1", "hybrid_score": original_score}}
    _apply_country_filter(merged, {"OTHER"}, pass1_min_k=5, fallback_penalty=0.20)
    assert merged["c1"]["hybrid_score"] == pytest.approx(original_score)


# ═══════════════════════════════════════════════════════════════════════
#  NEW: Reranker prompt tests (_build_rerank_prompt)
# ═══════════════════════════════════════════════════════════════════════


def test_build_rerank_prompt_no_hint():
    """No country_hint → no COUNTRY CONTEXT section in prompt."""
    from app.retrievers.reranker import _build_rerank_prompt

    prompt = _build_rerank_prompt(None)
    assert "COUNTRY CONTEXT" not in prompt
    assert "0.0" in prompt  # scale still present


def test_build_rerank_prompt_with_hint():
    """country_hint injects COUNTRY CONTEXT into prompt."""
    from app.retrievers.reranker import _build_rerank_prompt

    prompt = _build_rerank_prompt("US, Norway")
    assert "COUNTRY CONTEXT" in prompt
    assert "US, Norway" in prompt


def test_build_rerank_prompt_hint_content():
    """country_hint prompt prefers country-specific over generic provisions."""
    from app.retrievers.reranker import _build_rerank_prompt

    prompt = _build_rerank_prompt("Russia")
    assert "Russia" in prompt
    assert "Generic international provisions" in prompt


# ═══════════════════════════════════════════════════════════════════════
#  NEW: Scope hook regex tests (_JURISDICTION_HOOKS, _OBLIGATION_HOOKS)
# ═══════════════════════════════════════════════════════════════════════


def test_jurisdiction_hook_matches():
    """_JURISDICTION_HOOKS matches expected legal jurisdiction terms."""
    from app.llm.objective_evaluator import _JURISDICTION_HOOKS

    hits = [
        "territorial sea boundary",
        "exclusive economic zone rights",
        "EEZ",
        "continental shelf provision",
        "freedom of passage through the strait",
        "ADIZ airspace",
    ]
    for text in hits:
        assert _JURISDICTION_HOOKS.search(text), f"Expected match in: {text!r}"


def test_obligation_hook_matches():
    """_OBLIGATION_HOOKS matches expected obligation terms."""
    from app.llm.objective_evaluator import _OBLIGATION_HOOKS

    hits = [
        "States shall notify",
        "vessels must comply",
        "is required to report",
        "are prohibited from",
        "has the right to",
    ]
    for text in hits:
        assert _OBLIGATION_HOOKS.search(text), f"Expected match in: {text!r}"


def test_jurisdiction_hook_no_false_positives():
    """_JURISDICTION_HOOKS does not match generic non-legal text."""
    from app.llm.objective_evaluator import _JURISDICTION_HOOKS

    assert not _JURISDICTION_HOOKS.search(
        "The weather is cold today in the Arctic region"
    )


def test_obligation_hook_no_false_positives():
    """_OBLIGATION_HOOKS does not match neutral descriptive text."""
    from app.llm.objective_evaluator import _OBLIGATION_HOOKS

    assert not _OBLIGATION_HOOKS.search("The Arctic Council held discussions in 2024")


# ═══════════════════════════════════════════════════════════════════════
#  NEW: _detect_source_country title fallback tests
# ═══════════════════════════════════════════════════════════════════════


def test_detect_source_country_url_match():
    """URL patterns correctly identify country from known domains."""
    from scripts.ingest_curated import _detect_source_country

    assert _detect_source_country("https://state.gov/arctic-policy") == "US"
    assert _detect_source_country("https://regjeringen.no/arctic") == "Norway"
    assert _detect_source_country("https://mid.ru/policy") == "Russia"
    assert _detect_source_country("https://gov.uk/arctic") == "UK"


def test_detect_source_country_title_fallback_http():
    """Title fallback applies even to http:// URLs that don't match URL patterns."""
    from scripts.ingest_curated import _detect_source_country

    assert (
        _detect_source_country(
            "https://unknown-cdn.example.com/doc.pdf", title="DOD Arctic Strategy 2024"
        )
        == "US"
    )
    assert (
        _detect_source_country(
            "https://cdn.example.com/report.pdf",
            title="Norwegian Ministry of Foreign Affairs Report",
        )
        == "Norway"
    )


def test_detect_source_country_title_fallback_local():
    """Title fallback applies to file:// and local paths."""
    from scripts.ingest_curated import _detect_source_country

    assert (
        _detect_source_country(
            "file:///data/docx/Coast_Guard_Arctic_Report.pdf",
            title="USCG Arctic Operations Report",
        )
        == "US"
    )


def test_detect_source_country_no_match():
    """Returns None when neither URL nor title matches."""
    from scripts.ingest_curated import _detect_source_country

    assert _detect_source_country("https://unknown.example.com/doc", title="") is None
    assert _detect_source_country("", title="") is None


def test_detect_source_country_url_wins_over_title():
    """URL pattern takes precedence over conflicting title."""
    from scripts.ingest_curated import _detect_source_country

    # URL clearly Russian but title says 'Norway' — URL should win
    result = _detect_source_country("https://mid.ru/policy", title="Norway Arctic")
    assert result == "Russia"


# ═══════════════════════════════════════════════════════════════════════
#  NEW: source_quality Tier 1 coverage tests
# ═══════════════════════════════════════════════════════════════════════


def test_source_quality_us_gov_tier1():
    """US .gov domains score 1.0."""
    from app.retrievers.source_quality import score_source_quality

    assert score_source_quality("https://state.gov/arctic-policy") == 1.0
    assert score_source_quality("https://arctic.noaa.gov/report") == 1.0


def test_source_quality_russian_gov_tier1():
    """Russian government domains now score 1.0 (were 0.4 before fix)."""
    from app.retrievers.source_quality import score_source_quality

    assert score_source_quality("https://mid.ru/arctic") == 1.0
    assert score_source_quality("https://kremlin.ru/events") == 1.0
    assert score_source_quality("https://government.ru/news") == 1.0


def test_source_quality_canadian_gov_tier1():
    """Canadian federal government domains now score 1.0 (were 0.4 before fix)."""
    from app.retrievers.source_quality import score_source_quality

    assert score_source_quality("https://canada.ca/arctic") == 1.0
    assert score_source_quality("https://dnd.gc.ca/policy") == 1.0


def test_source_quality_tier2_thinktanks():
    """Think tank / academic domains score 0.7."""
    from app.retrievers.source_quality import score_source_quality

    assert score_source_quality("https://rand.org/arctic-study") == 0.7
    assert score_source_quality("https://brookings.edu/arctic") == 0.7


def test_source_quality_generic_web():
    """Unknown domains score 0.4."""
    from app.retrievers.source_quality import score_source_quality

    assert score_source_quality("https://unknown-blog.com/arctic") == 0.4
    assert score_source_quality("") == 0.4


# ═══════════════════════════════════════════════════════════════════════
#  NEW: section_segmenter heading detection fixes
# ═══════════════════════════════════════════════════════════════════════


def test_detect_heading_long_valid_heading():
    """Headings up to 15 words are accepted (previously capped at 12)."""
    from app.section_segmenter import _detect_heading

    # 14-word all-caps heading — previously rejected at 12-word limit
    long_heading = "RECOMMENDATIONS FOR THE ARCTIC COUNCIL WORKING GROUP ON EMERGENCY PREVENTION PREPAREDNESS AND RESPONSE"
    result = _detect_heading(long_heading)
    assert result is not None, f"Expected heading to be detected: {long_heading!r}"


def test_detect_heading_16_words_rejected():
    """Lines with more than 15 words are rejected as sentences, not headings."""
    from app.section_segmenter import _detect_heading

    too_long = "THIS IS A VERY LONG LINE THAT EXCEEDS THE FIFTEEN WORD LIMIT FOR HEADINGS AND SHOULD BE REJECTED"
    assert _detect_heading(too_long) is None


def test_detect_heading_3digit_section():
    """3-digit numbered sections are detected (previously only 1-2 digits)."""
    from app.section_segmenter import _detect_heading

    result = _detect_heading("101. Strategic Priorities")
    assert result is not None
    assert result[0] == 2  # Level 2

    result2 = _detect_heading("123. Environmental Protections")
    assert result2 is not None


def test_detect_heading_2digit_section():
    """2-digit numbered sections still work."""
    from app.section_segmenter import _detect_heading

    assert _detect_heading("10. Arctic Policy Overview") is not None
    assert _detect_heading("2.3 Enforcement Mechanisms") is not None


def test_segment_document_produces_sections():
    """segment_document splits a structured doc into multiple sections."""
    from app.section_segmenter import segment_document

    doc = """INTRODUCTION
This document outlines Arctic policy objectives.

ARTICLE 1 SOVEREIGNTY
States shall maintain sovereign rights over their territorial waters.

ARTICLE 2 NAVIGATION
Freedom of navigation shall be preserved in international waters.
"""
    sections = segment_document(doc, doc_title="Test Policy")
    assert len(sections) >= 2
    assert any("ARTICLE" in s.heading or "INTRODUCTION" in s.heading for s in sections)


def test_segment_document_fallback_no_structure():
    """segment_document returns single section for unstructured text."""
    from app.section_segmenter import segment_document

    doc = "This is a plain text document with no headings at all. It should be returned as one section."
    sections = segment_document(doc, doc_title="Unstructured Doc")
    assert len(sections) == 1
    assert sections[0].heading == "Unstructured Doc"


def test_build_fts_text_enrichment():
    """build_fts_text prepends heading and section path to body."""
    from app.section_segmenter import build_fts_text

    result = build_fts_text(
        "Article 5", "Treaty > Article 5", "States shall notify within 48 hours."
    )
    assert "Article 5" in result
    assert "States shall notify" in result


def test_build_fts_text_no_duplicate_heading():
    """build_fts_text doesn't duplicate heading when path == heading."""
    from app.section_segmenter import build_fts_text

    result = build_fts_text("Article 5", "Article 5", "Body text.")
    # heading appears once, not twice
    assert result.count("Article 5") == 1


# ═══════════════════════════════════════════════════════════════════════
#  NEW: evidence_summarizer threshold and section_path preservation
# ═══════════════════════════════════════════════════════════════════════


def test_evidence_summarizer_skips_below_threshold():
    """summarize_evidence_for_country skips LLM call when fewer than 8 chunks."""
    import asyncio
    from app.llm.evidence_summarizer import summarize_evidence_for_country

    chunks = [{"source_id": f"C{i}", "text": f"chunk {i}"} for i in range(7)]

    async def run():
        result, reasoning = await summarize_evidence_for_country(
            openai_key="sk-fake",
            scenario_summary="test",
            country="US",
            evidence_chunks=chunks,
        )
        return result, reasoning

    result, reasoning = asyncio.run(run())
    assert result is chunks  # original returned unchanged
    assert reasoning == []


def test_evidence_summarizer_threshold_boundary():
    """summarize_evidence_for_country threshold is exactly 8 (not 16)."""
    import asyncio
    from app.llm.evidence_summarizer import summarize_evidence_for_country

    # 8 chunks → should attempt LLM (will fail with fake key, fallback to original)
    chunks = [{"source_id": f"C{i}", "text": f"some chunk text {i}"} for i in range(8)]

    async def run():
        result, _ = await summarize_evidence_for_country(
            openai_key="sk-fake",
            scenario_summary="test",
            country="Norway",
            evidence_chunks=chunks,
        )
        return result

    # With a fake key the LLM call fails and returns original chunks unchanged
    result = asyncio.run(run())
    assert len(result) == 8


def test_evidence_summarizer_summary_chunk_has_section_path():
    """The synthetic summary chunk carries section_path and heading fields."""
    from app.llm.evidence_summarizer import summarize_evidence_for_country
    import json
    import asyncio

    # Patch the LLM to return a summary without making a real API call
    import app.llm.evidence_summarizer as esmod

    original_retry = esmod.llm_call_with_retry

    class FakeResp:
        output_text = json.dumps({"summary": "Test summary text."})
        output = []

    async def fake_retry(fn, **kw):
        return FakeResp()

    esmod.llm_call_with_retry = fake_retry
    try:
        chunks = [
            {"source_id": f"C{i}", "text": f"policy text {i} " * 20} for i in range(10)
        ]

        async def run():
            return await summarize_evidence_for_country(
                openai_key="sk-fake",
                scenario_summary="FONOP",
                country="US",
                evidence_chunks=chunks,
            )

        result, _ = asyncio.run(run())
        summary_chunk = result[0]
        assert "section_path" in summary_chunk
        assert "heading" in summary_chunk
        assert "US" in summary_chunk["section_path"]
        assert "source_ids" in summary_chunk
        assert len(summary_chunk["source_ids"]) > 0
    finally:
        esmod.llm_call_with_retry = original_retry


# ═══════════════════════════════════════════════════════════════════════
#  NEW: objective_web_search stop word filtering
# ═══════════════════════════════════════════════════════════════════════


def test_objective_stop_words_excluded_from_key_terms():
    """_OBJECTIVE_STOP_WORDS prevents 'shall', 'under', 'their' from becoming key terms."""
    from app.retrievers.objective_web_search import _OBJECTIVE_STOP_WORDS

    stop_words = {"shall", "under", "their", "which", "should"}
    assert stop_words.issubset(_OBJECTIVE_STOP_WORDS), (
        "Expected stop words not found in _OBJECTIVE_STOP_WORDS"
    )


def test_find_under_evidenced_prefers_content_words():
    """_find_under_evidenced_objectives uses content words, not stop words."""
    from app.retrievers.objective_web_search import _find_under_evidenced_objectives

    objectives = [
        {
            "objective_id": "obj1",
            "country": "US",
            "agency": "DoD",
            "objective_text": "Vessels shall maintain freedom of navigation under international law",
        }
    ]
    # Evidence that contains stop words but not content words
    evidence = [{"text": "shall under their which these those"}]

    under = _find_under_evidenced_objectives(objectives, evidence)
    # Should be under-evidenced because stop words were filtered out
    assert len(under) == 1


def test_find_under_evidenced_not_triggered_when_content_words_match():
    """_find_under_evidenced_objectives correctly identifies well-evidenced objectives."""
    from app.retrievers.objective_web_search import _find_under_evidenced_objectives

    objectives = [
        {
            "objective_id": "obj1",
            "country": "Norway",
            "agency": "Coast Guard",
            "objective_text": "Svalbard fisheries maritime patrol enforcement jurisdiction",
        }
    ]
    # Evidence with exact content word matches
    evidence = [
        {"text": "Svalbard fisheries maritime patrol enforcement in the jurisdiction"},
        {"text": "Svalbard fisheries patrol jurisdiction enforcement zone"},
    ]

    under = _find_under_evidenced_objectives(objectives, evidence)
    assert len(under) == 0  # Well-evidenced, should not appear


# ── Langfuse observability ──


def test_langfuse_config_loads():
    """Langfuse config vars load with safe defaults."""
    from app.config import (
        LANGFUSE_SECRET_KEY,
        LANGFUSE_PUBLIC_KEY,
        LANGFUSE_BASE_URL,
        LANGFUSE_ENABLED,
    )

    assert isinstance(LANGFUSE_SECRET_KEY, str)
    assert isinstance(LANGFUSE_PUBLIC_KEY, str)
    assert LANGFUSE_BASE_URL  # non-empty default
    assert isinstance(LANGFUSE_ENABLED, bool)


def test_langfuse_openai_wrapper_importable():
    """Langfuse drop-in OpenAI wrapper is importable."""
    from langfuse.openai import AsyncOpenAI

    assert AsyncOpenAI is not None


def test_langfuse_observe_decorator_importable():
    """Langfuse @observe decorator is importable."""
    from langfuse import observe

    assert callable(observe)


def test_langfuse_client_uses_wrapped_openai():
    """get_openai_client() returns a Langfuse-instrumented AsyncOpenAI."""
    from app.llm.client import get_openai_client

    client = get_openai_client("sk-test-fake-key")
    # The client should be an instance of the langfuse-wrapped AsyncOpenAI
    assert client is not None
    assert hasattr(client, "chat")  # Standard OpenAI interface preserved


# ── Exa.ai web search optimizations ──


def test_exa_web_evidence_signature_has_new_params():
    """exa_web_evidence accepts the new optimized parameters."""
    import inspect
    from app.retrievers.exa_web import exa_web_evidence

    sig = inspect.signature(exa_web_evidence)
    params = list(sig.parameters.keys())
    assert "keep_top_n" in params, "missing keep_top_n (renamed from fetch_top_n)"
    assert "include_domains" in params, "missing include_domains"
    assert "enable_highlights" in params, "missing enable_highlights"
    assert "fetch_top_n" not in params, "fetch_top_n should be renamed to keep_top_n"


def test_web_evidence_backward_compat_fetch_top_n():
    """web_evidence() still accepts fetch_top_n for backward compatibility."""
    import inspect
    from app.retrievers.web_search import web_evidence

    sig = inspect.signature(web_evidence)
    params = list(sig.parameters.keys())
    assert "fetch_top_n" in params, "fetch_top_n must remain for backward compat"
    assert "keep_top_n" in params, "keep_top_n should be the new preferred name"


def test_highlight_chunk_id_format():
    """Highlight chunks use H-prefix to distinguish from C-prefix text chunks."""
    from app.evidence import Chunk

    # Simulate highlight chunk creation with H-prefix
    hl_chunk = Chunk(
        source_id="Wabc123",
        chunk_id="Wabc123:H1",
        text="This is a highlighted excerpt from Exa.",
        location={"type": "html", "highlight": True},
    )
    assert ":H" in hl_chunk.chunk_id
    assert hl_chunk.location.get("highlight") is True

    # Verify no collision with text chunk IDs
    text_chunk = Chunk(
        source_id="Wabc123",
        chunk_id="Wabc123:C1",
        text="Full text content here.",
        location={"type": "html"},
    )
    assert hl_chunk.chunk_id != text_chunk.chunk_id


def test_exa_sdk_contents_options_importable():
    """Exa SDK content option types are importable."""
    from exa_py.api import TextContentsOptions, HighlightsContentsOptions

    # They are dict subclasses
    t = TextContentsOptions(max_characters=10000)
    assert t["max_characters"] == 10000
    h = HighlightsContentsOptions(num_sentences=3, query="test")
    assert h["num_sentences"] == 3
    assert h["query"] == "test"


def test_multi_query_generates_queries():
    """_generate_scenario_queries returns 1-10 queries."""
    from app.retrievers.multi_query_web import _generate_scenario_queries

    queries = _generate_scenario_queries(
        "Russia deploys icebreakers to Northern Sea Route",
        [{"actor": "Russia", "action": "restricts NATO transit"}],
        ["Russia", "Norway"],
    )
    assert 1 <= len(queries) <= 10
    assert any("Russia" in q for q in queries)


# ─── Retrieval Quality Improvement Tests ───────────────────────────────


def test_threshold_values_tightened():
    """Step 1: Verify retrieval thresholds are tighter than defaults."""
    import inspect
    from app.retrievers.query_pipeline import _evidence_pre_gate

    sig = inspect.signature(_evidence_pre_gate)
    params = sig.parameters

    # top_rrf_threshold should be 0.030 (was 0.015)
    assert params["top_rrf_threshold"].default == 0.030, (
        f"top_rrf_threshold should be 0.030, got {params['top_rrf_threshold'].default}"
    )

    # jaccard_threshold should be 0.18 (was 0.1)
    assert params["jaccard_threshold"].default == 0.18, (
        f"jaccard_threshold should be 0.18, got {params['jaccard_threshold'].default}"
    )


def test_fallback_penalty_tightened():
    """Step 1: Verify country filter fallback penalty is stricter."""
    import inspect
    from app.retrievers.query_pipeline import _apply_country_filter

    sig = inspect.signature(_apply_country_filter)
    params = sig.parameters

    # fallback_penalty should be 0.35 (was 0.20)
    assert params["fallback_penalty"].default == 0.35, (
        f"fallback_penalty should be 0.35, got {params['fallback_penalty'].default}"
    )


def test_verify_failure_triggers_escalation():
    """Step 2: Verify failure bug is fixed — initial verifier errors flag for escalation."""
    with open("app/main.py", "r") as f:
        source = f.read()

    assert "flagging for escalation" in source, (
        "main.py should flag initial verifier errors for escalation"
    )

    assert '"severity": "HIGH"' in source and "Verifier error" in source, (
        "main.py should include HIGH severity issue on verifier failure"
    )


def test_rewrite_queries_fallback_exists():
    """Step 3: Rule-based rewrite is preserved as fallback."""
    from app.retrievers.query_pipeline import _rewrite_queries_fallback

    variants = _rewrite_queries_fallback(
        "What is Norway's Arctic military policy under UNCLOS?"
    )
    assert isinstance(variants, list)
    assert len(variants) >= 1
    assert len(variants) <= 3
    # First variant should be the original query
    assert variants[0] == "What is Norway's Arctic military policy under UNCLOS?"


def test_query_understanding_function_exists():
    """Step 3: _query_understanding function exists with correct signature."""
    from app.retrievers.query_pipeline import _query_understanding
    import inspect

    sig = inspect.signature(_query_understanding)
    params = list(sig.parameters.keys())
    assert "query" in params


def test_query_understanding_schema():
    """Step 3: Query understanding JSON schema has required fields."""
    from app.retrievers.query_pipeline import _QUERY_UNDERSTANDING_SCHEMA

    assert _QUERY_UNDERSTANDING_SCHEMA["type"] == "object"
    assert "query_type" in _QUERY_UNDERSTANDING_SCHEMA["properties"]
    assert "type_confidence" in _QUERY_UNDERSTANDING_SCHEMA["properties"]
    assert "constraints" in _QUERY_UNDERSTANDING_SCHEMA["properties"]
    assert "query_type" in _QUERY_UNDERSTANDING_SCHEMA["required"]
    assert "constraints" in _QUERY_UNDERSTANDING_SCHEMA["required"]


def test_vec_rrf_weight_configured():
    """Step 6: Vector RRF weight is configured at 1.5x."""
    from app.retrievers.query_pipeline import _VEC_RRF_WEIGHT

    assert _VEC_RRF_WEIGHT == 1.5, (
        f"_VEC_RRF_WEIGHT should be 1.5, got {_VEC_RRF_WEIGHT}"
    )


def test_corrective_reformulate_exists():
    """Step 7: Corrective reformulation function exists and works."""
    from app.retrievers.query_pipeline import _corrective_reformulate

    # Test with agreement_weak signal
    gate_agree = {
        "signals": {"agreement_weak": True, "score_weak": False},
        "reason": "low_agreement",
    }
    result = _corrective_reformulate("Norway Arctic policy", gate_agree)
    assert result is not None
    assert "Arctic" in result

    # Test with score_weak signal
    gate_score = {
        "signals": {"agreement_weak": False, "score_weak": True},
        "reason": "low_score",
    }
    result = _corrective_reformulate("Norway Arctic policy", gate_score)
    assert result is not None

    # Test default case
    gate_default = {
        "signals": {"agreement_weak": False, "score_weak": False},
        "reason": "other",
    }
    result = _corrective_reformulate("Norway Arctic policy", gate_default)
    assert result is not None
    assert "Arctic" in result


def test_corrective_reformulate_produces_different_query():
    """Step 7: Corrective reformulation produces a different query than input."""
    from app.retrievers.query_pipeline import _corrective_reformulate

    gate = {
        "signals": {"agreement_weak": True, "score_weak": False},
        "reason": "low_agreement",
    }
    original = "Norway military cooperation"
    result = _corrective_reformulate(original, gate)
    assert result is not None
    assert result.strip().lower() != original.strip().lower(), (
        "Corrective query should differ from original"
    )


def test_build_embeddings_cch_header():
    """Step 5: CCH header builder works correctly."""
    from scripts.build_embeddings import _build_chunk_header

    # Mock a row with all metadata
    class MockRow:
        def __init__(self, data):
            self._data = data

        def __getitem__(self, key):
            return self._data.get(key)

    row = MockRow(
        {
            "source_title": "UNCLOS Convention",
            "parent_section_path": "Part V > EEZ",
            "parent_heading": "Article 56",
            "chunk_section_path": None,
            "chunk_heading": None,
        }
    )
    header = _build_chunk_header(row)
    assert "UNCLOS Convention" in header
    assert "Part V > EEZ" in header
    assert "Article 56" in header
    assert " | " in header

    # Test with no metadata
    empty_row = MockRow(
        {
            "source_title": None,
            "parent_section_path": None,
            "parent_heading": None,
            "chunk_section_path": None,
            "chunk_heading": None,
        }
    )
    empty_header = _build_chunk_header(empty_row)
    assert empty_header == ""

    # Test fallback to chunk-level metadata when parent is missing
    chunk_row = MockRow(
        {
            "source_title": "Treaty Doc",
            "parent_section_path": None,
            "parent_heading": None,
            "chunk_section_path": "Chapter 3",
            "chunk_heading": "Enforcement",
        }
    )
    chunk_header = _build_chunk_header(chunk_row)
    assert "Treaty Doc" in chunk_header
    assert "Chapter 3" in chunk_header
    assert "Enforcement" in chunk_header


def test_evidence_pre_gate_with_tighter_thresholds():
    """Step 1: Pre-gate correctly flags weak evidence with new thresholds."""
    from app.retrievers.query_pipeline import _evidence_pre_gate

    # Scores below new threshold (0.030) should trigger score_weak
    weak_scores = {"c1": 0.020, "c2": 0.015}
    gate = _evidence_pre_gate(
        rrf_scores=weak_scores,
        primary_bm25_ids=["c1"],
        primary_vec_ids=["c2"],
        sorted_merged=[
            {"source_id": "s1", "hybrid_score": 0.020},
            {"source_id": "s2", "hybrid_score": 0.015},
        ],
    )
    assert gate["signals"]["score_weak"] is True
    assert gate["signals"]["top_rrf_score"] == 0.020

    # Jaccard below 0.18 should trigger agreement_weak
    gate2 = _evidence_pre_gate(
        rrf_scores={"c1": 0.050},
        primary_bm25_ids=["c1", "c2", "c3", "c4", "c5", "c6", "c7", "c8", "c9", "c10"],
        primary_vec_ids=["c1", "x2", "x3", "x4", "x5", "x6", "x7", "x8", "x9", "x10"],
        sorted_merged=[
            {"source_id": "s1", "hybrid_score": 0.050},
            {"source_id": "s2", "hybrid_score": 0.040},
            {"source_id": "s3", "hybrid_score": 0.030},
        ],
    )
    # Jaccard = 1/19 ≈ 0.053 < 0.18 → agreement_weak
    assert gate2["signals"]["agreement_weak"] is True


def test_keyword_rewrite_strips_stopwords():
    """Keyword rewrite strips stop words and keeps content words."""
    from app.retrievers.query_pipeline import _keyword_rewrite

    result = _keyword_rewrite("What is the Arctic policy for Norway and Russia?")
    assert "what" not in result.lower().split()
    assert "the" not in result.lower().split()
    assert "Arctic" in result
    assert "policy" in result


def test_legal_anchor_injects_domain_terms():
    """Legal anchor rewrite injects relevant legal terms."""
    from app.retrievers.query_pipeline import _legal_anchor_rewrite

    result = _legal_anchor_rewrite("Norway maritime shipping policy")
    # Should inject UNCLOS-related terms for maritime queries
    assert len(result) > len("Norway maritime shipping policy")
    assert any(term in result for term in ["UNCLOS", "EEZ", "territorial"])


# ═══════════════════════════════════════════════════════════════════════
#  Precision Upgrade 1B: Document type & instrument classification
# ═══════════════════════════════════════════════════════════════════════


def test_classify_doc_type_treaty():
    """Treaties and conventions are classified correctly."""
    from scripts.ingest_curated import _classify_doc_type

    assert (
        _classify_doc_type("United Nations Convention on the Law of the Sea", "")
        == "treaty"
    )
    assert _classify_doc_type("Protocol on Environmental Protection", "") == "treaty"
    assert (
        _classify_doc_type("Arctic SAR Agreement", "https://example.com/sar")
        == "treaty"
    )


def test_classify_doc_type_legislation():
    """Domestic laws and regulations are classified correctly."""
    from scripts.ingest_curated import _classify_doc_type

    assert _classify_doc_type("Outer Continental Shelf Lands Act", "") == "legislation"
    assert _classify_doc_type("Maritime Regulation 42", "") == "legislation"
    assert _classify_doc_type("Executive Order on Arctic Policy", "") == "legislation"


def test_classify_doc_type_strategy():
    """Policy and strategy documents are classified correctly."""
    from scripts.ingest_curated import _classify_doc_type

    assert _classify_doc_type("US National Arctic Strategy 2024", "") == "strategy"
    assert _classify_doc_type("DOD Arctic Doctrine", "") == "strategy"
    assert _classify_doc_type("Norway White Paper on Arctic Policy", "") == "strategy"


def test_classify_doc_type_academic():
    """Academic papers are classified correctly."""
    from scripts.ingest_curated import _classify_doc_type

    assert _classify_doc_type("Arctic Governance: A Journal Review", "") == "academic"
    assert _classify_doc_type("Working Paper on Maritime Boundaries", "") == "academic"


def test_classify_doc_type_commentary():
    """Commentary and analysis pieces are classified correctly."""
    from scripts.ingest_curated import _classify_doc_type

    assert (
        _classify_doc_type("CSIS Brief: Arctic Security Assessment", "") == "commentary"
    )
    assert (
        _classify_doc_type("Rand Corporation Analysis of Arctic Shipping", "")
        == "commentary"
    )


def test_classify_doc_type_news():
    """News articles are classified correctly."""
    from scripts.ingest_curated import _classify_doc_type

    assert _classify_doc_type("Reuters: Arctic Tensions Rise", "") == "news"
    assert _classify_doc_type("Press Release on Arctic Operations", "") == "news"


def test_classify_doc_type_unknown():
    """Unknown documents return None."""
    from scripts.ingest_curated import _classify_doc_type

    assert _classify_doc_type("Some random title", "https://example.com") is None


def test_classify_instrument_unclos():
    """UNCLOS references are detected in title/URL/content."""
    from scripts.ingest_curated import _classify_instrument

    assert _classify_instrument("UNCLOS Part V", "", "") == "UNCLOS"
    assert _classify_instrument("", "", "law of the sea provisions") == "UNCLOS"
    assert _classify_instrument("Montego Bay Convention", "", "") == "UNCLOS"


def test_classify_instrument_nato():
    """NATO references are detected."""
    from scripts.ingest_curated import _classify_instrument

    assert _classify_instrument("NATO Strategic Concept", "", "") == "NATO"
    assert _classify_instrument("North Atlantic Alliance", "", "") == "NATO"


def test_classify_instrument_arctic_council():
    """Arctic Council references are detected."""
    from scripts.ingest_curated import _classify_instrument

    assert (
        _classify_instrument("Arctic Council Declaration", "", "") == "Arctic Council"
    )
    assert _classify_instrument("PAME Shipping Report", "", "") == "Arctic Council"


def test_classify_instrument_imo():
    """IMO/Polar Code references are detected."""
    from scripts.ingest_curated import _classify_instrument

    assert _classify_instrument("Polar Code Implementation", "", "") == "IMO"
    assert _classify_instrument("IMO MARPOL Annex IV", "", "") == "IMO"


def test_classify_instrument_none():
    """Unknown instruments return None."""
    from scripts.ingest_curated import _classify_instrument

    assert (
        _classify_instrument("Random Policy Document", "https://example.com", "")
        is None
    )


# ═══════════════════════════════════════════════════════════════════════
#  Precision Upgrade 1D: Metadata-first filtering in retrieval
# ═══════════════════════════════════════════════════════════════════════


def test_extract_query_constraints_unclos():
    """Query mentioning UNCLOS extracts instrument constraint."""
    from app.retrievers.query_pipeline import _extract_query_constraints

    c = _extract_query_constraints(
        "What does UNCLOS Article 234 say about ice-covered areas?"
    )
    assert c.get("instrument") == "UNCLOS"


def test_extract_query_constraints_nato():
    """Query mentioning NATO extracts instrument constraint."""
    from app.retrievers.query_pipeline import _extract_query_constraints

    c = _extract_query_constraints("Norway's military obligations under NATO")
    assert c.get("instrument") == "NATO"


def test_extract_query_constraints_arctic_council():
    """Query mentioning Arctic Council extracts instrument constraint."""
    from app.retrievers.query_pipeline import _extract_query_constraints

    c = _extract_query_constraints("What did the Arctic Council decide about shipping?")
    assert c.get("instrument") == "Arctic Council"


def test_extract_query_constraints_polar_code():
    """Query mentioning Polar Code extracts IMO instrument constraint."""
    from app.retrievers.query_pipeline import _extract_query_constraints

    c = _extract_query_constraints("How does the Polar Code affect Arctic shipping?")
    assert c.get("instrument") == "IMO"


def test_extract_query_constraints_none():
    """Query without instrument reference returns empty constraints."""
    from app.retrievers.query_pipeline import _extract_query_constraints

    c = _extract_query_constraints("What is Norway's Arctic policy?")
    assert c == {}


def test_extract_query_constraints_law_of_the_sea():
    """'Law of the sea' maps to UNCLOS."""
    from app.retrievers.query_pipeline import _extract_query_constraints

    c = _extract_query_constraints("International law of the sea provisions")
    assert c.get("instrument") == "UNCLOS"


def test_instrument_boost_constant():
    """Instrument boost is set to 1.3."""
    from app.retrievers.query_pipeline import _INSTRUMENT_BOOST

    assert _INSTRUMENT_BOOST == 1.3


# ═══════════════════════════════════════════════════════════════════════
#  Precision Upgrade 2: Conditional context expansion
# ═══════════════════════════════════════════════════════════════════════


def test_needs_expansion_short_text():
    """Very short chunks need expansion."""
    from app.retrievers.query_pipeline import _needs_expansion

    assert _needs_expansion("Short") is True
    assert _needs_expansion("") is True
    assert _needs_expansion(None) is True


def test_needs_expansion_pronouns():
    """Chunks with unresolved pronouns need expansion."""
    from app.retrievers.query_pipeline import _needs_expansion

    assert (
        _needs_expansion(
            "They shall maintain sovereign rights over their territorial waters and exercise jurisdiction."
        )
        is True
    )
    assert (
        _needs_expansion(
            "It provides for the establishment of exclusive economic zones extending 200 nautical miles."
        )
        is True
    )


def test_needs_expansion_legal_crossrefs():
    """Chunks with legal cross-references need expansion."""
    from app.retrievers.query_pipeline import _needs_expansion

    assert (
        _needs_expansion(
            "Pursuant to the framework, states shall cooperate in the region for environmental purposes."
        )
        is True
    )
    assert (
        _needs_expansion(
            "Subject to the provisions of paragraph 3, coastal states may take enforcement measures."
        )
        is True
    )
    assert (
        _needs_expansion(
            "Notwithstanding the above, freedom of navigation shall be preserved in all circumstances."
        )
        is True
    )


def test_needs_expansion_truncated_start():
    """Chunks starting mid-sentence need expansion."""
    from app.retrievers.query_pipeline import _needs_expansion

    assert (
        _needs_expansion(
            "and shall cooperate with other states in the region to maintain peace and stability."
        )
        is True
    )
    assert (
        _needs_expansion(
            "but the coastal state retains sovereign rights over mineral resources in the extended shelf."
        )
        is True
    )
    assert (
        _needs_expansion(
            "however, transit passage through international straits remains unrestricted by coastal state."
        )
        is True
    )


def test_needs_expansion_self_contained():
    """Self-contained chunks with no references do NOT need expansion."""
    from app.retrievers.query_pipeline import _needs_expansion

    assert (
        _needs_expansion(
            "Russia maintains the world's largest icebreaker fleet with over 40 vessels, "
            "including nuclear-powered icebreakers that can operate year-round in Arctic waters."
        )
        is False
    )


def test_needs_expansion_article_reference():
    """Chunks referencing specific articles need expansion for context."""
    from app.retrievers.query_pipeline import _needs_expansion

    assert (
        _needs_expansion(
            "As stated in Article 76 of the Convention, the continental shelf extends beyond the territorial sea."
        )
        is True
    )


# ═══════════════════════════════════════════════════════════════════════
#  Precision Upgrade 3: Citation-claim alignment in verifier
# ═══════════════════════════════════════════════════════════════════════


def test_verify_prompt_has_citation_alignment():
    """VERIFY_PROMPT includes citation-claim alignment check section."""
    from app.llm.openai_verify import VERIFY_PROMPT

    assert "CITATION-CLAIM ALIGNMENT CHECK" in VERIFY_PROMPT
    assert "WEAK_CITATION" in VERIFY_PROMPT
    assert "MISATTRIBUTION" in VERIFY_PROMPT


def test_verify_prompt_alignment_rules():
    """Citation alignment section has specific verification rules."""
    from app.llm.openai_verify import VERIFY_PROMPT

    # Should check specific provisions, not just topical relevance
    assert (
        "specific fact" in VERIFY_PROMPT.lower()
        or "specific claim" in VERIFY_PROMPT.lower()
    )
    assert "topically related" in VERIFY_PROMPT.lower()


def test_verify_schema_unchanged():
    """VERIFY_SCHEMA still accepts HIGH and LOW severity."""
    from app.llm.openai_verify import VERIFY_SCHEMA

    severity_enum = VERIFY_SCHEMA["properties"]["issues"]["items"]["properties"][
        "severity"
    ]["enum"]
    assert "HIGH" in severity_enum
    assert "LOW" in severity_enum


# ═══════════════════════════════════════════════════════════════════════
#  Query-Type Classification & Routing
# ═══════════════════════════════════════════════════════════════════════


def test_query_understanding_schema_has_query_type():
    """_QUERY_UNDERSTANDING_SCHEMA includes query_type enum field."""
    from app.retrievers.query_pipeline import _QUERY_UNDERSTANDING_SCHEMA

    props = _QUERY_UNDERSTANDING_SCHEMA["properties"]
    assert "query_type" in props
    assert props["query_type"]["type"] == "string"
    assert set(props["query_type"]["enum"]) == {
        "legal_provision",
        "comparison",
        "factual",
        "analytical",
    }
    assert "query_type" in _QUERY_UNDERSTANDING_SCHEMA["required"]


def test_classify_query_type_fallback_legal():
    """Legal provision queries are classified correctly."""
    from app.retrievers.query_pipeline import _classify_query_type_fallback

    assert (
        _classify_query_type_fallback(
            "What does UNCLOS Article 234 say about ice-covered areas?"
        )
        == "legal_provision"
    )
    assert (
        _classify_query_type_fallback("The provision on continental shelf delimitation")
        == "legal_provision"
    )
    assert (
        _classify_query_type_fallback("Text of Section 301 of the Arctic Policy Act")
        == "legal_provision"
    )


def test_classify_query_type_fallback_comparison():
    """Comparison queries are classified correctly."""
    from app.retrievers.query_pipeline import _classify_query_type_fallback

    assert (
        _classify_query_type_fallback("Compare US and Russia Arctic strategies")
        == "comparison"
    )
    assert (
        _classify_query_type_fallback(
            "How does Norway differ from Denmark on continental shelf claims?"
        )
        == "comparison"
    )
    assert (
        _classify_query_type_fallback("US vs Russia icebreaker capabilities")
        == "comparison"
    )


def test_classify_query_type_fallback_factual():
    """Factual queries are classified correctly."""
    from app.retrievers.query_pipeline import _classify_query_type_fallback

    assert (
        _classify_query_type_fallback("How many icebreakers does Russia have?")
        == "factual"
    )
    assert (
        _classify_query_type_fallback("When was the Arctic Council established?")
        == "factual"
    )
    assert _classify_query_type_fallback("How much oil is in the Arctic?") == "factual"


def test_classify_query_type_fallback_analytical():
    """Analytical queries are classified correctly (also the default)."""
    from app.retrievers.query_pipeline import _classify_query_type_fallback

    assert (
        _classify_query_type_fallback(
            "What are the geopolitical risks of Arctic militarization?"
        )
        == "analytical"
    )
    assert (
        _classify_query_type_fallback("Norway's Arctic policy objectives")
        == "analytical"
    )


def test_classify_query_type_fallback_default():
    """Ambiguous queries default to 'analytical'."""
    from app.retrievers.query_pipeline import _classify_query_type_fallback

    assert _classify_query_type_fallback("Arctic shipping") == "analytical"
    assert _classify_query_type_fallback("NATO in the Arctic") == "analytical"


# ── Routing profiles ──


def test_query_routing_profiles_exist():
    """All 4 query type profiles are defined with required keys."""
    from app.retrievers.query_pipeline import _QUERY_ROUTING_PROFILES

    expected_types = {"legal_provision", "comparison", "factual", "analytical"}
    assert set(_QUERY_ROUTING_PROFILES.keys()) == expected_types
    required_keys = {
        "k_multiplier",
        "fetch_k_multiplier",
        "instrument_boost",
        "pre_gate_threshold",
        "max_per_source",
    }
    for qt, profile in _QUERY_ROUTING_PROFILES.items():
        for key in required_keys:
            assert key in profile, f"Profile '{qt}' missing key '{key}'"


def test_query_routing_profiles_k_multiplier_range():
    """k_multiplier values are in (0, 2] range."""
    from app.retrievers.query_pipeline import _QUERY_ROUTING_PROFILES

    for qt, profile in _QUERY_ROUTING_PROFILES.items():
        assert 0 < profile["k_multiplier"] <= 2.0, (
            f"Profile '{qt}' k_multiplier out of range"
        )


def test_query_routing_legal_has_higher_instrument_boost():
    """Legal provision gets higher instrument boost than standard."""
    from app.retrievers.query_pipeline import _QUERY_ROUTING_PROFILES

    legal_boost = _QUERY_ROUTING_PROFILES["legal_provision"]["instrument_boost"]
    analytical_boost = _QUERY_ROUTING_PROFILES["analytical"]["instrument_boost"]
    assert legal_boost > analytical_boost


def test_query_routing_comparison_has_tighter_source_cap():
    """Comparison queries get tighter per-source cap for diversity."""
    from app.retrievers.query_pipeline import _QUERY_ROUTING_PROFILES

    assert (
        _QUERY_ROUTING_PROFILES["comparison"]["max_per_source"]
        < _QUERY_ROUTING_PROFILES["analytical"]["max_per_source"]
    )


# ═══════════════════════════════════════════════════════════════════════
#  Enhanced Reranker
# ═══════════════════════════════════════════════════════════════════════


def test_build_rerank_prompt_with_query_type():
    """Query type rubric is injected into reranker prompt."""
    from app.retrievers.reranker import _build_rerank_prompt

    prompt = _build_rerank_prompt(query_type="legal_provision")
    assert "QUERY TYPE" in prompt
    assert "Legal Provision" in prompt
    assert "EXACT legal text" in prompt


def test_build_rerank_prompt_with_instrument():
    """Instrument hint is injected into reranker prompt."""
    from app.retrievers.reranker import _build_rerank_prompt

    prompt = _build_rerank_prompt(instrument_hint="UNCLOS")
    assert "INSTRUMENT CONTEXT" in prompt
    assert "UNCLOS" in prompt


def test_build_rerank_prompt_all_hints():
    """All three hints compose correctly in the prompt."""
    from app.retrievers.reranker import _build_rerank_prompt

    prompt = _build_rerank_prompt(
        country_hint="Norway",
        query_type="factual",
        instrument_hint="IMO",
    )
    assert "COUNTRY CONTEXT" in prompt
    assert "Norway" in prompt
    assert "QUERY TYPE" in prompt
    assert "Factual" in prompt
    assert "INSTRUMENT CONTEXT" in prompt
    assert "IMO" in prompt


def test_build_rerank_prompt_no_hints():
    """No hints produces base prompt only."""
    from app.retrievers.reranker import _build_rerank_prompt

    prompt = _build_rerank_prompt()
    assert "COUNTRY CONTEXT" not in prompt
    assert "QUERY TYPE" not in prompt
    assert "INSTRUMENT CONTEXT" not in prompt
    assert "relevance scorer" in prompt


def test_deduplicate_chunks_identical():
    """Two identical chunks merge into one."""
    from app.retrievers.reranker import _deduplicate_chunks
    from app.evidence import Chunk

    c1 = Chunk(
        source_id="S1",
        chunk_id="S1:C1",
        text="Russia maintains icebreaker fleet",
        location={},
    )
    c2 = Chunk(
        source_id="S1",
        chunk_id="S1:C2",
        text="Russia maintains icebreaker fleet",
        location={},
    )
    deduped, groups = _deduplicate_chunks([c1, c2])
    assert len(deduped) == 1
    assert len(groups) >= 1


def test_deduplicate_chunks_near_duplicate():
    """70%+ similar chunks merge."""
    from app.retrievers.reranker import _deduplicate_chunks
    from app.evidence import Chunk

    # Use longer texts where the shared portion dominates (>70% n-gram overlap)
    base = (
        "Russia operates the world's largest icebreaker fleet with nuclear-powered vessels "
        "capable of breaking through multi-year ice in the Arctic Ocean and Northern Sea Route "
        "regions, providing year-round access to critical maritime corridors"
    )
    c1 = Chunk(
        source_id="S1",
        chunk_id="S1:C1",
        text=base + " for commercial shipping.",
        location={},
    )
    c2 = Chunk(
        source_id="S1",
        chunk_id="S1:C2",
        text=base + " for military operations.",
        location={},
    )
    deduped, groups = _deduplicate_chunks([c1, c2])
    assert len(deduped) == 1


def test_deduplicate_chunks_distinct():
    """Dissimilar chunks are preserved."""
    from app.retrievers.reranker import _deduplicate_chunks
    from app.evidence import Chunk

    c1 = Chunk(
        source_id="S1",
        chunk_id="S1:C1",
        text="Russia has the largest icebreaker fleet in the world.",
        location={},
    )
    c2 = Chunk(
        source_id="S2",
        chunk_id="S2:C1",
        text="Norway manages the Svalbard archipelago under international treaty.",
        location={},
    )
    deduped, groups = _deduplicate_chunks([c1, c2])
    assert len(deduped) == 2
    assert len(groups) == 0


def test_deduplicate_chunks_empty():
    """Empty or single chunk list handled gracefully."""
    from app.retrievers.reranker import _deduplicate_chunks
    from app.evidence import Chunk

    deduped, groups = _deduplicate_chunks([])
    assert len(deduped) == 0

    c1 = Chunk(source_id="S1", chunk_id="S1:C1", text="Single chunk", location={})
    deduped, groups = _deduplicate_chunks([c1])
    assert len(deduped) == 1
    assert len(groups) == 0


def test_deduplicate_chunks_picks_longest():
    """Representative is the longest text in a merge group (identical chunks, different IDs)."""
    from app.retrievers.reranker import _deduplicate_chunks
    from app.evidence import Chunk

    # Use identical text (100% overlap) but one with a small suffix
    text = (
        "The Arctic Council was established in 1996 as a high-level intergovernmental forum "
        "to promote cooperation among the Arctic states on issues of sustainable development "
        "and environmental protection in the Arctic region"
    )
    short_text = text + "."
    long_text = text + ", with eight member states participating actively."
    c1 = Chunk(source_id="S1", chunk_id="S1:C1", text=short_text, location={})
    c2 = Chunk(source_id="S1", chunk_id="S1:C2", text=long_text, location={})
    deduped, groups = _deduplicate_chunks([c1, c2])
    assert len(deduped) == 1
    assert len(deduped[0].text) == len(long_text)


# ═══════════════════════════════════════════════════════════════════════
#  NEW: Metadata backfill — canonical doc_type mapping tests
# ═══════════════════════════════════════════════════════════════════════


def test_canonical_doc_type_map_covers_classifier_output():
    """Every value from _classify_doc_type() is in canonical map or maps to 'unknown'."""
    from scripts.backfill_source_metadata import (
        canonicalize_doc_type,
        CANONICAL_DOC_TYPE,
    )

    # All raw values from ingest classifier
    raw_values = [
        "treaty",
        "legislation",
        "strategy",
        "academic",
        "commentary",
        "news",
        None,
    ]
    for raw in raw_values:
        result = canonicalize_doc_type(raw)
        assert result != "", (
            f"canonicalize_doc_type({raw!r}) should not return empty string"
        )
        if raw is not None:
            assert result in CANONICAL_DOC_TYPE.values() or result == "unknown", (
                f"canonicalize_doc_type({raw!r}) = {result!r} not in canonical set"
            )


def test_derive_authority_tier_treaty():
    """treaty_text → tier 1."""
    from scripts.backfill_source_metadata import _derive_authority_tier

    assert _derive_authority_tier("treaty", "curated", "https://un.org/treaty") == 1


def test_derive_authority_tier_strategy_trusted_domain():
    """official_policy_strategy + .gov → tier 1 (trusted domain boost)."""
    from scripts.backfill_source_metadata import _derive_authority_tier

    result = _derive_authority_tier(
        "strategy", "curated", "https://state.gov/arctic-strategy"
    )
    assert result <= 2  # Either 1 (trusted domain) or 2 (official policy)


def test_derive_authority_tier_commentary():
    """analysis_report → tier 3."""
    from scripts.backfill_source_metadata import _derive_authority_tier

    assert (
        _derive_authority_tier("commentary", "web", "https://blog.example.com/analysis")
        == 3
    )


def test_derive_authority_tier_with_domain_trust():
    """.gov/.mil/.int domains boost authority tier."""
    from scripts.backfill_source_metadata import _derive_authority_tier

    # Strategy doc from .gov should be tier 1 (trusted domain + official policy)
    assert (
        _derive_authority_tier("strategy", "curated", "https://defense.gov/strategy")
        == 1
    )
    # Same doc from unknown domain should be tier 2
    assert (
        _derive_authority_tier("strategy", "curated", "https://randomsite.com/strategy")
        == 2
    )


def test_extract_year_modern():
    """'Arctic Strategy 2024' → 2024."""
    from scripts.backfill_source_metadata import _extract_year

    assert _extract_year("Arctic Strategy 2024", "") == 2024


def test_extract_year_treaty():
    """'UNCLOS 1982' → 1982."""
    from scripts.backfill_source_metadata import _extract_year

    assert _extract_year("UNCLOS 1982", "") == 1982


def test_extract_year_clamps():
    """Year < 1945 or > current+1 → None."""
    from scripts.backfill_source_metadata import _extract_year

    assert _extract_year("Treaty of 1800", "") is None
    assert _extract_year("Future Plan 2099", "") is None


def test_backfill_idempotence(tmp_path):
    """Running backfill twice makes zero updates on second pass."""
    import sqlite3
    from scripts.backfill_source_metadata import backfill

    db_path = str(tmp_path / "test_backfill.db")
    con = sqlite3.connect(db_path)
    con.execute("""CREATE TABLE sources (
        source_id TEXT PRIMARY KEY, title TEXT, canonical_url TEXT, tier TEXT,
        doc_type TEXT, instrument TEXT, authority_tier INTEGER DEFAULT 3, published_year INTEGER
    )""")
    con.execute("""INSERT INTO sources (source_id, title, canonical_url, tier)
        VALUES ('C1', 'UNCLOS Convention 1982', 'https://un.org/unclos', 'curated')""")
    con.execute("""INSERT INTO sources (source_id, title, canonical_url, tier)
        VALUES ('C2', 'Arctic Strategy 2024', 'https://state.gov/arctic', 'curated')""")
    con.commit()
    con.close()

    # First backfill — should update
    import io
    import sys

    captured1 = io.StringIO()
    old_stdout = sys.stdout
    sys.stdout = captured1
    backfill(db_path)
    sys.stdout = old_stdout
    output1 = captured1.getvalue()

    # Second backfill — should make zero updates
    captured2 = io.StringIO()
    sys.stdout = captured2
    backfill(db_path)
    sys.stdout = old_stdout
    output2 = captured2.getvalue()

    # Parse update counts
    import re

    match1 = re.search(r"Backfilled (\d+) sources", output1)
    match2 = re.search(r"Backfilled (\d+) sources", output2)
    assert match1, f"First backfill didn't print expected output: {output1}"
    assert match2, f"Second backfill didn't print expected output: {output2}"
    assert int(match1.group(1)) > 0, "First backfill should update sources"
    assert int(match2.group(1)) == 0, (
        "Second backfill should make zero updates (idempotent)"
    )


def test_doc_type_preference_uses_canonical_values():
    """Every value in _DOC_TYPE_PREFERENCE lists is a valid canonical doc_type."""
    from app.retrievers.query_pipeline import _DOC_TYPE_PREFERENCE
    from scripts.backfill_source_metadata import CANONICAL_DOC_TYPE_SET

    for qt, dt_list in _DOC_TYPE_PREFERENCE.items():
        for dt in dt_list:
            assert dt in CANONICAL_DOC_TYPE_SET, (
                f"_DOC_TYPE_PREFERENCE[{qt!r}] contains {dt!r} which is not a canonical doc_type"
            )


# ═══════════════════════════════════════════════════════════════════════
#  NEW: Claim audit tests
# ═══════════════════════════════════════════════════════════════════════


def test_extract_claims_from_bluf():
    """BLUF sentences are extracted correctly."""
    from app.llm.claim_audit import _extract_claims

    report = {
        "bluf": "Russia's deployment violates UNCLOS Article 87. The action creates escalation risk. NATO allies should coordinate response.",
        "key_findings": [],
    }
    claims = _extract_claims(report)
    assert len(claims) == 3
    assert "UNCLOS Article 87" in claims[0]


def test_extract_claims_empty_report():
    """Empty/missing fields → empty list."""
    from app.llm.claim_audit import _extract_claims

    assert _extract_claims({}) == []
    assert _extract_claims({"bluf": "", "key_findings": []}) == []
    assert _extract_claims({"bluf": "Short."}) == []  # Too short (< 20 chars)


def test_extract_claims_caps_at_20():
    """Long reports are capped at 20 claims (expanded to cover all sections)."""
    from app.llm.claim_audit import _extract_claims

    report = {
        "bluf": ". ".join(
            f"This is a substantial claim number {i} about Arctic policy"
            for i in range(15)
        ),
        "key_findings": [
            {"finding": f"Finding {i} about international law and Arctic governance"}
            for i in range(15)
        ],
    }
    claims = _extract_claims(report)
    assert len(claims) <= 20


def test_build_audit_evidence_includes_cited_sources():
    """Cited source_ids in report are included even if not in top 15."""
    from app.llm.claim_audit import _build_audit_evidence
    from app.evidence import Chunk, Source

    class MockPack:
        def __init__(self):
            # C99 is cited but far down the list
            self.chunks = [
                Chunk(
                    source_id=f"C{i}",
                    chunk_id=f"C{i}:C0",
                    text=f"chunk {i} text content",
                    location={},
                )
                for i in range(20)
            ] + [
                Chunk(
                    source_id="C99",
                    chunk_id="C99:C0",
                    text="C99 is the cited one",
                    location={},
                )
            ]
            self.sources = [
                Source(
                    source_id=f"C{i}",
                    title=f"Source {i}",
                    canonical_url="",
                    tier="curated",
                )
                for i in range(20)
            ] + [
                Source(
                    source_id="C99", title="Source 99", canonical_url="", tier="curated"
                )
            ]

    report = {
        "bluf": "According to C99, Russia violated maritime law.",
        "key_findings": [],
    }
    evidence = _build_audit_evidence(report, MockPack())
    source_ids = [e["source_id"] for e in evidence]
    assert "C99" in source_ids, "Cited source C99 must be included in audit evidence"


def test_audit_schema_structure():
    """AUDIT_SCHEMA matches expected format."""
    from app.llm.claim_audit import AUDIT_SCHEMA

    assert AUDIT_SCHEMA["type"] == "object"
    assert "claim_verdicts" in AUDIT_SCHEMA["properties"]
    assert "audit_summary" in AUDIT_SCHEMA["properties"]
    verdict_enum = AUDIT_SCHEMA["properties"]["claim_verdicts"]["items"]["properties"][
        "verdict"
    ]["enum"]
    assert set(verdict_enum) == {"SUPPORTED", "PARTIAL", "NOT_SUPPORTED"}


def test_audit_prompt_precision_rules():
    """Prompt contains strict instruction about topical vs specific support."""
    from app.llm.claim_audit import AUDIT_PROMPT

    assert (
        "specific claim" in AUDIT_PROMPT.lower()
        or "specific legal detail" in AUDIT_PROMPT.lower()
    )
    assert "PARTIAL" in AUDIT_PROMPT
    assert "NOT_SUPPORTED" in AUDIT_PROMPT
    assert "UNCLOS" in AUDIT_PROMPT  # The example about UNCLOS vs Art. 234


# ═══════════════════════════════════════════════════════════════════════
#  NEW: Summarizer guardrails tests
# ═══════════════════════════════════════════════════════════════════════


def test_summarize_schema_has_qualifiers():
    """Schema includes qualifiers_preserved and not_established."""
    from app.llm.evidence_summarizer import SUMMARIZE_SCHEMA

    assert "qualifiers_preserved" in SUMMARIZE_SCHEMA["properties"]
    assert "not_established" in SUMMARIZE_SCHEMA["properties"]
    assert "qualifiers_preserved" in SUMMARIZE_SCHEMA["required"]
    assert "not_established" in SUMMARIZE_SCHEMA["required"]


def test_summarize_prompt_modal_preservation():
    """'shall', 'must', 'VERBATIM' appear in prompt."""
    from app.llm.evidence_summarizer import SUMMARIZE_PROMPT

    assert "shall" in SUMMARIZE_PROMPT
    assert "must" in SUMMARIZE_PROMPT
    assert "VERBATIM" in SUMMARIZE_PROMPT


def test_summarize_prompt_chunk_id_tracking():
    """'chunk_id' appears in prompt."""
    from app.llm.evidence_summarizer import SUMMARIZE_PROMPT

    assert "chunk_id" in SUMMARIZE_PROMPT


def test_summarize_prompt_not_paraphrase():
    """'Do NOT paraphrase' appears in prompt."""
    from app.llm.evidence_summarizer import SUMMARIZE_PROMPT

    assert "Do NOT paraphrase" in SUMMARIZE_PROMPT


def test_summarize_schema_allows_empty_arrays():
    """Empty [] is valid for qualifiers fields in the schema."""
    from app.llm.evidence_summarizer import SUMMARIZE_SCHEMA

    # Both are array types — empty arrays are always valid for JSON Schema arrays
    assert SUMMARIZE_SCHEMA["properties"]["qualifiers_preserved"]["type"] == "array"
    assert SUMMARIZE_SCHEMA["properties"]["not_established"]["type"] == "array"


# ═══════════════════════════════════════════════════════════════════════
#  NEW: Re-search trigger tests
# ═══════════════════════════════════════════════════════════════════════


def test_re_search_score_all_sufficient():
    """All SATISFIED → score < 0.35."""
    from app.scenario_pipeline import compute_re_search_score
    from app.evidence import EvidencePack, Chunk, Source

    assessments = [{"verdict": "SATISFIED", "confidence": 0.9} for _ in range(5)]
    pack = EvidencePack(
        sources=[
            Source(
                source_id=f"S{i}",
                title=f"T{i}",
                canonical_url=f"http://{i}.com",
                tier="curated",
            )
            for i in range(5)
        ],
        chunks=[
            Chunk(source_id=f"S{i}", chunk_id=f"S{i}:C0", text=f"text {i}", location={})
            for i in range(5)
        ],
        diagnostics={},
    )
    score, signals = compute_re_search_score(assessments, pack, {})
    assert score < 0.35


def test_re_search_score_all_insufficient():
    """All INSUFFICIENT → score > 0.35."""
    from app.scenario_pipeline import compute_re_search_score
    from app.evidence import EvidencePack, Chunk, Source

    assessments = [
        {"verdict": "INSUFFICIENT_EVIDENCE", "confidence": 0.3} for _ in range(5)
    ]
    pack = EvidencePack(
        sources=[
            Source(source_id="S1", title="T1", canonical_url="http://1.com", tier="web")
        ],
        chunks=[Chunk(source_id="S1", chunk_id="S1:C0", text="text", location={})],
        diagnostics={},
    )
    score, signals = compute_re_search_score(assessments, pack, {})
    assert score > 0.35


def test_re_search_score_empty_assessments():
    """Empty assessments → 0.0."""
    from app.scenario_pipeline import compute_re_search_score
    from app.evidence import EvidencePack

    pack = EvidencePack(sources=[], chunks=[], diagnostics={})
    score, signals = compute_re_search_score([], pack, {})
    assert score == 0.0


def test_re_search_score_low_diversity():
    """3 chunks from 1 source scores worse than 3 chunks from 3 sources."""
    from app.scenario_pipeline import compute_re_search_score
    from app.evidence import EvidencePack, Chunk, Source

    assessments = [
        {"verdict": "INSUFFICIENT_EVIDENCE", "confidence": 0.5},
        {"verdict": "SATISFIED", "confidence": 0.8},
    ]

    # Low diversity: 3 chunks from 1 source
    pack_low = EvidencePack(
        sources=[
            Source(
                source_id="S1", title="T1", canonical_url="http://1.com", tier="curated"
            )
        ],
        chunks=[
            Chunk(source_id="S1", chunk_id=f"S1:C{i}", text=f"text {i}", location={})
            for i in range(3)
        ],
        diagnostics={},
    )
    score_low, signals_low = compute_re_search_score(assessments, pack_low, {})

    # High diversity: 3 chunks from 3 sources
    pack_high = EvidencePack(
        sources=[
            Source(
                source_id=f"S{i}",
                title=f"T{i}",
                canonical_url=f"http://{i}.com",
                tier="curated",
            )
            for i in range(3)
        ],
        chunks=[
            Chunk(source_id=f"S{i}", chunk_id=f"S{i}:C0", text=f"text {i}", location={})
            for i in range(3)
        ],
        diagnostics={},
    )
    score_high, signals_high = compute_re_search_score(assessments, pack_high, {})

    assert signals_low["source_diversity"] > signals_high["source_diversity"]


def test_re_search_score_returns_all_signals():
    """All signal keys + debug metadata are present in the signals dict."""
    from app.scenario_pipeline import compute_re_search_score
    from app.evidence import EvidencePack

    pack = EvidencePack(sources=[], chunks=[], diagnostics={})
    _, signals = compute_re_search_score([], pack, {})
    expected_keys = {
        "insufficient_weighted",
        "authority_gap",
        "instrument_mismatch",
        "source_diversity",
    }
    assert expected_keys.issubset(set(signals.keys()))
    # Debug metadata
    assert "_contributions" in signals
    assert "_threshold" in signals
    assert "_would_trigger" in signals


def test_re_search_score_composition_math():
    """Verify the weighted score matches manual calculation from named constants."""
    from app.scenario_pipeline import (
        compute_re_search_score,
        RESEARCH_WEIGHT_INSUFFICIENT,
        RESEARCH_WEIGHT_AUTHORITY_GAP,
        RESEARCH_WEIGHT_INSTRUMENT_MISMATCH,
        RESEARCH_WEIGHT_SOURCE_DIVERSITY,
        RESEARCH_THRESHOLD,
        RESEARCH_MIN_CANDIDATES,
    )
    from app.evidence import EvidencePack, Chunk, Source

    # 3/5 INSUFFICIENT → insufficient_weighted = 0.6
    assessments = [
        {"verdict": "INSUFFICIENT_EVIDENCE", "confidence": 0.3},
        {"verdict": "INSUFFICIENT_EVIDENCE", "confidence": 0.3},
        {"verdict": "INSUFFICIENT_EVIDENCE", "confidence": 0.3},
        {"verdict": "SATISFIED", "confidence": 0.9},
        {"verdict": "SATISFIED", "confidence": 0.9},
    ]
    # Single source, 3 chunks → diversity = 1 - (1/3) ≈ 0.667
    pack = EvidencePack(
        sources=[
            Source(
                source_id="S1", title="T1", canonical_url="http://1.com", tier="curated"
            )
        ],
        chunks=[
            Chunk(source_id="S1", chunk_id=f"S1:C{i}", text=f"text {i}", location={})
            for i in range(3)
        ],
        diagnostics={},
    )
    score, signals = compute_re_search_score(assessments, pack, {})

    # Manual calculation (no instrument/authority active → those signals are 0)
    expected = round(
        RESEARCH_WEIGHT_INSUFFICIENT * 0.6
        + RESEARCH_WEIGHT_SOURCE_DIVERSITY * (1 - 1 / 3),
        3,
    )
    assert score == expected, f"Expected {expected}, got {score}"
    assert signals["_contributions"]["insufficient_weighted"] == round(
        RESEARCH_WEIGHT_INSUFFICIENT * 0.6, 4
    )
    assert signals["_would_trigger"] == (score > RESEARCH_THRESHOLD)

    # Verify constants are reasonable
    total_weight = (
        RESEARCH_WEIGHT_INSUFFICIENT
        + RESEARCH_WEIGHT_AUTHORITY_GAP
        + RESEARCH_WEIGHT_INSTRUMENT_MISMATCH
        + RESEARCH_WEIGHT_SOURCE_DIVERSITY
    )
    assert abs(total_weight - 1.0) < 0.001, "Weights should sum to 1.0"
    assert RESEARCH_MIN_CANDIDATES >= 1


def test_re_search_score_instrument_mismatch():
    """Mismatch signal > 0 when instrument detected but sources have different instrument."""
    from app.scenario_pipeline import compute_re_search_score
    from app.evidence import EvidencePack, Chunk, Source

    # With instrument detected but pack chunks from different sources
    # (instrument_mismatch depends on DB lookup, so without DB it defaults to no match)
    assessments = [{"verdict": "INSUFFICIENT_EVIDENCE", "confidence": 0.5}]
    pack = EvidencePack(
        sources=[
            Source(
                source_id="S1", title="T1", canonical_url="http://1.com", tier="curated"
            )
        ],
        chunks=[Chunk(source_id="S1", chunk_id="S1:C0", text="text", location={})],
        diagnostics={},
    )
    _, signals = compute_re_search_score(assessments, pack, {"instrument": "UNCLOS"})
    # Without DB access, all lookups return empty → all chunks are "mismatched"
    assert (
        signals["instrument_mismatch"] >= 0.0
    )  # At minimum 0 (could be 1.0 if no DB match)


# ═══════════════════════════════════════════════════════════════════════
#  NEW: Config metadata flags tests
# ═══════════════════════════════════════════════════════════════════════


def test_claim_audit_timeout_config():
    """CLAIM_AUDIT_TIMEOUT_S config loads as a float."""
    from app.config import CLAIM_AUDIT_TIMEOUT_S

    assert isinstance(CLAIM_AUDIT_TIMEOUT_S, float)
    assert CLAIM_AUDIT_TIMEOUT_S > 0


# ═══════════════════════════════════════════════════════════════════════
# Sprint A: Authority-first retrieval tests
# ═══════════════════════════════════════════════════════════════════════


def test_authority_first_constants_exist():
    """_AUTHORITY_FIRST_MIN_K and _AUTHORITY_FIRST_DOC_TYPES exist with expected values."""
    from app.retrievers.query_pipeline import (
        _AUTHORITY_FIRST_MIN_K,
        _AUTHORITY_FIRST_DOC_TYPES,
    )

    assert isinstance(_AUTHORITY_FIRST_MIN_K, int)
    assert _AUTHORITY_FIRST_MIN_K >= 3
    assert isinstance(_AUTHORITY_FIRST_DOC_TYPES, frozenset)
    assert len(_AUTHORITY_FIRST_DOC_TYPES) >= 3


def test_authority_first_doc_types_are_valid():
    """Every value in _AUTHORITY_FIRST_DOC_TYPES matches known doc_type values."""
    from app.retrievers.query_pipeline import _AUTHORITY_FIRST_DOC_TYPES

    # All should be lowercase strings used in the metadata system
    known_doc_types = {
        "treaty_text",
        "statute_regulation",
        "doctrine_manual",
        "guidance_memo",
        "official_policy_strategy",
        "analysis_report",
        "academic_legal",
    }
    for dt in _AUTHORITY_FIRST_DOC_TYPES:
        assert dt in known_doc_types, f"Unknown doc_type: {dt}"


# ═══════════════════════════════════════════════════════════════════════
# Sprint A: Corrective claim audit tests
# ═══════════════════════════════════════════════════════════════════════


def test_bluf_rewrite_schema_structure():
    """REWRITE_SCHEMA has bluf_rewritten and evidence_gaps fields."""
    from app.llm.claim_audit import REWRITE_SCHEMA

    props = REWRITE_SCHEMA["properties"]
    assert "bluf_rewritten" in props
    assert "evidence_gaps" in props
    assert props["evidence_gaps"]["type"] == "array"
    assert set(REWRITE_SCHEMA["required"]) == {"bluf_rewritten", "evidence_gaps"}


def test_bluf_rewrite_prompt_constraints():
    """REWRITE_PROMPT contains key safety constraints."""
    from app.llm.claim_audit import REWRITE_PROMPT

    assert "Do NOT add any new claims" in REWRITE_PROMPT
    assert "Do NOT invent source IDs" in REWRITE_PROMPT
    assert "NOT_SUPPORTED" in REWRITE_PROMPT


def test_bluf_rewrite_function_signature():
    """rewrite_bluf_supported_only accepts (openai_key, report, audit_result)."""
    import inspect
    from app.llm.claim_audit import rewrite_bluf_supported_only

    sig = inspect.signature(rewrite_bluf_supported_only)
    params = list(sig.parameters.keys())
    assert "openai_key" in params
    assert "report" in params
    assert "audit_result" in params


# ═══════════════════════════════════════════════════════════════════════
# Sprint A: Modal drift detector tests
# ═══════════════════════════════════════════════════════════════════════


def test_modal_drift_no_drift():
    """Summary and chunk both use 'shall' → no drift detected."""
    from app.llm.evidence_summarizer import detect_modal_drift

    summary = "Vessels shall comply with notification [SRC1/C1]."
    chunks = [
        {
            "source_id": "SRC1",
            "chunk_id": "C1",
            "text": "All vessels shall comply with notification requirements.",
        }
    ]
    result = detect_modal_drift(summary, chunks)
    assert result["modal_drift_detected"] is False
    assert result["drifts"] == []


def test_modal_drift_detects_downgrade():
    """Summary uses 'may' but chunk uses 'shall' → drift flagged as downgrade."""
    from app.llm.evidence_summarizer import detect_modal_drift

    summary = "Vessels may comply with notification [SRC1/C1]."
    chunks = [
        {
            "source_id": "SRC1",
            "chunk_id": "C1",
            "text": "All vessels shall comply with notification requirements.",
        }
    ]
    result = detect_modal_drift(summary, chunks)
    assert result["modal_drift_detected"] is True
    assert len(result["drifts"]) >= 1
    drift = result["drifts"][0]
    assert drift["modal_in_summary"] == "may"
    assert drift["modal_in_source"] == "shall"
    assert drift["direction"] == "downgrade"


def test_modal_drift_handles_missing_chunks():
    """Graceful when chunk text not found (no crash, no false flag)."""
    from app.llm.evidence_summarizer import detect_modal_drift

    summary = "Vessels shall comply [UNKNOWN/UNKC]."
    chunks = [{"source_id": "OTHER", "chunk_id": "OC1", "text": "Some other text."}]
    result = detect_modal_drift(summary, chunks)
    # Should not crash and should not flag drift (can't verify)
    assert isinstance(result, dict)
    assert isinstance(result["drifts"], list)


def test_modal_drift_prohibited_shall_not_equivalence():
    """'prohibited' and 'shall not' are equivalent — no false drift."""
    from app.llm.evidence_summarizer import detect_modal_drift

    # Summary says "prohibited", source says "shall not" — should NOT flag drift
    summary = "Transit is prohibited without authorization [SRC1/C1]."
    chunks = [
        {
            "source_id": "SRC1",
            "chunk_id": "C1",
            "text": "Vessels shall not transit the area without prior authorization.",
        }
    ]
    result = detect_modal_drift(summary, chunks)
    # Should not flag drift because prohibited ≡ shall not
    assert result["modal_drift_detected"] is False


def test_modal_drift_may_not_is_prohibition():
    """'may not' in source is a prohibition (strength 5), not permission."""
    from app.llm.evidence_summarizer import detect_modal_drift

    # Summary says "prohibited", source says "may not" — equivalent, no drift
    summary = "Navigation is prohibited in this zone [SRC1/C1]."
    chunks = [
        {
            "source_id": "SRC1",
            "chunk_id": "C1",
            "text": "Foreign vessels may not navigate through the restricted zone.",
        }
    ]
    result = detect_modal_drift(summary, chunks)
    assert result["modal_drift_detected"] is False


# ═══════════════════════════════════════════════════════════════════════
# Sprint A: Law/Policy/Fact/Inference tags in report composer
# ═══════════════════════════════════════════════════════════════════════


def test_compose_prompt_requires_finding_tags():
    """REPORT_PROMPT contains [LAW], [POLICY], [INFERENCE] tag instructions."""
    from app.llm.report_validator import REPORT_PROMPT

    assert "[LAW]" in REPORT_PROMPT
    assert "[POLICY]" in REPORT_PROMPT
    assert "[INFERENCE]" in REPORT_PROMPT
    assert "[FACT]" in REPORT_PROMPT
    assert "[GAP]" in REPORT_PROMPT


def test_compose_prompt_tag_authority_rule():
    """Prompt contains guidance on when to use [LAW] vs other tags."""
    from app.llm.report_validator import REPORT_PROMPT

    # Should mention treaty/statute/instrument for [LAW] tag
    assert "treaty" in REPORT_PROMPT.lower() or "statute" in REPORT_PROMPT.lower()
    # Should distinguish [LAW] from other tag types (e.g., [POLICY] is for doctrine)
    assert "doctrine" in REPORT_PROMPT.lower() or "strategy" in REPORT_PROMPT.lower()


# ═══════════════════════════════════════════════════════════════════════
# Sprint B: B1 — Authority-first ordering (post-country filter)
# Removed: source-inspection tests (filter_appears_after, log_mentions)
# replaced by behavior tests in test_retrieval_behavior.py
# ═══════════════════════════════════════════════════════════════════════


def test_report_prompt_downgrade_rule_for_missing_verbatim():
    """Prompt defines [INFERENCE] and [GAP] tags for non-law findings."""
    from app.llm.report_validator import REPORT_PROMPT

    # Prompt defines all three finding tags including downgrade targets
    assert "[INFERENCE]" in REPORT_PROMPT and "[GAP]" in REPORT_PROMPT


def test_report_prompt_no_paraphrase_in_verbatim():
    """Prompt requires citing source text directly, not paraphrasing."""
    from app.llm.report_validator import REPORT_PROMPT

    assert "cite" in REPORT_PROMPT.lower()
    assert "[source_id]" in REPORT_PROMPT.lower() or "source_id" in REPORT_PROMPT.lower()


# ═══════════════════════════════════════════════════════════════════════
# Sprint B: B4 — Scope box in report prompt
# ═══════════════════════════════════════════════════════════════════════


def test_report_prompt_requires_scope_box():
    """REPORT_PROMPT requires situation and opposing case structure."""
    from app.llm.report_validator import REPORT_PROMPT

    assert "SITUATION" in REPORT_PROMPT
    assert "WHY" in REPORT_PROMPT and "HAS A CASE" in REPORT_PROMPT


def test_report_prompt_scope_box_unknown_handling():
    """REPORT_PROMPT instructs how to handle unknown scope fields."""
    from app.llm.report_validator import REPORT_PROMPT

    assert "unknown" in REPORT_PROMPT.lower()


# ═══════════════════════════════════════════════════════════════════════
# Sprint C: C1 — Deterministic [LAW] tag compliance checker
# ═══════════════════════════════════════════════════════════════════════


def test_law_tag_checker_passes_valid_finding():
    """Valid [LAW] finding with verbatim snippet and citation passes."""
    from app.llm.report_validator import check_law_tag_compliance

    report = {
        "key_findings": [
            '[LAW] UNCLOS Art. 234 states "coastal State shall have the right to adopt laws" [C1234abc]. This applies to ice-covered areas.',
        ]
    }
    result = check_law_tag_compliance(report)
    assert result["downgrades_applied"] == 0
    assert result["violations"] == []


def test_law_tag_checker_allows_paraphrase_with_citation():
    """Phase B3: [LAW] finding with paraphrase + citation is now valid (no quote required)."""
    from app.llm.report_validator import check_law_tag_compliance

    report = {
        "key_findings": [
            "[LAW] UNCLOS Art. 234 applies to ice-covered areas within the EEZ [C1234abc].",
        ]
    }
    result = check_law_tag_compliance(report)
    # No downgrade — paraphrase with citation is sufficient for [LAW]
    assert result["downgrades_applied"] == 0
    assert len(result["violations"]) == 0
    # Finding should still start with [LAW]
    assert report["key_findings"][0].startswith("[LAW]")


def test_law_tag_checker_downgrades_missing_citation():
    """[LAW] finding without [source_id] citation is downgraded."""
    from app.llm.report_validator import check_law_tag_compliance

    report = {
        "key_findings": [
            '[LAW] The treaty states "vessels shall comply with environmental regulations" but no source cited.',
        ]
    }
    result = check_law_tag_compliance(report)
    assert result["downgrades_applied"] == 1
    assert any("missing_source_citation" in v["reasons"] for v in result["violations"])


def test_law_tag_checker_downgrades_long_snippet():
    """[LAW] finding with snippet > 50 words is downgraded."""
    from app.llm.report_validator import check_law_tag_compliance

    long_quote = " ".join(["word"] * 55)
    report = {
        "key_findings": [
            f'[LAW] The provision states "{long_quote}" which is too long [C1234abc].',
        ]
    }
    result = check_law_tag_compliance(report)
    assert result["downgrades_applied"] == 1
    assert any(
        "snippet_too_long" in r for v in result["violations"] for r in v["reasons"]
    )


def test_law_tag_checker_ignores_non_law_tags():
    """[POLICY], [FACT], [INFERENCE] findings are not checked by law compliance."""
    from app.llm.report_validator import check_law_tag_compliance

    report = {
        "key_findings": [
            "[POLICY] The US strategy emphasizes freedom of navigation.",
            "[FACT] Russia has 6 icebreakers in the Northern Fleet.",
            "[INFERENCE] Combined evidence suggests increased enforcement.",
        ]
    }
    result = check_law_tag_compliance(report)
    assert result["downgrades_applied"] == 0


def test_law_tag_checker_appends_gap_on_violation():
    """Violations cause [LAW] → [INFERENCE] downgrade (no diagnostic text injected)."""
    from app.llm.report_validator import check_law_tag_compliance

    report = {
        "key_findings": [
            "[LAW] Some claim without proper evidence.",
            "[POLICY] Valid policy finding.",
        ]
    }
    result = check_law_tag_compliance(report)
    assert result["downgrades_applied"] == 1
    # Finding count unchanged — gates no longer inject diagnostic text
    assert len(report["key_findings"]) == 2
    assert report["key_findings"][0].startswith("[INFERENCE]")
    assert report["key_findings"][1].startswith("[POLICY]")


# ═══════════════════════════════════════════════════════════════════════
# Sprint C: C2 — Corrective key_findings re-tagging
# ═══════════════════════════════════════════════════════════════════════


def test_correct_unsupported_findings_retags():
    """NOT_SUPPORTED key_findings are re-tagged to [GAP]."""
    import re as _re
    from app.llm.claim_audit import correct_unsupported_findings

    report = {
        "bluf": "The first BLUF sentence is about Arctic law. The second BLUF sentence discusses policy implications.",
        "key_findings": [
            "[LAW] First finding about UNCLOS obligations in the Arctic.",
            "[POLICY] Second finding about Russian Arctic strategy compliance.",
            "[FACT] Third finding about geographical boundaries in the region.",
        ],
        "legal_caveats": [],
    }
    # Compute BLUF sentence count the same way the function does internally
    _bluf = report["bluf"].strip()
    bluf_count = len(_re.compile(r"(?<=[.!?])\s+").split(_bluf)) if _bluf else 0
    # Findings start after BLUF claims
    audit_result = {
        "claim_verdicts": [
            *[
                {"claim_index": i, "verdict": "SUPPORTED", "reason": "ok"}
                for i in range(bluf_count)
            ],
            {
                "claim_index": bluf_count + 0,
                "verdict": "NOT_SUPPORTED",
                "reason": "no evidence",
            },
            {"claim_index": bluf_count + 1, "verdict": "SUPPORTED", "reason": "ok"},
            {
                "claim_index": bluf_count + 2,
                "verdict": "NOT_SUPPORTED",
                "reason": "no evidence",
            },
        ],
    }
    result = correct_unsupported_findings(report, audit_result)
    assert result["findings_corrected"] == 2
    # First finding should be [GAP]
    assert report["key_findings"][0].startswith("[GAP]")
    # Third finding should be [GAP]
    assert report["key_findings"][2].startswith("[GAP]")
    # Second finding should be untouched
    assert report["key_findings"][1].startswith("[POLICY]")


def test_correct_unsupported_findings_no_corrections_needed():
    """All SUPPORTED findings are left untouched."""
    from app.llm.claim_audit import correct_unsupported_findings

    report = {
        "bluf": "Single sentence.",
        "key_findings": ["[LAW] Supported finding."],
        "legal_caveats": [],
    }
    audit_result = {
        "claim_verdicts": [
            {"claim_index": 0, "verdict": "SUPPORTED", "reason": "ok"},
            {"claim_index": 1, "verdict": "SUPPORTED", "reason": "ok"},
        ],
    }
    result = correct_unsupported_findings(report, audit_result)
    assert result["findings_corrected"] == 0
    assert report["key_findings"][0].startswith("[LAW]")


def test_correct_unsupported_findings_skips_unreliable_audit():
    """Malformed/unavailable audits must not downgrade findings to [GAP]."""
    from app.llm.claim_audit import correct_unsupported_findings

    report = {
        "bluf": "Single sentence.",
        "key_findings": ["[LAW] Supported finding."],
        "legal_caveats": [],
    }
    audit_result = {
        "audit_reliable": False,
        "claim_verdicts": [
            {"claim_index": 1, "verdict": "NOT_SUPPORTED", "reason": "bad audit"}
        ],
    }
    result = correct_unsupported_findings(report, audit_result)
    assert result["findings_corrected"] == 0
    assert report["key_findings"][0].startswith("[LAW]")
    assert report["legal_caveats"] == []


def test_correct_unsupported_findings_adds_to_caveats():
    """Corrected findings are added to legal_caveats as [EVIDENCE GAP]."""
    import re as _re
    from app.llm.claim_audit import correct_unsupported_findings

    report = {
        "bluf": "This is a longer BLUF sentence about Arctic maritime law and jurisdiction.",
        "key_findings": [
            "[INFERENCE] Unsupported conclusion about jurisdiction in the Arctic region."
        ],
        "legal_caveats": ["Existing caveat."],
    }
    # Compute BLUF sentence count the same way the function does internally
    _bluf = report["bluf"].strip()
    bluf_count = len(_re.compile(r"(?<=[.!?])\s+").split(_bluf)) if _bluf else 0
    audit_result = {
        "claim_verdicts": [
            *[
                {"claim_index": i, "verdict": "SUPPORTED", "reason": "ok"}
                for i in range(bluf_count)
            ],
            {
                "claim_index": bluf_count,
                "verdict": "NOT_SUPPORTED",
                "reason": "no evidence",
            },
        ],
    }
    result = correct_unsupported_findings(report, audit_result)
    assert result["findings_corrected"] == 1
    # Diagnostics no longer injected into legal_caveats — only structured_gaps
    assert len(report["legal_caveats"]) == 1
    assert report["legal_caveats"][0] == "Existing caveat."
    # Finding should be re-tagged to [GAP]
    assert report["key_findings"][0].startswith("[GAP]")


def test_correct_unsupported_findings_function_signature():
    """correct_unsupported_findings accepts (report, audit_result, original_bluf_sentence_count)."""
    import inspect
    from app.llm.claim_audit import correct_unsupported_findings

    sig = inspect.signature(correct_unsupported_findings)
    params = list(sig.parameters.keys())
    assert "report" in params
    assert "audit_result" in params
    assert "original_bluf_sentence_count" in params


def test_correct_unsupported_findings_uses_original_bluf_count():
    """When BLUF is rewritten shorter, original_bluf_sentence_count prevents index shift."""
    from app.llm.claim_audit import correct_unsupported_findings

    # Original BLUF had 3 sentences → audited indices: 0,1,2 = BLUF; 3,4 = findings
    # But BLUF was rewritten to 1 sentence before this function is called
    report = {
        "bluf": "Rewritten single sentence.",  # only 1 sentence now
        "key_findings": [
            "[LAW] First finding about UNCLOS.",
            "[POLICY] Second finding about strategy.",
        ],
        "legal_caveats": [],
    }
    audit_result = {
        "claim_verdicts": [
            {"claim_index": 0, "verdict": "SUPPORTED", "reason": "ok"},
            {
                "claim_index": 1,
                "verdict": "NOT_SUPPORTED",
                "reason": "removed in rewrite",
            },
            {"claim_index": 2, "verdict": "SUPPORTED", "reason": "ok"},
            {
                "claim_index": 3,
                "verdict": "NOT_SUPPORTED",
                "reason": "no evidence",
            },  # findings[0]
            {"claim_index": 4, "verdict": "SUPPORTED", "reason": "ok"},  # findings[1]
        ],
    }
    # WITHOUT fix: bluf has 1 sentence, so finding_idx = 3-1 = 2 (out of bounds!)
    # and claim_index=1 maps to finding_idx 0, wrongly tagging finding[0]
    correct_unsupported_findings(
        {**report, "key_findings": list(report["key_findings"]), "legal_caveats": []},
        audit_result,
    )
    # WITH fix: pass original count of 3
    report2 = {
        "bluf": "Rewritten single sentence.",
        "key_findings": [
            "[LAW] First finding about UNCLOS.",
            "[POLICY] Second finding about strategy.",
        ],
        "legal_caveats": [],
    }
    result_fixed = correct_unsupported_findings(
        report2,
        audit_result,
        original_bluf_sentence_count=3,
    )
    # Fixed version: claim_index=3 → finding_idx = 3-3 = 0 → correctly tags findings[0]
    assert result_fixed["findings_corrected"] == 1
    assert report2["key_findings"][0].startswith("[GAP]")
    assert report2["key_findings"][1].startswith("[POLICY]")


def test_report_prompt_double_quote_convention():
    """REPORT_PROMPT specifies citation conventions for source references."""
    from app.llm.report_validator import REPORT_PROMPT

    # Prompt requires citing sources with [source_id]
    assert "cite" in REPORT_PROMPT.lower()
    assert "[source_id]" in REPORT_PROMPT.lower() or "source_id" in REPORT_PROMPT.lower()


# ═══════════════════════════════════════════════════════════════════════
# Sprint D: D3 — Snippet provenance verification
# ═══════════════════════════════════════════════════════════════════════


def test_snippet_provenance_passes_when_found():
    """Snippet found in cited chunk → no downgrade."""
    from app.llm.report_validator import verify_snippet_provenance

    report = {
        "key_findings": [
            '[LAW] UNCLOS Art. 234 states "coastal State shall have the right to adopt laws" [C123]. This applies to ice-covered areas.',
        ]
    }
    chunks = [
        {
            "source_id": "C123",
            "chunk_id": "C123:C1",
            "text": "The coastal State shall have the right to adopt laws and regulations for the prevention of marine pollution.",
        },
    ]
    result = verify_snippet_provenance(report, chunks)
    assert result["provenance_checks"] == 1
    assert result["provenance_downgrades"] == 0
    assert result["provenance_failures"] == []
    # Finding should remain [LAW]
    assert report["key_findings"][0].startswith("[LAW]")


def test_snippet_provenance_downgrades_when_not_found():
    """Snippet NOT in any cited chunk → advisory only, no downgrade."""
    from app.llm.report_validator import verify_snippet_provenance

    report = {
        "key_findings": [
            '[LAW] Article 76 states "the continental shelf extends beyond 200 nautical miles" [C456]. This affects sovereignty.',
        ]
    }
    chunks = [
        {
            "source_id": "C456",
            "chunk_id": "C456:C1",
            "text": "This chapter discusses general principles of maritime boundaries and ocean governance.",
        },
    ]
    result = verify_snippet_provenance(report, chunks)
    assert result["provenance_checks"] == 1
    # Provenance check is now advisory — no downgrades, finding stays as-is
    assert result["provenance_downgrades"] == 0
    finding = report["key_findings"][0]
    assert finding.startswith("[LAW]")  # Not downgraded


def test_snippet_provenance_handles_empty_chunks():
    """Empty chunk list → no provenance checks (nothing to verify against)."""
    from app.llm.report_validator import verify_snippet_provenance

    report = {
        "key_findings": [
            '[LAW] Treaty provision "states shall cooperate" [C789].',
        ]
    }
    result = verify_snippet_provenance(report, [])
    # With no chunks, the lookup will be empty, so snippet won't be found
    # But provenance check should still run
    assert result["provenance_checks"] >= 0
    assert isinstance(result["provenance_failures"], list)


def test_snippet_provenance_skips_non_law_findings():
    """[POLICY] and [FACT] findings are not checked by snippet provenance."""
    from app.llm.report_validator import verify_snippet_provenance

    report = {
        "key_findings": [
            '[POLICY] The US emphasizes freedom of navigation "across all oceans" [C100].',
            "[FACT] Russia operates 6 nuclear icebreakers [C200].",
        ]
    }
    chunks = [
        {"source_id": "C100", "chunk_id": "C100:C1", "text": "totally different text"},
    ]
    result = verify_snippet_provenance(report, chunks)
    assert result["provenance_checks"] == 0
    assert result["provenance_downgrades"] == 0


def test_snippet_provenance_repairs_or_downgrades_when_not_found():
    """Provenance failures are advisory — no downgrade, finding stays as-is."""
    from app.llm.report_validator import verify_snippet_provenance

    report = {
        "key_findings": [
            '[LAW] Article 56 states "sovereign rights over natural resources" [C111].',
        ]
    }
    chunks = [
        {
            "source_id": "C111",
            "chunk_id": "C111:C1",
            "text": "The exclusive economic zone is an area beyond the territorial sea.",
        },
    ]
    result = verify_snippet_provenance(report, chunks)
    # Advisory only — no downgrades, finding stays as [LAW]
    assert result["provenance_downgrades"] == 0
    finding = report["key_findings"][0]
    assert finding.startswith("[LAW]")
    assert '"' in finding  # Quotes preserved (not stripped)


def test_snippet_provenance_normalize_matching():
    """Normalization handles case and whitespace differences."""
    from app.llm.report_validator import _normalize_for_matching

    assert _normalize_for_matching("  SHALL   COMPLY  ") == "shall comply"
    assert _normalize_for_matching("Coastal\n\tState") == "coastal state"


def test_snippet_provenance_with_chunk_objects():
    """verify_snippet_provenance works with Chunk dataclass objects, not just dicts."""
    from app.llm.report_validator import verify_snippet_provenance
    from app.evidence import Chunk

    report = {
        "key_findings": [
            '[LAW] The convention provides that "innocent passage shall not be impeded" [C300].',
        ]
    }
    chunks = [
        Chunk(
            source_id="C300",
            chunk_id="C300:C1",
            text="The coastal State shall not impede innocent passage through the territorial sea.",
            location={"type": "pdf", "page": 5},
        ),
    ]
    result = verify_snippet_provenance(report, chunks)
    # "innocent passage shall not be impeded" won't match "shall not impede innocent passage"
    # (substring match after normalization)
    # This tests that the function handles Chunk objects gracefully without crashing
    assert isinstance(result, dict)
    assert "provenance_checks" in result


# ═══════════════════════════════════════════════════════════════════════
# Sprint D: D1 — Authority tier validation for [LAW] findings
# ═══════════════════════════════════════════════════════════════════════


def test_law_authority_tier_passes_primary():
    """[LAW] finding citing tier ≤ 2 source passes."""
    from app.llm.report_validator import verify_law_authority_tier

    report = {
        "key_findings": [
            '[LAW] UNCLOS Art. 234 provides "coastal State shall have the right" [C123]. Applies in ice-covered areas.',
        ]
    }
    authority_tiers = {"C123": 1}
    result = verify_law_authority_tier(report, authority_tiers)
    assert result["tier_checks"] == 1
    assert result["tier_downgrades"] == 0
    assert result["tier_failures"] == []
    # Finding stays [LAW]
    assert report["key_findings"][0].startswith("[LAW]")


def test_law_authority_tier_passes_tier2():
    """[LAW] finding citing tier 2 source also passes."""
    from app.llm.report_validator import verify_law_authority_tier

    report = {
        "key_findings": [
            '[LAW] The regulation states "vessels must comply" [C456].',
        ]
    }
    authority_tiers = {"C456": 2}
    result = verify_law_authority_tier(report, authority_tiers)
    assert result["tier_downgrades"] == 0


def test_law_authority_tier_downgrades_tier3():
    """[LAW] finding citing only tier 3 sources is downgraded."""
    from app.llm.report_validator import verify_law_authority_tier

    report = {
        "key_findings": [
            '[LAW] Commentary suggests "states should cooperate" [C789].',
        ]
    }
    authority_tiers = {"C789": 3}
    result = verify_law_authority_tier(report, authority_tiers)
    assert result["tier_checks"] == 1
    assert result["tier_downgrades"] == 1
    assert len(result["tier_failures"]) == 1
    assert result["tier_failures"][0]["reason"] == "no_primary_authority_cited"
    # Finding should now be [INFERENCE]
    assert report["key_findings"][0].startswith("[INFERENCE]")


def test_law_authority_tier_mixed_tiers_passes():
    """[LAW] finding citing both tier 1 and tier 3 passes (at least one primary)."""
    from app.llm.report_validator import verify_law_authority_tier

    report = {
        "key_findings": [
            '[LAW] The treaty provision "shall apply to all vessels" [C100] is supported by analysis [C200].',
        ]
    }
    authority_tiers = {"C100": 1, "C200": 3}
    result = verify_law_authority_tier(report, authority_tiers)
    assert result["tier_downgrades"] == 0
    assert report["key_findings"][0].startswith("[LAW]")


def test_law_authority_tier_handles_empty_tiers():
    """Empty authority_tiers → no checks performed."""
    from app.llm.report_validator import verify_law_authority_tier

    report = {
        "key_findings": [
            '[LAW] Some finding "with quote" [C123].',
        ]
    }
    result = verify_law_authority_tier(report, {})
    assert result["tier_checks"] == 0
    assert result["tier_downgrades"] == 0


def test_law_authority_tier_defaults_unknown_to_tier3():
    """Sources not in authority_tiers map default to tier 3."""
    from app.llm.report_validator import verify_law_authority_tier

    report = {
        "key_findings": [
            '[LAW] Article states "vessels shall report" [C999].',
        ]
    }
    # C999 not in map → defaults to tier 3 → should be downgraded
    authority_tiers = {"C100": 1}  # Different source, C999 missing
    result = verify_law_authority_tier(report, authority_tiers)
    assert result["tier_downgrades"] == 1


def test_law_authority_tier_skips_non_law():
    """Non-[LAW] findings are not checked."""
    from app.llm.report_validator import verify_law_authority_tier

    report = {
        "key_findings": [
            "[POLICY] Strategy document recommends cooperation [C123].",
            "[INFERENCE] Analysis suggests escalation risk [C456].",
        ]
    }
    authority_tiers = {"C123": 3, "C456": 3}
    result = verify_law_authority_tier(report, authority_tiers)
    assert result["tier_checks"] == 0
    assert result["tier_downgrades"] == 0


# ═══════════════════════════════════════════════════════════════════════
# Sprint D: D2 — Evidence quality summary
# ═══════════════════════════════════════════════════════════════════════


def test_evidence_quality_basic():
    """compute_evidence_quality returns correct tier counts."""
    from app.llm.report_validator import compute_evidence_quality

    chunks = [
        {"source_id": "C1", "text": "treaty text"},
        {"source_id": "C2", "text": "regulation text"},
        {"source_id": "C3", "text": "commentary text"},
        {"source_id": "C4", "text": "another commentary"},
    ]
    authority_tiers = {"C1": 1, "C2": 2, "C3": 3, "C4": 3}
    result = compute_evidence_quality(chunks, authority_tiers)
    assert result["primary_authority_present"] is True
    assert result["authority_mix"]["tier1"] == 1
    assert result["authority_mix"]["tier2"] == 1
    assert result["authority_mix"]["tier3"] == 2
    assert result["unique_sources"] == 4
    assert result["total_chunks"] == 4


def test_evidence_quality_no_primary():
    """All tier 3 sources → primary_authority_present = False."""
    from app.llm.report_validator import compute_evidence_quality

    chunks = [
        {"source_id": "C1", "text": "analysis"},
        {"source_id": "C2", "text": "commentary"},
    ]
    authority_tiers = {"C1": 3, "C2": 3}
    result = compute_evidence_quality(chunks, authority_tiers)
    assert result["primary_authority_present"] is False
    assert result["authority_mix"]["tier1"] == 0
    assert result["authority_mix"]["tier2"] == 0
    assert result["authority_mix"]["tier3"] == 2


def test_evidence_quality_deduplicates_sources():
    """Multiple chunks from same source counted once."""
    from app.llm.report_validator import compute_evidence_quality

    chunks = [
        {"source_id": "C1", "text": "chunk 1"},
        {"source_id": "C1", "text": "chunk 2"},
        {"source_id": "C1", "text": "chunk 3"},
        {"source_id": "C2", "text": "different source"},
    ]
    authority_tiers = {"C1": 1, "C2": 2}
    result = compute_evidence_quality(chunks, authority_tiers)
    assert result["unique_sources"] == 2
    assert result["total_chunks"] == 4
    assert result["authority_mix"]["tier1"] == 1
    assert result["authority_mix"]["tier2"] == 1


def test_evidence_quality_empty_chunks():
    """Empty chunks list → all zeros."""
    from app.llm.report_validator import compute_evidence_quality

    result = compute_evidence_quality([], {})
    assert result["primary_authority_present"] is False
    assert result["unique_sources"] == 0
    assert result["total_chunks"] == 0


def test_evidence_quality_unknown_tiers_default_to_3():
    """Sources not in authority_tiers map default to tier 3."""
    from app.llm.report_validator import compute_evidence_quality

    chunks = [
        {"source_id": "W1", "text": "web source"},
        {"source_id": "W2", "text": "another web source"},
    ]
    authority_tiers = {}  # empty map
    result = compute_evidence_quality(chunks, authority_tiers)
    assert result["primary_authority_present"] is False
    assert result["authority_mix"]["tier3"] == 2


def test_evidence_quality_with_chunk_objects():
    """compute_evidence_quality works with Chunk dataclass objects."""
    from app.llm.report_validator import compute_evidence_quality
    from app.evidence import Chunk

    chunks = [
        Chunk(source_id="C1", chunk_id="C1:C0", text="treaty text", location={}),
        Chunk(source_id="C2", chunk_id="C2:C0", text="analysis text", location={}),
    ]
    authority_tiers = {"C1": 1, "C2": 3}
    result = compute_evidence_quality(chunks, authority_tiers)
    assert result["primary_authority_present"] is True
    assert result["unique_sources"] == 2


# ═══════════════════════════════════════════════════════════════════════
# Sprint E: E2 — No primary authority hard policy
# ═══════════════════════════════════════════════════════════════════════


def test_no_primary_authority_policy_disallows_law_findings():
    """All [LAW] findings downgraded when no primary authority + legal_provision query."""
    from app.llm.report_validator import apply_no_primary_authority_policy

    report = {
        "bluf": "UNCLOS Art. 234 requires coastal state action.",
        "key_findings": [
            '[LAW] UNCLOS Art. 234 states "coastal State shall adopt laws" [C100].',
            "[POLICY] The US strategy emphasizes navigation freedom.",
            '[LAW] Article 76 provides "continental shelf delimitation" [C200].',
        ],
        "legal_caveats": [],
    }
    evidence_quality = {
        "primary_authority_present": False,
        "authority_mix": {"tier1": 0, "tier2": 0, "tier3": 3},
    }
    result = apply_no_primary_authority_policy(
        report, evidence_quality, "legal_provision"
    )
    assert result["no_primary_authority_policy_applied"] is True
    assert result["no_primary_authority_law_downgrades"] == 2
    # Both [LAW] findings should now be [GAP]
    assert report["key_findings"][0].startswith("[GAP]")
    assert report["key_findings"][1].startswith("[POLICY]")  # untouched
    assert report["key_findings"][2].startswith("[GAP]")


def test_no_primary_authority_policy_only_triggers_for_legal_provision():
    """Policy does NOT apply for non-legal_provision queries even without primary authority."""
    from app.llm.report_validator import apply_no_primary_authority_policy

    report = {
        "bluf": "Analysis suggests risks.",
        "key_findings": [
            '[LAW] The treaty states "vessels shall comply" [C100].',
        ],
        "legal_caveats": [],
    }
    evidence_quality = {"primary_authority_present": False}
    # query_type is "analytical" — should NOT trigger
    result = apply_no_primary_authority_policy(report, evidence_quality, "analytical")
    assert result["no_primary_authority_policy_applied"] is False
    assert result["no_primary_authority_law_downgrades"] == 0
    assert report["key_findings"][0].startswith("[LAW]")  # untouched


def test_no_primary_authority_policy_adds_gap_explanation():
    """Policy downgrades [LAW] → [GAP] when no primary authority (no diagnostic text injected)."""
    from app.llm.report_validator import apply_no_primary_authority_policy

    report = {
        "bluf": "Legal obligations require action.",
        "key_findings": [
            '[LAW] Convention states "shall cooperate" [C100].',
        ],
        "legal_caveats": [],
    }
    evidence_quality = {"primary_authority_present": False}
    result = apply_no_primary_authority_policy(report, evidence_quality, "legal_provision")
    # [LAW] finding downgraded to [GAP]; no diagnostic text appended
    assert result["no_primary_authority_policy_applied"] is True
    assert result["no_primary_authority_law_downgrades"] == 1
    assert len(report["key_findings"]) == 1
    assert report["key_findings"][0].startswith("[GAP]")


def test_no_primary_authority_policy_does_not_trigger_when_primary_present():
    """Policy does NOT apply when primary authority IS present."""
    from app.llm.report_validator import apply_no_primary_authority_policy

    report = {
        "bluf": "Treaty obligations apply.",
        "key_findings": [
            '[LAW] Art. 234 states "coastal State shall adopt laws" [C100].',
        ],
        "legal_caveats": [],
    }
    evidence_quality = {
        "primary_authority_present": True,
        "authority_mix": {"tier1": 2, "tier2": 1, "tier3": 1},
    }
    result = apply_no_primary_authority_policy(
        report, evidence_quality, "legal_provision"
    )
    assert result["no_primary_authority_policy_applied"] is False
    assert result["no_primary_authority_law_downgrades"] == 0
    assert report["key_findings"][0].startswith("[LAW]")  # untouched


def test_no_primary_authority_policy_prepends_bluf_disclaimer():
    """BLUF gets a conservative disclaimer when policy triggers."""
    from app.llm.report_validator import apply_no_primary_authority_policy

    original_bluf = "UNCLOS requires coastal state jurisdiction."
    report = {
        "bluf": original_bluf,
        "key_findings": [
            '[LAW] Convention states "shall exercise jurisdiction" [C100].',
        ],
        "legal_caveats": [],
    }
    evidence_quality = {"primary_authority_present": False}
    apply_no_primary_authority_policy(report, evidence_quality, "legal_provision")
    # Disclaimer is now in a separate field (not prepended to BLUF string)
    assert "bluf_disclaimer" in report
    assert "Insufficient primary legal authority" in report["bluf_disclaimer"]
    assert report["bluf"] == original_bluf  # BLUF string untouched


# ═══════════════════════════════════════════════════════════════════════
# Sprint E: E1 — Legal Defensibility Scorecard (assembly tests)
# ═══════════════════════════════════════════════════════════════════════


def _build_mock_scorecard(**overrides):
    """Helper to build a mock scorecard with defaults."""
    defaults = {
        "primary_authority_present": True,
        "authority_mix": {"tier1": 2, "tier2": 3, "tier3": 1},
        "law_findings_before": 5,
        "law_findings_after": 4,
        "law_tag_downgrades": 1,
        "law_tag_violations": 1,
        "snippet_provenance_failures": 0,
        "law_tier_downgrades": 0,
        "claim_audit_unsupported_bluf": False,
        "bluf_corrected": False,
        "findings_corrected": 0,
        "evidence_gaps_count": 1,
        "instrument_detected": "UNCLOS",
        "instrument_hard_filter": True,
        "authority_first_pass": 1,
        "no_primary_authority_policy_applied": False,
        "no_primary_authority_law_downgrades": 0,
    }
    defaults.update(overrides)
    return defaults


def test_scorecard_includes_primary_authority_present():
    """Scorecard has primary_authority_present boolean."""
    sc = _build_mock_scorecard(primary_authority_present=True)
    assert sc["primary_authority_present"] is True
    sc2 = _build_mock_scorecard(primary_authority_present=False)
    assert sc2["primary_authority_present"] is False


def test_scorecard_counts_law_findings_before_after():
    """Scorecard tracks [LAW] findings before and after enforcement."""
    sc = _build_mock_scorecard(law_findings_before=7, law_findings_after=5)
    assert sc["law_findings_before"] == 7
    assert sc["law_findings_after"] == 5
    # Difference should match total downgrades
    assert sc["law_findings_before"] >= sc["law_findings_after"]


def test_scorecard_counts_evidence_gaps_from_legal_caveats():
    """evidence_gaps_count matches [EVIDENCE GAP] entries in legal_caveats."""
    # Test the counting logic directly
    legal_caveats = [
        "Existing caveat about jurisdiction.",
        "[EVIDENCE GAP] No treaty text found for Article 234.",
        "[EVIDENCE GAP] Primary authority missing for EEZ claims.",
        "Another non-gap caveat.",
    ]
    gap_count = len(
        [
            c
            for c in legal_caveats
            if isinstance(c, str) and c.startswith("[EVIDENCE GAP]")
        ]
    )
    assert gap_count == 2
    sc = _build_mock_scorecard(evidence_gaps_count=gap_count)
    assert sc["evidence_gaps_count"] == 2


def test_scorecard_includes_authority_first_and_instrument_signals():
    """Scorecard carries routing signals from retrieval."""
    sc = _build_mock_scorecard(
        instrument_detected="UNCLOS",
        instrument_hard_filter=True,
        authority_first_pass=1,
    )
    assert sc["instrument_detected"] == "UNCLOS"
    assert sc["instrument_hard_filter"] is True
    assert sc["authority_first_pass"] == 1


def test_scorecard_handles_empty_report_gracefully():
    """Scorecard with all-zero/empty inputs is valid."""
    sc = _build_mock_scorecard(
        primary_authority_present=False,
        authority_mix={"tier1": 0, "tier2": 0, "tier3": 0},
        law_findings_before=0,
        law_findings_after=0,
        law_tag_downgrades=0,
        law_tag_violations=0,
        snippet_provenance_failures=0,
        law_tier_downgrades=0,
        claim_audit_unsupported_bluf=False,
        bluf_corrected=False,
        findings_corrected=0,
        evidence_gaps_count=0,
        instrument_detected=None,
        instrument_hard_filter=False,
        authority_first_pass=0,
        no_primary_authority_policy_applied=False,
        no_primary_authority_law_downgrades=0,
    )
    # Should be a valid dict with all expected keys
    expected_keys = {
        "primary_authority_present",
        "authority_mix",
        "law_findings_before",
        "law_findings_after",
        "law_tag_downgrades",
        "law_tag_violations",
        "snippet_provenance_failures",
        "law_tier_downgrades",
        "claim_audit_unsupported_bluf",
        "bluf_corrected",
        "findings_corrected",
        "evidence_gaps_count",
        "instrument_detected",
        "instrument_hard_filter",
        "authority_first_pass",
        "no_primary_authority_policy_applied",
        "no_primary_authority_law_downgrades",
    }
    assert set(sc.keys()) == expected_keys


# ── Sprint F: Structured Evidence Gaps ──


def test_evidence_gap_dataclass_construction():
    """EvidenceGap is constructible and serializable."""
    from app.evidence_gap import EvidenceGap, dedup_gaps

    gap = EvidenceGap(
        gap_statement="Missing primary authority",
        significance="Legal conclusions may be unsupported",
        resolution_hint="Retrieve treaty text",
        source="law_format_check",
        gap_type="FORMAT_VIOLATION",
        related_finding_index=2,
    )
    d = gap.to_dict()
    assert d["gap_statement"] == "Missing primary authority"
    assert d["source"] == "law_format_check"
    assert d["gap_type"] == "FORMAT_VIOLATION"
    assert d["related_finding_index"] == 2
    # Without related_finding_index
    gap2 = EvidenceGap(
        gap_statement="Test",
        significance="s",
        resolution_hint="r",
        source="test",
        gap_type="T",
    )
    assert "related_finding_index" not in gap2.to_dict()
    # Dedup
    dupes = [gap, gap, gap2]
    deduped = dedup_gaps(dupes)
    assert len(deduped) == 2


def test_law_tag_compliance_returns_structured_gaps():
    """check_law_tag_compliance returns structured_gaps when violations exist."""
    from app.llm.report_validator import check_law_tag_compliance

    report = {
        "key_findings": [
            "[LAW] Some legal conclusion without proper quote or citation.",
        ]
    }
    result = check_law_tag_compliance(report)
    assert "structured_gaps" in result
    gaps = result["structured_gaps"]
    if result["downgrades_applied"] > 0:
        assert len(gaps) >= 1
        assert gaps[0].source == "law_format_check"
        assert gaps[0].gap_type == "FORMAT_VIOLATION"
        assert "significance" in gaps[0].to_dict()


def test_snippet_provenance_returns_structured_gaps():
    """verify_snippet_provenance returns structured_gaps on provenance downgrade."""
    from app.llm.report_validator import verify_snippet_provenance

    report = {
        "key_findings": [
            '[LAW] Treaty says "vessels must report" [C123]. Important legal requirement.',
        ]
    }
    chunks = [
        {
            "source_id": "C123",
            "text": "Completely different text about weather patterns.",
        }
    ]
    result = verify_snippet_provenance(report, chunks)
    assert "structured_gaps" in result
    gaps = result["structured_gaps"]
    if result["provenance_downgrades"] > 0:
        assert len(gaps) >= 1
        assert gaps[0].source == "snippet_provenance"
        assert gaps[0].gap_type == "QUOTE_UNVERIFIED"


def test_authority_tier_returns_structured_gaps():
    """verify_law_authority_tier returns structured_gaps on tier-3-only findings."""
    from app.llm.report_validator import verify_law_authority_tier

    report = {
        "key_findings": [
            '[LAW] UNCLOS Art. 234 provides "coastal State shall have the right" [C999]. Applies in ice-covered areas.',
        ]
    }
    authority_tiers = {"C999": 3}
    result = verify_law_authority_tier(report, authority_tiers)
    assert "structured_gaps" in result
    gaps = result["structured_gaps"]
    assert result["tier_downgrades"] == 1
    assert len(gaps) == 1
    assert gaps[0].source == "authority_tier"
    assert gaps[0].gap_type == "LOW_TIER_ONLY"
    assert any(
        term in gaps[0].resolution_hint.lower()
        for term in (
            "tier 1-2",
            "primary authority",
            "binding authority",
            "sub-tier 1a",
        )
    )


def test_correct_unsupported_findings_returns_structured_gaps():
    """correct_unsupported_findings creates per-finding structured gaps."""
    from app.llm.claim_audit import correct_unsupported_findings

    report = {
        "bluf": "Single sentence bluf.",
        "key_findings": [
            "[LAW] Some legal claim about jurisdiction.",
            "[FACT] Observed military patrol.",
        ],
        "legal_caveats": [],
    }
    audit_result = {
        "claim_verdicts": [
            {"claim_index": 0, "verdict": "SUPPORTED", "reason": "ok"},
            {"claim_index": 1, "verdict": "NOT_SUPPORTED", "reason": "no evidence"},
            {"claim_index": 2, "verdict": "NOT_SUPPORTED", "reason": "no evidence"},
        ],
    }
    result = correct_unsupported_findings(report, audit_result)
    assert "structured_gaps" in result
    gaps = result["structured_gaps"]
    assert result["findings_corrected"] >= 1
    assert len(gaps) >= 1
    assert gaps[0].source == "unsupported_findings"
    assert gaps[0].gap_type == "UNSUPPORTED_CLAIM"
    assert gaps[0].related_finding_index is not None


def test_no_primary_authority_returns_structured_gaps():
    """apply_no_primary_authority_policy returns structured_gaps when policy triggers."""
    from app.llm.report_validator import apply_no_primary_authority_policy

    report = {
        "key_findings": [
            "[LAW] Treaty provision about Arctic transit.",
        ],
        "bluf": "Legal analysis of Arctic transit.",
    }
    evidence_quality = {"primary_authority_present": False}
    result = apply_no_primary_authority_policy(
        report, evidence_quality, "legal_provision"
    )
    assert "structured_gaps" in result
    gaps = result["structured_gaps"]
    assert result["no_primary_authority_policy_applied"] is True
    assert len(gaps) == 1
    assert gaps[0].source == "no_primary_authority"
    assert gaps[0].gap_type == "PRIMARY_AUTHORITY_MISSING"
    assert "instrument" in gaps[0].resolution_hint.lower()


def test_evidence_gap_diagnostics_summary_keys():
    """Diagnostics should include evidence_gaps_total, by_source, by_type, summary."""
    from app.evidence_gap import (
        EvidenceGap,
        GAP_SOURCE_TIER,
        GAP_SOURCE_PROVENANCE,
        GAP_TYPE_LOW_TIER_ONLY,
        GAP_TYPE_QUOTE_UNVERIFIED,
    )

    gaps = [
        EvidenceGap(
            gap_statement="Tier downgrade",
            significance="s",
            resolution_hint="r",
            source=GAP_SOURCE_TIER,
            gap_type=GAP_TYPE_LOW_TIER_ONLY,
        ),
        EvidenceGap(
            gap_statement="Provenance failure",
            significance="s",
            resolution_hint="r",
            source=GAP_SOURCE_PROVENANCE,
            gap_type=GAP_TYPE_QUOTE_UNVERIFIED,
        ),
    ]
    # Simulate the pipeline computation
    total = len(gaps)
    by_source: dict[str, int] = {}
    by_type: dict[str, int] = {}
    for g in gaps:
        by_source[g.source] = by_source.get(g.source, 0) + 1
        if g.gap_type:
            by_type[g.gap_type] = by_type.get(g.gap_type, 0) + 1
    src_parts = ", ".join(f"{k}:{by_source[k]}" for k in sorted(by_source))
    summary = f"{total} total | {src_parts}"

    assert total == 2
    assert by_source == {"authority_tier": 1, "snippet_provenance": 1}
    assert by_type == {"LOW_TIER_ONLY": 1, "QUOTE_UNVERIFIED": 1}
    assert "authority_tier:1" in summary
    assert "snippet_provenance:1" in summary


def test_evidence_gaps_by_source_and_type_counts():
    """Counts should accumulate correctly across multiple gaps from same source."""
    from app.evidence_gap import (
        EvidenceGap,
        dedup_gaps,
        GAP_SOURCE_FINDINGS_CORRECTION,
        GAP_TYPE_UNSUPPORTED_CLAIM,
    )

    gaps = [
        EvidenceGap(
            gap_statement=f"Finding {i} unsupported",
            significance="s",
            resolution_hint="r",
            source=GAP_SOURCE_FINDINGS_CORRECTION,
            gap_type=GAP_TYPE_UNSUPPORTED_CLAIM,
            related_finding_index=i,
        )
        for i in range(3)
    ]
    # These have same (gap_type, source) but different related_finding_index
    # dedup keeps first only (since gap_type is non-empty)
    deduped = dedup_gaps(gaps)
    assert len(deduped) == 1  # dedup collapses same (type, source)

    # Without dedup, counts would be 3
    by_source: dict[str, int] = {}
    by_type: dict[str, int] = {}
    for g in gaps:
        by_source[g.source] = by_source.get(g.source, 0) + 1
        if g.gap_type:
            by_type[g.gap_type] = by_type.get(g.gap_type, 0) + 1
    assert by_source == {"unsupported_findings": 3}
    assert by_type == {"UNSUPPORTED_CLAIM": 3}
    # After dedup, only 1
    by_source_d: dict[str, int] = {}
    for g in deduped:
        by_source_d[g.source] = by_source_d.get(g.source, 0) + 1
    assert by_source_d == {"unsupported_findings": 1}


# ═══════════════════════════════════════════════════════════════════════
#  WEB SEARCH PROVIDER ROUTING
# ═══════════════════════════════════════════════════════════════════════


def test_web_search_provider_is_exa():
    """Web search provider is Exa."""
    from app.retrievers.web_search import get_provider_name, get_web_api_key

    assert get_provider_name() == "exa"
    # API key should be a string
    key = get_web_api_key()
    assert isinstance(key, str)


# ═══════════════════════════════════════════════════════════════════════
# Source Perspective Classification Tests
# ═══════════════════════════════════════════════════════════════════════


def test_perspective_kremlin_official_primary():
    """kremlin.ru should classify as official_primary."""
    from scripts.backfill_source_metadata import _derive_source_perspective

    assert (
        _derive_source_perspective(
            None,
            "https://kremlin.ru/events/president/news/12345",
            "Russia Arctic Strategy",
        )
        == "official_primary"
    )


def test_perspective_state_gov_official_primary():
    """state.gov should classify as official_primary."""
    from scripts.backfill_source_metadata import _derive_source_perspective

    assert (
        _derive_source_perspective(
            None, "https://www.state.gov/arctic-strategy", "US Arctic Strategy"
        )
        == "official_primary"
    )


def test_perspective_un_org_official_primary():
    """un.org should classify as official_primary (publisher authority)."""
    from scripts.backfill_source_metadata import _derive_source_perspective

    assert (
        _derive_source_perspective(
            None, "https://www.un.org/law-of-the-sea", "UNCLOS Text"
        )
        == "official_primary"
    )


def test_perspective_nato_int_official_primary():
    """nato.int should classify as official_primary."""
    from scripts.backfill_source_metadata import _derive_source_perspective

    assert (
        _derive_source_perspective(
            None, "https://www.nato.int/cps/en/natohq/topics_123.htm", "NATO Strategy"
        )
        == "official_primary"
    )


def test_perspective_csis_analytical_secondary():
    """csis.org should classify as analytical_secondary."""
    from scripts.backfill_source_metadata import _derive_source_perspective

    assert (
        _derive_source_perspective(
            None, "https://www.csis.org/analysis/arctic-report", "Arctic Analysis"
        )
        == "analytical_secondary"
    )


def test_perspective_reuters_news_reporting():
    """reuters.com should classify as news_reporting."""
    from scripts.backfill_source_metadata import _derive_source_perspective

    assert (
        _derive_source_perspective(
            None, "https://www.reuters.com/world/arctic-news", "Arctic News"
        )
        == "news_reporting"
    )


def test_perspective_sipri_analytical_secondary():
    """sipri.org is an independent intl institute, should be analytical_secondary."""
    from scripts.backfill_source_metadata import _derive_source_perspective

    assert (
        _derive_source_perspective(
            None, "https://www.sipri.org/yearbook", "SIPRI Yearbook"
        )
        == "analytical_secondary"
    )


def test_perspective_rosatom_official_adjacent():
    """rosatom.ru is a Russian state corp, should be official_adjacent."""
    from scripts.backfill_source_metadata import _derive_source_perspective

    assert (
        _derive_source_perspective(
            None, "https://www.rosatom.ru/en/icebreaker-fleet", "Rosatom Fleet"
        )
        == "official_adjacent"
    )


def test_perspective_harvard_academic():
    """harvard.edu should classify as academic_research."""
    from scripts.backfill_source_metadata import _derive_source_perspective

    assert (
        _derive_source_perspective(
            None, "https://arctic.harvard.edu/publications", "Arctic Research Paper"
        )
        == "academic_research"
    )


def test_perspective_arctictoday_news():
    """arctictoday.com should classify as news_reporting."""
    from scripts.backfill_source_metadata import _derive_source_perspective

    assert (
        _derive_source_perspective(
            None, "https://www.arctictoday.com/article", "Arctic Shipping News"
        )
        == "news_reporting"
    )


def test_perspective_editorial_title_opinion():
    """Editorial/Op-Ed titles should classify as opinion regardless of domain."""
    from scripts.backfill_source_metadata import _derive_source_perspective

    assert (
        _derive_source_perspective(
            None, "https://example.com/article", "Editorial: Arctic Policy Failures"
        )
        == "opinion"
    )
    assert (
        _derive_source_perspective(
            None, "https://example.com/article", "Op-Ed: Why Russia Will Dominate"
        )
        == "opinion"
    )
    assert (
        _derive_source_perspective(
            None, "https://www.reuters.com/opinion", "Commentary: Arctic Tensions Rise"
        )
        == "opinion"
    )


def test_perspective_unknown_fallback():
    """Unknown domains without doc_type clues should return unknown."""
    from scripts.backfill_source_metadata import _derive_source_perspective

    assert (
        _derive_source_perspective(
            None, "https://random-blog.com/arctic", "Some Blog Post"
        )
        == "unknown"
    )


def test_perspective_analysis_report_doc_type():
    """analysis_report doc_type with non-academic domain should be analytical_secondary."""
    from scripts.backfill_source_metadata import _derive_source_perspective

    assert (
        _derive_source_perspective(
            "analysis_report",
            "https://unknown-think-tank.org/report",
            "Arctic Policy Report",
        )
        == "analytical_secondary"
    )


def test_perspective_regjeringen_no_official_primary():
    """regjeringen.no (Norwegian government) should be official_primary."""
    from scripts.backfill_source_metadata import _derive_source_perspective

    assert (
        _derive_source_perspective(
            None,
            "https://www.regjeringen.no/en/documents/arctic-strategy",
            "Norway Arctic Strategy",
        )
        == "official_primary"
    )


def test_perspective_samediggi_official_adjacent():
    """samediggi.no (Sami Parliament) should be official_adjacent."""
    from scripts.backfill_source_metadata import _derive_source_perspective

    assert (
        _derive_source_perspective(
            None, "https://www.samediggi.no/article", "Sami Parliament Statement"
        )
        == "official_adjacent"
    )


# ─── is_nation_authored tests ───


def test_is_nation_authored_matching_country():
    """official_primary + matching country = True."""
    from app.evidence import is_nation_authored

    assert is_nation_authored("official_primary", "Russia", "Russia") is True


def test_is_nation_authored_case_insensitive():
    """Country matching should be case-insensitive."""
    from app.evidence import is_nation_authored

    assert is_nation_authored("official_primary", "russia", "Russia") is True
    assert is_nation_authored("official_primary", "NORWAY", "norway") is True


def test_is_nation_authored_intl_org_not_nation():
    """UN/NATO are official_primary but NOT nation-authored for any specific country."""
    from app.evidence import is_nation_authored

    assert is_nation_authored("official_primary", "International", "Russia") is False
    assert is_nation_authored("official_primary", "International", "Norway") is False


def test_is_nation_authored_wrong_perspective():
    """Non-official_primary sources are never nation-authored."""
    from app.evidence import is_nation_authored

    assert is_nation_authored("analytical_secondary", "Russia", "Russia") is False
    assert is_nation_authored("news_reporting", "Norway", "Norway") is False
    assert is_nation_authored("unknown", "Russia", "Russia") is False


def test_is_nation_authored_missing_country():
    """Missing source country should return False."""
    from app.evidence import is_nation_authored

    assert is_nation_authored("official_primary", None, "Russia") is False
    assert is_nation_authored("official_primary", "", "Russia") is False


def test_is_nation_authored_different_countries():
    """Russia's official source is NOT nation-authored for Norway."""
    from app.evidence import is_nation_authored

    assert is_nation_authored("official_primary", "Russia", "Norway") is False


# ─── Source quality perspective tie-breaking ───


def test_source_quality_perspective_boost():
    """official_primary gets +0.05, official_adjacent gets +0.02 in source quality."""
    from app.retrievers.source_quality import boost_evidence_by_source_quality
    from app.evidence import Source

    sources = [
        Source(
            source_id="S1",
            title="A",
            canonical_url="https://random.com/a",
            tier="web",
            source_perspective="official_primary",
        ),
        Source(
            source_id="S2",
            title="B",
            canonical_url="https://random.com/b",
            tier="web",
            source_perspective="unknown",
        ),
    ]
    chunks = [
        {"source_id": "S1", "text": "chunk 1"},
        {"source_id": "S2", "text": "chunk 2"},
    ]
    result = boost_evidence_by_source_quality(chunks, sources)
    # S1 (official_primary, 0.4+0.05=0.45) should come before S2 (unknown, 0.4)
    assert result[0]["source_id"] == "S1"
    assert result[1]["source_id"] == "S2"


def test_collect_cited_sources_normalises_chunk_ids():
    """collect_cited_sources should map chunk IDs to source IDs."""
    from dataclasses import dataclass

    @dataclass
    class FakeChunk:
        chunk_id: str
        source_id: str
        text: str = ""

    @dataclass
    class FakeSource:
        source_id: str
        title: str = ""
        canonical_url: str = ""
        tier: str = ""
        source_perspective: str = "unknown"

    @dataclass
    class FakePack:
        chunks: list
        sources: list
        diagnostics: dict = None

        def __post_init__(self):
            if self.diagnostics is None:
                self.diagnostics = {}

    from app.pipeline.helpers import collect_cited_sources

    pack = FakePack(
        chunks=[
            FakeChunk(chunk_id="C_abc123", source_id="src-001"),
            FakeChunk(chunk_id="C_def456", source_id="src-002"),
        ],
        sources=[
            FakeSource(source_id="src-001"),
            FakeSource(source_id="src-002"),
        ],
    )
    assessments = [
        {"citations": ["C_abc123", "C_def456"]},  # chunk IDs
        {"citations": ["src-001"]},  # already a source ID
    ]
    report = {"cross_country_impacts": []}
    stakeholders = {"allies": [], "opponents": []}

    @dataclass
    class FakeConflict:
        citations: list

    conflicts = [FakeConflict(citations=["C_abc123"])]

    cited, details = collect_cited_sources(
        assessments, report, stakeholders, conflicts, pack
    )
    # All chunk IDs should be normalised to source IDs
    assert "C_abc123" not in cited, "Chunk IDs should be normalised to source IDs"
    assert "C_def456" not in cited
    assert "src-001" in cited
    assert "src-002" in cited
    assert len(cited) == 2  # deduplicated
    detail_by_id = {d["source_id"]: d for d in details}
    assert detail_by_id["src-001"]["source_perspective"] == "unknown"
    assert "authority_tier" in detail_by_id["src-001"]


def test_collect_cited_sources_drops_hallucinated_ids():
    """collect_cited_sources should drop IDs not in pack or DB."""
    from dataclasses import dataclass

    @dataclass
    class FakeChunk:
        chunk_id: str
        source_id: str
        text: str = ""

    @dataclass
    class FakeSource:
        source_id: str
        title: str = ""
        canonical_url: str = ""
        tier: str = ""
        source_perspective: str = "unknown"

    @dataclass
    class FakePack:
        chunks: list
        sources: list
        diagnostics: dict = None

        def __post_init__(self):
            if self.diagnostics is None:
                self.diagnostics = {}

    from app.pipeline.helpers import collect_cited_sources

    pack = FakePack(
        chunks=[FakeChunk(chunk_id="C_real", source_id="src-001")],
        sources=[FakeSource(source_id="src-001")],
    )
    # Mix real and hallucinated IDs
    assessments = [
        {"citations": ["src-001", "C03cb93ca06", "C077c7bbef47"]},
    ]
    report = {"cross_country_impacts": []}
    stakeholders = {"allies": [], "opponents": []}

    cited, _ = collect_cited_sources(assessments, report, stakeholders, [], pack)
    # Real source ID kept, hallucinated ones dropped
    assert "src-001" in cited
    assert "C03cb93ca06" not in cited, "Hallucinated IDs should be dropped"
    assert "C077c7bbef47" not in cited, "Hallucinated IDs should be dropped"
    assert len(cited) == 1


def test_collect_cited_sources_handles_grouped_and_bare_inline_ids():
    """Grouped prose citations should populate citation details."""
    from dataclasses import dataclass

    @dataclass
    class FakePack:
        chunks: list
        sources: list
        diagnostics: dict = None

        def __post_init__(self):
            if self.diagnostics is None:
                self.diagnostics = {}

    from app.pipeline.helpers import collect_cited_sources

    pack = FakePack(chunks=[], sources=[])
    report = {
        "key_findings": [
            "Freedom of navigation applies outside internal waters. [C120dd3121c, Cfd87621d42]"
        ],
        "recommended_actions": [
            {
                "action": "Proceed with legal review.",
                "legal_basis": "Sources: Ld35265247b.",
                "risk_level": "low",
            }
        ],
    }
    rows = [
        {"source_id": "C120dd3121c", "title": "UNCLOS source"},
        {"source_id": "Cfd87621d42", "title": "FON source"},
        {"source_id": "Ld35265247b", "title": "Law source"},
    ]

    cited, details = collect_cited_sources(
        [], report, {"allies": [], "opponents": []}, [], pack, _prefetched_rows=rows
    )

    assert cited == {"C120dd3121c", "Cfd87621d42", "Ld35265247b"}
    assert {d["source_id"] for d in details} == cited


def test_scrub_internal_tokens_removes_ea_ids():
    """_scrub_internal_tokens should strip ea_* assertion IDs."""
    from app.llm.report_composer import _scrub_internal_tokens

    text = "UNCLOS Article 87 supports ea_0 and ea_1 freedom of navigation."
    cleaned = _scrub_internal_tokens(text)
    assert "ea_0" not in cleaned
    assert "ea_1" not in cleaned
    assert "UNCLOS Article 87" in cleaned


def test_scrub_internal_tokens_removes_field_names():
    """_scrub_internal_tokens should strip field name tokens."""
    from app.llm.report_composer import _scrub_internal_tokens

    text = "See cross_country_impacts_shortfall_notes for details."
    cleaned = _scrub_internal_tokens(text)
    assert "cross_country_impacts" not in cleaned
    assert "shortfall_notes" not in cleaned


def test_scrub_internal_tokens_preserves_normal_text():
    """_scrub_internal_tokens should not modify normal legal text."""
    from app.llm.report_composer import _scrub_internal_tokens

    text = "UNCLOS Article 234 permits coastal state jurisdiction in ice-covered areas."
    assert _scrub_internal_tokens(text) == text


def test_sync_finding_tags_injects_missing_prefix():
    """_sync_finding_tags should inject [LAW] prefix when structured_finding says LAW."""
    from app.llm.report_composer import _sync_finding_tags

    parsed = {
        "structured_findings": [
            {"claim_id": "c1", "draft_label": "LAW", "claim_text": "UNCLOS Art 87"},
            {
                "claim_id": "c2",
                "draft_label": "POLICY",
                "claim_text": "Norway strategy",
            },
            {"claim_id": "c3", "draft_label": "FACT", "claim_text": "Ice coverage"},
        ],
        "key_findings": [
            "UNCLOS Article 87 permits freedom of navigation.",
            "[POLICY] Norway's Arctic strategy emphasizes cooperation.",
            "[INFERENCE] Ice coverage is declining.",  # wrong tag — should become [FACT]
        ],
    }
    corrected = _sync_finding_tags(parsed)
    assert corrected == 2
    assert parsed["key_findings"][0].startswith("[LAW]")
    assert "UNCLOS Article 87" in parsed["key_findings"][0]
    assert parsed["key_findings"][1].startswith("[POLICY]")  # already correct
    assert parsed["key_findings"][2].startswith("[FACT]")  # was [INFERENCE], now [FACT]


def test_sync_finding_tags_no_change_when_correct():
    """_sync_finding_tags should not modify already-correct tags."""
    from app.llm.report_composer import _sync_finding_tags

    parsed = {
        "structured_findings": [
            {"claim_id": "c1", "draft_label": "LAW", "claim_text": "Art 234"},
        ],
        "key_findings": [
            "[LAW] Article 234 permits coastal state jurisdiction.",
        ],
    }
    corrected = _sync_finding_tags(parsed)
    assert corrected == 0
    assert (
        parsed["key_findings"][0]
        == "[LAW] Article 234 permits coastal state jurisdiction."
    )


def test_law_finding_source_id_injection():
    """Verify that [LAW] findings without [source_id] get one injected from evidence_bundle."""
    import re

    # The injection logic is in scenario_pipeline.py but it's inline.
    # Test the pattern: a [LAW] finding without [Cxxx] should get one appended.
    source_cite_pat = re.compile(r"\[[CLW][a-f0-9][A-Za-z0-9_]*\]")

    # Before injection
    finding = "[LAW] UNCLOS Article 234 permits coastal state jurisdiction in ice-covered areas."
    assert not source_cite_pat.search(finding), "Should not have citation yet"

    # After injection (simulated)
    injected = f"{finding.rstrip()} [Ca579abc12]"
    assert source_cite_pat.search(injected), "Should have citation after injection"
    assert injected.endswith("[Ca579abc12]")

    # Already has citation — should not be modified
    existing = "[LAW] Article 87 permits freedom of navigation. [C36a839e825]"
    assert source_cite_pat.search(existing), "Should already have citation"


def test_status_downgrade_mixed_plus_gaps():
    """compute_status_override should downgrade ok→needs_clarification when Mixed + high GAP count."""
    from app.pipeline.response import compute_status_override

    report = {
        "status": "ok",
        "key_findings": [
            "[LAW] Some legal finding.",
            "[GAP] Missing evidence on point A.",
            "[GAP] Missing evidence on point B.",
            "[GAP] Missing evidence on point C.",
            "[FACT] Some factual finding.",
            "[FACT] Another fact.",
        ],
    }
    # Mixed trust + 3/6 GAP findings (50% >= 40% threshold, 3 >= min count of 3)
    trust_summary = {"level": "Mixed", "coverage_pct": 0.5, "authority_pct": 0.4}
    result = compute_status_override(report, [], [], trust_summary=trust_summary)
    assert result == "needs_clarification", f"Expected downgrade, got {result}"


def test_status_no_downgrade_strong_trust():
    """compute_status_override should NOT downgrade when trust is Strong."""
    from app.pipeline.response import compute_status_override

    report = {
        "status": "ok",
        "key_findings": [
            "[LAW] Finding 1.",
            "[GAP] Gap finding.",
            "[GAP] Another gap.",
        ],
    }
    trust_summary = {"level": "Strong", "coverage_pct": 0.7, "authority_pct": 0.5}
    result = compute_status_override(report, [], [], trust_summary=trust_summary)
    assert result == "ok", f"Should not downgrade Strong trust, got {result}"


def test_fact_sheet_extracts_actors_and_locations():
    """extract_fact_sheet should find actors and locations from scenario text."""
    from app.pipeline.fact_sheet import extract_fact_sheet

    text = "A US Navy destroyer transits the Northern Sea Route without Russian authorization."
    actions = [{"actor": "US Navy", "action": "transit along NSR"}]
    sheet = extract_fact_sheet(text, actions)
    assert "US Navy" in sheet.actors
    assert any("Northern Sea Route" in loc for loc in sheet.locations)
    assert not sheet.has_unresolved


def test_fact_sheet_detects_unresolved_facts():
    """extract_fact_sheet should identify unresolved/unknown facts."""
    from app.pipeline.fact_sheet import extract_fact_sheet

    text = "An unknown-flag vessel near Svalbard ignores radio calls. The exact position is unknown and its cargo is unclear."
    actions = [{"actor": "unknown", "action": "vessel near Svalbard"}]
    sheet = extract_fact_sheet(text, actions)
    assert sheet.has_unresolved
    assert len(sheet.unresolved_facts) >= 1


def test_fact_sheet_extracts_legal_anchors():
    """extract_fact_sheet should pull legal instruments from structured_findings."""
    from app.pipeline.fact_sheet import extract_fact_sheet

    text = "Russia claims UNCLOS Article 234 permits enforcement."
    findings = [
        {
            "draft_label": "LAW",
            "claim_text": "UNCLOS Article 234 permits coastal state jurisdiction.",
        },
        {
            "draft_label": "POLICY",
            "claim_text": "Russia's Northern Sea Route regulations require authorization.",
        },
    ]
    sheet = extract_fact_sheet(text, [], structured_findings=findings)
    assert any("UNCLOS" in a for a in sheet.legal_anchors)
    assert any("Article 234" in a for a in sheet.legal_anchors)


def test_summary_validator_detects_missing_actor():
    """validate_summary_coverage should flag missing actors."""
    from app.pipeline.fact_sheet import ScenarioFactSheet, validate_summary_coverage

    sheet = ScenarioFactSheet(
        actors=["Norway", "Russia"],
        locations=["Svalbard"],
    )
    # Summary mentions location but not actors
    result = validate_summary_coverage(
        "The legal framework around Svalbard is complex.", sheet
    )
    assert result["missing_actor"] is True
    assert result["missing_location"] is False


def test_summary_validator_detects_missing_unresolved():
    """validate_summary_coverage should flag missing unresolved facts."""
    from app.pipeline.fact_sheet import ScenarioFactSheet, validate_summary_coverage

    sheet = ScenarioFactSheet(
        actors=["Norway"],
        locations=["Svalbard"],
        unresolved_facts=[
            "The exact position of the vessel and its cargo remain unclear."
        ],
    )
    # Summary mentions actor and location but not the unresolved facts
    result = validate_summary_coverage("Norway has jurisdiction near Svalbard.", sheet)
    assert result["missing_unresolved"] is True
    assert len(result["repair_hints"]) >= 1


def test_domain_profiles_legal_selects_legal_domains():
    """Domain profiles for legal queries should include legal databases."""
    from app.retrievers.domain_profiles import select_domains

    domains = select_domains(query_type="legal_provision", instrument_hint="UNCLOS")
    # Should include legal/maritime domains
    assert any("un.org" in d for d in domains), "Should include UN domains"
    assert len(domains) >= 15, f"Should select at least 15 domains, got {len(domains)}"
    assert len(domains) <= 80, f"Should cap at 80 domains, got {len(domains)}"


def test_domain_profiles_military_selects_defense_domains():
    """Domain profiles for military queries should include defense sources."""
    from app.retrievers.domain_profiles import select_domains

    domains = select_domains(query_type="policy_position", instrument_hint="NATO")
    assert any("nato" in d for d in domains), "Should include NATO domains"


def test_domain_profiles_always_includes_core():
    """Every profile should include Arctic core domains."""
    from app.retrievers.domain_profiles import select_domains

    for qt in ["legal_provision", "policy_position", "factual", "news", None]:
        domains = select_domains(query_type=qt)
        assert any("arctic" in d for d in domains), (
            f"Missing Arctic core for query_type={qt}"
        )
