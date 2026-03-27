"""Validate eval golden data files are parseable and schema-compliant.

Runs in CI without API keys. Tests data integrity only — no LLM calls.
"""

import json
import pathlib

import pytest

# Use the canonical query type set from the retrieval module
from app.retrievers.query_pipeline import _VALID_QUERY_TYPES

EVAL_DIR = pathlib.Path(__file__).resolve().parent.parent / "eval"

# ── Schema definitions ──────────────────────────────────────────────────────
GOLDEN_QUERIES_REQUIRED = {"id", "query", "query_type"}
GOLDEN_LABELS_REQUIRED = {"query_id", "query", "query_type"}


# ── Helpers ─────────────────────────────────────────────────────────────────


def _load_jsonl(filename: str) -> list[dict]:
    """Load a JSONL file, failing clearly on parse errors or blank lines."""
    path = EVAL_DIR / filename
    entries = []
    for i, line in enumerate(path.read_text().strip().splitlines(), 1):
        stripped = line.strip()
        assert stripped, f"{filename} line {i}: unexpected blank line"
        try:
            entries.append(json.loads(stripped))
        except json.JSONDecodeError as e:
            pytest.fail(f"{filename} line {i}: invalid JSON — {e}")
    return entries


# ── golden_queries.jsonl ────────────────────────────────────────────────────


class TestGoldenQueries:
    """Validate eval/golden_queries.jsonl."""

    def test_file_exists(self):
        path = EVAL_DIR / "golden_queries.jsonl"
        assert path.exists(), f"Missing {path}"

    def test_parseable_and_nonempty(self):
        entries = _load_jsonl("golden_queries.jsonl")
        assert len(entries) >= 25, f"Expected >= 25 golden queries, got {len(entries)}"

    def test_required_fields(self):
        for i, entry in enumerate(_load_jsonl("golden_queries.jsonl"), 1):
            missing = GOLDEN_QUERIES_REQUIRED - set(entry.keys())
            assert not missing, (
                f"golden_queries.jsonl entry {i} (id={entry.get('id', '?')}): "
                f"missing required fields {missing}"
            )

    def test_valid_query_types(self):
        for i, entry in enumerate(_load_jsonl("golden_queries.jsonl"), 1):
            qt = entry.get("query_type")
            assert qt in _VALID_QUERY_TYPES, (
                f"golden_queries.jsonl entry {i} (id={entry.get('id', '?')}): "
                f"invalid query_type '{qt}', expected one of {_VALID_QUERY_TYPES}"
            )

    def test_query_not_trivially_short(self):
        for i, entry in enumerate(_load_jsonl("golden_queries.jsonl"), 1):
            assert len(entry.get("query", "")) >= 10, (
                f"golden_queries.jsonl entry {i} (id={entry.get('id', '?')}): "
                f"query too short ({len(entry.get('query', ''))} chars)"
            )

    def test_no_duplicate_ids(self):
        entries = _load_jsonl("golden_queries.jsonl")
        ids = [e["id"] for e in entries]
        dupes = [x for x in ids if ids.count(x) > 1]
        assert not dupes, f"golden_queries.jsonl has duplicate IDs: {set(dupes)}"


# ── golden_labels.jsonl ─────────────────────────────────────────────────────


class TestGoldenLabels:
    """Validate eval/golden_labels.jsonl."""

    def test_file_exists(self):
        path = EVAL_DIR / "golden_labels.jsonl"
        assert path.exists(), f"Missing {path}"

    def test_parseable_and_nonempty(self):
        entries = _load_jsonl("golden_labels.jsonl")
        assert len(entries) >= 25, f"Expected >= 25 golden labels, got {len(entries)}"

    def test_required_fields(self):
        for i, entry in enumerate(_load_jsonl("golden_labels.jsonl"), 1):
            missing = GOLDEN_LABELS_REQUIRED - set(entry.keys())
            assert not missing, (
                f"golden_labels.jsonl entry {i} (query_id={entry.get('query_id', '?')}): "
                f"missing required fields {missing}"
            )

    def test_valid_query_types(self):
        for i, entry in enumerate(_load_jsonl("golden_labels.jsonl"), 1):
            qt = entry.get("query_type")
            assert qt in _VALID_QUERY_TYPES, (
                f"golden_labels.jsonl entry {i} (query_id={entry.get('query_id', '?')}): "
                f"invalid query_type '{qt}', expected one of {_VALID_QUERY_TYPES}"
            )

    def test_no_duplicate_query_ids(self):
        entries = _load_jsonl("golden_labels.jsonl")
        ids = [e["query_id"] for e in entries]
        dupes = [x for x in ids if ids.count(x) > 1]
        assert not dupes, f"golden_labels.jsonl has duplicate query_ids: {set(dupes)}"


# ── Cross-file validation ──────────────────────────────────────────────────


class TestCrossFileConsistency:
    """Cross-reference golden_queries and golden_labels."""

    def test_every_query_has_label(self):
        """Every golden_queries entry should have a corresponding label."""
        queries = _load_jsonl("golden_queries.jsonl")
        labels = _load_jsonl("golden_labels.jsonl")
        query_ids = {e["id"] for e in queries}
        label_ids = {e["query_id"] for e in labels}
        missing = query_ids - label_ids
        assert not missing, f"Queries without labels: {missing}"

    def test_no_orphan_labels(self):
        """Every label should reference an existing query."""
        queries = _load_jsonl("golden_queries.jsonl")
        labels = _load_jsonl("golden_labels.jsonl")
        query_ids = {e["id"] for e in queries}
        label_ids = {e["query_id"] for e in labels}
        orphans = label_ids - query_ids
        assert not orphans, f"Labels without matching queries (orphans): {orphans}"

    def test_query_types_agree(self):
        """query_type must match between queries and labels for same ID."""
        queries = {
            e["id"]: e["query_type"] for e in _load_jsonl("golden_queries.jsonl")
        }
        labels = {
            e["query_id"]: e["query_type"] for e in _load_jsonl("golden_labels.jsonl")
        }
        mismatches = []
        for qid, qt in queries.items():
            if qid in labels and labels[qid] != qt:
                mismatches.append(
                    f"{qid}: queries says '{qt}', labels says '{labels[qid]}'"
                )
        assert not mismatches, f"query_type mismatches between files: {mismatches}"


# ── scenario_eval.jsonl ───────────────────────────────────────────────────


SCENARIO_REQUIRED = {"id", "scenario_text"}


class TestScenarioEval:
    """Validate eval/scenario_eval.jsonl."""

    def test_file_exists(self):
        assert (EVAL_DIR / "scenario_eval.jsonl").exists()

    def test_parseable_and_nonempty(self):
        entries = _load_jsonl("scenario_eval.jsonl")
        assert len(entries) >= 10, f"Expected >= 10 scenarios, got {len(entries)}"

    def test_required_fields(self):
        for i, entry in enumerate(_load_jsonl("scenario_eval.jsonl"), 1):
            missing = SCENARIO_REQUIRED - set(entry.keys())
            assert not missing, (
                f"scenario_eval.jsonl entry {i} (id={entry.get('id', '?')}): "
                f"missing required fields {missing}"
            )

    def test_no_duplicate_ids(self):
        entries = _load_jsonl("scenario_eval.jsonl")
        ids = [e["id"] for e in entries]
        dupes = [x for x in ids if ids.count(x) > 1]
        assert not dupes, f"scenario_eval.jsonl has duplicate IDs: {set(dupes)}"

    def test_scenario_text_not_trivially_short(self):
        for i, entry in enumerate(_load_jsonl("scenario_eval.jsonl"), 1):
            assert len(entry.get("scenario_text", "")) >= 30, (
                f"scenario_eval.jsonl entry {i} (id={entry.get('id', '?')}): "
                f"scenario_text too short"
            )


# ── chat_gold.jsonl ───────────────────────────────────────────────────────


CHAT_GOLD_REQUIRED = {"id", "query"}
LEGAL_BRIEF_REQUIRED = {
    "id",
    "bucket",
    "scenario_text",
    "allowed_statuses",
    "expected_countries",
    "expected_bluf_contains",
    "expected_summary_contains",
    "expected_authorities_contain",
    "expected_caveats_contain",
    "should_surface_uncertainty",
    "should_have_recommendations",
    "min_law_findings",
}
LEGAL_BRIEF_BUCKETS = {
    "passage_and_sovereignty",
    "resource_and_enforcement",
    "security_and_military",
    "environment_and_indigenous",
    "uncertainty_and_edge_cases",
}


class TestChatGold:
    """Validate eval/chat_gold.jsonl."""

    def test_file_exists(self):
        assert (EVAL_DIR / "chat_gold.jsonl").exists()

    def test_parseable_and_nonempty(self):
        entries = _load_jsonl("chat_gold.jsonl")
        assert len(entries) >= 15, (
            f"Expected >= 15 chat gold entries, got {len(entries)}"
        )

    def test_required_fields(self):
        for i, entry in enumerate(_load_jsonl("chat_gold.jsonl"), 1):
            missing = CHAT_GOLD_REQUIRED - set(entry.keys())
            assert not missing, (
                f"chat_gold.jsonl entry {i} (id={entry.get('id', '?')}): "
                f"missing required fields {missing}"
            )

    def test_no_duplicate_ids(self):
        entries = _load_jsonl("chat_gold.jsonl")
        ids = [e["id"] for e in entries]
        dupes = [x for x in ids if ids.count(x) > 1]
        assert not dupes, f"chat_gold.jsonl has duplicate IDs: {set(dupes)}"


# ── legal_brief_eval.jsonl ────────────────────────────────────────────────


class TestLegalBriefEval:
    """Validate eval/legal_brief_eval.jsonl."""

    def test_file_exists(self):
        assert (EVAL_DIR / "legal_brief_eval.jsonl").exists()

    def test_parseable_and_nonempty(self):
        entries = _load_jsonl("legal_brief_eval.jsonl")
        assert len(entries) >= 50, (
            f"Expected >= 50 legal brief eval entries, got {len(entries)}"
        )

    def test_required_fields(self):
        for i, entry in enumerate(_load_jsonl("legal_brief_eval.jsonl"), 1):
            missing = LEGAL_BRIEF_REQUIRED - set(entry.keys())
            assert not missing, (
                f"legal_brief_eval.jsonl entry {i} (id={entry.get('id', '?')}): "
                f"missing required fields {missing}"
            )

    def test_no_duplicate_ids(self):
        entries = _load_jsonl("legal_brief_eval.jsonl")
        ids = [e["id"] for e in entries]
        dupes = [x for x in ids if ids.count(x) > 1]
        assert not dupes, f"legal_brief_eval.jsonl has duplicate IDs: {set(dupes)}"

    def test_bucket_values(self):
        for i, entry in enumerate(_load_jsonl("legal_brief_eval.jsonl"), 1):
            bucket = entry.get("bucket")
            assert bucket in LEGAL_BRIEF_BUCKETS, (
                f"legal_brief_eval.jsonl entry {i} (id={entry.get('id', '?')}): "
                f"invalid bucket '{bucket}'"
            )

    def test_scenario_text_not_trivially_short(self):
        for i, entry in enumerate(_load_jsonl("legal_brief_eval.jsonl"), 1):
            assert len(entry.get("scenario_text", "")) >= 40, (
                f"legal_brief_eval.jsonl entry {i} (id={entry.get('id', '?')}): "
                "scenario_text too short"
            )

    def test_array_fields_are_lists(self):
        list_fields = [
            "allowed_statuses",
            "expected_countries",
            "expected_bluf_contains",
            "expected_summary_contains",
            "expected_authorities_contain",
            "expected_caveats_contain",
        ]
        for i, entry in enumerate(_load_jsonl("legal_brief_eval.jsonl"), 1):
            for field in list_fields:
                assert isinstance(entry.get(field), list), (
                    f"legal_brief_eval.jsonl entry {i} (id={entry.get('id', '?')}): "
                    f"{field} must be a list"
                )

    def test_boolean_fields_are_booleans(self):
        bool_fields = ["should_surface_uncertainty", "should_have_recommendations"]
        for i, entry in enumerate(_load_jsonl("legal_brief_eval.jsonl"), 1):
            for field in bool_fields:
                assert isinstance(entry.get(field), bool), (
                    f"legal_brief_eval.jsonl entry {i} (id={entry.get('id', '?')}): "
                    f"{field} must be a boolean"
                )

    def test_min_law_findings_is_nonnegative_int(self):
        for i, entry in enumerate(_load_jsonl("legal_brief_eval.jsonl"), 1):
            value = entry.get("min_law_findings")
            assert isinstance(value, int) and value >= 0, (
                f"legal_brief_eval.jsonl entry {i} (id={entry.get('id', '?')}): "
                f"min_law_findings must be a non-negative int, got {value!r}"
            )
