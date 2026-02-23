import json
from langfuse import observe

from app.evidence import EvidencePack
from app.llm.client import get_openai_client, record_usage, extract_response_text, extract_reasoning, llm_call_with_retry
from app.config import MAX_VERIFY_OUTPUT_TOKENS, VERIFY_REASONING_EFFORT
from app.text_utils import sanitize_chunk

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
You are an accuracy verifier for legal intelligence answers used by JAG (Judge Advocate General) officers.
Check whether the draft answer is reasonably supported by the Evidence Pack.

JAG-specific verification:
- Verify that legal citations (treaty articles, UNCLOS provisions) referenced in the answer are substantiated by evidence.
- Flag if the answer conflates customary international law with binding treaty obligations without distinction.
- Flag if jurisdictional claims are stated without identifying the legal basis.

Classify each issue as HIGH or LOW severity:

HIGH severity (set ok=false):
- FABRICATED CLAIM: A specific factual assertion (not a logical inference) that cannot be found in ANY form in the evidence. You must search all chunks before flagging this.
- MISATTRIBUTION: Correct fact attributed to the wrong country or entity
- FABRICATED CITATION: A source_id that does not exist in the Evidence Pack
- CAUSAL FABRICATION: Two true facts combined into a causal claim the evidence does not support

LOW severity (note but ok can still be true):
- OVER-GENERALIZATION: Slightly broad phrasing (e.g., "Arctic nations" when evidence covers 2-3 nations)
- TEMPORAL HEDGE: Evidence is from recent years but answer says "current policy"
- INCOMPLETE COVERAGE: Answer omits some relevant details but what it says is accurate
- MINOR PHRASING: Paraphrasing that preserves meaning but isn't verbatim

PERMISSIBLE INFERENCES (do NOT flag these):
A conclusion logically derived from 2+ pieces of evidence is acceptable. Example:
- Evidence 1: "Russia controls icebreaker fleets on the NSR"
- Evidence 2: "Arctic shipping through the NSR increased 30% in 2024"
- Permissible inference: "Russia has significant leverage over Arctic shipping routes"
- NOT permissible: "Russia plans to block Arctic shipping" (intent not evidenced)

For each citation in the answer, verify it exists in the VALID SOURCE IDs list printed at the top of the context AND that the answer's claim about that source is a fair representation (not taken out of context or reversed).

CITATION CHECK RULE (critical): Before flagging FABRICATED CITATION, look up the cited ID in the VALID SOURCE IDs list. If the ID is present in that list, it is NOT fabricated — do not flag it as HIGH severity. Only flag FABRICATED CITATION if the cited ID is completely absent from the VALID SOURCE IDs list.

CITATION-CLAIM ALIGNMENT CHECK:
For each citation used in the answer, verify:
1. The cited source actually contains the specific fact or legal provision mentioned in the claim.
2. The citation is not just topically related — it must DIRECTLY support the specific claim made.
3. If the answer says "under UNCLOS Article 56" and cites source X, check that source X actually discusses Article 56 specifically (not just UNCLOS generally).
4. If the answer attributes a policy to a specific country and cites source Y, verify that source Y actually discusses that country's policy (not a different country's).

If a citation is topically related but doesn't directly support the specific claim:
- Flag as HIGH severity MISATTRIBUTION if a specific fact is attributed to the wrong source entirely.
- Flag as LOW severity WEAK_CITATION if the source discusses the general topic but not the specific provision, article, or fact cited. Include the specific claim and what the source actually discusses.

Rules:
- Set ok=false ONLY if there are HIGH severity issues.
- Set ok=true if the answer is substantially correct even with LOW severity issues.
- Be fair: reasonable inferences from evidence are acceptable. Do not flag inferences as fabrications.
- Do not introduce new sources, links, or facts.
Return ONLY JSON matching the schema.
""".strip()


def _pack_text(pack: EvidencePack, max_chunks: int = 20) -> str:
    source_map = {s.source_id: s for s in pack.sources}
    # Preserve reranker order — best chunks first (do NOT re-sort alphabetically)
    top_chunks = pack.chunks[:max_chunks]

    # ── VALID SOURCE IDs (hard list for citation verification) ──
    valid_ids = sorted(source_map.keys())
    parts = [f"VALID SOURCE IDs (citations must be from this list): {', '.join(valid_ids)}", ""]

    parts.append("EVIDENCE SOURCES:")
    for sid in valid_ids:
        s = source_map[sid]
        parts.append(f"  {sid} | {s.title}")
    parts.append("")

    parts.append("EVIDENCE CHUNKS (ordered by relevance, rank 1 = most relevant):")
    for rank, c in enumerate(top_chunks, start=1):
        clean = sanitize_chunk(c.text)
        if not clean:
            continue
        section = ""
        if hasattr(c, "section_path") and c.section_path:
            section = f" | {c.section_path}"
        elif hasattr(c, "heading") and c.heading:
            section = f" | {c.heading}"
        parts.append(f"[rank:{rank} | SOURCE:{c.source_id}{section}]")
        parts.append(clean)
        parts.append("")
    return "\n".join(parts)


@observe(name="verify-answer")
async def verify_answer(openai_key: str, model: str, draft: dict, pack: EvidencePack) -> dict:
    client = get_openai_client(openai_key)
    resp = await llm_call_with_retry(lambda: client.responses.create(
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
    ))

    record_usage(resp, model)

    raw = extract_response_text(resp)
    reasoning = extract_reasoning(resp)

    try:
        result = json.loads(raw)
        result["_reasoning"] = reasoning
        return result
    except json.JSONDecodeError:
        # Truncated or malformed response — fail-safe: trigger escalation
        return {"ok": False, "issues": [{"severity": "HIGH", "description": "verifier_response_truncated"}], "_reasoning": reasoning}
