"""
Smoke tests for the Arctic Policy Engine.
Validates core modules import correctly and basic logic works.
"""
import os
import sys
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Only test with asyncio backend (trio not installed)
pytestmark_anyio = pytest.mark.anyio


def test_config_loads():
    """Config module loads without crashing."""
    from app.config import CURATED_DB_PATH, ANSWER_MODEL
    assert CURATED_DB_PATH
    assert ANSWER_MODEL


def test_evidence_dataclasses():
    """Evidence pack dataclasses are constructible."""
    from app.evidence import EvidencePack, Source, Chunk, merge_packs
    s = Source(source_id="C123", title="Test", canonical_url="http://test.com", tier="curated")
    c = Chunk(source_id="C123", chunk_id="C123:C1", text="Test text", location={"type": "html"})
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
        {"verdict": "CONFLICT", "confidence": 0.8, "objective_text": "sovereignty claim",
         "reasoning": "violates territorial waters", "evidence_quote": ""},
        {"verdict": "SATISFIED", "confidence": 0.9, "objective_text": "maritime security",
         "reasoning": "advances naval presence", "evidence_quote": ""},
    ]
    risk = compute_risk(assessments, [], scenario_text="military exercise in Arctic")
    assert risk.overall in (RiskLevel.LOW, RiskLevel.MEDIUM, RiskLevel.HIGH, RiskLevel.CRITICAL)
    assert 0.0 <= risk.overall_score <= 1.0
    assert len(risk.dimensions) == 8


def test_conflict_detection():
    """Conflict detection finds direct opposition."""
    from app.analysis.conflict_detection import detect_cross_country_conflicts
    assessments = [
        {"country": "US", "verdict": "SATISFIED", "objective_text": "freedom of navigation", "citations": ["C1"]},
        {"country": "Russia", "verdict": "CONFLICT", "objective_text": "territorial sovereignty", "citations": ["C2"]},
    ]
    conflicts = detect_cross_country_conflicts(assessments)
    assert len(conflicts) >= 1
    assert conflicts[0].tension_type == "direct_opposition"


def test_fts_sanitize():
    """FTS query sanitization works."""
    from app.retrievers.curated_sqlite import _sanitize_fts_query
    q = _sanitize_fts_query("What is the US Arctic policy on FONOP?")
    assert "OR" in q
    assert "the" not in q.lower().split(" OR ")


def test_query_expansion():
    """Thesaurus expansion adds synonyms."""
    from app.retrievers.curated_sqlite import _expand_query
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
    from app.config import normalize_country, VALID_COUNTRIES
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
    for c in ("US", "Russia", "Norway", "Denmark", "Sweden", "Finland", "Iceland", "Canada", "China"):
        assert c in VALID_COUNTRIES


# ═══════════════════════════════════════════════════════════════════════
#  NEW: Config feature flags tests
# ═══════════════════════════════════════════════════════════════════════

def test_config_feature_flags():
    """Feature flags load with correct defaults."""
    from app.config import RERANK_ENABLED, EVAL_BATCH_SIZE, LOG_LEVEL, MIN_CONFIDENCE
    assert isinstance(RERANK_ENABLED, bool)
    assert isinstance(EVAL_BATCH_SIZE, int) and EVAL_BATCH_SIZE > 0
    assert LOG_LEVEL in ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")
    assert 0.0 <= MIN_CONFIDENCE <= 1.0


def test_config_retrieval_tuning():
    """Retrieval tuning constants load correctly."""
    from app.config import CURATED_MAX_CHUNKS, SCENARIO_MAX_CHUNKS, MAX_OBJ_PER_COUNTRY, MAX_WEB_QUERIES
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
    from app.llm.client import llm_call_with_retry

    call_count = 0

    async def failing_call():
        nonlocal call_count
        call_count += 1
        raise ValueError("Bad input")

    async def run():
        nonlocal call_count
        with pytest.raises(ValueError, match="Bad input"):
            await llm_call_with_retry(failing_call, max_retries=2)
        assert call_count == 1  # Should NOT retry on ValueError

    asyncio.run(run())


def test_llm_retry_retryable():
    """llm_call_with_retry retries on retryable errors then succeeds."""
    import asyncio
    from app.llm.client import llm_call_with_retry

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
        result = await llm_call_with_retry(flaky_call, max_retries=3, base_delay=0.01)
        assert result == "success"

    asyncio.run(run())
    assert call_count == 3


# ═══════════════════════════════════════════════════════════════════════
#  NEW: Evidence pack merge deduplication test
# ═══════════════════════════════════════════════════════════════════════

def test_merge_packs_deduplicates():
    """merge_packs deduplicates chunks with the same chunk_id."""
    from app.evidence import EvidencePack, Source, Chunk, merge_packs
    s = Source(source_id="C1", title="Test", canonical_url="http://test.com", tier="curated")
    c1 = Chunk(source_id="C1", chunk_id="C1:C0", text="Chunk A", location={})
    c2 = Chunk(source_id="C1", chunk_id="C1:C0", text="Chunk A", location={})  # Duplicate
    c3 = Chunk(source_id="C1", chunk_id="C1:C1", text="Chunk B", location={})

    pack1 = EvidencePack(sources=[s], chunks=[c1, c3], diagnostics={})
    pack2 = EvidencePack(sources=[s], chunks=[c2], diagnostics={})
    merged = merge_packs(pack1, pack2)
    chunk_ids = [c.chunk_id for c in merged.chunks]
    assert len(chunk_ids) == len(set(chunk_ids)), "Merged pack should not have duplicate chunk_ids"


def test_merge_packs_deduplicates_sources_by_id():
    """merge_packs deduplicates sources by source_id (not just URL)."""
    from app.evidence import EvidencePack, Source, Chunk, merge_packs
    s1 = Source(source_id="C1", title="Source A", canonical_url="http://a.com", tier="curated")
    s2 = Source(source_id="C1", title="Source A duplicate", canonical_url="http://a2.com", tier="web")
    s3 = Source(source_id="C2", title="Source B", canonical_url="http://b.com", tier="curated")

    pack1 = EvidencePack(sources=[s1], chunks=[], diagnostics={})
    pack2 = EvidencePack(sources=[s2, s3], chunks=[], diagnostics={})
    merged = merge_packs(pack1, pack2)
    source_ids = [s.source_id for s in merged.sources]
    assert len(source_ids) == len(set(source_ids)), "Merged pack should not have duplicate source_ids"
    assert "C1" in source_ids
    assert "C2" in source_ids


def test_expand_query_deterministic():
    """_expand_query produces the same output across multiple calls (no set randomness)."""
    from app.retrievers.curated_sqlite import _expand_query
    results = set()
    for _ in range(10):
        results.add(_expand_query("US FONOP in the NSR"))
    assert len(results) == 1, f"_expand_query is non-deterministic: got {len(results)} distinct results"


def test_composer_reasoning_effort_config():
    """COMPOSER_REASONING_EFFORT exists as a separate config from ANSWER_REASONING_EFFORT."""
    from app.config import ANSWER_REASONING_EFFORT, COMPOSER_REASONING_EFFORT
    assert ANSWER_REASONING_EFFORT == "medium"
    assert COMPOSER_REASONING_EFFORT == "medium"
    # Both exist as separate configs so they can be tuned independently
    assert isinstance(COMPOSER_REASONING_EFFORT, str)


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
    resp = MockResp([
        MockReasoningItem(["The user asks about Arctic policy.", "I need to check evidence."]),
        MockTextItem(),
        MockReasoningItem(["Final verification step."]),
    ])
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
    result = build_search_query("Russia deploys icebreakers", [
        {"action": "deploy naval forces"},
        {"action": "restrict passage"},
        {"action": "claim sovereignty"},
        {"action": "ignored fourth action"},
    ])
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
    from app.retrievers.curated_sqlite import _apply_country_filter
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
    """Pass 2 keeps all chunks but penalises non-country ones."""
    from app.retrievers.curated_sqlite import _apply_country_filter
    merged = {
        "c1": {"source_id": "S1", "hybrid_score": 0.9},
        "c2": {"source_id": "S2", "hybrid_score": 0.8},
    }
    country_ids = {"S1"}
    result, label = _apply_country_filter(merged, country_ids, pass1_min_k=5, fallback_penalty=0.20)
    assert label == "pass2"
    assert len(result) == 2
    assert result["c1"]["hybrid_score"] == pytest.approx(0.9)
    assert result["c2"]["hybrid_score"] == pytest.approx(0.6)  # 0.8 - 0.20


def test_apply_country_filter_penalty_floor():
    """Pass 2 penalty never drops score below 0.0."""
    from app.retrievers.curated_sqlite import _apply_country_filter
    merged = {"c1": {"source_id": "S1", "hybrid_score": 0.1}}
    result, label = _apply_country_filter(merged, {"OTHER"}, pass1_min_k=5, fallback_penalty=0.20)
    assert result["c1"]["hybrid_score"] == pytest.approx(0.0)


def test_apply_country_filter_empty_ids():
    """Empty country_source_ids returns merged unchanged as no_filter."""
    from app.retrievers.curated_sqlite import _apply_country_filter
    merged = {"c1": {"source_id": "S1", "hybrid_score": 0.9}}
    result, label = _apply_country_filter(merged, set())
    assert label == "no_filter"
    assert result is merged


def test_apply_country_filter_does_not_mutate_original():
    """Pass 2 should not mutate the original merged entries."""
    from app.retrievers.curated_sqlite import _apply_country_filter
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
    assert not _JURISDICTION_HOOKS.search("The weather is cold today in the Arctic region")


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
    assert _detect_source_country(
        "https://unknown-cdn.example.com/doc.pdf",
        title="DOD Arctic Strategy 2024"
    ) == "US"
    assert _detect_source_country(
        "https://cdn.example.com/report.pdf",
        title="Norwegian Ministry of Foreign Affairs Report"
    ) == "Norway"


def test_detect_source_country_title_fallback_local():
    """Title fallback applies to file:// and local paths."""
    from scripts.ingest_curated import _detect_source_country
    assert _detect_source_country(
        "file:///data/docx/Coast_Guard_Arctic_Report.pdf",
        title="USCG Arctic Operations Report"
    ) == "US"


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
    result = build_fts_text("Article 5", "Treaty > Article 5", "States shall notify within 48 hours.")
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
            openai_key="sk-fake", scenario_summary="test", country="US",
            evidence_chunks=chunks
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
            openai_key="sk-fake", scenario_summary="test", country="Norway",
            evidence_chunks=chunks
        )
        return result

    # With a fake key the LLM call fails and returns original chunks unchanged
    result = asyncio.run(run())
    assert len(result) == 8


def test_evidence_summarizer_summary_chunk_has_section_path():
    """The synthetic summary chunk carries section_path and heading fields."""
    from app.llm.evidence_summarizer import summarize_evidence_for_country
    import json, asyncio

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
        chunks = [{"source_id": f"C{i}", "text": f"policy text {i} " * 20} for i in range(10)]

        async def run():
            return await summarize_evidence_for_country(
                openai_key="sk-fake", scenario_summary="FONOP", country="US",
                evidence_chunks=chunks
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
    from app.retrievers.objective_web_search import _OBJECTIVE_STOP_WORDS, _find_under_evidenced_objectives

    stop_words = {"shall", "under", "their", "which", "should"}
    assert stop_words.issubset(_OBJECTIVE_STOP_WORDS), \
        f"Expected stop words not found in _OBJECTIVE_STOP_WORDS"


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
        LANGFUSE_SECRET_KEY, LANGFUSE_PUBLIC_KEY,
        LANGFUSE_BASE_URL, LANGFUSE_ENABLED,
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
