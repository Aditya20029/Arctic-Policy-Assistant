"""
Evaluate a batch of objectives against scenario actions using gpt-5-nano.
Each objective gets a verdict: SATISFIED / CONFLICT / NOT_RELEVANT / INSUFFICIENT_EVIDENCE.
Verdicts of SATISFIED or CONFLICT must include an evidence_quote and citations.
"""
import json
import re

from app.llm.client import get_openai_client, record_usage, extract_response_text, extract_reasoning, llm_call_with_retry
from app.text_utils import sanitize_chunk, sanitize_text, is_garbled, safe_truncate

URL_RE = re.compile(r"(https?://|www\.)", re.IGNORECASE)

EVAL_SCHEMA = {
    "type": "object",
    "properties": {
        "assessments": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "objective_id": {"type": "string"},
                    "verdict": {
                        "type": "string",
                        "enum": ["SATISFIED", "CONFLICT", "NOT_RELEVANT", "INSUFFICIENT_EVIDENCE"],
                    },
                    "confidence": {
                        "type": "number",
                        "description": "Confidence in verdict from 0.0 to 1.0.",
                    },
                    "evidence_quote": {
                        "type": "string",
                        "description": "Verbatim excerpt (max 240 chars) from evidence. Required for SATISFIED/CONFLICT. Empty for others.",
                    },
                    "citations": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Max 2 source_id values from evidence pack.",
                    },
                    "reasoning": {
                        "type": "string",
                        "description": "One sentence explaining the verdict.",
                    },
                },
                "required": ["objective_id", "verdict", "confidence", "evidence_quote", "citations", "reasoning"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["assessments"],
    "additionalProperties": False,
}

EVAL_PROMPT = """You are a strict policy objective evaluator.
Given a scenario (actions) and government agency objectives with evidence,
determine how each objective is affected.

Think step-by-step for each objective:
1. What does this objective require?
2. Does the scenario action DIRECTLY and CAUSALLY support or contradict it?
3. Is there specific evidence from the provided chunks supporting your conclusion?
4. How confident are you?

Verdicts:
- SATISFIED: Action directly and causally advances this objective. The connection must be specific and concrete, not just thematic overlap. Requires evidence_quote + citations.
- CONFLICT: Action directly and causally contradicts or undermines this objective. The conflict must be specific — not merely that the topic area is related. Requires evidence_quote + citations.
- NOT_RELEVANT: The action has no direct causal connection to this objective, OR the connection is only thematic/tangential. Use this liberally for objectives from agencies not directly involved in the scenario.
- INSUFFICIENT_EVIDENCE: Evidence is ambiguous, conflicting, insufficient, or policy applicability is unclear. Use this when you cannot determine the impact with reasonable confidence. Empty quote.

Procedural Rights: If an objective requires consultation or approval, and the scenario explicitly states the action proceeded without it, mark as CONFLICT.

Strictness rules:
- Only mark SATISFIED/CONFLICT when there is a DIRECT causal link between a specific scenario action and the objective.
- Thematic overlap alone is NOT enough. Example: a shipping emissions scenario does NOT conflict with fisheries objectives just because both involve the ocean.
- An agency from a country NOT directly involved in the scenario action should almost always be NOT_RELEVANT unless the scenario explicitly names that country.
- When in doubt between CONFLICT and NOT_RELEVANT, choose NOT_RELEVANT.
- When in doubt between SATISFIED and NOT_RELEVANT, choose NOT_RELEVANT.

Format rules:
- evidence_quote: max 240 characters, verbatim from provided evidence. Empty string for NOT_RELEVANT/INSUFFICIENT.
- citations: max 2 source_id values from evidence pack. Empty array for NOT_RELEVANT.
- confidence: 0.0-1.0 indicating certainty. Use 0.9+ only when evidence directly and clearly supports the verdict.
- reasoning: ONE sentence explaining the specific causal link between the action and the objective.
- Do NOT output URLs. Only source_id references.
- Do NOT guess. Use INSUFFICIENT_EVIDENCE if unsure.

Return JSON matching the schema.""".strip()


def _build_eval_input(
    scenario_summary: str,
    actions: list[dict],
    objectives: list[dict],
    evidence_chunks: list[dict],
) -> str:
    parts = [f"SCENARIO: {scenario_summary}\n"]
    parts.append("ACTIONS:")
    for a in actions:
        parts.append(f"  - {a.get('actor','?')}: {a.get('action','?')} [{a.get('domain','')}] in {a.get('location','?')}")
    parts.append("")

    parts.append("OBJECTIVES TO EVALUATE:")
    for obj in objectives:
        parts.append(f"  [{obj['objective_id']}] ({obj['country']}/{obj['agency']}): {obj['objective_text']}")
    parts.append("")

    parts.append("EVIDENCE CHUNKS:")
    for c in evidence_chunks:
        clean = sanitize_chunk(c['text'])
        if clean and not is_garbled(clean):
            parts.append(f"  [{c['source_id']}] {safe_truncate(clean, 1200)}")
    parts.append("")

    return "\n".join(parts)


async def evaluate_objectives(
    openai_key: str,
    model: str,
    scenario_summary: str,
    actions: list[dict],
    objectives: list[dict],
    evidence_chunks: list[dict],
    valid_source_ids: set[str],
) -> tuple[list[dict], list[str]]:
    """
    Evaluate a batch of objectives.
    Returns (assessments, chain_of_thought) where assessments is a list of dicts
    and chain_of_thought is a list of reasoning strings from the LLM.
    Validates that citations are in valid_source_ids and evidence_quotes are non-empty for SATISFIED/CONFLICT.
    """
    if not objectives:
        return [], []

    client = get_openai_client(openai_key)
    user_text = _build_eval_input(scenario_summary, actions, objectives, evidence_chunks)

    resp = await llm_call_with_retry(lambda: client.responses.create(
        model=model,
        input=[
            {"role": "system", "content": EVAL_PROMPT},
            {"role": "user", "content": user_text},
        ],
        reasoning={"effort": "medium"},
        max_output_tokens=6000,
        text={
            "format": {
                "type": "json_schema",
                "name": "objective_eval",
                "strict": True,
                "schema": EVAL_SCHEMA,
            }
        },
    ))

    record_usage(resp, model)

    raw = extract_response_text(resp)
    chain_of_thought = extract_reasoning(resp)

    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        # If truncated, return INSUFFICIENT_EVIDENCE for all
        return ([
            {
                "objective_id": obj["objective_id"],
                "country": obj["country"],
                "agency": obj["agency"],
                "objective_text": obj["objective_text"],
                "verdict": "INSUFFICIENT_EVIDENCE",
                "confidence": 0.0,
                "evidence_quote": "",
                "citations": [],
                "reasoning": "Evaluator response was truncated.",
            }
            for obj in objectives
        ], chain_of_thought)

    # Post-process: validate citations and evidence quotes
    assessments = parsed.get("assessments", [])
    obj_map = {o["objective_id"]: o for o in objectives}
    validated = []

    for a in assessments:
        obj = obj_map.get(a.get("objective_id", ""), {})
        verdict = a.get("verdict", "INSUFFICIENT_EVIDENCE")

        # Strip URLs, sanitize, and enforce 240 char limit on evidence_quote
        eq = sanitize_text(a.get("evidence_quote", ""))
        if URL_RE.search(eq):
            eq = URL_RE.sub("", eq).strip()
        # Reject garbled quotes entirely
        if is_garbled(eq):
            eq = ""
        eq = safe_truncate(eq, 240)

        # Validate citations — max 2
        cites = [c for c in a.get("citations", []) if c in valid_source_ids][:2]

        # Confidence
        confidence = a.get("confidence", 0.0)
        try:
            confidence = max(0.0, min(1.0, float(confidence)))
        except (ValueError, TypeError):
            confidence = 0.0

        # Verify evidence_quote actually appears in evidence chunks (fuzzy match)
        quote_verified = False
        if eq.strip():
            eq_lower = eq.strip().lower()
            for c in evidence_chunks:
                chunk_lower = c.get("text", "").lower()
                # Check if a significant substring of the quote appears in evidence
                check_len = min(len(eq_lower), 60)
                if check_len > 10 and eq_lower[:check_len] in chunk_lower:
                    quote_verified = True
                    break
                # Also try the last part of the quote
                if check_len > 10 and eq_lower[-check_len:] in chunk_lower:
                    quote_verified = True
                    break

        # Downgrade to INSUFFICIENT_EVIDENCE if SATISFIED/CONFLICT lacks evidence
        if verdict in ("SATISFIED", "CONFLICT"):
            if not eq.strip() or not cites:
                verdict = "INSUFFICIENT_EVIDENCE"
                confidence = 0.0
                a["reasoning"] = (a.get("reasoning", "") + " [Downgraded: missing evidence or citation]").strip()
            elif not quote_verified and confidence > 0.5:
                # Quote not found in evidence — reduce confidence but don't downgrade
                confidence = min(confidence, 0.5)
                a["reasoning"] = (a.get("reasoning", "") + " [Quote not verified in evidence]").strip()

        # Truncate reasoning to one sentence
        reasoning = a.get("reasoning", "")
        if len(reasoning) > 200:
            reasoning = safe_truncate(reasoning, 197) + "..."

        validated.append({
            "objective_id": a.get("objective_id", ""),
            "country": obj.get("country", ""),
            "agency": obj.get("agency", ""),
            "objective_text": obj.get("objective_text", ""),
            "verdict": verdict,
            "confidence": confidence,
            "evidence_quote": eq,
            "citations": cites,
            "reasoning": reasoning,
        })

    # ── Multi-source triangulation ──
    # Boost confidence when multiple independent sources corroborate the same verdict
    # Reduce confidence when a single source is the sole basis
    for v in validated:
        cites = v.get("citations", [])
        unique_sources = set()
        for c in cites:
            # Extract source_id prefix (before :C or :P) to identify unique documents
            base = c.split(":")[0] if ":" in c else c
            unique_sources.add(base)

        if v["verdict"] in ("SATISFIED", "CONFLICT"):
            if len(unique_sources) >= 2:
                # Multiple independent sources agree → boost confidence
                v["confidence"] = min(1.0, v["confidence"] + 0.1)
                if "[Triangulated:" not in v.get("reasoning", ""):
                    v["reasoning"] = v["reasoning"] + f" [Triangulated: {len(unique_sources)} independent sources]"
            elif len(unique_sources) == 1 and v["confidence"] > 0.7:
                # Single source only → cap confidence
                v["confidence"] = min(v["confidence"], 0.7)
                if "[Single source]" not in v.get("reasoning", ""):
                    v["reasoning"] = v["reasoning"] + " [Single source]"

    return validated, chain_of_thought
