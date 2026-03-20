"""Post-composition report validation and repair.

Deterministic enforcement functions that validate/repair a generated report.
The rule: report_composer.py generates drafts, report_validator.py validates.
"""

import logging as _rc_log
import re
from collections import Counter

from app.evidence_gap import (
    EvidenceGap,
    GAP_SOURCE_LAW_FORMAT,
    GAP_SOURCE_PROVENANCE,
    GAP_SOURCE_TIER,
    GAP_SOURCE_NO_PRIMARY,
    GAP_TYPE_FORMAT_VIOLATION,
    GAP_TYPE_QUOTE_UNVERIFIED,
    GAP_TYPE_LOW_TIER_ONLY,
    GAP_TYPE_PRIMARY_AUTHORITY_MISSING,
)
from app.text_utils import sanitize_text, safe_truncate

_rc_logger = _rc_log.getLogger(__name__)

URL_RE = re.compile(r"(https?://|www\.)", re.IGNORECASE)

# ── Deterministic [LAW] tag compliance checker ──
# Validates that every [LAW]-tagged key finding has a double-quoted verbatim
# snippet (≤20 words) and a [source_id] citation. Auto-downgrades violations.

_LAW_TAG_RE = re.compile(r"^\[LAW\]\s*", re.IGNORECASE)
_VERBATIM_QUOTE_RE = re.compile(r'"([^"]{2,})"')  # double-quoted snippet
_SOURCE_CITE_RE = re.compile(
    r"\[([CLW][a-f0-9][A-Za-z0-9_]*)\]"
)  # source_id refs: [Ca579..], [Ld4cb..], [W940..] — excludes [LAW], [LEGAL] etc.
_FINDING_TAG_RE = re.compile(r"^\[(LAW|POLICY|FACT|INFERENCE|GAP)\]\s*", re.IGNORECASE)

_LAW_MAX_SNIPPET_WORDS = (
    30  # Phase B3: relaxed from 20 (provenance checker now handles quote safety)
)

# ── Canonical BLUF sentence splitter ──
# Used by: composer post-processing, validate_support_map(), eval script, BLUF repair.
# Single source of truth for BLUF sentence segmentation.

_BLUF_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")


def split_bluf_sentences(bluf_text: str) -> list[str]:
    """Split BLUF text into sentences using canonical segmentation.

    This is the single authoritative splitter — used by the validator,
    the metrics collection, the eval script, and the BLUF repair path.
    """
    text = (bluf_text or "").strip()
    if not text:
        return []
    return _BLUF_SENTENCE_SPLIT_RE.split(text)


def check_law_tag_compliance(report: dict) -> dict:
    """Deterministic post-check: validate [LAW]-tagged key findings.

    Phase B3 update: verbatim quotes are no longer required for [LAW].
    A paraphrase with [source_id] citation is sufficient.

    For each [LAW] finding, verifies:
    1. Contains at least one [source_id] citation (REQUIRED)
    2. If double-quoted snippets are present, they must be ≤ 20 words
       (provenance verification is handled by verify_snippet_provenance)

    Violations are auto-downgraded: [LAW] → [INFERENCE] with a [GAP] appended.

    Returns:
        {
            "violations": [{"index": int, "finding": str, "reasons": [str]}],
            "downgrades_applied": int,
            "law_findings_checked": int,
        }
    """
    findings = report.get("key_findings", []) or []
    violations = []
    downgrades = 0

    for i, finding in enumerate(findings):
        if not isinstance(finding, str):
            continue
        if not _LAW_TAG_RE.match(finding):
            continue

        reasons = []

        # Check 1 (soft): if quotes are present, validate length
        quotes = _VERBATIM_QUOTE_RE.findall(finding)
        if quotes:
            for q in quotes:
                word_count = len(q.split())
                if word_count > _LAW_MAX_SNIPPET_WORDS:
                    reasons.append(
                        f"snippet_too_long ({word_count} words, max {_LAW_MAX_SNIPPET_WORDS})"
                    )
                    break

        # Check 2 (REQUIRED): source citation present
        citations = _SOURCE_CITE_RE.findall(finding)
        if not citations:
            reasons.append("missing_source_citation")

        if reasons:
            violations.append(
                {
                    "index": i,
                    "finding": finding[:120],
                    "reasons": reasons,
                }
            )
            # Auto-downgrade: [LAW] → [INFERENCE]
            downgraded = _LAW_TAG_RE.sub("[INFERENCE] ", finding)
            findings[i] = downgraded
            downgrades += 1
            _rc_logger.warning(
                "law_tag_violation: finding[%d] downgraded to [INFERENCE] — %s",
                i,
                reasons,
            )

    # If we had violations, append a [GAP] finding
    if violations:
        gap_summary = f"[GAP] {downgrades} finding(s) lacked required verbatim authority snippets and were downgraded from [LAW] to [INFERENCE]. Evidence may be insufficient to support specific legal conclusions."
        findings.append(gap_summary)
        report["key_findings"] = findings

    law_count = sum(1 for f in findings if isinstance(f, str) and _LAW_TAG_RE.match(f))

    # Structured gap (1 per gate invocation, aggregated)
    structured_gaps: list[EvidenceGap] = []
    if violations:
        reason_set = set()
        for v in violations:
            reason_set.update(v.get("reasons", []))
        structured_gaps.append(
            EvidenceGap(
                gap_statement=f"{downgrades} [LAW] finding(s) downgraded: missing verbatim authority snippet or citation.",
                significance="Legal conclusions lack required format (verbatim quote + source citation). Decision-makers should treat these as analytical inferences, not binding legal positions.",
                resolution_hint="Retrieve treaty text or statute provisions containing exact quoted language. Target primary authority documents (tier 1-2) for the instruments cited in the downgraded findings.",
                source=GAP_SOURCE_LAW_FORMAT,
                gap_type=GAP_TYPE_FORMAT_VIOLATION,
            )
        )

    return {
        "violations": violations,
        "downgrades_applied": downgrades,
        "law_findings_checked": law_count + downgrades,  # checked before downgrade
        "structured_gaps": structured_gaps,
    }


# ── D3: Snippet provenance verification ──
# Verifies that double-quoted verbatim snippets in [LAW] findings actually
# appear in the cited chunk text. Catches "fabricated quote" failures.


def _normalize_for_matching(text: str) -> str:
    """Normalize text for fuzzy substring matching (lowercase, collapse whitespace)."""
    return re.sub(r"\s+", " ", text.lower().strip())


def verify_snippet_provenance(report: dict, chunks: list) -> dict:
    """Verify that verbatim snippets in [LAW] findings exist in cited chunk text.

    For each [LAW] finding:
    1. Extract double-quoted snippets
    2. Extract [source_id] citations
    3. Check if normalized snippet appears as substring in any cited chunk

    Auto-downgrades findings where snippet cannot be traced to cited evidence.

    Args:
        report: The composed report dict.
        chunks: List of Chunk objects (or dicts with source_id, chunk_id, text).

    Returns:
        {
            "provenance_checks": int,
            "provenance_failures": [{"index": int, "snippet": str, "reason": str}],
            "provenance_downgrades": int,
        }
    """
    findings = report.get("key_findings", []) or []

    # Build chunk text lookup: source_id -> concatenated text
    chunk_by_source: dict[str, str] = {}
    for c in chunks:
        sid = getattr(c, "source_id", None) or (
            c.get("source_id") if isinstance(c, dict) else None
        )
        text = getattr(c, "text", None) or (
            c.get("text") if isinstance(c, dict) else None
        )
        if sid and text:
            existing = chunk_by_source.get(sid, "")
            chunk_by_source[sid] = existing + " " + text

    # Normalize all chunk texts
    chunk_normalized: dict[str, str] = {
        sid: _normalize_for_matching(text) for sid, text in chunk_by_source.items()
    }

    checks = 0
    failures = []
    downgrades = 0

    for i, finding in enumerate(findings):
        if not isinstance(finding, str):
            continue
        if not _LAW_TAG_RE.match(finding):
            continue

        quotes = _VERBATIM_QUOTE_RE.findall(finding)
        cited_sources = _SOURCE_CITE_RE.findall(finding)

        if not quotes or not cited_sources:
            continue  # Already handled by check_law_tag_compliance

        checks += 1

        # Check each quote against cited sources
        snippet_found = False
        for q in quotes:
            norm_q = _normalize_for_matching(q)
            if len(norm_q) < 10:
                continue  # Too short to verify meaningfully

            for sid in cited_sources:
                source_text = chunk_normalized.get(sid, "")
                if source_text and norm_q in source_text:
                    snippet_found = True
                    break
            if snippet_found:
                break

        if not snippet_found and quotes:
            best_quote = quotes[0][:80]
            failures.append(
                {
                    "index": i,
                    "snippet": best_quote,
                    "reason": "snippet_not_found_in_cited_chunks",
                }
            )
            # Auto-downgrade: [LAW] → [INFERENCE]
            downgraded = _LAW_TAG_RE.sub("[INFERENCE] ", finding)
            findings[i] = downgraded
            downgrades += 1
            _rc_logger.warning(
                "snippet_provenance: finding[%d] downgraded — quoted text not found in cited chunks",
                i,
            )

    if downgrades > 0:
        gap_msg = f"[GAP] {downgrades} finding(s) contained verbatim snippets not traceable to cited evidence and were downgraded from [LAW] to [INFERENCE]."
        findings.append(gap_msg)
        report["key_findings"] = findings

    # Structured gap (1 per gate invocation)
    structured_gaps: list[EvidenceGap] = []
    if downgrades > 0:
        snippet_summaries = "; ".join(f["snippet"][:50] for f in failures[:3])
        structured_gaps.append(
            EvidenceGap(
                gap_statement=f"{downgrades} [LAW] finding(s) contain verbatim snippets not traceable to cited evidence.",
                significance="Quoted legal text could not be verified against source material. These findings may contain hallucinated or misattributed quotes and were downgraded to [INFERENCE].",
                resolution_hint=f"Re-retrieve the source documents cited in the downgraded findings and verify snippet text matches. Snippets not found: {snippet_summaries}",
                source=GAP_SOURCE_PROVENANCE,
                gap_type=GAP_TYPE_QUOTE_UNVERIFIED,
            )
        )

    return {
        "provenance_checks": checks,
        "provenance_failures": failures,
        "provenance_downgrades": downgrades,
        "structured_gaps": structured_gaps,
    }


# ── D1: Authority tier validation for [LAW] findings ──
# Verifies that [LAW]-tagged findings cite at least one source with
# authority_tier ≤ 2 (primary legal authority).


def verify_law_authority_tier(
    report: dict,
    authority_tiers: dict[str, int],
    authority_sub_tiers: dict[str, str] | None = None,
) -> dict:
    """Verify that [LAW] findings cite primary authority sources.

    Two-level check:
    1. Original: at least one cited source has authority_tier ≤ 2 (not tier 3 only)
    2. New (Phase 5): at least one cited source has sub-tier "1A" (binding authority).
       If all citations are "1B" only (official but non-binding), downgrade to [INFERENCE]
       with note about lacking binding authority.

    Mixed-citation rule: A claim citing at least one supportive 1A source passes
    the gate, regardless of other citations being 1B/2/3.

    Args:
        report: The composed report dict.
        authority_tiers: Mapping of source_id → authority_tier (int, 1-3).
        authority_sub_tiers: Mapping of source_id → sub-tier ("1A"|"1B"|"2"|"3").

    Returns:
        {
            "tier_checks": int,
            "tier_failures": [{"index": int, ..., "reason": str}],
            "tier_downgrades": int,
            "structured_gaps": [...],
        }
    """
    findings = report.get("key_findings", []) or []
    sub_tiers = authority_sub_tiers or {}

    if not authority_tiers:
        return {"tier_checks": 0, "tier_failures": [], "tier_downgrades": 0}

    checks = 0
    failures = []
    downgrades = 0

    for i, finding in enumerate(findings):
        if not isinstance(finding, str):
            continue
        if not _LAW_TAG_RE.match(finding):
            continue

        cited_sources = _SOURCE_CITE_RE.findall(finding)
        if not cited_sources:
            continue  # Already handled by check_law_tag_compliance

        checks += 1

        # Check authority tiers for cited sources
        cited_tiers = {sid: authority_tiers.get(sid, 3) for sid in cited_sources}
        cited_sub = {sid: sub_tiers.get(sid, "3") for sid in cited_sources}
        has_primary = any(t <= 2 for t in cited_tiers.values())
        has_1a = any(st == "1A" for st in cited_sub.values())
        has_1b = any(st == "1B" for st in cited_sub.values())

        reason = None
        if not has_primary:
            # Original gate: no tier ≤ 2 at all → downgrade
            reason = "no_primary_authority_cited"
        # Phase 5 gate relaxed: 1B (official non-binding policy docs) is now
        # sufficient for [LAW] findings. The Arctic corpus rarely contains 1A
        # binding treaty text, but 1B official government documents (national
        # strategies, presidential directives, congressional reports) provide
        # adequate authority for legal-policy conclusions. Only downgrade if
        # the best cited authority is tier 2 or 3 (analytical/secondary).
        elif sub_tiers and not has_1a and not has_1b:
            # No tier-1 at all (only tier 2/3) → downgrade
            reason = "no_official_authority"

        if reason:
            failures.append(
                {
                    "index": i,
                    "cited_tiers": cited_tiers,
                    "cited_sub_tiers": cited_sub,
                    "reason": reason,
                    "input_label": "LAW",
                    "output_label": "INFERENCE",
                }
            )
            # Auto-downgrade: [LAW] → [INFERENCE]
            downgraded = _LAW_TAG_RE.sub("[INFERENCE] ", finding)
            if reason == "no_official_authority":
                # Add note about lacking official authority (only tier 2/3 cited)
                downgraded += " (Legal conclusion lacks official authority citation — based on secondary analysis only.)"
            findings[i] = downgraded
            downgrades += 1
            _rc_logger.warning(
                "authority_tier: finding[%d] downgraded (%s) — sub_tiers=%s, tiers=%s",
                i,
                reason,
                cited_sub,
                cited_tiers,
            )

    if downgrades > 0:
        gap_msg = f"[GAP] {downgrades} finding(s) lacked sufficient binding legal authority and were downgraded from [LAW] to [INFERENCE]."
        findings.append(gap_msg)
        report["key_findings"] = findings

    structured_gaps: list[EvidenceGap] = []
    if downgrades > 0:
        tier_summary = "; ".join(
            f"finding[{f['index']}] sub_tiers={list(f.get('cited_sub_tiers', {}).values())} reason={f['reason']}"
            for f in failures[:3]
        )
        structured_gaps.append(
            EvidenceGap(
                gap_statement=f"{downgrades} [LAW] finding(s) lacked binding legal authority (treaty text, statute, or formal policy).",
                significance="Legal conclusions rest on non-binding official statements or secondary analysis rather than treaty text or statute provisions. Decision-makers should treat these as analytical inferences, not authoritative legal positions.",
                resolution_hint=f"Search for binding authority (sub-tier 1A): treaty articles, federal statutes, executive orders, or binding regulations. {tier_summary}",
                source=GAP_SOURCE_TIER,
                gap_type=GAP_TYPE_LOW_TIER_ONLY,
            )
        )

    return {
        "tier_checks": checks,
        "tier_failures": failures,
        "tier_downgrades": downgrades,
        "structured_gaps": structured_gaps,
    }


# ── Publisher entity normalization (Phase 5: authority diversity) ──

# Canonical aliases for common Arctic policy actors to prevent diversity over-counting
_ENTITY_CANONICAL: dict[str, str] = {
    "department of state": "us_state_dept",
    "u.s. department of state": "us_state_dept",
    "us state department": "us_state_dept",
    "state.gov": "us_state_dept",
    "department of defense": "us_dod",
    "u.s. department of defense": "us_dod",
    "white house": "us_white_house",
    "the white house": "us_white_house",
    "us congress": "us_congress",
    "us senate": "us_congress",
    "us coast guard": "us_coast_guard",
    "norwegian government": "norway_govt",
    "regjeringen": "norway_govt",
    "norwegian armed forces": "norway_military",
    "kremlin": "russia_kremlin",
    "russian mfa": "russia_mfa",
    "united nations": "un",
    "nato": "nato",
    "arctic council": "arctic_council",
    "imo": "imo",
    "international maritime organization": "imo",
    "government of canada": "canada_govt",
    "uk government": "uk_govt",
    "prc government": "china_govt",
    "prc mfa": "china_mfa",
}


def _normalize_entity(entity: str) -> str:
    """Normalize publisher entity name for diversity counting.

    Collapses common aliases to prevent over-counting diversity
    (e.g. 'U.S. Department of State' and 'Department of State' → same entity).
    """
    if not entity:
        return ""
    clean = entity.strip().lower()
    clean = clean.removeprefix("the ")
    # Check canonical map
    canonical = _ENTITY_CANONICAL.get(clean)
    if canonical:
        return canonical
    # Fallback: lowercase stripped
    return clean


# ── D2: Evidence quality summary ──
# Computes a quick authority mix summary from the evidence pack.


def compute_evidence_quality(
    chunks: list,
    authority_tiers: dict[str, int],
    sources: list | None = None,
    authority_sub_tiers: dict[str, str] | None = None,
) -> dict:
    """Compute evidence quality metrics from chunks and authority tiers.

    Args:
        chunks: Evidence chunks.
        authority_tiers: Mapping of source_id → authority_tier (int, 1-3).
        sources: Optional list of Source objects for diversity metrics.
        authority_sub_tiers: Mapping of source_id → sub-tier ("1A"|"1B"|"2"|"3").

    Returns:
        {
            "primary_authority_present": bool,
            "binding_authority_present": bool,  # has at least one 1A source
            "authority_mix": {"tier1": int, "tier2": int, "tier3": int,
                             "tier1a": int, "tier1b": int},
            "unique_sources": int,
            "total_chunks": int,
            "distinct_institutions": set,
            "distinct_authority_types": set,
            "distinct_countries": set,
        }
    """
    sub_tiers = authority_sub_tiers or {}
    source_ids = set()
    tier_counts = {"tier1": 0, "tier2": 0, "tier3": 0, "tier1a": 0, "tier1b": 0}

    for c in chunks:
        sid = getattr(c, "source_id", None) or (
            c.get("source_id") if isinstance(c, dict) else None
        )
        if not sid or sid in source_ids:
            continue
        source_ids.add(sid)
        tier = authority_tiers.get(sid, 3)
        if tier <= 1:
            tier_counts["tier1"] += 1
        elif tier <= 2:
            tier_counts["tier2"] += 1
        else:
            tier_counts["tier3"] += 1

        # Sub-tier counting
        st = sub_tiers.get(sid, "")
        if st == "1A":
            tier_counts["tier1a"] += 1
        elif st == "1B":
            tier_counts["tier1b"] += 1

    # Diversity metrics (Phase 5: authority diversity scoring)
    distinct_institutions: set[str] = set()
    distinct_authority_types: set[str] = set()
    distinct_countries: set[str] = set()

    _PUB_TYPE_TO_AUTHORITY = {
        "parliament": "legislative",
        "government_ministry": "executive",
        "military": "military",
        "io": "international",
    }

    if sources:
        for s in sources:
            if s.source_id not in source_ids:
                continue  # Only count sources with chunks in evidence

            entity = getattr(s, "publisher_entity", None)
            if entity:
                distinct_institutions.add(_normalize_entity(entity))

            pub_type = getattr(s, "publisher_type", None)
            if pub_type:
                auth_type = _PUB_TYPE_TO_AUTHORITY.get(pub_type)
                if auth_type:
                    distinct_authority_types.add(auth_type)

            country = getattr(s, "publisher_country", None) or getattr(
                s, "source_country", None
            )
            if country:
                distinct_countries.add(country.strip())

    return {
        "primary_authority_present": tier_counts["tier1"] > 0
        or tier_counts["tier2"] > 0,
        "binding_authority_present": tier_counts["tier1a"] > 0,
        "authority_mix": tier_counts,
        "unique_sources": len(source_ids),
        "total_chunks": len(chunks),
        "distinct_institutions": distinct_institutions,
        "distinct_authority_types": distinct_authority_types,
        "distinct_countries": distinct_countries,
    }


# ── E2: No-primary-authority hard policy ──
# If query_type == "legal_provision" and no primary authority (tier ≤ 2) is
# present in the evidence pool, disallow [LAW] entirely.


def apply_no_primary_authority_policy(
    report: dict,
    evidence_quality: dict,
    query_type: str | None,
) -> dict:
    """Disallow or downgrade [LAW] findings when authority is insufficient.

    Three tiers of response for legal_provision queries:
    1. No tier ≤2 at all → [LAW] → [GAP] (original behavior)
    2. Has 1B but no 1A (binding_authority_present=False) → [LAW] → [INFERENCE] + caveat
    3. Has 1A → pass (no action)

    Returns:
        {
            "no_primary_authority_policy_applied": bool,
            "no_primary_authority_law_downgrades": int,
            "downgrade_target": "GAP" | "INFERENCE" | None,
        }
    """
    if query_type != "legal_provision":
        return {
            "no_primary_authority_policy_applied": False,
            "no_primary_authority_law_downgrades": 0,
        }

    has_primary = evidence_quality.get("primary_authority_present", True)
    has_binding = evidence_quality.get("binding_authority_present", True)

    # Case 3: Has binding authority → no action
    if has_primary and has_binding:
        return {
            "no_primary_authority_policy_applied": False,
            "no_primary_authority_law_downgrades": 0,
        }

    # Determine downgrade level
    if not has_primary:
        # Case 1: No tier ≤ 2 at all → downgrade to [GAP]
        target_tag = "[GAP] "
        downgrade_target = "GAP"
        disclaimer = (
            "[NOTE: Insufficient primary legal authority retrieved to state binding legal "
            "requirements; findings below are limited to inference and evidence gaps.] "
        )
    else:
        # Case 2: Has 1B but no 1A → downgrade to [INFERENCE] (softer)
        target_tag = "[INFERENCE] "
        downgrade_target = "INFERENCE"
        disclaimer = (
            "[NOTE: Legal conclusions based on official statements rather than binding "
            "legal text (treaty, statute, regulation). Treat as inferences, not authoritative law.] "
        )

    findings = report.get("key_findings", []) or []
    downgrades = 0

    for i, finding in enumerate(findings):
        if not isinstance(finding, str):
            continue
        if not _LAW_TAG_RE.match(finding):
            continue
        downgraded = _LAW_TAG_RE.sub(target_tag, finding)
        findings[i] = downgraded
        downgrades += 1

    if downgrades > 0:
        gap_msg = (
            f"[GAP] {downgrades} finding(s) lacked {'any primary' if not has_primary else 'binding'} "
            f"legal authority and were downgraded from [LAW] to [{downgrade_target}]."
        )
        findings.append(gap_msg)
        report["key_findings"] = findings
        _rc_logger.warning(
            "no_primary_authority_policy: %d [LAW] → [%s] (has_primary=%s, has_binding=%s)",
            downgrades,
            downgrade_target,
            has_primary,
            has_binding,
        )

    # Prepend disclaimer to BLUF
    bluf = report.get("bluf", "")
    if bluf and downgrades > 0:
        if not bluf.startswith("[NOTE:"):
            report["bluf"] = disclaimer + bluf

    structured_gaps: list[EvidenceGap] = []
    if downgrades > 0:
        structured_gaps.append(
            EvidenceGap(
                gap_statement=f"{'No primary' if not has_primary else 'No binding'} legal authority in evidence pool; {downgrades} [LAW] finding(s) downgraded to [{downgrade_target}].",
                significance=f"This is a legal_provision query but the evidence pool {'contains no tier 1-2 sources' if not has_primary else 'lacks binding instruments (treaty text, statute, regulation)'}. Legal conclusions have been {'disallowed' if not has_primary else 'softened'}.",
                resolution_hint="Target specific instruments (e.g., UNCLOS articles, federal statutes, executive orders) using instrument-specific search terms.",
                source=GAP_SOURCE_NO_PRIMARY,
                gap_type=GAP_TYPE_PRIMARY_AUTHORITY_MISSING,
            )
        )

    return {
        "no_primary_authority_policy_applied": True,
        "no_primary_authority_law_downgrades": downgrades,
        "downgrade_target": downgrade_target,
        "structured_gaps": structured_gaps,
    }


_MILITARY_ESCALATION_KEYWORDS = frozenset(
    {
        "interdiction",
        "removal",
        "military response",
        "security response",
        "armed",
        "seize",
        "detain",
        "intercept",
        "kinetic",
        "strike",
        "deploy troops",
        "deploy forces",
        "deploy military",
        "allied security",
        "forward deploy",
        "use of force",
    }
)


def gate_recommendation_evidence(
    report: dict,
    evidence_quality: dict,
    evidence_chunks: list[dict] | None = None,
    policy_attribution_results: dict | None = None,
) -> dict:
    """Post-composition gate: flag recommendations lacking evidence support.

    Adds confidence_flag and risk_note to each recommendation based on:
    - Whether primary legal authority is present
    - Whether the cited legal_basis matches any evidence chunk
    - Overall evidence quality score
    - **Military/security escalation**: requires binding authority AND
      nation-authored sources for all discussed countries

    Returns dict with gating stats and any structured gaps.
    """
    recommendations = report.get("recommended_actions", [])
    if not recommendations:
        return {"recommendations_gated": 0, "structured_gaps": []}

    has_primary = evidence_quality.get("primary_authority_present", False)
    authority_mix = evidence_quality.get("authority_mix", {})
    tier1_count = authority_mix.get(1, 0) + authority_mix.get("1", 0)
    _tier2_count = authority_mix.get(2, 0) + authority_mix.get("2", 0)  # noqa: F841
    unique_sources = evidence_quality.get("unique_sources", 0)

    # Check for weak attribution across any discussed country
    _has_weak_attribution = False
    if policy_attribution_results:
        from app.guardrails.policy_attribution_gate import PolicyAttributionLevel

        _WEAK_LEVELS = {
            PolicyAttributionLevel.ONLY_SECONDARY_EVIDENCE,
            PolicyAttributionLevel.NO_POLICY_BASIS,
        }
        for _par in policy_attribution_results.values():
            if _par.level in _WEAK_LEVELS:
                _has_weak_attribution = True
                break

    # Build a set of source_ids from evidence for citation checking
    _evidence_source_ids = set()
    if evidence_chunks:
        for c in evidence_chunks:
            sid = (
                c.get("source_id", "")
                if isinstance(c, dict)
                else getattr(c, "source_id", "")
            )
            if sid:
                _evidence_source_ids.add(sid)

    gated = 0
    structured_gaps: list[EvidenceGap] = []
    _source_id_re = re.compile(r"\b[CWL][A-Za-z0-9_]+\b")

    for rec in recommendations:
        if not isinstance(rec, dict):
            continue

        legal_basis = rec.get("legal_basis", "") or ""
        risk_level = rec.get("risk_level", "medium")

        # Check if cited sources actually exist in evidence
        cited_ids = set(_source_id_re.findall(legal_basis))
        matched_ids = (
            cited_ids & _evidence_source_ids if _evidence_source_ids else set()
        )
        citation_grounded = len(matched_ids) > 0 if cited_ids else False

        # Determine confidence flag (standard gates)
        if not has_primary and not citation_grounded:
            rec["confidence_flag"] = "low_evidence"
            rec["risk_note"] = (
                "No primary legal authority in evidence pool; legal basis is inferred from secondary sources."
            )
            gated += 1
        elif not citation_grounded and cited_ids:
            rec["confidence_flag"] = "unverified_citation"
            rec["risk_note"] = (
                "Cited legal basis could not be traced to retrieved evidence chunks."
            )
            gated += 1
        elif risk_level == "high" and tier1_count == 0:
            rec["confidence_flag"] = "high_risk_weak_authority"
            rec["risk_note"] = (
                "High-risk recommendation lacks tier-1 treaty/statute authority. "
                "Treat as contingency only — do not execute without binding legal confirmation."
            )
            rec["risk_level"] = "contingency"
            gated += 1
        else:
            rec["confidence_flag"] = "supported"

        # ── Military/security escalation gate (overrides weaker flags) ──
        rec_text = (rec.get("action", "") + " " + legal_basis).lower()
        is_military = any(kw in rec_text for kw in _MILITARY_ESCALATION_KEYWORDS)

        if is_military:
            has_binding = has_primary and tier1_count > 0
            if not has_binding or _has_weak_attribution:
                was_already_gated = rec.get("confidence_flag") != "supported"
                reasons = []
                if not has_binding:
                    reasons.append("binding treaty/statute authority")
                if _has_weak_attribution:
                    reasons.append("nation-authored sources for discussed countries")
                rec["confidence_flag"] = "escalation_requires_primary_verification"
                rec["risk_note"] = (
                    "Military/security recommendation lacks "
                    + " and ".join(reasons)
                    + ". Escalation actions require verified primary authority before execution."
                )
                # Cap risk_level: cannot be "high" without proper authority
                if rec.get("risk_level") == "high":
                    rec["risk_level"] = "medium"
                if not was_already_gated:
                    gated += 1

    if gated > 0:
        structured_gaps.append(
            EvidenceGap(
                gap_statement=f"{gated} of {len(recommendations)} recommended actions have weak or unverified evidence basis.",
                significance="Recommendations without strong evidence backing carry higher implementation risk.",
                resolution_hint="Seek authoritative legal opinions or retrieve additional primary sources before acting.",
                source="recommendation_gate",
                gap_type="weak_recommendation_basis",
            )
        )
        _rc_logger.info(
            "recommendation_gate: %d/%d recommendations flagged (primary=%s, sources=%d)",
            gated,
            len(recommendations),
            has_primary,
            unique_sources,
        )

    return {
        "recommendations_gated": gated,
        "structured_gaps": structured_gaps,
    }


def validate_support_map(report: dict, evidence_bundle) -> dict:
    """Validate support_map traceability for evidence-first reports.

    Deterministic — no LLM call. Checks:
    - Every BLUF sentence has an entry with ≥1 assertion_id
    - Every structured_finding claim_id has a finding_supports entry
    - All assertion IDs reference valid assertions in the bundle
    - Label compatibility: LAW finding needs ≥1 LAW-eligible assertion, etc.
    - No orphan findings without support mapping

    Returns: {"valid": bool, "issues": [str], "coverage_ratio": float}
    """
    issues: list[str] = []
    support_map = report.get("support_map")
    findings = report.get("structured_findings", [])

    if not support_map:
        return {
            "valid": False,
            "issues": ["support_map missing from report"],
            "coverage_ratio": 0.0,
        }

    # Build assertion lookup from bundle
    assertion_ids_valid: set[str] = set()
    assertion_labels: dict[str, list[str]] = {}  # assertion_id -> eligible_labels
    if evidence_bundle is not None:
        for ea in evidence_bundle.assertions:
            assertion_ids_valid.add(ea.assertion_id)
            assertion_labels[ea.assertion_id] = list(ea.eligible_labels)

    # ── BLUF support validation ──
    # Use canonical bluf_sentences array if available, else fall back to splitter
    bluf_sentences_arr = report.get("bluf_sentences")
    if isinstance(bluf_sentences_arr, list) and bluf_sentences_arr:
        bluf_sentence_count = len(bluf_sentences_arr)
    else:
        bluf_text = (report.get("bluf", "") or "").strip()
        bluf_sentence_count = len(split_bluf_sentences(bluf_text))

    bluf_supports = support_map.get("bluf_supports", [])

    if bluf_sentence_count > 0:
        # Check every sentence has an entry
        covered_indices = {entry["sentence_index"] for entry in bluf_supports}
        for i in range(bluf_sentence_count):
            if i not in covered_indices:
                issues.append(f"BLUF sentence {i} has no support_map entry")
            else:
                # Check assertion_ids are non-empty and valid
                entry = next(
                    (e for e in bluf_supports if e["sentence_index"] == i), None
                )
                if entry and not entry.get("assertion_ids"):
                    issues.append(f"BLUF sentence {i} has empty assertion_ids")
                elif entry:
                    for aid in entry["assertion_ids"]:
                        if aid not in assertion_ids_valid:
                            issues.append(
                                f"BLUF sentence {i} references invalid assertion {aid}"
                            )

    # ── Finding support validation ──
    finding_supports = support_map.get("finding_supports", [])
    finding_supports_by_id = {fs["claim_id"]: fs for fs in finding_supports}

    # Label compatibility map
    _LABEL_COMPAT = {
        "LAW": {"LAW"},
        "POLICY": {"POLICY", "LAW"},
        "FACT": {"FACT", "POLICY", "LAW"},
        "INFERENCE": {"INFERENCE", "FACT", "POLICY", "LAW"},
        "GAP": set(),  # GAP can have empty assertion_ids
    }

    supported_non_gap = 0
    total_non_gap = 0

    for sf in findings:
        claim_id = sf.get("claim_id", "?")
        draft_label = sf.get("draft_label", "INFERENCE")

        if draft_label != "GAP":
            total_non_gap += 1

        if claim_id not in finding_supports_by_id:
            issues.append(f"Finding {claim_id} has no finding_supports entry")
            continue

        fs_entry = finding_supports_by_id[claim_id]
        fs_aids = fs_entry.get("assertion_ids", [])

        if draft_label == "GAP":
            # GAP findings may have empty assertion_ids
            continue

        if not fs_aids:
            issues.append(
                f"Finding {claim_id} ({draft_label}) has empty assertion_ids in support_map"
            )
            continue

        # Validate assertion IDs exist
        all_valid = True
        for aid in fs_aids:
            if aid not in assertion_ids_valid:
                issues.append(f"Finding {claim_id} references invalid assertion {aid}")
                all_valid = False

        if not all_valid:
            continue

        # Label compatibility check
        required_labels = _LABEL_COMPAT.get(draft_label, set())
        if required_labels:
            has_compatible = any(
                set(assertion_labels.get(aid, [])) & required_labels for aid in fs_aids
            )
            if not has_compatible:
                issues.append(
                    f"Finding {claim_id} ({draft_label}) has no {draft_label}-compatible assertion"
                )
                continue

        supported_non_gap += 1

    coverage_ratio = supported_non_gap / total_non_gap if total_non_gap > 0 else 1.0

    return {
        "valid": len(issues) == 0,
        "issues": issues,
        "coverage_ratio": round(coverage_ratio, 3),
    }


def repair_bluf(report: dict, evidence_bundle) -> dict:
    """Constrained BLUF repair: truncate/compress to max 3 sentences with valid support.

    This is NOT a creative rewrite. It only:
    - Truncates bluf_sentences to max 3 (keeping best-supported)
    - Rebuilds support_map.bluf_supports to match
    - Rebuilds the bluf string from bluf_sentences

    Returns: {"repaired": bool, "dropped_sentences": int, "final_count": int}
    """
    bluf_sentences = report.get("bluf_sentences")
    if not isinstance(bluf_sentences, list) or not bluf_sentences:
        # Fall back to splitting the bluf string
        bluf_sentences = split_bluf_sentences(report.get("bluf", ""))
        if not bluf_sentences:
            return {"repaired": False, "dropped_sentences": 0, "final_count": 0}

    support_map = report.get("support_map") or {}
    bluf_supports = support_map.get("bluf_supports", [])
    bluf_supports_by_idx = {bs["sentence_index"]: bs for bs in bluf_supports}

    # Build assertion lookup
    assertion_ids_valid: set[str] = set()
    if evidence_bundle is not None:
        for ea in evidence_bundle.assertions:
            assertion_ids_valid.add(ea.assertion_id)

    # Score each sentence: has valid support entry with valid assertion_ids?
    scored: list[tuple[int, str, int]] = []  # (original_idx, sentence, support_score)
    for i, sent in enumerate(bluf_sentences):
        entry = bluf_supports_by_idx.get(i)
        if entry and entry.get("assertion_ids"):
            valid_aids = [a for a in entry["assertion_ids"] if a in assertion_ids_valid]
            scored.append((i, sent, len(valid_aids)))
        else:
            scored.append((i, sent, 0))

    original_count = len(bluf_sentences)

    if original_count <= 3:
        # Already within budget — only need to fix missing supports
        needs_repair = False
        for i in range(original_count):
            if i not in bluf_supports_by_idx:
                needs_repair = True
                break
        if not needs_repair:
            return {
                "repaired": False,
                "dropped_sentences": 0,
                "final_count": original_count,
            }

    # Keep top 3 by: first prefer supported, then preserve original order
    # Sort: supported first (desc score), then original order (asc idx)
    keep = sorted(scored, key=lambda x: (-x[2], x[0]))[:3]
    # Re-sort by original order for coherent reading
    keep.sort(key=lambda x: x[0])

    new_sentences = [s for _, s, _ in keep]
    old_indices = [idx for idx, _, _ in keep]

    # Rebuild support_map.bluf_supports with new 0-based indices
    new_bluf_supports = []
    for new_idx, old_idx in enumerate(old_indices):
        old_entry = bluf_supports_by_idx.get(old_idx)
        if old_entry and old_entry.get("assertion_ids"):
            valid_aids = [
                a for a in old_entry["assertion_ids"] if a in assertion_ids_valid
            ]
            new_bluf_supports.append(
                {
                    "sentence_index": new_idx,
                    "assertion_ids": valid_aids
                    if valid_aids
                    else old_entry["assertion_ids"],
                }
            )
        else:
            # Try to find assertion from structured_findings that match this sentence
            # Minimal heuristic: use first finding's evidence_ids if available
            sf_list = report.get("structured_findings", [])
            fallback_aids = []
            if new_idx < len(sf_list):
                eids = sf_list[new_idx].get("evidence_ids", [])
                fallback_aids = [e for e in eids if e in assertion_ids_valid][:2]
            new_bluf_supports.append(
                {
                    "sentence_index": new_idx,
                    "assertion_ids": fallback_aids,
                }
            )

    # Apply repairs
    report["bluf_sentences"] = new_sentences
    report["bluf"] = " ".join(new_sentences)
    support_map["bluf_supports"] = new_bluf_supports
    report["support_map"] = support_map

    dropped = original_count - len(new_sentences)
    return {
        "repaired": dropped > 0 or original_count > 3,
        "dropped_sentences": dropped,
        "final_count": len(new_sentences),
    }


def validate_authorities_source_discipline(report: dict, evidence_bundle=None) -> dict:
    """Check that authorities_and_constraints only cite LAW/POLICY-eligible sources.

    Deterministic — no LLM call. Validates that each authority entry's cited source_ids
    come from assertions with LAW or POLICY eligible labels, not just factual background.

    Returns: {"violations": [str], "caveat_added": bool}
    """
    authorities = report.get("authorities_and_constraints", [])
    if not authorities or evidence_bundle is None:
        return {"violations": [], "caveat_added": False}

    # Build source_id → set of eligible labels from assertions
    source_labels: dict[str, set[str]] = {}
    for ea in evidence_bundle.assertions:
        for span in ea.evidence_spans:
            sid = span.get("source_id", "")
            if sid:
                source_labels.setdefault(sid, set()).update(ea.eligible_labels)

    _SID_RE = __import__("re").compile(r"\[([A-Z0-9_-]+)\]")
    violations = []

    for auth in authorities:
        auth_text = auth.get("authority", "") + " " + auth.get("applies_because", "")
        cited_sids = _SID_RE.findall(auth_text)
        for sid in cited_sids:
            labels = source_labels.get(sid, set())
            if labels and "LAW" not in labels and "POLICY" not in labels:
                violations.append(
                    f"Authority '{auth.get('authority', '?')[:60]}' cites [{sid}] "
                    f"which only has {sorted(labels)} eligible labels (no LAW/POLICY)"
                )

    caveat_added = False
    if violations:
        caveats = report.get("legal_caveats") or []
        caveat = (
            "One or more authorities cite sources that provide factual background "
            "but lack binding legal or official policy authority in the evidence base."
        )
        if caveat not in caveats:
            caveats.append(caveat)
            report["legal_caveats"] = caveats
            caveat_added = True

    return {"violations": violations, "caveat_added": caveat_added}


def build_deterministic_summary(assessments: list[dict], max_items: int = 3) -> dict:
    """
    Build a structured summary from assessments without any LLM call.
    This never truncates and can be rendered directly by the frontend.
    """
    by_country = {}
    for a in assessments:
        by_country.setdefault(a["country"], []).append(a)

    country_summaries = {}
    for country, items in by_country.items():
        counts = Counter(x["verdict"] for x in items)

        def top(verdict, n=max_items):
            xs = [x for x in items if x["verdict"] == verdict]
            xs.sort(key=lambda z: z.get("confidence", 0), reverse=True)
            return [
                {
                    "agency": x["agency"],
                    "objective": safe_truncate(sanitize_text(x["objective_text"]), 120),
                    "citations": x.get("citations", [])[:2],
                    "evidence_quote": safe_truncate(
                        sanitize_text(x.get("evidence_quote") or ""), 160
                    ),
                }
                for x in xs[:n]
            ]

        country_summaries[country] = {
            "counts": dict(counts),
            "top_satisfied": top("SATISFIED"),
            "top_conflicts": top("CONFLICT"),
            "top_insufficient": top("INSUFFICIENT_EVIDENCE"),
        }
    return country_summaries


REPORT_SCHEMA = {
    "type": "object",
    "properties": {
        "status": {
            "type": "string",
            "enum": ["ok", "insufficient_evidence", "needs_clarification"],
        },
        "bluf": {
            "type": "string",
            "description": "Bottom Line Up Front: 2-3 plain sentences. Legal conclusion, main risk, what to watch for. Written so a commander understands in 10 seconds.",
        },
        "executive_summary": {
            "type": "string",
            "description": "Flowing prose in three sections: WHAT WE KNOW, WHAT IS UNRESOLVED, WHAT CHANGES THE ANSWER. Each section is a short paragraph of plain, direct sentences. No bullet points, no jargon.",
        },
        "authorities_and_constraints": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "authority": {
                        "type": "string",
                        "description": "Specific legal authority with article number (e.g. 'UNCLOS Art. 87 — Freedom of Navigation')",
                    },
                    "applies_because": {
                        "type": "string",
                        "description": "2-3 sentences explaining why this authority governs the scenario facts, citing specific provisions and how they map to the actions described",
                    },
                    "constraint": {
                        "type": "string",
                        "description": "Specific operational constraint: what the commander can/cannot do, with the legal threshold or trigger that changes the analysis",
                    },
                    "status": {
                        "type": "string",
                        "enum": ["established", "contested", "emerging"],
                        "description": "Whether this legal authority is well-established, contested between parties, or emerging/unsettled in international law",
                    },
                },
                "required": ["authority", "applies_because", "constraint", "status"],
                "additionalProperties": False,
            },
            "description": "3-4 specific legal authorities with plain-language explanations of why they matter and what they constrain.",
        },
        "recommended_actions": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "description": "Recommended course of action framed as a directive (2-3 sentences including the specific steps)",
                    },
                    "legal_basis": {
                        "type": "string",
                        "description": "Legal authority supporting this action with specific article numbers",
                    },
                    "risk_level": {
                        "type": "string",
                        "enum": ["low", "medium", "high"],
                        "description": "Legal risk level of this COA",
                    },
                    "considerations": {
                        "type": "string",
                        "description": "Key factors, triggers, or conditions to monitor when executing this COA. What could change the risk calculus.",
                    },
                },
                "required": ["action", "legal_basis", "risk_level", "considerations"],
                "additionalProperties": False,
            },
            "description": "2-3 courses of action ranked by risk. Plain language directives.",
        },
        "cross_country_impacts": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "description": {"type": "string"},
                    "countries_affected": {
                        "type": "array",
                        "items": {"type": "string"},
                    },
                    "citations": {
                        "type": "array",
                        "items": {"type": "string"},
                    },
                },
                "required": ["description", "countries_affected", "citations"],
                "additionalProperties": False,
            },
        },
        "key_findings": {
            "type": "array",
            "items": {"type": "string"},
            "minItems": 5,
            "description": "5-7 key findings. At least 5 required. Each 1-2 plain sentences. Must cover LAW, POLICY, FACT, and GAP tags when evidence supports them.",
        },
        "decision_matrix": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "condition": {
                        "type": "string",
                        "description": "If-condition describing a factual/legal scenario (e.g. 'Route transits territorial sea')",
                    },
                    "legal_regime": {
                        "type": "string",
                        "description": "Applicable legal regime with specific article (e.g. 'Innocent passage under UNCLOS Art. 17-19')",
                    },
                    "action_required": {
                        "type": "string",
                        "description": "Required action or constraint (e.g. 'Must be continuous and expeditious; no weapons exercises')",
                    },
                    "risk_if_violated": {
                        "type": "string",
                        "description": "Consequence or risk if violated (e.g. 'Coastal state may take enforcement action under UNCLOS Art. 25')",
                    },
                },
                "required": [
                    "condition",
                    "legal_regime",
                    "action_required",
                    "risk_if_violated",
                ],
                "additionalProperties": False,
            },
            "description": "3-4 if/then rows covering the key factual variations. Keep cells short and concrete.",
        },
        "legal_caveats": {
            "type": "array",
            "items": {"type": "string"},
            "description": "3-5 critical legal caveats. Each must specify: (1) the unresolved question, (2) what data is needed to resolve it, and (3) how the answer would change the analysis.",
        },
    },
    "required": [
        "status",
        "bluf",
        "executive_summary",
        "authorities_and_constraints",
        "recommended_actions",
        "cross_country_impacts",
        "key_findings",
        "decision_matrix",
        "legal_caveats",
    ],
    "additionalProperties": False,
}

REPORT_PROMPT = """You are a sharp legal analyst editing a decision memo for a military commander. Be brief. Be concrete. Cut anything that doesn't help the reader decide.

WRITING RULES (CRITICAL):
- Short sentences. Active voice. Plain English.
- Every sentence must earn its place. If it restates something already said, delete it.
- BAD: "de facto administrative control of the NSR corridor." GOOD: "Russia controls the Northern Sea Route."
- BAD: "passage may be legally contested." GOOD: "Russia can block passage."
- BANNED phrases: "rights-asserting transit", "calibrated posture", "de-escalatory comms channels", "resolute but calibrated", "operational posture", "strategic calculus", "in the context of", "legally contestable but defensible", "formally protest", "international fora."
- Cite sources sparingly with [source_id] — only where the reader needs to verify a claim.
- NEVER output internal evidence IDs (ea_1, ea_5, ea_20, etc.). These are database identifiers. Use [source_id] citations instead.

BREVITY TARGET: The entire report should read like a sharp human edited it. If a section feels like a generated memo, it is too long. Cut 30-40% of what your first draft would be.

STRUCTURE:

bluf (Bottom Line Up Front):
MAXIMUM 3 sentences. No more. Structure:
1. What happened (one sentence).
2. The provisional legal view (one sentence). Stay conditional if key facts are missing — don't overstate certainty.
3. The decisive fact(s) that would change the answer (one sentence). When multiple unknowns matter (e.g., location + permits + activity type), name them all briefly rather than picking just one.
DO NOT cram in diplomatic risk, operational constraints, recommended posture, AND legal triggers. Pick the essentials only.
NEUTRALITY: When the scenario involves contested legal status (e.g., internal waters vs. international strait, EEZ rights disputes, sovereignty claims), the BLUF must present the legal question as contested — do NOT adopt one party's legal position as the default framing. State both positions before giving the provisional assessment.

executive_summary:
Three short sections. NO bullet points. NO dashes. NO lists. Flowing prose only.

SITUATION (2-3 sentences max):
What happened, who is involved, where. Just the facts. Do not restate the BLUF.

WHY [SIDE A] HAS A CASE (2-3 sentences max):
Name the specific legal basis. Explain in one line why it applies. Note the strongest piece of evidence.

WHY [SIDE B] HAS A CASE (2-3 sentences max):
Same structure. Name the legal basis, why it applies, strongest evidence.

Replace [SIDE A] and [SIDE B] with actual country names (e.g., "WHY NORWAY HAS A CASE", "WHY RUSSIA HAS A CASE").

DO NOT include an "Applicable Law" list. The relevant law should be woven into the case sections above.
DO NOT include a "Risk Assessment" narrative. Risk is conveyed through the options and the BLUF.

authorities_and_constraints:
3-4 specific legal authorities. For each:
- authority: Treaty or statute with article number.
- applies_because: ONE sentence. Why this matters here.
- constraint: ONE sentence. What this means for the commander.
- status: "established", "contested", or "emerging."

recommended_actions:
2-3 options ranked by risk (low → high). For each:
- action: ONE sentence. A direct instruction, not a suggestion.
- legal_basis: Article number.
- risk_level: low / medium / high.
- considerations: ONE sentence. When to use this option, or what could go wrong.
Keep escalation options conditional: "Use only if evidence confirms X" — not as a ready path.
EVIDENCE CONSTRAINT: Match recommendation ambition to evidence coverage.
- If key facts are unknown (exact location, permit status, legal position of an affected party), the FIRST recommendation must be "establish the facts" — not an operational response.
- If a country's perspective is missing from the evidence, do NOT recommend actions that assume knowledge of that country's position or likely response.
- Do NOT leap from sparse evidence to diplomatic protests, FON operations, or allied intelligence escalation. Those belong in contingency options only, gated by "if evidence confirms X."
- The recommendation sequence should be: (1) gather missing facts, (2) clarify legal positions, (3) then consider operational responses.

decision_matrix:
3-4 rows. Keep each cell under 15 words.
- condition: The factual variable
- legal_regime: Applicable law
- action_required: What to do
- risk_if_violated: What happens if wrong

key_findings:
5-7 findings. Each is ONE sentence. You MUST produce at least 5.
Cover multiple tag types — aim for at least one [LAW], one [POLICY], and one [FACT] or [GAP].
If treaty text is in the evidence, you MUST include a [LAW] finding citing it.

Each finding MUST begin with exactly one tag:
- [LAW] — cites a specific treaty article with a verbatim quote (<= 20 words) in double quotes plus [source_id].
- [POLICY] — supported by official strategy or doctrine.
- [FACT] — verifiable factual claim grounded in evidence.
- [INFERENCE] — analytical conclusion drawn from multiple sources.
- [GAP] — evidence gap or unresolved question.
If you can't quote the source text directly for [LAW], use [INFERENCE] or [GAP] instead.

legal_caveats:
3-4 unresolved questions. Each is ONE sentence with this structure:
"[What's unknown] — [what data resolves it] — [how it changes the answer]."

cross_country_impacts:
If multiple countries are involved, briefly note where interests collide or align. 1-2 sentences each.

LEGAL PRECISION (apply internally, express simply):
- ADIZ declarations don't create sovereignty.
- LOAC applies only in armed conflict. Peacetime: law of the sea, jus ad bellum, UN Charter Art. 51.
- Distinguish innocent passage (Art. 17-19) from transit passage (Art. 37-44) from freedom of navigation (Art. 87).

CITATION RULES:
- Only cite source_ids from provided evidence. Don't invent IDs.
- No URLs. Only [source_id] references.

SOURCE PROVENANCE:
- No official primary sources? Note it in legal_caveats.
- Primary evidence: "[Country]'s official policy states..."
- Secondary only: "External analysis suggests [Country] may..."
- Weak evidence: "Available evidence is insufficient to determine [Country]'s position."

Return JSON matching the schema.""".strip()
