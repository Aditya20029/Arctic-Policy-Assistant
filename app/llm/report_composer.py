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

from app.llm.client import get_openai_client, record_usage, extract_response_text, extract_reasoning, llm_call_with_retry
from app.text_utils import sanitize_text, safe_truncate

URL_RE = re.compile(r"(https?://|www\.)", re.IGNORECASE)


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
                    "authority": {"type": "string", "description": "Specific legal authority with article number (e.g. 'UNCLOS Art. 87 — Freedom of Navigation')"},
                    "applies_because": {"type": "string", "description": "2-3 sentences explaining why this authority governs the scenario facts, citing specific provisions and how they map to the actions described"},
                    "constraint": {"type": "string", "description": "Specific operational constraint: what the commander can/cannot do, with the legal threshold or trigger that changes the analysis"},
                    "status": {"type": "string", "enum": ["established", "contested", "emerging"], "description": "Whether this legal authority is well-established, contested between parties, or emerging/unsettled in international law"},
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
                    "action": {"type": "string", "description": "Recommended course of action framed as a directive (2-3 sentences including the specific steps)"},
                    "legal_basis": {"type": "string", "description": "Legal authority supporting this action with specific article numbers"},
                    "risk_level": {"type": "string", "enum": ["low", "medium", "high"], "description": "Legal risk level of this COA"},
                    "considerations": {"type": "string", "description": "Key factors, triggers, or conditions to monitor when executing this COA. What could change the risk calculus."},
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
                    "condition": {"type": "string", "description": "If-condition describing a factual/legal scenario (e.g. 'Route transits territorial sea')"},
                    "legal_regime": {"type": "string", "description": "Applicable legal regime with specific article (e.g. 'Innocent passage under UNCLOS Art. 17-19')"},
                    "action_required": {"type": "string", "description": "Required action or constraint (e.g. 'Must be continuous and expeditious; no weapons exercises')"},
                    "risk_if_violated": {"type": "string", "description": "Consequence or risk if violated (e.g. 'Coastal state may take enforcement action under UNCLOS Art. 25')"},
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
    "required": ["status", "bluf", "executive_summary", "authorities_and_constraints", "recommended_actions", "cross_country_impacts", "key_findings", "decision_matrix", "legal_caveats"],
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
- Bad: "There are implications under international maritime law."
- Good: "Russia's NSR permit requirement (Federal Law 155-FZ, Art. 5.1) is inconsistent with UNCLOS Art. 87 freedom of navigation if the waters are EEZ, but may be defensible under UNCLOS Art. 234 (ice-covered areas) if environmental conditions are met. If the vessel enters ice-covered areas, the commander should expect Russia to invoke Art. 234 as justification for environmental jurisdiction."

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

Return JSON matching the schema.""".strip()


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
    parts = [f"SCENARIO: {scenario_summary}\n"]

    parts.append("ACTIONS:")
    for a in actions:
        parts.append(f"  - {a.get('actor','?')}: {a.get('action','?')} [{a.get('domain','')}]")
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
        for c in evidence_chunks[:12]:
            text = safe_truncate(sanitize_text(c.get('text', '')), 600)
            if text:
                sid = c.get('source_id', '?')
                section = c.get('section_path') or c.get('heading') or ''
                sec_tag = f" | {section}" if section else ''
                parts.append(f"  [{sid}{sec_tag}] {text}")
        parts.append("")

    parts.append("STAKEHOLDER RELATIONSHIPS:")
    for ally in stakeholders.get("allies", []):
        parts.append(f"  ALLY: {ally['country_a']} <-> {ally['country_b']} [{', '.join(ally.get('citations', []))}]")
    for opp in stakeholders.get("opponents", []):
        parts.append(f"  ADVERSARY: {opp['country_a']} <-> {opp['country_b']} [{', '.join(opp.get('citations', []))}]")
    parts.append("")

    return "\n".join(parts)


def _build_conflicts_section(structured_conflicts: list[dict]) -> str:
    """Build a compact conflicts section for the report prompt."""
    if not structured_conflicts:
        return ""
    parts = ["DETECTED CROSS-COUNTRY CONFLICTS:"]
    for cf in structured_conflicts:
        severity = cf.get('severity', 'medium').upper()
        ttype = cf.get('tension_type', 'unknown').replace('_', ' ')
        ca, cb = cf.get('country_a', '?'), cf.get('country_b', '?')
        desc = safe_truncate(sanitize_text(cf.get('description', '')), 120)
        cites = cf.get('citations', [])
        cite_str = f" [{', '.join(cites[:2])}]" if cites else ""
        parts.append(f"  [{severity} | {ttype}] {ca} vs {cb}: {desc}{cite_str}")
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
) -> dict:
    # Build deterministic summary first (always available, never truncates)
    det_summary = build_deterministic_summary(assessments)

    client = get_openai_client(openai_key)
    base_text = _build_compact_report_input(
        scenario_summary, actions, det_summary, stakeholders, valid_source_ids,
        evidence_chunks=evidence_chunks,
    )
    conflicts_section = _build_conflicts_section(structured_conflicts or [])
    valid_ids_line = f"\nVALID SOURCE IDS: {', '.join(valid_source_ids[:20])}"
    user_text = base_text + ("\n" + conflicts_section if conflicts_section else "") + valid_ids_line

    resp = await llm_call_with_retry(lambda: client.responses.create(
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
    ))

    record_usage(resp, model)

    raw = extract_response_text(resp)
    reasoning = extract_reasoning(resp)

    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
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
        text = re.sub(r'https?://\S+', '[source removed]', text)
        text = re.sub(r'www\.\S+', '[source removed]', text)
        return text

    parsed["executive_summary"] = _strip_urls(parsed.get("executive_summary", ""))

    # Strip URLs from key_findings and legal_caveats
    for field in ("key_findings", "legal_caveats"):
        if field in parsed and isinstance(parsed[field], list):
            parsed[field] = [_strip_urls(str(item)) for item in parsed[field]]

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
