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
        "executive_summary": {
            "type": "string",
            "description": "2-3 paragraph executive summary of the scenario impact analysis.",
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
            "description": "Bullet-point key findings.",
        },
        "decision_matrix": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "condition": {"type": "string", "description": "If-condition describing a factual/legal scenario (e.g. 'Route transits territorial sea')"},
                    "legal_regime": {"type": "string", "description": "Applicable legal regime (e.g. 'Innocent passage under UNCLOS Art. 19')"},
                    "action_required": {"type": "string", "description": "Required action or constraint (e.g. 'Must be continuous and expeditious; no weapons exercises')"},
                    "risk_if_violated": {"type": "string", "description": "Consequence or risk if violated (e.g. 'Coastal state may take enforcement action')"},
                },
                "required": ["condition", "legal_regime", "action_required", "risk_if_violated"],
                "additionalProperties": False,
            },
            "description": "If/Then conditional decision matrix for commanders. 3-6 rows covering key factual variations.",
        },
        "legal_caveats": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Critical legal caveats, thresholds, and distinctions the brief cannot resolve without additional data.",
        },
    },
    "required": ["status", "executive_summary", "cross_country_impacts", "key_findings", "decision_matrix", "legal_caveats"],
    "additionalProperties": False,
}

REPORT_PROMPT = """You are a legal analyst composing a JAG decision support brief on Arctic scenario impacts.
Given scenario details, legal compliance assessments, and stakeholder relationships,
write a structured brief suitable for Judge Advocate General officers.

Format the executive_summary as a military-style legal brief:
- SITUATION: What happened and who is involved (1-2 sentences)
- LEGAL ANALYSIS: Key legal obligations affected, treaty compliance status, jurisdictional issues (1 paragraph)
- RISK ASSESSMENT: Operational legal risks, escalation potential, and LOAC considerations (1 paragraph)

Legal precision requirements:
- ADIZ declarations do not create sovereignty or sovereign rights. Use precise language:
  "State X asserts regulatory requirements / interception practices associated with its declared ADIZ"
  NOT "State X claims ADIZ sovereignty."
- LOAC applies only upon armed conflict (IAC/NIAC). For peacetime scenarios (ADIZ intercepts, FONOPs, fisheries disputes), the governing frameworks are: jus ad bellum, law of the sea/air, self-defense under UN Charter Art. 51, and applicable peacetime rules. State explicitly if LOAC threshold is not met.
- Distinguish clearly between:
  (a) International law posture: lawful / legally contested / likely unlawful under treaty/customary law
  (b) Policy alignment: supports / undermines stated national policy objectives
  These are NOT the same. A lawful action may undermine policy; a policy-aligned action may be legally contested.

decision_matrix: Provide 3-6 conditional rows covering key factual variations that change the legal analysis.
Each row: condition (factual trigger), legal_regime (applicable law), action_required (constraint or obligation), risk_if_violated (consequence).
Example: "If route transits territorial sea" → "Innocent passage (UNCLOS Art. 17-19)" → "Continuous/expeditious, no weapons exercises" → "Coastal state enforcement action."

legal_caveats: List 2-4 critical thresholds or distinctions the brief cannot resolve without additional data (coordinates, ADIZ text, baselines, comms plans, etc.). This is where evidence gaps that affect legal conclusions should be flagged.

Rules:
- Only cite source_id values from the provided evidence. Do NOT invent source IDs.
- Do NOT output any URLs or web links. Only use source_id references like [C1234abcdef].
- Cross-country impacts must be evidence-backed with citations.
- Identify treaty obligations at risk and specific legal authorities implicated.
- key_findings should be 3-6 bullet points framed as actionable legal observations for JAG review.
- Be factual and concise. Do not speculate beyond the evidence.
- If evidence is insufficient for a legal conclusion, say so explicitly.

Return JSON matching the schema.""".strip()


def _build_compact_report_input(
    scenario_summary: str,
    actions: list[dict],
    det_summary: dict,
    stakeholders: dict,
    valid_source_ids: list[str],
) -> str:
    """
    Build a COMPACT prompt for the LLM using only counts + top items.
    No raw evidence text — prevents truncation.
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
        for item in info["top_conflicts"]:
            parts.append(f"    CONFLICT: {item['agency']} — {item['objective']} [{', '.join(item['citations'])}]")
            if item.get("evidence_quote"):
                parts.append(f"      Quote: \"{item['evidence_quote']}\"")
        for item in info["top_insufficient"]:
            parts.append(f"    INSUFFICIENT: {item['agency']} — {item['objective']}")
    parts.append("")

    parts.append("STAKEHOLDER RELATIONSHIPS:")
    for ally in stakeholders.get("allies", []):
        parts.append(f"  ALLY: {ally['country_a']} <-> {ally['country_b']} [{', '.join(ally.get('citations', []))}]")
    for opp in stakeholders.get("opponents", []):
        parts.append(f"  ADVERSARY: {opp['country_a']} <-> {opp['country_b']} [{', '.join(opp.get('citations', []))}]")
    parts.append("")

    parts.append(f"VALID SOURCE IDS: {', '.join(valid_source_ids[:20])}")
    return "\n".join(parts)


async def compose_report(
    openai_key: str,
    model: str,
    scenario_summary: str,
    actions: list[dict],
    assessments: list[dict],
    stakeholders: dict,
    valid_source_ids: list[str],
    reasoning_effort: str = "low",
) -> dict:
    # Build deterministic summary first (always available, never truncates)
    det_summary = build_deterministic_summary(assessments)

    client = get_openai_client(openai_key)
    user_text = _build_compact_report_input(
        scenario_summary, actions, det_summary, stakeholders, valid_source_ids
    )

    resp = await llm_call_with_retry(lambda: client.responses.create(
        model=model,
        input=[
            {"role": "system", "content": REPORT_PROMPT},
            {"role": "user", "content": user_text},
        ],
        reasoning={"effort": reasoning_effort},
        max_output_tokens=4000,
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
