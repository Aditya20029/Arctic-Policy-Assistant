"""
Parse a scenario text into structured actions and involved countries.

Includes post-LLM deterministic validation via ``validate_parse_output``
to catch malformed/hallucinated fields before they propagate downstream.
"""

import json
import logging
from dataclasses import dataclass
from typing import Literal

from langfuse import observe

from app.config import VALID_COUNTRIES, normalize_country
from app.llm.client import (
    get_openai_client,
    record_usage,
    extract_response_text,
    extract_reasoning,
    llm_call_with_retry,
)
from app.text_utils import sanitize_text, safe_truncate

logger = logging.getLogger(__name__)

PARSER_SCHEMA = {
    "type": "object",
    "properties": {
        "scenario_summary": {
            "type": "string",
            "description": "One-paragraph summary of the scenario.",
        },
        "actions": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "actor": {
                        "type": "string",
                        "description": "Country or entity performing the action.",
                    },
                    "action": {"type": "string", "description": "What the actor does."},
                    "target": {
                        "type": "string",
                        "description": "Country, entity, or object affected by the action (empty if N/A).",
                    },
                    "domain": {
                        "type": "string",
                        "enum": [
                            "military",
                            "diplomatic",
                            "economic",
                            "environmental",
                            "legal",
                            "scientific",
                            "infrastructure",
                        ],
                    },
                    "location": {
                        "type": "string",
                        "description": "Geographic area or waterway.",
                    },
                    "instrument": {
                        "type": "string",
                        "description": "Legal instrument, treaty, or mechanism invoked (e.g. 'UNCLOS Art. 234', 'Arctic Council', empty if N/A).",
                    },
                    "timeframe": {
                        "type": "string",
                        "description": "Temporal context if specified (e.g. '2025', 'during summer', 'next 5 years', empty if unspecified).",
                    },
                },
                "required": [
                    "actor",
                    "action",
                    "target",
                    "domain",
                    "location",
                    "instrument",
                    "timeframe",
                ],
                "additionalProperties": False,
            },
        },
        "countries_involved": {
            "type": "array",
            "items": {"type": "string"},
            "description": "All countries whose objectives should be evaluated.",
        },
        "is_generic_scenario": {
            "type": "boolean",
            "description": "True if the scenario uses generic/abstract actors (e.g. 'Coastal State A') rather than naming specific countries.",
        },
        "country_inference_reasoning": {
            "type": "string",
            "description": "When is_generic_scenario=true, explains which real countries were inferred and why based on context clues. Empty string if countries are explicitly named.",
        },
    },
    "required": [
        "scenario_summary",
        "actions",
        "countries_involved",
        "is_generic_scenario",
        "country_inference_reasoning",
    ],
    "additionalProperties": False,
}

PARSER_PROMPT = """You are a scenario parser for Arctic legal and military analysis supporting JAG (Judge Advocate General) officers.
Given a scenario description, extract:
1. A concise summary emphasizing legal and operational aspects
2. A list of discrete actions with structured fields:
   - actor: who performs the action (country or entity)
   - action: what they do
   - target: who/what is affected (country, entity, or object — empty string if N/A)
   - domain: classify accurately — "legal" for treaty disputes, jurisdictional claims, or law enforcement; "military" for deployments, exercises, FONOPs, or armed actions
   - location: geographic area or waterway
   - instrument: legal instrument, treaty, or mechanism invoked (e.g. "UNCLOS Art. 234", "Arctic Council", "bilateral agreement") — empty string if none
   - timeframe: temporal context if specified (e.g. "2025", "during summer navigation season") — empty string if unspecified
3. All countries whose government objectives should be evaluated
4. Whether this is a generic/abstract scenario (no specific countries named)
5. If generic: your reasoning for which real Arctic countries best fit the scenario

COUNTRY IDENTIFICATION RULES:
- Include ONLY countries the scenario EXPLICITLY names as actors, targets, or whose
  specific policies are directly invoked. The user's named set is the ceiling, not
  a starting point.
- Do NOT add "fellow Arctic states", "regional stakeholders", or "tangentially
  involved" countries. If the scenario names China and Russia along the Northern
  Sea Route, return ONLY ["China", "Russia"] — do NOT add Canada, Norway, US,
  Denmark, etc. just because they are Arctic Council members or have general
  Arctic interests. Adding extras is the most common failure mode and silently
  pulls irrelevant jurisdictional analysis into the report.
- If the scenario uses generic terms like "Coastal State A", "a NATO country",
  "an Arctic nation", or "two coastal states":
  - Set is_generic_scenario to true
  - Identify the most likely REAL Arctic countries based on context clues
    (location, legal instruments, historical disputes, geographic features)
  - Explain your reasoning in country_inference_reasoning (e.g., "Lomonosov Ridge
    CLCS overlap most likely refers to Russia and Denmark, the two states with
    overlapping submissions in that area")
  - Still list the inferred countries in countries_involved
- If the scenario names specific countries, set is_generic_scenario to false,
  leave country_inference_reasoning empty, and DO NOT augment the named set.
Return JSON matching the schema.""".strip()

# ── Valid domains (must match PARSER_SCHEMA enum) ───────────────────────────
VALID_DOMAINS = frozenset(
    {
        "military",
        "diplomatic",
        "economic",
        "environmental",
        "legal",
        "scientific",
        "infrastructure",
    }
)

# ── Default countries when parser returns none ──────────────────────────────
# US, Russia, Norway are the most common actors in Arctic scenarios and provide
# a useful baseline for objective evaluation when no countries are detected.
DEFAULT_COUNTRIES = ["US", "Russia", "Norway"]


# ── Structured warning codes ───────────────────────────────────────────────
# Using stable codes rather than free-form strings makes testing and telemetry
# easier. Each warning carries a code and a human-readable detail message.

# Warning severity:
#   hard  — item was dropped or structurally invalid (data loss)
#   soft  — item was auto-corrected or defaulted (no data loss)

WarningCode = Literal[
    "country_unrecognized_dropped",  # soft: unknown country name removed
    "country_long_string_extracted",  # soft: extracted country from long string
    "countries_defaulted",  # soft: no valid countries → used defaults
    "country_bleed_through_dropped",  # soft: LLM added country not in scenario text
    "action_empty_actor_dropped",  # hard: action missing actor, removed
    "action_empty_action_dropped",  # hard: action missing action field, removed
    "action_unknown_domain_defaulted",  # soft: unknown domain → "military"
    "summary_too_short_fallback",  # soft: summary < 10 chars → truncated input
    "summary_truncated",  # soft: summary > 500 chars → trimmed
    "top_level_shape_invalid",  # hard: parsed output not a dict
    "actions_not_list",  # hard: actions field not a list
    "countries_not_list",  # hard: countries field not a list
]


def _explicitly_named_countries(scenario_text: str, actions: list[dict]) -> set[str]:
    """Return countries actually present in scenario_text or action fields.

    Reuses the regex + normalization from app.analysis.query_intent so we only
    have one definition of "what counts as an explicit mention". Used to
    suppress LLM bleed-through (e.g., adding Canada to a PRC+Russia NSR
    scenario because the parser was primed by general Arctic context).
    """
    from app.analysis.query_intent import _COUNTRY_NAMES, _COUNTRY_NORMALIZATION

    found: set[str] = set()

    def _scan(text: str) -> None:
        for m in _COUNTRY_NAMES.findall(text or ""):
            canonical = _COUNTRY_NORMALIZATION.get(m.lower(), m)
            norm = normalize_country(canonical) or canonical
            if norm in VALID_COUNTRIES:
                found.add(norm)

    _scan(scenario_text)
    for a in actions or []:
        for field in ("actor", "target", "location"):
            _scan(a.get(field, "") if isinstance(a, dict) else "")
    return found


@dataclass(frozen=True, slots=True)
class ParseWarning:
    """Structured warning emitted during parse validation."""

    code: WarningCode
    detail: str


def validate_parse_output(
    parsed: dict,
    scenario_text: str,
) -> tuple[dict, list[ParseWarning]]:
    """Deterministic post-LLM validation and normalization of parser output.

    Validates and normalizes:
    - Top-level shape: must be dict with expected keys
    - countries_involved: normalize via VALID_COUNTRIES, deduplicate, default fallback
    - actions: drop items with empty actor/action (hard), normalize domain (soft)
    - scenario_summary: length check (10–500 chars), fallback to truncated input

    Returns:
        (validated_output, warnings) — warnings is a list of ParseWarning with
        stable codes for testing and telemetry.
    """
    warnings: list[ParseWarning] = []

    # ── 0. Top-level shape validation ───────────────────────────────────
    if not isinstance(parsed, dict):
        warnings.append(
            ParseWarning(
                "top_level_shape_invalid", f"expected dict, got {type(parsed).__name__}"
            )
        )
        parsed = {
            "scenario_summary": safe_truncate(scenario_text, 200),
            "actions": [],
            "countries_involved": list(DEFAULT_COUNTRIES),
        }
        return parsed, warnings

    # ── 1. Validate and normalize countries ─────────────────────────────
    raw_countries = parsed.get("countries_involved", [])
    if not isinstance(raw_countries, list):
        warnings.append(
            ParseWarning(
                "countries_not_list",
                f"expected list, got {type(raw_countries).__name__}",
            )
        )
        raw_countries = []

    countries: list[str] = []
    seen: set[str] = set()
    for c in raw_countries:
        if not isinstance(c, str):
            continue
        key = c.strip()
        if not key:
            continue
        # Parser sometimes returns parenthetical meta-strings > 40 chars
        if len(key) > 40:
            extracted = []
            for vc in VALID_COUNTRIES:
                if vc.lower() in key.lower() and vc not in seen:
                    extracted.append(vc)
                    seen.add(vc)
            if extracted:
                countries.extend(extracted)
                warnings.append(
                    ParseWarning(
                        "country_long_string_extracted",
                        f"extracted {extracted} from '{key[:50]}...'",
                    )
                )
            continue
        norm = normalize_country(key)
        if norm and norm in VALID_COUNTRIES and norm not in seen:
            countries.append(norm)
            seen.add(norm)
        elif norm is None:
            warnings.append(ParseWarning("country_unrecognized_dropped", f"'{key}'"))

    defaulted = False
    if not countries:
        countries = list(DEFAULT_COUNTRIES)
        defaulted = True
        warnings.append(
            ParseWarning("countries_defaulted", "no valid countries parsed")
        )

    # Bleed-through filter: when the scenario explicitly names countries (i.e.
    # is_generic_scenario is False), the LLM occasionally adds tangentially-
    # related Arctic states ("fellow stakeholders") that the user never asked
    # about. Drop any LLM-suggested country that is not literally present in
    # the scenario text or action fields. Skip when:
    #   - the scenario is generic (inferred countries are intentional), or
    #   - we just fell back to DEFAULT_COUNTRIES (those are a safety net, not
    #     LLM-suggested countries to validate against the text).
    is_generic = bool(parsed.get("is_generic_scenario"))
    if not is_generic and not defaulted and countries:
        explicit = _explicitly_named_countries(
            scenario_text,
            parsed.get("actions", []) if isinstance(parsed.get("actions"), list) else [],
        )
        if explicit:  # only filter when we have something to filter against
            kept: list[str] = []
            dropped: list[str] = []
            for c in countries:
                if c in explicit:
                    kept.append(c)
                else:
                    dropped.append(c)
            # Don't filter down to empty — if the LLM somehow returned only
            # countries that aren't in the text, trust the LLM rather than
            # producing a country-less result.
            if kept and dropped:
                warnings.append(
                    ParseWarning(
                        "country_bleed_through_dropped",
                        f"dropped {dropped} not named in scenario; kept {kept}",
                    )
                )
                countries = kept

    parsed["countries_involved"] = countries

    # ── 2. Validate actions ─────────────────────────────────────────────
    raw_actions = parsed.get("actions", [])
    if not isinstance(raw_actions, list):
        warnings.append(
            ParseWarning(
                "actions_not_list", f"expected list, got {type(raw_actions).__name__}"
            )
        )
        raw_actions = []

    validated_actions: list[dict] = []
    for i, action in enumerate(raw_actions):
        if not isinstance(action, dict):
            continue

        # Hard fail: empty actor → drop action
        actor = (action.get("actor") or "").strip()
        if not actor:
            warnings.append(
                ParseWarning("action_empty_actor_dropped", f"action index {i}")
            )
            continue

        # Normalize actor name to canonical country form so downstream
        # stages (conflict detection, risk scoring) can match consistently.
        _normalized_actor = normalize_country(actor)
        if _normalized_actor:
            action["actor"] = _normalized_actor

        # Hard fail: empty action field → drop action
        action_text = (action.get("action") or "").strip()
        if not action_text:
            warnings.append(
                ParseWarning("action_empty_action_dropped", f"action index {i}")
            )
            continue

        # Soft: domain validation with fuzzy matching for near-misses
        domain = (action.get("domain") or "").strip().lower()
        if domain not in VALID_DOMAINS:
            # Try fuzzy match: "naval" → "military", "diplomatic_posture" → "diplomatic"
            _DOMAIN_FUZZY: dict[str, str] = {
                "naval": "military",
                "defense": "military",
                "defence": "military",
                "political": "diplomatic",
                "diplomatic_posture": "diplomatic",
                "trade": "economic",
                "sanctions": "economic",
                "financial": "economic",
                "climate": "environmental",
                "ecological": "environmental",
                "judicial": "legal",
                "regulatory": "legal",
                "legislative": "legal",
                "research": "scientific",
                "academic": "scientific",
            }
            _fuzzy_match = _DOMAIN_FUZZY.get(domain)
            if not _fuzzy_match:
                # Substring fallback: check if any valid domain is contained
                for vd in VALID_DOMAINS:
                    if vd in domain:
                        _fuzzy_match = vd
                        break
            _resolved = _fuzzy_match or "military"
            if domain:
                warnings.append(
                    ParseWarning(
                        "action_unknown_domain_defaulted",
                        f"action index {i}: '{domain}' → '{_resolved}'",
                    )
                )
            action["domain"] = _resolved

        # Ensure all optional string fields are strings (not None)
        for field in ("target", "location", "instrument", "timeframe"):
            if action.get(field) is None:
                action[field] = ""

        # Normalize target country name for consistent matching downstream
        _target = action.get("target", "").strip()
        if _target:
            _normalized_target = normalize_country(_target)
            if _normalized_target:
                action["target"] = _normalized_target

        validated_actions.append(action)

    parsed["actions"] = validated_actions

    # ── 3. Validate scenario_summary ────────────────────────────────────
    summary = (parsed.get("scenario_summary") or "").strip()
    if len(summary) < 10:
        summary = safe_truncate(scenario_text, 200)
        warnings.append(
            ParseWarning("summary_too_short_fallback", "using truncated input")
        )
    elif len(summary) > 500:
        summary = summary[:500]
        warnings.append(ParseWarning("summary_truncated", "trimmed to 500 chars"))
    parsed["scenario_summary"] = summary

    return parsed, warnings


@observe(name="parse-scenario")
async def parse_scenario(openai_key: str, model: str, scenario_text: str) -> dict:
    client = get_openai_client(openai_key)

    # Sanitize user input before sending to LLM
    clean_text = sanitize_text(scenario_text)

    resp = await llm_call_with_retry(
        lambda: client.responses.create(
            model=model,
            input=[
                {"role": "system", "content": PARSER_PROMPT},
                {"role": "user", "content": clean_text},
            ],
            reasoning={"effort": "minimal"},
            max_output_tokens=800,
            text={
                "format": {
                    "type": "json_schema",
                    "name": "scenario_parse",
                    "strict": True,
                    "schema": PARSER_SCHEMA,
                }
            },
        )
    )

    record_usage(resp, model, stage="scenario_parse")

    raw = extract_response_text(resp)
    reasoning = extract_reasoning(resp)

    try:
        result = json.loads(raw)
    except json.JSONDecodeError:
        # Truncated or malformed — return minimal fallback
        result = {
            "scenario_summary": safe_truncate(clean_text, 200),
            "actions": [],
            "countries_involved": list(DEFAULT_COUNTRIES),
        }

    # Post-LLM deterministic validation
    result, parse_warnings = validate_parse_output(result, clean_text)
    if parse_warnings:
        result["_parse_warnings"] = [
            {"code": w.code, "detail": w.detail} for w in parse_warnings
        ]
        logger.info(
            "parse_scenario: %d validation warnings: %s",
            len(parse_warnings),
            [w.code for w in parse_warnings],
        )

    result["_reasoning"] = reasoning
    return result
