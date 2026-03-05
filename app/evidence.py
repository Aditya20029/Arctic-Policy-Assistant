from __future__ import annotations
from dataclasses import dataclass
from typing import Any, Dict, List


@dataclass
class Source:
    source_id: str       # C... curated, W... web
    title: str
    canonical_url: str
    tier: str            # curated | web
    publisher: str | None = None
    publish_date: str | None = None
    fetched_at: str | None = None
    hash: str | None = None
    source_perspective: str = "unknown"  # official_primary | official_adjacent | analytical_secondary | news_reporting | academic_research | opinion | unknown
    source_country: str | None = None     # country from sources table (e.g. "Norway", "US")
    published_year: int | None = None     # integer year from sources table


def is_nation_authored(source_perspective: str, source_country: str | None, target_country: str) -> bool:
    """True only if source is official_primary AND authored by the target nation.

    UN/NATO docs are official_primary (publisher authority) but NOT nation-authored
    for any specific country.  This distinction is critical for JAG defensibility:
    "what a nation says" vs "what an official body says about a topic."
    """
    if source_perspective != "official_primary":
        return False
    if not source_country:
        return False
    return source_country.strip().lower() == target_country.strip().lower()


@dataclass
class Chunk:
    source_id: str
    chunk_id: str
    text: str
    location: Dict[str, Any]  # {"type":"pdf","page":3} or {"type":"html"}
    section_path: str | None = None   # e.g. "US Arctic Strategy > Chapter II > Article 5"
    heading: str | None = None        # immediate section heading


@dataclass
class EvidencePack:
    sources: List[Source]
    chunks: List[Chunk]
    diagnostics: Dict[str, Any]


def merge_packs(a: EvidencePack, b: EvidencePack) -> EvidencePack:
    # Deduplicate sources by source_id only (URL dedup can silently drop
    # valid source_ids when curated and web sources share the same URL,
    # causing missing citations downstream)
    by_id: Dict[str, Source] = {}
    for s in (a.sources + b.sources):
        if s.source_id not in by_id:
            by_id[s.source_id] = s

    merged_diag: Dict[str, Any] = {}
    for k, v in (a.diagnostics or {}).items():
        merged_diag[k] = v
    for k, v in (b.diagnostics or {}).items():
        if k in merged_diag:
            merged_diag[f"{k}_web"] = v
        else:
            merged_diag[k] = v

    # Deduplicate chunks by chunk_id (multi-query can return same URL/chunks)
    seen_chunks: Dict[str, Chunk] = {}
    for c in (a.chunks + b.chunks):
        if c.chunk_id not in seen_chunks:
            seen_chunks[c.chunk_id] = c

    # ── Source tier breakdown ──
    curated_count = sum(1 for s in by_id.values() if s.tier == "curated")
    web_count = sum(1 for s in by_id.values() if s.tier == "web")
    merged_diag["source_tier_breakdown"] = {"curated": curated_count, "web": web_count}

    return EvidencePack(
        sources=list(by_id.values()),
        chunks=list(seen_chunks.values()),
        diagnostics=merged_diag,
    )


def detect_tier_overlap(pack: EvidencePack) -> Dict[str, Any]:
    """Lightweight check: do curated and web sources cover the same topics?

    When both tiers discuss the same entities/topics, there's potential for
    conflict. Returns overlap info for the answer prompt and diagnostics.
    """
    curated_chunks = [c for c in pack.chunks if c.source_id.startswith("C") or c.source_id.startswith("L")]
    web_chunks = [c for c in pack.chunks if c.source_id.startswith("W")]

    if not curated_chunks or not web_chunks:
        return {"has_overlap": False, "overlap_topics": []}

    # Extract key terms from each tier (simple keyword overlap)
    def _extract_key_terms(chunks: List[Chunk], max_chunks: int = 5) -> set:
        import re
        terms: set = set()
        # Look for capitalized multi-word phrases and known entities
        pattern = re.compile(r'\b[A-Z][a-z]+(?:\s+[A-Z][a-z]+)+\b')
        for c in chunks[:max_chunks]:
            matches = pattern.findall(c.text[:500])
            terms.update(m.lower() for m in matches if len(m) > 5)
        return terms

    curated_terms = _extract_key_terms(curated_chunks)
    web_terms = _extract_key_terms(web_chunks)
    overlap = curated_terms & web_terms

    return {
        "has_overlap": len(overlap) > 0,
        "overlap_topics": sorted(list(overlap))[:5],
        "curated_chunks": len(curated_chunks),
        "web_chunks": len(web_chunks),
    }


# ── LLM-based conflict sniffing schema (gpt-5-nano) ──
CONFLICT_SNIFF_SCHEMA = {
    "type": "object",
    "properties": {
        "conflict_detected": {"type": "boolean"},
        "conflicts": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "curated_claim": {"type": "string"},
                    "web_claim": {"type": "string"},
                    "topic": {"type": "string"},
                    "nature": {"type": "string", "description": "factual_contradiction, temporal_update, or policy_change"},
                },
                "required": ["curated_claim", "web_claim", "topic", "nature"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["conflict_detected", "conflicts"],
    "additionalProperties": False,
}

CONFLICT_SNIFF_PROMPT = """You are a factual conflict detector for Arctic policy evidence.

Given CURATED (authoritative baseline) and WEB (recent) text excerpts, identify specific factual contradictions.

ONLY flag genuine contradictions where both sides make incompatible claims about the same fact:
- Factual contradiction: "Russia has 40 icebreakers" vs "Russia operates 53 icebreakers"
- Temporal update: Curated says X was policy; web says X has changed to Y
- Policy change: A treaty obligation was modified or a new agreement superseded the old one

Do NOT flag:
- Different topics (curated discusses A, web discusses B)
- Complementary information (both true, just different details)
- Different levels of detail (one is more specific than the other)

Return conflict_detected=false if no genuine contradictions found.
Return ONLY JSON matching the schema.""".strip()


def prepare_conflict_sniff_input(pack: EvidencePack, max_per_tier: int = 3) -> Dict[str, str] | None:
    """Prepare curated vs web text excerpts for conflict sniffing.

    Returns None if either tier is empty (no conflict possible).
    Returns {"curated_text": ..., "web_text": ...} for the LLM.
    """
    curated_chunks = [c for c in pack.chunks if c.source_id.startswith("C") or c.source_id.startswith("L")]
    web_chunks = [c for c in pack.chunks if c.source_id.startswith("W")]

    if not curated_chunks or not web_chunks:
        return None

    def _excerpt(chunks: List[Chunk], n: int) -> str:
        parts = []
        for c in chunks[:n]:
            text = c.text[:400].strip()
            if text:
                parts.append(f"[{c.source_id}] {text}")
        return "\n\n".join(parts)

    return {
        "curated_text": _excerpt(curated_chunks, max_per_tier),
        "web_text": _excerpt(web_chunks, max_per_tier),
    }
