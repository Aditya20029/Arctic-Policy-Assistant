import json
from langfuse import observe

import logging

from app.evidence import EvidencePack
from app.llm.client import (
    get_openai_client,
    record_usage,
    extract_response_text,
    extract_reasoning,
    llm_call_with_model_fallback,
)
from app.config import MAX_VERIFY_OUTPUT_TOKENS, VERIFY_REASONING_EFFORT
from app.text_utils import sanitize_chunk, sanitize_evidence_text

log = logging.getLogger(__name__)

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
                    "problem_claim": {
                        "type": "string",
                        "description": "The specific claim text that is problematic (empty if N/A)",
                    },
                    "retrieval_hint": {
                        "type": "string",
                        "description": "Search terms that could find supporting evidence for this claim (empty if N/A)",
                    },
                },
                "required": [
                    "severity",
                    "description",
                    "problem_claim",
                    "retrieval_hint",
                ],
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

REASONING PROCESS (work through these steps systematically):
1. READ the draft answer and list each factual/legal claim it makes.
2. For EACH claim, search ALL evidence chunks — trace it to a specific chunk or note it as unsupported.
3. CHECK citations: does each cited source_id exist in the VALID SOURCE IDs list? Does the cited source actually discuss the claimed topic?
4. ASSESS inferences: are multi-source conclusions logically sound, or do they introduce unsupported causal leaps?
5. EVALUATE scope: does the answer stay within what was asked, or does it drift into unasked territory?
6. WEIGH severity: for each issue found, determine if it is a genuine fabrication (HIGH) or an imprecision (LOW).

JAG-specific verification:
- Verify that legal citations (treaty articles, UNCLOS provisions) referenced in the answer are substantiated by evidence.
- Flag if the answer conflates customary international law with binding treaty obligations without distinction.
- Flag if jurisdictional claims are stated without identifying the legal basis.

Classify each issue as HIGH or LOW severity:

HIGH severity (set ok=false):
- FABRICATED CLAIM: A specific factual assertion (not a logical inference) that cannot be found in ANY form in the evidence. You must search all chunks before flagging this. Be thorough — check ALL chunks, not just the first few.
- MISATTRIBUTION: Correct fact attributed to the wrong country or entity
- FABRICATED CITATION: A source_id that does not exist in the Evidence Pack
- CAUSAL FABRICATION: Two true facts combined into a causal claim the evidence does not support
- UNGROUNDED_CLAIM: A SPECIFIC factual assertion (a precise date, a specific number/statistic, a specific treaty article number, a named policy position) that is stated as fact WITHOUT any citation AND cannot be found in ANY of the evidence chunks. General contextual statements, widely-known legal frameworks, and reasonable inferences are NOT ungrounded. Only flag this for claims that introduce specific facts not anywhere in the evidence.

LOW severity (note but ok can still be true):
- OVER-GENERALIZATION: Slightly broad phrasing (e.g., "Arctic nations" when evidence covers 2-3 nations)
- TEMPORAL HEDGE: Evidence is from recent years but answer says "current policy"
- INCOMPLETE COVERAGE: Answer omits some relevant details but what it says is accurate
- MINOR PHRASING: Paraphrasing that preserves meaning but isn't verbatim
- WEAK_GROUNDING: A claim that is likely correct but could be more precisely tied to a specific chunk. The source discusses the general topic but the answer's specific claim isn't directly stated.
- SCOPE_EXPANSION: The answer provides additional context or discusses related topics beyond the exact question. This is acceptable if the extra context helps the JAG officer understand the legal landscape. Only flag this; do NOT set ok=false for it.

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
1. The cited source discusses the same topic, treaty, or policy area as the claim.
2. The answer's characterization of the source is a fair, reasonable reading — not reversed or fabricated.
3. If a source discusses a treaty/article and the answer summarizes its effect, that is a VALID citation (even if the source doesn't use the exact same words).

If a citation is topically related but doesn't directly support the specific claim:
- Flag as HIGH severity MISATTRIBUTION ONLY if the source clearly discusses a DIFFERENT country, treaty, or topic than what the answer claims. Do NOT flag as HIGH if the source covers the same general topic.
- Flag as LOW severity WEAK_CITATION if the source discusses the general topic but not the specific provision, article, or fact cited.

GROUNDING VERIFICATION (critical — do this FIRST):
For each factual statement in the answer, mentally trace it back to the evidence:
1. Is there a chunk that directly supports this claim? → OK (note the source)
2. Is it a reasonable inference from 2+ supported facts? → OK (permissible inference)
3. Is it unsupported background knowledge the LLM generated? → Flag as UNGROUNDED_CLAIM (HIGH)
Common ungrounded claims: specific dates not in evidence, statistics not in evidence, treaty articles not in evidence, policy positions not described in evidence.

SCOPE VERIFICATION:
Compare the question to the answer. Does the answer address topics the question did NOT ask about?
- Adding context, related legal frameworks, or operational implications = OK (LOW severity SCOPE_EXPANSION at most)
- Completely answering a different legal question that was not asked = FABRICATED CLAIM (HIGH), NOT scope issue

FIX HINTS (required for each issue):
For each issue, provide:
- problem_claim: The exact sentence or phrase from the draft that is problematic. Use "" if not applicable.
- retrieval_hint: Search terms that could find evidence to support or correct the claim (e.g., "UNCLOS Article 76 continental shelf submission Denmark"). Use "" if not applicable or if the issue is structural (like SCOPE_CREEP).

CALIBRATION (critical — read before setting ok):
- FAVOR ok=true. The goal is to catch clear fabrications, not to penalize imprecise wording.
- Before flagging ANY HIGH issue, ask: "Is this claim clearly invented, or could it be a reasonable reading of the evidence?" If reasonable, downgrade to LOW.
- If a cited source covers the same treaty, article, or policy topic as the claim, the citation is VALID — do not flag as FABRICATED_CITATION or MISATTRIBUTION.
- Paraphrasing, summarizing, or drawing inferences from evidence is NOT fabrication.
- If you find 3+ HIGH issues, step back and reconsider — you are likely being too strict.

Rules:
- Set ok=false ONLY if there are clear, unambiguous HIGH severity issues (genuine fabrication or misattribution).
- Set ok=true if the answer is substantially correct even with LOW severity issues.
- Be fair: reasonable inferences from evidence are acceptable. Do not flag inferences as fabrications.
- Do not introduce new sources, links, or facts.

EXAMPLE OUTPUT (for calibration):
{"ok": true, "issues": [
  {"severity": "LOW", "description": "TEMPORAL_HEDGE: Answer says 'current Russian policy' but evidence is from 2022.", "problem_claim": "Under current Russian policy, all vessels must obtain prior authorization.", "retrieval_hint": "Russia NSR transit authorization policy 2024"},
  {"severity": "LOW", "description": "INCOMPLETE_COVERAGE: Answer omits Norway's response to Russia's extended shelf claim.", "problem_claim": "", "retrieval_hint": "Norway continental shelf response Russia"}
]}

Return ONLY JSON matching the schema.
""".strip()


import re

_CITE_ID_RE = re.compile(r"\b([CW][A-Za-z0-9_]+)\b")


def _extract_draft_cited_ids(draft: dict) -> set[str]:
    """Extract source IDs referenced in the draft answer."""
    cited = set()
    for field in ("bluf", "executive_summary", "answer"):
        text = draft.get(field, "") or ""
        cited.update(_CITE_ID_RE.findall(text))
    for finding in draft.get("key_findings", []) or []:
        if isinstance(finding, dict):
            for v in finding.values():
                if isinstance(v, str):
                    cited.update(_CITE_ID_RE.findall(v))
        elif isinstance(finding, str):
            cited.update(_CITE_ID_RE.findall(finding))
    return cited


def _pack_text(
    pack: EvidencePack, max_chunks: int = 20, draft: dict | None = None
) -> str:
    source_map = {s.source_id: s for s in pack.sources}

    # Prioritize chunks from cited sources, then fill with top reranked
    cited_ids = _extract_draft_cited_ids(draft) if draft else set()
    cited_chunks = []
    other_chunks = []
    seen_chunk_ids: set[str] = set()

    for c in pack.chunks:
        if c.chunk_id in seen_chunk_ids:
            continue
        seen_chunk_ids.add(c.chunk_id)
        if c.source_id in cited_ids:
            cited_chunks.append(c)
        else:
            other_chunks.append(c)

    # Cited chunks first (they need verification), then fill with remaining
    top_chunks = (cited_chunks + other_chunks)[:max_chunks]

    # ── VALID SOURCE IDs (hard list for citation verification) ──
    valid_ids = sorted(source_map.keys())
    parts = [
        f"VALID SOURCE IDs (citations must be from this list): {', '.join(valid_ids)}",
        "",
    ]

    parts.append("EVIDENCE SOURCES:")
    for sid in valid_ids:
        s = source_map[sid]
        parts.append(f"  {sid} | {s.title}")
    parts.append("")

    parts.append("EVIDENCE CHUNKS (ordered by relevance, rank 1 = most relevant):")
    for rank, c in enumerate(top_chunks, start=1):
        clean = sanitize_chunk(c.text)
        clean = sanitize_evidence_text(clean)
        if not clean:
            continue
        section = ""
        if hasattr(c, "section_path") and c.section_path:
            section = f" | {c.section_path}"
        elif hasattr(c, "heading") and c.heading:
            section = f" | {c.heading}"
        cited_marker = " | CITED" if c.source_id in cited_ids else ""
        parts.append(f"[rank:{rank} | SOURCE:{c.source_id}{section}{cited_marker}]")
        parts.append(clean)
        parts.append("")
    return "\n".join(parts)


@observe(name="verify-answer")
async def verify_answer(
    openai_key: str, model: str, draft: dict, pack: EvidencePack
) -> dict:
    # Build user message with optional grounding contract context
    user_parts = [f"DRAFT:\n{json.dumps(draft, ensure_ascii=False)}"]
    must_cite = pack.diagnostics.get("must_cite_source_ids", [])
    must_cite_chunks = pack.diagnostics.get("must_cite_chunk_ids", [])
    query_type = pack.diagnostics.get("query_type")
    if must_cite:
        user_parts.append(
            f"\nMUST-CITE SOURCES (answer MUST cite these): {', '.join(must_cite)}"
        )
    if must_cite_chunks:
        user_parts.append(
            f"\nMUST-CITE CHUNKS (answer must reference content from these): {', '.join(must_cite_chunks)}"
        )
    if query_type:
        user_parts.append(f"\nQUERY TYPE: {query_type}")
    user_parts.append(f"\n{_pack_text(pack, draft=draft)}")
    user_message = "\n".join(user_parts)

    client = get_openai_client(openai_key)

    def _call(_model: str):
        return client.responses.create(
            model=_model,
            input=[
                {"role": "system", "content": VERIFY_PROMPT},
                {"role": "user", "content": user_message},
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

    resp = await llm_call_with_model_fallback(_call, model)

    record_usage(resp, model, stage="verify")

    # Truncation detection
    _stop_reason = (
        getattr(resp, "stop_reason", None) or getattr(resp, "finish_reason", None) or ""
    )
    if _stop_reason in ("length", "max_tokens"):
        log.warning(
            "Verifier response truncated at token limit — JSON may be incomplete"
        )

    raw = extract_response_text(resp)
    reasoning = extract_reasoning(resp)

    try:
        result = json.loads(raw)
        result["_reasoning"] = reasoning
        return result
    except json.JSONDecodeError:
        # Truncated or malformed response — fail-safe: trigger escalation
        return {
            "ok": False,
            "issues": [
                {
                    "severity": "HIGH",
                    "description": "verifier_response_truncated",
                    "problem_claim": "",
                    "retrieval_hint": "",
                }
            ],
            "_reasoning": reasoning,
        }
