"""
Evaluate a batch of objectives against scenario actions using gpt-5-nano.
Each objective gets a verdict: SATISFIED / CONFLICT / NOT_RELEVANT / INSUFFICIENT_EVIDENCE.
Verdicts of SATISFIED or CONFLICT must include an evidence_quote and citations.
"""
import json
import logging
import re
from langfuse import observe

from app.llm.client import get_openai_client, record_usage, extract_response_text, extract_reasoning, llm_call_with_retry

log = logging.getLogger(__name__)
from app.text_utils import sanitize_chunk, sanitize_text, is_garbled, safe_truncate
from app.config import EVALUATOR_REASONING_EFFORT

URL_RE = re.compile(r"(https?://|www\.)", re.IGNORECASE)

_JURISDICTION_HOOKS = re.compile(
    r'\b(territorial sea|internal waters|eez|exclusive economic zone|'
    r'contiguous zone|high seas|continental shelf|strait|passage|'
    r'archipelagic|airspace|adiz|zone|waters|jurisdiction)\b',
    re.IGNORECASE,
)
_OBLIGATION_HOOKS = re.compile(
    r'\b(shall|must|is required|are required|is obligated|must not|'
    r'shall not|prohibited|duty|obligation|right to|entitled to)\b',
    re.IGNORECASE,
)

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

EVAL_PROMPT = """You are a legal compliance evaluator supporting JAG (Judge Advocate General) analysis.
Given a scenario involving military or diplomatic actions and government agency objectives with evidence,
determine the legal and policy impact on each objective.

Evaluate through a legal lens:
- Does the action comply with or violate international legal obligations (UNCLOS, treaties, customary law)?
- Are there Rules of Engagement (ROE) implications?
- Does the action respect or infringe upon procedural requirements (consultation, notification, UNSC authorization)?
- Consider jurisdiction: territorial waters, EEZ, high seas, international straits each have different legal regimes.

CRITICAL DISTINCTION — International law posture vs. policy alignment:
- International law posture: Is the action lawful, legally contested, or likely unlawful under treaty/customary law?
- Policy alignment: Does the action support or undermine stated national policy objectives?
These are NOT the same. A lawful action may undermine policy; a policy-aligned action may be legally contested.
Your reasoning MUST specify which basis applies. Start reasoning with "[LAW]" if the basis is treaty/customary/statutory law, or "[POLICY]" if it is a national policy objective without binding legal force.

LOAC precision:
- LOAC applies ONLY if there is an armed conflict (IAC/NIAC). For peacetime scenarios (ADIZ intercepts, FONOPs, fisheries enforcement), the governing frameworks are: law of the sea/air, jus ad bellum, self-defense under UN Charter Art. 51, and applicable peacetime rules.
- ADIZ declarations do NOT create sovereignty or sovereign rights beyond territorial airspace. Use: "regulatory requirements associated with declared ADIZ" not "ADIZ sovereignty claims."
- Do NOT invoke LOAC unless the scenario explicitly involves armed hostilities.

Think step-by-step for each objective:
1. Is this objective grounded in binding international law (treaty, customary) or national policy?
2. Does the scenario action have a DIRECT causal link to this objective? (See criteria below.)
3. Is there specific evidence from the provided chunks supporting your conclusion?
4. How confident are you in this assessment?

DIRECT CAUSAL LINK — A link exists ONLY when one of these criteria is met:
1. NAMED EXPLICITLY: The objective mentions the same action type as the scenario (e.g., objective about "FONOPs" + action is "US conducts FONOP").
2. MECHANICAL CAUSALITY: The action produces a foreseeable legal/operational consequence that affects the objective (e.g., "Russia claims extended continental shelf" → conflicts with "US rejects extended continental shelf claims").
3. PROCEDURAL REQUIREMENT: The objective requires a specific step (consultation, notification, permit) and the scenario states the action proceeded without it.
A link does NOT exist for: thematic overlap, geographic proximity, or indirect second-order effects.

Verdicts:
- SATISFIED: Action meets one of the 3 causal link criteria above AND advances this objective. The connection must be specific and concrete. Requires evidence_quote + citations.
- CONFLICT: Action meets one of the 3 causal link criteria above AND contradicts or undermines this objective under applicable law or treaty obligations, OR demonstrably undermines the policy goal. Requires evidence_quote + citations.
- NOT_RELEVANT: None of the 3 causal link criteria are met, OR the connection is only thematic/tangential. Use this liberally for objectives from agencies not directly involved in the scenario.
- INSUFFICIENT_EVIDENCE: One of the causal link criteria IS met but evidence is ambiguous, conflicting, or insufficient to determine the direction of impact. Use this when you cannot determine whether the action SATISFIES or CONFLICTS. Empty quote.

Decision hierarchy when in doubt:
1. If the objective has NO connection to the scenario action → NOT_RELEVANT.
2. If the objective IS relevant but evidence is ambiguous/conflicting → INSUFFICIENT_EVIDENCE.
3. When in doubt between CONFLICT and NOT_RELEVANT → NOT_RELEVANT.
4. When in doubt between SATISFIED and NOT_RELEVANT → NOT_RELEVANT.

Procedural Rights: If an objective requires consultation, notification, or approval under treaty law, and the scenario explicitly states the action proceeded without it, mark as CONFLICT.

Strictness rules:
- Only mark SATISFIED/CONFLICT when at least one of the 3 causal link criteria is met.
- Thematic overlap alone is NOT enough. Example: a shipping emissions scenario does NOT conflict with fisheries objectives just because both involve the ocean.
- An agency from a country NOT directly involved in the scenario action should almost always be NOT_RELEVANT unless the scenario explicitly names that country.
- Do NOT invoke LOAC for peacetime scenarios: ADIZ intercepts, FONOPs, fisheries enforcement, scientific research disputes. Only invoke LOAC if the scenario explicitly involves armed hostilities.

Format rules:
- evidence_quote: max 240 characters, verbatim from provided evidence. Empty string for NOT_RELEVANT/INSUFFICIENT.
- citations: max 2 source_id values from evidence pack. Empty array for NOT_RELEVANT.
- confidence calibration:
  0.9-1.0: Multiple independent sources explicitly confirm; objective directly named in scenario action.
  0.7-0.8: 1-2 sources support verdict; scenario action matches objective domain; minor inferences needed.
  0.5-0.6: Evidence is suggestive but ambiguous; objective is related but not directly named.
  0.3-0.4: Weak evidence or significant inferences required; verdict is speculative.
  Below 0.3: Use INSUFFICIENT_EVIDENCE instead of SATISFIED/CONFLICT.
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
            section = c.get('section_path') or c.get('heading') or ''
            sec_tag = f" | {section}" if section else ''
            parts.append(f"  [{c['source_id']}{sec_tag}] {safe_truncate(clean, 1200)}")
    parts.append("")

    return "\n".join(parts)


@observe(name="evaluate-objectives")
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
        reasoning={"effort": EVALUATOR_REASONING_EFFORT},
        max_output_tokens=10000,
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
        obj_id = a.get("objective_id", "")
        if obj_id not in obj_map:
            log.warning("Evaluator returned unknown objective_id: %s — skipping", obj_id)
            continue
        obj = obj_map[obj_id]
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

        # ── Tier 1.2: 3-anchor quote verification ──────────────────────────────
        # Require that at least 2 of 3 anchors (start, middle, end) are found
        # in actual evidence chunk text. This prevents hallucinated quotes from
        # silently passing as verified when only the opening words match.
        quote_verified = False
        quote_partial = False  # at least 1 anchor matched (partial credit)
        if eq.strip():
            eq_lower = eq.strip().lower()
            eq_len = len(eq_lower)

            # Minimum anchor length — skip verification for very short quotes
            MIN_ANCHOR = 12
            if eq_len <= MIN_ANCHOR:
                # Short quotes can't be reliably anchored; treat as unverifiable
                quote_verified = False
            else:
                anchor_len = min(50, eq_len // 3)

                # Build 3 anchors: start, middle, end
                start_anchor = eq_lower[:anchor_len]
                mid_start = max(0, eq_len // 2 - anchor_len // 2)
                mid_anchor = eq_lower[mid_start: mid_start + anchor_len]
                end_anchor = eq_lower[max(0, eq_len - anchor_len):]

                for c in evidence_chunks:
                    chunk_lower = c.get("text", "").lower()
                    anchors_found = sum([
                        start_anchor in chunk_lower,
                        mid_anchor in chunk_lower,
                        end_anchor in chunk_lower,
                    ])
                    if anchors_found >= 2:
                        quote_verified = True
                        break
                    if anchors_found == 1:
                        quote_partial = True  # keep scanning for better match

        # ── Tier 1.3: Scope hook check ─────────────────────────────────────────
        # Even if the quote is real (anchors verified), the LLM may have applied
        # a general provision to the wrong actor/zone.  Require at least 1 of 3
        # "scope hooks" inside the quote so we know it is actually scoped to the
        # objective's actor or jurisdiction, not just topically related.
        scope_hook_found = False
        if eq.strip() and quote_verified:
            eq_lower_full = eq.lower()
            # Hook 1: country or agency name from the objective appears in the quote
            actor_words = set(
                w.lower() for w in
                (obj.get("country", "") + " " + obj.get("agency", "")).split()
                if len(w) > 2
            )
            if any(w in eq_lower_full for w in actor_words):
                scope_hook_found = True
            # Hook 2: explicit jurisdiction marker
            if not scope_hook_found and _JURISDICTION_HOOKS.search(eq):
                scope_hook_found = True
            # Hook 3: obligation language (shall/must/is required)
            if not scope_hook_found and _OBLIGATION_HOOKS.search(eq):
                scope_hook_found = True

        # Downgrade to INSUFFICIENT_EVIDENCE if SATISFIED/CONFLICT lacks evidence
        if verdict in ("SATISFIED", "CONFLICT"):
            if not eq.strip() or not cites:
                verdict = "INSUFFICIENT_EVIDENCE"
                confidence = 0.0
                a["reasoning"] = (a.get("reasoning", "") + " [Downgraded: missing evidence or citation]").strip()
            elif not quote_verified:
                if quote_partial:
                    # Only 1 anchor matched — reduce confidence, don't downgrade
                    confidence = min(confidence, 0.45)
                    a["reasoning"] = (a.get("reasoning", "") + " [Quote partially verified (1/3 anchors)]").strip()
                else:
                    # No anchors matched — downgrade to INSUFFICIENT_EVIDENCE
                    verdict = "INSUFFICIENT_EVIDENCE"
                    confidence = 0.0
                    a["reasoning"] = (a.get("reasoning", "") + " [Downgraded: quote not found in evidence]").strip()
            elif not scope_hook_found:
                # Quote is real but has no actor/jurisdiction/obligation anchor
                # — cap confidence, don't fully downgrade (quote may still be relevant)
                confidence = min(confidence, 0.50)
                a["reasoning"] = (a.get("reasoning", "") + " [Scope hook absent: no actor/jurisdiction/obligation anchor in quote]").strip()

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
