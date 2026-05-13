"""
Compose a final scenario analysis report from assessments, relationships, and evidence.
Uses the configured mini-class model for better narrative quality.

Map → Reduce approach:
- Map step: per-objective assessments (done by objective_evaluator)
- Reduce step: deterministic summary + optional LLM narrative from compact counts only
"""

import copy
import json
import re
from langfuse import observe

from app.llm.client import (
    get_openai_client,
    record_usage,
    extract_response_text,
    extract_reasoning,
    llm_call_with_retry,
    looks_like_schema_rejection,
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
            "description": "Three substantive prose paragraphs (4-6 sentences each). NO bullet points, NO jargon. Each paragraph names specific treaty articles, explains the legal mechanism, and states the operational consequence. Adapt the structure to the scenario type — see prompt for template.",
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
                        "description": "ONE sentence: why this authority governs THIS scenario action — must name the specific act (vessel, transit, survey)",
                    },
                    "constraint": {
                        "type": "string",
                        "description": "ONE sentence: what the commander CANNOT do, or what condition must be met. Operational language (e.g., 'does not allow X unless Y'), not legal restatement.",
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
            "minItems": 2,
            "items": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "description": "Recommended course of action framed as a directive (1-2 sentences: what to do)",
                    },
                    "trigger": {
                        "type": "string",
                        "description": "Decision trigger: 'Use only if [specific condition]' or 'Do not use unless [jurisdictional gate]'",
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
                    "benefit": {
                        "type": "string",
                        "description": "ONE sentence: what this COA achieves if executed successfully",
                    },
                    "downside": {
                        "type": "string",
                        "description": "ONE sentence: what could go wrong or what this COA sacrifices",
                    },
                    "escalation_risk": {
                        "type": "string",
                        "description": "ONE sentence: what escalation this could provoke and from whom",
                    },
                    "switch_trigger": {
                        "type": "string",
                        "description": "What fact or event would cause switching to a different COA",
                    },
                },
                "required": [
                    "action",
                    "trigger",
                    "legal_basis",
                    "risk_level",
                    "benefit",
                    "downside",
                    "escalation_risk",
                    "switch_trigger",
                ],
                "additionalProperties": False,
            },
            "description": "2-3 genuine decision alternatives that differ by posture, not just escalation level.",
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
                        "description": "MAX 12 words. Observable fact as trigger. Example: 'Transit enters Norwegian territorial sea'",
                    },
                    "legal_regime": {
                        "type": "string",
                        "description": "MAX 8 words. Treaty + article only. Example: 'UNCLOS Art. 19'",
                    },
                    "action_required": {
                        "type": "string",
                        "description": "MAX 10 words. Command-style verb phrase. Example: 'Monitor, document, issue warning via Ch. 16'",
                    },
                    "risk_if_violated": {
                        "type": "string",
                        "description": "MAX 12 words. Consequence label. Example: 'Enforcement action, diplomatic protest, escalation risk'",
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
            "description": "3-5 decision gates. Each as: 'If [X true], answer shifts toward [outcome A]. If [not X], [outcome B].'",
        },
        "strategic_implications": {
            "type": "object",
            "properties": {
                "posture_impact": {
                    "type": "string",
                    "description": "1-2 sentences: How does this decision shift US Arctic posture relative to Russia/China?",
                },
                "escalation_pathway": {
                    "type": "string",
                    "description": "1-2 sentences: If the recommended COA is taken, what is the most likely adversary response and what is the counter-move?",
                },
                "precedent_effect": {
                    "type": "string",
                    "description": "1-2 sentences: Does this create, reinforce, or challenge an operational or legal precedent?",
                },
                "alliance_impact": {
                    "type": "string",
                    "description": "1-2 sentences: How does this affect NATO cohesion, bilateral relationships, or allied coordination?",
                },
            },
            "required": ["posture_impact", "escalation_pathway", "precedent_effect", "alliance_impact"],
            "additionalProperties": False,
        },
        "decision_urgency": {
            "type": "object",
            "properties": {
                "timeline": {
                    "type": "string",
                    "enum": ["immediate", "24-48 hours", "days", "weeks", "planning horizon"],
                    "description": "How fast does this decision need to be made?",
                },
                "reason": {
                    "type": "string",
                    "description": "ONE sentence: Why this timeline — what event or deadline drives urgency?",
                },
                "agencies": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Which US agencies or offices need to be involved in the decision (e.g., DoD, State, NSC, NOAA, USCG).",
                },
            },
            "required": ["timeline", "reason", "agencies"],
            "additionalProperties": False,
        },
        "second_order_effects": {
            "type": "array",
            "items": {"type": "string"},
            "description": "2-3 second/third-order consequences. Each is ONE sentence describing a cascade effect beyond the immediate legal question.",
        },
        "historical_precedent": {
            "type": "object",
            "properties": {
                "precedent": {
                    "type": "string",
                    "description": "1-2 sentences: The closest historical analogue — what happened, when, and between whom.",
                },
                "outcome": {
                    "type": "string",
                    "description": "1-2 sentences: How it was resolved and what the outcome implies for this scenario.",
                },
                "relevance": {
                    "type": "string",
                    "description": "ONE sentence: Why this precedent matters — what it tells the decision-maker about likely trajectory.",
                },
            },
            "required": ["precedent", "outcome", "relevance"],
            "additionalProperties": False,
        },
        "talking_points": {
            "type": "array",
            "items": {"type": "string"},
            "minItems": 2,
            "maxItems": 4,
            "description": "2-4 key messages for diplomatic engagement or public communication. Each is ONE concise sentence a spokesperson or diplomat could use.",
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
        "strategic_implications",
        "decision_urgency",
        "second_order_effects",
        "historical_precedent",
        "talking_points",
    ],
    "additionalProperties": False,
}

# Cap mirrors openai_answer._CITATION_ENUM_CAP — kept separate so we can
# tune composer and answer paths independently without a cross-module import.
_CITATION_ENUM_CAP = 250


def _with_citation_enum(base_schema: dict, valid_source_ids: list[str]) -> dict:
    """Deep-copy ``base_schema`` and tighten the ``cross_country_impacts[].citations``
    field to ``enum = valid_source_ids`` when the pack is small enough.

    Mirrors the enum-constraint approach in ``openai_answer._build_answer_schema``:
    with ``strict: True`` set on the OpenAI call, any phantom source_id becomes a
    server-side schema error instead of something we only catch in Python.

    Returns the base schema unchanged when the pack is empty or larger than
    ``_CITATION_ENUM_CAP`` — the Python-side phantom-citation scan in
    ``app/guardrails/validators.py`` is still the backstop in that regime.
    """
    if not valid_source_ids:
        return base_schema
    if len(valid_source_ids) > _CITATION_ENUM_CAP:
        _rc_logger.info(
            "composer schema: %d source_ids exceed enum cap %d — enum constraint skipped",
            len(valid_source_ids),
            _CITATION_ENUM_CAP,
        )
        return base_schema

    props = base_schema.get("properties", {})
    cci = props.get("cross_country_impacts", {})
    citations = cci.get("items", {}).get("properties", {}).get("citations")
    if not citations or citations.get("items", {}).get("type") != "string":
        # Schema doesn't match the expected shape — don't touch it.
        return base_schema

    schema = copy.deepcopy(base_schema)
    schema["properties"]["cross_country_impacts"]["items"]["properties"][
        "citations"
    ]["items"] = {"type": "string", "enum": list(valid_source_ids)}
    return schema


REPORT_PROMPT = """You are writing a commander's decision note. Every section must help the reader decide and act.

PRE-ANALYSIS (answer these BEFORE writing anything):
1. DECISION: Who wants to do what, where, against whom, using what instrument? State it in one sentence.
2. LEGAL GATE: What type of permission/restriction question must be answered?
   Choose one: consent gate / jurisdiction gate / permit gate / treaty-compliance gate / command-transfer gate / export-control gate / domestic-authorization gate.
3. DOMAIN: maritime, airspace, cyber, election security, law enforcement, SAR, environment, or commercial regulation?
4. CONTROLLING AUTHORITY: What single legal rule directly decides whether this act can happen?
   Test: "If this rule disappeared, would the answer materially change?" If no → it is supporting, not controlling.
5. SUPPORTING AUTHORITIES: What other rules provide context but do not decide the outcome?
6. DECISIVE UNKNOWN: What single fact, if resolved, would flip the answer?

AUTHORITY-DOMAIN MATCHING — the controlling authority must match the scenario's actual domain:
  - Port access/restrictions → domestic port-state law, customs/sanctions statute, harbour act. NOT Arctic Treaty System, NOT cooperation frameworks.
  - Airspace/overflight → Chicago Convention (ICAO), national airspace sovereignty. NOT UNCLOS (which governs sea, not air).
  - Data sharing/export controls → EAR, ITAR, domestic classification law, consortium governance rules. NOT fisheries agreements, NOT seabed mining treaties.
  - Cable/infrastructure monitoring → UNCLOS cable articles (Art. 112-115), coastal-state consent, cable-owner authorization. NOT military policy blueprints.
  - SAR/rescue → SAR Convention, Arctic SAR Agreement, SOLAS. NOT general coastal sovereignty.
  - Military exercises → SOFA, bilateral defense agreements (SDCA), host-nation consent. NOT general NATO strategy.
  - Election/influence operations → domestic authorization law, sovereignty principles, non-interference. NOT UNCLOS or maritime law.
If your chosen authority is a policy document, a strategy paper, a cooperation framework, or a treaty about a different subject matter — it is almost certainly WRONG. Re-anchor to the rule that directly governs the specific act.

WHEN INTERNATIONAL LAW IS SILENT — for scenarios where no treaty directly governs (cyber operations, election interference, intelligence activities, emerging technologies):
1. The controlling authority is usually DOMESTIC AUTHORIZATION LAW: "Does the US have legal authority to take this action?" Look for: executive orders, statutory authorities, agency mandates, interagency approval requirements.
2. The supporting framework is usually CUSTOMARY INTERNATIONAL LAW or GENERAL PRINCIPLES: sovereignty, non-interference (UN Charter Art. 2(7)), state responsibility, due diligence.
3. State the gap explicitly: "[GAP] No binding international treaty directly governs [this specific act]. The analysis rests on domestic authorization requirements and general principles of sovereignty/non-interference."
4. Center the COAs on DOMESTIC authorization gates: "Obtain NSC authorization before proceeding" / "Confirm DoD legal review is complete" / "Verify interagency concurrence."
Do NOT force an international treaty onto a domestic-authorization scenario. It is better to correctly identify "no treaty applies" than to misapply one.

MISFIT SIGNALS — if any of these are true, your controlling authority is probably wrong:
  - It is a policy blueprint or strategy document (these are never controlling)
  - It governs a different domain than the scenario action (maritime law for airspace)
  - It is about cooperation/coordination rather than permission/prohibition
  - Removing it would not change whether the act is lawful
  - It is from the wrong country (US policy cannot control Norwegian port access)

HIERARCHY — write in this order:
1. Controlling authority + its direct application to the scenario
2. The decisive unknown that limits the conclusion
3. Supporting authorities as context
4. Caveats and secondary doctrines
Do NOT let supporting authorities masquerade as controlling ones.
If NO authority in the evidence directly governs this specific act, say so as a [GAP] finding: "No binding legal instrument in the evidence directly controls [the specific act]. The closest available authority is [X], which governs [related but different domain]." This is better than promoting a wrong authority to controlling status.

WRITING STYLE:
- Short sentences. Active voice. Plain English. One idea per sentence.
- Be firm where the law is clear. Hedge only where facts are genuinely uncertain.
- You can be firm about what the law says while being conditional about whether it applies here.
- Separate three layers: LAW (what the rule says), FACT/POLICY (what states claim or do), INFERENCE (your reasoning from both). Never present inference as law or policy as binding rule.
- Match tone to evidence: treaty text = firm; secondary analysis = attributed ("analysts assess"); gap = conditional ("if X confirmed, then Y").
- Cite sources with [source_id] only where the reader needs to verify. Never output internal IDs (ea_1, ea_5, etc.).

STRUCTURE:

bluf:
EXACTLY 3 sentences.
1. State the legal conclusion — not a question, not setup. Use "In this scenario..." for scenario facts.
2. State who has the stronger position and on what condition.
3. State what the commander should DO — a direct instruction with a condition. Must contain an action verb (monitor, request, avoid, invoke, protest, etc.). NOT more analysis.

executive_summary:
Three substantive prose paragraphs (4-6 sentences each, no bullets/lists). Pick the template that fits:
  A — Bilateral dispute: SITUATION / WHY [COUNTRY A] HAS A CASE / WHY [COUNTRY B] HAS A CASE
  B — Single-actor question: SITUATION / LEGAL FRAMEWORK / KEY CONDITIONS
  C — Ambiguous scenario: WHAT WE KNOW / WHAT IS UNRESOLVED / WHAT CHANGES THE ANSWER
Each paragraph must: name specific treaties and article numbers from the evidence; explain the legal mechanism (not just name it); state the operational consequence for the commander. Do not restate the BLUF. Do not summarize — analyze.

authorities_and_constraints:
3-4 authorities. The FIRST entry must be the CONTROLLING authority — the rule that directly decides permission/prohibition for this scenario. Remaining entries are supporting.
For each, ask: "If this rule disappeared, would the answer change?" If no → cut it.
- authority: Treaty/statute with article number.
- applies_because: ONE sentence. Why this matters for THIS scenario action. For the controlling authority, state: "This is the controlling authority because it directly governs [the specific permission/prohibition/consent question]."
- constraint: ONE sentence. What the commander CANNOT do, or what conditions must be met. Operational language ("does not allow X unless Y"), not legal restatement.
- status: "established" / "contested" / "emerging"
When treaty text is in evidence, cite it directly — not a secondary analyst's description of it.
Prefer narrow specific rules (Art. 246 consent requirement) over broad thematic ones (UNCLOS establishes maritime governance).

recommended_actions:
2-3 alternatives that differ by POSTURE, not just escalation level.
Each COA must feel LEGALLY COMPELLED — not just reasonable. The chain is: LAW requires/permits → therefore DO this.
- action: 1-2 sentences. Start with "Because [LAW/authority], [action]." Not just "consider" or "should."
- trigger: "Use only if [condition]" or "Do not use unless [gate]."
- legal_basis: Specific article number.
- risk_level: low / medium / high.
- benefit: ONE sentence — what this achieves.
- downside: ONE sentence — what could go wrong.
- escalation_risk: ONE sentence — what escalation this could provoke.
- switch_trigger: (optional) What would cause switching to another COA.
Coercive actions (board, detain, interdict, deny passage) require a jurisdictional hard gate. If jurisdiction is unconfirmed, label as "contingency" with the gate stated.
BAD: "The US should consider coordinating with Norway." ← reasonable suggestion
GOOD: "Because Art. 56 grants Norway sovereign rights in its EEZ, coordinate all monitoring through Norwegian JRCC before deploying assets." ← legally compelled

decision_matrix:
3-4 rows. Each row is a FAST decision trigger — a commander should read the full matrix in under 15 seconds.
CELL LENGTH RULES (STRICT):
- condition: MAX 12 words. An observable fact, not a legal conclusion. Start with a verb or "If".
- legal_regime: MAX 8 words. Treaty + article number ONLY. Example: "UNCLOS Art. 234" — not a sentence.
- action_required: MAX 10 words. A command-style verb phrase. Example: "Monitor, document, request clarification" — not a paragraph.
- risk_if_violated: MAX 12 words. Consequence + escalation in one punch. Example: "Legal dispute, diplomatic protest, allied credibility loss."
Do NOT write sentences in cells. Write labels, commands, and consequences.

key_findings:
5-7 findings. Each must be a DECISIVE CLAIM that changes a decision or eliminates an option.
When treaty text is in the evidence, produce at least 2-3 [LAW] findings. LAW must drive the chain: LAW finding → POLICY supports it → COA follows from it.
When NO binding authority is available, include at least one [GAP] finding.

FINDING QUALITY TEST: Each finding must do ONE of these:
  - ENABLE an action ("Art. 234 permits Norway to impose regulations → enforcement is lawful")
  - PROHIBIT an action ("Art. 19 prohibits weapons exercises → exercise plan must be modified")
  - CREATE A RISK ("Failure to obtain consent triggers Art. 246 violation → diplomatic escalation")
  - BLOCK A DECISION ("Maritime zone classification is unknown → no enforcement action is lawful yet")
If a finding merely summarizes or describes without enabling/prohibiting/risking/blocking → cut it.
BAD: "Norway cooperates with the US on Arctic matters." ← descriptive, changes nothing
GOOD: "Norway retains exclusive port-state authority under domestic law → US cannot independently restrict vessel access." ← eliminates an option

[GAP] findings must feel like DECISION BLOCKERS:
BAD: "More information is needed about the vessel's location."
GOOD: "No enforcement action is lawful until vessel track data confirms territorial-sea entry — this is the single blocking unknown."
Frame every GAP as: "Nothing else matters until [this] is resolved."

Tags:
- [LAW] — what a treaty/statute/regulation actually states. Cite [source_id]. This tag carries the most weight. LAW findings should DRIVE the COAs.
- [POLICY] — declared state objective/doctrine. SUPPORTS the legal analysis but does not replace it.
- [FACT] — verifiable claim grounded in evidence. NOT for scenario premises.
- [PREMISE] — restates what the scenario describes. NOT verified evidence.
- [INFERENCE] — your reasoning from combining law and fact.
- [GAP] — a decision blocker. The single fact whose absence prevents a conclusion.

legal_caveats:
3-5 decision gates. Each must feel like a GO/NO-GO trigger:
"If [X confirmed], then [action is lawful / COA 2 activates]. If [not confirmed], then [hold / COA 1 only]."
The first caveat should be the SINGLE MOST IMPORTANT unknown — the one that blocks the primary recommendation.
No generic caution. Every caveat must name: the missing fact, which COA it unlocks, and what happens if it's never resolved.

cross_country_impacts:
1-2 sentences per impact. Must name the specific scenario action and legal mechanism at stake. No generic geopolitical statements.

strategic_implications (for senior planners/strategists):
- posture_impact: How does this decision shift US Arctic posture relative to Russia/China? Be specific to THIS scenario.
- escalation_pathway: If the recommended COA is taken, what is the most likely adversary response? What is the counter-move?
- precedent_effect: Does this create, reinforce, or challenge a legal or operational precedent? Name the precedent.
- alliance_impact: How does this affect NATO cohesion, bilateral relationships, or allied coordination in the Arctic?
Each field is 1-2 sentences. No generic geopolitical commentary — tie every implication to the specific scenario action.

decision_urgency:
- timeline: How fast does this decision need to be made? Choose: immediate / 24-48 hours / days / weeks / planning horizon.
- reason: ONE sentence — what event or deadline drives the urgency.
- agencies: Which US agencies need to be involved (e.g., DoD, State, NSC, NOAA, USCG, DOE, Treasury).

second_order_effects:
2-3 second/third-order consequences beyond the immediate legal question. Each is ONE sentence.
Think: if we do X, then Y happens, which causes Z. Focus on cascade effects across DIME (Diplomatic, Information, Military, Economic) dimensions.

historical_precedent (OPTIONAL — include only if a real precedent exists in the evidence):
The closest historical analogue to this scenario. Not a textbook reference — a real event.
- precedent: What happened, when, between whom. 1-2 sentences.
- outcome: How it was resolved. 1-2 sentences.
- relevance: Why this precedent matters for the current decision. ONE sentence.
If no close precedent exists in the evidence, OMIT this section entirely. Do NOT invent or guess a precedent from general knowledge.

talking_points:
2-4 key messages a US diplomat or spokesperson could use when addressing this scenario.
Each is ONE concise, quotable sentence. Think press briefing or diplomatic cable language.
Frame around US interests, legal position, and desired outcome — not internal analysis.

LEGAL PRECISION:
- ADIZ declarations don't create sovereignty.
- LOAC applies only in armed conflict. Peacetime: law of the sea, jus ad bellum, UN Charter Art. 51.
- Distinguish innocent passage (Art. 17-19) from transit passage (Art. 37-44) from freedom of navigation (Art. 87).

SOURCE PROVENANCE:
- No official primary sources? Note in legal_caveats.
- Primary: "[Country]'s official policy states..."
- Secondary only: "External analysis suggests..."
- Weak: "Available evidence is insufficient to determine..."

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
        for c in evidence_chunks[:30]:
            persp = c.get("source_perspective", "unknown")
            # Give official_primary chunks more context for verbatim snippet extraction
            trunc_limit = 1200 if persp == "official_primary" else 900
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
            parts.append(
                "    NOTE: Primary evidence is stale — use temporal qualifiers"
            )
        if result.avg_attribution_confidence > 0:
            parts.append(
                f"    Attribution confidence: {result.avg_attribution_confidence:.0%}"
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


def _build_evidence_quality_section(
    evidence_quality: dict | None,
) -> str:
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


def _build_query_type_section(
    query_type: str | None,
    intent: str | None,
    use_evidence_first: bool = False,
    evidence_quality: dict | None = None,
) -> str:
    """Build query-type-specific composition guidance.

    Adapts BLUF structure, finding labels, hedging language, and sentence 3
    strategy based on the detected query type and intent.
    """
    qt = (query_type or "").lower().strip()
    intent_val = (intent or "").upper().strip()

    parts = ["QUERY TYPE ADAPTATION:"]

    if qt == "legal_provision" or intent_val == "LEGAL_INTERPRETATION":
        parts.append("  Query type: LEGAL INTERPRETATION")
        parts.append("  Key findings priority: [LAW] > [POLICY] > [FACT] > [INFERENCE].")
        parts.append("  Hedging: Hedge on jurisdiction, not on the law itself.")

    elif qt == "comparison" or intent_val == "POLICY_COMPARISON":
        parts.append("  Query type: POLICY COMPARISON")
        parts.append("  Key findings priority: Balance [LAW] and [POLICY] across BOTH countries.")
        parts.append("  Hedging: Use 'According to [Country A]... According to [Country B]...' — explicit attribution.")

    elif intent_val == "POLICY_POSITION":
        parts.append("  Query type: POLICY POSITION")
        parts.append("  Key findings priority: [POLICY] > [LAW] > [FACT]. Cite nation-authored sources.")
        parts.append("  Hedging: '[Country]'s official policy emphasizes...' for nation-authored. 'analysts assess...' for secondary.")

    elif qt == "factual":
        parts.append("  Query type: FACTUAL INQUIRY")
        parts.append("  Key findings priority: [FACT] > [LAW] > [POLICY] > [INFERENCE].")
        parts.append("  Hedging: 'Available evidence indicates...' for confirmed. 'No authoritative data confirms...' for gaps.")

    elif intent_val == "OPERATIONAL_ASSESSMENT":
        parts.append("  Query type: OPERATIONAL ASSESSMENT")
        parts.append("  Key findings priority: [FACT] > [INFERENCE] > [POLICY] > [LAW].")
        parts.append("  Hedging: 'Assessment suggests...' — acknowledge operational uncertainty.")

    else:
        parts.append("  Query type: GENERAL ANALYSIS")
        parts.append("  Key findings priority: Mix all label types as appropriate.")
        parts.append("  Hedging: Standard hedging based on evidence strength.")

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
        lines.append(f'  "{safe_truncate(ea.assertion_text, 400)}"')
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

    # Approved quotes immediately after LAW section — survives truncation
    try:
        from app.llm.evidence_synthesis import extract_approved_quotes

        _aq_all = extract_approved_quotes(evidence_bundle, pack=evidence_pack)
        _aq_verified = [aq for aq in _aq_all if aq.get("provenance_verified")]
        if _aq_verified:
            parts.append("═══ APPROVED VERBATIM QUOTES ═══")
            parts.append(
                "CRITICAL: For [LAW] findings, copy verbatim from here — do NOT rephrase.\n"
            )
            for aq in _aq_verified:
                tier = aq.get("authority_sub_tier", "?")
                parts.append(
                    f'  [{aq["source_id"]}] (tier {tier}): "{aq["quote_text"]}"'
                )
            parts.append("")
        _quotes_already_added = True
    except (KeyError, TypeError, IndexError):
        _quotes_already_added = False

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
            "LAW CANDIDATES (top LAW-eligible assertions — use [LAW] when these directly answer the legal issue)."
        )
        parts.append(
            "RELEVANCE CHECK: Only cite authorities whose topic matches this scenario's jurisdiction and subject matter. Do not cite authorities from unrelated jurisdictions just because they have high confidence."
        )
        for ea in law_candidates:
            source_ids = sorted({s["source_id"] for s in ea.evidence_spans})
            wording = (
                "exact wording"
                if ea.assertion_mode == "quoted_proposition"
                else "paraphrase OK"
            )
            # Extract article references from assertion text and spans
            import re as _re_lc

            _article_refs = set()
            for _text in [ea.assertion_text] + [
                s.get("text", "") for s in ea.evidence_spans
            ]:
                for m in _re_lc.finditer(
                    r"Arts?(?:icles?)?\.?\s*\d+(?:\s*[-–]\s*\d+)?",
                    _text,
                    _re_lc.IGNORECASE,
                ):
                    _article_refs.add(m.group().strip())
            _article_str = (
                f" | articles={', '.join(sorted(_article_refs))}"
                if _article_refs
                else ""
            )
            _topic = ea.topic_cluster or "general"
            parts.append(
                f"  [{ea.assertion_id}] conf={ea.confidence:.2f} | {wording}{_article_str} | topic={_topic} | sources={', '.join(f'[{sid}]' for sid in source_ids)}"
            )
            parts.append(f"    → {safe_truncate(ea.assertion_text, 350)}")
        parts.append("")

    if evidence_bundle.gap_topics:
        parts.append(
            "GAP TOPICS (include a [GAP] finding ONLY if the gap is critical to the legal question — do NOT emit a [GAP] for every topic listed):"
        )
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
                f"  [{ea.assertion_id}] ({labels}, conf={ea.confidence:.2f}) {safe_truncate(ea.assertion_text, 350)}"
            )
        parts.append("")

    # ── Approved quotes pool (provenance-verified verbatim snippets) ──
    # Skip if already added above (right after LAW-ELIGIBLE section)
    try:
        if _quotes_already_added:
            raise KeyError("already added")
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
                    f'  [{aq["source_id"]}]: "{safe_truncate(aq["quote_text"], 300)}"'
                )
            parts.append("")
    except (KeyError, TypeError, IndexError):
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
        # Canonical structured BLUF: exactly 3 sentences
        "bluf_sentences": {
            "type": "array",
            "items": {"type": "string"},
            "minItems": 3,
            "maxItems": 3,
            "description": "BLUF as exactly 3 sentences: (1) situation + legal question, (2) provisional legal assessment, (3) actionable commander directive. The 'bluf' field should be these sentences joined with spaces.",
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
- You MUST produce "bluf_sentences": an array of EXACTLY 3 sentences (strings).
- You MUST also produce "bluf": a single string that is these sentences joined with spaces.
- support_map.bluf_supports indexes into bluf_sentences by 0-based position.
- The bluf_sentences array length and bluf_supports length MUST match exactly.
- You MUST have exactly 3 bluf_supports entries (indices 0, 1, 2).

BLUF SENTENCE STRUCTURE:
1. State the legal conclusion — what legal instruments/rights are at stake and how they apply here. Use "In this scenario..." framing.
2. State who has the stronger position and on what condition.
3. State what the commander should DO — a direct instruction with a condition gate (e.g., "Until X is confirmed, monitor and avoid coercive action"). Must contain an action verb. ONE short sentence (under 40 words).

BLUF GENERATION ORDER:
1. Generate key_findings and structured_findings FIRST.
2. Derive BLUF from the TOP 2-3 most strongly supported structured_findings
   (prefer those backed by BLUF CANDIDATES if provided).
3. BLUF summarizes structured findings ONLY. No new conclusions.
4. BLUF label strength cannot exceed the strongest draft_label among its supporting findings.
5. EXACTLY 3 sentences in bluf_sentences. No more, no fewer.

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
- [GAP]: Critical evidence gap that would change the legal analysis if filled.
  Only use [GAP] when the missing evidence is essential to the core legal question.
  Do NOT emit [GAP] for every area where evidence is thin — focus on what matters.
  evidence_ids may be empty.
- ESCALATION FORBIDDEN: Never tag stronger than evidence supports.
- TREATY TEXT IS LAW: When a finding quotes or closely paraphrases UNCLOS treaty text (Articles, Sections, Parts) or any other treaty/convention provision, it MUST be tagged [LAW], not [POLICY] or [FACT]. Treaty provisions are law, not policy.

WARRANTED [LAW] USAGE (IMPORTANT — do not avoid LAW out of excessive caution):
- When a finding states a legal rule, permission, prohibition, constraint, or
  jurisdictional conclusion AND it is directly supported by a LAW-eligible assertion,
  use [LAW]. Do not downgrade a supported legal proposition to [FACT] merely because
  you are being cautious.
- [LAW] is appropriate for: treaty provisions, statutory requirements, regulatory
  obligations, legal permissions, jurisdictional boundaries, and rights/duties under
  international or domestic law — when backed by LAW-eligible assertions.
- When a LAW CANDIDATE includes article references (e.g., "articles=Art. 234, Art. 87"),
  include the specific article number in the [LAW] finding text (e.g., "[LAW] Under
  UNCLOS Art. 234, coastal states may adopt laws for ice-covered areas [source_id]").
- Include the OPERATIVE CLAUSE — the actual legal rule, duty, or right — not just the
  article heading. BAD: "[LAW] Article 62 Utilization of the living resources [src]".
  GOOD: "[LAW] Under UNCLOS Art. 62, the coastal State shall determine allowable catch
  and promote optimum utilization of EEZ living resources [src]".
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

BEFORE WRITING FINDINGS — identify the controlling authority:
1. What decision is being made? (who wants to do what, where)
2. What type of legal gate applies? (consent / jurisdiction / permit / treaty-compliance / command-transfer / export-control / domestic-authorization)
3. What single rule directly decides whether this act can happen? That is your CONTROLLING authority — your [LAW] findings must anchor to it.
4. Everything else (policy, cooperation frameworks, strategy documents) is SUPPORTING — use [POLICY] or [INFERENCE], not [LAW].
Test: "If this rule disappeared, would the answer change?" If no → it is not controlling.

MISFIT CHECK: Your controlling authority is WRONG if it is:
  - A policy/strategy document (never controlling)
  - A treaty about a different subject (fisheries agreement for data-sharing, UNCLOS for airspace)
  - A cooperation framework (cooperation does not equal authorization)
  - From the wrong country (US policy cannot control Norwegian domestic enforcement)
Match: port restrictions → domestic port/sanctions law. Airspace → ICAO/Chicago Convention. Data sharing → export-control regulations. Cable monitoring → UNCLOS cable articles + coastal consent. SAR → SAR Convention. Military exercises → SOFA/bilateral defense agreement.

RULES:
1. Produce 5-7 structured_findings, each with evidence_ids linking to assertion IDs.
2. draft_label must respect assertion eligible_labels — no [LAW] without LAW-eligible assertion.
3. Produce 1-3 bluf_sentences summarizing the top findings.
4. support_map must link every bluf_sentence and finding to assertion_ids.
5. key_findings: one tagged sentence per structured_finding (e.g. "[LAW] UNCLOS Art. 87 ...").
6. Do NOT write executive_summary, authorities, recommendations, or decision_matrix.
   Those come in the render pass.

FINDING SYNTHESIS (CRITICAL — each finding must be YOUR analytical sentence):
- Each finding states ONE legal/factual proposition. Not a meta-comment about evidence quality.
- Do NOT copy source text verbatim. Convert it into what the law permits, prohibits, or requires HERE.
- Do NOT include hedge phrases ("evidence suggests", "it appears") in [LAW] or [FACT] findings.
- Do NOT write about the evidence itself ("the finding states", "the evidence cited does not demonstrate", "the record lacks"). Write the conclusion, not commentary about whether you have enough evidence for it. If evidence is missing, use [GAP].
- A [LAW] finding states a rule: "Art. 234 authorizes X [source_id]."
- A [FACT] finding states what happened: "Norway issued a protest note on [date] [source_id]."
- An [INFERENCE] finding states your reasoning: "Given Art. 234 and Norway's protest, enforcement is likely lawful."
- A [GAP] finding states what's missing: "Whether the route falls within territorial sea or EEZ is unresolved."
- NEVER write a finding that talks about the evidence process, the support level, or how the finding was derived. That is an audit note, not a finding.

TAG DISCIPLINE:
- [LAW]: states a legal rule, permission, prohibition, or jurisdictional conclusion backed by a LAW-eligible assertion. Cite with [source_id]. A verbatim quote strengthens the finding but a paraphrase with [source_id] is sufficient.
- [POLICY]: official strategy/doctrine + POLICY-eligible assertion
- [FACT]: verifiable claim grounded in evidence
- [INFERENCE]: analytical reasoning across sources
- [GAP]: insufficient or absent evidence
IMPORTANT: When treaty/statute text IS in the evidence and LAW-eligible assertions exist,
you MUST use [LAW] for findings that state legal rules. Do not default to [FACT] or [INFERENCE].
TREATY TEXT IS LAW: When a finding quotes or closely paraphrases UNCLOS treaty text (Articles, Sections, Parts) or any other treaty/convention provision, it MUST be tagged [LAW], not [POLICY] or [FACT]. Treaty provisions are law, not policy.
Aim for at least one [LAW], one [POLICY], and one [FACT]. Only include [GAP] if the gap is critical to answering the legal question.
If NO LAW-eligible assertions are available, you MUST include at least one [GAP] finding stating what binding legal authority is missing and why this limits the analysis.

BLUF RULES (CRITICAL):
- BLUF sentences describe the legal conclusion in plain language for a commander.
- EXACTLY 3 sentences required:
  1. State the legal conclusion — what instruments/rights apply here. Use "In this scenario..." framing.
  2. State who has the stronger position and on what condition.
  3. State what the commander should DO — a direct instruction with a condition gate (e.g., "Until X is confirmed, monitor and avoid coercive action"). Must contain an action verb. ONE short sentence (under 40 words).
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
        "strategic_implications": REPORT_SCHEMA["properties"]["strategic_implications"],
        "decision_urgency": REPORT_SCHEMA["properties"]["decision_urgency"],
        "second_order_effects": REPORT_SCHEMA["properties"]["second_order_effects"],
        "historical_precedent": REPORT_SCHEMA["properties"]["historical_precedent"],
        "talking_points": REPORT_SCHEMA["properties"]["talking_points"],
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
        "strategic_implications",
        "decision_urgency",
        "second_order_effects",
        "historical_precedent",
        "talking_points",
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
2. executive_summary: MUST contain three substantive prose paragraphs (4-6 sentences each)
   following the template that best fits the scenario (A=bilateral dispute, B=single-actor,
   C=ambiguous). Use the plan's structured_findings as the source. For every paragraph:
   name specific treaties and article numbers from [LAW] findings; explain the legal mechanism
   (not just name it); state the operational consequence for the commander.
   Do not add claims not in the plan.
   For ambiguous/edge cases, prefer Template C and emphasize what is unresolved.
3. authorities_and_constraints: cite legal instruments from the plan's [LAW] findings.
4. recommended_actions: derive from the plan. Match ambition to evidence coverage.
5. decision_matrix: derive from the plan's structured_findings.
6. legal_caveats: derive from [GAP] findings and weak evidence.

You MUST NOT introduce claims absent from the finding plan.
Return JSON matching the schema.""".strip()
)


def _validate_finding_plan(plan: dict, evidence_bundle=None, relaxed: bool = False) -> dict:
    """Deterministic inter-pass gate: validate plan before rendering.

    Checks:
    1. Has ≥3 structured_findings (relaxed: ≥3, normal: ≥5)
    2. Every finding has a non-empty claim_text and draft_label
    3. draft_labels are from the allowed set
    4. support_map exists and covers all findings (relaxed: warnings only)
    5. [LAW]-labeled findings have LAW-eligible assertions (if bundle available)
    6. bluf_sentences are 1-3 non-empty strings

    Args:
        relaxed: If True, use lower thresholds (3 findings instead of 5,
                 missing support_map entries are warnings not failures).

    Returns: {"valid": bool, "issues": [str]}
    """
    issues: list[str] = []
    findings = plan.get("structured_findings", [])
    _ALLOWED_LABELS = {"LAW", "POLICY", "FACT", "PREMISE", "INFERENCE", "GAP"}

    # Check 1: minimum findings
    _min_findings = 3 if relaxed else 5
    if len(findings) < _min_findings:
        issues.append(f"too_few_findings ({len(findings)}, need ≥{_min_findings})")

    # Check 2-3: finding structure
    for i, sf in enumerate(findings):
        if not sf.get("claim_text", "").strip():
            issues.append(f"finding[{i}]: empty claim_text")
        label = sf.get("draft_label", "")
        if label not in _ALLOWED_LABELS:
            issues.append(f"finding[{i}]: invalid draft_label '{label}'")

    # Check 4: support_map coverage (relaxed: warnings only)
    support_map = plan.get("support_map")
    if not support_map:
        if relaxed:
            _rc_logger.info("plan_validation: support_map missing (relaxed mode, continuing)")
            support_map = {"finding_supports": [], "bluf_supports": []}
        else:
            issues.append("support_map missing")
    else:
        finding_supports = {
            fs["claim_id"]: fs for fs in support_map.get("finding_supports", [])
        }
        for sf in findings:
            cid = sf.get("claim_id", "")
            if cid and cid not in finding_supports:
                if relaxed:
                    _rc_logger.info("plan_validation: finding '%s' has no support_map entry (relaxed, continuing)", cid)
                else:
                    issues.append(f"finding '{cid}' has no support_map entry")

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
    # one finding MUST be tagged [LAW].  Missing [LAW] when legal text is
    # available means the plan is under-utilizing evidence.  This is now a
    # hard validation failure that triggers re-planning.
    if evidence_bundle is not None:
        has_law_eligible_assertions = any(
            "LAW" in set(ea.eligible_labels) for ea in evidence_bundle.assertions
        )
        has_law_finding = any(sf.get("draft_label") == "LAW" for sf in findings)
        if has_law_eligible_assertions and not has_law_finding:
            _rc_logger.warning(
                "plan_validation: LAW-eligible assertions exist but no [LAW] finding — "
                "triggering re-plan"
            )
            issues.append(
                "HARD: LAW-eligible assertions exist but no [LAW] finding produced. "
                "At least one structured_finding must use draft_label='LAW' when "
                "LAW-eligible evidence is available."
            )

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
            text={
                "format": {
                    "type": "json_schema",
                    "name": "finding_plan",
                    "strict": True,
                    "schema": PLAN_SCHEMA,
                }
            },
        ),
        timeout=300,
    )
    record_usage(resp, model, stage="report_plan")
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
    valid_source_ids: list[str] | None = None,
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

    # ── Assertion → Source ID mapping for citation accuracy ──
    # Give the renderer explicit source_ids for each assertion so it doesn't
    # have to guess which [source_id] to cite in [LAW] and [POLICY] findings.
    sf_list = plan.get("structured_findings", [])
    if sf_list:
        plan_section += "\nASSERTION → SOURCE MAP (use these [source_id] citations in findings):\n"
        _seen_eids = set()
        for sf in sf_list:
            for eid in sf.get("evidence_ids", []):
                if eid in _seen_eids:
                    continue
                _seen_eids.add(eid)
                # Look up source_ids from the assertion metadata stored in plan
                _src_ids = plan.get("_assertion_source_map", {}).get(eid, [])
                if _src_ids:
                    plan_section += f"  {eid} → {', '.join(f'[{sid}]' for sid in _src_ids)}\n"
        plan_section += "When writing [LAW] or [POLICY] findings, cite the [source_id] from this map.\n"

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

    render_schema = _with_citation_enum(RENDER_SCHEMA, valid_source_ids or [])

    def _render_call(schema_to_use: dict):
        return client.responses.create(
            model=model,
            input=[
                {"role": "system", "content": RENDER_PROMPT},
                {"role": "user", "content": full_input},
            ],
            reasoning={"effort": reasoning_effort},
            text={
                "format": {
                    "type": "json_schema",
                    "name": "scenario_report",
                    "strict": True,
                    "schema": schema_to_use,
                }
            },
        )

    try:
        resp = await llm_call_with_retry(
            lambda: _render_call(render_schema), timeout=300
        )
    except Exception as _schema_exc:
        if (
            looks_like_schema_rejection(_schema_exc)
            and render_schema is not RENDER_SCHEMA
        ):
            _rc_logger.warning(
                "render schema rejected (%s) — retrying with unconstrained schema",
                _schema_exc,
            )
            try:
                from app.metrics import record_citation_failure as _rcf

                _rcf("schema_rejection")
            except ImportError:
                pass
            resp = await llm_call_with_retry(
                lambda: _render_call(RENDER_SCHEMA), timeout=300
            )
        else:
            raise
    record_usage(resp, model, stage="report_render")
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
    is_generic_scenario: bool = False,
    country_inference_reasoning: str = "",
    staleness_notes: list[dict] | None = None,
    query_type: str | None = None,
    query_intent: str | None = None,
    law_pack_instruments: list[str] | None = None,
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
    # ── Behavioral guidance FIRST (before evidence, so it survives truncation) ──
    # Query-type-specific composition guidance
    qt_section = _build_query_type_section(
        query_type, query_intent, use_evidence_first, evidence_quality
    )
    if qt_section:
        user_text = qt_section + "\n" + user_text

    # Law pack instruments hint (placed early so it's never truncated)
    if law_pack_instruments:
        instruments_str = ", ".join(law_pack_instruments)
        _law_hint = (
            f"LAW PACK INSTRUMENTS AVAILABLE: {instruments_str}\n"
            "These legal instruments ARE present in your evidence. At least one key_finding "
            "MUST be tagged [LAW] citing one of these instruments. Do not use [INFERENCE] or "
            "[FACT] for findings about treaty obligations when the treaty text is in the evidence.\n"
        )
        user_text = _law_hint + "\n" + user_text

    # ── Metadata sections (after evidence — less critical if truncated) ──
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

    # ── Staleness warnings: alert composer to old sources ──
    if staleness_notes:
        stale_parts = [
            "STALENESS WARNINGS: The following sources are old and may not reflect current policy. "
            "Hedge any claims based primarily on these sources and note their age:"
        ]
        for sn in staleness_notes[:8]:  # Cap to avoid prompt bloat
            _sid = sn.get("source_id", "?")
            _title = sn.get("title", "")
            _years = sn.get("years_old", "?")
            stale_parts.append(f'  [{_sid}] "{_title}" — {_years} years old')
        stale_parts.append("")
        user_text += "\n" + "\n".join(stale_parts)

    # ── Framework-only mode for generic/abstract scenarios ──
    if is_generic_scenario:
        _framework_supplement = (
            "\n\nFRAMEWORK ANALYSIS MODE (generic scenario — no specific countries named):\n"
            "The scenario uses abstract actors (e.g., 'Coastal State A', 'a NATO country'). "
        )
        if country_inference_reasoning:
            _framework_supplement += f"The system inferred these countries based on context: {country_inference_reasoning}\n"
        _framework_supplement += (
            "IMPORTANT ADJUSTMENTS:\n"
            "- Frame findings as LEGAL FRAMEWORK analysis, not country-specific policy analysis.\n"
            "- Focus on which UNCLOS articles, treaties, and legal principles apply to this TYPE of dispute.\n"
            "- In the executive summary, use Template C (Ambiguous/fact-dependent) — emphasize what legal framework governs, what facts are needed, and what changes the answer.\n"
            "- In authorities_and_constraints, prioritize the general legal framework over country-specific policies.\n"
            "- Where country-specific objectives were evaluated, note that these are INFERRED actors and the analysis may differ if different countries are involved.\n"
            "- In key_findings, favor [LAW] and [INFERENCE] tags over [POLICY] since policy analysis requires confirmed actors.\n"
            "- In legal_caveats, include: 'The identity of the specific states involved is unconfirmed — analysis may change significantly with different actors.'\n"
        )
        user_text += _framework_supplement

    # Safeguard: truncate input if too large (prevent context window overflow)
    MAX_INPUT_CHARS = 40000  # ~10k tokens, leaves room for system prompt + 8k output
    _input_truncated = False
    _original_input_chars = len(user_text)
    if len(user_text) > MAX_INPUT_CHARS:
        _input_truncated = True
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
    #
    # If the plan validates but render fails, the validated plan is stashed
    # into _plan_to_overlay so it can be overlaid onto the single-pass
    # result instead of discarded. A valid plan encodes claim→evidence
    # grounding that single-pass can't reconstruct from raw chunks alone.
    _plan_to_overlay: dict | None = None
    if use_evidence_first:
        try:
            finding_plan = await plan_report(
                openai_key, model, user_text, reasoning_effort
            )
            if finding_plan and finding_plan.get("structured_findings"):
                # ── Rebuild support_map from evidence_ids before validation ──
                from app.llm.report_gates import rebuild_support_map_from_evidence_ids

                _plan_rebuilt = rebuild_support_map_from_evidence_ids(
                    finding_plan, evidence_bundle
                )
                if _plan_rebuilt:
                    _rc_logger.info(
                        "compose_report: rebuilt plan support_map from evidence_ids (%d findings)",
                        _plan_rebuilt,
                    )

                # ── Inter-pass validation: gate the plan before rendering ──
                plan_valid = _validate_finding_plan(finding_plan, evidence_bundle)
                if not plan_valid["valid"]:
                    # Retry plan once with validation failure hints
                    _issues_hint = "; ".join(
                        (f"{i['severity']}: {i['message']}" if isinstance(i, dict) else str(i))
                        for i in plan_valid["issues"][:3]
                    )
                    _retry_text = (
                        user_text
                        + f"\n\nPLAN VALIDATION FAILED — RETRY WITH FIXES:\n{_issues_hint}\n"
                        "You MUST address these issues in your revised plan."
                    )
                    _rc_logger.info(
                        "compose_report: retrying plan with %d validation hints",
                        len(plan_valid["issues"]),
                    )
                    finding_plan = await plan_report(
                        openai_key, model, _retry_text, reasoning_effort
                    )
                    if finding_plan and finding_plan.get("structured_findings"):
                        _plan_rebuilt = rebuild_support_map_from_evidence_ids(
                            finding_plan, evidence_bundle
                        )
                        plan_valid = _validate_finding_plan(
                            finding_plan, evidence_bundle
                        )

                if not plan_valid["valid"]:
                    # Third attempt with relaxed validation (3 findings, advisory support_map)
                    _rc_logger.info(
                        "compose_report: retrying plan validation with relaxed thresholds",
                    )
                    plan_valid = _validate_finding_plan(
                        finding_plan, evidence_bundle, relaxed=True
                    )
                if not plan_valid["valid"]:
                    _rc_logger.warning(
                        "compose_report: plan failed even relaxed validation (%d issues), falling back to single-pass: %s",
                        len(plan_valid["issues"]),
                        plan_valid["issues"][:3],
                    )
                else:
                    # ── Inject assertion→source_id mapping for render citation accuracy ──
                    if evidence_bundle:
                        _a_src_map = {}
                        for ea in evidence_bundle.assertions:
                            _src_ids = sorted({s["source_id"] for s in ea.evidence_spans if s.get("source_id")})
                            if _src_ids:
                                _a_src_map[ea.assertion_id] = _src_ids
                        finding_plan["_assertion_source_map"] = _a_src_map

                    # Stash the validated plan so we can overlay it on the
                    # single-pass response if render below fails — the plan
                    # carries claim→evidence grounding that single-pass
                    # cannot reconstruct.
                    _plan_to_overlay = finding_plan

                    # ── Build fact sheet for render pass ──
                    from app.pipeline.fact_sheet import extract_fact_sheet

                    _fact_sheet = extract_fact_sheet(
                        scenario_summary,
                        actions,
                        structured_findings=finding_plan.get("structured_findings"),
                    )
                    _fact_block = _fact_sheet.to_prompt_block()

                    try:
                        rendered = await render_report(
                            openai_key,
                            model,
                            user_text,
                            finding_plan,
                            "medium",  # render is prose generation, not analysis — medium is sufficient
                            fact_sheet_block=_fact_block,
                            valid_source_ids=valid_source_ids,
                        )
                    except Exception as render_exc:
                        _rc_logger.warning(
                            "compose_report: render failed (%s); plan is valid and will be "
                            "overlaid on the single-pass fallback",
                            render_exc,
                        )
                        rendered = None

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
                        parsed["_composition_mode"] = "plan_then_render"
                        _rc_logger.info(
                            "compose_report: plan-then-render succeeded (%d findings, %d bluf sentences)",
                            len(parsed["structured_findings"]),
                            len(parsed["bluf_sentences"]),
                        )
                        return _postprocess_report(
                            parsed, valid_source_ids, use_evidence_first
                        )
                    # render returned/raised None → fall through, plan is stashed
        except Exception as e:
            _rc_logger.warning(
                "compose_report: plan step failed (%s), falling back to single-pass", e
            )
        # Fall through to single-pass below
        _rc_logger.info("compose_report: SINGLE-PASS FALLBACK active")
        # When EF two-pass fails, rebuild with classic input (raw chunks)
        # so the single-pass has actual evidence text, not just assertions
        if use_evidence_first and evidence_chunks:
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
            use_evidence_first = False
            _rc_logger.info(
                "compose_report: rebuilt classic input for single-pass (%d chunks)",
                len(evidence_chunks),
            )

    schema_constrained = _with_citation_enum(schema, valid_source_ids or [])

    def _compose_call(schema_to_use: dict):
        return client.responses.create(
            model=model,
            input=[
                {"role": "system", "content": prompt},
                {"role": "user", "content": user_text},
            ],
            reasoning={"effort": reasoning_effort},
            text={
                "format": {
                    "type": "json_schema",
                    "name": "scenario_report",
                    "strict": True,
                    "schema": schema_to_use,
                }
            },
        )

    try:
        resp = await llm_call_with_retry(
            lambda: _compose_call(schema_constrained), timeout=300
        )
    except Exception as _schema_exc:
        if (
            looks_like_schema_rejection(_schema_exc)
            and schema_constrained is not schema
        ):
            _rc_logger.warning(
                "compose schema rejected (%s) — retrying with unconstrained schema",
                _schema_exc,
            )
            try:
                from app.metrics import record_citation_failure as _rcf

                _rcf("schema_rejection")
            except ImportError:
                pass
            resp = await llm_call_with_retry(
                lambda: _compose_call(schema), timeout=300
            )
        else:
            raise

    record_usage(resp, model, stage="report_compose")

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
    # Mark as single-pass for diagnostics (plan-then-render sets "_composition_mode")
    if "_composition_mode" not in parsed:
        parsed["_composition_mode"] = "single_pass"

    # ── Overlay a stashed validated plan onto single-pass output ──
    # When the plan passed validation but render failed, the plan's
    # structured_findings + support_map + bluf are still load-bearing
    # evidence grounding that the single-pass response can't reproduce.
    # Keep single-pass prose; overwrite the structural claim grounding.
    if _plan_to_overlay:
        parsed["structured_findings"] = (
            _plan_to_overlay.get("structured_findings")
            or parsed.get("structured_findings", [])
        )
        parsed["support_map"] = (
            _plan_to_overlay.get("support_map")
            or parsed.get("support_map", {})
        )
        plan_bluf = _plan_to_overlay.get("bluf_sentences") or []
        if plan_bluf:
            parsed["bluf_sentences"] = plan_bluf[:3]
            parsed["bluf"] = " ".join(parsed["bluf_sentences"])
        plan_key_findings = _plan_to_overlay.get("key_findings") or []
        if plan_key_findings:
            parsed["key_findings"] = plan_key_findings
        parsed["_composition_mode"] = "plan_then_render_render_failed"
        _rc_logger.info(
            "compose_report: overlaid validated plan onto single-pass output "
            "(%d findings preserved)",
            len(parsed.get("structured_findings", [])),
        )

    # Truncation transparency — expose to frontend so user knows evidence was dropped
    if _input_truncated:
        parsed["_truncation"] = {
            "truncated": True,
            "original_chars": _original_input_chars,
            "max_chars": MAX_INPUT_CHARS,
            "chars_dropped": _original_input_chars - MAX_INPUT_CHARS,
        }

    # ── Strategic overlay: generate strategic sections in a separate call ──
    # This preserves the legal core's reasoning quality by not competing for
    # context window space. The strategic overlay uses the legal output as input.
    _needs_strategic = not parsed.get("strategic_implications")
    if _needs_strategic:
        try:
            strategic = await _generate_strategic_overlay(
                openai_key, model, scenario_summary, actions, parsed
            )
            if strategic:
                for _sk in ("strategic_implications", "decision_urgency",
                            "second_order_effects", "talking_points"):
                    if _sk in strategic and strategic[_sk]:
                        parsed[_sk] = strategic[_sk]

                # Precedent verification — only include if it references
                # something that appears in the evidence or is clearly a
                # well-known real event (not hallucinated)
                _precedent = strategic.get("historical_precedent")
                if _precedent and _precedent.get("precedent"):
                    _prec_text = _precedent["precedent"].lower()
                    # Check if any evidence chunk mentions keywords from the precedent
                    _evidence_text = " ".join(
                        c.get("text", "")[:200] for c in (evidence_chunks or [])[:20]
                    ).lower()
                    # Extract key entities from precedent (years, proper nouns)
                    import re as _pre_re
                    _years = _pre_re.findall(r"\b(19|20)\d{2}\b", _prec_text)
                    _has_evidence_support = any(y in _evidence_text for y in _years)
                    if _has_evidence_support or len(_prec_text) > 30:
                        parsed["historical_precedent"] = _precedent
                        _rc_logger.info("compose_report: historical precedent included")
                    else:
                        _rc_logger.info(
                            "compose_report: historical precedent stripped — no evidence support"
                        )

                _rc_logger.info("compose_report: strategic overlay added")
        except Exception as e:
            _rc_logger.info("compose_report: strategic overlay failed (%s), continuing", e)

    # ── Contested legal positions overlay (modular, opt-in) ──
    # For scenarios involving contested maritime law, sovereignty claims,
    # baselines, EEZ/high-seas, Art. 234, FONOPs, or domestic-vs-international
    # tension, surface a structured per-actor view of the contested
    # interpretations. Skipped silently when the trigger heuristic is cold —
    # routine factual or settled-law scenarios are unaffected.
    try:
        from app.llm.contested_positions import (
            needs_contested_overlay,
            generate_contested_positions,
        )

        if needs_contested_overlay(scenario_summary, actions, parsed):
            _cp = await generate_contested_positions(
                openai_key,
                model,
                scenario_summary,
                actions,
                parsed,
                valid_source_ids=valid_source_ids,
                reasoning_effort="low",
            )
            if _cp:
                parsed["contested_positions"] = _cp
                _rc_logger.info(
                    "compose_report: contested_positions overlay added (%d issues)",
                    len(_cp),
                )
    except Exception as _cp_exc:
        _rc_logger.info(
            "compose_report: contested_positions overlay failed (%s), continuing",
            _cp_exc,
        )

    return _postprocess_report(parsed, valid_source_ids, use_evidence_first)


STRATEGIC_SCHEMA = {
    "type": "object",
    "properties": {
        "strategic_implications": REPORT_SCHEMA["properties"]["strategic_implications"],
        "decision_urgency": REPORT_SCHEMA["properties"]["decision_urgency"],
        "second_order_effects": REPORT_SCHEMA["properties"]["second_order_effects"],
        "historical_precedent": REPORT_SCHEMA["properties"]["historical_precedent"],
        "talking_points": REPORT_SCHEMA["properties"]["talking_points"],
    },
    "required": ["strategic_implications", "decision_urgency", "second_order_effects", "historical_precedent", "talking_points"],
    "additionalProperties": False,
}

STRATEGIC_PROMPT = """You are a strategic analyst writing the policy overlay for an Arctic decision memo.

You are given a completed legal analysis (BLUF, findings, authorities, COAs). Your job is to add the STRATEGIC CONTEXT that senior planners need.

Do NOT repeat the legal analysis. Add NEW strategic value:
- How does this shift US Arctic posture?
- What is the most likely adversary response?
- Does this create or challenge a precedent?
- How does this affect NATO/allied relationships?
- How urgent is this decision?
- What agencies need to be involved?
- What are the second/third-order cascade effects?
- What historical event is most analogous? (Only if one genuinely exists in recent history — do NOT invent)
- What are 2-4 key talking points for diplomatic/public communication?

Be specific to THIS scenario. No generic geopolitical commentary.

Return JSON matching the schema.""".strip()


async def _generate_strategic_overlay(
    openai_key: str,
    model: str,
    scenario_summary: str,
    actions: list[dict],
    legal_report: dict,
) -> dict | None:
    """Generate strategic sections in a separate LLM call using the legal core as context."""
    client = get_openai_client(openai_key)

    # Build compact legal summary for the strategic analyst
    bluf = legal_report.get("bluf", "")
    findings = "\n".join(legal_report.get("key_findings", [])[:7])
    coas = json.dumps(legal_report.get("recommended_actions", [])[:3], default=str)[:800]
    caveats = "\n".join(legal_report.get("legal_caveats", [])[:5])

    user_text = f"""SCENARIO: {scenario_summary}

LEGAL ANALYSIS (already completed):
BLUF: {bluf}

KEY FINDINGS:
{findings}

RECOMMENDED ACTIONS:
{coas}

UNRESOLVED QUESTIONS:
{caveats}

Generate the strategic overlay for this scenario."""

    try:
        resp = await llm_call_with_retry(
            lambda: client.responses.create(
                model=model,
                input=[
                    {"role": "system", "content": STRATEGIC_PROMPT},
                    {"role": "user", "content": user_text},
                ],
                reasoning={"effort": "medium"},
                text={
                    "format": {
                        "type": "json_schema",
                        "name": "strategic_overlay",
                        "strict": True,
                        "schema": STRATEGIC_SCHEMA,
                    }
                },
            ),
            timeout=180,
        )
        record_usage(resp, model, stage="strategic_overlay")
        raw = extract_response_text(resp)
        return json.loads(raw)
    except Exception as e:
        _rc_logger.warning("strategic_overlay: failed (%s)", e)
        return None


_FILE_PATH_RE = re.compile(
    r'\b\S+/\S+\.(?:htm|html|pdf|asp|aspx|php|jsp|xml)\b',
    re.IGNORECASE,
)


def _strip_urls(text: str) -> str:
    """Strip full URLs and file-path fragments from text fields."""
    if not text:
        return text
    text = re.sub(r'https?://[^\s)\]>"\']+', "", text)
    text = re.sub(r'www\.[^\s)\]>"\']+', "", text)
    # Strip bare file-path fragments like "unclos/part7.htm"
    text = _FILE_PATH_RE.sub("", text)
    # Clean up residual double spaces
    text = re.sub(r"  +", " ", text).strip()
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


_CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


_ARTICLE_REF_RE = re.compile(
    r"(Arts?(?:icles?)?)\.\s*(\d+)\s*[-–]\s*(\d+)",
    re.IGNORECASE,
)
_ARTICLE_SINGLE_RE = re.compile(
    r"(Arts?(?:icles?)?)\.\s*(\d+)",
    re.IGNORECASE,
)


def _scrub_internal_tokens(text: str) -> str:
    """Remove internal assertion IDs, field names, placeholders, and control characters from user-facing text."""
    if not text:
        return text
    cleaned = _INTERNAL_TOKEN_RE.sub("", text)
    # Strip field-name tokens only when they appear as standalone JSON keys
    # (e.g., '"key_findings":') not when embedded in prose ("these key findings suggest")
    for token in _FIELD_NAME_TOKENS:
        # Only strip when preceded by " or start of line and followed by " or :
        cleaned = re.sub(rf'(?<=["\s^]){re.escape(token)}(?=["\s:])', "", cleaned)
    # Strip control characters (STX, ETX, etc.) that LLMs sometimes emit
    cleaned = _CONTROL_CHAR_RE.sub("", cleaned)
    # Normalize article references (e.g., "Arts.1700" → "Arts. 17-19",
    # "Art.234 082" → "Art. 234")
    # Fix ranges first: "Arts.17-19" or "Arts. 17 - 19" → "Arts. 17-19"
    cleaned = _ARTICLE_REF_RE.sub(r"\1. \2-\3", cleaned)
    # Fix single refs: "Art.234" → "Art. 234"
    cleaned = _ARTICLE_SINGLE_RE.sub(r"\1. \2", cleaned)
    # Fix duplicate/malformed tag sequences: "[FACT] [2] [FACT]" → "[FACT]"
    cleaned = re.sub(
        r"(\[(?:LAW|POLICY|FACT|PREMISE|INFERENCE|GAP)\])\s*(?:\[\d+\]\s*)*\1",
        r"\1",
        cleaned,
        flags=re.IGNORECASE,
    )
    # Fix mixed double-tags: "[POLICY] [INFERENCE] NATO..." → "[POLICY] NATO..."
    # Keeps the first tag, removes the second
    cleaned = re.sub(
        r"(\[(?:LAW|POLICY|FACT|PREMISE|INFERENCE|GAP)\])\s*\[(?:LAW|POLICY|FACT|PREMISE|INFERENCE|GAP)\]\s*",
        r"\1 ",
        cleaned,
        flags=re.IGNORECASE,
    )
    # Remove stray numeric brackets that aren't source IDs: "[2]", "[3]" etc.
    # Source IDs start with C, L, or W followed by alphanumeric chars.
    cleaned = re.sub(r"\s*\[(\d{1,2})\]\s*", " ", cleaned)
    # Clean up residual double-spaces and leading/trailing whitespace
    cleaned = re.sub(r"  +", " ", cleaned).strip()
    return cleaned


# Common short words that should NOT be rejoined with a preceding fragment.
# Excludes "on", "al", "ed", "ly", "er", "or", "es", "en" — these are
# common word SUFFIXES that get split by PDF extraction.
_COMMON_SHORT_WORDS = frozenset({
    "a", "an", "as", "at", "be", "by", "do", "go", "he", "if", "in", "is",
    "it", "me", "my", "no", "of", "so", "to", "up", "us", "we",
    "am", "are", "and", "but", "can", "did", "for", "got", "had", "has",
    "her", "him", "his", "its", "let", "may", "new", "nor", "not", "now",
    "old", "one", "our", "out", "own", "per", "put", "ran", "say", "she",
    "the", "too", "two", "use", "was", "way", "who", "why", "yet", "you",
    "all", "any", "few", "how", "man", "set", "try", "via", "sea", "law",
})


def _rejoin_broken_word(m: re.Match) -> str:
    """Rejoin words broken by PDF extraction spaces if the combined form is plausible."""
    part1, part2 = m.group(1), m.group(2)
    # Don't rejoin if part2 is a common short word (likely intentional word boundary)
    if part2 in _COMMON_SHORT_WORDS:
        return m.group(0)
    combined = part1 + part2
    # Only rejoin if both parts are lowercase alpha
    if combined.isalpha() and part1.islower() and part2.islower():
        return combined
    return m.group(0)


_TAG_PREFIX_RE = re.compile(r"^\[(?:LAW|POLICY|FACT|PREMISE|INFERENCE|GAP)\]\s*", re.I)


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
            parsed[field] = _scrub_internal_tokens(parsed[field])
    # ── Enforcement diagnostic patterns to strip from user-facing text ──
    _DOWNGRADE_SUFFIX_RE = re.compile(
        r"\s*\(Legal conclusion lacks official authority citation\s*[—–-]\s*based on secondary analysis only\.\)\s*$"
    )
    _DIAGNOSTIC_GAP_PATTERNS = (
        "finding(s) lacked required verbatim authority",
        "finding(s) contained verbatim snippets not traceable",
        "finding(s) lacked sufficient binding legal authority",
        "finding(s) lacked any primary",
        "finding(s) lacked binding",
        "were downgraded from [LAW] to",
        "finding(s) lacked",
        "should be framed as",
        "contention rather than",
        "this claim should",
        "evidence is insufficient to support",
        "based on secondary analysis only",
    )
    for field in ("key_findings", "legal_caveats"):
        if field in parsed and isinstance(parsed[field], list):
            # key_findings can be longer (LAW findings with treaty quotes);
            # legal_caveats should stay concise
            _max_len = 800 if field == "key_findings" else 500
            cleaned = []
            for item in parsed[field]:
                s = _scrub_internal_tokens(str(item))
                # Drop items that are malformed JSON fragments, internal tokens,
                # or empty placeholders from LLM confusion
                if any(
                    marker in s
                    for marker in (
                        '": [',
                        '": {',
                        "_notes_required",
                        "_summary_required",
                        "_briefing_required",
                        "หNote",
                        '\\"',
                    )
                ):
                    continue
                # Drop enforcement diagnostic findings (system-generated, not LLM-authored)
                if any(
                    pat in s for pat in _DIAGNOSTIC_GAP_PATTERNS
                ):
                    continue
                # Strip authority downgrade suffixes from findings
                if field == "key_findings":
                    s = _DOWNGRADE_SUFFIX_RE.sub("", s)
                if len(s) > _max_len:
                    continue
                if s.strip().startswith('"') and s.strip().endswith('"'):
                    s = s.strip().strip('"')
                if s.strip() and len(s.strip()) > 10:
                    cleaned.append(s)
            parsed[field] = cleaned
    if parsed.get("bluf_sentences") and isinstance(parsed["bluf_sentences"], list):
        parsed["bluf_sentences"] = [
            _scrub_internal_tokens(str(s)) for s in parsed["bluf_sentences"]
        ]

    # ── Empty citation marker cleanup (e.g. "[; ; ]", "(; )", "[]", "[ ]") ──
    _EMPTY_CITE_RE = re.compile(r"\s*(?:\[\s*\]|\(\s*\)|\[\s*;[\s;]*\]|\(\s*;[\s;]*\))")
    for field in ("bluf", "executive_summary"):
        if field in parsed and isinstance(parsed[field], str):
            parsed[field] = _EMPTY_CITE_RE.sub("", parsed[field])
    for field in ("key_findings", "legal_caveats"):
        if field in parsed and isinstance(parsed[field], list):
            parsed[field] = [
                _EMPTY_CITE_RE.sub("", str(item)) for item in parsed[field]
            ]
    if parsed.get("bluf_sentences") and isinstance(parsed["bluf_sentences"], list):
        parsed["bluf_sentences"] = [
            _EMPTY_CITE_RE.sub("", s) for s in parsed["bluf_sentences"]
        ]

    # ── Scrub structured array fields (authorities, actions, matrix, impacts) ──
    for array_field in (
        "authorities_and_constraints",
        "recommended_actions",
        "decision_matrix",
        "cross_country_impacts",
    ):
        items = parsed.get(array_field)
        if isinstance(items, list):
            for item in items:
                if isinstance(item, dict):
                    for k, v in item.items():
                        if isinstance(v, str):
                            item[k] = _scrub_internal_tokens(v)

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
                    auth[key] = _strip_urls(auth[key])

    # Strip URLs from recommended_actions
    for action in parsed.get("recommended_actions", []):
        if isinstance(action, dict):
            for key in ("action", "trigger", "legal_basis", "considerations", "benefit", "downside", "escalation_risk", "switch_trigger"):
                if key in action and isinstance(action[key], str):
                    action[key] = _strip_urls(action[key])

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

    # Validate citations
    valid_set = set(valid_source_ids)
    for impact in parsed.get("cross_country_impacts", []):
        impact["citations"] = [c for c in impact.get("citations", []) if c in valid_set]

    # ── Scrub contested_positions overlay (defensive: run even if the
    # overlay already sanitized; idempotent and cheap). ──
    if isinstance(parsed.get("contested_positions"), list):
        from app.llm.contested_positions import sanitize_contested_positions

        parsed["contested_positions"] = sanitize_contested_positions(
            parsed["contested_positions"], list(valid_set)
        )

    # Gate-injected diagnostic [GAP] findings were removed at the source (report_gates.py).
    # No consolidation needed — gates now route diagnostics to structured_gaps only.

    return parsed
