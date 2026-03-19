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


# Validation functions + shared schema moved to report_validator.py
from app.llm.report_validator import (  # noqa: F401
    split_bluf_sentences,
    check_law_tag_compliance,
    verify_snippet_provenance,
    verify_law_authority_tier,
    compute_evidence_quality,
    apply_no_primary_authority_policy,
    gate_recommendation_evidence,
    validate_support_map,
    repair_bluf,
    validate_authorities_source_discipline,
    build_deterministic_summary,
    _rc_logger,
    _normalize_for_matching,
    REPORT_SCHEMA,
    REPORT_PROMPT,
)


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
    # Top-tier (official_primary) chunks get more text to enable verbatim [LAW] snippets
    if evidence_chunks:
        parts.append("KEY EVIDENCE (cite using [source_id/chunk_id] format):")
        for c in evidence_chunks[:20]:
            persp = c.get("source_perspective", "unknown")
            # Give official_primary chunks more context for verbatim snippet extraction
            trunc_limit = 1000 if persp == "official_primary" else 600
            text = safe_truncate(sanitize_text(c.get("text", "")), trunc_limit)
            if text:
                sid = c.get("source_id", "?")
                cid = c.get("chunk_id", "")
                section = c.get("section_path") or c.get("heading") or ""
                sec_tag = f" | {section}" if section else ""
                if cid:
                    parts.append(f"  [{sid}/{cid}{sec_tag}] {text}")
                else:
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

    # Surface underrepresented countries so the composer doesn't assume
    # knowledge of their positions when making recommendations
    _underrep = evidence_quality.get("underrepresented_countries", [])
    _thin = evidence_quality.get("thin_countries", [])
    if _underrep:
        parts.append(
            f"  COVERAGE GAP: The following countries have NO policy objectives in the evidence: {', '.join(_underrep)}. "
            f"Do NOT recommend actions that assume knowledge of their legal position or likely response. "
            f"Recommend fact-gathering for these countries first."
        )
    if _thin:
        _thin_names = [t["country"] for t in _thin if isinstance(t, dict)]
        if _thin_names:
            parts.append(
                f"  THIN COVERAGE: {', '.join(_thin_names)} have very few objectives relative to other countries. "
                f"Hedge claims about these countries' positions."
            )

    parts.append("")
    return "\n".join(parts)


def _build_evidence_first_input(
    scenario_summary: str,
    actions: list[dict],
    det_summary: dict,
    stakeholders: dict,
    valid_source_ids: list[str],
    evidence_bundle,  # EvidenceBundle
    evidence_pack=None,  # EvidencePack — for provenance-verified quote extraction
) -> str:
    """Build composer input from pre-grounded evidence assertions.

    Replaces _build_compact_report_input() when evidence_bundle is provided.
    The LLM receives pre-validated assertions instead of raw chunks.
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
        for item in info["top_conflicts"]:
            parts.append(f"    CONFLICT: {item['agency']} — {item['objective']} [{', '.join(item['citations'])}]")
    parts.append("")

    # Core: evidence assertions (the composer's primary input)
    # Recompute labels before feeding to composer
    evidence_bundle.recompute_all_labels()

    # ── Group assertions by eligibility tier ──
    law_assertions = [ea for ea in evidence_bundle.assertions if "LAW" in ea.eligible_labels]
    policy_assertions = [
        ea for ea in evidence_bundle.assertions if "POLICY" in ea.eligible_labels and "LAW" not in ea.eligible_labels
    ]
    other_assertions = [
        ea
        for ea in evidence_bundle.assertions
        if "LAW" not in ea.eligible_labels and "POLICY" not in ea.eligible_labels
    ]

    def _format_assertion(ea, *, show_law_detail: bool = False) -> list[str]:
        """Format a single assertion for the composer prompt."""
        labels_str = ", ".join(f"{lab}-eligible" for lab in ea.eligible_labels[:3])
        lines = [
            f"[{ea.assertion_id}] ({labels_str}, {ea.best_authority_sub_tier}, {ea.support_type}, conf={ea.confidence:.2f})"
        ]
        lines.append(f'  "{safe_truncate(ea.assertion_text, 300)}"')
        source_ids = sorted({s["source_id"] for s in ea.evidence_spans})
        lines.append(f"  Sources: {', '.join(f'[{sid}]' for sid in source_ids)}")
        lines.append(f"  Mode: {ea.assertion_mode} | Topic: {ea.topic_cluster}")
        if show_law_detail:
            # Surface whether exact wording matters (quoted_proposition = yes)
            wording_note = (
                "exact wording matters" if ea.assertion_mode == "quoted_proposition" else "paraphrase sufficient"
            )
            lines.append(f"  LAW note: binding authority (tier {ea.best_authority_sub_tier}), {wording_note}")
        if ea.reasoning_note:
            lines.append(f"  Reasoning: {ea.reasoning_note}")
        lines.append("")
        return lines

    # LAW-ELIGIBLE section first (most prominent)
    if law_assertions:
        parts.append(
            f"LAW-ELIGIBLE ASSERTIONS ({len(law_assertions)} — these support [LAW] findings when directly answering the legal issue):\n"
        )
        for ea in law_assertions:
            parts.extend(_format_assertion(ea, show_law_detail=True))

    # POLICY-ELIGIBLE section
    if policy_assertions:
        parts.append(f"POLICY-ELIGIBLE ASSERTIONS ({len(policy_assertions)} — these support [POLICY] findings):\n")
        for ea in policy_assertions:
            parts.extend(_format_assertion(ea))

    # OTHER SUPPORTED ASSERTIONS
    if other_assertions:
        parts.append(f"OTHER SUPPORTED ASSERTIONS ({len(other_assertions)} — support [FACT], [INFERENCE], or [GAP]):\n")
        for ea in other_assertions:
            parts.extend(_format_assertion(ea))

    # ── LAW CANDIDATES summary block ──
    # Precomputed shortlist of the strongest LAW-eligible assertions for quick model reference
    if law_assertions:
        law_candidates = sorted(law_assertions, key=lambda a: -a.confidence)[:8]
        parts.append(
            "LAW CANDIDATES (top LAW-eligible assertions — use [LAW] when these directly answer the legal issue):"
        )
        for ea in law_candidates:
            source_ids = sorted({s["source_id"] for s in ea.evidence_spans})
            wording = "exact wording" if ea.assertion_mode == "quoted_proposition" else "paraphrase OK"
            parts.append(
                f"  [{ea.assertion_id}] conf={ea.confidence:.2f} | {wording} | sources={', '.join(f'[{sid}]' for sid in source_ids)}"
            )
            parts.append(f"    → {safe_truncate(ea.assertion_text, 200)}")
        parts.append("")

    if evidence_bundle.gap_topics:
        parts.append("GAP TOPICS (emit [GAP] findings for these):")
        for gt in evidence_bundle.gap_topics:
            parts.append(f"  - {gt}")
        parts.append("")

    parts.append("STAKEHOLDER RELATIONSHIPS:")
    for ally in stakeholders.get("allies", []):
        parts.append(f"  ALLY: {ally['country_a']} <-> {ally['country_b']} [{', '.join(ally.get('citations', []))}]")
    for opp in stakeholders.get("opponents", []):
        parts.append(f"  ADVERSARY: {opp['country_a']} <-> {opp['country_b']} [{', '.join(opp.get('citations', []))}]")
    parts.append("")

    # ── BLUF candidates: top 2-3 assertions for BLUF derivation ──
    bluf_candidates = []
    for ea in sorted(evidence_bundle.assertions, key=lambda a: -a.confidence):
        if len(bluf_candidates) >= 3:
            break
        # Prefer LAW/POLICY eligible, exclude GAP-only
        if not ea.eligible_labels or ea.eligible_labels == ["GAP"]:
            continue
        has_law_policy = "LAW" in ea.eligible_labels or "POLICY" in ea.eligible_labels
        if has_law_policy or (not bluf_candidates):  # always include at least one
            bluf_candidates.append(ea)

    if bluf_candidates:
        parts.append("BLUF CANDIDATES (derive BLUF from these top assertions — summarize, do not copy):")
        for ea in bluf_candidates:
            labels = ", ".join(ea.eligible_labels[:3])
            parts.append(
                f"  [{ea.assertion_id}] ({labels}, conf={ea.confidence:.2f}) {safe_truncate(ea.assertion_text, 200)}"
            )
        parts.append("")

    # ── Approved quotes pool (provenance-verified verbatim snippets) ──
    try:
        from app.llm.evidence_synthesis import extract_approved_quotes

        approved_quotes = extract_approved_quotes(evidence_bundle, pack=evidence_pack)
        verified_quotes = [aq for aq in approved_quotes if aq.get("provenance_verified")]
        if verified_quotes:
            parts.append("═══ APPROVED VERBATIM QUOTES ═══")
            parts.append("CRITICAL: When writing a [LAW] finding, you MUST include a double-quoted")
            parts.append("verbatim snippet. Use ONLY the exact text below — copy it character-for-character.")
            parts.append("Do NOT rephrase, abbreviate, or reconstruct quotes from memory.")
            parts.append("If no approved quote fits your finding, paraphrase WITHOUT quotation marks.\n")
            for aq in verified_quotes:
                tier = aq.get("authority_sub_tier", "?")
                parts.append(f'  [{aq["source_id"]}] (tier {tier}): "{aq["quote_text"]}"')
            parts.append("")
        elif approved_quotes:
            # Unverified quotes — still surface but with warning
            parts.append("CANDIDATE QUOTES (not fully provenance-verified — prefer paraphrase):")
            for aq in approved_quotes[:6]:
                parts.append(f'  [{aq["source_id"]}]: "{safe_truncate(aq["quote_text"], 150)}"')
            parts.append("")
    except Exception:
        pass  # Graceful — no quotes is fine

    parts.append(f"VALID SOURCE IDS: {', '.join(valid_source_ids)}")
    return "\n".join(parts)


# ── V2 Schema: adds structured_findings alongside existing fields ──

REPORT_SCHEMA_V2 = {
    **REPORT_SCHEMA,
    "properties": {
        **REPORT_SCHEMA["properties"],
        # Override bluf: keep as rendered string for backward compat
        "bluf": REPORT_SCHEMA["properties"]["bluf"],
        # Canonical structured BLUF: array of max 3 sentences
        "bluf_sentences": {
            "type": "array",
            "items": {"type": "string"},
            "minItems": 1,
            "maxItems": 3,
            "description": "BLUF as exactly 1-3 separate sentences. Each sentence maps to a bluf_supports entry by index. The 'bluf' field should be these sentences joined with spaces.",
        },
        "structured_findings": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "claim_id": {"type": "string"},
                    "claim_text": {"type": "string"},
                    "claim_type": {
                        "type": "string",
                        "enum": ["law", "policy", "operational", "risk"],
                    },
                    "support_type": {
                        "type": "string",
                        "enum": ["direct", "partial", "inferred", "none"],
                    },
                    "authority_requirement": {
                        "type": "string",
                        "enum": ["binding_required", "official_required", "any_supported"],
                    },
                    "evidence_ids": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "assertion_ids (ea_0, ea_1, ...) that back this finding",
                    },
                    "draft_label": {
                        "type": "string",
                        "enum": ["LAW", "POLICY", "FACT", "INFERENCE", "GAP"],
                    },
                    "reasoning_note": {"type": "string"},
                },
                "required": [
                    "claim_id",
                    "claim_text",
                    "claim_type",
                    "support_type",
                    "authority_requirement",
                    "evidence_ids",
                    "draft_label",
                    "reasoning_note",
                ],
                "additionalProperties": False,
            },
            "minItems": 5,
            "description": "5-7 structured findings with evidence traceability. At least 5 required. Must cover LAW, POLICY, FACT, and GAP tags when evidence supports them.",
        },
        "support_map": {
            "type": "object",
            "properties": {
                "bluf_supports": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "sentence_index": {"type": "integer"},
                            "assertion_ids": {
                                "type": "array",
                                "items": {"type": "string"},
                            },
                        },
                        "required": ["sentence_index", "assertion_ids"],
                        "additionalProperties": False,
                    },
                    "description": "Map each BLUF sentence (by 0-based index) to the assertion_ids backing it.",
                },
                "finding_supports": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "claim_id": {"type": "string"},
                            "assertion_ids": {
                                "type": "array",
                                "items": {"type": "string"},
                            },
                        },
                        "required": ["claim_id", "assertion_ids"],
                        "additionalProperties": False,
                    },
                    "description": "Map each structured finding (by claim_id) to the assertion_ids backing it.",
                },
            },
            "required": ["bluf_supports", "finding_supports"],
            "additionalProperties": False,
            "description": "Traceability map linking BLUF sentences and findings to evidence assertion IDs.",
        },
    },
    "required": REPORT_SCHEMA["required"] + ["bluf_sentences", "structured_findings", "support_map"],
}

REPORT_PROMPT_V2 = (
    REPORT_PROMPT
    + """

EVIDENCE-FIRST COMPOSITION RULES:
You are receiving pre-validated EVIDENCE ASSERTIONS (ea_*), not raw chunks.

- Every key finding MUST reference ≥1 evidence assertion by ea_* ID.
- You MUST produce a "structured_findings" array with one entry per key finding.
- draft_label MUST respect the assertion's eligible_labels shown in parentheses:
  You CANNOT tag [LAW] unless ≥1 referenced assertion is LAW-eligible.
  You CANNOT tag [POLICY] unless ≥1 referenced assertion is POLICY-eligible.
- For [GAP] findings, reference GAP TOPICS (evidence_ids can be empty).
- Findings synthesizing across multiple assertions reference all relevant ea_* IDs.
- claim_type determines authority_requirement:
    law → "binding_required", policy → "official_required", operational/risk → "any_supported"

SUPPORT MAP:
Produce a "support_map" mapping each bluf_sentences entry (by 0-based index into the array)
and each finding (by claim_id) to the assertion_ids that back it. This is a hidden
traceability field — do not surface these IDs in prose.
- bluf_supports MUST have exactly one entry per bluf_sentences element (matching by index).
  If bluf_sentences has 3 items, bluf_supports MUST have entries for indices 0, 1, and 2.
- Every structured_finding claim_id must have an entry in finding_supports.
- assertion_ids in finding_supports should match the evidence_ids in the corresponding structured_finding.
- For [GAP] findings, assertion_ids may be empty.

CLAIM BUDGET (HARD LIMITS):
- BLUF: EXACTLY 1-3 sentences via the "bluf_sentences" array (maxItems: 3). Each maps to ≥1 assertion_id in support_map.
- Executive summary: Maximum 6 substantive claims.
- Key findings: One claim per finding.
- Every claim must trace to ≥1 assertion_id. If untraceable, cut it or tag [GAP].

BLUF STRUCTURE (CRITICAL):
- You MUST produce "bluf_sentences": an array of 1-3 sentences (strings).
- You MUST also produce "bluf": a single string that is these sentences joined with spaces.
- support_map.bluf_supports indexes into bluf_sentences by 0-based position.
- The bluf_sentences array length and bluf_supports length MUST match exactly.
- If you have 3 bluf_sentences, you MUST have 3 bluf_supports entries (indices 0, 1, 2).
- Do NOT exceed 3 sentences. Compress if needed.

BLUF GENERATION ORDER:
1. Generate key_findings and structured_findings FIRST.
2. Derive BLUF from the TOP 2-3 most strongly supported structured_findings
   (prefer those backed by BLUF CANDIDATES if provided).
3. BLUF summarizes structured findings ONLY. No new conclusions.
4. BLUF label strength cannot exceed the strongest draft_label among its supporting findings.
5. EXACTLY 1-3 sentences in bluf_sentences. No more.

QUOTE PROVENANCE POLICY (CRITICAL — violations cause automatic downgrade):
- The system WILL verify every double-quoted snippet against source text after composition.
  If a quoted snippet cannot be found in the cited source's text, the finding is
  automatically downgraded from [LAW] to [INFERENCE]. This is a hard post-processing check.
- THEREFORE: copy verbatim quotes ONLY from the APPROVED VERBATIM QUOTES section.
  Do NOT reconstruct, abbreviate, or rephrase quotes from memory or assertion text.
- If no approved quote fits your finding, paraphrase the legal proposition WITHOUT
  quotation marks and cite the source: e.g., Under UNCLOS, coastal states may ... [source_id].
- Paraphrase + citation is ALWAYS safe. Invented quotes ALWAYS fail provenance and
  trigger downgrade. When in doubt, paraphrase.
- Maximum 2 verbatim quotes per report. Each must be copied character-for-character
  from the APPROVED VERBATIM QUOTES pool.

TAG DISCIPLINE (overrides base rules for evidence-first path):
- [LAW]: Requires a binding legal instrument (treaty, statute, UNSC resolution) +
  ≥1 LAW-eligible assertion + [source_id] citation. A verbatim quote from the
  APPROVED QUOTES pool strengthens the finding but is NOT required — a paraphrase
  with [source_id] citation is sufficient for [LAW] when the claim is directly
  supported by a LAW-eligible assertion.
- [POLICY]: Official strategy, doctrine, or government statement. What a state DOES,
  not what law REQUIRES. Requires ≥1 POLICY-eligible assertion.
- [FACT]: Verifiable claim grounded in evidence. Not a legal conclusion or policy position.
- [INFERENCE]: Analytical reasoning across sources. Must be framed as analytical
  ("analysis suggests", "evidence indicates"), not as established fact.
- [GAP]: Insufficient or absent evidence. evidence_ids may be empty.
- ESCALATION FORBIDDEN: Never tag stronger than evidence supports.

WARRANTED [LAW] USAGE (IMPORTANT — do not avoid LAW out of excessive caution):
- When a finding states a legal rule, permission, prohibition, constraint, or
  jurisdictional conclusion AND it is directly supported by a LAW-eligible assertion,
  use [LAW]. Do not downgrade a supported legal proposition to [FACT] merely because
  you are being cautious.
- [LAW] is appropriate for: treaty provisions, statutory requirements, regulatory
  obligations, legal permissions, jurisdictional boundaries, and rights/duties under
  international or domestic law — when backed by LAW-eligible assertions.
- Prefer [LAW] over [FACT] when the claim IS a legal rule or legal constraint directly
  supported by a LAW-eligible assertion. [FACT] is for non-legal verifiable claims.
- If LAW-ELIGIBLE ASSERTIONS or LAW CANDIDATES are present and directly answer the
  legal issue in the scenario, at least one corresponding structured finding should
  normally be tagged [LAW] unless conflicting authority or insufficient specificity
  prevents it.

RECOMMENDED ACTIONS WORDING (CRITICAL):
- BANNED in recommended_actions: "is required to", "must", "shall",
  "the commander needs to", "the only viable course is",
  "the commander is expected to", "the commander cannot avoid".
- REQUIRED framing: "should consider", "is advised to", "could", "may wish to".
- The commander retains discretion — frame recommendations as options, not mandates.

AUTHORITIES SOURCE DISCIPLINE:
- authorities_and_constraints entries should cite only source_ids that are backed by
  LAW-eligible or POLICY-eligible assertions. Do not cite a source for legal authority
  if it only provides factual background in the evidence.
""".strip()
)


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
    evidence_bundle=None,  # EvidenceBundle | None — evidence-first path
    evidence_pack=None,  # EvidencePack | None — for provenance-verified quotes
) -> dict:
    # Build deterministic summary first (always available, never truncates)
    det_summary = build_deterministic_summary(assessments)

    client = get_openai_client(openai_key)

    # Choose path: evidence-first (V2) or classic
    use_evidence_first = evidence_bundle is not None
    if use_evidence_first:
        user_text = _build_evidence_first_input(
            scenario_summary,
            actions,
            det_summary,
            stakeholders,
            valid_source_ids,
            evidence_bundle,
            evidence_pack=evidence_pack,
        )
        prompt = REPORT_PROMPT_V2
        schema = REPORT_SCHEMA_V2
    else:
        user_text = _build_compact_report_input(
            scenario_summary,
            actions,
            det_summary,
            stakeholders,
            valid_source_ids,
            evidence_chunks=evidence_chunks,
        )
        prompt = REPORT_PROMPT
        schema = REPORT_SCHEMA

    conflicts_section = _build_conflicts_section(structured_conflicts or [])
    # Phase 1.3/1.4: Policy attribution guidance for wording controls
    attribution_section = _build_policy_attribution_section(policy_attribution_results)
    fairness_section = _build_fairness_section(fairness_report)
    eq_section = _build_evidence_quality_section(evidence_quality)
    if not use_evidence_first:
        user_text += f"\nVALID SOURCE IDS: {', '.join(valid_source_ids)}"
    if attribution_section:
        user_text += "\n" + attribution_section
    if fairness_section:
        user_text += "\n" + fairness_section
    if eq_section:
        user_text += "\n" + eq_section
    if conflicts_section:
        user_text += "\n" + conflicts_section

    # Safeguard: truncate input if too large (prevent context window overflow)
    MAX_INPUT_CHARS = 40000  # ~10k tokens, leaves room for system prompt + 8k output
    if len(user_text) > MAX_INPUT_CHARS:
        _rc_logger.warning(f"Compose input too large ({len(user_text)} chars), truncating to {MAX_INPUT_CHARS}")
        user_text = user_text[:MAX_INPUT_CHARS] + "\n\n[INPUT TRUNCATED — generate report from available data]"

    resp = await llm_call_with_retry(
        lambda: client.responses.create(
            model=model,
            input=[
                {"role": "system", "content": prompt},
                {"role": "user", "content": user_text},
            ],
            reasoning={"effort": reasoning_effort},
            max_output_tokens=8000,
            text={
                "format": {
                    "type": "json_schema",
                    "name": "scenario_report",
                    "strict": True,
                    "schema": schema,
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

    # ── Normalize bluf_sentences ↔ bluf ──
    # Canonical: bluf_sentences (array) is authoritative; bluf (string) is derived.
    if use_evidence_first and parsed.get("bluf_sentences"):
        # Ensure bluf_sentences is a list of strings, max 3
        bs = parsed["bluf_sentences"]
        if isinstance(bs, list):
            bs = [str(s).strip() for s in bs if str(s).strip()][:3]
            parsed["bluf_sentences"] = bs
            # Rebuild bluf from canonical array
            parsed["bluf"] = " ".join(bs)
    elif use_evidence_first and not parsed.get("bluf_sentences"):
        # Model didn't produce bluf_sentences — derive from bluf string
        parsed["bluf_sentences"] = split_bluf_sentences(parsed.get("bluf", ""))[:3]
        if parsed["bluf_sentences"]:
            parsed["bluf"] = " ".join(parsed["bluf_sentences"])

    # Strip URLs from BLUF
    if parsed.get("bluf"):
        parsed["bluf"] = _strip_urls(parsed["bluf"])
    # Also strip from bluf_sentences
    if parsed.get("bluf_sentences"):
        parsed["bluf_sentences"] = [_strip_urls(s) for s in parsed["bluf_sentences"]]

    # ── BLUF truncation / completeness guard ──
    # Detects incomplete BLUFs (truncated by token limit or model failure)
    # and rebuilds from executive_summary as fallback.
    _bluf = (parsed.get("bluf") or "").strip()
    _bluf_is_truncated = False
    if _bluf:
        _bluf_sentences = parsed.get("bluf_sentences") or split_bluf_sentences(_bluf)
        # Truncation signals: too short, missing terminal punctuation, or only 1 sentence
        if len(_bluf) < 80:
            _bluf_is_truncated = True
        elif not _bluf.rstrip()[-1] in ".!?":
            _bluf_is_truncated = True
        elif len(_bluf_sentences) < 2:
            _bluf_is_truncated = True
    elif not _bluf and use_evidence_first:
        # Empty BLUF on evidence-first path = truncation or generation failure
        _bluf_is_truncated = True

    if _bluf_is_truncated:
        _rc_logger.warning("BLUF truncation detected (len=%d), attempting rebuild from executive_summary", len(_bluf))
        _exec_summary = (parsed.get("executive_summary") or "").strip()
        if _exec_summary and len(_exec_summary) > len(_bluf):
            # Take first 3 sentences of executive_summary as BLUF fallback
            _fallback_sentences = split_bluf_sentences(_exec_summary)[:3]
            if len(_fallback_sentences) >= 2:
                parsed["bluf_sentences"] = _fallback_sentences
                parsed["bluf"] = " ".join(_fallback_sentences)
                parsed["_bluf_rebuilt_from_summary"] = True
                _rc_logger.info("BLUF rebuilt from executive_summary (%d sentences)", len(_fallback_sentences))
            else:
                parsed["_bluf_truncation_warning"] = True
        else:
            parsed["_bluf_truncation_warning"] = True

    # Strip URLs from key_findings, legal_caveats (flat string lists)
    for field in ("key_findings", "legal_caveats"):
        if field in parsed and isinstance(parsed[field], list):
            parsed[field] = [_strip_urls(str(item)) for item in parsed[field]]

    # ── Enforce minimum findings count (post-generation safety net) ──
    # OpenAI structured output may not enforce minItems reliably.
    _MIN_FINDINGS = 5
    _findings = parsed.get("key_findings", [])
    if isinstance(_findings, list) and 0 < len(_findings) < _MIN_FINDINGS:
        _existing_tags = {f.split("]")[0] + "]" for f in _findings if "]" in f}
        _gap_tags_needed = _MIN_FINDINGS - len(_findings)
        for _ in range(_gap_tags_needed):
            if "[GAP]" not in _existing_tags:
                _findings.append("[GAP] Insufficient evidence to produce additional findings for this scenario.")
                _existing_tags.add("[GAP]")
            elif "[INFERENCE]" not in _existing_tags:
                _findings.append("[INFERENCE] Additional analysis limited by available evidence base.")
                _existing_tags.add("[INFERENCE]")
            else:
                _findings.append("[GAP] Evidence gap: further primary sources needed to strengthen analysis.")
        parsed["key_findings"] = _findings
        _rc_logger.info("Findings count padded from %d to %d with [GAP]/[INFERENCE] entries", len(_findings) - _gap_tags_needed, len(_findings))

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
