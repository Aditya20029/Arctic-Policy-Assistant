"""
Pipeline helper functions extracted from app.scenario_pipeline.

These helpers are used by run_scenario_pipeline() but do not depend
heavily on pipeline local state.
"""

import logging
import os
import re
from collections import Counter, defaultdict

from app.config import (
    COUNTRY_NORMALIZATION,
    CURATED_DB_PATH,
    MAX_OBJ_PER_COUNTRY,
    VALID_COUNTRIES,
)
from app.evidence import EvidencePack
from app.retrievers.source_quality import boost_evidence_by_source_quality
from app.text_utils import safe_truncate, sanitize_chunk

logger = logging.getLogger(__name__)

# ── Column whitelist for _sync_fetch_source_rows ──

_ALLOWED_SOURCE_COLUMNS = {
    "*",
    "source_id",
    "title",
    "canonical_url",
    "published_year",
    "fetched_at",
    "source_perspective",
    "country",
    "publisher_country",
    "publisher_entity",
    "publisher_type",
    "subject_countries",
    "authorship_role",
    "policy_expression_type",
    "nation_position_strength",
    "nation_position_confidence",
    "evidence_class",
    "is_policy_attributable",
    "effective_date",
    "supersedes_source_id",
    "policy_state",
    "authority_sub_tier",
    "doc_type",
    "source_type",
    "tier",
    "authority_tier",
    "instrument",
}

_BINDING_DOC_TYPES = frozenset({"treaty_text", "statute_regulation"})
_LEGAL_DOC_TYPES = _BINDING_DOC_TYPES | frozenset({"official_policy_strategy"})
_UNCLOS_CUE_RE = re.compile(
    r"\b(?:UNCLOS|law of the sea|article\s+\d+|art\.?\s*\d+|"
    r"innocent passage|transit passage|territorial sea|"
    r"exclusive economic zone|EEZ|high seas|freedom of navigation|"
    r"submarine cables?|undersea cables?|cable repair|Northern Sea Route|NSR|"
    r"straight baselines?|internal waters?|international strait|pilotage|"
    r"reporting requirements?|marine scientific research)\b",
    re.IGNORECASE,
)
_POLAR_CODE_CUE_RE = re.compile(
    r"\b(?:Polar Code|ice[- ]response|pollution cleanup|environmental bond|"
    r"LNG carriers?|shipping safety|ice-covered|heavy fuel oil|"
    r"discharge|ice navigation)\b",
    re.IGNORECASE,
)
_IMO_CUE_RE = re.compile(r"\b(?:IMO|MARPOL|SOLAS)\b", re.IGNORECASE)
_ARTICLE_234_CUE_RE = re.compile(r"\b(?:article|art\.?)\s*234\b", re.IGNORECASE)
_ARTICLE_87_CUE_RE = re.compile(r"\b(?:article|art\.?)\s*87\b", re.IGNORECASE)
_ARTICLE_7_CUE_RE = re.compile(r"\b(?:article|art\.?)\s*7\b", re.IGNORECASE)
_ARTICLE_8_CUE_RE = re.compile(r"\b(?:article|art\.?)\s*8\b", re.IGNORECASE)
_ARTICLE_17_CUE_RE = re.compile(r"\b(?:article|art\.?)\s*17\b", re.IGNORECASE)
_ARTICLE_19_CUE_RE = re.compile(r"\b(?:article|art\.?)\s*19\b", re.IGNORECASE)
_ARTICLE_21_CUE_RE = re.compile(r"\b(?:article|art\.?)\s*21\b", re.IGNORECASE)
_ARTICLE_26_CUE_RE = re.compile(r"\b(?:article|art\.?)\s*26\b", re.IGNORECASE)
_ARTICLE_37_CUE_RE = re.compile(r"\b(?:article|art\.?)\s*37\b", re.IGNORECASE)
_ARTICLE_38_CUE_RE = re.compile(r"\b(?:article|art\.?)\s*38\b", re.IGNORECASE)
_ARTICLE_44_CUE_RE = re.compile(r"\b(?:article|art\.?)\s*44\b", re.IGNORECASE)
_ARTICLE_246_CUE_RE = re.compile(r"\b(?:article|art\.?)\s*246\b", re.IGNORECASE)
_PRIMARY_LEGAL_SEARCH_DOC_TYPES = frozenset(
    {"treaty_text", "statute_regulation", "doctrine_manual", "guidance_memo"}
)
_SCENARIO_TOKEN_RE = re.compile(r"[A-Za-z][A-Za-z0-9'/-]{2,}")
_SCENARIO_STOPWORDS = frozenset(
    {
        "about",
        "after",
        "against",
        "along",
        "also",
        "authorities",
        "because",
        "between",
        "beyond",
        "crew",
        "directly",
        "during",
        "flagged",
        "inside",
        "into",
        "legal",
        "questions",
        "raises",
        "raise",
        "relevant",
        "regarding",
        "scenario",
        "suspicion",
        "their",
        "under",
        "violating",
        "violation",
        "otherwise",
        "official",
    }
)
_COUNTRY_TOKENS = frozenset(
    {c.lower() for c in VALID_COUNTRIES}
    | {alias.lower() for alias in COUNTRY_NORMALIZATION}
)
_SCENARIO_TERM_EXPANSIONS = {
    "svalbard": {"svalbard", "spitsbergen", "fpz", "fisheries protection zone"},
    "spitsbergen": {"svalbard", "spitsbergen", "fpz", "fisheries protection zone"},
    "fishing": {"fishing", "fisheries", "quota", "catch", "trawler", "vessel"},
    "fisheries": {"fishing", "fisheries", "quota", "catch", "trawler", "vessel"},
    "quota": {"quota", "quotas", "catch", "fisheries", "fishing"},
    "vessel": {"vessel", "trawler", "ship", "boarding", "inspection"},
    "ship": {"ship", "vessel", "trawler", "boarding", "inspection"},
    "detain": {
        "detain",
        "detained",
        "detention",
        "arrest",
        "boarding",
        "inspection",
        "enforcement",
    },
    "detains": {
        "detain",
        "detained",
        "detention",
        "arrest",
        "boarding",
        "inspection",
        "enforcement",
    },
    "detained": {
        "detain",
        "detained",
        "detention",
        "arrest",
        "boarding",
        "inspection",
        "enforcement",
    },
    "detention": {
        "detain",
        "detained",
        "detention",
        "arrest",
        "boarding",
        "inspection",
        "enforcement",
    },
    "arrest": {
        "detain",
        "detained",
        "detention",
        "arrest",
        "boarding",
        "inspection",
        "enforcement",
    },
    "board": {"board", "boarding", "inspection", "detention", "enforcement"},
    "boarding": {"board", "boarding", "inspection", "detention", "enforcement"},
    "inspect": {"inspect", "inspection", "boarding", "detention", "enforcement"},
    "inspection": {"inspect", "inspection", "boarding", "detention", "enforcement"},
    "jurisdiction": {"jurisdiction", "authority", "enforcement", "fpz"},
    "consular": {"consular", "diplomatic", "flag state"},
    "diplomatic": {"diplomatic", "consular", "flag state"},
    "spanish": {"spanish", "spain", "consular", "diplomatic", "flag state"},
    "spain": {"spanish", "spain", "consular", "diplomatic", "flag state"},
}
_SCENARIO_PHRASE_BONUSES = (
    (re.compile(r"\bfisheries protection zone\b|\bfpz\b", re.IGNORECASE), 8),
    (re.compile(r"\bsvalbard\b|\bspitsbergen\b", re.IGNORECASE), 6),
    (
        re.compile(
            r"\b(?:fisheries|fishing|quota|quotas|catch|trawler|vessel)\b",
            re.IGNORECASE,
        ),
        4,
    ),
    (
        re.compile(
            r"\b(?:detain(?:s|ed)?|detention|arrest|board(?:ing|ed)?|inspect(?:ion|ed)?)\b",
            re.IGNORECASE,
        ),
        4,
    ),
    (re.compile(r"\b(?:jurisdiction|enforcement|coast guard)\b", re.IGNORECASE), 3),
    (re.compile(r"\b(?:consular|diplomatic|flag state)\b", re.IGNORECASE), 2),
)
_OFFTOPIC_SCENARIO_CLUSTERS = (
    (
        frozenset(
            {
                "sami",
                "sami parliament",
                "samediggi",
                "sámi",
                "sámediggi",
                "reindeer",
                "herding",
                "indigenous",
                "consultation",
            }
        ),
        6,
    ),
    (
        frozenset(
            {
                "barents",
                "russia",
                "russian",
                "commission",
                "seismic",
                "delimitation",
                "environmental protection",
            }
        ),
        3,
    ),
    (
        frozenset(
            {
                "sdca",
                "defense",
                "defence",
                "military",
                "nato",
                "agreed facilities",
                "supplementary defense cooperation agreement",
            }
        ),
        3,
    ),
)
_OBJECTIVE_LABEL_MAX_CHARS = 180
_OBJECTIVE_URL_RE = re.compile(r"https?://\S+|www\.\S+", re.IGNORECASE)
_OBJECTIVE_PARENS_NOISE_RE = re.compile(
    r"\([^)]{0,140}\b(?:excerpt|retrieved|accessed|doi|http|pdf|overview|source)[^)]{0,140}\)",
    re.IGNORECASE,
)
_OBJECTIVE_SECTION_MARKER_RE = re.compile(
    r"\b(?:abstract|executive summary|summary|introduction)\b[:.]?",
    re.IGNORECASE,
)
_OBJECTIVE_TITLE_NOISE_RE = re.compile(
    r"\b(?:research fellow|phd|candidate|university|journal|abstract|working paper|"
    r"article|chapter|isbn|issn|copyright|all rights reserved)\b",
    re.IGNORECASE,
)
_OBJECTIVE_POLICY_CUE_RE = re.compile(
    r"\b(?:shall|must|requires?|prohibit|allow|authorize|regulat|enforce|jurisdiction|"
    r"sovereign|sovereignty|rights?|treaty|agreement|law|policy|strategy|zone|"
    r"fisheries|navigation|inspection|detention|quota|consular|diplomatic)\b",
    re.IGNORECASE,
)


def _clean_objective_label(
    text: str,
    scenario_profile: dict | None = None,
    *,
    max_chars: int = _OBJECTIVE_LABEL_MAX_CHARS,
) -> str:
    """Return a compact, readable label for a retrieved objective excerpt."""
    clean = sanitize_chunk(text)
    if not clean:
        return ""

    clean = _OBJECTIVE_URL_RE.sub(" ", clean)
    clean = _OBJECTIVE_PARENS_NOISE_RE.sub(" ", clean)
    clean = _OBJECTIVE_SECTION_MARKER_RE.sub(". ", clean)
    clean = re.sub(r"\[[0-9A-Za-z,.\s-]{1,20}\]", " ", clean)
    clean = re.sub(r"\b\d{1,3}\s+", " ", clean)
    clean = re.sub(r"\s+", " ", clean).strip(" -–—:;")

    sentences = [
        s.strip(" -–—:;")
        for s in re.split(r"(?<=[.!?])\s+|;\s+", clean)
        if s.strip(" -–—:;")
    ]
    if not sentences:
        return safe_truncate(clean, max_chars)

    best = sentences[0]
    best_score = -10_000.0
    for idx, sentence in enumerate(sentences[:8]):
        if len(sentence) < 24:
            continue
        score = 0.0
        if scenario_profile:
            score += _score_text_against_scenario(sentence, scenario_profile)
        if _OBJECTIVE_POLICY_CUE_RE.search(sentence):
            score += 5
        if 60 <= len(sentence) <= 220:
            score += 2
        if _OBJECTIVE_TITLE_NOISE_RE.search(sentence):
            score -= 6
        if idx == 0:
            score += 0.5
        if score > best_score:
            best = sentence
            best_score = score

    return safe_truncate(re.sub(r"\s+", " ", best).strip(), max_chars)


def infer_legal_instrument_hint(text: str) -> str | None:
    """Infer the dominant legal instrument from scenario/finding text.

    Prefer specific maritime-environment instruments before falling back to
    general UNCLOS cues. This is used both for retrieval profiling and for
    choosing the best source to cite on surviving [LAW] findings.
    """
    lower = (text or "").lower()
    if not lower:
        return None

    if "polar code" in lower:
        return "Polar Code"
    if "marpol" in lower:
        return "IMO"
    if "solas" in lower:
        return "IMO"
    if "sar agreement" in lower:
        return "SAR Agreement"
    if "caofa" in lower or "fisheries agreement" in lower:
        return "CAOFA"
    if "svalbard treaty" in lower or "spitsbergen" in lower:
        return "Svalbard Treaty"
    if "nato" in lower or "north atlantic treaty" in lower:
        return "NATO"
    if (
        "un charter" in lower
        or "self-defense" in lower
        or "self-defence" in lower
        or "armed attack" in lower
        or "use of force" in lower
        or "countermeasure" in lower
        or "counter-measure" in lower
    ):
        return "UN Charter"

    # Maritime-environment disputes around NSR/shipping often rely on IMO Polar Code
    # even when the scenario never names the instrument explicitly.
    if _POLAR_CODE_CUE_RE.search(lower) and (
        "northern sea route" in lower or "shipping" in lower or "carrier" in lower
    ):
        return "Polar Code"

    if _IMO_CUE_RE.search(lower):
        return "IMO"

    # UNCLOS is the default legal anchor for passage / EEZ / cable / NSR cases.
    if _UNCLOS_CUE_RE.search(lower):
        return "UNCLOS"

    return None


def _contains_term(text_lower: str, term: str) -> bool:
    """Return True when *term* appears as a phrase or whole word in *text_lower*."""
    if not text_lower or not term:
        return False
    term_lower = term.lower()
    if " " in term_lower or "-" in term_lower:
        return term_lower in text_lower
    return re.search(r"\b" + re.escape(term_lower) + r"\b", text_lower) is not None


def _build_scenario_profile(
    scenario_summary: str = "", actions: list[dict] | None = None
) -> dict[str, object]:
    """Build scenario-local terms used to favor narrow evidence over generic context."""
    parts = [scenario_summary or ""]
    for action in actions or []:
        if not isinstance(action, dict):
            continue
        for field in (
            "actor",
            "action",
            "target",
            "location",
            "instrument",
            "timeframe",
        ):
            value = (action.get(field) or "").strip()
            if value:
                parts.append(value)

    blob = " ".join(parts).strip()
    blob_lower = blob.lower()
    if not blob_lower:
        return {"text": "", "terms": set()}

    terms: set[str] = set()
    for token in _SCENARIO_TOKEN_RE.findall(blob_lower):
        if token in _SCENARIO_STOPWORDS or token in _COUNTRY_TOKENS:
            continue
        terms.add(token)

    for marker, expansions in _SCENARIO_TERM_EXPANSIONS.items():
        if marker in terms or marker in blob_lower:
            terms.update(expansions)

    return {"text": blob_lower, "terms": terms}


def _score_text_against_scenario(text: str, scenario_profile: dict[str, object]) -> int:
    """Score how tightly candidate text aligns with the concrete scenario."""
    if not text:
        return 0

    text_lower = text.lower()
    scenario_text = str(scenario_profile.get("text", ""))
    scenario_terms = scenario_profile.get("terms", set()) or set()
    if not scenario_text and not scenario_terms:
        return 0

    score = 0
    term_hits = 0
    for term in scenario_terms:
        if len(term) < 4 and term not in {"fpz"}:
            continue
        if _contains_term(text_lower, term):
            term_hits += 1
    score += min(term_hits, 10)

    for pattern, bonus in _SCENARIO_PHRASE_BONUSES:
        if pattern.search(text):
            score += bonus

    for cluster_terms, penalty in _OFFTOPIC_SCENARIO_CLUSTERS:
        if any(_contains_term(scenario_text, term) for term in cluster_terms):
            continue
        cluster_hits = sum(
            1 for term in cluster_terms if _contains_term(text_lower, term)
        )
        if cluster_hits >= 2:
            score -= penalty

    return score


def infer_legal_reference_hints(text: str) -> list[str]:
    """Infer likely article-level legal references from scenario/finding text."""
    lower = (text or "").lower()
    if not lower:
        return []

    refs: list[str] = []

    def _add_ref(ref: str) -> None:
        if ref not in refs:
            refs.append(ref)

    if _ARTICLE_234_CUE_RE.search(lower) or (
        ("northern sea route" in lower or "nsr" in lower)
        and (
            "ice-response" in lower
            or "pollution" in lower
            or "environmental bond" in lower
            or "ice-covered" in lower
            or "lng carrier" in lower
        )
    ):
        _add_ref("Article 234")
    if _ARTICLE_87_CUE_RE.search(lower) or (
        "unclos" in lower
        and ("freedom of navigation" in lower or "navigational rights" in lower)
    ):
        _add_ref("Article 87")
    if _ARTICLE_17_CUE_RE.search(lower) or "innocent passage" in lower:
        _add_ref("Article 17")
    if _ARTICLE_19_CUE_RE.search(lower) or "innocent passage" in lower:
        _add_ref("Article 19")
    if _ARTICLE_21_CUE_RE.search(lower) or (
        ("coastal state" in lower or "reporting requirement" in lower)
        and ("territorial sea" in lower or "innocent passage" in lower)
    ):
        _add_ref("Article 21")
    if _ARTICLE_26_CUE_RE.search(lower) or (
        "pilotage" in lower
        or "fee" in lower
        or "charge" in lower
        or "escort service" in lower
    ):
        _add_ref("Article 26")
    if _ARTICLE_37_CUE_RE.search(lower) or "international strait" in lower:
        _add_ref("Article 37")
    if _ARTICLE_38_CUE_RE.search(lower) or (
        "transit passage" in lower or "international strait" in lower
    ):
        _add_ref("Article 38")
    if _ARTICLE_44_CUE_RE.search(lower) or (
        "transit passage" in lower or "international strait" in lower
    ):
        _add_ref("Article 44")
    if _ARTICLE_7_CUE_RE.search(lower) or "straight baseline" in lower:
        _add_ref("Article 7")
    if _ARTICLE_8_CUE_RE.search(lower) or "internal waters" in lower:
        _add_ref("Article 8")
    if _ARTICLE_246_CUE_RE.search(lower) or (
        "marine scientific research" in lower
        or (
            ("survey" in lower or "mapping" in lower or "hydrographic" in lower)
            and ("eez" in lower or "exclusive economic zone" in lower)
        )
    ):
        _add_ref("Article 246")
    return refs


def _sync_find_primary_legal_source_rows(
    instrument_hint: str,
    reference_hints: list[str],
    limit: int = 5,
) -> list[dict]:
    """Find primary legal sources for an instrument/reference pair.

    MUST be called via ``asyncio.to_thread()``.
    """
    if not instrument_hint or not os.path.exists(CURATED_DB_PATH):
        return []
    try:
        from app.db_pool import get_connection

        con = get_connection(CURATED_DB_PATH)
        placeholders = ",".join("?" for _ in _PRIMARY_LEGAL_SEARCH_DOC_TYPES)
        rows = con.execute(
            f"""
            SELECT source_id, title, canonical_url, tier, authority_tier, instrument,
                   source_perspective, country, doc_type, policy_expression_type
            FROM sources
            WHERE lower(instrument) = lower(?)
              AND doc_type IN ({placeholders})
            ORDER BY authority_tier ASC, title ASC
            """,
            [instrument_hint, *_PRIMARY_LEGAL_SEARCH_DOC_TYPES],
        ).fetchall()
        ranked = [dict(r) for r in rows]
        if not ranked:
            return []

        ref_terms = [ref.lower() for ref in (reference_hints or []) if ref]

        def _score(row: dict) -> tuple:
            title = str(row.get("title") or "").lower()
            url = str(row.get("canonical_url") or "").lower()
            ref_match = any(term in title or term in url for term in ref_terms)
            instrument_match = instrument_hint.lower() in (
                str(row.get("instrument") or "").lower()
            )
            return (
                0 if ref_match else 1,
                0 if instrument_match else 1,
                row.get("authority_tier") or 3,
                title,
            )

        ranked.sort(key=_score)
        return ranked[:limit]
    except Exception as e:
        logger.warning("_sync_find_primary_legal_source_rows failed (non-fatal): %s", e)
        return []


def _sync_fetch_chunk_rows_for_sources(
    source_ids: list[str],
    limit_per_source: int = 1,
    reference_hints: list[str] | None = None,
) -> list[dict]:
    """Fetch a small number of representative chunks for the given sources.

    MUST be called via ``asyncio.to_thread()``.
    """
    if not source_ids or not os.path.exists(CURATED_DB_PATH):
        return []
    try:
        from app.db_pool import get_connection

        con = get_connection(CURATED_DB_PATH)
        placeholders = ",".join("?" for _ in source_ids)
        rows = con.execute(
            f"""
            SELECT source_id, chunk_id, text, section_path, heading
            FROM chunks
            WHERE source_id IN ({placeholders})
            ORDER BY source_id ASC, length(text) DESC, chunk_id ASC
            """,
            source_ids,
        ).fetchall()
        ref_terms = [str(ref or "").lower() for ref in (reference_hints or []) if ref]
        by_source: dict[str, list[dict]] = {}
        for row in rows:
            item = dict(row)
            sid = item.get("source_id")
            if not sid:
                continue
            bucket = by_source.setdefault(sid, [])
            bucket.append(item)
        out: list[dict] = []
        for sid in source_ids:
            source_rows = by_source.get(sid, [])
            if ref_terms:
                source_rows = sorted(
                    source_rows,
                    key=lambda item: (
                        -sum(
                            1
                            for term in ref_terms
                            if term in str(item.get("text") or "").lower()
                            or term in str(item.get("section_path") or "").lower()
                            or term in str(item.get("heading") or "").lower()
                        ),
                        -len(str(item.get("text") or "")),
                        str(item.get("chunk_id") or ""),
                    ),
                )
            out.extend(source_rows[:limit_per_source])
        return out
    except Exception as e:
        logger.warning("_sync_fetch_chunk_rows_for_sources failed (non-fatal): %s", e)
        return []


def select_best_law_source_id(
    finding_text: str,
    candidate_source_ids,
    source_meta_by_id: dict[str, dict],
    pack_sources,
) -> str | None:
    """Pick the best source_id for a [LAW] finding.

    Prefers sources that match the legal instrument mentioned in the finding,
    then prefers binding/official legal documents over generic analyses.
    Falls back to the broader pack when the support-map candidate set is weak.
    """
    candidate_ids = {
        sid for sid in (candidate_source_ids or []) if isinstance(sid, str) and sid
    }
    pack_by_id = {getattr(s, "source_id", None): s for s in (pack_sources or [])}
    all_ids = {sid for sid in pack_by_id if sid}
    if not all_ids:
        return None

    instrument_hint = infer_legal_instrument_hint(finding_text) or ""
    finding_lower = (finding_text or "").lower()

    def _meta_for(sid: str) -> dict:
        src = pack_by_id.get(sid)
        meta = dict(source_meta_by_id.get(sid) or {})
        if src:
            meta.setdefault("title", getattr(src, "title", "") or "")
            meta.setdefault("instrument", getattr(src, "instrument", "") or "")
            meta.setdefault("doc_type", getattr(src, "doc_type", "") or "")
            meta.setdefault("authority_tier", getattr(src, "authority_tier", None))
            meta.setdefault(
                "authority_sub_tier", getattr(src, "authority_sub_tier", "") or ""
            )
        return meta

    def _score(sid: str) -> tuple:
        meta = _meta_for(sid)
        title = str(meta.get("title") or "").lower()
        instrument = str(meta.get("instrument") or "").lower()
        doc_type = str(meta.get("doc_type") or "").lower()
        authority_tier = meta.get("authority_tier") or 3
        sub_tier = str(meta.get("authority_sub_tier") or "")

        instrument_match = bool(
            instrument_hint
            and (
                instrument_hint.lower() in instrument
                or instrument_hint.lower() in title
                or (
                    instrument_hint == "UNCLOS"
                    and ("law of the sea" in title or "law of the sea" in instrument)
                )
            )
        )
        article_match = bool(
            ("article" in finding_lower or "art." in finding_lower)
            and ("article" in title or "article" in instrument or "unclos" in title)
        )
        legal_doc = doc_type in _LEGAL_DOC_TYPES
        binding_doc = doc_type in _BINDING_DOC_TYPES or sub_tier == "1A"
        official_priority = (
            0 if authority_tier <= 1 else 1 if authority_tier == 2 else 2
        )
        candidate_bonus = 0 if sid in candidate_ids else 1

        if not candidate_ids:
            # Fallback path: no support-map linkage exists, so prefer the strongest
            # legal authority in the pack over a better-titled analytical source.
            return (
                0 if binding_doc else 1,
                0 if legal_doc else 1,
                official_priority,
                0 if instrument_match else 1,
                0 if article_match else 1,
                str(title),
                sid,
            )

        return (
            0 if instrument_match else 1,
            0 if article_match else 1,
            0 if binding_doc else 1,
            0 if legal_doc else 1,
            official_priority,
            candidate_bonus,
            str(title),
            sid,
        )

    return min(all_ids, key=_score)


def rank_evidence_for_country(
    country: str,
    all_evidence: list[dict],
    max_chunks: int = 30,
    *,
    scenario_summary: str = "",
    actions: list[dict] | None = None,
) -> list[dict]:
    """Reorder evidence to prioritize chunks relevant to this country.

    Phase 2.1 upgrade: 3-tier ranking:
      1. Country-AUTHORED sources (publisher_country matches) — strongest evidence
      2. Country-MENTIONED in subject_countries field — good relevance
      3. Country name appears in text — basic relevance
      4. Other — background context

    Within each tier, original ordering (reranking score) is preserved.
    """
    country_lower = country.lower()
    aliases = {country_lower}
    for alias, canonical in COUNTRY_NORMALIZATION.items():
        if canonical.lower() == country_lower or canonical == country:
            aliases.add(alias)

    scenario_profile = _build_scenario_profile(scenario_summary, actions)

    authored = []  # Tier 1: published BY this country
    subject_of = []  # Tier 2: explicitly about this country (subject_countries)
    mentioned = []  # Tier 3: country name appears in text
    other = []  # Tier 4: everything else

    for idx, chunk in enumerate(all_evidence):
        scenario_text = " ".join(
            [
                chunk.get("heading", "") or "",
                chunk.get("section_path", "") or "",
                chunk.get("text", "") or "",
            ]
        )
        scenario_score = _score_text_against_scenario(scenario_text, scenario_profile)
        scored_chunk = (scenario_score, idx, chunk)

        # Check publisher_country (Phase 1.1 field)
        pub_country = (chunk.get("publisher_country") or "").strip().lower()
        if pub_country and pub_country in aliases:
            authored.append(scored_chunk)
            continue

        # Check subject_countries (Phase 1.1 field)
        subj = chunk.get("subject_countries") or ""
        subjects = {sc.strip().lower() for sc in subj.split(",") if sc.strip()}
        if subjects & aliases:
            subject_of.append(scored_chunk)
            continue

        # Check text mention
        text_lower = chunk.get("text", "").lower()
        if any(a in text_lower for a in aliases):
            mentioned.append(scored_chunk)
        else:
            other.append(scored_chunk)

    def _finalize(scored_chunks: list[tuple[int, int, dict]]) -> list[dict]:
        scored_chunks.sort(key=lambda item: (-item[0], item[1]))
        return [chunk for _, _, chunk in scored_chunks]

    return (
        _finalize(authored)
        + _finalize(subject_of)
        + _finalize(mentioned)
        + _finalize(other)
    )[:max_chunks]


def build_search_query(scenario_summary: str, actions: list[dict]) -> str:
    """Build a retrieval query from summary plus the concrete action details."""
    parts: list[str] = []
    seen: set[str] = set()

    def _add_part(value: str) -> None:
        cleaned = " ".join((value or "").split()).strip()
        if not cleaned:
            return
        key = cleaned.lower()
        if key in seen:
            return
        seen.add(key)
        parts.append(cleaned)

    _add_part(scenario_summary)
    for action in actions[:3]:
        if not isinstance(action, dict):
            continue
        for field in (
            "actor",
            "action",
            "target",
            "location",
            "instrument",
            "timeframe",
        ):
            _add_part(action.get(field, ""))

    return " ".join(parts).strip()


def build_reasoning_trace(
    parser_reasoning: list,
    reranker_reasoning: list,
    summarizer_reasoning: list,
    evaluator_reasoning: list,
    composer_reasoning: list,
) -> list[dict]:
    """Assemble the reasoning trace from all LLM pipeline stages."""
    from app.config import PARSER_MODEL, VERIFY_MODEL, EVALUATOR_MODEL, COMPOSER_MODEL

    trace = []
    if parser_reasoning:
        trace.append(
            {
                "stage": "Scenario Parsing",
                "model": PARSER_MODEL,
                "thoughts": parser_reasoning,
            }
        )
    if reranker_reasoning:
        trace.append(
            {
                "stage": "Evidence Reranking",
                "model": VERIFY_MODEL,
                "thoughts": reranker_reasoning,
            }
        )
    if summarizer_reasoning:
        trace.append(
            {
                "stage": "Evidence Summarization",
                "model": VERIFY_MODEL,
                "thoughts": summarizer_reasoning,
            }
        )
    if evaluator_reasoning:
        trace.append(
            {
                "stage": "Objective Evaluation",
                "model": EVALUATOR_MODEL,
                "thoughts": evaluator_reasoning,
            }
        )
    if composer_reasoning:
        trace.append(
            {
                "stage": "Report Composition",
                "model": COMPOSER_MODEL,
                "thoughts": composer_reasoning,
            }
        )
    return trace


def prepare_objectives_by_country(
    objectives,
    pack: EvidencePack,
    *,
    scenario_summary: str = "",
    actions: list[dict] | None = None,
):
    """Prepare objectives grouped by country with evidence.

    Applies agency-diverse selection: guarantees at least one objective per
    unique agency before filling remaining slots by retrieval rank.  This
    prevents high-volume agencies from crowding out smaller but relevant ones
    (e.g. Finland/MFA drowning out Governor of Svalbard).
    """
    valid_source_ids = {s.source_id for s in pack.sources} | {
        obj.source_id for obj in objectives
    }
    source_map = {s.source_id: s for s in pack.sources}
    perspective_map = {s.source_id: s.source_perspective for s in pack.sources}
    evidence_chunks_dicts = [
        {
            "source_id": c.source_id,
            "text": sanitize_chunk(c.text),
            "section_path": c.section_path or "",
            "heading": c.heading or "",
            "source_perspective": perspective_map.get(c.source_id, "unknown"),
            # ── Source authority metadata (enables evaluator to distinguish
            # binding law from commentary and weight verdicts accordingly) ──
            "authority_sub_tier": getattr(
                source_map.get(c.source_id), "authority_sub_tier", "3"
            )
            or "3",
            "evidence_class": getattr(
                source_map.get(c.source_id), "evidence_class", "secondary"
            )
            or "secondary",
            "publisher_country": getattr(
                source_map.get(c.source_id), "publisher_country", ""
            )
            or "",
            "doc_type": getattr(
                source_map.get(c.source_id), "policy_expression_type", ""
            )
            or getattr(source_map.get(c.source_id), "doc_type", "")
            or "",
        }
        for c in pack.chunks
    ]
    combined_evidence = boost_evidence_by_source_quality(
        evidence_chunks_dicts, pack.sources
    )
    scenario_profile = _build_scenario_profile(scenario_summary, actions)

    by_country: dict[str, list[dict]] = defaultdict(list)
    for obj in objectives:
        objective_label = _clean_objective_label(obj.objective_text, scenario_profile)
        by_country[obj.country].append(
            {
                "objective_id": obj.objective_id,
                "country": obj.country,
                "agency": obj.agency,
                "objective_text": obj.objective_text,
                "objective_label": objective_label or obj.objective_text,
                "objective_text_raw": obj.objective_text,
                "source_id": obj.source_id,
            }
        )

    # ── Synthesize ad-hoc objectives for under-covered countries ──
    # When a country appears in the scenario but has very few corpus
    # objectives (e.g. a non-Arctic actor like China or Spain), generate
    # lightweight objectives from the parsed actions so the evaluator
    # still covers that actor's role in the scenario.
    _MIN_OBJECTIVES_PER_COUNTRY = 3
    from app.config.normalization import (
        normalize_country as _norm_country,
        COUNTRY_NORMALIZATION,
    )

    # Collect ALL countries mentioned in actions — as actor, target, or location
    _action_countries: set[str] = set()
    for act in actions or []:
        for _field in ("actor", "target", "location"):
            _val = (act.get(_field) or "").strip()
            if not _val:
                continue
            # Try to normalize the whole field (e.g., "Spain", "Norway")
            _nc = _norm_country(_val)
            if _nc:
                _action_countries.add(_nc)
                continue
            # Try to find a country name within the field text
            # (e.g., "Spanish fishing vessel" → Spain, "Norway's continental shelf" → Norway)
            for _word in _val.replace("'s", "").replace("'s", "").split():
                _nc = _norm_country(_word)
                if _nc:
                    _action_countries.add(_nc)

    # Identify primary actors (countries that are the "actor" field in parsed actions)
    _primary_actors: set[str] = set()
    for act in actions or []:
        _pa = _norm_country((act.get("actor") or "").strip())
        if _pa:
            _primary_actors.add(_pa)

    for _ac in _action_countries:
        existing = by_country.get(_ac, [])
        # Always synthesize for primary actors (their corpus objectives are often
        # generic strategy that evaluators mark NOT_RELEVANT for specific scenarios).
        # For non-primary actors, only synthesize if under the minimum threshold.
        _is_primary = _ac in _primary_actors
        if not _is_primary and len(existing) >= _MIN_OBJECTIVES_PER_COUNTRY:
            continue
        # Build objectives from actions where this country appears (as actor, target, or location)
        _synth_count = 0
        for act in actions or []:
            # Check if this country appears anywhere in the action
            _act_text_combined = " ".join(
                str(act.get(f) or "")
                for f in ("actor", "action", "target", "location", "domain")
            ).lower()
            if _ac.lower() not in _act_text_combined:
                # Also check demonyms (e.g., "Spanish" for Spain)
                _demonyms = [k for k, v in COUNTRY_NORMALIZATION.items() if v == _ac]
                if not any(d in _act_text_combined for d in _demonyms):
                    continue

            _actor = (act.get("actor") or "").strip()
            _action_text = act.get("action") or act.get("description") or ""
            _target = act.get("target") or ""
            _domain = act.get("domain") or "general"
            _location = act.get("location") or ""
            if not _action_text:
                continue

            # Determine the country's role in this action
            _actor_nc = _norm_country(_actor)
            if _actor_nc == _ac:
                _role = "action"
                _obj_text = (
                    f"{_ac}'s action: {_action_text}"
                    + (f" targeting {_target}" if _target else "")
                    + (f" in {_location}" if _location else "")
                )
            else:
                _role = "affected_party"
                _obj_text = (
                    f"{_ac}'s interests as affected party: {_actor or 'Another state'} "
                    f"{_action_text}"
                    + (f" targeting {_target}" if _target else "")
                    + (f" in {_location}" if _location else "")
                    + f". Evaluate {_ac}'s legal rights and potential responses."
                )

            _obj_id = f"SYNTH-{_ac[:2].upper()}-{hash(_obj_text) & 0xFFFF:04x}"
            # Don't duplicate if similar text already exists
            if any(
                _action_text.lower()[:40] in e.get("objective_text", "").lower()
                for e in existing
            ):
                continue
            existing.append(
                {
                    "objective_id": _obj_id,
                    "country": _ac,
                    "agency": f"({_domain})",
                    "objective_text": _obj_text,
                    "objective_label": _clean_objective_label(
                        _obj_text, scenario_profile
                    )
                    or _obj_text,
                    "objective_text_raw": _obj_text,
                    "source_id": "",
                    "_synthetic": True,
                }
            )
            _synth_count += 1
            # For primary actors, synthesize one objective per action (don't cap early).
            # For non-primary actors, stop once we reach the minimum threshold.
            if not _is_primary and len(existing) >= _MIN_OBJECTIVES_PER_COUNTRY:
                break
        if _synth_count:
            by_country[_ac] = existing
            logger.info(
                "  ├ Synthesized %d ad-hoc objective(s) for %s (corpus had %d)",
                _synth_count,
                _ac,
                len(existing) - _synth_count,
            )

    # Agency-diverse capping: guarantee >=1 objective per unique agency,
    # then fill remaining slots by retrieval rank (preserves quality).
    for c in list(by_country):
        objs = by_country[c]
        objs = [
            obj
            for _, obj in sorted(
                enumerate(objs),
                key=lambda pair: (
                    -_score_text_against_scenario(
                        f"{pair[1].get('agency', '')} {pair[1].get('objective_label', '')} {pair[1].get('objective_text', '')}",
                        scenario_profile,
                    ),
                    pair[0],
                ),
            )
        ]
        if len(objs) <= MAX_OBJ_PER_COUNTRY:
            by_country[c] = objs
            continue  # Already within budget

        seen_agencies: set[str] = set()
        selected: list[dict] = []

        # Pass 1: pick the highest-ranked objective for each unique agency
        for obj in objs:
            agency = obj["agency"]
            if agency not in seen_agencies:
                seen_agencies.add(agency)
                selected.append(obj)
                if len(selected) >= MAX_OBJ_PER_COUNTRY:
                    break

        # Pass 2: fill remaining slots by retrieval rank (skip already-selected)
        if len(selected) < MAX_OBJ_PER_COUNTRY:
            selected_ids = {o["objective_id"] for o in selected}
            for obj in objs:
                if obj["objective_id"] not in selected_ids:
                    selected.append(obj)
                    if len(selected) >= MAX_OBJ_PER_COUNTRY:
                        break

        by_country[c] = selected

    return valid_source_ids, combined_evidence, by_country


def _build_fallback_report(
    scenario_summary,
    assessments,
    structured_conflicts,
    stakeholders,
    actions,
    law_pack=None,
    evidence_pack=None,
):
    """Build a deterministic report when the LLM composer fails."""

    by_country = {}
    for a in assessments:
        by_country.setdefault(a["country"], []).append(a)

    verdict_counts = Counter(a["verdict"] for a in assessments)
    n_satisfied = verdict_counts.get("SATISFIED", 0) + verdict_counts.get(
        "CONSISTENT_WITH", 0
    )
    n_conflict = verdict_counts.get("CONFLICT", 0)
    n_insuff = verdict_counts.get("INSUFFICIENT_EVIDENCE", 0)
    n_total = len(assessments)
    countries_list = sorted(by_country.keys())

    # Build executive summary
    exec_parts = [f"SITUATION: {scenario_summary}"]
    exec_parts.append(
        f"ASSESSMENT: Across {n_total} objectives evaluated for {len(countries_list)} countries "
        f"({', '.join(countries_list)}), {n_satisfied} were satisfied, {n_conflict} showed conflicts, "
        f"and {n_insuff} had insufficient evidence."
    )
    if n_conflict > 0:
        conflict_countries = set()
        for a in assessments:
            if a["verdict"] == "CONFLICT":
                conflict_countries.add(a["country"])
        exec_parts.append(
            f"RISK: Conflicts were identified involving {', '.join(sorted(conflict_countries))}. "
            "Review the detailed assessments below for specific legal authorities and operational constraints."
        )
    executive_summary = "\n\n".join(exec_parts)

    # Build BLUF
    if n_conflict > 0:
        bluf = (
            f"This scenario raises legal concerns across {len(countries_list)} Arctic nations. "
            f"Of {n_total} objectives assessed, {n_conflict} show potential conflicts requiring attention. "
            "Commanders should review the country-specific assessments for applicable legal authorities and constraints."
        )
    else:
        bluf = (
            f"This scenario appears largely compliant across {len(countries_list)} Arctic nations. "
            f"Of {n_total} objectives assessed, {n_satisfied} were satisfied. "
            "Continue monitoring for changes in the operational environment."
        )

    # Build [LAW] findings from law_pack when available
    key_findings = []
    if law_pack and not law_pack.is_empty() and evidence_pack:
        _lp_source_ids = law_pack.source_ids
        _lp_sources = [
            s
            for s in (evidence_pack.sources or [])
            if getattr(s, "source_id", None) in _lp_source_ids
        ]
        _lp_chunks = [
            c
            for c in (evidence_pack.chunks or [])
            if getattr(c, "chunk_id", None) in law_pack.chunk_ids
        ]

        # Build instrument-level [LAW] findings with legal reasoning
        _instruments_str = " and ".join(law_pack.instruments_found[:3])
        _articles_str = ", ".join(law_pack.articles_found[:5])

        # Find which countries have CONFLICT verdicts (these are the legal issues)
        _conflict_countries = sorted(
            {a["country"] for a in assessments if a["verdict"] == "CONFLICT"}
        )
        _conflict_summary = (
            f"affecting {', '.join(_conflict_countries)}"
            if _conflict_countries
            else "identified in this scenario"
        )

        # Primary [LAW] finding: instrument applicability
        if _instruments_str:
            _primary_finding = (
                f"[LAW] {_instruments_str} establish the governing legal framework for this scenario. "
                f"Relevant provisions include {_articles_str}. "
                f"Legal conflicts {_conflict_summary} must be evaluated under these instruments."
            )
            # Attach citation from best law_pack source
            if _lp_sources:
                _primary_finding += f" [{getattr(_lp_sources[0], 'source_id', '')}]"
            key_findings.append(_primary_finding)

        # Per-instrument [LAW] findings with specific article references
        for _ls in _lp_sources[:2]:
            _sid = getattr(_ls, "source_id", "")
            _title = getattr(_ls, "title", "")
            # Find relevant chunks for this source
            _src_chunks = [c for c in _lp_chunks if getattr(c, "source_id", "") == _sid]
            if not _src_chunks:
                continue
            # Extract the most legally relevant snippet (prefer article text)
            _best = _src_chunks[0]
            for _ch in _src_chunks:
                _ct = getattr(_ch, "text", "").lower()
                if "article" in _ct or "shall" in _ct or "obligation" in _ct:
                    _best = _ch
                    break
            _snippet_text = getattr(_best, "text", "")[:200].strip()
            key_findings.append(
                f'[LAW] Under {_title or _instruments_str}: "{_snippet_text}" [{_sid}]'
            )

    # Build key findings from top conflict assessments — clean synthetic propositions only.
    # Do NOT copy raw assessment.reasoning (contains evaluator meta-commentary).
    for a in assessments:
        if a["verdict"] == "CONFLICT":
            country = a.get("country", "Unknown")
            agency = a.get("agency", "")
            obj_text = a.get("objective_text", "")[:120]
            citations = a.get("citations", [])
            cite_str = f" [{citations[0]}]" if citations else ""
            # Build clean finding from structured fields, not raw reasoning
            finding = f"[INFERENCE] The scenario action conflicts with {country}'s {agency} objective regarding {obj_text}{cite_str}."
            key_findings.append(finding)
            if len(key_findings) >= 6:
                break
    if not key_findings:
        key_findings.append(
            "[FACT] No significant legal conflicts were identified in this scenario."
        )

    # Build cross-country impacts from structured conflicts
    cross_country_impacts = []
    for cf in structured_conflicts:
        cross_country_impacts.append(
            {
                "description": cf.description
                if hasattr(cf, "description")
                else cf.get("description", ""),
                "countries_affected": [
                    cf.country_a
                    if hasattr(cf, "country_a")
                    else cf.get("country_a", ""),
                    cf.country_b
                    if hasattr(cf, "country_b")
                    else cf.get("country_b", ""),
                ],
                "citations": (
                    cf.citations
                    if hasattr(cf, "citations")
                    else cf.get("citations", [])
                )[:3],
            }
        )

    # Build basic decision matrix
    decision_matrix = []
    for a in assessments:
        if a["verdict"] == "CONFLICT" and a.get("reasoning"):
            decision_matrix.append(
                {
                    "condition": f"{a['country']} — {a['agency']}",
                    "legal_regime": a.get("objective_text", "")[:120],
                    "action_required": "Review and ensure compliance with stated objective",
                    "risk_if_violated": a.get("reasoning", "")[:150],
                }
            )
            if len(decision_matrix) >= 6:
                break

    return {
        "status": "degraded",
        "_composition_mode": "fallback_deterministic",
        "_composition_failed": True,
        "bluf": bluf,
        "executive_summary": executive_summary,
        "authorities_and_constraints": [],
        "recommended_actions": [],
        "cross_country_impacts": cross_country_impacts,
        "key_findings": key_findings,
        "structured_findings": [
            {
                "claim_text": f,
                "draft_label": f.split("]")[0].lstrip("[") if "]" in f else "FACT",
            }
            for f in key_findings
            if isinstance(f, str)
        ],
        "decision_matrix": decision_matrix,
        "legal_caveats": [
            "CAUTION: This report was generated deterministically because the AI composition "
            "stage failed (timeout, error, or insufficient evidence synthesis). The analysis below "
            "is a structured summary of retrieved evidence, NOT a full legal brief. "
            "Key limitations: (1) legal reasoning may be incomplete, (2) cross-country analysis "
            "may be absent, (3) findings have not been fully grounded against source evidence. "
            "Re-run the scenario for a complete AI-composed legal brief."
        ],
    }


def _sync_fetch_source_rows(source_ids: list[str], columns: str = "*") -> list[dict]:
    """Fetch source metadata from curated.db. MUST be called via asyncio.to_thread()."""
    if not source_ids or not os.path.exists(CURATED_DB_PATH):
        return []
    # Validate columns against whitelist to prevent SQL injection
    if columns != "*":
        for col in columns.split(","):
            col_stripped = col.strip()
            if col_stripped and col_stripped not in _ALLOWED_SOURCE_COLUMNS:
                logger.error(
                    "_sync_fetch_source_rows: disallowed column %r", col_stripped
                )
                return []
    try:
        from app.db_pool import get_connection

        con = get_connection(CURATED_DB_PATH)
        placeholders = ",".join("?" for _ in source_ids)
        rows = con.execute(
            f"SELECT {columns} FROM sources WHERE source_id IN ({placeholders})",
            source_ids,
        ).fetchall()
        return [dict(r) for r in rows]
    except Exception as e:
        logger.warning("_sync_fetch_source_rows failed (non-fatal): %s", e)
        return []


def collect_cited_sources(
    relevant_assessments,
    report,
    stakeholders,
    structured_conflicts,
    pack,
    *,
    evidence_bundle=None,
    claim_groundings: list | None = None,
    _prefetched_rows: list[dict] | None = None,
):
    """Collect all cited source_ids and render citation details.

    Citation IDs may be chunk IDs (``C...``) or source IDs (``src-...``,
    ``W...``).  We normalise chunk IDs → source IDs using the pack's
    chunk→source mapping so the returned set only contains source-level IDs
    that match ``evidence_sources[].source_id``.

    If _prefetched_rows is provided, uses those instead of hitting the DB.
    """
    # Extract source IDs from both single and grouped citations:
    # [C36a839e825], [C36a839e825, Ld35265247b], and "Sources: C36a839e825".
    _source_id_re = re.compile(
        r"\b([CLW][0-9a-fA-F]{6,}(?::[0-9A-Za-z_:-]+)?)\b"
    )

    raw_cited: set[str] = set()
    for a in relevant_assessments:
        raw_cited.update(a.get("citations", []))
    for impact in report.get("cross_country_impacts", []):
        raw_cited.update(impact.get("citations", []))
    for entry in stakeholders.get("allies", []) + stakeholders.get("opponents", []):
        raw_cited.update(entry.get("citations", []))
    for cf in structured_conflicts:
        raw_cited.update(cf.citations)

    # ── Extract inline citations from narrative fields ──
    # key_findings, bluf, executive_summary, recommended_actions,
    # authorities_and_constraints, and legal_caveats may contain
    # [source_id] references injected by the composer or deterministic
    # law-finding enrichment.  Without this extraction, law_pack sources
    # cited only in these fields would be absent from citation_details.
    def _extract_inline(text: str) -> None:
        for m in _source_id_re.finditer(text or ""):
            raw_cited.add(m.group(1))

    for finding in report.get("key_findings", []):
        if isinstance(finding, str):
            _extract_inline(finding)
    for field in ("bluf", "executive_summary"):
        val = report.get(field)
        if isinstance(val, str):
            _extract_inline(val)
    for caveat in report.get("legal_caveats", []):
        if isinstance(caveat, str):
            _extract_inline(caveat)
    for action in report.get("recommended_actions", []):
        if isinstance(action, dict):
            for k in ("action", "trigger", "legal_basis", "considerations", "benefit", "downside", "escalation_risk", "switch_trigger"):
                v = action.get(k)
                if isinstance(v, str):
                    _extract_inline(v)
        elif isinstance(action, str):
            _extract_inline(action)
    for auth in report.get("authorities_and_constraints", []):
        if isinstance(auth, dict):
            for k in ("authority", "applies_because", "constraint"):
                v = auth.get(k)
                if isinstance(v, str):
                    _extract_inline(v)
        elif isinstance(auth, str):
            _extract_inline(auth)

    # ── Extract source_ids from evidence_assertions and claim_groundings ──
    # These contain the actual evidence spans backing structured findings.
    # Without this, sources used only as evidence backing (not inline-cited
    # in prose) would be absent from citation_details.
    if evidence_bundle is not None:
        for assertion in evidence_bundle.assertions:
            for span in assertion.evidence_spans:
                if hasattr(span, "source_id") and span.source_id:
                    raw_cited.add(span.source_id)
    for cg in claim_groundings or []:
        sid = getattr(cg, "source_id", None) or (
            cg.get("source_id") if isinstance(cg, dict) else None
        )
        if sid:
            raw_cited.add(sid)

    # ── Include all pack sources as contributing references ──
    # Sources in the evidence pack contributed to the analysis even if
    # not explicitly cited inline with [source_id] tags. Including them
    # gives users the full reference list of sources that informed the report.
    for s in pack.sources:
        raw_cited.add(s.source_id)

    # Build chunk_id → source_id mapping for normalisation
    chunk_to_source: dict[str, str] = {}
    for c in pack.chunks:
        chunk_to_source[c.chunk_id] = c.source_id

    # Normalise: convert chunk IDs to source IDs, drop hallucinated IDs.
    # The LLM sometimes fabricates source_id-shaped strings that don't
    # correspond to any real source or chunk.  Including them would cause
    # the grounding check to flag them as "fabricated citations."
    all_cited: set[str] = set()
    prefetched_by_id = {
        r.get("source_id"): r for r in (_prefetched_rows or []) if r.get("source_id")
    }
    known_source_ids = {s.source_id for s in pack.sources} | set(prefetched_by_id)
    unknown_ids: set[str] = set()
    _dropped_ids: list[str] = []
    for cid in raw_cited:
        if not cid:
            continue
        if cid in known_source_ids:
            all_cited.add(cid)
        elif cid in chunk_to_source:
            all_cited.add(chunk_to_source[cid])
        else:
            unknown_ids.add(cid)

    if unknown_ids:
        db_rows = _sync_fetch_source_rows(
            sorted(unknown_ids),
            "source_id, title, canonical_url, tier, authority_tier, doc_type, source_perspective",
        )
        for row in db_rows:
            sid = row.get("source_id")
            if sid:
                prefetched_by_id[sid] = row
                all_cited.add(sid)
        _dropped_ids = sorted(unknown_ids - set(prefetched_by_id))
    if _dropped_ids:
        import logging

        logging.getLogger(__name__).info(
            "collect_cited_sources: dropped %d unrecognised citation IDs: %s",
            len(_dropped_ids),
            _dropped_ids[:5],
        )

    # Render from prefetched rows or empty
    citation_details = []
    if _prefetched_rows is not None or prefetched_by_id:
        cited_set = all_cited
        citation_details = [
            {
                "source_id": r["source_id"],
                "title": r.get("title", ""),
                "url": r.get("canonical_url", ""),
                "tier": r.get("tier", ""),
                "source_perspective": r.get("source_perspective") or "unknown",
                "authority_tier": r.get("authority_tier"),
                "doc_type": r.get("doc_type"),
            }
            for r in prefetched_by_id.values()
            if r["source_id"] in cited_set
        ]

    db_ids = {cd["source_id"] for cd in citation_details}
    for s in pack.sources:
        if s.source_id in all_cited and s.source_id not in db_ids:
            citation_details.append(
                {
                    "source_id": s.source_id,
                    "title": s.title,
                    "url": s.canonical_url,
                    "tier": s.tier,
                    "source_perspective": s.source_perspective,
                    "authority_tier": (
                        int(s.authority_sub_tier[0])
                        if getattr(s, "authority_sub_tier", None)
                        and str(s.authority_sub_tier)[0].isdigit()
                        else None
                    ),
                    "doc_type": getattr(s, "policy_expression_type", None),
                }
            )

    return all_cited, citation_details
