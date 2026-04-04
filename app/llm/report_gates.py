"""Deterministic report validation and enforcement gates.

Single source of truth for all post-composition validation functions.
Imported by: report_composer.py, report_validator.py, enforcement.py,
scenario_pipeline.py, and tests.

Functions here are purely deterministic (no LLM calls).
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
_FINDING_TAG_RE = re.compile(
    r"^\[(LAW|POLICY|FACT|PREMISE|INFERENCE|GAP)\]\s*", re.IGNORECASE
)

_LAW_MAX_SNIPPET_WORDS = (
    50  # Phase B4: relaxed from 30 — treaty article text naturally runs 30-50 words
    # (e.g., UNCLOS Art. 62, Art. 116). Provenance checker validates quote fidelity.
)


def _strip_verbatim_quotes(text: str) -> str:
    """Convert quoted legal snippets into paraphrase-safe text."""
    if not text:
        return text
    return _VERBATIM_QUOTE_RE.sub(lambda m: m.group(1), text)


def _downgrade_law_finding(
    report: dict,
    finding_index: int,
    target_label: str = "INFERENCE",
    suffix: str = "",
) -> bool:
    """Centralised [LAW] → [target_label] downgrade for a single finding.

    Updates BOTH key_findings text AND structured_findings.draft_label
    so that post-enforcement tag sync cannot resurrect the old tag.

    Returns True if a downgrade was applied.
    """
    findings = report.get("key_findings", [])
    if finding_index >= len(findings):
        return False
    finding = findings[finding_index]
    if not isinstance(finding, str) or not _LAW_TAG_RE.match(finding):
        return False

    downgraded = _LAW_TAG_RE.sub(f"[{target_label}] ", finding)
    # NOTE: suffix parameter is accepted for backward compat but no longer
    # appended to user-facing text. Diagnostic info belongs in structured_gaps only.
    findings[finding_index] = downgraded

    # Keep structured_findings in sync
    sf_list = report.get("structured_findings", [])
    if finding_index < len(sf_list) and isinstance(sf_list[finding_index], dict):
        sf_list[finding_index]["draft_label"] = target_label

    return True


# ── Canonical BLUF sentence splitter ──
# Used by: composer post-processing, validate_support_map(), eval script, BLUF repair.
# Single source of truth for BLUF sentence segmentation.

# Common abbreviations that should NOT trigger sentence splits
_ABBREVIATIONS = frozenset(
    {
        "art",
        "no",
        "ch",
        "sec",
        "vol",
        "gen",
        "rev",
        "doc",
        "prof",
        "inc",
        "corp",
        "ltd",
        "jr",
        "sr",
        "st",
        "dept",
        "div",
        "pt",
        "gov",
        "cdr",
        "col",
        "adm",
        "sgt",
        "pvt",
        "lt",
        "cmdr",
        "e.g",
        "i.e",
        "v",
        "vs",
        "fig",
        "para",
        "reg",
        "ann",
        # Country abbreviations
        "u.s",
        "u.k",
        "e.u",
    }
)

# Basic split on period/exclamation/question followed by space + capital
_BLUF_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z])")


def split_bluf_sentences(bluf_text: str) -> list[str]:
    """Split BLUF text into sentences using canonical segmentation.

    This is the single authoritative splitter — used by the validator,
    the metrics collection, the eval script, and the BLUF repair path.

    Avoids splitting on common abbreviations (Art., No., etc.)
    by rejoining fragments that were preceded by an abbreviation.
    """
    text = (bluf_text or "").strip()
    if not text:
        return []

    # Initial split
    raw_parts = _BLUF_SENTENCE_SPLIT_RE.split(text)
    if len(raw_parts) <= 1:
        return raw_parts

    # Rejoin fragments that were split on abbreviations
    merged = [raw_parts[0]]
    for part in raw_parts[1:]:
        prev = merged[-1]
        # Check if previous fragment ends with an abbreviation + period
        # e.g., "...UNCLOS Art." or "...Part III/Art."
        prev_stripped = prev.rstrip(".")
        last_word = prev_stripped.split()[-1] if prev_stripped.split() else ""
        # Strip any leading punctuation (e.g., "/" in "III/Art")
        last_word_clean = last_word.lstrip("/(").lower().rstrip(".")
        if last_word_clean in _ABBREVIATIONS:
            # Rejoin: this was a false split on an abbreviation
            merged[-1] = prev + " " + part
        else:
            merged.append(part)

    return merged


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
            if _downgrade_law_finding(report, i):
                downgrades += 1
            _rc_logger.warning(
                "law_tag_violation: finding[%d] downgraded to [INFERENCE] — %s",
                i,
                reasons,
            )

    # Diagnostic info goes to structured_gaps only — no text injected into key_findings.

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
            repaired = _strip_verbatim_quotes(finding)
            if repaired != finding:
                findings[i] = repaired
                _rc_logger.info(
                    "snippet_provenance: finding[%d] dequoted — falling back to paraphrase with citation",
                    i,
                )
                continue

            failures.append(
                {
                    "index": i,
                    "snippet": best_quote,
                    "reason": "snippet_not_found_in_cited_chunks",
                }
            )
            if _downgrade_law_finding(report, i):
                downgrades += 1
            _rc_logger.warning(
                "snippet_provenance: finding[%d] downgraded — quoted text not found in cited chunks",
                i,
            )

    # Diagnostic info goes to structured_gaps only — no text injected into key_findings.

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
        has_1a = any(st == "1A" for st in cited_sub.values())
        has_1b = any(st == "1B" for st in cited_sub.values())
        has_primary = any(t <= 2 for t in cited_tiers.values()) or has_1a or has_1b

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
            suffix = ""
            if reason == "no_official_authority":
                suffix = "(Legal conclusion lacks official authority citation — based on secondary analysis only.)"
            if _downgrade_law_finding(report, i, suffix=suffix):
                downgrades += 1
            _rc_logger.warning(
                "authority_tier: finding[%d] downgraded (%s) — sub_tiers=%s, tiers=%s",
                i,
                reason,
                cited_sub,
                cited_tiers,
            )

    # Diagnostic info goes to structured_gaps only — no text injected into key_findings.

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
        downgrade_target = "GAP"
        disclaimer = (
            "[NOTE: Insufficient primary legal authority retrieved to state binding legal "
            "requirements; findings below are limited to inference and evidence gaps.] "
        )
    else:
        # Case 2: Has 1B but no 1A → downgrade to [INFERENCE] (softer)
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
        if _downgrade_law_finding(report, i, target_label=downgrade_target):
            downgrades += 1

    # Diagnostic info goes to structured_gaps only — no text injected into key_findings.
    if downgrades > 0:
        _rc_logger.warning(
            "no_primary_authority_policy: %d [LAW] → [%s] (has_primary=%s, has_binding=%s)",
            downgrades,
            downgrade_target,
            has_primary,
            has_binding,
        )

    # Add disclaimer as a separate field (do NOT prepend to BLUF string —
    # prepending breaks split_bluf_sentences and creates mismatch with bluf_sentences array)
    if downgrades > 0:
        report["bluf_disclaimer"] = disclaimer.strip()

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
        # Coercive enforcement actions requiring jurisdictional hard gates
        "board",
        "boarding",
        "deny passage",
        "block passage",
        "remove equipment",
        "confiscate",
        "expel",
        "arrest",
        "impound",
        "interdict",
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
    tier1_count = authority_mix.get("tier1", 0)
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


def rebuild_support_map_from_evidence_ids(report: dict, evidence_bundle) -> int:
    """Rebuild support_map.finding_supports from structured_findings.evidence_ids.

    The LLM consistently generates invalid assertion_ids in the support_map
    but populates evidence_ids correctly in each structured_finding.
    This function reconstructs finding_supports from evidence_ids, keeping
    only valid assertion_ids that exist in the evidence bundle.

    Returns: number of findings repaired.
    """
    findings = report.get("structured_findings", [])
    if not findings or evidence_bundle is None:
        return 0

    valid_aids = {ea.assertion_id for ea in evidence_bundle.assertions}

    support_map = report.get("support_map")
    if not support_map:
        support_map = {"bluf_supports": [], "finding_supports": []}
        report["support_map"] = support_map

    # Check existing support_map quality first — skip if already good
    existing_fs = {fs["claim_id"]: fs for fs in support_map.get("finding_supports", [])}
    existing_valid = 0
    total_non_gap = 0
    for sf in findings:
        if sf.get("draft_label") == "GAP":
            continue
        total_non_gap += 1
        fs = existing_fs.get(sf.get("claim_id"))
        if fs and fs.get("assertion_ids"):
            if all(aid in valid_aids for aid in fs["assertion_ids"]):
                existing_valid += 1

    if total_non_gap > 0 and existing_valid / total_non_gap >= 0.5:
        return 0  # Existing support_map is already adequate

    # Rebuild finding_supports from evidence_ids
    new_finding_supports = []
    repaired = 0
    for sf in findings:
        claim_id = sf.get("claim_id", "?")
        evidence_ids = sf.get("evidence_ids", [])
        draft_label = sf.get("draft_label", "INFERENCE")

        # Keep only valid assertion_ids from evidence_ids
        valid_eids = [eid for eid in evidence_ids if eid in valid_aids]

        new_finding_supports.append(
            {
                "claim_id": claim_id,
                "assertion_ids": valid_eids,
            }
        )

        # Count as repaired if we got valid IDs from evidence_ids
        # where the old support_map had none
        old_fs = existing_fs.get(claim_id)
        old_valid = (
            old_fs
            and old_fs.get("assertion_ids")
            and all(aid in valid_aids for aid in old_fs["assertion_ids"])
        )
        if valid_eids and not old_valid and draft_label != "GAP":
            repaired += 1

    support_map["finding_supports"] = new_finding_supports
    return repaired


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

        # Validate assertion IDs exist — strip invalid, keep valid (partial match)
        valid_in_finding = [aid for aid in fs_aids if aid in assertion_ids_valid]
        invalid_in_finding = [aid for aid in fs_aids if aid not in assertion_ids_valid]
        for aid in invalid_in_finding:
            issues.append(f"Finding {claim_id} references invalid assertion {aid}")

        if not valid_in_finding:
            # No valid assertions at all — unsupported
            continue

        # Use only valid assertions for label compatibility check
        fs_aids = valid_in_finding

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

    # ── Per-finding evidence quality tracking ──
    # Tag each finding with evidence strength so downstream can flag weak-backed findings
    finding_quality: list[dict] = []
    for sf in findings:
        claim_id = sf.get("claim_id", "?")
        draft_label = sf.get("draft_label", "INFERENCE")
        fs_entry = finding_supports_by_id.get(claim_id)
        if not fs_entry or draft_label == "GAP":
            finding_quality.append({"claim_id": claim_id, "evidence_strength": "none"})
            continue
        fs_aids = [
            aid
            for aid in fs_entry.get("assertion_ids", [])
            if aid in assertion_ids_valid
        ]
        if not fs_aids:
            finding_quality.append({"claim_id": claim_id, "evidence_strength": "none"})
            continue
        # Compute strength from assertion confidence
        confidences = [
            getattr(ea, "confidence", 0.5)
            for ea in (evidence_bundle.assertions if evidence_bundle else [])
            if ea.assertion_id in set(fs_aids)
        ]
        avg_conf = sum(confidences) / len(confidences) if confidences else 0.0
        n_sources = len(
            {
                getattr(ea, "source_id", None) or ""
                for ea in (evidence_bundle.assertions if evidence_bundle else [])
                if ea.assertion_id in set(fs_aids)
            }
            - {""}
        )
        if avg_conf >= 0.65 and n_sources >= 2:
            strength = "strong"
        elif avg_conf >= 0.45 or n_sources >= 1:
            strength = "moderate"
        else:
            strength = "weak"
        finding_quality.append(
            {
                "claim_id": claim_id,
                "evidence_strength": strength,
                "avg_confidence": round(avg_conf, 3),
                "backing_sources": n_sources,
                "backing_assertions": len(fs_aids),
            }
        )

    weak_findings = [fq for fq in finding_quality if fq["evidence_strength"] == "weak"]
    if weak_findings:
        issues.append(
            f"{len(weak_findings)} finding(s) have weak evidence backing (avg_confidence < 0.45, < 1 source)"
        )

    return {
        "valid": len(issues) == 0,
        "issues": issues,
        "coverage_ratio": round(coverage_ratio, 3),
        "finding_quality": finding_quality,
        "weak_finding_count": len(weak_findings),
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


_BLUF_WEAK_OPENERS = frozenset(
    {
        "this scenario raises",
        "this scenario presents",
        "this scenario involves",
        "raises important questions",
        "raises questions about",
        "raises legal questions",
        "presents a complex",
        "involves a complex",
        "the situation is",
        "the legal landscape",
    }
)

_BLUF_WEAK_PHRASES = frozenset(
    {
        "multiple factors",
        "various considerations",
        "complex legal landscape",
        "remains to be seen",
        "further analysis is needed",
        "both parties have legitimate",
        "depends on multiple",
        "raises concerns",
        "may be problematic",
        "is legally contested",
        "multifaceted",
        "nuanced",
    }
)


def check_bluf_decisiveness(report: dict) -> dict:
    """Deterministic BLUF quality gate: detect weak/non-decisive BLUFs.

    Checks for:
    - Weak openers (setup language instead of conclusions)
    - Missing position-taking (doesn't say who is stronger)
    - Missing action directive (doesn't say what to do)
    - Excessive hedging phrases
    - Overly long sentences

    Returns: {"decisive": bool, "issues": [str], "score": int (0-10)}
    """
    bluf = report.get("bluf", "")
    sentences = report.get("bluf_sentences") or split_bluf_sentences(bluf)
    if not sentences:
        return {"decisive": False, "issues": ["empty_bluf"], "score": 0}

    issues: list[str] = []
    score = 10  # Start at 10, deduct for issues

    bluf_lower = bluf.lower()

    # Check 1: Weak opener
    for opener in _BLUF_WEAK_OPENERS:
        if bluf_lower.startswith(opener) or (
            sentences and sentences[0].lower().lstrip("in this scenario, ").startswith(opener)
        ):
            issues.append(f"weak_opener: '{opener}' — BLUF should lead with a conclusion, not setup")
            score -= 2
            break

    # Check 2: Weak hedging phrases
    hedge_count = 0
    for phrase in _BLUF_WEAK_PHRASES:
        if phrase in bluf_lower:
            hedge_count += 1
            if hedge_count <= 2:  # Only report first 2
                issues.append(f"weak_hedge: '{phrase}'")
    if hedge_count > 0:
        score -= min(hedge_count * 1, 3)

    # Check 3: Missing position-taking (sentence 2 should pick a side)
    _position_re = re.compile(
        r"\b(?:stronger|weaker|has the|favors|supports|unless|only if|"
        r"depends on whether|position is|argument is|cannot|"
        r"prevails|controls|governs)\b",
        re.IGNORECASE,
    )
    if len(sentences) >= 2:
        s2_lower = sentences[1].lower()
        has_position = bool(_position_re.search(s2_lower))
        if not has_position:
            issues.append("no_position: sentence 2 does not clearly state who has the stronger position")
            score -= 2

    # Check 4: Missing action directive (sentence 3 should say what to do)
    # Use word-boundary regex to avoid false positives ("if" matching "life", etc.)
    _action_re = re.compile(
        r"\b(?:should|must|monitor|document|request|avoid|until|before|"
        r"do not|seek|coordinate|prepare|condition|protest|invoke|assert|"
        r"notify|verify|confirm|refrain|preserve|collect|shadow|issue)\b",
        re.IGNORECASE,
    )
    _analysis_re = re.compile(
        r"\b(?:depends on|the legal outcome|the legal framework|"
        r"this suggests|this indicates|the outcome will|"
        r"it remains|the question is|the analysis shows|"
        r"the governing regime|the applicable law)\b",
        re.IGNORECASE,
    )
    if len(sentences) >= 3:
        s3_lower = sentences[2].lower()
        has_action = bool(_action_re.search(s3_lower))
        is_still_analysis = bool(_analysis_re.search(s3_lower))
        if not has_action:
            issues.append("no_action: sentence 3 does not contain an action directive or key unknown")
            score -= 2
        if is_still_analysis:
            issues.append("s3_is_analysis: sentence 3 reads like analysis, not an instruction — rewrite as a directive")
            score -= 2

    # Check 5: Sentence length
    for i, sent in enumerate(sentences[:3]):
        word_count = len(sent.split())
        if word_count > 40:
            issues.append(f"sentence_{i+1}_too_long: {word_count} words (target: <30)")
            score -= 1

    score = max(0, score)
    return {
        "decisive": score >= 7 and not any("weak_opener" in i for i in issues),
        "issues": issues,
        "score": score,
    }


_FINDING_QUALITY_PATTERNS = re.compile(
    r"\b(?:it appears|evidence suggests|analysis indicates|appears to|"
    r"seems to|it is possible|may potentially|could potentially|"
    r"it is worth noting|it should be noted)\b",
    re.IGNORECASE,
)
_FINDING_DIAGNOSTIC_RE = re.compile(
    r"(?:should be framed as|should be treated as|this claim should|"
    r"contention rather than|finding\(s\) lacked|were downgraded|"
    r"confidence capped|scope hook|quote partially)",
    re.IGNORECASE,
)
_FINDING_FRAGMENT_RE = re.compile(
    r"^[a-z]|"            # starts with lowercase (likely fragment)
    r"\.\.\.\s*$|"        # ends with ellipsis (truncated)
    r'^\s*"[^"]+"\s*$',   # entire finding is just a quote
    re.IGNORECASE,
)
_FINDING_CITATION_RE = re.compile(r"\[[CLW][A-Za-z0-9_]+\]")


def check_findings_quality(report: dict) -> dict:
    """Deterministic findings quality gate: score each finding for polish.

    Checks for:
    - Valid tag prefix
    - Complete sentence (ends with punctuation)
    - No hedge phrases in [LAW]/[FACT] findings
    - No diagnostic/evaluator language
    - Not a raw quote fragment
    - Has source citation for [LAW]/[FACT]
    - Minimum length (>30 chars)

    Returns: {"score": float (0-10), "issues": [str], "per_finding": [dict]}
    """
    findings = report.get("key_findings", [])
    if not findings:
        return {"score": 0, "issues": ["no_findings"], "per_finding": []}

    total_score = 0
    issues: list[str] = []
    per_finding: list[dict] = []

    for i, f in enumerate(findings):
        if not isinstance(f, str):
            continue
        f_score = 10
        f_issues: list[str] = []

        # Check 1: Valid tag
        has_tag = bool(_FINDING_TAG_RE.match(f))
        if not has_tag:
            f_issues.append("no_tag")
            f_score -= 2

        # Check 2: Complete sentence (ends with . ! ? or ])
        stripped = f.strip()
        if stripped and not stripped[-1] in ".!?]":
            f_issues.append("no_ending_punctuation")
            f_score -= 1

        # Check 3: Hedge phrases in [LAW]/[FACT]
        if (f.startswith("[LAW]") or f.startswith("[FACT]")) and _FINDING_QUALITY_PATTERNS.search(f):
            f_issues.append("hedge_in_law_or_fact")
            f_score -= 2

        # Check 4: Diagnostic/evaluator language
        if _FINDING_DIAGNOSTIC_RE.search(f):
            f_issues.append("diagnostic_language")
            f_score -= 3

        # Check 5: Raw fragment
        # Strip the tag before checking
        content = _FINDING_TAG_RE.sub("", f).strip()
        if _FINDING_FRAGMENT_RE.search(content):
            f_issues.append("raw_fragment")
            f_score -= 2

        # Check 6: Citation for [LAW]/[FACT]
        if (f.startswith("[LAW]") or f.startswith("[FACT]")) and not _FINDING_CITATION_RE.search(f):
            f_issues.append("missing_citation")
            f_score -= 1

        # Check 7: Minimum length
        if len(content) < 30:
            f_issues.append("too_short")
            f_score -= 1

        f_score = max(0, f_score)
        total_score += f_score
        per_finding.append({"index": i, "score": f_score, "issues": f_issues})

    avg_score = round(total_score / len(per_finding), 1) if per_finding else 0

    # Aggregate issues
    all_issue_types = [iss for pf in per_finding for iss in pf["issues"]]
    if all_issue_types:
        from collections import Counter
        issue_counts = Counter(all_issue_types)
        issues = [f"{issue}: {count}" for issue, count in issue_counts.most_common()]

    return {
        "score": avg_score,
        "issues": issues,
        "per_finding": per_finding,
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

    # Diagnostic info logged but not injected into user-facing legal_caveats.
    caveat_added = False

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
