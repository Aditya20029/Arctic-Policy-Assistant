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
    model: str = "gpt-5-nano",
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
        record_usage(resp, model)
        raw = extract_response_text(resp)
        parsed = json.loads(raw)
    except Exception as e:
        log.info("self_critique: LLM call failed (%s), skipping", e)
        return report

    # Source citation pattern: [C...], [L...], or [W...] in the finding text
    import re as _re
    _has_citation = _re.compile(r"\[[CLW][A-Za-z0-9_]+\]")

    critiques = parsed.get("critiques", [])
    hedged_count = 0
    skipped_count = 0
    for crit in critiques:
        idx = crit.get("index")
        status = crit.get("status", "ok")
        rewrite = crit.get("rewrite", "")
        if (
            status == "hedge"
            and rewrite
            and isinstance(idx, int)
            and 0 <= idx < len(findings)
        ):
            if isinstance(findings[idx], str) and len(rewrite) > 20:
                original = findings[idx]

                # PROTECT [LAW] and [FACT] findings that have source citations.
                # These are grounded in evidence and should stay firm — hedging
                # them turns a correct legal statement into mush.
                if (
                    (original.startswith("[LAW]") or original.startswith("[FACT]"))
                    and _has_citation.search(original)
                ):
                    skipped_count += 1
                    continue

                # Preserve the original tag
                for tag in (
                    "[LAW]",
                    "[POLICY]",
                    "[FACT]",
                    "[INFERENCE]",
                    "[GAP]",
                    "[PREMISE]",
                ):
                    if original.startswith(tag) and not rewrite.startswith(tag):
                        rewrite = f"{tag} {rewrite}"
                        break
                findings[idx] = rewrite
                hedged_count += 1

    if skipped_count > 0:
        log.info(
            "self_critique: protected %d [LAW]/[FACT] findings from hedging",
            skipped_count,
        )

    if hedged_count > 0:
        report["key_findings"] = findings
        log.info("self_critique: hedged %d/%d findings", hedged_count, len(findings))

    return report
