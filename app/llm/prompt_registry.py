"""Lightweight registry of prompt strings → stable version ids.

Phase 6 goal: centralise prompt/version constants so generation,
verification, claim audit, composition and evidence synthesis all
expose the *same* version tags in diagnostics + manifests. This does
NOT externalise prompts into YAML — the strings stay where they live
today so prompt engineering reviews still surface in the diff. The
registry just gives the rest of the app a single place to ask
"what version of this prompt are we running?".

Usage:

    from app.llm.prompt_registry import prompt_versions
    manifest["versions"]["prompts"] = prompt_versions()

Tolerant by design: imports are lazy so a missing module just drops
that entry rather than crashing the manifest build.
"""

from __future__ import annotations

import hashlib
from typing import Callable

# Prompt id → ``callable`` returning the current prompt string.
# Callables (not the strings themselves) are registered so the lookup
# happens at manifest-build time and survives module reloads during
# tests; they also let us import lazily from the prompt owner module.
_PROMPT_SOURCES: dict[str, Callable[[], str | None]] = {}


def register_prompt(name: str, getter: Callable[[], str | None]) -> None:
    """Register or replace a prompt source under ``name``.

    Names are low-cardinality and stable (``answer``, ``verify``,
    ``report``, ``plan``, ``render``, ``claim_audit``,
    ``claim_grounding``, ``bluf_rewrite``, ``self_critique``,
    ``objective_eval``, ``scenario_parse``, ``evidence_cluster``,
    ``evidence_assertion``, ``evidence_summarize``,
    ``strategic_overlay``). Adding a new one is safe; renaming breaks
    any dashboard that pinned the old tag.
    """
    _PROMPT_SOURCES[name] = getter


def _hash_prompt(text: str | None) -> str | None:
    if not isinstance(text, str) or not text:
        return None
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def prompt_versions() -> dict[str, str]:
    """Return ``{name: 12-char sha256 prefix}`` for every registered prompt.

    A missing / empty prompt text is omitted rather than producing an
    obviously-wrong version tag. Callers can rely on "if a key is
    present, its value is a valid hash".
    """
    out: dict[str, str] = {}
    for name, getter in _PROMPT_SOURCES.items():
        try:
            text = getter()
        except Exception:
            # A prompt owner that fails to load doesn't break the
            # manifest — just skip. The missing key is the signal.
            continue
        h = _hash_prompt(text)
        if h is not None:
            out[name] = h
    return out


def prompt_version(name: str) -> str | None:
    """Lookup one prompt's version tag; ``None`` if unregistered."""
    getter = _PROMPT_SOURCES.get(name)
    if getter is None:
        return None
    try:
        return _hash_prompt(getter())
    except Exception:
        return None


# ── Default registrations ─────────────────────────────────────────────
# Kept in one place so adding a new prompt owner means one import +
# one ``register_prompt`` call. The getters are lazy lambdas so circular
# imports don't bite during ``app.llm.*`` module load.


def _lazy(module: str, attr: str) -> Callable[[], str | None]:
    def _get() -> str | None:
        try:
            mod = __import__(module, fromlist=[attr])
        except ImportError:
            return None
        return getattr(mod, attr, None)

    return _get


register_prompt("answer", _lazy("app.llm.openai_answer", "SYSTEM_RULES"))
register_prompt("verify", _lazy("app.llm.openai_verify", "VERIFY_PROMPT"))
register_prompt("report", _lazy("app.llm.report_composer", "REPORT_PROMPT"))
register_prompt("plan", _lazy("app.llm.report_composer", "PLAN_PROMPT"))
register_prompt("render", _lazy("app.llm.report_composer", "RENDER_PROMPT"))
register_prompt(
    "strategic_overlay",
    _lazy("app.llm.report_composer", "STRATEGIC_PROMPT"),
)
register_prompt("claim_audit", _lazy("app.llm.claim_audit", "AUDIT_PROMPT"))
register_prompt(
    "claim_grounding", _lazy("app.llm.claim_audit", "GROUNDING_PROMPT")
)
register_prompt("bluf_rewrite", _lazy("app.llm.claim_audit", "REWRITE_PROMPT"))
register_prompt("self_critique", _lazy("app.llm.self_critique", "CRITIQUE_PROMPT"))
register_prompt(
    "objective_eval", _lazy("app.llm.objective_evaluator", "EVAL_PROMPT")
)
register_prompt("scenario_parse", _lazy("app.llm.scenario_parser", "PARSER_PROMPT"))
register_prompt(
    "evidence_cluster", _lazy("app.llm.evidence_synthesis", "CLUSTER_PROMPT")
)
register_prompt(
    "evidence_assertion", _lazy("app.llm.evidence_synthesis", "ASSERTION_PROMPT")
)
register_prompt(
    "evidence_summarize",
    _lazy("app.llm.evidence_summarizer", "SUMMARIZE_PROMPT"),
)
