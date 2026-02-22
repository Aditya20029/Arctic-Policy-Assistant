"""
Evidence summarization: compress raw evidence chunks into focused briefs
per country before sending to the evaluator.

Higher information density = better evaluator decisions with less noise.
"""
import json
import logging
from langfuse import observe

from app.llm.client import get_openai_client, record_usage, extract_response_text, extract_reasoning, llm_call_with_retry
from app.text_utils import sanitize_chunk, safe_truncate, is_garbled

log = logging.getLogger(__name__)

SUMMARIZE_PROMPT = """You are an Arctic legal evidence summarizer supporting JAG (Judge Advocate General) analysis.
Given a set of evidence chunks and a scenario context, produce a concise
summary of the key legally relevant facts organized by topic.

Rules:
- Prioritize TREATY OBLIGATIONS, LEGAL AUTHORITIES, JURISDICTIONAL CLAIMS, and OFFICIAL LEGAL POSITIONS.
- Highlight UNCLOS provisions, bilateral agreements, customary international law, and ROE/LOAC references when present.
- Also include FACTS, POLICIES, and OFFICIAL POSITIONS relevant to the scenario.
- Preserve source_id references in [brackets] so the evaluator can cite them.
- Remove redundant/duplicate information across chunks.
- Keep the summary under 2000 characters.
- Do NOT add interpretation — only consolidate what the evidence says.

Return a JSON object with one field: "summary" (string).""".strip()

SUMMARIZE_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {
            "type": "string",
            "description": "Consolidated evidence summary with [source_id] references.",
        },
    },
    "required": ["summary"],
    "additionalProperties": False,
}


@observe(name="summarize-evidence")
async def summarize_evidence_for_country(
    openai_key: str,
    scenario_summary: str,
    country: str,
    evidence_chunks: list[dict],
    model: str = "gpt-5-nano",
) -> tuple[list[dict], list[str]]:
    """
    Summarize evidence chunks into a focused brief for a specific country.
    Returns a tuple of (chunks_list, reasoning_list):
    - chunks_list: synthetic summary chunk + original chunks
    - reasoning_list: chain-of-thought from the LLM (may be empty)
    """
    if len(evidence_chunks) < 8:
        # Not enough chunks to benefit from summarization — skip the LLM call
        return evidence_chunks, []

    client = get_openai_client(openai_key)

    # Build input text from chunks — sanitize before sending to LLM
    chunk_texts = []
    for c in evidence_chunks[:25]:  # Cap input to avoid token overflow
        clean = sanitize_chunk(c['text'])
        if clean and not is_garbled(clean):
            chunk_texts.append(f"[{c['source_id']}] {safe_truncate(clean, 800)}")

    user_text = f"SCENARIO: {scenario_summary}\nCOUNTRY FOCUS: {country}\n\nEVIDENCE CHUNKS:\n" + "\n\n".join(chunk_texts)

    try:
        resp = await llm_call_with_retry(lambda: client.responses.create(
            model=model,
            input=[
                {"role": "system", "content": SUMMARIZE_PROMPT},
                {"role": "user", "content": user_text},
            ],
            reasoning={"effort": "minimal"},
            max_output_tokens=2500,
            text={
                "format": {
                    "type": "json_schema",
                    "name": "evidence_summary",
                    "strict": True,
                    "schema": SUMMARIZE_SCHEMA,
                }
            },
        ))

        record_usage(resp, model)

        raw = extract_response_text(resp)
        reasoning = extract_reasoning(resp)

        parsed = json.loads(raw)
        summary_text = parsed.get("summary", "")

        if not summary_text:
            return evidence_chunks, reasoning

        # Create a synthetic "summary chunk" and prepend it
        # Preserve section_path + heading so scope hooks in the evaluator fire correctly.
        # Include all contributing source_ids so multi-source citations remain valid.
        source_ids = list(dict.fromkeys(c["source_id"] for c in evidence_chunks[:10]))
        summary_chunk = {
            "source_id": source_ids[0] if source_ids else "SUMMARY",
            "source_ids": source_ids,  # full list for multi-source citation grounding
            "text": f"[EVIDENCE SUMMARY FOR {country}]\n{summary_text}",
            "section_path": f"Evidence Summary > {country}",
            "heading": f"Evidence Summary for {country}",
        }

        # Return summary first, then top original chunks for citation grounding
        return [summary_chunk] + evidence_chunks[:20], reasoning

    except Exception as e:
        log.warning("Evidence summarization failed for %s: %s", country, e)
        return evidence_chunks, []
