"""Tests for Tier 3 legal-brief semantic evaluation helpers."""

from __future__ import annotations

from scripts.legal_brief_semantic_eval import (
    LawSemanticEvaluator,
    build_law_claims,
    make_cache_key,
    resolve_claim_evidence,
)


def _make_response() -> dict:
    return {
        "key_findings": [
            "[LAW] UNCLOS Article 87 supports freedom of navigation. [Ca579abc12]",
            "[FACT] Russia announced restrictions.",
            "[LAW] Article 234 may justify non-discriminatory pollution controls. [C36a839e825] [W77ede94db0]",
        ],
        "evidence_sources": [
            {
                "source_id": "Ca579abc12",
                "title": "UNCLOS excerpt",
                "tier": "curated",
                "source_perspective": "official_primary",
                "url": "https://example.test/unclos",
            },
            {
                "source_id": "C36a839e825",
                "title": "Article 234 analysis",
                "tier": "curated",
                "source_perspective": "official_primary",
                "url": "https://example.test/art234",
            },
            {
                "source_id": "W77ede94db0",
                "title": "IMO note",
                "tier": "web",
                "source_perspective": "official_primary",
                "url": "https://example.test/imo",
            },
        ],
        "evidence_chunks": [
            {
                "source_id": "Ca579abc12",
                "text": "Article 87 recognizes freedom of navigation on the high seas.",
            },
            {
                "source_id": "C36a839e825",
                "text": "Article 234 permits coastal states to adopt pollution control laws in ice-covered areas.",
            },
            {
                "source_id": "W77ede94db0",
                "text": "The measure must be non-discriminatory and tied to pollution prevention.",
            },
        ],
    }


def test_build_law_claims_extracts_only_law_findings_and_citations():
    claims = build_law_claims(_make_response())
    assert len(claims) == 2
    assert claims[0]["claim_text"].startswith("UNCLOS Article 87")
    assert claims[0]["citations"] == ["Ca579abc12"]
    assert claims[1]["citations"] == ["C36a839e825", "W77ede94db0"]


def test_build_law_claims_accepts_l_prefixed_source_ids():
    response = _make_response()
    response["key_findings"] = [
        "[LAW] UN Charter self-defence applies only to armed attack. [L859cdeb1f7]"
    ]
    response["evidence_sources"] = [
        {
            "source_id": "L859cdeb1f7",
            "title": "UN Charter excerpt",
            "tier": "curated",
            "source_perspective": "official_primary",
            "url": "https://example.test/un-charter",
        }
    ]
    claims = build_law_claims(response)
    assert claims[0]["citations"] == ["L859cdeb1f7"]


def test_resolve_claim_evidence_uses_response_sources_and_chunks():
    claim = build_law_claims(_make_response())[1]
    resolved = resolve_claim_evidence(claim, _make_response())
    assert resolved["traceable"] is True
    assert len(resolved["evidence"]) == 2
    assert resolved["evidence"][0]["source_id"] == "C36a839e825"
    assert resolved["evidence"][0]["excerpts"]


def test_make_cache_key_changes_with_prompt_version():
    claim = build_law_claims(_make_response())[0]
    resolved = resolve_claim_evidence(claim, _make_response())
    key_v1 = make_cache_key(claim, resolved, model="gpt-5-nano", prompt_version="v1")
    key_v2 = make_cache_key(claim, resolved, model="gpt-5-nano", prompt_version="v2")
    assert key_v1 != key_v2


def test_law_semantic_evaluator_reuses_cache(tmp_path, monkeypatch):
    calls = {"n": 0}

    def _fake_verify(claim, resolved_evidence, *, model):
        calls["n"] += 1
        return {
            "support": "supports",
            "instrument_match": True,
            "authority_ok": True,
            "traceable": True,
            "reason": "Supported by cited evidence.",
        }

    monkeypatch.setattr(
        "scripts.legal_brief_semantic_eval.semantic_verify_claim",
        _fake_verify,
    )

    cache_path = tmp_path / "tier3_cache.json"
    evaluator = LawSemanticEvaluator(cache_path=cache_path, max_claims_total=10)
    first = evaluator.evaluate_response(_make_response())
    evaluator.flush()

    assert calls["n"] == 2
    assert first["summary"]["claims_checked"] == 2
    assert first["summary"]["advisory_pass"] is True

    evaluator2 = LawSemanticEvaluator(cache_path=cache_path, max_claims_total=10)
    second = evaluator2.evaluate_response(_make_response())
    evaluator2.flush()

    assert calls["n"] == 2
    assert second["summary"]["claims_cached"] == 2


def test_law_semantic_evaluator_marks_untraceable_claim_without_llm(
    tmp_path, monkeypatch
):
    calls = {"n": 0}

    def _fake_verify(claim, resolved_evidence, *, model):
        calls["n"] += 1
        return {
            "support": "supports",
            "instrument_match": True,
            "authority_ok": True,
            "traceable": True,
            "reason": "Should not be used.",
        }

    monkeypatch.setattr(
        "scripts.legal_brief_semantic_eval.semantic_verify_claim",
        _fake_verify,
    )
    response = _make_response()
    response["key_findings"] = [
        "[LAW] A legal claim with a missing citation. [Cmissing123]"
    ]

    evaluator = LawSemanticEvaluator(
        cache_path=tmp_path / "cache.json", max_claims_total=10
    )
    result = evaluator.evaluate_response(response)

    assert calls["n"] == 0
    claim = result["claims"][0]
    assert claim["support"] == "citation_mismatch"
    assert claim["traceable"] is False


def test_law_semantic_evaluator_treats_malformed_semantic_json_as_advisory_failure(
    tmp_path, monkeypatch
):
    def _fake_verify(claim, resolved_evidence, *, model):
        raise json.JSONDecodeError("bad json", '{"support":"supports"', 10)

    import json

    monkeypatch.setattr(
        "scripts.legal_brief_semantic_eval.semantic_verify_claim",
        _fake_verify,
    )

    evaluator = LawSemanticEvaluator(
        cache_path=tmp_path / "cache.json", max_claims_total=10
    )
    result = evaluator.evaluate_response(_make_response())

    assert result["summary"]["claims_checked"] == 2
    assert result["summary"]["advisory_pass"] is False
    assert result["summary"]["not_supported_count"] == 2
