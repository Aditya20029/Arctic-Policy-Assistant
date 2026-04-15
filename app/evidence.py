from __future__ import annotations
from dataclasses import dataclass, field
from typing import Any, Dict, List


@dataclass
class Source:
    source_id: str  # C... curated, W... web
    title: str
    canonical_url: str
    tier: str  # curated | web
    publisher: str | None = None
    publish_date: str | None = None
    fetched_at: str | None = None
    hash: str | None = None
    source_perspective: str = "unknown"  # official_primary | official_adjacent | analytical_secondary | news_reporting | academic_research | opinion | unknown
    source_country: str | None = (
        None  # country from sources table (e.g. "Norway", "US")
    )
    published_year: int | None = None  # integer year from sources table
    # ── Phase 1.1: Source authorship vs subject disambiguation ──
    publisher_country: str | None = (
        None  # country that authored/published (e.g. "Russia" for kremlin.ru)
    )
    publisher_entity: str | None = (
        None  # e.g. "Ministry of Foreign Affairs", "CSIS", "Reuters"
    )
    publisher_type: str | None = (
        None  # government_ministry | military | parliament | io | think_tank | academic | media | opinion | ngo | unknown
    )
    subject_countries: str | None = (
        None  # comma-separated countries the source is ABOUT (e.g. "Russia,US")
    )
    authorship_role: str | None = (
        None  # primary_policy_issuer | official_spokesperson | external_analyst | journalist | commentator | unknown
    )
    policy_expression_type: str | None = (
        None  # official_policy_text | official_statement | legal_instrument | implementation_signal | analysis | opinion | unknown
    )
    nation_position_strength: str | None = (
        None  # direct | strong_indirect | weak_indirect | interpretive | speculative | unknown
    )
    nation_position_confidence: float | None = (
        None  # 0.0–1.0 confidence in the policy attribution
    )
    # ── Phase 1.2: Primary/secondary evidence class ──
    evidence_class: str | None = None  # primary | secondary
    is_policy_attributable: bool = (
        False  # whether acceptable for attributing a nation's policy
    )
    # ── Authority sub-tier (Phase 5: tier-aware retrieval) ──
    authority_sub_tier: str | None = (
        None  # "1A" (binding) | "1B" (official non-binding) | "2" | "3"
    )
    authority_eligible: bool = (
        True  # False for discovery-only sources (Pass C in legal queries)
    )
    # ── Phase 1.6: Policy timeline tracking ──
    effective_date: str | None = None  # when this policy took effect
    supersedes_source_id: str | None = None  # source_id this replaces
    policy_state: str | None = None  # current | historical | transitional | unclear


def derive_authority_sub_tier(
    authority_tier: str | int | None,
    policy_expression_type: str | None = None,
) -> str:
    """Derive authority sub-tier from database fields.

    Single source of truth for the 1A/1B/2/3 classification.
    Called once when constructing a Source — never duplicate this logic.

    Mapping:
        authority_tier=1 + legal_instrument → "1A" (binding)
        authority_tier=1 + otherwise        → "1B" (official non-binding)
        authority_tier=2                    → "2"
        authority_tier=3 / None / other     → "3"
    """
    tier_str = str(authority_tier).strip() if authority_tier is not None else "3"
    if tier_str == "1":
        if (policy_expression_type or "").strip().lower() == "legal_instrument":
            return "1A"
        return "1B"
    if tier_str == "2":
        return "2"
    return "3"


def is_nation_authored(
    source_perspective: str, source_country: str | None, target_country: str
) -> bool:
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
    pub_country = (
        (source.publisher_country or source.source_country or "").strip().lower()
    )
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
    pub_country = (
        (source.publisher_country or source.source_country or "").strip().lower()
    )
    target = target_country.strip().lower()
    perspective = source.source_perspective or "unknown"
    authorship = source.authorship_role or "unknown"
    expression = source.policy_expression_type or "unknown"

    # Direct: nation-authored official policy
    if pub_country == target and perspective == "official_primary":
        if expression in (
            "official_policy_text",
            "legal_instrument",
            "official_statement",
        ):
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
    if pub_country == target and perspective in (
        "analytical_secondary",
        "academic_research",
    ):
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
    if expression in (
        "official_policy_text",
        "official_statement",
        "legal_instrument",
        "implementation_signal",
    ):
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
    section_path: str | None = (
        None  # e.g. "US Arctic Strategy > Chapter II > Article 5"
    )
    heading: str | None = None  # immediate section heading


# ── Phase 1.5: Claim-to-span grounding ──


@dataclass
class ClaimGrounding:
    """Maps a single report claim to its supporting evidence span.

    Every claim in the report (BLUF sentences, key findings, etc.) should
    have one or more ClaimGrounding objects linking it to the specific
    evidence chunk and character range that supports it.
    """

    claim_id: str  # unique ID, e.g. "claim_0", "claim_1"
    claim_text: str  # the claim sentence from the report
    source_id: str  # evidence source supporting this claim
    chunk_id: str  # specific chunk within the source
    span_text: str = ""  # the supporting text excerpt from the chunk
    start_char: int | None = None  # start offset within the chunk text
    end_char: int | None = None  # end offset within the chunk text
    support_type: str = (
        "SUPPORTS"  # SUPPORTS | PARTIALLY_SUPPORTS | CONTRADICTS | UNRELATED
    )
    confidence: float = 0.0  # 0.0–1.0 confidence in this grounding link
    report_section: str = (
        ""  # "bluf" | "key_finding" | "authority" | "recommended_action"
    )
    report_index: int = -1  # index within the section (e.g. finding #3)


def find_span_in_chunk(
    chunk_text: str, span_text: str
) -> tuple[int | None, int | None]:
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
        return re.sub(r"\s+", " ", t.strip().lower())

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


# ── Evidence-First Claim Composition (Phase 1) ──

_SUB_TIER_RANK = {"1A": 0, "1B": 1, "2": 2, "3": 3}


def _best_sub_tier(tiers: list[str]) -> str:
    """Return the strongest authority sub-tier from a list."""
    best = "3"
    for t in tiers:
        if _SUB_TIER_RANK.get(t, 99) < _SUB_TIER_RANK.get(best, 99):
            best = t
    return best


def compute_eligible_labels(
    best_authority_sub_tier: str,
    support_type: str,
    assertion_mode: str,
) -> list[str]:
    """Deterministic label eligibility from assertion properties.

    Called at assertion creation, before composition, and before validation.
    Never trust a stored value — always recompute.
    """
    labels: list[str] = []
    # LAW: 1A + direct + non-inferential
    if (
        best_authority_sub_tier == "1A"
        and support_type == "direct"
        and assertion_mode in ("quoted_proposition", "near_paraphrase")
    ):
        labels.append("LAW")
    # POLICY: 1A/1B/2 + direct or partial
    # Also allow Tier 3 with direct support + quoted_proposition (think-tank
    # quoting government policy text is reliable for POLICY regardless of publisher)
    if best_authority_sub_tier in ("1A", "1B", "2") and support_type in (
        "direct",
        "partial",
    ):
        labels.append("POLICY")
    elif (
        best_authority_sub_tier == "3"
        and support_type == "direct"
        and assertion_mode == "quoted_proposition"
    ):
        labels.append("POLICY")
    # FACT: direct or partial (any tier)
    if support_type in ("direct", "partial"):
        labels.append("FACT")
    # INFERENCE: always eligible
    labels.append("INFERENCE")
    return labels


def normalize_assertion_confidence(raw: float, assertion: "EvidenceAssertion") -> float:
    """Deterministic confidence normalization from raw LLM confidence.

    Uses multiplicative scaling to preserve relative ordering and avoid
    ceiling/floor effects from additive stacking.
    """
    conf = raw
    # Authority tier multiplier
    if assertion.best_authority_sub_tier == "1A":
        conf *= 1.12
    elif assertion.best_authority_sub_tier == "1B":
        conf *= 1.06
    elif assertion.best_authority_sub_tier == "3":
        conf *= 0.88
    # Assertion mode multiplier
    if assertion.assertion_mode == "quoted_proposition":
        conf *= 1.08
    elif assertion.assertion_mode == "inference":
        conf *= 0.85
    # Corroboration: diminishing returns per additional span
    span_count = len(assertion.evidence_spans)
    if span_count >= 2:
        conf *= 1 + min(0.10, (span_count - 1) * 0.03)
    # Source diversity
    distinct_sources = len({s["source_id"] for s in assertion.evidence_spans})
    if distinct_sources >= 2:
        conf *= 1 + min(0.08, (distinct_sources - 1) * 0.03)
    # Tier 3 dominance penalty (only if tier adjustment wasn't already applied)
    tier3_count = sum(
        1 for s in assertion.evidence_spans if s.get("authority_sub_tier") == "3"
    )
    if span_count > 0 and tier3_count / span_count > 0.7:
        conf *= 0.92
    return max(0.05, min(0.95, conf))


def _token_overlap_ratio(text_a: str, text_b: str) -> float:
    """Token-level overlap ratio between two texts (case-insensitive)."""
    tokens_a = set(text_a.lower().split())
    tokens_b = set(text_b.lower().split())
    if not tokens_a or not tokens_b:
        return 0.0
    intersection = tokens_a & tokens_b
    return len(intersection) / min(len(tokens_a), len(tokens_b))


@dataclass
class EvidenceAssertion:
    """What a cluster of evidence chunks proves — the atomic unit of evidence."""

    assertion_id: str  # "ea_0", "ea_1"
    assertion_text: str  # Constrained: proposition / paraphrase / inference
    assertion_mode: str  # "quoted_proposition" | "near_paraphrase" | "inference"
    evidence_spans: list[dict] = field(default_factory=list)
    # Each span: {"chunk_id": str, "source_id": str, "text": str, "authority_sub_tier": str}
    best_authority_sub_tier: str = "3"  # best among backing sources
    authority_mix: dict = field(default_factory=dict)  # {"1A": 1, "2": 2}
    support_type: str = "inferred"  # "direct" | "partial" | "inferred"
    confidence: float = 0.5  # normalized confidence (0.0-1.0)
    raw_confidence: float = 0.5  # raw LLM confidence (for diagnostics)
    eligible_labels: list = field(
        default_factory=list
    )  # ["LAW", "POLICY", ...] — always recomputed
    topic_cluster: str = ""
    secondary_topic: str | None = None
    reasoning_note: str = ""

    def recompute_eligible_labels(self) -> list[str]:
        """Recompute and update eligible_labels from current properties."""
        self.eligible_labels = compute_eligible_labels(
            self.best_authority_sub_tier, self.support_type, self.assertion_mode
        )
        return self.eligible_labels

    def to_dict(self) -> dict:
        return {
            "assertion_id": self.assertion_id,
            "assertion_text": self.assertion_text,
            "assertion_mode": self.assertion_mode,
            "evidence_spans": self.evidence_spans,
            "best_authority_sub_tier": self.best_authority_sub_tier,
            "authority_mix": self.authority_mix,
            "support_type": self.support_type,
            "confidence": round(self.confidence, 4),
            "raw_confidence": round(self.raw_confidence, 4),
            "eligible_labels": self.eligible_labels,
            "topic_cluster": self.topic_cluster,
            "secondary_topic": self.secondary_topic,
            "reasoning_note": self.reasoning_note,
        }


def validate_assertion(assertion: EvidenceAssertion) -> list[str]:
    """Pre-composition assertion validator. Returns list of applied corrections.

    Enforces:
    - quoted_proposition: ≥1 span must closely match assertion_text (overlap ≥0.7)
    - near_paraphrase: strict demotion if overlap is weak
    - inference: cannot be LAW-eligible
    - best_authority_sub_tier consistent with authority_mix
    - support_type="direct" requires ≥1 span
    """
    corrections: list[str] = []
    spans = assertion.evidence_spans

    # Check best_authority_sub_tier consistency
    if spans:
        actual_best = _best_sub_tier([s.get("authority_sub_tier", "3") for s in spans])
        if actual_best != assertion.best_authority_sub_tier:
            corrections.append(
                f"best_authority_sub_tier corrected: {assertion.best_authority_sub_tier} → {actual_best}"
            )
            assertion.best_authority_sub_tier = actual_best

    # Check support_type="direct" requires spans
    if assertion.support_type == "direct" and not spans:
        corrections.append("support_type downgraded: direct → inferred (no spans)")
        assertion.support_type = "inferred"

    # Compute best overlap between assertion_text and any span
    best_overlap = 0.0
    for s in spans:
        span_text = s.get("text", "")
        if span_text:
            overlap = _token_overlap_ratio(assertion.assertion_text, span_text)
            best_overlap = max(best_overlap, overlap)

    # quoted_proposition validation
    if assertion.assertion_mode == "quoted_proposition":
        if best_overlap < 0.7:
            corrections.append(
                f"quoted_proposition downgraded to near_paraphrase (overlap={best_overlap:.2f})"
            )
            assertion.assertion_mode = "near_paraphrase"

    # near_paraphrase strict demotion
    # For Tier 1A (treaty/statute) sources, use a lower threshold (0.35)
    # because treaty paraphrases are often condensed but still legally
    # grounded.  Demoting them to "inference" strips LAW eligibility and
    # prevents [LAW] findings from surviving downstream gates.
    # Token overlap thresholds — lowered to reduce false LAW-stripping.
    # Legal paraphrases often use synonyms (shall/must, determine/establish)
    # that reduce token overlap despite faithful meaning preservation.
    _np_threshold = 0.25 if assertion.best_authority_sub_tier == "1A" else 0.35
    _law_strip_threshold = 0.25 if assertion.best_authority_sub_tier == "1A" else 0.50
    if assertion.assertion_mode == "near_paraphrase":
        if best_overlap < _np_threshold:
            corrections.append(
                f"near_paraphrase demoted to inference (overlap={best_overlap:.2f} < {_np_threshold})"
            )
            assertion.assertion_mode = "inference"
        elif best_overlap < _law_strip_threshold:
            # Keep as near_paraphrase but strip LAW eligibility (handled by recompute)
            corrections.append(
                f"near_paraphrase: weak overlap ({best_overlap:.2f}), LAW stripped at recompute"
            )

    # inference cannot be LAW-eligible (enforced by recompute, but flag it)
    if assertion.assertion_mode == "inference":
        old_labels = assertion.eligible_labels
        assertion.recompute_eligible_labels()
        if "LAW" in old_labels and "LAW" not in assertion.eligible_labels:
            corrections.append("inference: LAW eligibility stripped")
    else:
        assertion.recompute_eligible_labels()

    # For near_paraphrase with weak overlap, strip LAW — but preserve LAW
    # for Tier 1A sources (treaty/statute text) where overlap ≥ 0.35,
    # since condensed paraphrases of binding authority are still legally sound.
    _law_strip_threshold = 0.25 if assertion.best_authority_sub_tier == "1A" else 0.7
    if (
        assertion.assertion_mode == "near_paraphrase"
        and best_overlap < _law_strip_threshold
    ):
        if "LAW" in assertion.eligible_labels:
            assertion.eligible_labels = [
                lab for lab in assertion.eligible_labels if lab != "LAW"
            ]
            corrections.append("near_paraphrase: LAW stripped due to weak overlap")

    return corrections


@dataclass
class StructuredFinding:
    """Structured claim schema — the truth object the composer must produce."""

    claim_id: str  # "sf_0", "sf_1"
    claim_text: str  # Prose rendering with inline citations (NOT the truth object)
    claim_type: str  # "law" | "policy" | "operational" | "risk"
    support_type: str  # "direct" | "partial" | "inferred" | "none"
    authority_requirement: (
        str  # "binding_required" | "official_required" | "any_supported"
    )
    evidence_ids: list = field(default_factory=list)  # assertion_ids (ea_0, ea_1)
    draft_label: str = "INFERENCE"  # "LAW" | "POLICY" | "FACT" | "INFERENCE" | "GAP"
    reasoning_note: str = ""

    @staticmethod
    def derive_authority_requirement(claim_type: str) -> str:
        """Derive authority_requirement from claim_type."""
        if claim_type == "law":
            return "binding_required"
        elif claim_type == "policy":
            return "official_required"
        return "any_supported"

    def to_dict(self) -> dict:
        return {
            "claim_id": self.claim_id,
            "claim_text": self.claim_text,
            "claim_type": self.claim_type,
            "support_type": self.support_type,
            "authority_requirement": self.authority_requirement,
            "evidence_ids": self.evidence_ids,
            "draft_label": self.draft_label,
            "reasoning_note": self.reasoning_note,
        }


@dataclass
class EvidenceBundle:
    """Synthesis output container — assertions + gaps + diagnostics."""

    assertions: list[EvidenceAssertion] = field(default_factory=list)
    gap_topics: list[str] = field(default_factory=list)
    diagnostics: dict = field(default_factory=dict)

    def assertion_by_id(self, assertion_id: str) -> EvidenceAssertion | None:
        for a in self.assertions:
            if a.assertion_id == assertion_id:
                return a
        return None

    def recompute_all_labels(self) -> None:
        """Recompute eligible_labels on all assertions."""
        for a in self.assertions:
            a.recompute_eligible_labels()

    def to_dict(self) -> dict:
        return {
            "assertions": [a.to_dict() for a in self.assertions],
            "gap_topics": self.gap_topics,
            "diagnostics": self.diagnostics,
        }


@dataclass
class EvidencePack:
    sources: List[Source]
    chunks: List[Chunk]
    diagnostics: Dict[str, Any]


def _source_metadata_richness(s: "Source") -> int:
    """Score how many metadata fields are populated on a Source."""
    score = 0
    for attr in (
        "publisher_country",
        "authority_sub_tier",
        "policy_state",
        "policy_expression_type",
        "source_perspective",
        "doc_type",
    ):
        val = getattr(s, attr, None)
        if val and str(val).strip() and str(val).lower() not in ("unknown", "none", ""):
            score += 1
    return score


def merge_packs(a: EvidencePack, b: EvidencePack) -> EvidencePack:
    # Deduplicate sources by source_id — when duplicate exists, keep the
    # source with richer metadata (more non-null fields). Curated sources
    # typically have enriched metadata vs web sources with minimal metadata.
    by_id: Dict[str, Source] = {}
    for s in a.sources + b.sources:
        if s.source_id not in by_id:
            by_id[s.source_id] = s
        else:
            # Keep the source with more populated metadata fields
            existing = by_id[s.source_id]
            if _source_metadata_richness(s) > _source_metadata_richness(existing):
                by_id[s.source_id] = s

    merged_diag: Dict[str, Any] = {}
    for k, v in (a.diagnostics or {}).items():
        merged_diag[k] = v
    for k, v in (b.diagnostics or {}).items():
        if k not in merged_diag:
            merged_diag[k] = v
        else:
            # Collision — preserve both values with numbered suffixes
            suffix = 2
            while f"{k}_{suffix}" in merged_diag:
                suffix += 1
            merged_diag[f"{k}_{suffix}"] = v

    # Deduplicate chunks by chunk_id (multi-query can return same URL/chunks)
    seen_chunks: Dict[str, Chunk] = {}
    for c in a.chunks + b.chunks:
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
    curated_chunks = [
        c
        for c in pack.chunks
        if c.source_id.startswith("C") or c.source_id.startswith("L")
    ]
    web_chunks = [c for c in pack.chunks if c.source_id.startswith("W")]

    if not curated_chunks or not web_chunks:
        return {"has_overlap": False, "overlap_topics": []}

    # Extract key terms from each tier (simple keyword overlap)
    def _extract_key_terms(chunks: List[Chunk], max_chunks: int = 5) -> set:
        import re

        terms: set = set()
        # Look for capitalized multi-word phrases and known entities
        pattern = re.compile(r"\b[A-Z][a-z]+(?:\s+[A-Z][a-z]+)+\b")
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
                    "nature": {
                        "type": "string",
                        "description": "factual_contradiction, temporal_update, or policy_change",
                    },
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


def prepare_conflict_sniff_input(
    pack: EvidencePack, max_per_tier: int = 3
) -> Dict[str, str] | None:
    """Prepare curated vs web text excerpts for conflict sniffing.

    Returns None if either tier is empty (no conflict possible).
    Returns {"curated_text": ..., "web_text": ...} for the LLM.
    """
    curated_chunks = [
        c
        for c in pack.chunks
        if c.source_id.startswith("C") or c.source_id.startswith("L")
    ]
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
