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
    # ── Phase 1.1: Source authorship vs subject disambiguation ──
    publisher_country: str | None = None        # country that authored/published (e.g. "Russia" for kremlin.ru)
    publisher_entity: str | None = None         # e.g. "Ministry of Foreign Affairs", "CSIS", "Reuters"
    publisher_type: str | None = None           # government_ministry | military | parliament | io | think_tank | academic | media | opinion | ngo | unknown
    subject_countries: str | None = None        # comma-separated countries the source is ABOUT (e.g. "Russia,US")
    authorship_role: str | None = None          # primary_policy_issuer | official_spokesperson | external_analyst | journalist | commentator | unknown
    policy_expression_type: str | None = None   # official_policy_text | official_statement | legal_instrument | implementation_signal | analysis | opinion | unknown
    nation_position_strength: str | None = None # direct | strong_indirect | weak_indirect | interpretive | speculative | unknown
    nation_position_confidence: float | None = None  # 0.0–1.0 confidence in the policy attribution
    # ── Phase 1.2: Primary/secondary evidence class ──
    evidence_class: str | None = None           # primary | secondary
    is_policy_attributable: bool = False         # whether acceptable for attributing a nation's policy
    # ── Phase 1.6: Policy timeline tracking ──
    effective_date: str | None = None           # when this policy took effect
    supersedes_source_id: str | None = None     # source_id this replaces
    policy_state: str | None = None             # current | historical | transitional | unclear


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


# ── Phase 2.1: Country-authored vs country-mentioned classification ──

def classify_country_relevance(source: "Source", target_country: str) -> str:
    """Classify how a source relates to a target country.

    Returns:
      - "authored_by": The source was published BY this country's government/institutions
      - "subject_of": The source explicitly discusses this country (subject_countries field)
      - "mentions": The country appears in the source's text/title
      - "unrelated": No connection found

    This distinction matters for JAG defensibility:
      authored_by > subject_of > mentions > unrelated
    """
    target = target_country.strip().lower()

    # Check publisher_country
    pub_country = (source.publisher_country or source.source_country or "").strip().lower()
    if pub_country == target:
        return "authored_by"

    # Check subject_countries
    subjects = source.subject_countries or ""
    subject_set = {sc.strip().lower() for sc in subjects.split(",") if sc.strip()}
    if target in subject_set:
        return "subject_of"

    # Check title for country mention
    title = (source.title or "").lower()
    if target in title:
        return "mentions"

    return "unrelated"


# ── Phase 1.1: Enhanced policy attribution helpers ──

def compute_nation_position_strength(source: "Source", target_country: str) -> str:
    """Compute how strongly a source reflects a target nation's position.

    Returns: direct | strong_indirect | weak_indirect | interpretive | speculative | unknown
    """
    pub_country = (source.publisher_country or source.source_country or "").strip().lower()
    target = target_country.strip().lower()
    perspective = source.source_perspective or "unknown"
    pub_type = source.publisher_type or "unknown"
    authorship = source.authorship_role or "unknown"
    expression = source.policy_expression_type or "unknown"

    # Direct: nation-authored official policy
    if pub_country == target and perspective == "official_primary":
        if expression in ("official_policy_text", "legal_instrument", "official_statement"):
            return "direct"
        if authorship == "primary_policy_issuer":
            return "direct"
        return "strong_indirect"

    # Strong indirect: official adjacent or spokesperson from same country
    if pub_country == target and perspective == "official_adjacent":
        return "strong_indirect"
    if pub_country == target and authorship == "official_spokesperson":
        return "strong_indirect"

    # Weak indirect: analysis from same country (e.g. Russian think tank on Russia)
    if pub_country == target and perspective in ("analytical_secondary", "academic_research"):
        return "weak_indirect"

    # Interpretive: external analyst/academic writing about the country
    if perspective in ("analytical_secondary", "academic_research"):
        return "interpretive"

    # Speculative: news, opinion, commentary
    if perspective in ("news_reporting", "opinion"):
        return "speculative"

    return "unknown"


def compute_evidence_class(source: "Source") -> str:
    """Classify evidence as primary or secondary.

    Primary: government strategy docs, ministry statements, white papers,
             official filings, laws, treaties, decrees, defense/foreign ministry comms.
    Secondary: news, analysis, academic, opinion.
    """
    perspective = source.source_perspective or "unknown"
    expression = source.policy_expression_type or "unknown"
    pub_type = source.publisher_type or "unknown"

    # Primary policy evidence
    if perspective in ("official_primary", "official_adjacent"):
        return "primary"
    if expression in ("official_policy_text", "official_statement", "legal_instrument", "implementation_signal"):
        return "primary"
    if pub_type in ("government_ministry", "military", "parliament"):
        return "primary"

    # Everything else is secondary
    return "secondary"


def is_policy_attributable_check(source: "Source", target_country: str) -> bool:
    """Whether this source is acceptable for attributing a nation's policy.

    True when: nation-authored official material OR strong official adjacent,
    AND the publisher country matches the target.
    """
    strength = compute_nation_position_strength(source, target_country)
    return strength in ("direct", "strong_indirect")


@dataclass
class Chunk:
    source_id: str
    chunk_id: str
    text: str
    location: Dict[str, Any]  # {"type":"pdf","page":3} or {"type":"html"}
    section_path: str | None = None   # e.g. "US Arctic Strategy > Chapter II > Article 5"
    heading: str | None = None        # immediate section heading


# ── Phase 1.5: Claim-to-span grounding ──

@dataclass
class ClaimGrounding:
    """Maps a single report claim to its supporting evidence span.

    Every claim in the report (BLUF sentences, key findings, etc.) should
    have one or more ClaimGrounding objects linking it to the specific
    evidence chunk and character range that supports it.
    """
    claim_id: str                      # unique ID, e.g. "claim_0", "claim_1"
    claim_text: str                    # the claim sentence from the report
    source_id: str                     # evidence source supporting this claim
    chunk_id: str                      # specific chunk within the source
    span_text: str = ""                # the supporting text excerpt from the chunk
    start_char: int | None = None      # start offset within the chunk text
    end_char: int | None = None        # end offset within the chunk text
    support_type: str = "SUPPORTS"     # SUPPORTS | PARTIALLY_SUPPORTS | CONTRADICTS | UNRELATED
    confidence: float = 0.0            # 0.0–1.0 confidence in this grounding link
    report_section: str = ""           # "bluf" | "key_finding" | "authority" | "recommended_action"
    report_index: int = -1             # index within the section (e.g. finding #3)


def find_span_in_chunk(chunk_text: str, span_text: str) -> tuple[int | None, int | None]:
    """Find the start/end character offsets of span_text within chunk_text.

    Uses normalized matching (case-insensitive, whitespace-collapsed) to handle
    minor LLM paraphrasing in the span text.

    Returns (start_char, end_char) or (None, None) if not found.
    """
    import re
    if not span_text or not chunk_text:
        return None, None

    # Try exact match first
    idx = chunk_text.find(span_text)
    if idx >= 0:
        return idx, idx + len(span_text)

    # Try case-insensitive
    idx = chunk_text.lower().find(span_text.lower())
    if idx >= 0:
        return idx, idx + len(span_text)

    # Try normalized whitespace matching
    def _normalize(t: str) -> str:
        return re.sub(r'\s+', ' ', t.strip().lower())

    norm_chunk = _normalize(chunk_text)
    norm_span = _normalize(span_text)

    idx = norm_chunk.find(norm_span)
    if idx >= 0:
        # Map back to original offsets approximately
        # Walk through original text counting normalized chars
        orig_pos = 0
        norm_pos = 0
        start_orig = None
        chunk_len = len(chunk_text)

        while orig_pos < chunk_len and norm_pos < len(norm_chunk):
            if norm_pos == idx and start_orig is None:
                start_orig = orig_pos
            if norm_pos == idx + len(norm_span):
                return start_orig, orig_pos
            if chunk_text[orig_pos].isspace():
                # Skip extra whitespace in original
                while orig_pos < chunk_len and chunk_text[orig_pos].isspace():
                    orig_pos += 1
                norm_pos += 1  # normalized has single space
            else:
                orig_pos += 1
                norm_pos += 1

        if start_orig is not None:
            return start_orig, min(orig_pos, chunk_len)

    return None, None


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
