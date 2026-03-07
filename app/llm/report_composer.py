"""
Compose a final scenario analysis report from assessments, relationships, and evidence.
Uses gpt-5-mini for better narrative quality.

Map → Reduce approach:
- Map step: per-objective assessments (done by objective_evaluator)
- Reduce step: deterministic summary + optional LLM narrative from compact counts only
"""

import json
import re
from collections import Counter
from langfuse import observe

from app.llm.client import (
    get_openai_client,
    record_usage,
    extract_response_text,
    extract_reasoning,
    llm_call_with_retry,
)
from app.text_utils import sanitize_text, safe_truncate

URL_RE = re.compile(r"(https?://|www\.)", re.IGNORECASE)

# ── Deterministic [LAW] tag compliance checker ──
# Validates that every [LAW]-tagged key finding has a double-quoted verbatim
# snippet (≤20 words) and a [source_id] citation. Auto-downgrades violations.

import logging as _rc_log

_rc_logger = _rc_log.getLogger(__name__)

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

_LAW_TAG_RE = re.compile(r"^\[LAW\]\s*", re.IGNORECASE)
_VERBATIM_QUOTE_RE = re.compile(r'"([^"]{2,})"')  # double-quoted snippet
_SOURCE_CITE_RE = re.compile(r"\[([CW][A-Za-z0-9_]+)\]")  # [C...] or [W...] source ref
_FINDING_TAG_RE = re.compile(r"^\[(LAW|POLICY|FACT|INFERENCE|GAP)\]\s*", re.IGNORECASE)

_LAW_MAX_SNIPPET_WORDS = 20


def check_law_tag_compliance(report: dict) -> dict:
    """Deterministic post-check: validate [LAW]-tagged key findings.

    For each [LAW] finding, verifies:
    1. Contains at least one double-quoted verbatim snippet ("...")
    2. Snippet is ≤ 20 words
    3. Contains at least one [source_id] citation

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

        # Check 1: double-quoted verbatim snippet present
        quotes = _VERBATIM_QUOTE_RE.findall(finding)
        if not quotes:
            reasons.append("missing_verbatim_quote")
        else:
            # Check 2: snippet ≤ 20 words
            for q in quotes:
                word_count = len(q.split())
                if word_count > _LAW_MAX_SNIPPET_WORDS:
                    reasons.append(f"snippet_too_long ({word_count} words, max {_LAW_MAX_SNIPPET_WORDS})")
                    break

        # Check 3: source citation present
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
        sid = getattr(c, "source_id", None) or (c.get("source_id") if isinstance(c, dict) else None)
        text = getattr(c, "text", None) or (c.get("text") if isinstance(c, dict) else None)
        if sid and text:
            existing = chunk_by_source.get(sid, "")
            chunk_by_source[sid] = existing + " " + text

    # Normalize all chunk texts
    chunk_normalized: dict[str, str] = {sid: _normalize_for_matching(text) for sid, text in chunk_by_source.items()}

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


def verify_law_authority_tier(report: dict, authority_tiers: dict[str, int]) -> dict:
    """Verify that [LAW] findings cite primary authority sources (tier ≤ 2).

    For each [LAW] finding, checks that at least one cited source has
    authority_tier ≤ 2. Downgrades to [INFERENCE] if all citations are tier 3+.

    Args:
        report: The composed report dict.
        authority_tiers: Mapping of source_id → authority_tier (int, 1-3).

    Returns:
        {
            "tier_checks": int,
            "tier_failures": [{"index": int, "cited_tiers": dict, "reason": str}],
            "tier_downgrades": int,
        }
    """
    findings = report.get("key_findings", []) or []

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

        # Check if any cited source has tier ≤ 2
        cited_tiers = {sid: authority_tiers.get(sid, 3) for sid in cited_sources}
        has_primary = any(t <= 2 for t in cited_tiers.values())

        if not has_primary:
            failures.append(
                {
                    "index": i,
                    "cited_tiers": cited_tiers,
                    "reason": "no_primary_authority_cited",
                }
            )
            # Auto-downgrade: [LAW] → [INFERENCE]
            downgraded = _LAW_TAG_RE.sub("[INFERENCE] ", finding)
            findings[i] = downgraded
            downgrades += 1
            _rc_logger.warning(
                "authority_tier: finding[%d] downgraded — no primary authority (tier≤2) cited, tiers=%s",
                i,
                cited_tiers,
            )

    if downgrades > 0:
        gap_msg = f"[GAP] {downgrades} finding(s) cited only commentary/analysis sources (tier 3) without primary legal authority and were downgraded from [LAW] to [INFERENCE]."
        findings.append(gap_msg)
        report["key_findings"] = findings

    structured_gaps: list[EvidenceGap] = []
    if downgrades > 0:
        tier_summary = "; ".join(
            f"finding[{f['index']}] cited tiers {list(f['cited_tiers'].values())}" for f in failures[:3]
        )
        structured_gaps.append(
            EvidenceGap(
                gap_statement=f"{downgrades} [LAW] finding(s) relied solely on commentary/analysis sources (tier 3) with no primary legal authority cited.",
                significance="Legal conclusions rest on secondary analysis rather than treaty text or statute provisions. Decision-makers should treat these as analytical inferences, not authoritative legal positions.",
                resolution_hint=f"Search for primary authority (tier 1-2): treaty articles, federal statutes, executive orders, or binding regulations cited in the downgraded findings. {tier_summary}",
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


# ── D2: Evidence quality summary ──
# Computes a quick authority mix summary from the evidence pack.


def compute_evidence_quality(chunks: list, authority_tiers: dict[str, int]) -> dict:
    """Compute evidence quality metrics from chunks and authority tiers.

    Returns:
        {
            "primary_authority_present": bool,
            "authority_mix": {"tier1": int, "tier2": int, "tier3": int},
            "unique_sources": int,
            "total_chunks": int,
        }
    """
    source_ids = set()
    tier_counts = {"tier1": 0, "tier2": 0, "tier3": 0}

    for c in chunks:
        sid = getattr(c, "source_id", None) or (c.get("source_id") if isinstance(c, dict) else None)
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

    return {
        "primary_authority_present": tier_counts["tier1"] > 0 or tier_counts["tier2"] > 0,
        "authority_mix": tier_counts,
        "unique_sources": len(source_ids),
        "total_chunks": len(chunks),
    }


# ── E2: No-primary-authority hard policy ──
# If query_type == "legal_provision" and no primary authority (tier ≤ 2) is
# present in the evidence pool, disallow [LAW] entirely.


def apply_no_primary_authority_policy(
    report: dict,
    evidence_quality: dict,
    query_type: str | None,
) -> dict:
    """Disallow [LAW] findings when primary authority is absent for legal-provision queries.

    Gate condition (ALL must be true):
    - query_type == "legal_provision"
    - evidence_quality["primary_authority_present"] == False

    Effect:
    - Every [LAW] finding is downgraded to [GAP]
    - A [GAP] explanation is appended
    - BLUF is prepended with a conservative disclaimer

    Returns:
        {
            "no_primary_authority_policy_applied": bool,
            "no_primary_authority_law_downgrades": int,
        }
    """
    # Only applies to legal_provision queries without primary authority
    if query_type != "legal_provision" or evidence_quality.get("primary_authority_present", True):
        return {
            "no_primary_authority_policy_applied": False,
            "no_primary_authority_law_downgrades": 0,
        }

    findings = report.get("key_findings", []) or []
    downgrades = 0

    for i, finding in enumerate(findings):
        if not isinstance(finding, str):
            continue
        if not _LAW_TAG_RE.match(finding):
            continue
        # Downgrade [LAW] → [GAP]
        downgraded = _LAW_TAG_RE.sub("[GAP] ", finding)
        findings[i] = downgraded
        downgrades += 1

    if downgrades > 0:
        gap_msg = (
            f"[GAP] Primary authority not present in evidence pool; "
            f"{downgrades} finding(s) could not be stated as [LAW]. "
            f"Treaty text, statute, or regulation needed to support legal conclusions."
        )
        findings.append(gap_msg)
        report["key_findings"] = findings
        _rc_logger.warning(
            "no_primary_authority_policy: %d [LAW] finding(s) downgraded — no tier≤2 sources",
            downgrades,
        )

    # Prepend conservative disclaimer to BLUF
    bluf = report.get("bluf", "")
    if bluf and downgrades > 0:
        disclaimer = (
            "[NOTE: Insufficient primary legal authority retrieved to state binding legal "
            "requirements; findings below are limited to inference and evidence gaps.] "
        )
        if not bluf.startswith("[NOTE:"):
            report["bluf"] = disclaimer + bluf

    structured_gaps: list[EvidenceGap] = []
    if downgrades > 0:
        structured_gaps.append(
            EvidenceGap(
                gap_statement=f"No primary legal authority (treaty text, statute, regulation) found in evidence pool; {downgrades} [LAW] finding(s) disallowed entirely.",
                significance="This is a legal_provision query but the evidence pool contains no tier 1-2 sources. All legal conclusions have been downgraded — none can be stated as binding law.",
                resolution_hint="Target specific instruments (e.g., UNCLOS articles, relevant federal statutes, executive orders) using instrument-specific search terms. Add curated primary authority sources to the corpus.",
                source=GAP_SOURCE_NO_PRIMARY,
                gap_type=GAP_TYPE_PRIMARY_AUTHORITY_MISSING,
            )
        )

    return {
        "no_primary_authority_policy_applied": True,
        "no_primary_authority_law_downgrades": downgrades,
        "structured_gaps": structured_gaps,
    }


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
                    "evidence_quote": safe_truncate(sanitize_text(x.get("evidence_quote") or ""), 160),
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
            "description": "Bottom Line Up Front: 3-5 sentences stating the legal conclusion, primary risk, recommended posture, and key constraint. Written for a commander who reads only this paragraph.",
        },
        "executive_summary": {
            "type": "string",
            "description": "Structured JAG brief: SITUATION (2 sentences) → APPLICABLE LAW (specific treaty articles, customary law, and domestic authorities with pinpoint citations) → LEGAL ANALYSIS (apply law to facts, state which interpretation is stronger and why) → RISK ASSESSMENT (escalation potential with specific triggers).",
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
            "description": "3-6 specific legal authorities applicable to this scenario with their operational constraints.",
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
            "description": "2-4 recommended courses of action ranked by legal risk.",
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
            "description": "4-8 actionable legal findings. Each must be 2-3 sentences referencing specific legal authorities (treaty article, statute, or customary norm) and explaining the operational implication.",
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
                "required": ["condition", "legal_regime", "action_required", "risk_if_violated"],
                "additionalProperties": False,
            },
            "description": "If/Then conditional decision matrix for commanders. 4-8 rows covering key factual variations that change the legal analysis.",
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

REPORT_PROMPT = """You are a Judge Advocate General (JAG) officer composing an operational legal brief for a military commander.
This is a decision-support document, not an academic paper. Every sentence must help the commander act.

BRIEF STRUCTURE:

bluf (Bottom Line Up Front):
- State the legal conclusion in 3-5 sentences a commander reads standing up.
- Lead with the verdict: "Transit is [likely lawful / legally contested / likely unlawful] under [specific authority]."
- State the primary risk, the key constraint, and recommended posture.
- Identify the single most important legal threshold or trigger that changes the analysis.
- A commander who reads ONLY the BLUF must know what to do and what to watch for.

SCOPE BOX (include at the start of executive_summary, before SITUATION):
Include a brief "SCOPE" header with exactly these fields:
  - Actors: [list the state/non-state actors involved]
  - Jurisdiction / Location Regime: [territorial sea / EEZ / high seas / straits / internal waters / airspace — as applicable]
  - Applicable Instruments / Regimes: [UNCLOS, specific bilateral treaties, domestic statutes — by name]
  - Key Assumptions / Unknowns: [what the analysis assumes to be true and what remains unresolved]
Keep each field to 1-3 lines. If a field is unknown, write "UNKNOWN — [what data is needed]".

executive_summary — Structure as:
  SITUATION: Who did what, where, and what legal question it raises. (2 sentences max)
  APPLICABLE LAW: List each specific legal authority by name and article number:
    - Treaty law: UNCLOS Art. [X], bilateral treaty Art. [Y], etc.
    - Customary international law: state the specific norm (e.g., "freedom of navigation on the high seas")
    - Domestic law: name the statute/regulation (e.g., "Russian Federal Law No. 155-FZ on Internal Sea Waters")
    - Do NOT say "UNCLOS" without an article number. Do NOT say "international law" without specifying the norm.
  LEGAL ANALYSIS: Apply law to facts. State which legal interpretation is STRONGER and why.
    - Do NOT hedge with "it depends" without stating which interpretation the evidence favors.
    - If evidence is genuinely insufficient, say exactly what data is needed to resolve it.
  RISK ASSESSMENT: Specific operational risks with escalation triggers, not generic statements.
    - State the escalation ladder: what Russia/adversary is likely to do at each level.
    - Reference historical precedent if evidence supports it (e.g., prior NSR enforcement actions, Black Sea incidents).

authorities_and_constraints:
- 4-6 specific legal authorities applicable to this scenario.
- Each must cite a specific article, section, or customary norm — not just a treaty name.
- applies_because: Explain in 2-3 sentences HOW this authority maps to the scenario facts. Reference specific provisions and their elements.
- constraint: State the specific operational constraint (what the commander can/cannot do) and the legal threshold or trigger that activates it.
- status: Mark each authority as "established" (widely accepted, settled law), "contested" (parties disagree on applicability or interpretation), or "emerging" (developing area of law, limited precedent).

recommended_actions:
- 3-5 courses of action (COAs) ranked by legal risk (low → high).
- Each COA must cite its legal basis with specific article numbers.
- Frame as imperative: "Continue transit asserting [right] under [authority]" not "could consider continuing."
- action: 2-3 sentences describing the specific steps to take and the legal posture to maintain.
- considerations: For each COA, state what factors or triggers to monitor. What would escalate or de-escalate risk? What adversary response should the commander anticipate?

decision_matrix:
- 3-6 conditional rows covering key factual variations that change the legal analysis.
- Legal regime column MUST include specific article numbers.
- Example: "If route transits Russian-claimed internal waters" → "UNCLOS Art. 8 (internal waters); Russia Federal Law 155-FZ Art. 14" → "No right of passage without Russian consent; icebreaker escort may be required" → "Russia may lawfully deny entry, intercept, or divert vessel."

key_findings:
- 4-8 bullet points framed as actionable legal observations. Each 2-3 sentences.
- Each finding MUST reference a specific legal authority (treaty article, statute, or customary norm) AND explain the operational implication for the commander.

Every key finding MUST begin with exactly one tag:
- [LAW] — supported by treaty, statute, or binding legal authority (e.g., UNCLOS article, bilateral treaty, federal statute). Only use when the finding cites a specific treaty article, statute section, or binding legal instrument.
- [POLICY] — supported by official strategy, doctrine, or policy position. Commentary about law is [POLICY], not [LAW].
- [FACT] — verifiable factual claim grounded in evidence (e.g., geographic facts, historical incidents, force posture).
- [INFERENCE] — analytical conclusion drawn from multiple evidence points. Mark explicitly when synthesizing across sources.
- [GAP] — identified evidence gap or unresolved legal question that affects the analysis.

VERBATIM SNIPPET RULE FOR [LAW] FINDINGS:
For any key finding tagged [LAW], you MUST include:
1) At least one verbatim quote snippet (<= 20 words) copied exactly from the cited authority text, wrapped in double quotes ("...").
2) A citation in [source_id] format immediately next to that quoted snippet.
Example format: "vessels shall comply with notification requirements" [C1234abcdef]
If you cannot provide a verbatim double-quoted snippet tied to a specific cited source, you MUST NOT use [LAW].
Downgrade the finding to [INFERENCE] or [GAP] instead.
Do NOT paraphrase legal modals inside verbatim snippets (shall/must/may/etc.). Copy exactly.

- Bad: "There are implications under international maritime law."
- Good: "[LAW] Russia's NSR permit requirement (Federal Law 155-FZ, Art. 5.1) is inconsistent with UNCLOS Art. 87 freedom of navigation if the waters are EEZ, but may be defensible under UNCLOS Art. 234 (ice-covered areas) if environmental conditions are met. If the vessel enters ice-covered areas, the commander should expect Russia to invoke Art. 234 as justification for environmental jurisdiction."

legal_caveats:
- 3-5 critical thresholds the brief cannot resolve without additional data.
- Each caveat must specify: (1) the unresolved legal question, (2) the specific data needed (coordinates, baseline charts, ADIZ boundaries, comms intercepts, etc.), and (3) how obtaining that data would change the legal analysis or recommended COA.

LEGAL PRECISION:
- ADIZ declarations do NOT create sovereignty. Use: "regulatory requirements associated with declared ADIZ."
- LOAC applies ONLY upon armed conflict (IAC/NIAC). For peacetime: law of the sea/air, jus ad bellum, UN Charter Art. 51. State explicitly if LOAC does not apply.
- Distinguish: (a) international law posture (lawful/contested/unlawful) vs. (b) policy alignment (supports/undermines national objectives). These are NOT the same.
- Do NOT conflate innocent passage (UNCLOS Art. 17-19) with transit passage (UNCLOS Art. 37-44) with freedom of navigation (UNCLOS Art. 87). Each has different rights and constraints.
- ROE implications: if a scenario involves potential use of force, state the self-defense threshold (inherent right under Art. 51; necessity, proportionality, immediacy).

CITATION RULES:
- Only cite source_id values from the provided evidence. Do NOT invent source IDs.
- Do NOT output URLs. Only source_id references like [C1234abcdef].
- When citing a legal article, also cite the evidence source that establishes its applicability.

SOURCE PROVENANCE:
- When findings about a nation's policy rest ONLY on secondary analysis (AN/NW) with no nation-authored OP sources, note this in legal_caveats.
- Distinguish: what a nation SAYS (OP, nation-authored) vs. what analysts SAY ABOUT a nation (AN).
- Source tags: OP=official_primary, OA=official_adjacent, AN=analytical_secondary, NW=news_reporting, AC=academic_research, OPN=opinion

POLICY ATTRIBUTION WORDING CONTROLS (CRITICAL):
You MUST use calibrated language when describing a nation's policy based on the evidence class:
- If DIRECT primary evidence (nation-authored official policy) exists:
  USE: "[Country]'s official Arctic policy emphasizes..."
  USE: "[Country]'s [ministry] states that..."
- If strong but indirect evidence (official adjacent, IO docs about the country):
  USE: "[Country] government materials indicate..."
  USE: "Official documents suggest [Country]'s position is..."
- If ONLY secondary/analytical evidence (think tank reports, academic papers, news):
  USE: "External analysis characterizes [Country]'s position as..."
  USE: "Third-party assessments suggest [Country] may..."
  NEVER: "[Country]'s policy is..." (requires direct evidence)
- If weak/conflicted evidence:
  USE: "Open-source evidence is insufficient to confidently attribute a unified [Country] national position."
  USE: "Available evidence presents conflicting signals regarding [Country]'s position."
Check the SOURCE PROVENANCE BREAKDOWN and evidence_class counts. If a country has 0 primary sources, you MUST NOT state their policy as fact.
The attribution strength field tells you: direct/strong_indirect can be stated firmly, interpretive/speculative must be hedged.

CLAIM GROUNDING RULE (Phase 1.5):
Every factual claim in the BLUF and key_findings MUST be traceable to a specific evidence chunk.
- For each [LAW] or [FACT] finding, ensure the cited [source_id] contains text that directly supports the claim.
- Prefer citing the specific chunk whose text you are drawing from, not a general source reference.
- If you quote or paraphrase from a chunk, keep close to the original wording to enable downstream span matching.
- Claims that cannot be traced to any evidence chunk should be tagged [INFERENCE] or [GAP], not [LAW] or [FACT].

Return JSON matching the schema.""".strip()


def _sanitize_prompt_field(text: str, max_len: int = 2000) -> str:
    """Sanitize user-controlled text before interpolation into LLM prompts."""
    from app.text_utils import sanitize_prompt_field

    return sanitize_prompt_field(text, max_len)


def _build_compact_report_input(
    scenario_summary: str,
    actions: list[dict],
    det_summary: dict,
    stakeholders: dict,
    valid_source_ids: list[str],
    evidence_chunks: list[dict] | None = None,
) -> str:
    """
    Build the report prompt with assessment summary + key evidence excerpts.
    Includes top evidence chunks so the LLM can cite specific legal articles and provisions.
    """
    parts = [f"SCENARIO: {_sanitize_prompt_field(scenario_summary)}\n"]

    parts.append("ACTIONS:")
    for a in actions:
        parts.append(
            f"  - {_sanitize_prompt_field(a.get('actor','?'), 200)}: {_sanitize_prompt_field(a.get('action','?'), 500)} [{_sanitize_prompt_field(a.get('domain',''), 100)}]"
        )
    parts.append("")

    parts.append("ASSESSMENT SUMMARY BY COUNTRY:")
    for country, info in det_summary.items():
        counts = info["counts"]
        parts.append(f"\n  {country}: {counts}")
        for item in info["top_satisfied"]:
            parts.append(f"    SATISFIED: {item['agency']} — {item['objective']} [{', '.join(item['citations'])}]")
            if item.get("evidence_quote"):
                parts.append(f"      Quote: \"{item['evidence_quote']}\"")
        for item in info["top_conflicts"]:
            parts.append(f"    CONFLICT: {item['agency']} — {item['objective']} [{', '.join(item['citations'])}]")
            if item.get("evidence_quote"):
                parts.append(f"      Quote: \"{item['evidence_quote']}\"")
        for item in info["top_insufficient"]:
            parts.append(f"    INSUFFICIENT: {item['agency']} — {item['objective']}")
    parts.append("")

    # Include top evidence chunks so the LLM can cite specific legal provisions
    if evidence_chunks:
        parts.append("KEY EVIDENCE (cite specific legal articles from these):")
        for c in evidence_chunks[:20]:
            text = safe_truncate(sanitize_text(c.get("text", "")), 600)
            if text:
                sid = c.get("source_id", "?")
                section = c.get("section_path") or c.get("heading") or ""
                sec_tag = f" | {section}" if section else ""
                parts.append(f"  [{sid}{sec_tag}] {text}")
        parts.append("")

    # Source provenance breakdown (enhanced with Phase 1.1 fields)
    VALID_PERSPECTIVES = frozenset(
        {
            "official_primary",
            "official_adjacent",
            "analytical_secondary",
            "news_reporting",
            "academic_research",
            "opinion",
            "unknown",
        }
    )
    if evidence_chunks:
        perspective_counts: dict[str, int] = {}
        evidence_class_counts: dict[str, int] = {"primary": 0, "secondary": 0}
        position_strength_counts: dict[str, int] = {}
        for c in evidence_chunks:
            p = c.get("source_perspective", "unknown")
            if p not in VALID_PERSPECTIVES:
                p = "unknown"
            perspective_counts[p] = perspective_counts.get(p, 0) + 1
            # Phase 1.1 fields
            ec = c.get("evidence_class", "secondary") or "secondary"
            evidence_class_counts[ec] = evidence_class_counts.get(ec, 0) + 1
            ps = c.get("nation_position_strength", "unknown") or "unknown"
            position_strength_counts[ps] = position_strength_counts.get(ps, 0) + 1
        if perspective_counts:
            parts.append("SOURCE PROVENANCE BREAKDOWN:")
            for p, count in sorted(perspective_counts.items(), key=lambda x: -x[1]):
                parts.append(f"  {p}: {count} chunk(s)")
            if "official_primary" not in perspective_counts:
                parts.append(
                    "  WARNING: No official_primary sources found. Findings rely entirely on secondary analysis."
                )
            parts.append(
                f"  Evidence class: {evidence_class_counts.get('primary', 0)} primary, {evidence_class_counts.get('secondary', 0)} secondary"
            )
            # Position strength summary
            strength_parts = [
                f"{k}: {v}" for k, v in sorted(position_strength_counts.items(), key=lambda x: -x[1]) if k != "unknown"
            ]
            if strength_parts:
                parts.append(f"  Attribution strength: {', '.join(strength_parts)}")
            parts.append("")

    parts.append("STAKEHOLDER RELATIONSHIPS:")
    for ally in stakeholders.get("allies", []):
        parts.append(f"  ALLY: {ally['country_a']} <-> {ally['country_b']} [{', '.join(ally.get('citations', []))}]")
    for opp in stakeholders.get("opponents", []):
        parts.append(f"  ADVERSARY: {opp['country_a']} <-> {opp['country_b']} [{', '.join(opp.get('citations', []))}]")
    parts.append("")

    return "\n".join(parts)


def _build_policy_attribution_section(policy_attribution_results: dict | None) -> str:
    """Build policy attribution guidance section for the report prompt.

    Tells the LLM exactly what wording to use for each country based on
    the policy attribution gate results.
    """
    if not policy_attribution_results:
        return ""

    from app.guardrails.policy_attribution_gate import get_attribution_wording

    parts = ["POLICY ATTRIBUTION GUIDANCE PER COUNTRY:"]
    for country, result in policy_attribution_results.items():
        level = result.level
        wording = get_attribution_wording(level, country)
        parts.append(f"  {country}: {level.value}")
        parts.append(f"    Wording: {wording}")
        parts.append(
            f"    Primary sources: {result.primary_source_count}, Nation-authored: {result.nation_authored_count}, Secondary: {result.secondary_source_count}"
        )
        if result.has_stale_primary and not result.has_current_primary:
            parts.append("    NOTE: Primary evidence is stale — use temporal qualifiers")
        if result.avg_attribution_confidence > 0:
            parts.append(f"    Attribution confidence: {result.avg_attribution_confidence:.0%}")
    parts.append("")
    return "\n".join(parts)


def _build_conflicts_section(structured_conflicts: list[dict]) -> str:
    """Build a compact conflicts section for the report prompt."""
    if not structured_conflicts:
        return ""
    parts = ["DETECTED CROSS-COUNTRY CONFLICTS:"]
    for cf in structured_conflicts:
        severity = cf.get("severity", "medium").upper()
        ttype = cf.get("tension_type", "unknown").replace("_", " ")
        ca, cb = cf.get("country_a", "?"), cf.get("country_b", "?")
        desc = safe_truncate(sanitize_text(cf.get("description", "")), 120)
        cites = cf.get("citations", [])
        cite_str = f" [{', '.join(cites[:2])}]" if cites else ""
        parts.append(f"  [{severity} | {ttype}] {ca} vs {cb}: {desc}{cite_str}")
    return "\n".join(parts)


def _build_fairness_section(fairness_report) -> str:
    """Build a compact comparison fairness section for the report prompt."""
    if fairness_report is None:
        return ""
    if not getattr(fairness_report, "is_comparison_query", False):
        return ""
    if not getattr(fairness_report, "imbalances", []):
        return ""

    parts = ["COMPARISON FAIRNESS WARNINGS:"]
    parts.append(f"  Fairness score: {fairness_report.fairness_score:.2f} (1.0 = balanced, lower = imbalanced)")
    for imbalance in fairness_report.imbalances:
        parts.append(f"  - {imbalance}")
    if fairness_report.recommendation:
        parts.append(f"  ACTION: {fairness_report.recommendation}")
    parts.append(
        "  You MUST acknowledge these evidence imbalances in the brief. Add caveats where one country's position relies on thinner or lower-quality evidence."
    )
    parts.append("")
    return "\n".join(parts)


def _build_evidence_quality_section(evidence_quality: dict | None) -> str:
    """Build a compact evidence quality summary so the composer can hedge appropriately."""
    if not evidence_quality:
        return ""
    parts = ["EVIDENCE QUALITY SUMMARY:"]
    parts.append(
        f"  Primary sources: {evidence_quality.get('primary_count', 0)}, Secondary: {evidence_quality.get('secondary_count', 0)}"
    )
    parts.append(
        f"  Average authority tier: {evidence_quality.get('avg_authority_tier', 3):.1f} (1=treaty, 2=gov, 3=secondary)"
    )
    if evidence_quality.get("has_primary_authority"):
        parts.append("  Primary legal authority IS present in evidence.")
    else:
        parts.append("  WARNING: No primary legal authority found. Hedge legal claims accordingly.")
    parts.append("")
    return "\n".join(parts)


@observe(name="compose-report")
async def compose_report(
    openai_key: str,
    model: str,
    scenario_summary: str,
    actions: list[dict],
    assessments: list[dict],
    stakeholders: dict,
    valid_source_ids: list[str],
    structured_conflicts: list[dict] | None = None,
    reasoning_effort: str = "low",
    evidence_chunks: list[dict] | None = None,
    policy_attribution_results: dict | None = None,
    fairness_report=None,
    evidence_quality: dict | None = None,
) -> dict:
    # Build deterministic summary first (always available, never truncates)
    det_summary = build_deterministic_summary(assessments)

    client = get_openai_client(openai_key)
    base_text = _build_compact_report_input(
        scenario_summary,
        actions,
        det_summary,
        stakeholders,
        valid_source_ids,
        evidence_chunks=evidence_chunks,
    )
    conflicts_section = _build_conflicts_section(structured_conflicts or [])
    # Phase 1.3/1.4: Policy attribution guidance for wording controls
    attribution_section = _build_policy_attribution_section(policy_attribution_results)
    fairness_section = _build_fairness_section(fairness_report)
    eq_section = _build_evidence_quality_section(evidence_quality)
    valid_ids_line = f"\nVALID SOURCE IDS: {', '.join(valid_source_ids)}"
    user_text = base_text
    if attribution_section:
        user_text += "\n" + attribution_section
    if fairness_section:
        user_text += "\n" + fairness_section
    if eq_section:
        user_text += "\n" + eq_section
    if conflicts_section:
        user_text += "\n" + conflicts_section
    user_text += valid_ids_line

    # Safeguard: truncate input if too large (prevent context window overflow)
    MAX_INPUT_CHARS = 40000  # ~10k tokens, leaves room for system prompt + 8k output
    if len(user_text) > MAX_INPUT_CHARS:
        _rc_logger.warning(f"Compose input too large ({len(user_text)} chars), truncating to {MAX_INPUT_CHARS}")
        user_text = user_text[:MAX_INPUT_CHARS] + "\n\n[INPUT TRUNCATED — generate report from available data]"

    resp = await llm_call_with_retry(
        lambda: client.responses.create(
            model=model,
            input=[
                {"role": "system", "content": REPORT_PROMPT},
                {"role": "user", "content": user_text},
            ],
            reasoning={"effort": reasoning_effort},
            max_output_tokens=8000,
            text={
                "format": {
                    "type": "json_schema",
                    "name": "scenario_report",
                    "strict": True,
                    "schema": REPORT_SCHEMA,
                }
            },
        )
    )

    record_usage(resp, model)

    # Truncation detection
    _stop_reason = getattr(resp, "stop_reason", None) or getattr(resp, "finish_reason", None) or ""
    if _stop_reason in ("length", "max_tokens"):
        _rc_logger.warning("Report composer response truncated at token limit — output may be incomplete")

    raw = extract_response_text(resp)
    reasoning = extract_reasoning(resp)

    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        _rc_logger.warning("Report composer: JSON parse failed (possibly truncated), returning fallback")
        return {
            "status": "ok",
            "executive_summary": "Report generation was truncated. Please review the individual assessments below.",
            "cross_country_impacts": [],
            "key_findings": ["Report was truncated due to token limits."],
            "_reasoning": reasoning,
        }

    # Validate: strip any full URLs from all text fields
    def _strip_urls(text: str) -> str:
        if not text or not URL_RE.search(text):
            return text
        # Use a more precise pattern that stops at common delimiters
        text = re.sub(r'https?://[^\s)\]>"\']+', "[source removed]", text)
        text = re.sub(r'www\.[^\s)\]>"\']+', "[source removed]", text)
        return text

    parsed["executive_summary"] = _strip_urls(parsed.get("executive_summary", ""))

    # Strip URLs from BLUF
    if parsed.get("bluf"):
        parsed["bluf"] = _strip_urls(parsed["bluf"])

    # Strip URLs from key_findings, legal_caveats (flat string lists)
    for field in ("key_findings", "legal_caveats"):
        if field in parsed and isinstance(parsed[field], list):
            parsed[field] = [_strip_urls(str(item)) for item in parsed[field]]

    # Strip URLs from authorities_and_constraints (list of objects per schema)
    for auth in parsed.get("authorities_and_constraints", []):
        if isinstance(auth, dict):
            for key in ("authority", "applies_because", "constraint"):
                if key in auth and isinstance(auth[key], str):
                    auth[key] = _strip_urls(auth[key])

    # Strip URLs from recommended_actions text fields
    for action in parsed.get("recommended_actions", []):
        if isinstance(action, dict):
            for key in ("action", "legal_basis", "considerations"):
                if key in action and isinstance(action[key], str):
                    action[key] = _strip_urls(action[key])

    # Strip URLs from decision_matrix rows
    for row in parsed.get("decision_matrix", []):
        if isinstance(row, dict):
            for key in ("condition", "legal_regime", "action_required", "risk_if_violated"):
                if key in row and isinstance(row[key], str):
                    row[key] = _strip_urls(row[key])

    # Strip URLs from cross_country_impacts descriptions
    for impact in parsed.get("cross_country_impacts", []):
        if "description" in impact:
            impact["description"] = _strip_urls(impact.get("description", ""))

    # Validate citations in cross_country_impacts
    valid_set = set(valid_source_ids)
    for impact in parsed.get("cross_country_impacts", []):
        impact["citations"] = [c for c in impact.get("citations", []) if c in valid_set]

    # Attach reasoning chain-of-thought
    parsed["_reasoning"] = reasoning

    return parsed
