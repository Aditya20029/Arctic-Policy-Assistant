"""Shared citation utility functions."""

import re

from app.evidence import EvidencePack

# ── Deterministic citation linter ──
_CITATION_PATTERN = re.compile(r"[CW][a-f0-9]{8,}")  # Matches source_id patterns

# ── Paywall domain detection ──
# Known academic paywalls and subscription-only domains.
# Sources from these domains may not be accessible to all users.
_PAYWALL_DOMAINS = frozenset(
    {
        "jstor.org",
        "sciencedirect.com",
        "springer.com",
        "wiley.com",
        "tandfonline.com",
        "cambridge.org",
        "oxfordacademic.com",
        "nature.com",
        "science.org",
        "ieee.org",
        "sagepub.com",
        "elsevier.com",
        "heinonline.org",
        "westlaw.com",
        "lexisnexis.com",
    }
)


def _classify_binding(source) -> str | None:
    """Classify a source's binding status using its doc_type and instrument fields."""
    from app.config import classify_binding_status

    doc_type = getattr(source, "doc_type", None)
    instrument = getattr(source, "instrument", None)
    status = classify_binding_status(doc_type, instrument)
    return status if status != "unknown" else None


def _is_likely_paywalled(url: str | None) -> bool:
    """Check if a URL is from a known paywalled domain."""
    if not url:
        return False
    url_lower = url.lower()
    return any(domain in url_lower for domain in _PAYWALL_DOMAINS)


def render_citation_details(pack: EvidencePack, cited_ids: list[str]) -> list[dict]:
    by_id = {s.source_id: s for s in pack.sources}
    out = []
    for cid in cited_ids:
        s = by_id.get(cid)
        if s:
            authority_tier = None
            if getattr(s, "authority_sub_tier", None):
                first = str(s.authority_sub_tier)[0]
                if first.isdigit():
                    authority_tier = int(first)
            source_perspective = getattr(s, "source_perspective", None)
            detail = {
                "source_id": s.source_id,
                "title": s.title,
                "url": s.canonical_url,
                "tier": s.tier,
                "source_perspective": (
                    source_perspective
                    if source_perspective and source_perspective != "unknown"
                    else None
                ),
                "authority_tier": authority_tier,
                # ── Provenance fields ──
                "evidence_class": getattr(s, "evidence_class", None),
                "policy_expression_type": getattr(s, "policy_expression_type", None),
                "publisher_entity": getattr(s, "publisher_entity", None),
                "publisher_type": getattr(s, "publisher_type", None),
                "effective_date": getattr(s, "effective_date", None),
                "nation_position_strength": getattr(
                    s, "nation_position_strength", None
                ),
                "possibly_paywalled": _is_likely_paywalled(s.canonical_url) or None,
                "binding_status": _classify_binding(s) or None,
            }
            out.append({k: v for k, v in detail.items() if v is not None})
    return out


def _chunk_text_overlap(answer_text: str, chunk_text: str, min_ngram: int = 5) -> float:
    """Check if the answer contains phrases from a specific chunk (quotation match).

    Returns overlap ratio: fraction of chunk 5-grams found in answer.
    A ratio > 0.05 suggests the answer directly uses content from this chunk.
    """
    if not answer_text or not chunk_text:
        return 0.0
    # Normalize: lowercase, collapse whitespace
    a_norm = re.sub(r"\s+", " ", answer_text.lower().strip())
    c_norm = re.sub(r"\s+", " ", chunk_text.lower().strip())
    # Extract word n-grams from chunk
    c_words = c_norm.split()
    if len(c_words) < min_ngram:
        return 0.0
    chunk_ngrams = set()
    for i in range(len(c_words) - min_ngram + 1):
        chunk_ngrams.add(" ".join(c_words[i : i + min_ngram]))
    if not chunk_ngrams:
        return 0.0
    # Count how many chunk n-grams appear in answer
    found = sum(1 for ng in chunk_ngrams if ng in a_norm)
    return found / len(chunk_ngrams)


def lint_grounding(draft: dict, pack: EvidencePack) -> dict:
    """Deterministic pre-verify grounding check. Returns lint result with issues.

    Checks:
    1. must_cite_source_ids all cited
    2. must_cite_chunk_ids: answer actually references content from anchor chunks (quotation match)
    3. Legal provision queries have at least one quote
    4. Sentences without any citation pattern flagged (informational)

    Returns: {"passed": bool, "issues": [str], "must_cite_missing": [str], "chunk_overlap": {}}
    """
    issues: list[str] = []
    must_cite = pack.diagnostics.get("must_cite_source_ids", [])
    must_cite_chunks = pack.diagnostics.get("must_cite_chunk_ids", [])
    cited = set(draft.get("citations") or [])
    answer_text = draft.get("answer", "")
    query_type = pack.diagnostics.get("query_type")

    # Check 1: must_cite_source_ids coverage
    must_cite_missing = [sid for sid in must_cite if sid not in cited]
    if must_cite_missing:
        issues.append(
            f"MUST_CITE_MISSING: Required sources not cited: {', '.join(must_cite_missing)}"
        )

    # Check 2: must_cite_chunk_ids quotation match (internal — close presence-vs-quotation loophole)
    chunk_overlap: dict[str, float] = {}
    if must_cite_chunks and answer_text:
        chunk_map = {c.chunk_id: c for c in pack.chunks}
        for cid in must_cite_chunks:
            chunk = chunk_map.get(cid)
            if chunk:
                overlap = _chunk_text_overlap(answer_text, chunk.text)
                chunk_overlap[cid] = round(overlap, 3)
        # Flag if NO must_cite chunks have any overlap with the answer
        if chunk_overlap and all(v < 0.02 for v in chunk_overlap.values()):
            issues.append(
                f"ANCHOR_NOT_QUOTED: Answer cites the right sources but doesn't reference content "
                f"from anchor chunks {must_cite_chunks}. Overlap scores: {chunk_overlap}"
            )

    # Check 3: legal_provision needs a quote
    if query_type == "legal_provision" and answer_text:
        has_quote = (
            '"' in answer_text or "\u201c" in answer_text
        )  # straight or curly quotes
        if not has_quote:
            issues.append(
                "LEGAL_NO_QUOTE: Legal provision answer contains no direct quote from primary text"
            )

    # Check 4: Count sentences without any inline citation reference (informational only)
    uncited_info = None
    if answer_text and cited:
        sentences = re.split(r"(?<=[.!?])\s+", answer_text)
        uncited_count = 0
        for sent in sentences:
            if len(sent.strip()) < 20:
                continue
            if not _CITATION_PATTERN.search(sent) and not any(
                sid in sent for sid in cited
            ):
                uncited_count += 1
        total_meaningful = sum(1 for s in sentences if len(s.strip()) >= 20)
        if total_meaningful > 0 and uncited_count == total_meaningful:
            uncited_info = f"NO_INLINE_CITATIONS: {uncited_count}/{total_meaningful} sentences lack inline citation references"

    return {
        "passed": len(issues) == 0,
        "issues": issues,
        "must_cite_missing": must_cite_missing,
        "chunk_overlap": chunk_overlap,
        "info": uncited_info,
    }
