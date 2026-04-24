"""Phase 6 — centralised prompt-version registry.

Replaces a scattered hand-rolled hasher in ``app/pipeline/response.py``
with a single registry in ``app/llm/prompt_registry.py``. These tests
pin behaviour so a later refactor can't silently drop version tags
from the run manifest.

Why this matters: every ``run_manifest`` — chat and scenario — embeds
``versions.prompts``. If a key vanishes, users debugging a regression
lose the ability to diff "is this a prompt change or a corpus change?".
"""

from __future__ import annotations

import hashlib

from app.llm.prompt_registry import (
    prompt_version,
    prompt_versions,
    register_prompt,
)


def _expected_tag(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


# ── Default registrations ────────────────────────────────────────────


def test_default_registry_has_all_critical_prompts():
    """Every prompt that controls user-facing output must be versioned.
    The ones below are the full set the manifest should carry."""
    versions = prompt_versions()
    required = {
        "answer",
        "verify",
        "report",
        "plan",
        "render",
        "claim_audit",
        "claim_grounding",
        "bluf_rewrite",
        "self_critique",
        "objective_eval",
        "scenario_parse",
        "evidence_cluster",
        "evidence_assertion",
        "evidence_summarize",
        "strategic_overlay",
    }
    missing = required - set(versions)
    assert not missing, f"manifest missing prompt version tags: {missing}"


def test_prompt_versions_are_12_char_hex_digests():
    versions = prompt_versions()
    assert versions, "registry unexpectedly empty"
    for name, tag in versions.items():
        assert len(tag) == 12, f"{name} has wrong tag length"
        int(tag, 16)  # raises ValueError if not hex


def test_prompt_version_is_stable_across_calls():
    """Stability is the whole point — two calls against the same code
    must produce the same tag or manifest-diff analysis falls apart."""
    a = prompt_versions()
    b = prompt_versions()
    assert a == b


def test_prompt_version_matches_raw_text_hash():
    """Spot-check that the registry really hashes the live prompt
    string — not some stale snapshot."""
    from app.llm.openai_answer import SYSTEM_RULES

    assert prompt_version("answer") == _expected_tag(SYSTEM_RULES)


# ── Registry mutation + tolerance ────────────────────────────────────


def test_register_prompt_overrides_existing_entry():
    """Overriding is intentional — tests and plugins need to swap in
    a known prompt to assert downstream behaviour."""
    original = prompt_version("answer")
    register_prompt("answer", lambda: "a totally different prompt")
    try:
        assert prompt_version("answer") != original
        assert prompt_version("answer") == _expected_tag(
            "a totally different prompt"
        )
    finally:
        # Restore the real getter so other tests aren't polluted.
        from app.llm.prompt_registry import _lazy, register_prompt as _rr

        _rr("answer", _lazy("app.llm.openai_answer", "SYSTEM_RULES"))


def test_prompt_version_returns_none_for_unknown_name():
    assert prompt_version("does-not-exist") is None


def test_prompt_version_drops_entry_when_getter_returns_none():
    """If a prompt module is removed, the entry silently drops rather
    than producing a bogus hash. Absence is the signal."""
    register_prompt("transient_prompt", lambda: None)
    try:
        versions = prompt_versions()
        assert "transient_prompt" not in versions
    finally:
        # Re-register with an empty-string getter so the key path is
        # covered without leaking state — empty-string is also excluded.
        from app.llm.prompt_registry import _PROMPT_SOURCES

        _PROMPT_SOURCES.pop("transient_prompt", None)


# ── Manifest integration ─────────────────────────────────────────────


def test_chat_manifest_surfaces_full_prompt_version_set(tmp_path):
    """The chat manifest must expose the full prompt version set —
    this is the public contract consumers rely on."""
    from app.pipeline.response import build_chat_manifest

    # Build a minimal manifest and confirm the expanded prompt set is
    # present (not just the three hand-rolled ones that used to be).
    class _Pack:
        sources = []
        chunks = []
        diagnostics: dict = {}

    m = build_chat_manifest(
        _Pack(),
        request_id="r",
        git_sha="",
        answer_model="",
        verify_model="",
        escalate_model="",
        db_path=str(tmp_path / "none.db"),
        verify_ok=None,
        escalated=False,
    )
    prompts = m["versions"]["prompts"]
    # Registry-sourced prompts must all show up.
    for key in ("answer", "verify", "report", "claim_audit", "objective_eval"):
        assert key in prompts, f"{key} missing from chat manifest prompt versions"


def test_scenario_manifest_surfaces_registry_prompts(tmp_path):
    """Same guarantee for ``build_run_manifest`` (scenario path)."""
    from app.pipeline.response import build_run_manifest

    class _Pack:
        sources = []
        chunks = []
        diagnostics: dict = {}

    m = build_run_manifest(
        "run-1",
        _Pack(),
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
    prompts = m["versions"]["prompts"]
    # The registry pulls in more prompts than the old hand-rolled set;
    # prove the superset is present.
    for key in ("answer", "verify", "plan", "render", "claim_audit"):
        assert key in prompts
