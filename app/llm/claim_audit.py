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

from app.llm.client import (
    get_openai_client,
    record_usage,
    extract_response_text,
    llm_call_with_retry,
)
from app.text_utils import sanitize_chunk, safe_truncate
from app.evidence import ClaimGrounding, find_span_in_chunk
from app.evidence_gap import (
    EvidenceGap,
    GAP_SOURCE_BLUF_REWRITE,
    GAP_SOURCE_FINDINGS_CORRECTION,
    GAP_TYPE_BLUF_UNSUPPORTED,
    GAP_TYPE_UNSUPPORTED_CLAIM,
)

log = logging.getLogger(__name__)

# ── Claim extraction ──

_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")

# Use the canonical abbreviation-aware splitter for accurate sentence counting
from app.llm.report_gates import split_bluf_sentences as _split_bluf
_SOURCE_ID_RE = re.compile(r"\b[CW][A-Za-z0-9_]+\b")


def _extract_claims(report: dict) -> list[str]:
    """Extract atomic claims from BLUF + key_findings for grounding audit.

    Only includes sections that make evidence-based assertions.
    Recommendations and authority descriptions are operational guidance,
    not evidence claims — grounding them produces false UNRELATED results.
    Caps at 10.
    """
    claims = []

    # BLUF sentences — but skip the last sentence if it's a recommendation
    # (typically starts with "Monitor", "Avoid", "Seek", "Notify", etc.)
    _RECOMMENDATION_VERBS = (
        "monitor",
        "avoid",
        "seek",
        "notify",
        "document",
        "coordinate",
        "consult",
        "engage",
        "prepare",
        "ensure",
        "consider",
        "refrain",
        "maintain",
        "establish",
        "request",
        "deploy",
        "withhold",
        "escalate",
        "suspend",
        "restrict",
        "initiate",
    )
    # Adverbs that commonly precede recommendation verbs
    _RECOMMENDATION_ADVERBS = (
        "immediately",
        "promptly",
        "urgently",
        "quickly",
        "first",
        "initially",
        "proactively",
        "carefully",
    )
    # Track BLUF sentence index → claim index mapping so the BLUF
    # detection and rewrite code can correctly identify which verdicts
    # correspond to which BLUF sentences.
    _bluf_claim_map: dict[int, int] = {}  # bluf_sentence_idx → claim_idx

    bluf = report.get("bluf", "") or ""
    if bluf:
        sentences = _split_bluf(bluf.strip())
        for sent_idx, s in enumerate(sentences):
            s = s.strip()
            if len(s) <= 20:
                continue
            # Skip recommendation sentences (including adverb-prefixed ones)
            s_lower = s.lower().lstrip()
            if any(s_lower.startswith(r) for r in _RECOMMENDATION_VERBS):
                continue
            # Handle "Immediately document...", "Promptly notify..." etc.
            first_words = s_lower.split(None, 2)
            if (
                len(first_words) >= 2
                and first_words[0].rstrip(",") in _RECOMMENDATION_ADVERBS
                and any(first_words[1].startswith(r) for r in _RECOMMENDATION_VERBS)
            ):
                continue
            _bluf_claim_map[sent_idx] = len(claims)
            claims.append(s)

    # Store mapping on report for use by BLUF detection/rewrite.
    # Inverse map: claim_index → bluf_sentence_index
    report["_bluf_claim_map"] = {v: k for k, v in _bluf_claim_map.items()}
    report["_bluf_claim_count"] = len(_bluf_claim_map)

    # Key findings — exclude [GAP] and [PREMISE] which assert absence/assumptions
    # and will always get NOT_SUPPORTED, inflating the unsupported count
    _SKIP_LABELS = ("[GAP]", "[PREMISE]")
    findings = report.get("key_findings", []) or []
    for f in findings:
        if isinstance(f, dict):
            text = f.get("finding", "") or f.get("description", "") or ""
        elif isinstance(f, str):
            text = f
        else:
            continue
        text = text.strip()
        if len(text) > 20 and not any(text.startswith(skip) for skip in _SKIP_LABELS):
            claims.append(text)

    # Recommended actions legal_basis — only include if it references a
    # specific legal instrument (short strings like "UNCLOS Art. 62" are
    # worth grounding; generic advice is not)
    actions = report.get("recommended_actions", []) or []
    for a in actions:
        if isinstance(a, dict):
            basis = (a.get("legal_basis", "") or "").strip()
            if len(basis) > 10 and len(basis) < 80:  # Short legal references only
                claims.append(basis)

    return claims[:10]


# ── Numerical claim validation (#12) ──

_NUMERICAL_CLAIM_RE = re.compile(
    # Negative lookbehind/lookahead: skip digits embedded in alphanumeric tokens
    # (hex IDs like W2405592c75, hash fragments, etc.)
    # Also skip numbers that are part of 4-digit years (lookahead for digit)
    r"(?<![a-zA-Z0-9])(\d{1,3}(?:,\d{3})*(?:\.\d+)?)(?!\d)(?![a-zA-Z0-9]{2,})\s*"
    r"(%|percent|increase|decrease|growth|decline|million|billion|thousand|"
    r"icebreakers?|vessels?|submarines?|km|miles|nautical miles)?",
    re.IGNORECASE,
)

# Year pattern — skip standalone 4-digit years (1900-2099) as they're dates not statistics
_YEAR_SKIP_RE = re.compile(r"\b(19|20)\d{2}\b")

# Numbers that are too generic to validate (article numbers, years, citations, etc.)
_SKIP_NUMERICAL_CONTEXTS = re.compile(
    r"(?:Articles?|Arts?\.?|Section|paragraph|Chapter|Resolution|UNCLOS)\s*\d",
    re.IGNORECASE,
)
# Citation reference patterns: [1], [src-001], [chk-002], W77ede94db0, etc.
_CITATION_ID_RE = re.compile(
    r"\[\d+\]|\[src-[^\]]+\]|\[chk-[^\]]+\]|\bsrc-\d+\b|\bchk-\d+\b|\bW[0-9a-f]{8,}\b",
    re.IGNORECASE,
)


def validate_numerical_claims(
    report_text: str, evidence_texts: list[str]
) -> list[dict]:
    """Find specific numerical claims in report and verify they appear in evidence.

    Returns list of unverified numerical claims for flagging.
    """
    evidence_concat = " ".join(evidence_texts).lower()
    unverified = []

    for match in _NUMERICAL_CLAIM_RE.finditer(report_text):
        number = match.group(1)
        context = match.group(0)

        # Skip article/section references
        start = max(0, match.start() - 30)
        preceding = report_text[start : match.start()]
        if _SKIP_NUMERICAL_CONTEXTS.search(preceding + context):
            continue
        # Skip citation IDs (e.g., [1], [src-001], chk-002)
        surround = report_text[max(0, match.start() - 5) : match.end() + 5]
        if _CITATION_ID_RE.search(surround):
            continue
        # Skip numbers that are part of a year (e.g., "192" from "1920")
        wider = report_text[max(0, match.start() - 1) : match.end() + 2]
        if _YEAR_SKIP_RE.search(wider):
            continue

        # Check if this number appears anywhere in evidence
        if number not in evidence_concat:
            surrounding = report_text[
                max(0, match.start() - 50) : match.end() + 50
            ].strip()
            unverified.append(
                {
                    "number": number,
                    "context": surrounding,
                    "type": "UNVERIFIED_STATISTIC",
                }
            )

    return unverified


# ── Temporal hallucination detection (#13) ──

_RECENCY_LANGUAGE = re.compile(
    r"\b(currently|current|recently|recent|as of now|at present|today|"
    r"now\b|ongoing|latest|newest|modern)",
    re.IGNORECASE,
)
_YEAR_RE = re.compile(r"\b(19|20)\d{2}\b")
# "in 2024", "during 2023", "since 2022" — specific year claims in report
_SPECIFIC_YEAR_CLAIM_RE = re.compile(
    r"\b(?:in|during|since|by|from|after)\s+((?:19|20)\d{2})\b",
    re.IGNORECASE,
)
# "as of 2025", "as of January 2024"
_AS_OF_YEAR_RE = re.compile(
    r"\bas\s+of\s+(?:\w+\s+)?((?:19|20)\d{2})\b",
    re.IGNORECASE,
)


def detect_temporal_hallucinations(
    report_text: str, evidence_texts: list[str]
) -> list[dict]:
    """Detect temporal mismatches between report claims and evidence.

    Three checks (all deterministic, no LLM cost):
    1. Recency language ("currently", "recent") + evidence >3yr old
    2. Specific year claim in report not found in any evidence
    3. "as of YYYY" where YYYY > max year in evidence (future-dating)

    Returns list of temporal mismatch dicts for flagging.
    """
    issues = []

    # Extract years from evidence
    evidence_years: set[int] = set()
    for text in evidence_texts:
        for m in _YEAR_RE.finditer(text):
            y = int(m.group(0))
            if 1950 <= y <= 2099:
                evidence_years.add(y)

    if not evidence_years:
        return issues

    max_evidence_year = max(evidence_years)

    from datetime import datetime

    current_year = datetime.now().year

    # ── Check 1: Recency language + outdated evidence ──
    for match in _RECENCY_LANGUAGE.finditer(report_text):
        term = match.group(0)
        if max_evidence_year < current_year - 2:
            surrounding = report_text[
                max(0, match.start() - 60) : match.end() + 60
            ].strip()
            issues.append(
                {
                    "type": "TEMPORAL_MISMATCH",
                    "term": term,
                    "max_evidence_year": max_evidence_year,
                    "current_year": current_year,
                    "context": surrounding,
                    "severity": "medium"
                    if max_evidence_year < current_year - 4
                    else "low",
                }
            )
            break  # One flag is enough per check type

    # ── Check 2: Specific year claim not in evidence ──
    report_claimed_years: set[int] = set()
    for match in _SPECIFIC_YEAR_CLAIM_RE.finditer(report_text):
        y = int(match.group(1))
        if 1950 <= y <= 2099:
            report_claimed_years.add(y)

    unsupported_years = report_claimed_years - evidence_years
    for y in sorted(unsupported_years):
        # Only flag if the year is specific enough to matter (not just context)
        # and not the current year (which is implicit general knowledge)
        if y != current_year:
            issues.append(
                {
                    "type": "UNSUPPORTED_YEAR_CLAIM",
                    "claimed_year": y,
                    "evidence_years": sorted(evidence_years),
                    "max_evidence_year": max_evidence_year,
                    "severity": "medium",
                }
            )

    # ── Check 3: "as of YYYY" beyond evidence range ──
    for match in _AS_OF_YEAR_RE.finditer(report_text):
        as_of_year = int(match.group(1))
        if 1950 <= as_of_year <= 2099 and as_of_year > max_evidence_year:
            surrounding = report_text[
                max(0, match.start() - 40) : match.end() + 40
            ].strip()
            issues.append(
                {
                    "type": "FUTURE_DATING_BEYOND_EVIDENCE",
                    "as_of_year": as_of_year,
                    "max_evidence_year": max_evidence_year,
                    "context": surrounding,
                    "severity": "high",
                }
            )

    return issues


def _extract_cited_source_ids(report: dict) -> set[str]:
    """Extract all source_ids referenced in the report.

    Prefers ``report["citation_map"]["all_cited_source_ids"]`` (derived
    deterministically from the plan's assertion→source mapping) when
    available. Falls back to regex scanning of report prose for the V1
    classic path and any report missing the structured map.
    """
    cmap = report.get("citation_map")
    if isinstance(cmap, dict):
        structured = cmap.get("all_cited_source_ids")
        if isinstance(structured, (list, tuple)) and structured:
            return {sid for sid in structured if isinstance(sid, str)}

    cited: set[str] = set()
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
    the generic top-N.  Dynamically sizes the evidence window:
    - Cited chunks (all from cited sources) get priority — no cap
    - Fill with top reranked chunks up to the budget
    - Budget scales: 25 for small packs, 35 for large (100+ chunk) packs
    """
    cited_source_ids = _extract_cited_source_ids(report)

    # Also extract citation IDs directly from key_findings text
    # so we capture chunks cited inline like [L5a7a5b78bd]
    _cite_re = re.compile(r"\[([A-Za-z][0-9a-f]{10,})\]")
    _inline_cited_ids: set[str] = set()
    for f in report.get("key_findings", []):
        if isinstance(f, str):
            _inline_cited_ids.update(_cite_re.findall(f))

    # Build perspective lookup from Sources
    _persp_map = {
        s.source_id: getattr(s, "source_perspective", "unknown") for s in pack.sources
    }

    # Dynamic budget: more evidence for larger packs
    total_chunks = len(pack.chunks)
    evidence_budget = 25 if total_chunks < 100 else 35

    evidence = []
    seen_chunk_ids = set()

    def _add_chunk(c):
        if c.chunk_id in seen_chunk_ids:
            return
        evidence.append(
            {
                "source_id": c.source_id,
                "chunk_id": c.chunk_id,
                "text": safe_truncate(sanitize_chunk(c.text), 700),
                "source_perspective": _persp_map.get(c.source_id, "unknown"),
            }
        )
        seen_chunk_ids.add(c.chunk_id)

    # Priority 1: chunks from cited sources (these back the report's claims)
    # Cap per source to ensure diverse representation across cited sources
    _MAX_PER_SOURCE_P1 = 4
    _source_counts: dict[str, int] = {}
    for c in pack.chunks:
        if c.source_id in cited_source_ids or c.source_id in _inline_cited_ids:
            _sc = _source_counts.get(c.source_id, 0)
            if _sc < _MAX_PER_SOURCE_P1:
                _add_chunk(c)
                _source_counts[c.source_id] = _sc + 1
        if len(evidence) >= evidence_budget:
            break

    # Priority 2: fill with top reranked chunks for broader context
    for c in pack.chunks[:evidence_budget]:
        _add_chunk(c)
        if len(evidence) >= evidence_budget:
            break

    return evidence


# ── Audit LLM call ──

AUDIT_PROMPT = """You are a legal claim verification auditor.

Given a list of claims from a legal analysis report and a set of evidence excerpts,
determine whether each claim is supported by the evidence.

REASONING PROCESS (for each claim):
1. IDENTIFY the specific factual or legal assertion being made.
2. SEARCH all evidence chunks for supporting text — check every chunk, not just the first few.
3. ASSESS match quality: does the evidence support the exact claim, just the topic, or neither?
4. CHECK source authority: is the supporting evidence from an official primary source, or only secondary/analytical?
5. DETERMINE verdict and explain your reasoning clearly — the user needs to understand WHY.

RULES:
- SUPPORTED: The evidence directly supports the specific claim (not just the topic).
- PARTIAL: The evidence supports the general topic but not the specific legal detail.
- NOT_SUPPORTED: No evidence supports this specific claim.

CRITICAL PRECISION RULE:
If the evidence mentions "UNCLOS" generally but the claim references "UNCLOS Art. 234"
specifically, that is PARTIAL at best, NOT SUPPORTED.
If the excerpt supports only the general topic but not the specific claim,
verdict MUST be PARTIAL or NOT_SUPPORTED.

- When a claim states what a nation's policy IS, it should ideally be supported by an OP (official_primary) source for that nation. If only AN (analytical_secondary) or NW (news_reporting) evidence supports a policy claim, verdict should be PARTIAL at best.

Return a JSON object with fields:
- "claim_verdicts": array of objects with "claim_index" (int), "verdict" (SUPPORTED|PARTIAL|NOT_SUPPORTED), "reason" (string, 2-3 sentences explaining: what evidence was found, which chunk/source supports it, and why the verdict was chosen)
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


# ── Phase 1.5: Claim-to-span grounding ──

GROUNDING_PROMPT = """You are a claim-to-evidence grounding engine for legal intelligence reports.

Given a list of claims from a legal analysis report and evidence excerpts, for EACH claim:
1. Identify the BEST supporting evidence chunk (source_id/chunk_id)
2. Extract the EXACT supporting text span from that chunk (verbatim, 10-80 words)
3. Classify the support type

SUPPORT TYPES:
- SUPPORTS: The evidence directly supports the claim (same fact, same conclusion)
- PARTIALLY_SUPPORTS: Evidence supports the general topic but not the specific detail
- CONTRADICTS: Evidence directly contradicts the claim
- UNRELATED: No relevant evidence found for this claim. Also use UNRELATED for operational recommendations/advice (e.g., "monitor and document", "notify legal counsel") — these are guidance, not evidence-backed assertions.

RULES:
- span_text MUST be a verbatim excerpt from the evidence chunk — do NOT paraphrase
- If no evidence supports the claim, use source_id="" and chunk_id="" with support_type="UNRELATED"
- Prefer primary/official sources over secondary when multiple chunks support a claim
- confidence should reflect how strongly the span supports the claim (0.0-1.0)

Return ONLY JSON matching the schema.""".strip()

GROUNDING_SCHEMA = {
    "type": "object",
    "properties": {
        "groundings": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "claim_index": {"type": "integer"},
                    "source_id": {
                        "type": "string",
                        "description": "Source ID of the best supporting chunk",
                    },
                    "chunk_id": {
                        "type": "string",
                        "description": "Chunk ID of the best supporting chunk",
                    },
                    "span_text": {
                        "type": "string",
                        "description": "Verbatim excerpt from the chunk supporting the claim (10-80 words)",
                    },
                    "support_type": {
                        "type": "string",
                        "enum": [
                            "SUPPORTS",
                            "PARTIALLY_SUPPORTS",
                            "CONTRADICTS",
                            "UNRELATED",
                        ],
                    },
                    "confidence": {
                        "type": "number",
                        "description": "0.0-1.0 confidence in this grounding",
                    },
                },
                "required": [
                    "claim_index",
                    "source_id",
                    "chunk_id",
                    "span_text",
                    "support_type",
                    "confidence",
                ],
                "additionalProperties": False,
            },
        },
    },
    "required": ["groundings"],
    "additionalProperties": False,
}


@observe(name="claim-grounding")
async def ground_claims(
    openai_key: str,
    report: dict,
    pack,
    model: str = "gpt-5-nano",
) -> list[ClaimGrounding]:
    """Ground each claim in the report to specific evidence spans.

    Extracts claims from BLUF + key_findings + authorities and maps each
    to the best-matching evidence chunk with character-level offsets.

    Returns list of ClaimGrounding objects for the pipeline output.
    """
    claims = _extract_claims(report)
    if not claims:
        return []

    evidence = _build_audit_evidence(report, pack)
    if not evidence:
        return [
            ClaimGrounding(
                claim_id=f"claim_{i}",
                claim_text=c,
                source_id="",
                chunk_id="",
                support_type="UNRELATED",
                confidence=0.0,
                report_section=_claim_section(i, report),
                report_index=_claim_section_index(i, report),
            )
            for i, c in enumerate(claims)
        ]

    # Build user message
    claims_text = "\n".join(f"[{i}] {c}" for i, c in enumerate(claims))
    evidence_text = "\n\n".join(
        f"[{e['source_id']}/{e['chunk_id']}] {e['text']}" for e in evidence
    )
    user_text = (
        f"CLAIMS TO GROUND:\n{claims_text}\n\nEVIDENCE EXCERPTS:\n{evidence_text}"
    )

    client = get_openai_client(openai_key)

    try:
        resp = await llm_call_with_retry(
            lambda: client.responses.create(
                model=model,
                input=[
                    {"role": "system", "content": GROUNDING_PROMPT},
                    {"role": "user", "content": user_text},
                ],
                reasoning={"effort": "medium"},
                max_output_tokens=6000,
                text={
                    "format": {
                        "type": "json_schema",
                        "name": "claim_grounding",
                        "strict": True,
                        "schema": GROUNDING_SCHEMA,
                    }
                },
            )
        )

        record_usage(resp, model, stage="claim_audit")
        raw = extract_response_text(resp)
        parsed = json.loads(raw)
    except Exception as e:
        log.warning(
            "claim grounding: LLM call failed (%s), returning SKIPPED for %d claims",
            e,
            len(claims),
        )
        return [
            ClaimGrounding(
                claim_id=f"claim_{i}",
                claim_text=c,
                source_id="",
                chunk_id="",
                support_type="SKIPPED",
                confidence=0.0,
                report_section=_claim_section(i, report),
                report_index=_claim_section_index(i, report),
            )
            for i, c in enumerate(claims)
        ]

    # Build chunk text lookup for span offset computation
    _chunk_texts: dict[str, str] = {}
    for c in pack.chunks:
        _chunk_texts[c.chunk_id] = c.text

    # Convert LLM groundings to ClaimGrounding objects
    grounded_indices: set[int] = set()
    groundings: list[ClaimGrounding] = []
    for g in parsed.get("groundings", []):
        idx = g.get("claim_index", -1)
        if idx < 0 or idx >= len(claims):
            continue

        source_id = g.get("source_id", "")
        chunk_id = g.get("chunk_id", "")
        span_text = g.get("span_text", "")
        support_type = g.get("support_type", "UNRELATED")
        confidence = g.get("confidence", 0.0)

        # Compute character offsets by finding span in chunk text
        start_char, end_char = None, None
        if chunk_id and span_text:
            chunk_text = _chunk_texts.get(chunk_id, "")
            if chunk_text:
                _start, _end = find_span_in_chunk(chunk_text, span_text)
                # Validate offsets — find_span_in_chunk can return (None, None)
                # or (-1, -1) on miss; downstream consumers slice report text
                # with these so reject anything not strictly well-formed.
                if (
                    isinstance(_start, int)
                    and isinstance(_end, int)
                    and 0 <= _start < _end <= len(chunk_text)
                ):
                    start_char, end_char = _start, _end

        grounded_indices.add(idx)
        groundings.append(
            ClaimGrounding(
                claim_id=f"claim_{idx}",
                claim_text=claims[idx],
                source_id=source_id,
                chunk_id=chunk_id,
                span_text=span_text,
                start_char=start_char,
                end_char=end_char,
                support_type=support_type,
                confidence=confidence,
                report_section=_claim_section(idx, report),
                report_index=_claim_section_index(idx, report),
            )
        )

    # Fill SKIPPED for any claims the LLM didn't cover (partial response)
    for i, c in enumerate(claims):
        if i not in grounded_indices:
            groundings.append(
                ClaimGrounding(
                    claim_id=f"claim_{i}",
                    claim_text=c,
                    source_id="",
                    chunk_id="",
                    support_type="SKIPPED",
                    confidence=0.0,
                    report_section=_claim_section(i, report),
                    report_index=_claim_section_index(i, report),
                )
            )

    _skipped = sum(1 for g in groundings if g.support_type == "SKIPPED")
    log.info(
        "claim_grounding: %d claims, %d SUPPORTS, %d PARTIAL, %d UNRELATED, %d SKIPPED",
        len(groundings),
        sum(1 for g in groundings if g.support_type == "SUPPORTS"),
        sum(1 for g in groundings if g.support_type == "PARTIALLY_SUPPORTS"),
        sum(1 for g in groundings if g.support_type == "UNRELATED"),
        _skipped,
    )

    return groundings


def _claim_section(claim_index: int, report: dict) -> str:
    """Determine which report section a claim belongs to based on its index."""
    bluf = report.get("bluf", "") or ""
    bluf_count = len(_split_bluf(bluf.strip())) if bluf.strip() else 0

    if claim_index < bluf_count:
        return "bluf"

    findings = report.get("key_findings", []) or []
    findings_start = bluf_count
    findings_end = findings_start + len(findings)

    if findings_start <= claim_index < findings_end:
        return "key_finding"

    actions = report.get("recommended_actions", []) or []
    actions_start = findings_end
    actions_end = actions_start + len(
        [
            a
            for a in actions
            if isinstance(a, dict)
            and len((a.get("legal_basis", "") or "").strip()) > 20
        ]
    )

    if actions_start <= claim_index < actions_end:
        return "recommended_action"

    return "authority"


def _claim_section_index(claim_index: int, report: dict) -> int:
    """Compute the index within the claim's report section."""
    bluf = report.get("bluf", "") or ""
    bluf_count = len(_split_bluf(bluf.strip())) if bluf.strip() else 0

    if claim_index < bluf_count:
        return claim_index

    findings = report.get("key_findings", []) or []
    findings_start = bluf_count

    if claim_index >= findings_start and claim_index < findings_start + len(findings):
        return claim_index - findings_start

    return max(0, claim_index - findings_start - len(findings))


def grounding_to_dict(g: ClaimGrounding) -> dict:
    """Serialize a ClaimGrounding to a JSON-safe dict for API output."""
    return {
        "claim_id": g.claim_id,
        "claim_text": g.claim_text,
        "source_id": g.source_id,
        "chunk_id": g.chunk_id,
        "span_text": g.span_text,
        "start_char": g.start_char,
        "end_char": g.end_char,
        "support_type": g.support_type,
        "confidence": g.confidence,
        "report_section": g.report_section,
        "report_index": g.report_index,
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
            "audit_reliable": bool,
        }
    """
    claims = _extract_claims(report)
    if not claims:
        return {
            "claim_verdicts": [],
            "any_unsupported_bluf": False,
            "audit_summary": "no claims extracted",
            "audit_reliable": True,
            "numerical_issues": [],
            "temporal_issues": [],
        }

    evidence = _build_audit_evidence(report, pack)
    if not evidence:
        return {
            "claim_verdicts": [
                {
                    "claim_index": i,
                    "verdict": "NOT_SUPPORTED",
                    "reason": "No evidence available",
                }
                for i in range(len(claims))
            ],
            "any_unsupported_bluf": True,
            "audit_summary": f"0/{len(claims)} supported (no evidence)",
            "audit_reliable": True,
            "numerical_issues": [],
            "temporal_issues": [],
        }

    # Build user message
    claims_text = "\n".join(f"[{i}] {c}" for i, c in enumerate(claims))
    evidence_text = "\n\n".join(
        f"[{e['source_id']}/{e['chunk_id']}] {e['text']}" for e in evidence
    )
    user_text = (
        f"CLAIMS TO VERIFY:\n{claims_text}\n\nEVIDENCE EXCERPTS:\n{evidence_text}"
    )

    client = get_openai_client(openai_key)

    try:
        resp = await llm_call_with_retry(
            lambda: client.responses.create(
                model=model,
                input=[
                    {"role": "system", "content": AUDIT_PROMPT},
                    {"role": "user", "content": user_text},
                ],
                reasoning={"effort": "medium"},
                max_output_tokens=10000,
                text={
                    "format": {
                        "type": "json_schema",
                        "name": "claim_audit",
                        "strict": True,
                        "schema": AUDIT_SCHEMA,
                    }
                },
            )
        )
    except Exception as e:
        log.warning("Claim audit LLM call failed: %s", e)
        return {
            "claim_verdicts": [],
            "any_unsupported_bluf": False,
            "audit_summary": f"audit unavailable ({type(e).__name__})",
            "audit_reliable": False,
            "audit_error": str(e),
            "numerical_issues": [],
            "temporal_issues": [],
            "_reasoning": [],
        }

    record_usage(resp, model, stage="claim_audit")

    # Extract reasoning chain-of-thought from audit model
    from app.llm.client import extract_reasoning as _extract_reasoning

    _audit_reasoning = _extract_reasoning(resp)

    # Truncation detection
    _stop_reason = (
        getattr(resp, "stop_reason", None) or getattr(resp, "finish_reason", None) or ""
    )
    if _stop_reason in ("length", "max_tokens"):
        log.warning("Claim audit response truncated at token limit")

    raw = extract_response_text(resp)
    report_text = (
        " ".join(str(report.get(f, "")) for f in ("bluf", "executive_summary"))
        + " "
        + " ".join(str(f) for f in (report.get("key_findings") or []))
    )
    evidence_texts = [e["text"] for e in evidence if e.get("text")]
    numerical_issues = validate_numerical_claims(report_text, evidence_texts)
    temporal_issues = detect_temporal_hallucinations(report_text, evidence_texts)
    def _valid_audit_shape(obj) -> bool:
        """Validate that a parsed audit response is usable.

        A repair that parses successfully but produces, e.g., a list or a
        dict missing claim_verdicts would silently pass through and cause
        KeyError / AttributeError downstream. This gate forces wrong-shape
        repairs to be rejected so we fall back to the "audit unavailable"
        branch instead of corrupting the audit_summary.
        """
        if not isinstance(obj, dict):
            return False
        verdicts = obj.get("claim_verdicts")
        if not isinstance(verdicts, list):
            return False
        # Each verdict must have at least verdict + claim_index, and verdict
        # must be one of the allowed values. Empty list is acceptable — it
        # means "nothing to audit", which the downstream handles.
        for v in verdicts:
            if not isinstance(v, dict):
                return False
            if v.get("verdict") not in ("SUPPORTED", "PARTIAL", "NOT_SUPPORTED"):
                return False
        return True

    try:
        parsed = json.loads(raw)
        if not _valid_audit_shape(parsed):
            raise json.JSONDecodeError("audit shape invalid", raw, 0)
    except json.JSONDecodeError:
        # Attempt repair: truncated JSON from token limit
        _repaired = False
        parsed = None
        # Strategy 1: Try closing bracket suffixes
        for _suffix in (
            "]}",
            '"]}',
            '"]}',
            "}]}",
            '"}]}',
            '"}],"any_unsupported_bluf":false,"audit_summary":"truncated"}',
        ):
            try:
                candidate = json.loads(raw + _suffix)
            except json.JSONDecodeError:
                continue
            if _valid_audit_shape(candidate):
                parsed = candidate
                _repaired = True
                log.info("claim audit: repaired truncated JSON with suffix")
                break
        # Strategy 2: Extract partial JSON up to last complete verdict
        if not _repaired:
            _last_brace = raw.rfind("}")
            if _last_brace > 0:
                for _end in range(_last_brace, max(0, _last_brace - 200), -1):
                    _candidate = raw[: _end + 1]
                    if not _candidate.endswith("}"):
                        continue
                    for _wrap in ("", "]}", '"]}'):
                        try:
                            candidate = json.loads(_candidate + _wrap)
                        except json.JSONDecodeError:
                            continue
                        if _valid_audit_shape(candidate):
                            parsed = candidate
                            _repaired = True
                            log.info(
                                "claim audit: repaired by truncating to last complete object"
                            )
                            break
                    if _repaired:
                        break
        if not _repaired:
            log.warning(
                "claim audit: LLM returned malformed JSON (%d chars), marking audit unavailable. First 200 chars: %s",
                len(raw) if raw else 0,
                (raw or "")[:200],
            )
            return {
                "claim_verdicts": [],
                "any_unsupported_bluf": False,
                "audit_summary": "audit unavailable (malformed audit response)",
                "audit_reliable": False,
                "audit_error": "malformed_json",
                "numerical_issues": numerical_issues,
                "temporal_issues": temporal_issues,
                "_reasoning": _audit_reasoning,
            }

    verdicts = parsed.get("claim_verdicts", [])
    audit_summary = parsed.get("audit_summary", "")

    # Check if any BLUF claim is NOT_SUPPORTED or overall audit support is weak.
    # Use the claim map stored by _extract_claims — it correctly maps claim indices
    # to BLUF sentence positions, accounting for skipped recommendation sentences.
    _bluf_claim_count = report.get("_bluf_claim_count", 0)
    bluf_verdicts = [
        v for v in verdicts if v.get("claim_index", 999) < _bluf_claim_count
    ]
    any_unsupported_bluf = any(v["verdict"] == "NOT_SUPPORTED" for v in bluf_verdicts)

    # Also trigger rewrite if overall support rate is below 50%
    # (prevents overconfident BLUF when most claims are only partially supported)
    total_audited = len(verdicts)
    supported_count = sum(1 for v in verdicts if v["verdict"] == "SUPPORTED")
    partial_count = sum(1 for v in verdicts if v["verdict"] == "PARTIAL")
    not_supported_count = sum(1 for v in verdicts if v["verdict"] == "NOT_SUPPORTED")
    support_rate = (supported_count + partial_count * 0.5) / max(1, total_audited)
    if not any_unsupported_bluf and support_rate < 0.50 and not_supported_count >= 3:
        any_unsupported_bluf = True
        log.info(
            "claim audit: triggering BLUF rewrite due to weak support rate %.2f (%d/%d supported, %d not_supported)",
            support_rate,
            supported_count,
            total_audited,
            not_supported_count,
        )

    return {
        "claim_verdicts": verdicts,
        "any_unsupported_bluf": any_unsupported_bluf,
        "audit_summary": audit_summary,
        "audit_reliable": True,
        "numerical_issues": numerical_issues,
        "temporal_issues": temporal_issues,
        "_reasoning": _audit_reasoning,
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
    model: str = "gpt-5-mini",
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

    resp = await llm_call_with_retry(
        lambda: client.responses.create(
            model=model,
            input=[
                {"role": "system", "content": REWRITE_PROMPT},
                {"role": "user", "content": user_text},
            ],
            reasoning={"effort": "medium"},
            text={
                "format": {
                    "type": "json_schema",
                    "name": "bluf_rewrite",
                    "strict": True,
                    "schema": REWRITE_SCHEMA,
                }
            },
        )
    )

    record_usage(resp, model, stage="bluf_rewrite")
    raw = extract_response_text(resp)
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        log.warning("BLUF rewrite: LLM returned malformed JSON, keeping original BLUF")
        return {"bluf_rewritten": bluf, "evidence_gaps": []}

    rewritten = parsed.get("bluf_rewritten", bluf)

    # Safety: if rewritten BLUF looks truncated (starts lowercase or mid-word),
    # keep the original instead of using a broken rewrite.
    if rewritten and rewritten[0].islower() and not rewritten.startswith("de "):
        log.warning(
            "BLUF rewrite: result appears truncated (starts '%s...'), keeping original BLUF",
            rewritten[:40],
        )
        rewritten = bluf

    return {
        "bluf_rewritten": rewritten,
        "evidence_gaps": parsed.get("evidence_gaps", []),
    }


def deterministic_bluf_rewrite(report: dict, audit_result: dict) -> dict:
    """Fallback BLUF repair that does not require another LLM call.

    Keeps only BLUF sentences whose audit verdict is SUPPORTED or PARTIAL.
    NOT_SUPPORTED BLUF sentences are converted into evidence-gap statements.
    """
    bluf = (report.get("bluf", "") or "").strip()
    verdicts = audit_result.get("claim_verdicts", []) or []
    if not bluf:
        return {"bluf_rewritten": "", "evidence_gaps": []}

    sentences = [s.strip() for s in _split_bluf(bluf) if s.strip()]
    if not sentences:
        return {"bluf_rewritten": bluf, "evidence_gaps": []}

    # Build claim_index → verdict/reason lookup
    verdict_by_claim = {
        int(v.get("claim_index")): (v.get("verdict") or "").upper()
        for v in verdicts
        if isinstance(v, dict) and isinstance(v.get("claim_index"), int)
    }
    reason_by_claim = {
        int(v.get("claim_index")): safe_truncate((v.get("reason") or "").strip(), 140)
        for v in verdicts
        if isinstance(v, dict) and isinstance(v.get("claim_index"), int)
    }

    # Use the claim map to correctly align verdict indices with BLUF sentence positions.
    # _bluf_claim_map: claim_index → bluf_sentence_index (set by _extract_claims)
    _claim_to_sent = report.get("_bluf_claim_map", {})
    # Invert: bluf_sentence_index → claim_index
    _sent_to_claim = {v: k for k, v in _claim_to_sent.items()} if _claim_to_sent else {}

    kept_sentences: list[str] = []
    evidence_gaps: list[str] = []

    for idx, sentence in enumerate(sentences):
        if _sent_to_claim:
            # Proper mapping available — use it
            claim_idx = _sent_to_claim.get(idx)
            if claim_idx is not None:
                verdict = verdict_by_claim.get(claim_idx, "SUPPORTED")
                reason = reason_by_claim.get(claim_idx)
            else:
                # Sentence was skipped in claim extraction (recommendation, too short)
                # Keep it — we can't judge it without a verdict
                verdict = "SUPPORTED"
                reason = None
        else:
            # No mapping available (direct call without _extract_claims) —
            # fall back to direct index matching (correct when no sentences skipped)
            verdict = verdict_by_claim.get(idx, "SUPPORTED")
            reason = reason_by_claim.get(idx)

        if verdict == "NOT_SUPPORTED":
            if reason:
                evidence_gaps.append(f"{sentence} ({reason})")
            else:
                evidence_gaps.append(sentence)
            continue
        kept_sentences.append(sentence)

    if kept_sentences:
        bluf_rewritten = " ".join(kept_sentences)
    else:
        bluf_rewritten = (
            "Insufficient evidence to draw legal conclusions. See evidence gaps below."
        )

    return {
        "bluf_rewritten": bluf_rewritten,
        "evidence_gaps": evidence_gaps,
    }


def apply_bluf_rewrite(
    report: dict,
    audit_result: dict | None,
    rewrite: dict,
    structured_gaps: list[EvidenceGap] | None = None,
) -> int:
    """Apply a BLUF rewrite result and synchronize downstream diagnostics."""
    report["bluf_original"] = report.get("bluf", "")
    report["bluf"] = rewrite.get("bluf_rewritten", report["bluf_original"])

    gaps = [
        g.strip()
        for g in (rewrite.get("evidence_gaps") or [])
        if isinstance(g, str) and g.strip()
    ]
    # Route gap info to structured_gaps only — do not inject into user-facing legal_caveats.
    if structured_gaps is not None:
        for g in gaps:
            structured_gaps.append(
                EvidenceGap(
                    gap_statement=f"BLUF claim unsupported: {g[:120]}",
                    significance="A claim in the executive summary (BLUF) could not be verified against cited evidence and was removed during corrective rewrite.",
                    resolution_hint=f"Retrieve authoritative sources that directly support this BLUF claim: {g[:80]}",
                    source=GAP_SOURCE_BLUF_REWRITE,
                    gap_type=GAP_TYPE_BLUF_UNSUPPORTED,
                )
            )

    if isinstance(audit_result, dict):
        audit_result["any_unsupported_bluf"] = False

    return len(gaps)


# ── Corrective key_findings re-tagging ──
# Deterministic: no LLM. Uses audit verdicts to re-tag unsupported key_findings
# from their current tag to [GAP] and move them to legal_caveats.

_FINDING_TAG_RE = re.compile(r"^\[(LAW|POLICY|FACT|INFERENCE|GAP)\]\s*", re.IGNORECASE)


def correct_unsupported_findings(
    report: dict,
    audit_result: dict,
    original_bluf_sentence_count: int | None = None,
) -> dict:
    """Re-tag NOT_SUPPORTED key_findings to [GAP] and move to legal_caveats.

    Uses the claim index mapping from _extract_claims():
    - Indices 0..N-1 = BLUF sentences (handled by rewrite_bluf_supported_only)
    - Indices N..N+5 = key_findings[0..5]

    IMPORTANT: ``original_bluf_sentence_count`` must reflect the BLUF that was
    audited (before any corrective rewrite), otherwise finding indices shift.

    Deterministic — no LLM call.

    Returns:
        {
            "findings_corrected": int,
            "findings_moved_to_gaps": [str],
        }
    """
    if audit_result.get("audit_reliable") is False:
        log.info(
            "Skipping unsupported key_findings correction because claim audit is unavailable"
        )
        return {"findings_corrected": 0, "findings_moved_to_gaps": []}

    verdicts = audit_result.get("claim_verdicts", [])
    findings = report.get("key_findings", []) or []

    if not verdicts or not findings:
        return {"findings_corrected": 0, "findings_moved_to_gaps": []}

    # Use the caller-supplied count (from the *original* BLUF that was audited)
    # to correctly map claim indices → key_findings indices.
    if original_bluf_sentence_count is not None:
        bluf_sentence_count = original_bluf_sentence_count
    else:
        bluf = report.get("bluf", "") or ""
        bluf_sentence_count = (
            len(_split_bluf(bluf.strip())) if bluf.strip() else 0
        )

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

        # Route to structured_gaps only — do not inject into user-facing legal_caveats.
        moved_gaps.append(re_tagged)  # Track for logging

        # Structured gap per corrected finding
        structured_gaps.append(
            EvidenceGap(
                gap_statement=f"Key finding re-tagged to [GAP]: {re_tagged[:120]}",
                significance="This claim was not supported by any cited evidence and has been downgraded. Decision-makers should not rely on it without additional verification.",
                resolution_hint=f"Retrieve authoritative sources that directly support this specific claim. Search for primary documents addressing: {re_tagged[:80]}",
                source=GAP_SOURCE_FINDINGS_CORRECTION,
                gap_type=GAP_TYPE_UNSUPPORTED_CLAIM,
                related_finding_index=fidx,
            )
        )

    if moved_gaps:
        # Update findings with re-tagged [GAP] labels, but do NOT inject into legal_caveats.
        report["key_findings"] = findings

    log.info("Corrected %d unsupported key_findings to [GAP]", corrected)

    return {
        "findings_corrected": corrected,
        "findings_moved_to_gaps": moved_gaps,
        "structured_gaps": structured_gaps,
    }


# ── Evidence-first deterministic validation ──
# These functions operate on structured_findings produced by REPORT_SCHEMA_V2
# and the EvidenceBundle from evidence_synthesis.  No LLM calls.

# Label strength order — higher index = stronger
_LABEL_RANK = {"GAP": 0, "INFERENCE": 1, "FACT": 2, "POLICY": 3, "LAW": 4}


def validate_assertion_references(
    report: dict,
    evidence_bundle,  # EvidenceBundle
) -> dict:
    """Check structured_findings reference valid ea_* IDs and enforce label constraints.

    Deterministic — no LLM call.

    Rule-based downgrade logic:
    - No referenced assertion exists or all IDs invalid → GAP
    - Assertions exist but label too strong → downgrade to strongest eligible
      shared label (intersection of eligible_labels across referenced assertions;
      if intersection empty, use INFERENCE when some support exists, else GAP)
    - Legal label without LAW-eligible support → best fallback

    Returns:
        {"corrections": [str], "invalid_refs": [str], "label_downgrades": int}
    """
    corrections: list[str] = []
    invalid_refs: list[str] = []
    label_downgrades = 0
    law_downgrades = 0

    findings = report.get("structured_findings", [])
    if not findings or evidence_bundle is None:
        return {
            "corrections": corrections,
            "invalid_refs": invalid_refs,
            "label_downgrades": 0,
            "law_downgrades": 0,
        }

    assertion_map = {a.assertion_id: a for a in evidence_bundle.assertions}

    for sf in findings:
        claim_id = sf.get("claim_id", "?")
        evidence_ids = sf.get("evidence_ids", [])
        draft_label = sf.get("draft_label", "INFERENCE")

        # 1. Validate ea_* references exist
        valid_ids: list[str] = []
        for eid in evidence_ids:
            if eid in assertion_map:
                valid_ids.append(eid)
            else:
                invalid_refs.append(eid)
                corrections.append(f"{claim_id}: invalid reference {eid}")
        sf["evidence_ids"] = valid_ids

        # 2. Rule-based label enforcement
        if draft_label == "GAP":
            continue  # GAP findings need no assertion backing

        if not valid_ids:
            # No valid support at all → GAP
            if draft_label != "GAP":
                corrections.append(
                    f"{claim_id}: {draft_label}→GAP (no valid evidence_ids)"
                )
                sf["draft_label"] = "GAP"
                label_downgrades += 1
            continue

        # Collect eligible_labels per referenced assertion
        per_assertion_labels: list[set[str]] = []
        all_eligible: set[str] = set()
        for eid in valid_ids:
            ea = assertion_map[eid]
            ea_labels = set(ea.eligible_labels)
            per_assertion_labels.append(ea_labels)
            all_eligible.update(ea_labels)

        # Check if current draft_label is supported by at least one assertion
        label_supported = draft_label in all_eligible
        if label_supported:
            continue  # Label is fine

        # Need to downgrade — find strongest eligible shared label
        # Compute intersection of all referenced assertion label sets
        if not per_assertion_labels:
            best = "GAP"
            if best != draft_label:
                corrections.append(
                    f"{claim_id}: {draft_label}→{best} (no {draft_label}-eligible assertion)"
                )
                if draft_label == "LAW":
                    law_downgrades += 1
                sf["draft_label"] = best
                label_downgrades += 1
            continue
        shared = per_assertion_labels[0].copy()
        for labels in per_assertion_labels[1:]:
            shared &= labels

        if shared:
            # Pick strongest from shared set
            best = max(shared, key=lambda lbl: _LABEL_RANK.get(lbl, 0))
        elif all_eligible - {"INFERENCE", "GAP"}:
            # No shared labels but some non-trivial support exists → INFERENCE
            best = "INFERENCE"
        elif "INFERENCE" in all_eligible:
            best = "INFERENCE"
        else:
            best = "GAP"

        if best != draft_label:
            corrections.append(
                f"{claim_id}: {draft_label}→{best} (no {draft_label}-eligible assertion)"
            )
            if draft_label == "LAW":
                law_downgrades += 1
            sf["draft_label"] = best
            label_downgrades += 1

    return {
        "corrections": corrections,
        "invalid_refs": invalid_refs,
        "label_downgrades": label_downgrades,
        "law_downgrades": law_downgrades,
    }


def build_groundings_from_structured_findings(
    report: dict,
    evidence_bundle,  # EvidenceBundle
) -> list[ClaimGrounding]:
    """Build deterministic ClaimGrounding objects from structured_findings.

    Maps each structured finding to its best supporting assertion's evidence
    span.  Produces NO_EVIDENCE grounding for GAP findings or missing refs.

    Deterministic — no LLM call.
    """
    findings = report.get("structured_findings", [])
    if not findings or evidence_bundle is None:
        return []

    assertion_map = {a.assertion_id: a for a in evidence_bundle.assertions}
    groundings: list[ClaimGrounding] = []

    for i, sf in enumerate(findings):
        claim_id = sf.get("claim_id", f"sf_{i}")
        claim_text = sf.get("claim_text", "")
        evidence_ids = sf.get("evidence_ids", [])
        draft_label = sf.get("draft_label", "INFERENCE")

        if not evidence_ids or draft_label == "GAP":
            groundings.append(
                ClaimGrounding(
                    claim_id=claim_id,
                    claim_text=claim_text,
                    source_id="",
                    chunk_id="",
                    support_type="NO_EVIDENCE",
                    confidence=0.0,
                    report_section="structured_finding",
                    report_index=i,
                )
            )
            continue

        # Find best assertion (highest confidence with a span)
        best_ea = None
        best_span = None
        best_confidence = -1.0

        for eid in evidence_ids:
            ea = assertion_map.get(eid)
            if not ea:
                continue
            if ea.confidence > best_confidence and ea.evidence_spans:
                best_ea = ea
                best_span = ea.evidence_spans[0]
                best_confidence = ea.confidence

        if best_ea and best_span:
            support = (
                "SUPPORTS" if best_ea.support_type == "direct" else "PARTIALLY_SUPPORTS"
            )
            groundings.append(
                ClaimGrounding(
                    claim_id=claim_id,
                    claim_text=claim_text,
                    source_id=best_span.get("source_id", ""),
                    chunk_id=best_span.get("chunk_id", ""),
                    span_text=best_span.get("text", ""),
                    support_type=support,
                    confidence=best_ea.confidence,
                    report_section="structured_finding",
                    report_index=i,
                )
            )
        else:
            groundings.append(
                ClaimGrounding(
                    claim_id=claim_id,
                    claim_text=claim_text,
                    source_id="",
                    chunk_id="",
                    support_type="NO_EVIDENCE",
                    confidence=0.0,
                    report_section="structured_finding",
                    report_index=i,
                )
            )

    return groundings


@observe(name="audit-and-ground-claims")
async def audit_and_ground_claims(
    openai_key: str,
    report: dict,
    pack,  # EvidencePack
    model: str = "gpt-5-nano",
) -> dict:
    """Combined audit + grounding for classic (non-evidence-first) path.

    Runs audit_claims and ground_claims concurrently.

    Returns dict with keys from audit_claims plus 'groundings' list.
    """
    import asyncio

    audit_task = audit_claims(openai_key, report, pack, model=model)
    ground_task = ground_claims(openai_key, report, pack, model=model)

    audit_result, grounding_list = await asyncio.gather(
        audit_task, ground_task, return_exceptions=True
    )

    # Handle exceptions gracefully
    if isinstance(audit_result, Exception):
        log.warning("audit_claims failed in combined call: %s", audit_result)
        audit_result = {
            "claim_verdicts": [],
            "error": str(audit_result),
            "any_unsupported_bluf": False,
            "audit_summary": "audit unavailable (exception)",
            "audit_reliable": False,
            "numerical_issues": [],
            "temporal_issues": [],
        }
    if isinstance(grounding_list, Exception):
        log.warning("ground_claims failed in combined call: %s", grounding_list)
        grounding_list = []

    result = (
        dict(audit_result) if isinstance(audit_result, dict) else {"claim_verdicts": []}
    )
    result["groundings"] = (
        list(grounding_list) if isinstance(grounding_list, list) else []
    )
    return result
