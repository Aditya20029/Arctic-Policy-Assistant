"""
Parse a scenario text into structured actions and involved countries using gpt-5-nano.
"""
import json

from app.llm.client import get_openai_client, record_usage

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

PARSER_PROMPT = """You are a scenario parser for Arctic policy analysis.
Given a scenario description, extract:
1. A concise summary
2. A list of discrete actions (who does what, in which domain, where)
3. All countries whose government objectives should be evaluated

Be thorough: include countries explicitly mentioned AND countries with known interests in the area.
For Arctic scenarios, always consider: US, Russia, Norway, Canada, Denmark (Greenland), Sweden, Finland, Iceland.
Only include countries that are clearly relevant to the scenario.
Return JSON matching the schema.""".strip()


async def parse_scenario(openai_key: str, model: str, scenario_text: str) -> dict:
    client = get_openai_client(openai_key)

    resp = await client.responses.create(
        model=model,
        input=[
            {"role": "system", "content": PARSER_PROMPT},
            {"role": "user", "content": scenario_text},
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

    record_usage(resp, model)

    raw = getattr(resp, "output_text", None)
    if raw is None:
        raw = resp.output[0].content[0].text

    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        # Truncated or malformed — return minimal fallback
        return {
            "scenario_summary": scenario_text[:200],
            "actions": [],
            "countries_involved": ["US", "Russia", "Norway"],
        }
