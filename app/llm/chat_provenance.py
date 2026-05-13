"""
Chat-mode evidence provenance chain.

Thin adapter that wires the scenario pipeline's existing claim-grounding
machinery (``ground_claims``) into the ``/chat`` endpoint. Runs as a
post-composition step with time-budget awareness.

Key design choices:
- Grounds against **cited evidence subset** first (defensibility), falls
  back to full pack only if cited subset yields zero supported groundings.
- Claim extraction is sentence-level, best-effort — /chat answers are
  conversational, not structured briefs.
- Deterministic validators (numerical, temporal) always run (no LLM cost).
- Caps grounded claims at MAX_CHAT_CLAIMS to bound response payload.
"""

from __future__ import annotations

import logging
from typing import Any

from app.evidence import EvidencePack, ClaimGrounding
from app.llm.claim_audit import (
    ground_claims,
    grounding_to_dict,
    validate_numerical_claims,
    detect_temporal_hallucinations,
    _extract_claims,
)
from app.text_utils import sanitize_chunk, safe_truncate

log = logging.getLogger(__name__)

MAX_CHAT_CLAIMS = 10


# ── Adapter ───────────────────────────────────────────────────────────


def chat_answer_to_report(answer_text: str) -> dict:
    """Wrap a /chat flat answer into a report-like dict for claim extraction.

    ``_extract_claims()`` expects ``{bluf, key_findings, ...}``.  For /chat
    answers the full text goes into ``bluf`` (sentence-split extracts claims).

    Note: Claim extraction is sentence-level and best-effort.
    Chat answers are conversational/hedged — support labels are
    helpful evidence traces, not perfect logical decompositions.
    """
    return {
        "bluf": answer_text,
        "key_findings": [],
        "recommended_actions": [],
        "authorities_and_constraints": [],
    }


def _filter_pack_to_cited(pack: EvidencePack, citations: list[str]) -> EvidencePack:
    """Return a pack containing only chunks/sources from cited source_ids.

    Used to ground claims against cited evidence first, not the full pack.
    """
    cited_set = set(citations)
    filtered_chunks = [c for c in pack.chunks if c.source_id in cited_set]
    filtered_sources = [s for s in pack.sources if s.source_id in cited_set]
    return EvidencePack(
        chunks=filtered_chunks,
        sources=filtered_sources,
        diagnostics=pack.diagnostics,
    )


def _build_grounding_summary(groundings: list[ClaimGrounding]) -> dict[str, int]:
    """Count support_type distribution across groundings."""
    summary: dict[str, int] = {
        "supported": 0,
        "partial": 0,
        "unsupported": 0,
        "skipped": 0,
    }
    for g in groundings:
        st = g.support_type.upper()
        if st == "SUPPORTS":
            summary["supported"] += 1
        elif st == "PARTIALLY_SUPPORTS":
            summary["partial"] += 1
        elif st in ("CONTRADICTS", "UNRELATED", "NOT_SUPPORTED"):
            summary["unsupported"] += 1
        else:
            summary["skipped"] += 1
    return summary


def _has_any_supported(groundings: list[ClaimGrounding]) -> bool:
    """Check if any grounding is SUPPORTS or PARTIALLY_SUPPORTS."""
    return any(
        g.support_type.upper() in ("SUPPORTS", "PARTIALLY_SUPPORTS") for g in groundings
    )


# ── Deterministic validators (always run, no LLM) ────────────────────


def _run_deterministic_validators(
    answer_text: str, pack: EvidencePack
) -> tuple[list[dict], list[dict]]:
    """Run numerical + temporal validators on the answer text.

    Returns (numerical_issues, temporal_issues).
    """
    evidence_texts = [
        safe_truncate(sanitize_chunk(c.text), 500) for c in pack.chunks[:20]
    ]
    numerical_issues = validate_numerical_claims(answer_text, evidence_texts)
    temporal_issues = detect_temporal_hallucinations(answer_text, evidence_texts)
    return numerical_issues, temporal_issues


# ── Main orchestrator ─────────────────────────────────────────────────


async def run_chat_provenance(
    openai_key: str,
    answer_text: str,
    citations: list[str],
    pack: EvidencePack,
    model: str = "gpt-5.4-mini",
) -> dict[str, Any]:
    """Run claim grounding + deterministic validators on a /chat answer.

    Grounds against cited evidence subset first.  Falls back to full pack
    only if cited subset yields zero SUPPORTS/PARTIALLY_SUPPORTS groundings.

    Returns:
        {
            "status": "completed" | "completed_empty",
            "claim_groundings": [serialized ClaimGrounding dicts],
            "grounding_summary": {"supported": N, "partial": N, ...},
            "numerical_issues": [...],
            "temporal_issues": [...],
        }
    """
    # 1. Build synthetic report for claim extraction
    report = chat_answer_to_report(answer_text)
    claims = _extract_claims(report)

    # Always run deterministic validators
    numerical_issues, temporal_issues = _run_deterministic_validators(answer_text, pack)

    if not claims:
        log.info("chat_provenance: no claims extracted from answer")
        return {
            "status": "completed_empty",
            "claim_groundings": [],
            "grounding_summary": {
                "supported": 0,
                "partial": 0,
                "unsupported": 0,
                "skipped": 0,
            },
            "numerical_issues": numerical_issues,
            "temporal_issues": temporal_issues,
        }

    # Cap claims
    if len(claims) > MAX_CHAT_CLAIMS:
        log.info(
            "chat_provenance: capping claims from %d to %d",
            len(claims),
            MAX_CHAT_CLAIMS,
        )
        # Truncate the report bluf to only include capped claims
        # (ground_claims re-extracts, so we truncate the bluf text)
        # Simpler: just let ground_claims extract all, then trim output
        pass

    # 2. Ground against cited evidence subset first
    cited_pack = _filter_pack_to_cited(pack, citations)
    groundings: list[ClaimGrounding] = []

    if cited_pack.chunks:
        groundings = await ground_claims(openai_key, report, cited_pack, model=model)

    # 3. Fallback to full pack if cited subset yields zero supported
    used_fallback = False
    if not _has_any_supported(groundings) and len(pack.chunks) > len(cited_pack.chunks):
        log.info(
            "chat_provenance: cited subset yielded no supported groundings, "
            "falling back to full pack (%d chunks)",
            len(pack.chunks),
        )
        groundings = await ground_claims(openai_key, report, pack, model=model)
        used_fallback = True

    # 4. Cap output to MAX_CHAT_CLAIMS
    groundings = groundings[:MAX_CHAT_CLAIMS]

    summary = _build_grounding_summary(groundings)
    serialized = [grounding_to_dict(g) for g in groundings]

    log.info(
        "chat_provenance: %d claims grounded — %d supported, %d partial, "
        "%d unsupported, %d skipped (fallback=%s)",
        len(groundings),
        summary["supported"],
        summary["partial"],
        summary["unsupported"],
        summary["skipped"],
        used_fallback,
    )

    return {
        "status": "completed",
        "claim_groundings": serialized,
        "grounding_summary": summary,
        "numerical_issues": numerical_issues,
        "temporal_issues": temporal_issues,
    }
