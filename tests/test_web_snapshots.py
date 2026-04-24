"""Phase 5 — web snapshots + run manifest.

Focused unit tests for:
  1. ``content_hash`` stability across whitespace/case differences.
  2. ``snapshot_id`` determinism for the same (query, url, hash).
  3. Snapshot persistence writes the expected columns and is idempotent
     under INSERT OR REPLACE.
  4. ``build_run_manifest`` carries prompt/schema/corpus versions, the
     retrieval plan summary, web snapshots, and enforcement results.

No real OpenAI/Exa calls. SQLite lives in a tempdir.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from typing import Any

import pytest

from app.pipeline.web_snapshots import (
    WebSnapshot,
    _domain_of,
    _normalize_text,
    content_hash,
    fetch_snapshot_ids_for_run,
    persist_snapshots,
    persist_snapshots_from_pack,
    snapshot_id,
)


# ── content_hash stability ─────────────────────────────────────────────


def test_content_hash_stable_under_whitespace_and_case():
    h1 = content_hash("UNCLOS Article 76 defines the continental shelf.")
    h2 = content_hash("unclos article 76 defines the continental shelf.")
    h3 = content_hash("  UNCLOS   Article 76  defines the continental shelf.  ")
    h4 = content_hash("UNCLOS\tArticle 76\ndefines the continental shelf.")
    assert h1 == h2 == h3 == h4
    # And a different payload hashes differently.
    assert content_hash("A totally different sentence.") != h1


def test_content_hash_empty_and_none():
    assert content_hash(None) == content_hash("")
    # Non-empty hash, but identical for both inputs.
    assert len(content_hash("")) == 64


def test_normalize_text_collapses_internal_whitespace():
    assert _normalize_text("  a    b \t c \n") == "a b c"


def test_domain_of_extracts_host_only():
    assert _domain_of("https://www.example.com/path/to/page?x=1") == "www.example.com"
    assert _domain_of("http://example.com:8080/") == "example.com"
    assert _domain_of("not a url") == ""


# ── snapshot_id determinism ────────────────────────────────────────────


def test_snapshot_id_is_deterministic():
    q = "What does UNCLOS Art. 76 say?"
    u = "https://example.com/treaty/unclos-76"
    h = content_hash("Some body text")
    sid_a = snapshot_id(q, u, h)
    sid_b = snapshot_id(q, u, h)
    assert sid_a == sid_b
    assert len(sid_a) == 16


def test_snapshot_id_changes_when_any_component_changes():
    q = "q"
    u = "https://a"
    h = content_hash("t")
    base = snapshot_id(q, u, h)
    assert snapshot_id("q2", u, h) != base
    assert snapshot_id(q, "https://b", h) != base
    assert snapshot_id(q, u, content_hash("t2")) != base


# ── Persistence + read-back ────────────────────────────────────────────


@dataclass
class _FakeSource:
    source_id: str
    title: str
    canonical_url: str


@dataclass
class _FakeChunk:
    source_id: str
    chunk_id: str
    text: str
    score: float | None = None


@dataclass
class _FakePack:
    sources: list[_FakeSource]
    chunks: list[_FakeChunk]
    diagnostics: dict[str, Any] = field(default_factory=dict)


@pytest.mark.asyncio
async def test_persist_snapshots_writes_expected_columns(tmp_path):
    db = tmp_path / "ops.db"

    snap = WebSnapshot.from_chunk(
        query="q",
        provider="exa",
        url="https://example.com/a",
        title="T",
        content_text="some body",
        score=0.42,
        rank=1,
        run_id="run-abc",
    )
    ids = await persist_snapshots(str(db), [snap])
    assert ids == [snap.id]

    # Confirm row shape.
    con = sqlite3.connect(db)
    try:
        row = con.execute(
            "SELECT id, run_id, query, provider, url, title, domain, "
            "content_hash, score, rank FROM web_snapshots WHERE id = ?",
            (snap.id,),
        ).fetchone()
    finally:
        con.close()
    assert row is not None
    (
        sid,
        run_id,
        q,
        provider,
        url,
        title,
        domain,
        chash,
        score,
        rank,
    ) = row
    assert sid == snap.id
    assert run_id == "run-abc"
    assert q == "q"
    assert provider == "exa"
    assert url == "https://example.com/a"
    assert title == "T"
    assert domain == "example.com"
    assert chash == content_hash("some body")
    assert score == 0.42
    assert rank == 1


@pytest.mark.asyncio
async def test_persist_snapshots_is_idempotent(tmp_path):
    """Re-persisting the same logical snapshot must not duplicate rows."""
    db = tmp_path / "ops.db"
    snap = WebSnapshot.from_chunk(
        query="q",
        provider="exa",
        url="https://example.com/a",
        title="T",
        content_text="body",
        score=None,
        rank=1,
        run_id="run-1",
    )
    await persist_snapshots(str(db), [snap])
    await persist_snapshots(str(db), [snap])
    con = sqlite3.connect(db)
    try:
        n = con.execute(
            "SELECT COUNT(*) FROM web_snapshots WHERE id = ? AND run_id = ?",
            (snap.id, "run-1"),
        ).fetchone()[0]
    finally:
        con.close()
    assert n == 1


@pytest.mark.asyncio
async def test_persist_snapshots_never_raises_on_bad_db(tmp_path):
    """A broken/unreachable ops DB must degrade silently — retrieval is
    the hot path, snapshots are observability."""
    # A directory is not a valid sqlite file; the writer must swallow.
    bad = tmp_path  # existing directory
    snap = WebSnapshot.from_chunk(
        query="q",
        provider="exa",
        url="https://example.com",
        title="",
        content_text="x",
        score=None,
        rank=None,
        run_id=None,
    )
    ids = await persist_snapshots(str(bad), [snap])
    assert ids == []


@pytest.mark.asyncio
async def test_persist_from_pack_skips_non_web_sources(tmp_path):
    db = tmp_path / "ops.db"
    pack = _FakePack(
        sources=[
            _FakeSource("C002db96efd", "Curated", ""),
            _FakeSource("Wabcdef01234", "Web One", "https://one.example/"),
        ],
        chunks=[
            _FakeChunk("C002db96efd", "c1", "curated text body", score=0.9),
            _FakeChunk("Wabcdef01234", "w1", "web text body", score=0.7),
        ],
    )
    ids = await persist_snapshots_from_pack(
        str(db), pack, query="q", provider="exa", run_id="r1"
    )
    assert len(ids) == 1
    con = sqlite3.connect(db)
    try:
        rows = con.execute(
            "SELECT url FROM web_snapshots WHERE run_id = ?", ("r1",)
        ).fetchall()
    finally:
        con.close()
    assert len(rows) == 1
    assert rows[0][0] == "https://one.example/"


@pytest.mark.asyncio
async def test_fetch_snapshot_ids_for_run(tmp_path):
    db = tmp_path / "ops.db"
    snaps = [
        WebSnapshot.from_chunk(
            query="q",
            provider="exa",
            url=f"https://example.com/{i}",
            title=f"T{i}",
            content_text=f"body {i}",
            score=None,
            rank=i,
            run_id="r1",
        )
        for i in range(3)
    ]
    await persist_snapshots(str(db), snaps)
    rows = fetch_snapshot_ids_for_run(str(db), "r1")
    assert len(rows) == 3
    for row in rows:
        assert "id" in row and "content_hash" in row and "url" in row


def test_fetch_snapshot_ids_tolerates_missing_db():
    # Non-existent DB path — reader must return [] without raising.
    assert fetch_snapshot_ids_for_run("/tmp/definitely-not-a-real-db.db", "r1") == []


# ── build_run_manifest shape ──────────────────────────────────────────


@dataclass
class _TrivialPack:
    sources: list
    chunks: list
    diagnostics: dict[str, Any] = field(default_factory=dict)


def _make_pack_with_diagnostics() -> _TrivialPack:
    class _S:
        def __init__(self, sid):
            self.source_id = sid

    class _C:
        def __init__(self, cid, sid):
            self.chunk_id = cid
            self.source_id = sid

    return _TrivialPack(
        sources=[_S("C001"), _S("W002")],
        chunks=[_C("C001:0", "C001"), _C("W002:0", "W002")],
        diagnostics={
            "query_type": "legal_provision",
            "instrument_detected": "UNCLOS",
            "retrieval_mode": "hybrid",
            "query_understanding": "llm",
            "web_snapshot_ids": ["abc123def4567890"],
        },
    )


def test_run_manifest_includes_phase5_sections(tmp_path):
    from app.pipeline.response import build_run_manifest

    pack = _make_pack_with_diagnostics()
    manifest = build_run_manifest(
        run_id="run-xyz",
        pack=pack,
        git_sha="abcdef1",
        evaluator_model="gpt-5-nano",
        composer_model="gpt-5-mini",
        trust_summary={"level": "high"},
        scenario_timeout_s=300.0,
        max_chunks=40,
        max_obj_per_country=25,
        min_confidence=0.4,
        eval_concurrency=4,
        eval_batch_size=4,
        db_path=str(tmp_path / "nonexistent.db"),
        risk_profile="balanced",
        use_web=True,
        web_retrieval_enabled=True,
    )

    # Phase-5 blocks are present.
    assert "versions" in manifest
    assert "prompts" in manifest["versions"]
    assert "schemas" in manifest["versions"]
    assert "corpus" in manifest["versions"]
    assert "retrieval_plan" in manifest
    assert "web_snapshots" in manifest

    # Retrieval plan reflects the pack diagnostics.
    assert manifest["retrieval_plan"]["query_type"] == "legal_provision"
    assert manifest["retrieval_plan"]["instrument_detected"] == "UNCLOS"

    # Web snapshot ids are surfaced from pack even when DB read is empty.
    assert "abc123def4567890" in manifest["web_snapshots"]["ids"]

    # Pre-existing fields still present (backwards compatibility).
    assert manifest["run_id"] == "run-xyz"
    assert manifest["git_sha"] == "abcdef1"
    assert manifest["models"]["composer"] == "gpt-5-mini"


def test_run_manifest_prompt_hashes_are_stable(tmp_path):
    from app.pipeline.response import build_run_manifest

    pack = _make_pack_with_diagnostics()
    kwargs = dict(
        run_id="r",
        pack=pack,
        git_sha="",
        evaluator_model="",
        composer_model="",
        trust_summary={"level": "low"},
        scenario_timeout_s=1,
        max_chunks=1,
        max_obj_per_country=1,
        min_confidence=0.0,
        eval_concurrency=1,
        eval_batch_size=1,
        db_path=str(tmp_path / "none.db"),
        risk_profile="",
        use_web=False,
        web_retrieval_enabled=False,
    )
    m1 = build_run_manifest(**kwargs)
    m2 = build_run_manifest(**kwargs)
    # Prompt + schema version hashes must be deterministic across calls
    # with the same code — they're a reproducibility anchor.
    assert m1["versions"]["prompts"] == m2["versions"]["prompts"]
    assert m1["versions"]["schemas"] == m2["versions"]["schemas"]


def test_run_manifest_carries_enforcement_summary(tmp_path):
    from app.pipeline.response import build_run_manifest

    class _FakeEnforcement:
        law_findings_before = 4
        law_check = {"pass": True, "reason": "ok"}
        rec_gate = {"passed": True}
        # Non-dict / non-scalar attributes are ignored — manifest stays flat.
        abstention_decisions = [object()]

    pack = _make_pack_with_diagnostics()
    manifest = build_run_manifest(
        run_id="r",
        pack=pack,
        git_sha="",
        evaluator_model="",
        composer_model="",
        trust_summary={"level": "mixed"},
        scenario_timeout_s=1,
        max_chunks=1,
        max_obj_per_country=1,
        min_confidence=0.0,
        eval_concurrency=1,
        eval_batch_size=1,
        db_path=str(tmp_path / "none.db"),
        risk_profile="",
        use_web=False,
        web_retrieval_enabled=False,
        enforcement_result=_FakeEnforcement(),
    )
    enf = manifest["enforcement"]
    assert enf["law_findings_before"] == 4
    # Nested dicts get projected into *_pass / *_reason keys.
    assert enf.get("law_check_pass") is True
    assert enf.get("law_check_reason") == "ok"
    assert enf.get("rec_gate_passed") is True
