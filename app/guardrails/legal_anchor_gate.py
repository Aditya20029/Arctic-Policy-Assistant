"""
Legal anchor gate — ensures legal_provision queries include at least one
authoritative legal source chunk before answer generation proceeds.

When a legal_provision query lacks anchor-quality evidence (treaty text,
statute, or official policy containing legal modal language), the gate
triggers corrective retrieval focused on the specific instrument.

Gated behind LEGAL_ANCHOR_GATE_ENABLED feature flag.
"""

import logging
import re

from app.evidence import EvidencePack

log = logging.getLogger(__name__)

# Legal modal language patterns (treaty/statute indicators)
_LEGAL_MODAL_RE = re.compile(
    r"\b(shall|must|may|obligat|party|parties|contracting|ratif|"
    r"enter\s+into\s+force|article\s+\d|section\s+\d|chapter\s+\d|"
    r"pursuant\s+to|in\s+accordance\s+with|binding|enforceable|"
    r"herein|thereof|thereto|whereas|preamble)\b",
    re.IGNORECASE,
)

# Document types considered anchor-quality for legal queries
_ANCHOR_DOC_TYPES = frozenset(
    {
        "treaty_text",
        "statute_regulation",
        "official_policy_strategy",
    }
)
_ANCHOR_TITLE_RE = re.compile(
    r"\b(convention|treaty|charter|code|act|law|regulation|rules?)\b",
    re.IGNORECASE,
)


def check_legal_anchors(
    pack: EvidencePack,
    query_type: str | None = None,
    min_anchors: int = 1,
) -> dict:
    """Check if pack contains sufficient legal anchor chunks.

    Returns a dict with:
      - "sufficient": bool — whether enough anchors were found
      - "anchor_count": int — number of anchor chunks
      - "anchor_chunk_ids": list[str] — IDs of anchor chunks
      - "corrective_hint": str | None — suggested corrective query if insufficient
    """
    if query_type != "legal_provision":
        return {
            "sufficient": True,
            "anchor_count": 0,
            "anchor_chunk_ids": [],
            "corrective_hint": None,
        }

    source_by_id = {getattr(s, "source_id", None): s for s in pack.sources}
    anchor_ids: list[str] = []

    for c in pack.chunks:
        src = source_by_id.get(c.source_id)
        doc_type = (getattr(src, "doc_type", "") or "").strip().lower()
        authority_sub_tier = (getattr(src, "authority_sub_tier", "") or "").strip()
        authority_tier = getattr(src, "authority_tier", None)
        title = (getattr(src, "title", "") or "").strip()
        has_legal_text = _LEGAL_MODAL_RE.search(c.text or "") is not None
        has_anchor_source = (
            doc_type in _ANCHOR_DOC_TYPES
            or authority_sub_tier in ("1A", "1B")
            or (authority_tier is not None and authority_tier <= 1)
            or _ANCHOR_TITLE_RE.search(title or "") is not None
        )
        if has_legal_text and has_anchor_source:
            anchor_ids.append(c.chunk_id)
            if len(anchor_ids) >= min_anchors:
                break

    sufficient = len(anchor_ids) >= min_anchors

    corrective_hint = None
    if not sufficient:
        # Build a corrective query hint from diagnostics
        instrument = pack.diagnostics.get("instrument_detected", "")
        if instrument:
            corrective_hint = f"{instrument} full text article provisions"
        else:
            corrective_hint = "treaty article text legal provisions obligations"
        log.info(
            "legal_anchor_gate: INSUFFICIENT — %d anchors (need %d), hint=%s",
            len(anchor_ids),
            min_anchors,
            corrective_hint,
        )

    return {
        "sufficient": sufficient,
        "anchor_count": len(anchor_ids),
        "anchor_chunk_ids": anchor_ids,
        "corrective_hint": corrective_hint,
    }
