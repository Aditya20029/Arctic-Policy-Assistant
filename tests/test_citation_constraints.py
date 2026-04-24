"""Tests for citation validators and enum-constrained schemas."""

from app.evidence import EvidencePack, Source
from app.guardrails.validators import find_phantom_citations
from app.llm.client import looks_like_schema_rejection
from app.llm.openai_answer import (
    _ANSWER_SCHEMA_BASE,
    _CITATION_ENUM_CAP,
    _build_answer_schema,
)
from app.llm.report_composer import REPORT_SCHEMA, RENDER_SCHEMA, _with_citation_enum


class _FakeAPIError(Exception):
    """Stand-in for openai.BadRequestError — carries status_code like the real one."""

    def __init__(self, msg: str, status_code: int = 400):
        super().__init__(msg)
        self.status_code = status_code


def _pack(source_ids: list[str]) -> EvidencePack:
    sources = [
        Source(source_id=sid, title=f"Title {sid}", canonical_url="", tier="curated")
        for sid in source_ids
    ]
    return EvidencePack(sources=sources, chunks=[], diagnostics={})


# ── find_phantom_citations ────────────────────────────────────────────


def test_phantom_validator_matches_real_ids_and_ignores_english():
    pack = _pack(["C002db96efd", "L4c9b88936e4"])
    report = {
        "bluf": "Russia asserts jurisdiction (C002db96efd).",
        "key_findings": [
            "[LAW] CLCS recommendation refers to Continental shelf (C002db96efd).",
            "[GAP] Watch for policy shifts.",  # no IDs, should not trip
        ],
        "executive_summary": "Analysis based on L4c9b88936e4 and Cdeadbeef123.",
    }
    # Only Cdeadbeef123 should show up — CLCS, Continental, Watch are English
    # words the old ``[CW][A-Za-z0-9_]+`` regex would have false-flagged.
    assert find_phantom_citations(report, pack) == ["Cdeadbeef123"]


def test_phantom_validator_returns_empty_when_all_cited_ids_valid():
    pack = _pack(["C002db96efd", "W1a2b3c4d5e"])
    report = {
        "bluf": "See C002db96efd and W1a2b3c4d5e for context.",
        "key_findings": [],
    }
    assert find_phantom_citations(report, pack) == []


def test_phantom_validator_handles_empty_pack_and_report():
    assert find_phantom_citations({}, _pack([])) == []
    assert find_phantom_citations({"bluf": ""}, _pack(["C002db96efd"])) == []


# ── _build_answer_schema ──────────────────────────────────────────────


def test_answer_schema_injects_enum_for_small_pack():
    ids = ["C002db96efd", "L4c9b88936e4"]
    schema = _build_answer_schema(_pack(ids))
    citations_items = schema["properties"]["citations"]["items"]
    assert citations_items.get("enum") == ids
    # Base schema must not be mutated as a side-effect.
    assert "enum" not in _ANSWER_SCHEMA_BASE["properties"]["citations"]["items"]


def test_answer_schema_falls_back_for_oversized_pack():
    ids = [f"C{i:010x}" for i in range(_CITATION_ENUM_CAP + 1)]
    schema = _build_answer_schema(_pack(ids))
    assert schema is _ANSWER_SCHEMA_BASE


def test_answer_schema_falls_back_for_empty_pack():
    assert _build_answer_schema(_pack([])) is _ANSWER_SCHEMA_BASE


# ── _with_citation_enum (composer) ────────────────────────────────────


def test_composer_schema_injects_enum_into_cross_country_impacts():
    ids = ["C002db96efd", "W1a2b3c4d5e"]
    tightened = _with_citation_enum(REPORT_SCHEMA, ids)
    citations_items = (
        tightened["properties"]["cross_country_impacts"]["items"]["properties"][
            "citations"
        ]["items"]
    )
    assert citations_items.get("enum") == ids
    # Base schema untouched.
    base_items = (
        REPORT_SCHEMA["properties"]["cross_country_impacts"]["items"]["properties"][
            "citations"
        ]["items"]
    )
    assert "enum" not in base_items


def test_composer_schema_noop_for_empty_ids():
    assert _with_citation_enum(REPORT_SCHEMA, []) is REPORT_SCHEMA


def test_composer_schema_applies_to_render_schema():
    ids = ["C002db96efd"]
    tightened = _with_citation_enum(RENDER_SCHEMA, ids)
    items = tightened["properties"]["cross_country_impacts"]["items"]["properties"][
        "citations"
    ]["items"]
    assert items.get("enum") == ids


# ── looks_like_schema_rejection ───────────────────────────────────────


def test_schema_rejection_detected_for_schema_400():
    assert looks_like_schema_rejection(
        _FakeAPIError("Invalid schema: enum has too many values", 400)
    )
    assert looks_like_schema_rejection(_FakeAPIError("response_format invalid", 400))


def test_schema_rejection_ignores_non_400_and_unrelated_400s():
    # 401 auth, 429 rate limit, 500 server error — none are schema issues.
    assert not looks_like_schema_rejection(_FakeAPIError("Invalid API key", 401))
    assert not looks_like_schema_rejection(_FakeAPIError("Rate limit", 429))
    # 400 that's about something else (e.g. missing required field).
    assert not looks_like_schema_rejection(
        _FakeAPIError("missing required parameter: input", 400)
    )


# ── Stage 2: structured citation_map preference ───────────────────────


def test_phantom_validator_prefers_citation_map_over_prose():
    """When citation_map is present, prose regex must NOT be used — even if
    prose contains IDs that would otherwise be flagged as phantoms."""
    pack = _pack(["C002db96efd"])
    report = {
        # Prose contains an ID outside the pack — but citation_map is truth.
        "bluf": "Analysis ties back to Cdeadbeef123.",
        "key_findings": ["Finding cites Cdeadbeef123."],
        "citation_map": {
            "findings": [{"claim_id": "cf_0", "source_ids": ["C002db96efd"]}],
            "bluf_sentences": [],
            "all_cited_source_ids": ["C002db96efd"],
        },
    }
    # Regex would have found Cdeadbeef123 and flagged it. Structured map says
    # the only real citation is C002db96efd, which is valid → no phantoms.
    assert find_phantom_citations(report, pack) == []


def test_phantom_validator_uses_map_to_catch_real_phantoms():
    """Structured map with an out-of-pack ID is still caught."""
    pack = _pack(["C002db96efd"])
    report = {
        "citation_map": {
            "findings": [],
            "bluf_sentences": [],
            "all_cited_source_ids": ["C002db96efd", "Cdeadbeef123"],
        },
    }
    assert find_phantom_citations(report, pack) == ["Cdeadbeef123"]


def test_phantom_validator_falls_back_to_regex_without_map():
    """When citation_map is absent (V1 classic path), regex scan still runs."""
    pack = _pack(["C002db96efd"])
    report = {"bluf": "References Cdeadbeef123 in the analysis."}
    assert find_phantom_citations(report, pack) == ["Cdeadbeef123"]


def test_claim_audit_extractor_prefers_citation_map():
    from app.llm.claim_audit import _extract_cited_source_ids

    # Prose has a phantom; map has the real set. Extractor must trust the map.
    report = {
        "bluf": "Cdeadbeef123 supports this.",
        "key_findings": ["Finding [Cdeadbeef123]."],
        "citation_map": {
            "all_cited_source_ids": ["C002db96efd", "L4c9b88936e4"],
        },
    }
    assert _extract_cited_source_ids(report) == {"C002db96efd", "L4c9b88936e4"}


def test_claim_audit_extractor_falls_back_to_regex_without_map():
    from app.llm.claim_audit import _extract_cited_source_ids

    report = {
        "bluf": "See C002db96efd for details.",
        "key_findings": [],
    }
    assert "C002db96efd" in _extract_cited_source_ids(report)


# ── derive_citation_map ───────────────────────────────────────────────


class _FakeAssertion:
    def __init__(self, assertion_id: str, source_ids: list[str]):
        self.assertion_id = assertion_id
        self.source_ids = source_ids
        self.evidence_spans = []


class _FakeBundle:
    def __init__(self, assertions):
        self.assertions = assertions


def test_derive_citation_map_from_plan():
    from app.scenario_pipeline import derive_citation_map

    bundle = _FakeBundle(
        [
            _FakeAssertion("ea_0", ["C002db96efd"]),
            _FakeAssertion("ea_1", ["L4c9b88936e4"]),
            _FakeAssertion("ea_2", ["C002db96efd", "W1a2b3c4d5e"]),
        ]
    )
    report = {
        "structured_findings": [
            {"claim_id": "cf_0", "evidence_ids": ["ea_0", "ea_1"]},
            {"claim_id": "cf_1", "evidence_ids": ["ea_2"]},
        ],
        "support_map": {
            "finding_supports": [
                {"claim_id": "cf_0", "assertion_ids": ["ea_0"]},
            ],
            "bluf_supports": [
                {"sentence_index": 0, "assertion_ids": ["ea_0", "ea_2"]},
            ],
        },
    }

    cmap = derive_citation_map(report, bundle)
    assert cmap is not None
    assert cmap["findings"] == [
        {"claim_id": "cf_0", "source_ids": ["C002db96efd", "L4c9b88936e4"]},
        {"claim_id": "cf_1", "source_ids": ["C002db96efd", "W1a2b3c4d5e"]},
    ]
    assert cmap["bluf_sentences"] == [
        {"sentence_index": 0, "source_ids": ["C002db96efd", "W1a2b3c4d5e"]},
    ]
    assert cmap["all_cited_source_ids"] == [
        "C002db96efd",
        "L4c9b88936e4",
        "W1a2b3c4d5e",
    ]


def test_derive_citation_map_returns_none_for_v1_classic():
    """No structured_findings / no bundle → None so callers use regex."""
    from app.scenario_pipeline import derive_citation_map

    assert derive_citation_map({}, None) is None
    assert derive_citation_map({"key_findings": ["[LAW] ..."]}, None) is None
    assert (
        derive_citation_map({"structured_findings": []}, _FakeBundle([])) is None
    )


def test_derive_citation_map_skips_unknown_assertion_ids():
    """Hallucinated assertion_ids (not in bundle) should not produce phantom
    source_ids — they just contribute nothing."""
    from app.scenario_pipeline import derive_citation_map

    bundle = _FakeBundle([_FakeAssertion("ea_0", ["C002db96efd"])])
    report = {
        "structured_findings": [
            {"claim_id": "cf_0", "evidence_ids": ["ea_0", "ea_HALLUCINATED"]},
        ],
        "support_map": {},
    }

    cmap = derive_citation_map(report, bundle)
    assert cmap["findings"][0]["source_ids"] == ["C002db96efd"]
    assert cmap["all_cited_source_ids"] == ["C002db96efd"]
