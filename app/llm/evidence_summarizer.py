"""
Evidence summarization: compress raw evidence chunks into focused briefs
per country before sending to the evaluator.

Higher information density = better evaluator decisions with less noise.
"""
import json
import logging
import re
from langfuse import observe

from app.llm.client import get_openai_client, record_usage, extract_response_text, extract_reasoning, llm_call_with_retry
from app.text_utils import sanitize_chunk, safe_truncate, is_garbled

log = logging.getLogger(__name__)


# ── Deterministic modal drift detector ──
# Checks whether the LLM summary preserved legal modals faithfully.
# No LLM call — pure string matching against evidence chunks.

LEGAL_MODALS = frozenset({"shall", "must", "may", "should", "prohibited", "unless", "except", "notwithstanding"})

# Pattern: legal modal as a whole word (case-insensitive)
_MODAL_PATTERN = re.compile(
    r'\b(' + '|'.join(re.escape(m) for m in sorted(LEGAL_MODALS, key=len, reverse=True)) + r')\b',
    re.IGNORECASE,
)
# Pattern: [source_id/chunk_id] reference
_CHUNK_REF_PATTERN = re.compile(r'\[([^\]]+?)/([^\]]+?)\]')

# Modal severity ranking: higher = stronger obligation.
# A "downgrade" means the summary uses a weaker modal than the source.
_MODAL_STRENGTH = {
    "shall": 5, "must": 5, "prohibited": 5,
    "unless": 3, "except": 3, "notwithstanding": 3,
    "should": 2,
    "may": 1,
}

# Equivalence groups: modals that express the same legal force.
# "prohibited" ≡ "shall not" ≡ "must not" ≡ "may not" (as prohibition).
# Prevents false drift when summary rephrases "shall not X" as "X is prohibited".
_MODAL_EQUIVALENCE: dict[str, frozenset[str]] = {
    "prohibited": frozenset({"prohibited", "shall not", "must not", "may not"}),
    "shall": frozenset({"shall", "must"}),
    "must": frozenset({"shall", "must"}),
}

# Pattern: negated modals ("shall not", "must not", "may not") — checked before single-word
_NEGATED_MODAL_PATTERN = re.compile(
    r'\b(shall\s+not|must\s+not|may\s+not)\b', re.IGNORECASE,
)


def detect_modal_drift(summary_text: str, evidence_chunks: list[dict]) -> dict:
    """Detect when the summary uses weaker/stronger modals than the source evidence.

    Pure deterministic check — no LLM. Compares legal modals near [source/chunk]
    references in the summary against the actual chunk text.

    Returns:
        {
            "modal_drift_detected": bool,
            "drifts": [{"modal_in_summary": "may", "modal_in_source": "shall",
                        "chunk_ref": "C123/C123:C5", "direction": "downgrade"}],
        }
    """
    if not summary_text or not evidence_chunks:
        return {"modal_drift_detected": False, "drifts": []}

    # Build lookup: (source_id, chunk_id) -> chunk text
    chunk_lookup: dict[tuple[str, str], str] = {}
    for c in evidence_chunks:
        sid = c.get("source_id", "")
        cid = c.get("chunk_id", "")
        text = c.get("text", "")
        if sid and text:
            chunk_lookup[(sid, cid)] = text.lower()
            # Also index without chunk_id for fallback matching
            if cid:
                chunk_lookup[(sid, "")] = text.lower()

    drifts = []

    # Find all [source_id/chunk_id] references in the summary
    for ref_match in _CHUNK_REF_PATTERN.finditer(summary_text):
        ref_sid = ref_match.group(1)
        ref_cid = ref_match.group(2)
        ref_start = ref_match.start()
        ref_end = ref_match.end()

        # Look up chunk text
        chunk_text = chunk_lookup.get((ref_sid, ref_cid))
        if not chunk_text:
            chunk_text = chunk_lookup.get((ref_sid, ""))
        if not chunk_text:
            continue  # Can't verify — skip

        # Extract context window around the reference in the summary (±120 chars)
        ctx_start = max(0, ref_start - 120)
        ctx_end = min(len(summary_text), ref_end + 120)
        context = summary_text[ctx_start:ctx_end].lower()

        # Find modals in context — check negated forms first, then single-word
        summary_negated = {m.lower().replace(r'\s+', ' ') for m in _NEGATED_MODAL_PATTERN.findall(context)}
        summary_singles = {m.lower() for m in _MODAL_PATTERN.findall(context)}
        source_negated = {m.lower().replace(r'\s+', ' ') for m in _NEGATED_MODAL_PATTERN.findall(chunk_text)}
        source_singles = {m.lower() for m in _MODAL_PATTERN.findall(chunk_text)}

        # Combine: negated modals are strength-5 prohibitions
        summary_modals_all = summary_singles | summary_negated
        source_modals_all = source_singles | source_negated

        if not summary_modals_all or not source_modals_all:
            continue

        def _are_equivalent(a: str, b: str) -> bool:
            """Check if two modals are semantically equivalent."""
            if a == b:
                return True
            # Check equivalence groups
            for group in _MODAL_EQUIVALENCE.values():
                if a in group and b in group:
                    return True
            # Negated forms are equivalent to "prohibited"
            negated = {"shall not", "must not", "may not"}
            if a in negated and b in negated:
                return True
            if a == "prohibited" and b in negated:
                return True
            if b == "prohibited" and a in negated:
                return True
            return False

        def _effective_strength(modal: str) -> int:
            """Get strength, treating negated modals as prohibitions (strength 5)."""
            if modal in {"shall not", "must not", "may not"}:
                return 5  # prohibition
            return _MODAL_STRENGTH.get(modal, 0)

        # Check for drift: summary uses a modal not present/equivalent in source
        for sm in summary_modals_all:
            sm_strength = _effective_strength(sm)

            # If equivalent modal exists in source, no drift
            if any(_are_equivalent(sm, src_m) for src_m in source_modals_all):
                continue

            # Check if source has a different-strength modal
            for src_m in source_modals_all:
                src_strength = _effective_strength(src_m)

                if sm_strength < src_strength:
                    drifts.append({
                        "modal_in_summary": sm,
                        "modal_in_source": src_m,
                        "chunk_ref": f"{ref_sid}/{ref_cid}",
                        "direction": "downgrade",
                    })
                elif sm_strength > src_strength:
                    drifts.append({
                        "modal_in_summary": sm,
                        "modal_in_source": src_m,
                        "chunk_ref": f"{ref_sid}/{ref_cid}",
                        "direction": "upgrade",
                    })

    # Deduplicate drifts
    seen = set()
    unique_drifts = []
    for d in drifts:
        key = (d["modal_in_summary"], d["modal_in_source"], d["chunk_ref"])
        if key not in seen:
            seen.add(key)
            unique_drifts.append(d)

    if unique_drifts:
        log.warning("Modal drift detected: %d instance(s) — %s",
                     len(unique_drifts), unique_drifts[:3])

    return {
        "modal_drift_detected": len(unique_drifts) > 0,
        "drifts": unique_drifts,
    }

SUMMARIZE_PROMPT = """You are an Arctic legal evidence summarizer supporting JAG (Judge Advocate General) analysis.
Given a set of evidence chunks and a scenario context, produce a concise
summary of the key legally relevant facts organized by topic.

Rules:
- Prioritize TREATY OBLIGATIONS, LEGAL AUTHORITIES, JURISDICTIONAL CLAIMS, and OFFICIAL LEGAL POSITIONS.
- Highlight UNCLOS provisions, bilateral agreements, customary international law, and ROE/LOAC references when present.
- Also include FACTS, POLICIES, and OFFICIAL POSITIONS relevant to the scenario.
- Preserve source_id AND chunk_id references in [source_id/chunk_id] brackets so the evaluator can cite them.
- Remove redundant/duplicate information across chunks.
- Keep the summary under 2000 characters.
- Do NOT add interpretation — only consolidate what the evidence says.

QUALIFIER PRESERVATION (CRITICAL):
Preserve VERBATIM the following legal modals and qualifiers:
  shall, must, may, should, unless, except, provided that, only if, subject to, notwithstanding.
Do NOT paraphrase "shall" as "should" or "must" as "may".
Do NOT paraphrase "shall" as "will" or "prohibited" as "discouraged".
For each must/shall/prohibited bullet, quote at least one verbatim snippet (≤20 words) with [source_id/chunk_id].

QUALIFIER PRESERVATION REMINDER:
"shall" means "shall" — never downgrade to "should" or "may".
"must" means "must" — never downgrade to "should" or "may".
"prohibited" means "prohibited" — never soften to "discouraged" or "not recommended".

NOT-ESTABLISHED LIST:
After the summary, list any legal qualifiers, conditions, or exceptions that the evidence MENTIONS
but does NOT establish with sufficient specificity (e.g., "Article 234 referenced but specific
ice-covered area boundaries not defined in evidence").

Return a JSON object with fields: "summary" (string), "qualifiers_preserved" (array of strings),
"not_established" (array of strings).""".strip()

SUMMARIZE_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {
            "type": "string",
            "description": "Consolidated evidence summary with [source_id/chunk_id] references and verbatim legal qualifiers.",
        },
        "qualifiers_preserved": {
            "type": "array",
            "items": {"type": "string"},
            "description": "List of verbatim legal qualifiers preserved from evidence (e.g., 'shall notify within 48 hours [C123/C123:C5]').",
        },
        "not_established": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Legal qualifiers or conditions mentioned but not established with sufficient specificity in the evidence.",
        },
    },
    "required": ["summary", "qualifiers_preserved", "not_established"],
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
            cid = c.get('chunk_id', '')
            ref = f"[{c['source_id']}/{cid}]" if cid else f"[{c['source_id']}]"
            chunk_texts.append(f"{ref} {safe_truncate(clean, 800)}")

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
        qualifiers_preserved = parsed.get("qualifiers_preserved", [])
        not_established = parsed.get("not_established", [])

        if not summary_text:
            return evidence_chunks, reasoning

        # ── Deterministic modal drift check ──
        modal_drift = detect_modal_drift(summary_text, evidence_chunks)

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
            "qualifiers_preserved": qualifiers_preserved,
            "not_established": not_established,
            "modal_drift": modal_drift,
        }

        # Return summary first, then top original chunks for citation grounding
        return [summary_chunk] + evidence_chunks[:20], reasoning

    except Exception as e:
        log.warning("Evidence summarization failed for %s: %s", country, e)
        return evidence_chunks, []
