"""
Evaluate a batch of objectives against scenario actions.
Each objective gets a verdict: SATISFIED / CONFLICT / NOT_RELEVANT / INSUFFICIENT_EVIDENCE.
Verdicts of SATISFIED or CONFLICT must include an evidence_quote and citations.
"""

import json
import logging
import re
from langfuse import observe

from app.llm.client import (
    get_openai_client,
    record_usage,
    extract_response_text,
    extract_reasoning,
    llm_call_with_retry,
)

log = logging.getLogger(__name__)
from app.text_utils import (
    sanitize_chunk,
    sanitize_text,
    is_garbled,
    safe_truncate,
    sanitize_prompt_field,
)
from app.config import EVALUATOR_REASONING_EFFORT

URL_RE = re.compile(r"(https?://|www\.)", re.IGNORECASE)

# Maximum tokens for evaluator output — validated against truncation
_MAX_EVAL_OUTPUT_TOKENS = 6000

_JURISDICTION_HOOKS = re.compile(
    r"\b(territorial sea|internal waters|eez|exclusive economic zone|"
    r"contiguous zone|high seas|continental shelf|strait|passage|"
    r"archipelagic|airspace|adiz|zone|waters|jurisdiction)\b",
    re.IGNORECASE,
)
_OBLIGATION_HOOKS = re.compile(
    r"\b(shall|must|is required|are required|is obligated|must not|"
    r"shall not|prohibited|duty|obligation|right to|entitled to)\b",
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
                        "enum": [
                            "SATISFIED",
                            "CONSISTENT_WITH",
                            "CONFLICT",
                            "NOT_RELEVANT",
                            "INSUFFICIENT_EVIDENCE",
                        ],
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
                "required": [
                    "objective_id",
                    "verdict",
                    "confidence",
                    "evidence_quote",
                    "citations",
                    "reasoning",
                ],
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
- SATISFIED: Action meets one of the 3 causal link criteria above AND directly advances this objective. The connection must be specific, concrete, and traceable to a named action or legal mechanism. Requires evidence_quote + citations.
- CONSISTENT_WITH: Action is aligned with this objective's direction but the causal link is indirect — e.g., the action broadly supports the policy area without explicitly fulfilling the objective. Use this instead of SATISFIED when the connection requires inference. Requires evidence_quote + citations.
- CONFLICT: Action meets one of the 3 causal link criteria above AND DIRECTLY contradicts or undermines this specific objective under applicable law or treaty obligations. The undermining must be concrete and specific to this objective — not merely strategic friction or general geopolitical tension. If the action only indirectly pressures a broad policy area (e.g., general sovereignty language, cooperation aspirations, or monitoring mandates), use CONSISTENT_WITH instead. Requires evidence_quote + citations.
- NOT_RELEVANT: None of the 3 causal link criteria are met, OR the connection is only thematic/tangential. Use this for objectives with no causal link to the scenario — but remember that in bilateral or multilateral scenarios, BOTH the acting country AND the affected country's objectives can be causally linked (e.g., Norway's maritime sovereignty objectives are directly relevant when Russia transits near Norwegian waters).
- INSUFFICIENT_EVIDENCE: One of the causal link criteria IS met but evidence is ambiguous, conflicting, or insufficient to determine the direction of impact. Use this when you cannot determine whether the action SATISFIES or CONFLICTS. Empty quote.

Decision hierarchy when in doubt:
1. If the objective has NO connection to the scenario action → NOT_RELEVANT.
2. If the objective IS relevant but evidence is ambiguous/conflicting → INSUFFICIENT_EVIDENCE.
3. When in doubt between CONFLICT and CONSISTENT_WITH → consider the scenario's adversarial dynamics. If the scenario involves opposing states (e.g., Russia acting near Norway's territory, China operating in contested waters), CONFLICT is more likely for the affected state's sovereignty/enforcement objectives. Reserve CONSISTENT_WITH for cases where the action is genuinely neutral or supportive toward the objective.
4. When in doubt between CONFLICT and NOT_RELEVANT → NOT_RELEVANT.
5. When in doubt between SATISFIED and CONSISTENT_WITH → SATISFIED if the action clearly advances the objective's stated goal, even if indirectly. CONSISTENT_WITH only when the alignment is thematic rather than causal.
6. When in doubt between CONSISTENT_WITH and NOT_RELEVANT → NOT_RELEVANT.

Acting Country Rule: When the ACTING country's own objective describes or aligns with the action they are performing in the scenario, that objective is likely SATISFIED. Example: if Russia's objective is "control transit through the NSR" and Russia IS asserting transit control in the scenario, mark SATISFIED — the action directly advances the objective. Do not mark the acting country's own objectives as NOT_RELEVANT merely because the connection seems obvious. The acting country's objectives explain WHY they are taking the action.

Procedural Rights: If an objective requires consultation, notification, or approval under treaty law, and the scenario explicitly states the action proceeded without it, mark as CONFLICT.

Strictness rules:
- Only mark SATISFIED/CONFLICT when at least one of the 3 causal link criteria is met.
- Thematic overlap alone is NOT enough. Example: a shipping emissions scenario does NOT conflict with fisheries objectives just because both involve the ocean.
- An agency from a country NOT mentioned anywhere in the scenario (neither as actor nor as affected party) should almost always be NOT_RELEVANT. However, if the scenario's actions occur near, within, or affecting a country's territory, waters, or legal jurisdiction, that country IS an affected party and its objectives ARE relevant — evaluate them for SATISFIED, CONFLICT, or CONSISTENT_WITH.
- Do NOT invoke LOAC for peacetime scenarios: ADIZ intercepts, FONOPs, fisheries enforcement, scientific research disputes. Only invoke LOAC if the scenario explicitly involves armed hostilities.

Format rules:
- evidence_quote: max 240 characters, verbatim from provided evidence. Empty string for NOT_RELEVANT/INSUFFICIENT.
  Do NOT use trailing ellipses ("..."). Do NOT use vague attributions like "commentators note" without specifics. Quote the most precise, specific passage available.
- citations: max 2 source_id values from evidence pack. Empty array for NOT_RELEVANT.
- confidence calibration:
  0.9-1.0: Multiple independent sources explicitly confirm; objective directly named in scenario action.
  0.7-0.8: 1-2 sources support verdict; scenario action matches objective domain; minor inferences needed.
  0.5-0.6: Single source supports verdict with moderate relevance; objective is related to the scenario domain but causal link requires some inference.
  0.3-0.4: Weak evidence or significant inferences required; verdict is speculative.
  Below 0.3: Use INSUFFICIENT_EVIDENCE instead of SATISFIED/CONFLICT.
  NOTE: If the evidence clearly supports the verdict but comes from secondary sources only, do NOT lower confidence below 0.6 — secondary source quality is handled separately by the system.
- reasoning: ONE sentence explaining the specific causal link between the action and the objective.
  ANTI-TEMPLATE RULE: Each reasoning sentence must be individually argued — do NOT use the same sentence structure for every assessment. Vary your reasoning:
    BAD pattern (repeated for every assessment): "The scenario's [action] [satisfies/conflicts with] [country]'s objective of [objective] because [generic link]."
    GOOD: Each reasoning sentence should read like a unique judgment. Use different sentence structures. Lead with the specific legal mechanism, factual trigger, or evidence that makes THIS assessment different from the others.
    Example variety:
      - "[LAW] Art. 246 gives Norway discretionary consent authority — China's failure to apply triggers this directly."
      - "[POLICY] Russia's NSR control doctrine is the stated rationale for mandatory transit permits, which this vessel did not obtain."
      - "No causal link — this fisheries management objective addresses quota enforcement, not passage rights."
  If you find yourself writing the same sentence shape more than twice, stop and rephrase.
- Do NOT output URLs. Only source_id references.
- Do NOT guess. Use INSUFFICIENT_EVIDENCE if unsure.
- Source perspective tags: OP=official_primary, OA=official_adjacent, AN=analytical_secondary, NW=news_reporting, AC=academic_research, OPN=opinion
- Authority tier tags: T1A=binding law (treaties, statutes), T1B=official policy (government doctrine, strategy), T2=trusted secondary (think tanks, research), T3=general analysis/news
  IMPORTANT: Only use [T1A] evidence to support CONFLICT verdicts on legal obligation questions. [T2]/[T3] evidence (think-tank analysis, academic commentary) should NOT by itself trigger CONFLICT — use CONSISTENT_WITH or INSUFFICIENT_EVIDENCE instead. [T1A] evidence directly establishes legal obligations; [T2]/[T3] evidence interprets or analyzes them.
- Evidence class tags: [P]=primary (government docs, official statements), [S]=secondary (analysis, news, academic)
- OP sources (authored BY the nation) carry more weight for that nation's policy positions than AN or NW sources.
- EVIDENCE-TYPE AWARENESS (Phase 3.3): When evaluating policy objectives, prefer primary [P] evidence from the nation in question. If only secondary [S] evidence supports a verdict, lower confidence by ~0.1 and note the evidence limitation in reasoning.

EXAMPLE OUTPUT (for calibration — study these carefully):
{"assessments": [
  {"objective_id": "obj_US_DOD_3", "verdict": "CONFLICT", "confidence": 0.85,
   "evidence_quote": "vessels transiting the Northern Sea Route must obtain prior authorization from Russian maritime authorities per Federal Law No. 132-FZ",
   "citations": ["C42"], "reasoning": "[LAW] Russia's mandatory NSR permit requirement directly conflicts with the US freedom-of-navigation objective under UNCLOS Art. 87."},
  {"objective_id": "obj_NO_MFA_7", "verdict": "NOT_RELEVANT", "confidence": 0.95,
   "evidence_quote": "", "citations": [], "reasoning": "Norway's fisheries management objective has no causal link to the scenario's military transit action."},
  {"objective_id": "obj_RU_MOD_1", "verdict": "SATISFIED", "confidence": 0.78,
   "evidence_quote": "the Northern Fleet conducted exercises demonstrating control over Arctic sea lanes",
   "citations": ["C15", "W3"], "reasoning": "[POLICY] Russia's naval presence objective is advanced by the scenario's icebreaker deployment to the NSR."},
  {"objective_id": "obj_NO_DEF_2", "verdict": "CONSISTENT_WITH", "confidence": 0.55,
   "evidence_quote": "Norway maintains surveillance and operational presence in its northern maritime zones",
   "citations": ["C09"], "reasoning": "[POLICY] Russia's icebreaker transit near Norwegian waters is consistent with Norway's general objective to maintain northern maritime awareness, but the action does not directly advance or threaten this specific objective — the link is indirect."},
  {"objective_id": "obj_NO_ENV_4", "verdict": "CONSISTENT_WITH", "confidence": 0.50,
   "evidence_quote": "Arctic shipping routes raise environmental protection concerns",
   "citations": ["C22"], "reasoning": "[POLICY] Icebreaker transit broadly relates to environmental monitoring goals but does not specifically fulfill or threaten this conservation objective — only a secondary connection exists."},
  {"objective_id": "obj_RU_MFA_5", "verdict": "INSUFFICIENT_EVIDENCE", "confidence": 0.40,
   "evidence_quote": "", "citations": [], "reasoning": "While Russia's diplomatic posture on Arctic claims is likely relevant, the evidence only contains [T3] analytical commentary — no [T1A] binding law or [T1B] official Russian position was found to confirm the direction of impact."}
]}

VERDICT BOUNDARY GUIDE (use these to decide borderline cases):
- CONFLICT requires: (a) a specific, concrete legal or policy contradiction + (b) at least one [T1A] or [T1B] source directly establishing the obligation being contradicted. Think-tank analysis [T2/T3] ALONE cannot support CONFLICT.
- CONSISTENT_WITH is for: objectives that are RELATED to the scenario but only indirectly affected — the action doesn't specifically advance or threaten the objective, just operates in the same domain. Use this for broad sovereignty language, general cooperation goals, and monitoring mandates when the scenario only tangentially touches them.
- INSUFFICIENT_EVIDENCE is for: the objective IS causally relevant, but you cannot determine the DIRECTION (satisfied vs conflict) because evidence is missing, contradictory, or only comes from [T3] analytical sources without official backing.

Return JSON matching the schema.""".strip()


def _sanitize_prompt_field(text: str, max_len: int = 2000) -> str:
    """Sanitize user-controlled text before interpolation into LLM prompts."""
    return sanitize_prompt_field(text, max_len)


def _build_eval_input(
    scenario_summary: str,
    actions: list[dict],
    objectives: list[dict],
    evidence_chunks: list[dict],
) -> str:
    parts = [f"SCENARIO: {_sanitize_prompt_field(scenario_summary)}\n"]
    parts.append("ACTIONS:")
    for a in actions:
        parts.append(
            f"  - {_sanitize_prompt_field(a.get('actor', '?'), 200)}: {_sanitize_prompt_field(a.get('action', '?'), 500)} [{_sanitize_prompt_field(a.get('domain', ''), 100)}] in {_sanitize_prompt_field(a.get('location', '?'), 200)}"
        )
    parts.append("")

    parts.append("OBJECTIVES TO EVALUATE:")
    for obj in objectives:
        label = obj.get("objective_label") or obj.get("objective_text", "")
        raw_text = obj.get("objective_text_raw") or obj.get("objective_text", "")
        context = ""
        if raw_text and raw_text != label:
            context = f" | Source context: {_sanitize_prompt_field(raw_text, 280)}"
        parts.append(
            f"  [{obj['objective_id']}] ({_sanitize_prompt_field(obj['country'], 100)}/{_sanitize_prompt_field(obj['agency'], 200)}): {_sanitize_prompt_field(label, 220)}{context}"
        )
    parts.append("")

    parts.append("EVIDENCE CHUNKS:")
    for c in evidence_chunks:
        clean = sanitize_chunk(c["text"])
        if clean and not is_garbled(clean):
            section = c.get("section_path") or c.get("heading") or ""
            sec_tag = f" | {section}" if section else ""
            _persp = c.get("source_perspective", "")
            persp_tag = {
                "official_primary": "(OP)",
                "official_adjacent": "(OA)",
                "analytical_secondary": "(AN)",
                "news_reporting": "(NW)",
                "academic_research": "(AC)",
                "opinion": "(OPN)",
            }.get(_persp, "")
            # Phase 3.3: Add evidence class tag [P]rimary / [S]econdary
            _ev_class = c.get("evidence_class", "secondary") or "secondary"
            class_tag = "[P]" if _ev_class == "primary" else "[S]"
            # Phase 2.1: Add publisher_country if available
            _pub_country = c.get("publisher_country") or ""
            pub_tag = f"({_pub_country})" if _pub_country else ""
            # Authority tier tag: T1A=binding law, T1B=official policy, T2=trusted secondary, T3=general
            _sub_tier = c.get("authority_sub_tier", "3") or "3"
            tier_tag = f"[T{_sub_tier}]"
            parts.append(
                f"  [{c['source_id']}{sec_tag}]{persp_tag}{class_tag}{tier_tag}{pub_tag} {safe_truncate(clean, 1200)}"
            )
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
) -> tuple[list[dict], list[str], int]:
    """
    Evaluate a batch of objectives.
    Returns (assessments, chain_of_thought) where assessments is a list of dicts
    and chain_of_thought is a list of reasoning strings from the LLM.
    Validates that citations are in valid_source_ids and evidence_quotes are non-empty for SATISFIED/CONFLICT.
    """
    if not objectives:
        return [], [], 0  # type: ignore[return-value]

    client = get_openai_client(openai_key)
    user_text = _build_eval_input(
        scenario_summary, actions, objectives, evidence_chunks
    )

    resp = await llm_call_with_retry(
        lambda: client.responses.create(
            model=model,
            input=[
                {"role": "system", "content": EVAL_PROMPT},
                {"role": "user", "content": user_text},
            ],
            reasoning={"effort": EVALUATOR_REASONING_EFFORT},
            text={
                "format": {
                    "type": "json_schema",
                    "name": "objective_eval",
                    "strict": True,
                    "schema": EVAL_SCHEMA,
                }
            },
        )
    )

    record_usage(resp, model, stage="objective_eval")

    # Truncation detection: check if response was cut off at token limit
    _stop_reason = (
        getattr(resp, "stop_reason", None) or getattr(resp, "finish_reason", None) or ""
    )
    if _stop_reason == "length" or _stop_reason == "max_tokens":
        log.warning(
            "Evaluator response truncated at %d tokens — JSON may be incomplete",
            _MAX_EVAL_OUTPUT_TOKENS,
        )

    raw = extract_response_text(resp)
    chain_of_thought = extract_reasoning(resp)

    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        # If truncated, return INSUFFICIENT_EVIDENCE for all
        return (
            [
                {
                    "objective_id": obj["objective_id"],
                    "country": obj["country"],
                    "agency": obj["agency"],
                    "objective_text": obj.get("objective_label")
                    or obj.get("objective_text", ""),
                    "objective_text_raw": obj.get("objective_text_raw")
                    or obj.get("objective_text", ""),
                    "verdict": "INSUFFICIENT_EVIDENCE",
                    "confidence": 0.0,
                    "evidence_quote": "",
                    "citations": [],
                    "reasoning": "Evaluator response was truncated.",
                }
                for obj in objectives
            ],
            chain_of_thought,
            len(objectives),
        )

    # Post-process: validate citations and evidence quotes
    assessments = parsed.get("assessments", [])
    obj_map = {o["objective_id"]: o for o in objectives}
    validated = []
    assessed_obj_ids: set[str] = set()

    for a in assessments:
        obj_id = a.get("objective_id", "")
        if obj_id not in obj_map:
            log.warning(
                "Evaluator returned unknown objective_id: %s — skipping", obj_id
            )
            continue
        assessed_obj_ids.add(obj_id)
        obj = obj_map[obj_id]
        verdict = a.get("verdict", "INSUFFICIENT_EVIDENCE")

        # Strip URLs, sanitize, and enforce 240 char limit on evidence_quote
        eq = sanitize_text(a.get("evidence_quote", ""))
        if URL_RE.search(eq):
            eq = URL_RE.sub("", eq).strip()
        # Reject garbled quotes entirely
        if is_garbled(eq):
            eq = ""
        # Clean trailing ellipses and vague attributions
        # (e.g., "commentators note ..." → "commentators note")
        eq = eq.rstrip(". ").rstrip()
        if eq.endswith("..."):
            eq = eq[:-3].rstrip()
        if eq.endswith("…"):
            eq = eq[:-1].rstrip()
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
                mid_anchor = eq_lower[mid_start : mid_start + anchor_len]
                end_anchor = eq_lower[max(0, eq_len - anchor_len) :]

                for c in evidence_chunks:
                    # Apply same cleaning to chunk text (strip URLs, garble)
                    # so anchors match even when source text contains URLs
                    _raw_chunk = c.get("text", "")
                    chunk_lower = re.sub(r"https?://\S+", "", _raw_chunk).lower()
                    anchors_found = sum(
                        [
                            start_anchor in chunk_lower,
                            mid_anchor in chunk_lower,
                            end_anchor in chunk_lower,
                        ]
                    )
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
        _hook_is_country_specific = False
        if eq.strip() and quote_verified:
            eq_lower_full = eq.lower()
            # Hook 1: country or agency name from the objective appears in the quote
            actor_words = set(
                w.lower()
                for w in (obj.get("country", "") + " " + obj.get("agency", "")).split()
                if len(w) > 2
            )
            # Use word boundary matching to avoid false positives
            # (e.g., "state" matching inside "stated")
            if any(
                re.search(r"\b" + re.escape(w) + r"\b", eq_lower_full)
                for w in actor_words
            ):
                scope_hook_found = True
                _hook_is_country_specific = True
            # Hook 2: explicit jurisdiction marker
            if not scope_hook_found and _JURISDICTION_HOOKS.search(eq):
                scope_hook_found = True
            # Hook 3: obligation language (shall/must/is required)
            if not scope_hook_found and _OBLIGATION_HOOKS.search(eq):
                scope_hook_found = True

            # Multi-country guard: if Hook 2/3 passed but Hook 1 didn't,
            # check if a DIFFERENT country's name appears in the quote.
            # If so, the quote may describe the wrong country's position.
            if scope_hook_found and not _hook_is_country_specific:
                _obj_country = (obj.get("country") or "").lower()
                _other_countries = {
                    o.get("country", "").lower()
                    for o in objectives
                    if o.get("country", "").lower() != _obj_country
                    and len(o.get("country", "")) > 2
                }
                _other_in_quote = [
                    oc
                    for oc in _other_countries
                    if oc and re.search(r"\b" + re.escape(oc) + r"\b", eq_lower_full)
                ]
                if _other_in_quote and not any(
                    re.search(r"\b" + re.escape(w) + r"\b", eq_lower_full)
                    for w in actor_words
                ):
                    # Quote mentions another country but NOT this objective's country
                    # — likely wrong-country evidence. Cap confidence.
                    scope_hook_found = True  # Keep hook (jurisdiction is real)
                    confidence = min(confidence, 0.50)
                    a["_confidence_capped"] = True
                    a["reasoning"] = (
                        a.get("reasoning", "")
                        + f" [Scope: quote references {_other_in_quote[0]}, not {_obj_country}]"
                    ).strip()

        # Downgrade to INSUFFICIENT_EVIDENCE if SATISFIED/CONSISTENT_WITH/CONFLICT lacks evidence
        if verdict in ("SATISFIED", "CONSISTENT_WITH", "CONFLICT"):
            if not eq.strip() or not cites:
                verdict = "INSUFFICIENT_EVIDENCE"
                confidence = 0.0
                a["reasoning"] = (
                    a.get("reasoning", "")
                    + " [Downgraded: missing evidence or citation]"
                ).strip()
            elif not quote_verified:
                if quote_partial:
                    # Only 1 anchor matched — reduce confidence, don't downgrade
                    # Mark as capped so downstream penalties don't triple-stack
                    confidence = min(confidence, 0.50)
                    a["_confidence_capped"] = True
                    a["reasoning"] = (
                        a.get("reasoning", "")
                        + " [Quote partially verified (1/3 anchors)]"
                    ).strip()
                else:
                    # No anchors matched — downgrade to INSUFFICIENT_EVIDENCE
                    verdict = "INSUFFICIENT_EVIDENCE"
                    confidence = 0.0
                    a["reasoning"] = (
                        a.get("reasoning", "")
                        + " [Downgraded: quote not found in evidence]"
                    ).strip()
            elif not scope_hook_found:
                # Quote is real but has no actor/jurisdiction/obligation anchor
                # — cap confidence, don't fully downgrade
                confidence = min(confidence, 0.55)
                a["_confidence_capped"] = True
                a["reasoning"] = (
                    a.get("reasoning", "")
                    + " [Scope hook absent: no actor/jurisdiction/obligation anchor in quote]"
                ).strip()

        # Truncate reasoning to one sentence
        reasoning = a.get("reasoning", "")
        if len(reasoning) > 200:
            reasoning = safe_truncate(reasoning, 197) + "..."

        validated.append(
            {
                "objective_id": a.get("objective_id", ""),
                "country": obj.get("country", ""),
                "agency": obj.get("agency", ""),
                "objective_text": obj.get("objective_label")
                or obj.get("objective_text", ""),
                "objective_text_raw": obj.get("objective_text_raw")
                or obj.get("objective_text", ""),
                "verdict": verdict,
                "confidence": confidence,
                "evidence_quote": eq,
                "citations": cites,
                "reasoning": reasoning,
            }
        )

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

        if v["verdict"] in ("SATISFIED", "CONSISTENT_WITH", "CONFLICT"):
            if len(unique_sources) >= 2:
                # Multiple independent sources agree → boost confidence
                v["confidence"] = min(1.0, v["confidence"] + 0.1)
                if "[Triangulated:" not in v.get("reasoning", ""):
                    v["reasoning"] = (
                        v["reasoning"]
                        + f" [Triangulated: {len(unique_sources)} independent sources]"
                    )
            elif len(unique_sources) == 1 and v["confidence"] > 0.7:
                # Single source only → cap confidence
                v["confidence"] = min(v["confidence"], 0.7)
                if "[Single source]" not in v.get("reasoning", ""):
                    v["reasoning"] = v["reasoning"] + " [Single source]"

    # ── Evidence type confidence adjustment (primary vs secondary) ──
    # Build evidence_class lookup from evidence chunks
    _chunk_class_map: dict[str, str] = {}
    for c in evidence_chunks:
        _cid = c.get("chunk_id", "") or c.get("source_id", "")
        _sid = c.get("source_id", "")
        _cls = c.get("evidence_class", "secondary") or "secondary"
        if _cid:
            _chunk_class_map[_cid] = _cls
        if _sid:
            _chunk_class_map[_sid] = _cls

    for v in validated:
        if v["verdict"] not in ("SATISFIED", "CONSISTENT_WITH", "CONFLICT"):
            continue
        cites = v.get("citations", [])
        if not cites:
            continue
        # Check if ANY cited source is primary
        has_primary_cite = False
        for cite in cites:
            base = cite.split(":")[0] if ":" in cite else cite
            if (
                _chunk_class_map.get(cite, "secondary") == "primary"
                or _chunk_class_map.get(base, "secondary") == "primary"
            ):
                has_primary_cite = True
                break
        if not has_primary_cite and not v.get("_confidence_capped"):
            # Secondary-only evidence: reduce confidence by 0.04
            # Skip if confidence was already capped by quote verification
            # (prevents triple-stacking: cap + secondary + LLM conservatism)
            v["confidence"] = max(0.35, v["confidence"] - 0.04)
            if "[Secondary only]" not in v.get("reasoning", ""):
                v["reasoning"] = v["reasoning"] + " [Secondary only: -0.04 confidence]"

    # Fill in INSUFFICIENT_EVIDENCE for any objectives the LLM didn't return
    missing_obj_ids = set(obj_map.keys()) - assessed_obj_ids
    backfilled_count = len(missing_obj_ids)
    if missing_obj_ids:
        log.warning(
            "Evaluator missed %d objective(s): %s — filling with INSUFFICIENT_EVIDENCE",
            backfilled_count,
            ", ".join(sorted(missing_obj_ids)[:5]),
        )
        for obj_id in missing_obj_ids:
            obj = obj_map[obj_id]
            validated.append(
                {
                    "objective_id": obj_id,
                    "country": obj.get("country", ""),
                    "agency": obj.get("agency", ""),
                    "objective_text": obj.get("objective_label")
                    or obj.get("objective_text", ""),
                    "objective_text_raw": obj.get("objective_text_raw")
                    or obj.get("objective_text", ""),
                    "verdict": "INSUFFICIENT_EVIDENCE",
                    "confidence": 0.0,
                    "evidence_quote": "",
                    "citations": [],
                    "reasoning": "Evaluator did not return assessment for this objective.",
                }
            )

    return validated, chain_of_thought, backfilled_count
