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
