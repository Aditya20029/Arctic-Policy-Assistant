"""
Post-composition claim↔citation audit.

After compose_report() produces a report, this module extracts atomic claims
from the BLUF and key_findings, then verifies each claim against the actually
cited evidence chunks. Returns verdicts (SUPPORTED, PARTIAL, NOT_SUPPORTED)
and flags any unsupported BLUF claims for [CAUTION] prepending.

Non-fatal: all errors are caught and logged. Pipeline continues without audit
if this module fails.
"""
import json
import logging
import re
from langfuse import observe

from app.llm.client import get_openai_client, record_usage, extract_response_text, llm_call_with_retry
from app.text_utils import sanitize_chunk, safe_truncate
from app.evidence_gap import (
    EvidenceGap,
    GAP_SOURCE_FINDINGS_CORRECTION,
    GAP_TYPE_UNSUPPORTED_CLAIM,
)

log = logging.getLogger(__name__)

# ── Claim extraction ──

_SENTENCE_SPLIT = re.compile(r'(?<=[.!?])\s+')
_SOURCE_ID_RE = re.compile(r'\b[CW][A-Za-z0-9_]+\b')


def _extract_claims(report: dict) -> list[str]:
    """Extract atomic claims from BLUF + top key_findings. Caps at 12."""
    claims = []

    # BLUF sentences
    bluf = report.get("bluf", "") or ""
    if bluf:
        sentences = _SENTENCE_SPLIT.split(bluf.strip())
        claims.extend(s.strip() for s in sentences if len(s.strip()) > 20)

    # Top key_findings (up to 6 for broader coverage)
    findings = report.get("key_findings", []) or []
    for f in findings[:6]:
        if isinstance(f, dict):
            text = f.get("finding", "") or f.get("description", "") or ""
        elif isinstance(f, str):
            text = f
        else:
            continue
        text = text.strip()
        if len(text) > 20:
            claims.append(text)

    return claims[:12]


def _extract_cited_source_ids(report: dict) -> set[str]:
    """Extract all source_ids referenced in the report text fields."""
    cited = set()
    # Search across all text fields in the report
    for field in ("bluf", "executive_summary"):
        text = report.get(field, "") or ""
        cited.update(_SOURCE_ID_RE.findall(text))

    for finding in report.get("key_findings", []) or []:
        if isinstance(finding, dict):
            for v in finding.values():
                if isinstance(v, str):
                    cited.update(_SOURCE_ID_RE.findall(v))
        elif isinstance(finding, str):
            cited.update(_SOURCE_ID_RE.findall(finding))

    for action in report.get("recommended_actions", []) or []:
        if isinstance(action, dict):
            for v in action.values():
                if isinstance(v, str):
                    cited.update(_SOURCE_ID_RE.findall(v))

    for auth in report.get("authorities_and_constraints", []) or []:
        if isinstance(auth, dict):
            for v in auth.values():
                if isinstance(v, str):
                    cited.update(_SOURCE_ID_RE.findall(v))

    return cited


def _build_audit_evidence(report: dict, pack) -> list[dict]:
    """Build evidence set from cited chunks + top reranked chunks.

    Ensures the audit evaluates the actual cited evidence, not just
    the generic top-15. Fills to ~20 total, deduped.
    """
    cited_source_ids = _extract_cited_source_ids(report)

    evidence = []
    seen_chunk_ids = set()

    # First: all chunks from cited sources
    for c in pack.chunks:
        if c.source_id in cited_source_ids and c.chunk_id not in seen_chunk_ids:
            evidence.append({
                "source_id": c.source_id,
                "chunk_id": c.chunk_id,
                "text": safe_truncate(sanitize_chunk(c.text), 600),
            })
            seen_chunk_ids.add(c.chunk_id)

    # Then: fill with top reranked chunks for broader context
    for c in pack.chunks[:25]:
        if c.chunk_id not in seen_chunk_ids:
            evidence.append({
                "source_id": c.source_id,
                "chunk_id": c.chunk_id,
                "text": safe_truncate(sanitize_chunk(c.text), 600),
            })
            seen_chunk_ids.add(c.chunk_id)
        if len(evidence) >= 20:
            break

    return evidence


# ── Audit LLM call ──

AUDIT_PROMPT = """You are a legal claim verification auditor.

Given a list of claims from a legal analysis report and a set of evidence excerpts,
determine whether each claim is supported by the evidence.

RULES:
- SUPPORTED: The evidence directly supports the specific claim (not just the topic).
- PARTIAL: The evidence supports the general topic but not the specific legal detail.
- NOT_SUPPORTED: No evidence supports this specific claim.

CRITICAL PRECISION RULE:
If the evidence mentions "UNCLOS" generally but the claim references "UNCLOS Art. 234"
specifically, that is PARTIAL at best, NOT SUPPORTED.
If the excerpt supports only the general topic but not the specific claim,
verdict MUST be PARTIAL or NOT_SUPPORTED.

Return a JSON object with fields:
- "claim_verdicts": array of objects with "claim_index" (int), "verdict" (SUPPORTED|PARTIAL|NOT_SUPPORTED), "reason" (string, 1 sentence)
- "audit_summary": string (e.g., "7/8 supported")""".strip()

AUDIT_SCHEMA = {
    "type": "object",
    "properties": {
        "claim_verdicts": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "claim_index": {"type": "integer"},
                    "verdict": {
                        "type": "string",
                        "enum": ["SUPPORTED", "PARTIAL", "NOT_SUPPORTED"],
                    },
                    "reason": {"type": "string"},
                },
                "required": ["claim_index", "verdict", "reason"],
                "additionalProperties": False,
            },
        },
        "audit_summary": {"type": "string"},
    },
    "required": ["claim_verdicts", "audit_summary"],
    "additionalProperties": False,
}


@observe(name="claim-audit")
async def audit_claims(
    openai_key: str,
    report: dict,
    pack,
    model: str = "gpt-5-nano",
) -> dict:
    """Audit claims in the report against evidence.

    Returns:
        {
            "claim_verdicts": [{"claim_index": 0, "verdict": "SUPPORTED", "reason": "..."}],
            "any_unsupported_bluf": bool,
            "audit_summary": "7/8 supported",
        }
    """
    claims = _extract_claims(report)
    if not claims:
        return {
            "claim_verdicts": [],
            "any_unsupported_bluf": False,
            "audit_summary": "no claims extracted",
        }

    evidence = _build_audit_evidence(report, pack)
    if not evidence:
        return {
            "claim_verdicts": [{"claim_index": i, "verdict": "NOT_SUPPORTED", "reason": "No evidence available"} for i in range(len(claims))],
            "any_unsupported_bluf": True,
            "audit_summary": f"0/{len(claims)} supported (no evidence)",
        }

    # Build user message
    claims_text = "\n".join(f"[{i}] {c}" for i, c in enumerate(claims))
    evidence_text = "\n\n".join(
        f"[{e['source_id']}/{e['chunk_id']}] {e['text']}" for e in evidence
    )
    user_text = f"CLAIMS TO VERIFY:\n{claims_text}\n\nEVIDENCE EXCERPTS:\n{evidence_text}"

    client = get_openai_client(openai_key)

    resp = await llm_call_with_retry(lambda: client.responses.create(
        model=model,
        input=[
            {"role": "system", "content": AUDIT_PROMPT},
            {"role": "user", "content": user_text},
        ],
        reasoning={"effort": "minimal"},
        max_output_tokens=1500,
        text={
            "format": {
                "type": "json_schema",
                "name": "claim_audit",
                "strict": True,
                "schema": AUDIT_SCHEMA,
            }
        },
    ))

    record_usage(resp, model)
    raw = extract_response_text(resp)
    parsed = json.loads(raw)

    verdicts = parsed.get("claim_verdicts", [])
    audit_summary = parsed.get("audit_summary", "")

    # Check if any BLUF claim is NOT_SUPPORTED
    bluf = report.get("bluf", "") or ""
    bluf_sentence_count = len(_SENTENCE_SPLIT.split(bluf.strip())) if bluf.strip() else 0
    any_unsupported_bluf = any(
        v["verdict"] == "NOT_SUPPORTED"
        for v in verdicts
        if v.get("claim_index", 999) < bluf_sentence_count
    )

    return {
        "claim_verdicts": verdicts,
        "any_unsupported_bluf": any_unsupported_bluf,
        "audit_summary": audit_summary,
    }


# ── Corrective BLUF rewrite ──
# Instead of just prepending [CAUTION], rewrite the BLUF to include only
# supported claims and move unsupported claims to evidence gaps.

REWRITE_PROMPT = """You are a legal brief editor performing a corrective rewrite.

The original BLUF (Bottom Line Up Front) contains claims that failed evidence verification.
Your task: rewrite the BLUF using ONLY claims with verdict SUPPORTED or PARTIAL.

RULES:
- Do NOT add any new claims or citations that were not in the original BLUF.
- Do NOT invent source IDs.
- Keep the same tone, structure, and legal precision as the original.
- If a PARTIAL claim is included, add a qualifier (e.g., "evidence suggests" or "partially supported by").
- For each NOT_SUPPORTED claim, rephrase it as an evidence gap statement.
- If ALL claims are NOT_SUPPORTED, return: "Insufficient evidence to draw legal conclusions. See evidence gaps below."

Return a JSON object with "bluf_rewritten" (string) and "evidence_gaps" (array of strings).""".strip()

REWRITE_SCHEMA = {
    "type": "object",
    "properties": {
        "bluf_rewritten": {
            "type": "string",
            "description": "Corrected BLUF containing only SUPPORTED and PARTIAL claims.",
        },
        "evidence_gaps": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Each NOT_SUPPORTED claim rephrased as an evidence gap statement.",
        },
    },
    "required": ["bluf_rewritten", "evidence_gaps"],
    "additionalProperties": False,
}


@observe(name="bluf-rewrite")
async def rewrite_bluf_supported_only(
    openai_key: str,
    report: dict,
    audit_result: dict,
    model: str = "gpt-5-nano",
) -> dict:
    """Rewrite the BLUF to contain only supported/partial claims.

    Unsupported claims are converted to evidence gap statements.

    Returns:
        {
            "bluf_rewritten": "...",
            "evidence_gaps": ["Evidence gap: ..."],
        }
    """
    bluf = report.get("bluf", "") or ""
    verdicts = audit_result.get("claim_verdicts", [])

    if not bluf or not verdicts:
        return {"bluf_rewritten": bluf, "evidence_gaps": []}

    # Build verdict summary for the LLM
    verdict_lines = []
    for v in verdicts:
        idx = v.get("claim_index", -1)
        verdict = v.get("verdict", "SUPPORTED")
        reason = v.get("reason", "")
        verdict_lines.append(f"[{idx}] {verdict}: {reason}")
    verdict_text = "\n".join(verdict_lines)

    user_text = f"ORIGINAL BLUF:\n{bluf}\n\nCLAIM VERDICTS:\n{verdict_text}"

    client = get_openai_client(openai_key)

    resp = await llm_call_with_retry(lambda: client.responses.create(
        model=model,
        input=[
            {"role": "system", "content": REWRITE_PROMPT},
            {"role": "user", "content": user_text},
        ],
        reasoning={"effort": "minimal"},
        max_output_tokens=800,
        text={
            "format": {
                "type": "json_schema",
                "name": "bluf_rewrite",
                "strict": True,
                "schema": REWRITE_SCHEMA,
            }
        },
    ))

    record_usage(resp, model)
    raw = extract_response_text(resp)
    parsed = json.loads(raw)

    return {
        "bluf_rewritten": parsed.get("bluf_rewritten", bluf),
        "evidence_gaps": parsed.get("evidence_gaps", []),
    }


# ── Corrective key_findings re-tagging ──
# Deterministic: no LLM. Uses audit verdicts to re-tag unsupported key_findings
# from their current tag to [GAP] and move them to legal_caveats.

_FINDING_TAG_RE = re.compile(r'^\[(LAW|POLICY|FACT|INFERENCE|GAP)\]\s*', re.IGNORECASE)


def correct_unsupported_findings(report: dict, audit_result: dict) -> dict:
    """Re-tag NOT_SUPPORTED key_findings to [GAP] and move to legal_caveats.

    Uses the claim index mapping from _extract_claims():
    - Indices 0..N-1 = BLUF sentences (handled by rewrite_bluf_supported_only)
    - Indices N..N+5 = key_findings[0..5]

    Deterministic — no LLM call.

    Returns:
        {
            "findings_corrected": int,
            "findings_moved_to_gaps": [str],
        }
    """
    verdicts = audit_result.get("claim_verdicts", [])
    findings = report.get("key_findings", []) or []

    if not verdicts or not findings:
        return {"findings_corrected": 0, "findings_moved_to_gaps": []}

    # Compute BLUF sentence count to map claim indices to key_findings
    bluf = report.get("bluf", "") or ""
    bluf_sentence_count = len(_SENTENCE_SPLIT.split(bluf.strip())) if bluf.strip() else 0

    # Find NOT_SUPPORTED verdicts that map to key_findings (not BLUF)
    unsupported_finding_indices = set()
    for v in verdicts:
        claim_idx = v.get("claim_index", -1)
        verdict = v.get("verdict", "")
        if verdict == "NOT_SUPPORTED" and claim_idx >= bluf_sentence_count:
            # Map claim_index to finding index
            finding_idx = claim_idx - bluf_sentence_count
            if 0 <= finding_idx < len(findings):
                unsupported_finding_indices.add(finding_idx)

    if not unsupported_finding_indices:
        return {"findings_corrected": 0, "findings_moved_to_gaps": []}

    corrected = 0
    moved_gaps = []
    structured_gaps: list[EvidenceGap] = []
    existing_caveats = report.get("legal_caveats", []) or []

    for fidx in sorted(unsupported_finding_indices, reverse=True):
        finding = findings[fidx]
        if not isinstance(finding, str):
            continue

        # Re-tag to [GAP]
        re_tagged = _FINDING_TAG_RE.sub("", finding).strip()
        gap_text = f"[GAP] {re_tagged}"
        findings[fidx] = gap_text
        corrected += 1

        # Also add to legal_caveats as evidence gap
        caveat = f"[EVIDENCE GAP] {re_tagged}"
        moved_gaps.append(caveat)

        # Structured gap per corrected finding
        structured_gaps.append(EvidenceGap(
            gap_statement=f"Key finding re-tagged to [GAP]: {re_tagged[:120]}",
            significance="This claim was not supported by any cited evidence and has been downgraded. Decision-makers should not rely on it without additional verification.",
            resolution_hint=f"Retrieve authoritative sources that directly support this specific claim. Search for primary documents addressing: {re_tagged[:80]}",
            source=GAP_SOURCE_FINDINGS_CORRECTION,
            gap_type=GAP_TYPE_UNSUPPORTED_CLAIM,
            related_finding_index=fidx,
        ))

    if moved_gaps:
        report["legal_caveats"] = existing_caveats + moved_gaps
        report["key_findings"] = findings

    log.info("Corrected %d unsupported key_findings to [GAP]", corrected)

    return {
        "findings_corrected": corrected,
        "findings_moved_to_gaps": moved_gaps,
        "structured_gaps": structured_gaps,
    }
