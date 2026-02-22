"""
Parse a scenario text into structured actions and involved countries using gpt-5-nano.
"""
import json
from langfuse import observe

from app.llm.client import get_openai_client, record_usage, extract_response_text, extract_reasoning, llm_call_with_retry
from app.text_utils import sanitize_text, safe_truncate

PARSER_SCHEMA = {
    "type": "object",
    "properties": {
        "scenario_summary": {
            "type": "string",
            "description": "One-paragraph summary of the scenario."
        },
        "actions": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "actor": {"type": "string", "description": "Country or entity performing the action."},
                    "action": {"type": "string", "description": "What the actor does."},
                    "domain": {"type": "string", "enum": ["military", "diplomatic", "economic", "environmental", "legal", "scientific", "infrastructure"]},
                    "location": {"type": "string", "description": "Geographic area or waterway."},
                },
                "required": ["actor", "action", "domain", "location"],
                "additionalProperties": False,
            },
        },
        "countries_involved": {
            "type": "array",
            "items": {"type": "string"},
            "description": "All countries whose objectives should be evaluated."
        },
    },
    "required": ["scenario_summary", "actions", "countries_involved"],
    "additionalProperties": False,
}

PARSER_PROMPT = """You are a scenario parser for Arctic legal and military analysis supporting JAG (Judge Advocate General) officers.
Given a scenario description, extract:
1. A concise summary emphasizing legal and operational aspects
2. A list of discrete actions (who does what, in which domain, where) — classify domain accurately: use "legal" for treaty disputes, jurisdictional claims, or law enforcement actions; use "military" for deployments, exercises, FONOPs, or armed actions
3. All countries whose government objectives should be evaluated

Be thorough: include countries explicitly mentioned AND countries with known legal interests in the area.
For Arctic scenarios, always consider: US, Russia, Norway, Canada, Denmark (Greenland), Sweden, Finland, Iceland.
Only include countries that are clearly relevant to the scenario.
Return JSON matching the schema.""".strip()


@observe(name="parse-scenario")
async def parse_scenario(openai_key: str, model: str, scenario_text: str) -> dict:
    client = get_openai_client(openai_key)

    # Sanitize user input before sending to LLM
    clean_text = sanitize_text(scenario_text)

    resp = await llm_call_with_retry(lambda: client.responses.create(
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
    ))

    record_usage(resp, model)

    raw = extract_response_text(resp)
    reasoning = extract_reasoning(resp)

    try:
        result = json.loads(raw)
        result["_reasoning"] = reasoning
        return result
    except json.JSONDecodeError:
        # Truncated or malformed — return minimal fallback
        return {
            "scenario_summary": safe_truncate(clean_text, 200),
            "actions": [],
            "countries_involved": ["US", "Russia", "Norway"],
            "_reasoning": reasoning,
        }
