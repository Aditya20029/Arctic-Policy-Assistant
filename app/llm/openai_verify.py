import json

from app.evidence import EvidencePack
from app.llm.client import get_openai_client, record_usage
from app.config import MAX_VERIFY_OUTPUT_TOKENS, VERIFY_REASONING_EFFORT

VERIFY_SCHEMA = {
    "type": "object",
    "properties": {
        "ok": {"type": "boolean"},
        "issues": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "severity": {"type": "string", "enum": ["HIGH", "LOW"]},
                    "description": {"type": "string"},
                },
                "required": ["severity", "description"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["ok", "issues"],
    "additionalProperties": False,
}

VERIFY_PROMPT = """
You are an accuracy verifier for policy analysis answers.
Check whether the draft answer is reasonably supported by the Evidence Pack.

Classify each issue as HIGH or LOW severity:

HIGH severity (set ok=false):
- FABRICATED CLAIM: A specific factual assertion with no basis in evidence
- MISATTRIBUTION: Correct fact attributed to the wrong country or entity
- FABRICATED CITATION: A source_id that does not exist in the Evidence Pack
- CAUSAL FABRICATION: Two facts combined into an unsupported causal claim

LOW severity (note but ok can still be true):
- OVER-GENERALIZATION: Slightly broad phrasing (e.g., "Arctic nations" when evidence covers 2-3 nations)
- TEMPORAL HEDGE: Evidence is from recent years but answer says "current policy"
- INCOMPLETE COVERAGE: Answer omits some relevant details but what it says is accurate
- MINOR PHRASING: Paraphrasing that preserves meaning but isn't verbatim

Rules:
- Set ok=false ONLY if there are HIGH severity issues.
- Set ok=true if the answer is substantially correct even with LOW severity issues.
- Be fair: reasonable inferences from evidence are acceptable.
- Do not introduce new sources, links, or facts.
Return ONLY JSON matching the schema.
""".strip()


def _pack_text(pack: EvidencePack, max_chunks: int = 18) -> str:
    parts = ["EVIDENCE SOURCES:"]
    for s in pack.sources:
        parts.append(f"- {s.source_id} | {s.title}")
    parts.append("")
    parts.append("EVIDENCE CHUNKS:")
    for c in pack.chunks[:max_chunks]:
        parts.append(f"[{c.source_id} {c.chunk_id}] {c.text}")
        parts.append("")
    return "\n".join(parts)


async def verify_answer(openai_key: str, model: str, draft: dict, pack: EvidencePack) -> dict:
    client = get_openai_client(openai_key)
    resp = await client.responses.create(
        model=model,
        input=[
            {"role": "system", "content": VERIFY_PROMPT},
            {"role": "user", "content": f"DRAFT:\n{json.dumps(draft, ensure_ascii=False)}\n\n{_pack_text(pack)}"},
        ],
        reasoning={"effort": VERIFY_REASONING_EFFORT},
        max_output_tokens=MAX_VERIFY_OUTPUT_TOKENS,
        text={
            "format": {
                "type": "json_schema",
                "name": "policy_verify",
                "strict": True,
                "schema": VERIFY_SCHEMA,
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
        # Truncated or malformed response — fail-safe: trigger escalation
        return {"ok": False, "issues": ["verifier_response_truncated"]}
