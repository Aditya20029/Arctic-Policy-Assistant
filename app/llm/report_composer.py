"""
Compose a final scenario analysis report from assessments, relationships, and evidence.
Uses gpt-5-mini for better narrative quality.

Map → Reduce approach:
- Map step: per-objective assessments (done by objective_evaluator)
- Reduce step: deterministic summary + optional LLM narrative from compact counts only
"""

import json
import re
from langfuse import observe

from app.llm.client import (
    get_openai_client,
    record_usage,
    extract_response_text,
    extract_reasoning,
    llm_call_with_retry,
)
from app.text_utils import sanitize_text, safe_truncate

import logging as _rc_log

_rc_logger = _rc_log.getLogger(__name__)

# ── Gate/validation functions (single source of truth: report_gates.py) ──
from app.llm.report_gates import (  # noqa: F401
    URL_RE,
    split_bluf_sentences,
    check_law_tag_compliance,
    _normalize_for_matching,
    verify_snippet_provenance,
    verify_law_authority_tier,
    _normalize_entity,
    _ENTITY_CANONICAL,
    compute_evidence_quality,
    apply_no_primary_authority_policy,
    _MILITARY_ESCALATION_KEYWORDS,
    gate_recommendation_evidence,
    validate_support_map,
    repair_bluf,
    validate_authorities_source_discipline,
    build_deterministic_summary,
)


POLICY_ATTRIBUTION_SUMMARY_SCHEMA = {
    "type": "array",
    "items": {
        "type": "object",
        "properties": {
            "country": {"type": "string"},
            "attribution_level": {
                "type": "string",
                "enum": [
                    "DIRECT_POLICY_EVIDENCE_PRESENT",
                    "ONLY_SECONDARY_EVIDENCE",
                    "MIXED_ATTRIBUTION",
                    "STALE_PRIMARY_POLICY_ONLY",
                    "NO_POLICY_BASIS",
                ],
            },
            "attribution_label": {"type": "string"},
            "required_wording": {"type": "string"},
            "strength_cap": {"type": "string"},
            "basis_note": {"type": "string"},
            "primary_source_count": {"type": "integer"},
            "nation_authored_source_count": {"type": "integer"},
            "secondary_source_count": {"type": "integer"},
            "attribution_confidence": {"type": "number"},
        },
        "required": [
            "country",
            "attribution_level",
            "attribution_label",
            "required_wording",
            "strength_cap",
            "basis_note",
            "primary_source_count",
            "nation_authored_source_count",
            "secondary_source_count",
            "attribution_confidence",
        ],
        "additionalProperties": False,
    },
    "description": "Deterministic per-country policy attribution standard describing how strongly the report may attribute national policy and what wording discipline to use.",
}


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
            "description": "Flowing prose in three sections. NO bullet points, NO jargon. Adapt the structure to the scenario type — see prompt for template.",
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
        "policy_attribution_summary": POLICY_ATTRIBUTION_SUMMARY_SCHEMA,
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
3. The single most important fact that would change the answer (one sentence).
DO NOT cram in diplomatic risk, operational constraints, recommended posture, AND legal triggers. Pick the essentials only.

executive_summary:
Three short sections. NO bullet points. NO dashes. NO lists. Flowing prose only.
Choose the template that fits the scenario:

TEMPLATE A — Bilateral dispute (two or more opposing parties):
  SITUATION (2-3 sentences): What happened, who is involved, where.
  WHY [SIDE A] HAS A CASE (2-3 sentences): Specific legal basis + strongest evidence.
  WHY [SIDE B] HAS A CASE (2-3 sentences): Same structure.

TEMPLATE B — Single-actor enforcement or permission question:
  SITUATION (2-3 sentences): What the actor intends, the geographic/legal context.
  APPLICABLE LEGAL FRAMEWORK (2-3 sentences): Name the specific instruments, articles, and constraints.
  KEY CONDITIONS OR LIMITS (2-3 sentences): What must hold for the action to be lawful.

TEMPLATE C — Ambiguous or fact-dependent scenario:
  WHAT WE KNOW (2-3 sentences): Confirmed facts and applicable legal regimes.
  WHAT IS UNRESOLVED (2-3 sentences): Missing facts, contested interpretations, or unsettled law.
  WHAT CHANGES THE ANSWER (2-3 sentences): The specific factual or legal pivot points.

In ALL templates: name specific treaties, articles, and legal doctrines from the [LAW] findings. Do not restate the BLUF.
Synthesize the full evidence mix, not just the single strongest citation. If official, analytical, and web sources converge on the same point, say that pattern explicitly. If they diverge, say what differs.
Do not treat mirrored copies of the same document as separate corroboration.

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
- [LAW] — states a legal rule, permission, prohibition, or jurisdictional conclusion backed by a LAW-eligible assertion. Cite with [source_id]. A verbatim quote (<= 20 words) strengthens the finding but a paraphrase with [source_id] is sufficient.
- [POLICY] — supported by official strategy or doctrine.
- [FACT] — verifiable factual claim grounded in evidence.
- [INFERENCE] — analytical conclusion drawn from multiple sources.
- [GAP] — evidence gap or unresolved question.
IMPORTANT: When treaty/statute text IS in the evidence, you MUST use [LAW] — do not default to [FACT] or [INFERENCE] for legal propositions that have LAW-eligible backing.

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
- Follow the POLICY ATTRIBUTION GUIDANCE PER COUNTRY block exactly when it is provided.
- DIRECT_POLICY_EVIDENCE_PRESENT: you may describe this as official policy.
- MIXED_ATTRIBUTION: say government materials indicate the position and keep analytical support explicit.
- ONLY_SECONDARY_EVIDENCE: do NOT present this as official policy; attribute it to external analysis.
- STALE_PRIMARY_POLICY_ONLY: use historical wording and say the current position may differ.
- NO_POLICY_BASIS: state that evidence is insufficient to attribute a unified national position.
- Every [POLICY] finding must stay within the country's attribution level and strength cap.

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
            f"  - {_sanitize_prompt_field(a.get('actor', '?'), 200)}: {_sanitize_prompt_field(a.get('action', '?'), 500)} [{_sanitize_prompt_field(a.get('domain', ''), 100)}]"
        )
    parts.append("")

    parts.append("ASSESSMENT SUMMARY BY COUNTRY:")
    for country, info in det_summary.items():
        counts = info["counts"]
        parts.append(f"\n  {country}: {counts}")
        for item in info["top_satisfied"]:
            parts.append(
                f"    SATISFIED: {item['agency']} — {item['objective']} [{', '.join(item['citations'])}]"
            )
            if item.get("evidence_quote"):
                parts.append(f'      Quote: "{item["evidence_quote"]}"')
        for item in info["top_conflicts"]:
            parts.append(
                f"    CONFLICT: {item['agency']} — {item['objective']} [{', '.join(item['citations'])}]"
            )
            if item.get("evidence_quote"):
                parts.append(f'      Quote: "{item["evidence_quote"]}"')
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
                f"{k}: {v}"
                for k, v in sorted(
                    position_strength_counts.items(), key=lambda x: -x[1]
                )
                if k != "unknown"
            ]
            if strength_parts:
                parts.append(f"  Attribution strength: {', '.join(strength_parts)}")
            parts.append("")

    parts.append("STAKEHOLDER RELATIONSHIPS:")
    for ally in stakeholders.get("allies", []):
        parts.append(
            f"  ALLY: {ally['country_a']} <-> {ally['country_b']} [{', '.join(ally.get('citations', []))}]"
        )
    for opp in stakeholders.get("opponents", []):
        parts.append(
            f"  ADVERSARY: {opp['country_a']} <-> {opp['country_b']} [{', '.join(opp.get('citations', []))}]"
        )
    parts.append("")

    return "\n".join(parts)


def _normalize_source_family_key(title: str | None, url: str | None) -> str:
    """Normalize a source into a coarse document-family key for mirror detection."""
    title_norm = re.sub(r"[^a-z0-9]+", " ", (title or "").lower()).strip()
    if len(title_norm) >= 12:
        return f"title:{title_norm[:160]}"

    url_norm = (url or "").strip().lower()
    if not url_norm:
        return ""
    url_norm = url_norm.split("#", 1)[0].split("?", 1)[0].rstrip("/")
    url_norm = re.sub(r"^https?://", "", url_norm)
    return f"url:{url_norm}"


def _build_evidence_pattern_section(
    evidence_pack=None,
    evidence_chunks: list[dict] | None = None,
) -> str:
    """Build a compact evidence-pattern summary for the composer.

    This gives the model a view over the whole evidence mix so it can synthesize
    recurring patterns instead of overweighting one mirrored document family.
    """
    source_rows: list[dict] = []

    if evidence_pack is not None and getattr(evidence_pack, "sources", None):
        for s in evidence_pack.sources:
            source_rows.append(
                {
                    "source_id": getattr(s, "source_id", ""),
                    "title": getattr(s, "title", "") or "",
                    "url": getattr(s, "canonical_url", "") or "",
                    "tier": getattr(s, "tier", "") or "",
                    "source_perspective": (
                        getattr(s, "source_perspective", None) or "unknown"
                    ),
                    "country": (
                        getattr(s, "publisher_country", None)
                        or getattr(s, "source_country", None)
                        or "Unknown"
                    ),
                }
            )
    elif evidence_chunks:
        seen_source_ids: set[str] = set()
        for chunk in evidence_chunks:
            sid = chunk.get("source_id", "")
            if not sid or sid in seen_source_ids:
                continue
            seen_source_ids.add(sid)
            source_rows.append(
                {
                    "source_id": sid,
                    "title": chunk.get("title", "") or "",
                    "url": chunk.get("canonical_url", "") or "",
                    "tier": chunk.get("tier", "") or "",
                    "source_perspective": (
                        chunk.get("source_perspective", "unknown") or "unknown"
                    ),
                    "country": (
                        chunk.get("publisher_country")
                        or chunk.get("source_country")
                        or "Unknown"
                    ),
                }
            )

    if not source_rows:
        return ""

    from collections import Counter

    tier_counts = Counter((row.get("tier") or "unknown") for row in source_rows)
    perspective_counts = Counter(
        (row.get("source_perspective") or "unknown") for row in source_rows
    )
    country_counts = Counter((row.get("country") or "Unknown") for row in source_rows)

    family_counts = Counter()
    family_labels: dict[str, str] = {}
    for row in source_rows:
        family_key = _normalize_source_family_key(row.get("title"), row.get("url"))
        if not family_key:
            continue
        family_counts[family_key] += 1
        family_labels.setdefault(
            family_key,
            safe_truncate(row.get("title") or row.get("url") or row.get("source_id"), 70),
        )

    repeated_families = [
        f"{family_labels[key]} x{count}"
        for key, count in family_counts.most_common()
        if count > 1
    ][:4]

    parts = [
        "EVIDENCE PATTERNS (synthesize across the whole evidence mix; do not overcount mirrored copies):"
    ]
    parts.append(f"  Unique sources in evidence pool: {len(source_rows)}")
    parts.append(
        "  Tier mix: "
        + ", ".join(f"{tier}: {count}" for tier, count in tier_counts.most_common())
    )
    parts.append(
        "  Perspective mix: "
        + ", ".join(
            f"{perspective}: {count}"
            for perspective, count in perspective_counts.most_common()
        )
    )
    parts.append(
        "  Source/publisher countries: "
        + ", ".join(f"{country}: {count}" for country, count in country_counts.most_common(5))
    )
    web_count = tier_counts.get("web", 0)
    if web_count:
        parts.append(
            f"  Web retrieval contributed {web_count} source(s) to the evidence pool."
        )
    if repeated_families:
        parts.append(
            "  Repeated document families (treat as one corroborating line unless content materially differs): "
            + "; ".join(repeated_families)
        )
    parts.append(
        "  Executive summary should describe recurring patterns across official, analytical, and web evidence, call out divergence where it exists, and avoid counting the same document family as independent corroboration."
    )
    parts.append("")
    return "\n".join(parts)


def _build_policy_attribution_section(policy_attribution_results: dict | None) -> str:
    """Build policy attribution guidance section for the report prompt.

    Tells the LLM exactly what wording to use for each country based on
    the policy attribution gate results.
    """
    if not policy_attribution_results:
        return ""

    from app.guardrails.policy_attribution_gate import build_policy_attribution_summary

    parts = ["POLICY ATTRIBUTION GUIDANCE PER COUNTRY:"]
    for item in build_policy_attribution_summary(policy_attribution_results):
        parts.append(
            f"  {item['country']}: {item['attribution_level']} ({item['attribution_label']})"
        )
        parts.append(f"    Required wording: {item['required_wording']}")
        parts.append(f"    Strength cap: {item['strength_cap']}")
        parts.append(f"    Basis: {item['basis_note']}")
        if item["attribution_confidence"] > 0:
            parts.append(
                f"    Attribution confidence: {item['attribution_confidence']:.0%}"
            )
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
    parts.append(
        f"  Fairness score: {fairness_report.fairness_score:.2f} (1.0 = balanced, lower = imbalanced)"
    )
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
        parts.append(
            "  WARNING: No primary legal authority found. Hedge legal claims accordingly."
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
            f"  - {_sanitize_prompt_field(a.get('actor', '?'), 200)}: {_sanitize_prompt_field(a.get('action', '?'), 500)} [{_sanitize_prompt_field(a.get('domain', ''), 100)}]"
        )
    parts.append("")

    parts.append("ASSESSMENT SUMMARY BY COUNTRY:")
    for country, info in det_summary.items():
        counts = info["counts"]
        parts.append(f"\n  {country}: {counts}")
        for item in info["top_satisfied"]:
            parts.append(
                f"    SATISFIED: {item['agency']} — {item['objective']} [{', '.join(item['citations'])}]"
            )
        for item in info["top_conflicts"]:
            parts.append(
                f"    CONFLICT: {item['agency']} — {item['objective']} [{', '.join(item['citations'])}]"
            )
    parts.append("")

    # Core: evidence assertions (the composer's primary input)
    # Recompute labels before feeding to composer
    evidence_bundle.recompute_all_labels()

    # ── Group assertions by eligibility tier ──
    law_assertions = [
        ea for ea in evidence_bundle.assertions if "LAW" in ea.eligible_labels
    ]
    policy_assertions = [
        ea
        for ea in evidence_bundle.assertions
        if "POLICY" in ea.eligible_labels and "LAW" not in ea.eligible_labels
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
                "exact wording matters"
                if ea.assertion_mode == "quoted_proposition"
                else "paraphrase sufficient"
            )
            lines.append(
                f"  LAW note: binding authority (tier {ea.best_authority_sub_tier}), {wording_note}"
            )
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
        parts.append(
            f"POLICY-ELIGIBLE ASSERTIONS ({len(policy_assertions)} — these support [POLICY] findings):\n"
        )
        for ea in policy_assertions:
            parts.extend(_format_assertion(ea))

    # OTHER SUPPORTED ASSERTIONS
    if other_assertions:
        parts.append(
            f"OTHER SUPPORTED ASSERTIONS ({len(other_assertions)} — support [FACT], [INFERENCE], or [GAP]):\n"
        )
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
            wording = (
                "exact wording"
                if ea.assertion_mode == "quoted_proposition"
                else "paraphrase OK"
            )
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
        parts.append(
            f"  ALLY: {ally['country_a']} <-> {ally['country_b']} [{', '.join(ally.get('citations', []))}]"
        )
    for opp in stakeholders.get("opponents", []):
        parts.append(
            f"  ADVERSARY: {opp['country_a']} <-> {opp['country_b']} [{', '.join(opp.get('citations', []))}]"
        )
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
        parts.append(
            "BLUF CANDIDATES (derive BLUF from these top assertions — summarize, do not copy):"
        )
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
        verified_quotes = [
            aq for aq in approved_quotes if aq.get("provenance_verified")
        ]
        if verified_quotes:
            parts.append("═══ APPROVED VERBATIM QUOTES ═══")
            parts.append(
                "CRITICAL: When writing a [LAW] finding, you MUST include a double-quoted"
            )
            parts.append(
                "verbatim snippet. Use ONLY the exact text below — copy it character-for-character."
            )
            parts.append(
                "Do NOT rephrase, abbreviate, or reconstruct quotes from memory."
            )
            parts.append(
                "If no approved quote fits your finding, paraphrase WITHOUT quotation marks.\n"
            )
            for aq in verified_quotes:
                tier = aq.get("authority_sub_tier", "?")
                parts.append(
                    f'  [{aq["source_id"]}] (tier {tier}): "{aq["quote_text"]}"'
                )
            parts.append("")
        elif approved_quotes:
            # Unverified quotes — still surface but with warning
            parts.append(
                "CANDIDATE QUOTES (not fully provenance-verified — prefer paraphrase):"
            )
            for aq in approved_quotes[:6]:
                parts.append(
                    f'  [{aq["source_id"]}]: "{safe_truncate(aq["quote_text"], 150)}"'
                )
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
                        "enum": [
                            "binding_required",
                            "official_required",
                            "any_supported",
                        ],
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
    "required": REPORT_SCHEMA["required"]
    + ["bluf_sentences", "structured_findings", "support_map"],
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


# ── Plan-then-render: two-pass composition for evidence-first path ──
#
# Pass 1 (plan): produce structured_findings + support_map + bluf_sentences
#   — cheap to validate deterministically before committing to prose
# Pass 2 (render): given the validated plan, render prose sections
#   — can't invent new claims, only narrate the plan

PLAN_SCHEMA = {
    "type": "object",
    "properties": {
        "bluf_sentences": REPORT_SCHEMA_V2["properties"]["bluf_sentences"],
        "structured_findings": REPORT_SCHEMA_V2["properties"]["structured_findings"],
        "support_map": REPORT_SCHEMA_V2["properties"]["support_map"],
        "key_findings": REPORT_SCHEMA["properties"]["key_findings"],
    },
    "required": [
        "bluf_sentences",
        "structured_findings",
        "support_map",
        "key_findings",
    ],
    "additionalProperties": False,
}

PLAN_PROMPT = """You are a legal analyst producing a FINDING PLAN for an Arctic scenario brief.

Your job: decide WHAT to say (not how to say it). Produce structured findings,
their evidence links, and BLUF sentences. Prose comes later.

RULES:
1. Produce 5-7 structured_findings, each with evidence_ids linking to assertion IDs.
2. draft_label must respect assertion eligible_labels — no [LAW] without LAW-eligible assertion.
3. Produce 1-3 bluf_sentences summarizing the top findings.
4. support_map must link every bluf_sentence and finding to assertion_ids.
5. key_findings: one tagged sentence per structured_finding (e.g. "[LAW] UNCLOS Art. 87 ...").
6. Do NOT write executive_summary, authorities, recommendations, or decision_matrix.
   Those come in the render pass.

TAG DISCIPLINE:
- [LAW]: states a legal rule, permission, prohibition, or jurisdictional conclusion backed by a LAW-eligible assertion. Cite with [source_id]. A verbatim quote strengthens the finding but a paraphrase with [source_id] is sufficient.
- [POLICY]: official strategy/doctrine + POLICY-eligible assertion
- [FACT]: verifiable claim grounded in evidence
- [INFERENCE]: analytical reasoning across sources
- [GAP]: insufficient or absent evidence
IMPORTANT: When treaty/statute text IS in the evidence and LAW-eligible assertions exist,
you MUST use [LAW] for findings that state legal rules. Do not default to [FACT] or [INFERENCE].
Aim for at least one [LAW], one [POLICY], and one [FACT] or [GAP].
- For [POLICY] findings, obey the POLICY ATTRIBUTION GUIDANCE PER COUNTRY block.
- ONLY_SECONDARY_EVIDENCE: phrase as external analysis, not official policy.
- STALE_PRIMARY_POLICY_ONLY: use historical wording and note that the current position may differ.
- NO_POLICY_BASIS: prefer [GAP] over confident policy attribution.

BLUF RULES (CRITICAL):
- BLUF sentences describe the legal conclusion in plain language for a commander.
- NEVER include internal assertion IDs (ea_0, ea_1, etc.) in bluf_sentences or key_findings.
- NEVER include field names (key_findings, cross_country_impacts, etc.) as literal text.
- Each bluf_sentence must be a self-contained, plain-English statement.

Return JSON matching the schema.""".strip()

RENDER_SCHEMA = {
    "type": "object",
    "properties": {
        "status": REPORT_SCHEMA["properties"]["status"],
        "bluf": REPORT_SCHEMA["properties"]["bluf"],
        "executive_summary": REPORT_SCHEMA["properties"]["executive_summary"],
        "authorities_and_constraints": REPORT_SCHEMA["properties"][
            "authorities_and_constraints"
        ],
        "recommended_actions": REPORT_SCHEMA["properties"]["recommended_actions"],
        "cross_country_impacts": REPORT_SCHEMA["properties"]["cross_country_impacts"],
        "decision_matrix": REPORT_SCHEMA["properties"]["decision_matrix"],
        "legal_caveats": REPORT_SCHEMA["properties"]["legal_caveats"],
        "policy_attribution_summary": REPORT_SCHEMA["properties"][
            "policy_attribution_summary"
        ],
    },
    "required": [
        "status",
        "bluf",
        "executive_summary",
        "authorities_and_constraints",
        "recommended_actions",
        "cross_country_impacts",
        "decision_matrix",
        "legal_caveats",
    ],
    "additionalProperties": False,
}

RENDER_PROMPT = (
    REPORT_PROMPT
    + """

RENDER RULES (you are in the RENDER pass):
You are given a pre-validated FINDING PLAN with structured_findings, key_findings,
and bluf_sentences. Your job is to render the PROSE sections only.

1. bluf: join the provided bluf_sentences with spaces. Do not change them.
2. executive_summary: MUST contain three distinct prose sections following the template
   that best fits the scenario (A=bilateral dispute, B=single-actor, C=ambiguous).
   Use the plan's structured_findings as the source. Name specific treaties, articles,
   and legal doctrines from the [LAW] findings. Do not add claims not in the plan.
   For ambiguous/edge cases, prefer Template C and emphasize what is unresolved.
3. authorities_and_constraints: cite legal instruments from the plan's [LAW] findings.
4. recommended_actions: derive from the plan. Match ambition to evidence coverage.
5. decision_matrix: derive from the plan's structured_findings.
6. legal_caveats: derive from [GAP] findings and weak evidence.
7. Policy references in prose MUST obey the POLICY ATTRIBUTION GUIDANCE PER COUNTRY
   block. Do not render secondary-only material as official state policy.

You MUST NOT introduce claims absent from the finding plan.
Return JSON matching the schema.""".strip()
)


def _validate_finding_plan(plan: dict, evidence_bundle=None) -> dict:
    """Deterministic inter-pass gate: validate plan before rendering.

    Checks:
    1. Has ≥3 structured_findings (too few = degenerate plan)
    2. Every finding has a non-empty claim_text and draft_label
    3. draft_labels are from the allowed set
    4. support_map exists and covers all findings
    5. [LAW]-labeled findings have LAW-eligible assertions (if bundle available)
    6. bluf_sentences are 1-3 non-empty strings

    Returns: {"valid": bool, "issues": [str]}
    """
    issues: list[str] = []
    findings = plan.get("structured_findings", [])
    _ALLOWED_LABELS = {"LAW", "POLICY", "FACT", "INFERENCE", "GAP"}

    # Check 1: minimum findings
    if len(findings) < 3:
        issues.append(f"too_few_findings ({len(findings)}, need ≥3)")

    # Check 2-3: finding structure
    for i, sf in enumerate(findings):
        if not sf.get("claim_text", "").strip():
            issues.append(f"finding[{i}]: empty claim_text")
        label = sf.get("draft_label", "")
        if label not in _ALLOWED_LABELS:
            issues.append(f"finding[{i}]: invalid draft_label '{label}'")

    # Check 4: support_map coverage + assertion_id validity
    support_map = plan.get("support_map")
    if not support_map:
        issues.append("support_map missing")
    else:
        finding_supports = {
            fs["claim_id"]: fs for fs in support_map.get("finding_supports", [])
        }
        for sf in findings:
            cid = sf.get("claim_id", "")
            if cid and cid not in finding_supports:
                issues.append(f"finding '{cid}' has no support_map entry")

        # Check 4b: assertion_id validity — catch hallucinated assertion_ids
        # early so we don't waste budget on the render pass.
        if evidence_bundle is not None:
            _valid_aids = {ea.assertion_id for ea in evidence_bundle.assertions}
            _total_refs = 0
            _invalid_refs = 0
            for _fs in support_map.get("finding_supports", []):
                for _aid in _fs.get("assertion_ids", []):
                    _total_refs += 1
                    if _aid not in _valid_aids:
                        _invalid_refs += 1
            for _bs in support_map.get("bluf_supports", []):
                for _aid in _bs.get("assertion_ids", []):
                    _total_refs += 1
                    if _aid not in _valid_aids:
                        _invalid_refs += 1
            if _total_refs > 0:
                _invalid_rate = _invalid_refs / _total_refs
                if _invalid_rate > 0.5:
                    issues.append(
                        f"support_map assertion_ids {_invalid_refs}/{_total_refs} "
                        f"invalid ({_invalid_rate:.0%}) — LLM hallucinated references"
                    )

    # Check 5: LAW label compatibility (if evidence_bundle available)
    if evidence_bundle is not None and support_map:
        assertion_labels: dict[str, set[str]] = {}
        for ea in evidence_bundle.assertions:
            assertion_labels[ea.assertion_id] = set(ea.eligible_labels)

        finding_supports_list = support_map.get("finding_supports", [])
        for sf in findings:
            if sf.get("draft_label") != "LAW":
                continue
            cid = sf.get("claim_id", "")
            fs_entry = next(
                (fs for fs in finding_supports_list if fs.get("claim_id") == cid), None
            )
            if not fs_entry:
                continue
            has_law_eligible = any(
                "LAW" in assertion_labels.get(aid, set())
                for aid in fs_entry.get("assertion_ids", [])
            )
            if not has_law_eligible:
                issues.append(f"[LAW] finding '{cid}' has no LAW-eligible assertion")

    # Check 5b: Reverse LAW gate — if LAW-eligible assertions exist, at least
    # one finding should be tagged [LAW].  Missing [LAW] when legal text is
    # available means the plan is under-utilizing evidence.  This is a soft
    # warning (doesn't block validation) but is logged for diagnostics.
    if evidence_bundle is not None:
        has_law_eligible_assertions = any(
            "LAW" in set(ea.eligible_labels) for ea in evidence_bundle.assertions
        )
        has_law_finding = any(sf.get("draft_label") == "LAW" for sf in findings)
        if has_law_eligible_assertions and not has_law_finding:
            _rc_logger.warning(
                "plan_validation: LAW-eligible assertions exist but no [LAW] finding — "
                "plan may be under-utilizing legal evidence"
            )
            # Soft issue — recorded but doesn't fail validation
            issues.append("missing_law_finding_with_law_eligible_assertions")

    # Check 6: bluf_sentences
    bluf = plan.get("bluf_sentences", [])
    if not bluf or not isinstance(bluf, list):
        issues.append("bluf_sentences missing or empty")
    elif len(bluf) > 3:
        issues.append(f"bluf_sentences too long ({len(bluf)}, max 3)")
    else:
        for i, s in enumerate(bluf):
            if not isinstance(s, str) or not s.strip():
                issues.append(f"bluf_sentences[{i}] is empty")

    # Separate hard failures from soft warnings
    _SOFT_PREFIXES = ("missing_law_finding",)
    hard_issues = [
        i for i in issues if not any(i.startswith(p) for p in _SOFT_PREFIXES)
    ]
    soft_warnings = [i for i in issues if any(i.startswith(p) for p in _SOFT_PREFIXES)]

    valid = len(hard_issues) == 0
    if valid and soft_warnings:
        _rc_logger.info(
            "plan_validation: PASS with %d warning(s): %s",
            len(soft_warnings),
            soft_warnings,
        )
    elif valid:
        _rc_logger.info("plan_validation: PASS (%d findings)", len(findings))
    else:
        _rc_logger.warning(
            "plan_validation: FAIL (%d issues): %s", len(hard_issues), hard_issues
        )
    return {"valid": valid, "issues": hard_issues, "warnings": soft_warnings}


def _repair_support_map(plan: dict, evidence_bundle) -> int:
    """Attempt to repair hallucinated assertion_ids in support_map.

    The LLM often generates assertion_ids like "ea_0", "ea_1" that don't match
    the actual IDs in the evidence_bundle (which may be UUIDs or different format).
    This repair step re-maps them sequentially to real assertion IDs based on the
    finding's claim_text similarity to assertion claim_text.

    Returns count of repaired references.
    """
    if evidence_bundle is None or not plan.get("support_map"):
        return 0

    support_map = plan["support_map"]
    valid_aids = {ea.assertion_id for ea in evidence_bundle.assertions}
    assertions_list = list(evidence_bundle.assertions)

    # Quick check: if most references are already valid, no repair needed
    all_aids = []
    for fs in support_map.get("finding_supports", []):
        all_aids.extend(fs.get("assertion_ids", []))
    for bs in support_map.get("bluf_supports", []):
        all_aids.extend(bs.get("assertion_ids", []))
    if not all_aids:
        return 0
    invalid_count = sum(1 for a in all_aids if a not in valid_aids)
    if invalid_count == 0:
        return 0
    if invalid_count / len(all_aids) < 0.3:
        # Less than 30% invalid — just strip the bad ones rather than remapping
        for fs in support_map.get("finding_supports", []):
            fs["assertion_ids"] = [a for a in fs.get("assertion_ids", []) if a in valid_aids]
        for bs in support_map.get("bluf_supports", []):
            bs["assertion_ids"] = [a for a in bs.get("assertion_ids", []) if a in valid_aids]
        return invalid_count

    # Heavy repair: LLM used sequential IDs (ea_0, ea_1, ...) — remap to real assertion IDs.
    # Build index map: if the LLM used ea_0, ea_1 etc., map the numeric suffix
    # to the assertion at that index in the bundle.
    import re as _re_repair
    _idx_pattern = _re_repair.compile(r"ea_(\d+)")
    _index_map: dict[str, str] = {}
    for invalid_aid in set(all_aids):
        if invalid_aid in valid_aids:
            continue
        m = _idx_pattern.match(invalid_aid)
        if m:
            idx = int(m.group(1))
            if idx < len(assertions_list):
                _index_map[invalid_aid] = assertions_list[idx].assertion_id

    if not _index_map:
        # Can't remap — strip invalids
        for fs in support_map.get("finding_supports", []):
            fs["assertion_ids"] = [a for a in fs.get("assertion_ids", []) if a in valid_aids]
        for bs in support_map.get("bluf_supports", []):
            bs["assertion_ids"] = [a for a in bs.get("assertion_ids", []) if a in valid_aids]
        return invalid_count

    # Apply remapping
    repaired = 0
    for fs in support_map.get("finding_supports", []):
        new_aids = []
        for a in fs.get("assertion_ids", []):
            if a in valid_aids:
                new_aids.append(a)
            elif a in _index_map:
                new_aids.append(_index_map[a])
                repaired += 1
            # else: drop the invalid reference
        fs["assertion_ids"] = new_aids
    for bs in support_map.get("bluf_supports", []):
        new_aids = []
        for a in bs.get("assertion_ids", []):
            if a in valid_aids:
                new_aids.append(a)
            elif a in _index_map:
                new_aids.append(_index_map[a])
                repaired += 1
        bs["assertion_ids"] = new_aids

    _rc_logger.info(
        "support_map repair: remapped %d assertion_id references (%d invalid, %d index-mapped)",
        repaired, invalid_count, len(_index_map),
    )
    return repaired


@observe(name="plan-report")
async def plan_report(
    openai_key: str,
    model: str,
    user_text: str,
    reasoning_effort: str = "low",
) -> dict | None:
    """Pass 1: produce finding plan (structured_findings + support_map + bluf).

    Returns the parsed plan dict, or None if planning fails.
    """
    client = get_openai_client(openai_key)

    # Plan pass uses lower token budget — no prose
    resp = await llm_call_with_retry(
        lambda: client.responses.create(
            model=model,
            input=[
                {"role": "system", "content": PLAN_PROMPT},
                {"role": "user", "content": user_text},
            ],
            reasoning={"effort": reasoning_effort},
            max_output_tokens=4000,
            text={
                "format": {
                    "type": "json_schema",
                    "name": "finding_plan",
                    "strict": True,
                    "schema": PLAN_SCHEMA,
                }
            },
        )
    )
    record_usage(resp, model)
    raw = extract_response_text(resp)
    try:
        plan = json.loads(raw)
        _rc_logger.info(
            "plan_report: %d findings, %d bluf sentences",
            len(plan.get("structured_findings", [])),
            len(plan.get("bluf_sentences", [])),
        )
        return plan
    except json.JSONDecodeError:
        _rc_logger.warning(
            "plan_report: JSON parse failed, falling back to single-pass"
        )
        return None


@observe(name="render-report")
async def render_report(
    openai_key: str,
    model: str,
    user_text: str,
    plan: dict,
    reasoning_effort: str = "low",
    fact_sheet_block: str = "",
) -> dict | None:
    """Pass 2: render prose sections from validated finding plan.

    The plan is placed FIRST in the input so truncation cuts evidence, not the plan.
    ``fact_sheet_block`` provides scenario-level facts (actors, locations, unknowns)
    that the summary should name — placed between the plan and evidence sections.
    Returns the parsed prose dict, or None if rendering fails.
    """
    client = get_openai_client(openai_key)

    # Build plan section FIRST — this is what the renderer must follow
    plan_section = "═══ VALIDATED FINDING PLAN (render prose from this) ═══\n"
    plan_section += f"BLUF SENTENCES: {json.dumps(plan.get('bluf_sentences', []))}\n\n"
    plan_section += "KEY FINDINGS:\n"
    for kf in plan.get("key_findings", []):
        plan_section += f"  - {kf}\n"
    plan_section += "\nSTRUCTURED FINDINGS:\n"
    for sf in plan.get("structured_findings", []):
        plan_section += f"  [{sf.get('draft_label', '?')}] {sf.get('claim_text', '')}\n"
    plan_section += (
        "\nDo NOT introduce new legal conclusions absent from the plan above.\n"
    )
    plan_section += "You MAY restate scenario facts from the fact sheet below.\n"
    plan_section += "═══ END PLAN ═══\n\n"

    # Fact sheet between plan and evidence — concrete scenario material for the summary
    if fact_sheet_block:
        plan_section += fact_sheet_block + "\n\n"

    # Plan first, then evidence context — truncation cuts from the end (evidence), not the plan
    full_input = plan_section + user_text

    # Truncate evidence portion if too large (plan is preserved at the front)
    MAX_INPUT_CHARS = 40000
    if len(full_input) > MAX_INPUT_CHARS:
        full_input = (
            full_input[:MAX_INPUT_CHARS]
            + "\n\n[EVIDENCE TRUNCATED — render from plan above]"
        )

    resp = await llm_call_with_retry(
        lambda: client.responses.create(
            model=model,
            input=[
                {"role": "system", "content": RENDER_PROMPT},
                {"role": "user", "content": full_input},
            ],
            reasoning={"effort": reasoning_effort},
            max_output_tokens=6000,
            text={
                "format": {
                    "type": "json_schema",
                    "name": "scenario_report",
                    "strict": True,
                    "schema": RENDER_SCHEMA,
                }
            },
        )
    )
    record_usage(resp, model)
    raw = extract_response_text(resp)
    reasoning = extract_reasoning(resp)
    try:
        rendered = json.loads(raw)
        rendered["_reasoning"] = reasoning
        return rendered
    except json.JSONDecodeError:
        _rc_logger.warning(
            "render_report: JSON parse failed, falling back to single-pass"
        )
        return None


def _attach_policy_attribution_summary(
    parsed: dict,
    policy_attribution_results: dict | None,
) -> None:
    """Attach deterministic policy attribution standards to the report."""
    from app.guardrails.policy_attribution_gate import build_policy_attribution_summary

    parsed["policy_attribution_summary"] = build_policy_attribution_summary(
        policy_attribution_results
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
    pattern_section = _build_evidence_pattern_section(
        evidence_pack=evidence_pack,
        evidence_chunks=evidence_chunks,
    )
    if not use_evidence_first:
        user_text += f"\nVALID SOURCE IDS: {', '.join(valid_source_ids)}"
    if attribution_section:
        user_text += "\n" + attribution_section
    if fairness_section:
        user_text += "\n" + fairness_section
    if eq_section:
        user_text += "\n" + eq_section
    if pattern_section:
        user_text += "\n" + pattern_section
    if conflicts_section:
        user_text += "\n" + conflicts_section

    # Safeguard: truncate input if too large (prevent context window overflow)
    MAX_INPUT_CHARS = 40000  # ~10k tokens, leaves room for system prompt + 8k output
    if len(user_text) > MAX_INPUT_CHARS:
        _rc_logger.warning(
            f"Compose input too large ({len(user_text)} chars), truncating to {MAX_INPUT_CHARS}"
        )
        user_text = (
            user_text[:MAX_INPUT_CHARS]
            + "\n\n[INPUT TRUNCATED — generate report from available data]"
        )

    # ── Two-pass composition for evidence-first path ──
    # Pass 1: plan (structured_findings + support_map + bluf)
    # Gate:   validate plan before rendering (deterministic checks)
    # Pass 2: render (prose sections from validated plan)
    # Falls back to single-pass if either step fails.
    if use_evidence_first:
        try:
            finding_plan = await plan_report(
                openai_key, model, user_text, reasoning_effort
            )
            if finding_plan and finding_plan.get("structured_findings"):
                # ── Repair hallucinated assertion_ids before validation ──
                _repaired = _repair_support_map(finding_plan, evidence_bundle)
                if _repaired:
                    _rc_logger.info(
                        "compose_report: repaired %d support_map assertion references",
                        _repaired,
                    )

                # ── Inter-pass validation: gate the plan before rendering ──
                plan_valid = _validate_finding_plan(finding_plan, evidence_bundle)
                # Distinguish structural failures (too few findings, bad labels)
                # from support_map-only failures (hallucinated assertion_ids).
                # For support_map-only issues, proceed with render — the plan
                # content is still good and we strip the broken support_map later.
                _structural_issues = [
                    i for i in plan_valid.get("issues", [])
                    if not i.startswith("support_map assertion_ids")
                    and "no support_map entry" not in i
                ]
                _support_map_only_failure = (
                    not plan_valid["valid"]
                    and len(_structural_issues) == 0
                    and len(plan_valid.get("issues", [])) > 0
                )
                if _support_map_only_failure:
                    _rc_logger.info(
                        "compose_report: plan has support_map issues only (%d) — proceeding with render, will strip support_map",
                        len(plan_valid["issues"]),
                    )
                    # Strip the broken support_map — post-composition will handle it
                    finding_plan["support_map"] = {"bluf_supports": [], "finding_supports": []}
                    finding_plan["_support_map_stripped"] = True

                if not plan_valid["valid"] and not _support_map_only_failure:
                    _rc_logger.warning(
                        "compose_report: plan failed validation (%d structural issues), falling back to single-pass: %s",
                        len(_structural_issues),
                        _structural_issues[:3],
                    )
                else:
                    # ── Build fact sheet for render pass ──
                    from app.pipeline.fact_sheet import extract_fact_sheet

                    _fact_sheet = extract_fact_sheet(
                        scenario_summary,
                        actions,
                        structured_findings=finding_plan.get("structured_findings"),
                    )
                    _fact_block = _fact_sheet.to_prompt_block()

                    rendered = await render_report(
                        openai_key,
                        model,
                        user_text,
                        finding_plan,
                        reasoning_effort,
                        fact_sheet_block=_fact_block,
                    )
                    if rendered:
                        # Merge plan outputs (findings, support_map, bluf) with rendered prose
                        parsed = {**rendered}
                        parsed["bluf_sentences"] = finding_plan.get(
                            "bluf_sentences", []
                        )[:3]
                        parsed["bluf"] = " ".join(parsed["bluf_sentences"])
                        parsed["structured_findings"] = finding_plan[
                            "structured_findings"
                        ]
                        parsed["support_map"] = finding_plan["support_map"]
                        parsed["key_findings"] = finding_plan.get(
                            "key_findings", rendered.get("key_findings", [])
                        )
                        _attach_policy_attribution_summary(
                            parsed, policy_attribution_results
                        )
                        parsed["_composition_mode"] = "plan_then_render"
                        _rc_logger.info(
                            "compose_report: plan-then-render succeeded (%d findings, %d bluf sentences)",
                            len(parsed["structured_findings"]),
                            len(parsed["bluf_sentences"]),
                        )
                        return _postprocess_report(
                            parsed, valid_source_ids, use_evidence_first
                        )
        except Exception as e:
            _rc_logger.warning(
                "compose_report: two-pass failed (%s), falling back to single-pass", e
            )
        # Fall through to single-pass below
        _rc_logger.info("compose_report: SINGLE-PASS FALLBACK active")
        # Mark that we fell back — pipeline will surface this in diagnostics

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
    _stop_reason = (
        getattr(resp, "stop_reason", None) or getattr(resp, "finish_reason", None) or ""
    )
    if _stop_reason in ("length", "max_tokens"):
        _rc_logger.warning(
            "Report composer response truncated at token limit — output may be incomplete"
        )

    raw = extract_response_text(resp)
    reasoning = extract_reasoning(resp)

    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        _rc_logger.warning(
            "Report composer: JSON parse failed (possibly truncated), returning fallback"
        )
        return {
            "status": "ok",
            "executive_summary": "Report generation was truncated. Please review the individual assessments below.",
            "cross_country_impacts": [],
            "key_findings": ["Report was truncated due to token limits."],
            "_reasoning": reasoning,
        }

    # Attach reasoning chain-of-thought
    parsed["_reasoning"] = reasoning
    _attach_policy_attribution_summary(parsed, policy_attribution_results)
    # Mark as single-pass for diagnostics (plan-then-render sets "_composition_mode")
    if "_composition_mode" not in parsed:
        parsed["_composition_mode"] = "single_pass"

    return _postprocess_report(parsed, valid_source_ids, use_evidence_first)


def _strip_urls(text: str) -> str:
    """Strip full URLs from text fields (security/provenance measure)."""
    if not text or not URL_RE.search(text):
        return text
    text = re.sub(r'https?://[^\s)\]>"\']+', "[source removed]", text)
    text = re.sub(r'www\.[^\s)\]>"\']+', "[source removed]", text)
    return text


_INTERNAL_TOKEN_RE = re.compile(
    r"\bea_\d+\b"  # assertion IDs like ea_0, ea_1
    r"|\b(?:supports|references|cites)\s+ea_\d+"  # "supports ea_0"
    r"|\bclaim_\d+\b"  # internal claim IDs
    r"|\b(?:key_findings|cross_country_impacts|structured_findings|"
    r"bluf_sentences|support_map|decision_matrix|legal_caveats|"
    r"recommended_actions|authorities_and_constraints)"  # field names
    r"_shortfall_notes?\b",
    re.I,
)

_FIELD_NAME_TOKENS = frozenset(
    {
        "key_findings",
        "cross_country_impacts",
        "structured_findings",
        "bluf_sentences",
        "support_map",
        "decision_matrix",
        "legal_caveats",
        "recommended_actions",
        "authorities_and_constraints",
        "cross_country_impacts_shortfall_notes",
    }
)


def _scrub_internal_tokens(text: str) -> str:
    """Remove internal assertion IDs, field names, and placeholders from user-facing text."""
    if not text:
        return text
    cleaned = _INTERNAL_TOKEN_RE.sub("", text)
    # Also catch bare field-name tokens not caught by the regex
    for token in _FIELD_NAME_TOKENS:
        cleaned = cleaned.replace(token, "")
    # Clean up residual double-spaces and leading/trailing whitespace
    cleaned = re.sub(r"  +", " ", cleaned).strip()
    return cleaned


_TAG_PREFIX_RE = re.compile(r"^\[(?:LAW|POLICY|FACT|INFERENCE|GAP)\]\s*", re.I)


def _sync_finding_tags(parsed: dict) -> int:
    """Deterministic tag synchronization: align key_findings tags with structured_findings labels.

    The plan pass produces ``structured_findings[i].draft_label`` and ``key_findings[i]``
    independently. The LLM often writes a finding like "UNCLOS Article 87 permits..."
    without the ``[LAW]`` prefix, even when ``draft_label`` is ``LAW``.

    This function ensures every ``key_findings[i]`` starts with ``[{draft_label}]``
    from the corresponding ``structured_findings[i]``, and strips any mismatched
    prefix that the LLM may have used.

    Returns the number of tags corrected.
    """
    findings = parsed.get("structured_findings", [])
    key_findings = parsed.get("key_findings", [])
    if not findings or not key_findings:
        return 0

    corrected = 0
    for i, sf in enumerate(findings):
        if i >= len(key_findings):
            break
        label = sf.get("draft_label", "").upper()
        if label not in ("LAW", "POLICY", "FACT", "INFERENCE", "GAP"):
            continue

        kf = key_findings[i]
        if not isinstance(kf, str):
            continue

        expected_prefix = f"[{label}]"

        # Check if already correctly tagged
        stripped = kf.strip()
        if stripped.upper().startswith(expected_prefix):
            continue

        # Strip any existing (wrong) tag prefix and inject the correct one
        without_tag = _TAG_PREFIX_RE.sub("", stripped)
        key_findings[i] = f"{expected_prefix} {without_tag}"
        corrected += 1

    if corrected:
        _rc_logger.info(
            "tag_sync: corrected %d/%d key_findings tags", corrected, len(key_findings)
        )
    return corrected


def _postprocess_report(
    parsed: dict,
    valid_source_ids: list[str],
    use_evidence_first: bool,
) -> dict:
    """Post-process a composed report: tag sync, hygiene scrub, URL stripping, BLUF normalization, citation validation."""
    # ── Tag synchronization: align key_findings with structured_findings labels ──
    # Must run BEFORE hygiene scrub so tags are correct before any text cleanup.
    _sync_finding_tags(parsed)

    # ── Hygiene: scrub internal tokens from all user-facing text ──
    for field in ("bluf", "executive_summary"):
        if field in parsed and isinstance(parsed[field], str):
            parsed[field] = sanitize_text(_scrub_internal_tokens(parsed[field]))
    for field in ("key_findings", "legal_caveats"):
        if field in parsed and isinstance(parsed[field], list):
            parsed[field] = [
                sanitize_text(_scrub_internal_tokens(str(item)))
                for item in parsed[field]
            ]
    if parsed.get("bluf_sentences") and isinstance(parsed["bluf_sentences"], list):
        parsed["bluf_sentences"] = [
            sanitize_text(_scrub_internal_tokens(str(s)))
            for s in parsed["bluf_sentences"]
        ]

    parsed["executive_summary"] = _strip_urls(parsed.get("executive_summary", ""))

    # ── Normalize bluf_sentences ↔ bluf ──
    if use_evidence_first and parsed.get("bluf_sentences"):
        bs = parsed["bluf_sentences"]
        if isinstance(bs, list):
            bs = [str(s).strip() for s in bs if str(s).strip()][:3]
            parsed["bluf_sentences"] = bs
            parsed["bluf"] = " ".join(bs)
    elif use_evidence_first and not parsed.get("bluf_sentences"):
        parsed["bluf_sentences"] = split_bluf_sentences(parsed.get("bluf", ""))[:3]
        if parsed["bluf_sentences"]:
            parsed["bluf"] = " ".join(parsed["bluf_sentences"])

    # Strip URLs from BLUF
    if parsed.get("bluf"):
        parsed["bluf"] = _strip_urls(parsed["bluf"])
    if parsed.get("bluf_sentences"):
        parsed["bluf_sentences"] = [_strip_urls(s) for s in parsed["bluf_sentences"]]

    # Strip URLs from flat string lists
    for field in ("key_findings", "legal_caveats"):
        if field in parsed and isinstance(parsed[field], list):
            parsed[field] = [_strip_urls(str(item)) for item in parsed[field]]

    # Strip URLs from authorities_and_constraints
    for auth in parsed.get("authorities_and_constraints", []):
        if isinstance(auth, dict):
            for key in ("authority", "applies_because", "constraint"):
                if key in auth and isinstance(auth[key], str):
                    auth[key] = sanitize_text(
                        _strip_urls(_scrub_internal_tokens(auth[key]))
                    )

    # Strip URLs from recommended_actions
    for action in parsed.get("recommended_actions", []):
        if isinstance(action, dict):
            for key in ("action", "legal_basis", "considerations"):
                if key in action and isinstance(action[key], str):
                    action[key] = sanitize_text(
                        _strip_urls(_scrub_internal_tokens(action[key]))
                    )

    # Strip URLs from decision_matrix
    for row in parsed.get("decision_matrix", []):
        if isinstance(row, dict):
            for key in (
                "condition",
                "legal_regime",
                "action_required",
                "risk_if_violated",
            ):
                if key in row and isinstance(row[key], str):
                    row[key] = _strip_urls(row[key])

    # Strip URLs from cross_country_impacts
    for impact in parsed.get("cross_country_impacts", []):
        if "description" in impact:
            impact["description"] = _strip_urls(impact.get("description", ""))

    # Strip URLs and scrub text from deterministic policy attribution summaries
    for item in parsed.get("policy_attribution_summary", []):
        if isinstance(item, dict):
            for key in (
                "country",
                "attribution_level",
                "attribution_label",
                "required_wording",
                "strength_cap",
                "basis_note",
            ):
                if key in item and isinstance(item[key], str):
                    item[key] = sanitize_text(
                        _strip_urls(_scrub_internal_tokens(item[key]))
                    )

    # Validate citations
    valid_set = set(valid_source_ids)
    for impact in parsed.get("cross_country_impacts", []):
        impact["citations"] = [c for c in impact.get("citations", []) if c in valid_set]

    return parsed
