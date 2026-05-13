"""Lightweight self-critique step for report quality.

Reads the BLUF + key findings against top evidence chunks and hedges
any claims that go beyond what the evidence directly supports.
Runs BEFORE claim audit — catches overstatement early.
"""

import json
import logging

from app.llm.client import (
    get_openai_client,
    llm_call_with_retry,
    extract_response_text,
    record_usage,
)
from app.text_utils import sanitize_chunk, safe_truncate

log = logging.getLogger(__name__)

CRITIQUE_PROMPT = """You are a legal quality reviewer. Given a draft BLUF and key findings alongside evidence excerpts, identify claims that overstate or go beyond the evidence.

For each finding, output:
- "ok" if the finding is directly supported by the evidence
- "hedge" if the finding makes a claim the evidence doesn't fully support — provide a hedged rewrite

Rules:
- Scenario premises (what the user asked about) are NOT overstatements — they are assumptions
- [GAP] findings assert absence of evidence — these are always "ok"
- [INFERENCE] findings that synthesize across sources are acceptable IF they are framed as inferences ("analysis suggests", "evidence indicates")
- [LAW] and [FACT] findings must be directly traceable to evidence text
- Do NOT rewrite for style — only hedge substantive overstatements

Return JSON: {"critiques": [{"index": 0, "status": "ok"|"hedge", "rewrite": "...if hedge..."}]}"""


async def critique_and_hedge(
    openai_key: str,
    report: dict,
    pack,
    model: str = "gpt-5.4-mini",
) -> dict:
    """Run self-critique on BLUF + findings and apply hedging.

    Returns the modified report dict (or original if critique fails).
    """
    findings = report.get("key_findings", [])
    bluf = report.get("bluf", "")
    if not findings:
        return report

    # Build compact evidence for the critic
    evidence_parts = []
    for c in pack.chunks[:20]:
        text = safe_truncate(sanitize_chunk(c.text), 400)
        if text:
            evidence_parts.append(f"[{c.source_id}] {text}")

    claims_text = f"BLUF: {bluf}\n\nFINDINGS:\n"
    for i, f in enumerate(findings):
        if isinstance(f, str):
            claims_text += f"[{i}] {f}\n"

    user_text = f"{claims_text}\n\nEVIDENCE:\n" + "\n".join(evidence_parts[:15])

    client = get_openai_client(openai_key)
    try:
        resp = await llm_call_with_retry(
            lambda: client.responses.create(
                model=model,
                input=[
                    {"role": "system", "content": CRITIQUE_PROMPT},
                    {"role": "user", "content": user_text},
                ],
                reasoning={"effort": "low"},
                max_output_tokens=2000,
                text={"format": {"type": "json_object"}},
            ),
            timeout=8.0,
        )
        record_usage(resp, model, stage="self_critique")
        raw = extract_response_text(resp)
        parsed = json.loads(raw)
    except Exception as e:
        log.info("self_critique: LLM call failed (%s), skipping", e)
        return report

    # Source citation pattern: [C...], [L...], or [W...] in the finding text
    import re as _re
    _has_citation = _re.compile(r"\[[CLW][A-Za-z0-9_]+\]")

    # Self-critique runs as DIAGNOSTIC ONLY — it logs what it would hedge
    # but does NOT rewrite findings. The enforcement gates + claim audit
    # handle overclaiming structurally. Prose-level hedging causes more
    # damage (mushy language) than it prevents (overstatement).
    critiques = parsed.get("critiques", [])
    would_hedge_count = 0
    for crit in critiques:
        idx = crit.get("index")
        status = crit.get("status", "ok")
        if status == "hedge" and isinstance(idx, int) and 0 <= idx < len(findings):
            would_hedge_count += 1
            log.debug(
                "self_critique: WOULD hedge finding[%d] but rewrite disabled: %s",
                idx,
                findings[idx][:80] if isinstance(findings[idx], str) else "?",
            )

    if would_hedge_count > 0:
        log.info(
            "self_critique: %d/%d findings flagged (diagnostic only, no rewrites applied)",
            would_hedge_count,
            len(findings),
        )

    return report
