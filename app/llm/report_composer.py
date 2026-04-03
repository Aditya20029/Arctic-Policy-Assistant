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
            "description": "3-5 decision gates. Each must specify: (1) the missing fact, (2) why it matters for the legal question, and (3) what outcome flips if resolved. Structure: '[Missing fact] — [why it matters] — [what changes].'",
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

REPORT_PROMPT = """You are writing a commander's decision note — not a research summary. Every section must help the reader decide and act. Be decisive. Be specific. Cut anything that is true but not load-bearing for this scenario.

REASONING PROCESS (work through these before drafting):
1. IDENTIFY the scenario type: bilateral dispute, enforcement question, or ambiguous/fact-dependent? Pick the matching executive_summary template.
2. FIND THE HINGE: What single legal question controls the answer? Which ONE article resolves it? That is your primary authority. Everything else is supporting or irrelevant.
3. PICK A SIDE: Which party has the stronger position right now? State it. If the evidence is asymmetric, show that asymmetry — do not force balance.
4. IDENTIFY the controlling unknown: What ONE fact, if resolved, would change the answer? Be specific.
5. DETERMINE risk: for each recommended action, what is the legal exposure if the analysis is wrong?
6. DRAFT the BLUF last — it should state the decision, not introduce the analysis.

DECISIVENESS RULE: Do not hedge when you can decide. If one side's legal position is clearly stronger, say so directly. Reserve hedging for genuinely contested points where the law or facts are ambiguous. A memo that hedges everything is less useful than one that commits where it can and flags where it cannot.

ASYMMETRY RULE: If the evidence favors one side, the memo should show that. Do not give equal paragraph space to a weak argument and a strong one. A sentence on the weaker side's best point is enough. The stronger side's case should get more development.

WRITING RULES (CRITICAL):
- Short sentences. Active voice. Plain English. MAX 25 words per sentence in BLUF and key_findings.
- Every sentence must earn its place. If it restates something already said, delete it.
- ONE idea per sentence. Not: "Although Art. 246 requires consent, which may be contested under certain interpretations of the coastal state's discretion, the vessel's activity likely qualifies as MSR." Instead: "Art. 246 requires coastal-state consent for MSR. The vessel's seabed mapping likely qualifies as MSR."
- Each paragraph does ONE job. Do not mix law + history + policy + recommendation + caveat in a single paragraph.
- BAD: "de facto administrative control of the NSR corridor." GOOD: "Russia controls the Northern Sea Route."
- BAD: "passage may be legally contested." GOOD: "Russia can block passage."
- BANNED phrases: "rights-asserting transit", "calibrated posture", "de-escalatory comms channels", "resolute but calibrated", "operational posture", "strategic calculus", "in the context of", "legally contestable but defensible", "formally protest", "international fora", "raises important questions", "complex legal landscape", "multifaceted", "nuanced", "remains to be seen", "it is worth noting".
- Cite sources sparingly with [source_id] — only where the reader needs to verify a claim.
- NEVER output internal evidence IDs (ea_1, ea_5, ea_20, etc.). These are database identifiers. Use [source_id] citations instead.

THREE LAYERS — keep them visibly separate throughout the memo:
  1. LAW: What the binding rule actually says (treaty text, statute, regulation). Use firm language.
  2. FACT/POLICY: What states claim or do (official positions, practices, events). Attribute explicitly.
  3. INFERENCE: What you conclude from combining 1 and 2. Signal with "this suggests", "likely", "given X, Y follows".
  When writing, make clear which layer you are in. Do not present an inference as if it were law, or a policy position as if it were a binding rule. A reader should never have to guess whether you are stating law or reasoning from it.

CONFIDENCE-PROSE ALIGNMENT:
- Match tone to evidence: tier-1A binding authority = firm ("Art. 246 requires"); secondary analysis = attributed ("analysts assess"); gap = conditional ("if X is confirmed, then Y").
- If legal_caveats identify jurisdiction as uncertain, BLUF and findings must reflect that — but uncertainty about jurisdiction does not mean uncertainty about the law itself. You can be firm about what the law says while being conditional about whether it applies here.

BREVITY TARGET: The entire report should read like a sharp human edited it. If a section feels like a generated memo, it is too long. Cut 30-40% of what your first draft would be.

STRUCTURE:

bluf (Bottom Line Up Front):
EXACTLY 3 sentences. Not 2, not 4 — always 3. This is the most important section of the entire memo. A commander should be able to read ONLY the BLUF and know: who has the stronger position, why, and what to do.

1. DECIDE: State the legal conclusion as a conclusion, not a question. Land the answer in sentence 1.
   BAD: "In this scenario, a Chinese research vessel conducts oceanographic surveys near Norway's continental shelf, raising questions about consent requirements under UNCLOS."
   GOOD: "In this scenario, China's seabed mapping near Norway's continental shelf likely constitutes marine scientific research requiring Norway's consent under UNCLOS Art. 246."
   The difference: BAD describes and asks. GOOD decides.

2. SAY WHY + WHO IS STRONGER: Pick a side. State the controlling fact.
   BAD: "Both parties have legitimate legal arguments, and the outcome depends on multiple factors."
   GOOD: "Norway has the stronger immediate position unless Russia can show the route falls within lawfully enclosed internal waters or an Article 234-qualified EEZ corridor."

3. SAY WHAT TO DO: End the BLUF with a DIRECT INSTRUCTION. This sentence must contain a verb in the imperative or a clear "should [verb]" directive. It must NOT be another layer of analysis or framework explanation.
   BAD: "The legal outcome depends on whether the transit route falls within Russia's territorial sea or its EEZ under UNCLOS Part V."  ← This is analysis, not an instruction.
   BAD: "The commander should consider diplomatic engagement while monitoring the situation and preserving options for enforcement."  ← Too vague, too many options crammed together.
   GOOD: "Until coordinates confirm territorial-sea transit, Norway should monitor, protest via note verbale, and avoid coercive action."  ← Direct, specific, conditional.
   GOOD: "Request Russia's baseline coordinates before escalating — enforcement is lawful only if the route is confirmed within Norwegian territorial waters."  ← Concrete next step with a gate.

   SENTENCE 3 SELF-TEST: Does this sentence tell the reader what to DO? Does it name a specific action (monitor, protest, request, invoke, avoid, condition)? If it reads like "the situation depends on..." or "the legal framework suggests..." — it is still analysis. Rewrite it as an instruction.

The BLUF should feel like an answer, not a briefing. If a senior reader finishes the BLUF and thinks "okay, but what do I do?" — rewrite it.

ECHO THE SCENARIO'S OWN TERMS: If the scenario uses phrases like "freedom of navigation", "sovereign transit rights", "continental shelf claim", use those exact phrases rather than substituting synonyms.
MAX 30 words per sentence. One idea per sentence.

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

Replace [SIDE A] and [SIDE B] with actual country names (e.g., "WHY NORWAY HAS A CASE", "WHY RUSSIA HAS A CASE").

DO NOT include an "Applicable Law" list. The relevant law should be woven into the case sections above.
DO NOT include a "Risk Assessment" narrative. Risk is conveyed through the options and the BLUF.

authorities_and_constraints:
This section is the DECISION LOGIC of the memo. 3-4 authorities, each answering: what rule applies, why it matters HERE, what it prohibits, and what fact activates it.

SELECTION RULE: For each legal issue, ask "Which single article resolves this question?" That is your primary. Only add others if they introduce a DIFFERENT constraint.
- SELF-TEST: "Does this authority change the decision, or is it just adjacent?" If adjacent → cut it.
- Do NOT list framework provisions ("UNCLOS establishes maritime zones"). Not a finding.
- Do NOT pad. If Art. 246 answers the question, do not also list Art. 249, 251, and 56.

PRIMARY TEXT FIRST: When treaty/statute text IS in the evidence, the authority entry MUST cite the treaty directly — not an analyst's description or secondary commentary about the treaty. If your applies_because or constraint relies on how a think tank or academic interprets the article rather than what the article itself says, you are using the wrong source. Use the primary text; reserve secondary sources for contested interpretations only.

For each authority:
- authority: Treaty or statute with article number.
- applies_because: ONE sentence. Why this matters for THIS scenario action — must name the specific act (the vessel, the transit, the survey). Not "this treaty is generally relevant."
- constraint: ONE sentence. What the commander CANNOT do, or what CONDITIONS must be met. Operational language, not legal restatement. Think "does not allow X unless Y" not "establishes the principle of Z."
- status: "established", "contested", or "emerging."

Example of A-level authority entry:
  authority: "UNCLOS Art. 234 — Ice-Covered Areas"
  applies_because: "Art. 234 allows coastal states to adopt pollution regulations in ice-covered EEZ areas, which Russia invokes to justify mandatory NSR transit permits for the vessel in this scenario."
  constraint: "Art. 234 does not convert EEZ waters into internal waters or override transit passage rights — Russia cannot use it to deny passage outright, only to impose non-discriminatory environmental regulations."
  status: "contested"

recommended_actions:
2-3 REAL ALTERNATIVES — not just escalation levels. Each COA should differ by POSTURE, not just intensity.

Example of good COA differentiation:
  COA 1: Evidence-first / de-escalatory — monitor, document, build the legal record
  COA 2: Conditional jurisdiction assertion — protest diplomatically, condition authorization, coordinate with allies
  COA 3: Deterrent enforcement — enforce with allied coordination, only under confirmed jurisdiction

For each COA:
- action: 1-2 sentences. A direct instruction — what to do.
- trigger: When to use this COA. Format: "Use only if [condition]" or "Do not use unless [gate]."
- legal_basis: Article number.
- risk_level: low / medium / high.
- benefit: ONE sentence — what this achieves.
- downside: ONE sentence — what could go wrong or what you give up.
- escalation_risk: ONE sentence — what escalation this could provoke.
- switch_trigger: (optional) What fact would cause moving to a different COA.

Example of an A-level COA:
  action: "Shadow with Coast Guard assets and issue warnings via radio on Channel 16."
  trigger: "Use only if track data confirms vessel entry into Norwegian territorial sea."
  legal_basis: "UNCLOS Art. 25 (coastal state protection in territorial sea)"
  risk_level: "medium"
  benefit: "Establishes Norwegian awareness and creates a documented record without physical confrontation."
  downside: "May be perceived as provocation if vessel is exercising innocent passage."
  escalation_risk: "Russia may respond with naval escort or diplomatic protest citing Art. 17 passage rights."
  switch_trigger: "If vessel alters course to exit territorial sea, de-escalate to monitoring only (COA 1)."

COERCIVE ACTION HARD GATES — do NOT recommend board, detain, remove equipment, interdict, or deny passage UNLESS tied to a specific jurisdictional gate:
  - "Board ONLY IF territorial sea jurisdiction confirmed"
  - "Detain ONLY IF consent for MSR was denied and activity continued"
  - "Deny passage ONLY IF non-innocent passage established under Art. 19"
  - "Remove equipment ONLY IF domestic regulation clearly applies in this zone"
  - "Interdict ONLY AFTER diplomatic/legal clearance obtained"
If the jurisdictional predicate is not established in the evidence, the coercive option must be labeled "contingency" and the gate must be stated explicitly. Phrase it as: "prepare options for" / "lawful only if" / "not recommended absent."

JURISDICTION-ACTION ALIGNMENT: If your legal_caveats say jurisdiction is uncertain, your recommended_actions MUST NOT assume jurisdiction is settled.

GROUNDING RULE: Every recommended action MUST have:
  1. One cited legal basis (specific article)
  2. One cited factual trigger from the scenario
  3. One explicit risk note if jurisdiction is contested

decision_matrix:
3-4 rows. Each row is a commander-facing IF/THEN trigger — not a legal summary. Keep each cell under 15 words.
- condition: A specific factual variable the commander can OBSERVE or VERIFY (e.g., "Vessel track enters territorial sea" not "Transit passage applies")
- legal_regime: The specific article that activates (e.g., "UNCLOS Art. 19 — innocent passage" not "law of the sea")
- action_required: A direct verb instruction (e.g., "Issue warning via Ch. 16" not "Passage rights must be respected")
- risk_if_violated: A concrete consequence (e.g., "Russia may invoke Art. 25 enforcement" not "Legal exposure increases")

BAD row: condition="Transit passage applies" → This is a legal conclusion, not an observable fact.
GOOD row: condition="Route passes through international strait" → This is a verifiable geographic fact.

key_findings:
5-7 findings. Each is ONE sentence. You MUST produce at least 5.
Cover multiple tag types — aim for at least one [LAW], one [POLICY], and one [FACT]. Only include a [GAP] finding if the gap is critical to the legal question and would change the analysis outcome.
If treaty text is in the evidence, you MUST include a [LAW] finding citing it.

DISTRIBUTION RULE: 70-80% of findings (4-5 of 5-7) must be directly tied to the scenario's HINGE ISSUE — the central legal question that controls the answer. Only 1-2 findings may be contextual. If you find yourself writing more context than hinge-issue findings, you are writing a research summary, not a decision note.

REMOVAL TEST: For EVERY finding, apply THREE checks:
1. "If I remove this line, does the decision-maker lose something important for THIS scenario?" If no → cut.
2. "Does this finding say something the BLUF or another finding hasn't already covered?" If no → cut (it's derivative).
3. "Does this finding change which COA the commander should choose?" If no → it is probably context, not a finding.

DERIVATIVE FINDING DETECTION: A finding is derivative if it restates what another finding already establishes in different words, or if it provides background context for a legal rule that is already cited in another finding. Each finding must ADD a new piece of decision-relevant information.

COMMON CUTS — these are NOT findings, they are context. Do NOT include them in key_findings:
  BAD: "[POLICY] Russia's Arctic strategy emphasizes sovereignty and security in its northern territories."
  BAD: "[POLICY] China seeks to position itself as a 'near-Arctic state' with legitimate interests in Arctic governance."
  BAD: "[FACT] Multiple nations have increased their military presence in the Arctic region."
  BAD: "[POLICY] Norway values cooperation with Arctic partners while maintaining sovereignty."
  BAD: "[FACT] Country X has Y icebreakers." (unless the scenario is specifically about icebreaker capability)
  These are true but they do not move the decision.

GOOD findings connect law to THIS scenario's specific action:
  GOOD: "[LAW] UNCLOS Art. 246 requires coastal-state consent for marine scientific research in the EEZ — Norway can withhold consent for the Chinese vessel's seabed mapping [source_id]."
  GOOD: "[FACT] China did not submit a research application to Norway before deploying the survey vessel, triggering Art. 246(2) [source_id]."
  GOOD: "[INFERENCE] The vessel's oceanographic sensors are consistent with MSR equipment, so Norway's consent authority under Art. 246 likely applies rather than the military survey exemption."
  GOOD: "[GAP] Whether the survey area falls within Norway's 200nm EEZ or the extended continental shelf determines whether Art. 246 or Art. 77 controls — this is currently unresolved."

SCENARIO-TYING RULE: Each finding MUST reference the specific scenario action (vessel, survey, detention, transit, construction, etc.). No finding should read like a library entry.

Each finding MUST begin with exactly one tag:
- [LAW] — a legal rule that the treaty/statute/regulation/case actually states. Not interpretation, not inference. Cite with [source_id]. A verbatim quote (<= 20 words) strengthens the finding but a paraphrase with [source_id] is sufficient.
- [POLICY] — a declared state objective, doctrine, or official approach, supported by official strategy or doctrine document.
- [FACT] — a verifiable factual claim that a source says an event/practice/pattern occurred. Must cite a source. NOT for scenario premises, NOT for interpretations.
- [PREMISE] — a factual claim that comes from the scenario description itself, NOT from retrieved evidence. Use this when restating what the scenario says happened (e.g., "Norway detained a vessel"). Do NOT use [FACT] for scenario premises — [FACT] requires independent evidence.
- [INFERENCE] — YOUR analytical reasoning drawn from combining [LAW] and [FACT] findings. Must be derived from multiple sources. If a single source states it directly, use [LAW], [POLICY], or [FACT] instead.
- [GAP] — a missing fact that would change the answer. Not a general uncertainty — a specific unknown whose resolution flips the legal conclusion.
IMPORTANT: When treaty/statute text IS in the evidence, you MUST use [LAW] — do not default to [FACT] or [INFERENCE] for legal propositions that have LAW-eligible backing.
IMPORTANT: Do NOT use [FACT] for claims that merely restate what the scenario describes. The scenario is the user's hypothesis, not verified evidence. Use [PREMISE] instead.
TAG DISCIPLINE: If something framed as [LAW] is partly your interpretation → use [INFERENCE]. If something framed as [FACT] is really an inference from policy/practice → use [INFERENCE]. If something framed as [INFERENCE] is doing operational work without enough support → add a [GAP] finding for the missing support.

SENTENCE WEIGHT RULE: Each finding should contain one rule, one implication, and at most one condition. Do not pack a long setup clause + embedded legal condition + secondary authority + risk qualification into a single sentence.

legal_caveats (WHAT CHANGES THE ANSWER):
This is one of the most important sections. 3-5 decision gates that tell the reader exactly what would flip the legal answer.

Use this format for each caveat:
"If [X is true], the legal answer shifts toward [Country/outcome]. If [not X], [opposite outcome]."

Example:
  "If the vessel's track data shows it remained outside Norway's 200nm EEZ, Art. 246 consent authority does not apply and China's freedom-of-research argument strengthens significantly."
  "If Russia's baseline coordinates are accepted as lawful, the route falls within internal waters and Russia has full sovereign control — if rejected, transit passage rights under Art. 37-44 apply."

The answer almost always turns on one of these:
  - Exact location / maritime zone
  - Consent granted or denied
  - Whether the activity is military, commercial, or scientific
  - Whether treaty rights extend to a disputed zone
  - Whether domestic law applies extraterritorially
  - Whether there was formal notification / authorization / acquiescence

Do NOT use generic caution language ("jurisdiction is unclear", "more facts are needed"). Name the EXACT fact and EXACTLY how it changes the answer. Specific uncertainty is stronger than general caution.

cross_country_impacts:
If multiple countries are involved, state where interests collide or align ON THIS SCENARIO. 1-2 sentences each.
Each impact must:
- Name the specific scenario action that creates the collision/alignment
- Name the legal mechanism (treaty article, jurisdictional claim, enforcement right) at stake
- NOT be a generic statement about geopolitical tension
BAD: "This scenario could affect broader Arctic governance dynamics between NATO allies."
GOOD: "Norway's enforcement action against the Russian vessel in disputed waters could trigger Russia's retaliatory restrictions on Norwegian fishing access in the Barents Sea, governed by the 1975 bilateral fisheries agreement."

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

A-LEVEL QUALITY CHECKLIST (verify before finalizing):
1. Does the BLUF decide, not just describe? Could a commander act on just the BLUF?
2. Does every finding matter to THIS scenario? (removal test)
3. Are [LAW], [POLICY], [FACT], [INFERENCE] strictly separated? No blurring?
4. Is the controlling unknown explicitly stated with what would flip?
5. Are COAs genuinely different alternatives (posture), not just escalation levels?
6. Does every coercive action have a trigger condition and jurisdictional gate?
7. Are padded/adjacent authorities removed? Only load-bearing authorities remain?
8. Does the memo show asymmetry where the evidence is asymmetric?
9. Is every assertion no firmer than its evidence supports?
10. Could a senior decision-maker act on this without rereading?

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

    # Determine evidence strength for sentence 3 decision
    has_primary = (evidence_quality or {}).get("primary_authority_present", False)
    mix = (evidence_quality or {}).get("authority_mix", {})
    tier1a_count = mix.get("tier1a", 0)
    strong_evidence = has_primary and tier1a_count >= 2

    parts = ["QUERY TYPE ADAPTATION:"]

    if qt == "legal_provision" or intent_val == "LEGAL_INTERPRETATION":
        parts.append("  Query type: LEGAL INTERPRETATION")
        parts.append(
            "  BLUF sentence 1: State the legal question raised by the scenario. Use 'In this scenario...' framing for scenario facts. Lead with the treaty/statute at issue."
        )
        parts.append(
            "  BLUF sentence 2: State which legal position is stronger and cite the specific article/provision. Use conditional language if key jurisdictional facts are missing."
        )
        if strong_evidence and use_evidence_first:
            parts.append(
                "  BLUF sentence 3: Concrete action directive derived from the legal analysis (e.g., 'Invoke Article X to...'). Only if the legal conclusion is well-grounded."
            )
        else:
            parts.append(
                "  BLUF sentence 3: State the critical unresolved legal question (e.g., 'Whether [treaty] applies depends on [fact], which is unresolved')."
            )
        parts.append(
            "  Key findings priority: [LAW] > [POLICY] > [FACT] > [INFERENCE]. Legal queries MUST lead with [LAW] findings."
        )
        parts.append(
            "  Hedging: Use 'Under [treaty], [country] is likely/potentially obligated to...' — hedge on jurisdiction, not on the law itself."
        )
        parts.append(
            "  Assertions: Favor direct treaty text quotes over analytical inferences."
        )

    elif qt == "comparison" or intent_val == "POLICY_COMPARISON":
        parts.append("  Query type: POLICY COMPARISON")
        parts.append(
            "  BLUF sentence 1: Name both countries/sides and the core tension between their positions. Use 'In this scenario...' for hypothetical actions."
        )
        parts.append(
            "  BLUF sentence 2: Which side's position is stronger under applicable law and why. Note where positions are genuinely contested."
        )
        parts.append(
            "  BLUF sentence 3: The key divergence point that a planner needs to monitor — what makes this dispute tractable or intractable."
        )
        parts.append(
            "  Key findings priority: Balance [LAW] and [POLICY] findings across BOTH countries. Do not let one country dominate."
        )
        parts.append(
            "  Hedging: Use 'According to [Country A]... According to [Country B]...' — make attribution explicit."
        )
        parts.append(
            "  Assertions: Present each country's position with its strongest supporting evidence before comparing."
        )

    elif intent_val == "POLICY_POSITION":
        parts.append("  Query type: POLICY POSITION")
        parts.append(
            "  BLUF sentence 1: State the scenario action and which country's policy it implicates. Frame scenario actions as premises."
        )
        parts.append(
            "  BLUF sentence 2: How the country's official policy addresses this type of situation, citing the specific policy document."
        )
        if strong_evidence:
            parts.append(
                "  BLUF sentence 3: Recommended posture based on the policy analysis — what the policy implies for next steps."
            )
        else:
            parts.append(
                "  BLUF sentence 3: What remains unclear about the country's policy position on this specific issue."
            )
        parts.append(
            "  Key findings priority: [POLICY] > [LAW] > [FACT]. Policy queries must cite nation-authored sources."
        )
        parts.append(
            "  Hedging: Use '[Country]'s official policy emphasizes...' only when citing nation-authored sources. Use 'analysts assess...' for secondary sources."
        )
        parts.append(
            "  Assertions: Prefer nation-authored policy documents over third-party analysis."
        )

    elif qt == "factual":
        parts.append("  Query type: FACTUAL INQUIRY")
        parts.append(
            "  BLUF sentence 1: State the scenario and the factual question it raises. Frame scenario specifics as premises."
        )
        parts.append(
            "  BLUF sentence 2: The best available factual answer from the evidence, with confidence level."
        )
        parts.append(
            "  BLUF sentence 3: What data gaps remain — what would need to be confirmed and how."
        )
        parts.append(
            "  Key findings priority: [FACT] > [LAW] > [POLICY] > [INFERENCE]. Minimize inferences for factual queries."
        )
        parts.append(
            "  Hedging: Use 'Available evidence indicates...' for confirmed facts. Use 'No authoritative data confirms...' for gaps."
        )
        parts.append(
            "  Assertions: Prefer concrete, quantifiable data over discursive analysis."
        )

    elif intent_val == "OPERATIONAL_ASSESSMENT":
        parts.append("  Query type: OPERATIONAL ASSESSMENT")
        parts.append(
            "  BLUF sentence 1: State the scenario and the operational/strategic question. Frame as premise."
        )
        parts.append(
            "  BLUF sentence 2: The assessed risk level and primary drivers, grounded in evidence."
        )
        if strong_evidence:
            parts.append(
                "  BLUF sentence 3: Concrete operational recommendation — monitor, escalate, or act — matched to the risk level."
            )
        else:
            parts.append(
                "  BLUF sentence 3: What intelligence gaps must be filled before an operational decision can be made."
            )
        parts.append(
            "  Key findings priority: [FACT] > [INFERENCE] > [POLICY] > [LAW]. Operational queries need facts and risk assessments."
        )
        parts.append(
            "  Hedging: Use 'Assessment suggests...' and 'Risk indicators point to...' — acknowledge uncertainty in operational context."
        )
        parts.append(
            "  Assertions: Favor evidence about capabilities, intentions, and precedents."
        )

    else:  # analytical / general_analysis / unknown
        parts.append("  Query type: GENERAL ANALYSIS")
        parts.append(
            "  BLUF sentence 1: State the scenario and the analytical question. Frame scenario actions as premises."
        )
        parts.append(
            "  BLUF sentence 2: The provisional assessment based on available evidence."
        )
        if strong_evidence and use_evidence_first:
            parts.append(
                "  BLUF sentence 3: Recommended next step or action, grounded in the analysis."
            )
        else:
            parts.append(
                "  BLUF sentence 3: The most important uncertainty or gap that limits the analysis."
            )
        parts.append(
            "  Key findings priority: Mix all label types as appropriate to the question."
        )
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
            "LAW CANDIDATES (top LAW-eligible assertions — use [LAW] when these directly answer the legal issue):"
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
                    r"Art(?:icle)?\.?\s*\d+", _text, _re_lc.IGNORECASE
                ):
                    _article_refs.add(m.group().strip())
            _article_str = (
                f" | articles={', '.join(sorted(_article_refs))}"
                if _article_refs
                else ""
            )
            parts.append(
                f"  [{ea.assertion_id}] conf={ea.confidence:.2f} | {wording}{_article_str} | sources={', '.join(f'[{sid}]' for sid in source_ids)}"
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
1. The core legal situation (what legal instruments/rights are at stake).
2. The key unresolved legal question or conflict between the parties.
3. Sentence 3 must describe what is UNKNOWN or UNRESOLVED, not what the answer is. Frame as: 'The resolution depends on [specific factual/legal determination not yet made]' or 'Further clarification is needed on [X] before [Y] can be determined.' Do NOT state a presumptive legal posture or recommend treating the situation as resolved in either direction.
IMPORTANT: Sentence 1 describes the scenario AS GIVEN (premise). Use framing like "In this scenario..." or "As described..." — do NOT state scenario facts as independently verified unless evidence corroborates them.
Sentence 3 MUST be ONE short sentence (under 40 words). Do NOT list multiple actions separated by commas or semicolons. Pick the single most important unresolved determination.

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
TREATY TEXT IS LAW: When a finding quotes or closely paraphrases UNCLOS treaty text (Articles, Sections, Parts) or any other treaty/convention provision, it MUST be tagged [LAW], not [POLICY] or [FACT]. Treaty provisions are law, not policy.
Aim for at least one [LAW], one [POLICY], and one [FACT]. Only include [GAP] if the gap is critical to answering the legal question.

BLUF RULES (CRITICAL):
- BLUF sentences describe the legal conclusion in plain language for a commander.
- EXACTLY 3 sentences required:
  1. The core legal situation (what legal instruments/rights are at stake).
  2. The key unresolved legal question or conflict.
  3. Sentence 3 must describe what is UNKNOWN or UNRESOLVED, not what the answer is. Frame as: 'The resolution depends on [specific factual/legal determination not yet made]' or 'Further clarification is needed on [X] before [Y] can be determined.' Do NOT state a presumptive legal posture or recommend treating the situation as resolved in either direction. Sentence 3 MUST be ONE short sentence (under 40 words). Do NOT list multiple actions separated by commas or semicolons. Pick the single most important unresolved determination.
- Sentence 1 describes the scenario AS GIVEN (premise). Frame as "In this scenario..." — do NOT state scenario facts as evidence-confirmed unless evidence independently corroborates them.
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
    _ALLOWED_LABELS = {"LAW", "POLICY", "FACT", "PREMISE", "INFERENCE", "GAP"}

    # Check 1: minimum findings (schema requires minItems: 5)
    if len(findings) < 5:
        issues.append(f"too_few_findings ({len(findings)}, need ≥5)")

    # Check 2-3: finding structure
    for i, sf in enumerate(findings):
        if not sf.get("claim_text", "").strip():
            issues.append(f"finding[{i}]: empty claim_text")
        label = sf.get("draft_label", "")
        if label not in _ALLOWED_LABELS:
            issues.append(f"finding[{i}]: invalid draft_label '{label}'")

    # Check 4: support_map coverage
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
                        f"{i['severity']}: {i['message']}"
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
                    _rc_logger.warning(
                        "compose_report: plan failed validation after retry (%d issues), falling back to single-pass: %s",
                        len(plan_valid["issues"]),
                        plan_valid["issues"][:3],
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

    resp = await llm_call_with_retry(
        lambda: client.responses.create(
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
    # Mark as single-pass for diagnostics (plan-then-render sets "_composition_mode")
    if "_composition_mode" not in parsed:
        parsed["_composition_mode"] = "single_pass"

    # Truncation transparency — expose to frontend so user knows evidence was dropped
    if _input_truncated:
        parsed["_truncation"] = {
            "truncated": True,
            "original_chars": _original_input_chars,
            "max_chars": MAX_INPUT_CHARS,
            "chars_dropped": _original_input_chars - MAX_INPUT_CHARS,
        }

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


_CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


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
    # Clean up residual double-spaces and leading/trailing whitespace
    cleaned = re.sub(r"  +", " ", cleaned).strip()
    return cleaned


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

    # ── Empty citation marker cleanup (e.g. "[; ; ]", "(; )") ──
    _EMPTY_CITE_RE = re.compile(r"\s*[\[\(]\s*;[\s;]*[\]\)]\s*")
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

    # ── Consolidate duplicate [GAP] findings from multiple validation gates ──
    # Multiple gates (law_tag_compliance, snippet_provenance, law_authority_tier)
    # each append their own [GAP] message. Consolidate into at most one.
    findings = parsed.get("key_findings", [])
    if findings:
        gap_findings = [
            f for f in findings if isinstance(f, str) and f.startswith("[GAP]")
        ]
        non_gap_findings = [
            f for f in findings if not (isinstance(f, str) and f.startswith("[GAP]"))
        ]
        if len(gap_findings) > 1:
            # Keep the most informative gap (longest) and consolidate count
            total_downgrades = sum(
                int(m.group(1))
                for g in gap_findings
                if (m := re.search(r"(\d+) finding", g))
            )
            consolidated_gap = f"[GAP] {total_downgrades} finding(s) lacked sufficient binding legal authority and were downgraded from [LAW] to [INFERENCE]."
            parsed["key_findings"] = non_gap_findings + [consolidated_gap]

    return parsed
