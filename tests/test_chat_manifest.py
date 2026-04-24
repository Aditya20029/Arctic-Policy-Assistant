"""Phase 4 — ``/chat`` response now carries a ``run_manifest`` parallel
to the scenario pipeline's.

These are unit tests against ``build_chat_manifest`` so a regression
that reshapes the manifest gets caught before frontend breaks.
"""

from __future__ import annotations

from dataclasses import dataclass, field



@dataclass
class _S:
    source_id: str
    tier: str = "curated"


@dataclass
class _C:
    source_id: str
    chunk_id: str


@dataclass
class _Pack:
    sources: list
    chunks: list
    diagnostics: dict = field(default_factory=dict)


def _pack_with(curated: int, web: int, chunks: int = 3) -> _Pack:
    sources = [_S(f"C{i:010x}", "curated") for i in range(curated)] + [
        _S(f"W{i:010x}", "web") for i in range(web)
    ]
    return _Pack(sources=sources, chunks=[_C("X", "X") for _ in range(chunks)])


# ── Shape ────────────────────────────────────────────────────────────


def test_chat_manifest_core_fields_present(tmp_path):
    from app.pipeline.response import build_chat_manifest

    m = build_chat_manifest(
        _pack_with(curated=3, web=2, chunks=5),
        request_id="req-abc",
        git_sha="abcdef1",
        answer_model="gpt-5-mini",
        verify_model="gpt-5-nano",
        escalate_model="gpt-5.1-chat-latest",
        db_path=str(tmp_path / "none.db"),
        verify_ok=True,
        escalated=False,
        cost_summary={"total_cost_usd": 0.0012, "llm_calls": 3},
    )
    assert m["run_id"] == "req-abc"
    assert m["git_sha"] == "abcdef1"
    assert m["models"] == {
        "answer": "gpt-5-mini",
        "verify": "gpt-5-nano",
        "escalate": "gpt-5.1-chat-latest",
    }
    # Evidence split respects tier tag.
    assert m["evidence"]["curated_sources"] == 3
    assert m["evidence"]["web_sources"] == 2
    assert m["evidence"]["total_chunks"] == 5
    # Verifier state is recorded.
    assert m["verifier"]["ok"] is True
    assert m["verifier"]["escalated"] is False
    # Cost is a pass-through — not reinterpreted.
    assert m["cost"]["total_cost_usd"] == 0.0012


def test_chat_manifest_has_prompt_and_schema_versions(tmp_path):
    from app.pipeline.response import build_chat_manifest

    m = build_chat_manifest(
        _pack_with(1, 0),
        request_id="r",
        git_sha="",
        answer_model="",
        verify_model="",
        escalate_model=None,
        db_path=str(tmp_path / "none.db"),
        verify_ok=None,
        escalated=False,
    )
    # Prompt + schema version tags are the reproducibility anchors — a
    # missing key would make a regression un-diffable against a prior run.
    versions = m["versions"]
    assert "prompts" in versions and "schemas" in versions and "corpus" in versions
    # Prompts dict is populated (at least answer + verify hashes).
    assert isinstance(versions["prompts"], dict)
    assert "answer" in versions["prompts"]


def test_chat_manifest_verifier_escalation_shape(tmp_path):
    from app.pipeline.response import build_chat_manifest

    m = build_chat_manifest(
        _pack_with(1, 0),
        request_id="r",
        git_sha="",
        answer_model="",
        verify_model="",
        escalate_model="",
        db_path=str(tmp_path / "none.db"),
        verify_ok=False,
        escalated=True,
    )
    assert m["verifier"]["ok"] is False
    assert m["verifier"]["escalated"] is True


def test_chat_manifest_web_snapshots_summary_present(tmp_path):
    from app.pipeline.response import build_chat_manifest

    pack = _pack_with(1, 1)
    pack.diagnostics["web_snapshot_ids"] = ["snap1234567890ab"]
    m = build_chat_manifest(
        pack,
        request_id="r",
        git_sha="",
        answer_model="",
        verify_model="",
        escalate_model="",
        db_path=str(tmp_path / "none.db"),
        verify_ok=None,
        escalated=False,
    )
    assert "web_snapshots" in m
    # ids from pack.diagnostics flow through (DB read is empty in test).
    assert "snap1234567890ab" in m["web_snapshots"]["ids"]


def test_chat_manifest_handles_empty_pack(tmp_path):
    """An empty evidence pack shouldn't crash the manifest builder — an
    edge case that happens on ``status=insufficient_evidence`` responses."""
    from app.pipeline.response import build_chat_manifest

    pack = _Pack(sources=[], chunks=[])
    m = build_chat_manifest(
        pack,
        request_id="r",
        git_sha="",
        answer_model="",
        verify_model="",
        escalate_model="",
        db_path=str(tmp_path / "none.db"),
        verify_ok=None,
        escalated=False,
    )
    assert m["evidence"]["curated_sources"] == 0
    assert m["evidence"]["web_sources"] == 0
    assert m["evidence"]["total_chunks"] == 0


def test_chat_manifest_answer_parse_error_surfaces(tmp_path):
    """The Phase-1 ``_parse_error`` signal added in ``generate_answer``
    must be visible in the manifest so a regression can be filtered
    from normal insufficient-evidence cases."""
    from app.pipeline.response import build_chat_manifest

    m = build_chat_manifest(
        _pack_with(1, 0),
        request_id="r",
        git_sha="",
        answer_model="",
        verify_model="",
        escalate_model="",
        db_path=str(tmp_path / "none.db"),
        verify_ok=None,
        escalated=False,
        answer_parse_error=True,
    )
    assert m["answer_parse_error"] is True


# ── Wiring regression guard ──────────────────────────────────────────


def test_chat_endpoint_imports_build_chat_manifest():
    """If a refactor unbinds ``build_chat_manifest`` from ``main.py``,
    the chat response silently loses ``run_manifest``. Pin the import
    textually."""
    src = open("app/main.py", encoding="utf-8").read()
    assert "build_chat_manifest" in src
    assert 'chat_response["run_manifest"]' in src
