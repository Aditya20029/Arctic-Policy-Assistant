"""
Retrieve government agency objectives from the objectives_fts table.
"""

import logging
import os
import re
from dataclasses import dataclass
from typing import List, Dict, Any

from app.query_expansion import expand_query as _expand_query, STOP_WORDS as _STOP_WORDS
from app.text_utils import sanitize_text

log = logging.getLogger(__name__)


_FTS_STRIP = re.compile(r"[^\w\s]", re.UNICODE)
_FOCUSED_OBJECTIVE_PATTERNS: tuple[tuple[str, re.Pattern], ...] = (
    (
        "fisheries protection zone",
        re.compile(r"\bfisheries protection zone\b|\bfpz\b", re.IGNORECASE),
    ),
    (
        "svalbard treaty",
        re.compile(r"\bsvalbard treaty\b|\bspitsbergen treaty\b", re.IGNORECASE),
    ),
    ("svalbard", re.compile(r"\bsvalbard\b|\bspitsbergen\b", re.IGNORECASE)),
    (
        "fisheries quota vessel",
        re.compile(
            r"\b(fisheries|fishing|quota|quotas|catch|vessel|trawler)\b", re.IGNORECASE
        ),
    ),
    (
        "detention boarding inspection",
        re.compile(
            r"\b(detain(?:s|ed)?|detention|arrest|board(?:ing|ed)?|inspect(?:ion|ed)?)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "jurisdiction enforcement coast guard",
        re.compile(
            r"\b(jurisdiction|authority|enforcement|coast guard)\b", re.IGNORECASE
        ),
    ),
    (
        "consular diplomatic flag state",
        re.compile(r"\b(consular|diplomatic|flag state)\b", re.IGNORECASE),
    ),
    ("spain spanish", re.compile(r"\b(spain|spanish)\b", re.IGNORECASE)),
)

# ── Objective quality filters ──────────────────────────────────────────
_URL_RE = re.compile(r"https?://|www\.", re.IGNORECASE)
_CITATION_FRAG_RE = re.compile(
    r"^\d+\.\s|^Abstract\b|^\*\s|^Figure\s\d|^Table\s\d|"
    r"^Vol\.\s|^pp\.\s|^\[\d+\]|^ISBN\b|^DOI\b|^See[,\s]|"
    r"^Source:|^Note:|^Ibid",
    re.IGNORECASE,
)
_AUTHOR_BIO_RE = re.compile(
    r"\*\s*(?:Research|Senior|Associate|Assistant|Professor|Fellow|PhD|Dr\.)|"
    r"(?:Research Fellow|Senior Researcher|PhD[- ]candidate|University of)\b|"
    r"\bDepartment of\b.*\bUniversity\b",
    re.IGNORECASE,
)
_INLINE_CITATION_RE = re.compile(
    r'["\u201c\u201d].*?["\u201c\u201d]\s*,?\s*'
    r"(?:Foreign Policy|The Economist|Reuters|Associated Press|BBC|"
    r"The Guardian|Washington Post|New York Times|Wall Street Journal|"
    r"Nature|Science|SIPRI|IISS|RAND|Brookings|CSIS|Carnegie|"
    r"Arctic Institute|Journal of|International Security|"
    r"Foreign Affairs|Strategic Studies|Maritime Policy|"
    r"Ocean Development|Law of the Sea|Polar Record|"
    r"Global Policy|International Affairs|World Politics)\b",
    re.IGNORECASE,
)
_MULTI_CITATION_RE = re.compile(
    r'["\u201c\u201d].{10,120}["\u201c\u201d].{0,60};'
    r".{5,150}"
    r'["\u201c\u201d].{10,120}["\u201c\u201d]',
    re.IGNORECASE,
)
_ANALYTICAL_PROSE_RE = re.compile(
    r"^(?:However|Moreover|Furthermore|Nevertheless|Conversely|"
    r"In contrast|On the other hand|Clearly|Notably|Importantly|"
    r"It is (?:important|worth|notable|clear)|"
    r"The (?:question|issue|problem|challenge|debate|disagreement|"
    r"implication|significance) (?:of|is|remains)|"
    r"This (?:suggests|implies|indicates|raises|highlights|underscores)|"
    r"While (?:the|some|many|most|this)|"
    r"Some (?:commentators|analysts|observers|experts|scholars)|"
    r"(?:Russian|Chinese|American|Norwegian) (?:fears|concerns|worries) have|"
    r"Implications for |"
    r"Against the backdrop of)\b",
    re.IGNORECASE,
)
# Commentary/narrative fragments that describe disputes or observations
# but are NOT actionable policy objectives. These slip past _ANALYTICAL_PROSE_RE
# because they contain policy verbs ("claim", "argue") but are really
# descriptive statements about what actors believe, not what they intend to do.
_COMMENTARY_FRAGMENT_RE = re.compile(
    r"^(?:"
    # "X argues/claims/maintains/contends that..." patterns
    r"(?:Most|Many|Some|Several|Other|All)\s+(?:treaty partners?|countries|states?|parties?|nations?|experts?|scholars?|commentators?)\s+(?:claim|argue|maintain|contend|assert|believe|suggest|note|say|stated|have claimed|have argued)"
    r"|(?:Norway|Russia|US|China|Denmark|Canada|Sweden|Finland|Iceland)\s+(?:argues?|claims?|maintains?|contends?|asserts?|views?)\s+that"
    # "A White Paper/report/study says..." patterns
    r"|A\s+(?:Norwegian|Russian|American|recent|new)\s+(?:White Paper|report|study|analysis|paper|review|assessment)\s+(?:from|of|on|by|says|states|notes|finds)"
    # "We have read/heard/seen about..." patterns
    r"|We\s+have\s+(?:read|heard|seen|learned|noted)\s+about"
    # "Echoing these fears/concerns..." patterns
    r"|Echoing\s+(?:these|those|such|similar)\s+(?:fears|concerns|worries|views)"
    # "It is often described as..." patterns
    r"|It\s+is\s+(?:often|sometimes|frequently|commonly|widely|generally)\s+(?:described|considered|regarded|seen|viewed|characterized)"
    # Historical observation patterns
    r"|(?:Historically|Traditionally|In the past|For decades|Since)\s*,?\s+(?:the|this|these|there)"
    # "X has/have been Y" passive observation patterns
    r"|There\s+(?:has been|have been|is|are|was|were)\s+(?:a |an |much |considerable |significant |growing )?(?:debate|dispute|disagreement|controversy|discussion|tension|concern)"
    r")",
    re.IGNORECASE,
)
_ARTICLE_TITLE_RE = re.compile(
    r"^(?:Dire Straits|Options and Challenges|Abstract\s|"
    r".*?\bAbstract\b\s+(?:Against|This|In|The)|"
    r".{10,80}:\s*$)",
    re.IGNORECASE,
)
_TRAILING_PAGENUM_RE = re.compile(
    r"(?:\d{1,4})\.\s*$|pp?\.\s*\d+",
    re.IGNORECASE,
)

_POLICY_VERBS = (
    "shall",
    "should",
    "will",
    "must",
    "ensure",
    "maintain",
    "protect",
    "promote",
    "strengthen",
    "develop",
    "establish",
    "support",
    "enhance",
    "cooperat",
    "regulat",
    "enforce",
    "implement",
    "pursue",
    "commit",
    "recogniz",
    "respect",
    "conduct",
    "manage",
    "prevent",
    "respond",
    "monitor",
    "require",
    "assert",
    "claim",
    "exercise",
    "reserve",
    "negotiate",
    "ratif",
    "deploy",
    "operate",
    "construct",
    "build",
    "increase",
    "expand",
    "restrict",
    "prohibit",
    "deter",
    "defend",
    "engage",
    "participat",
    "address",
    "priorit",
    "seek",
    "aim",
    "adopt",
    "apply",
    "contribut",
    "facilitat",
    "safeguard",
    "is committed",
    "has established",
    "has increased",
    "has opened",
)


def _is_low_quality_objective(text: str) -> bool:
    """Return True if objective_text is junk (not a real policy statement).

    Filters: length bounds, URLs, layout artifacts, citation fragments,
    author bios, inline citations, multi-citation blocks, analytical prose,
    article titles/headers, ultra-vague short text, trailing page numbers,
    and absence of policy verbs.
    """
    stripped = text.strip()
    if len(stripped) < 30 or len(stripped) > 800:
        return True
    if _URL_RE.search(stripped):
        return True
    if re.search(r"PHOTO:\s*[A-Z]|FIGURE\s*\d|IMAGE:\s*|CREDIT:\s*", stripped):
        return True
    if _CITATION_FRAG_RE.match(stripped):
        return True
    if _AUTHOR_BIO_RE.search(stripped):
        return True
    if _INLINE_CITATION_RE.search(stripped):
        return True
    if _MULTI_CITATION_RE.search(stripped):
        return True
    if _ANALYTICAL_PROSE_RE.match(stripped):
        return True
    if _COMMENTARY_FRAGMENT_RE.match(stripped):
        return True
    if _ARTICLE_TITLE_RE.match(stripped):
        return True
    if len(stripped) < 50 and not any(
        kw in stripped.lower()
        for kw in [
            "shall",
            "must",
            "will",
            "ensure",
            "protect",
            "maintain",
            "strengthen",
            "establish",
            "promote",
            "enforce",
            "restrict",
            "prohibit",
        ]
    ):
        return True
    if _TRAILING_PAGENUM_RE.search(stripped) and len(stripped) < 200:
        return True
    lower = stripped.lower()
    if not any(v in lower for v in _POLICY_VERBS):
        return True
    return False


# ── Cross-country contamination filter ──
_COUNTRY_POLICY_PHRASES = {
    "ROK": [
        r"\bROK\s+government\b",
        r"\bRepublic of Korea\b",
        r"\bSouth Korea(?:'s)?\s+(?:policy|government|strategy|objective)\b",
        r"\bROK\b(?=.*\bobjective)",
    ],
    "China": [
        r"\bChina(?:'s)?\s+(?:policy|government|strategy|objective)\b",
        r"\bPRC\s+government\b",
        r"\bBeijing(?:'s)?\s+(?:policy|strategy)\b",
        r"\bChinese\s+(?:Arctic|polar|maritime)\s+(?:policy|strategy)\b",
    ],
    "Japan": [
        r"\bJapan(?:'s)?\s+(?:policy|government|strategy|objective)\b",
        r"\bTokyo(?:'s)?\s+(?:policy|strategy)\b",
    ],
    "India": [
        r"\bIndia(?:'s)?\s+(?:policy|government|strategy|objective)\b",
        r"\bNew Delhi(?:'s)?\s+(?:policy|strategy)\b",
    ],
    "EU": [
        r"\bEuropean Union(?:'s)?\s+(?:policy|strategy|objective)\b",
        r"\bEU(?:'s)?\s+Arctic\s+(?:policy|strategy)\b",
    ],
}

_CONTAMINATION_RES: list[tuple[str, re.Pattern]] = []
for _foreign, _patterns in _COUNTRY_POLICY_PHRASES.items():
    for _p in _patterns:
        _CONTAMINATION_RES.append((_foreign, re.compile(_p, re.IGNORECASE)))


def _is_contaminated_objective(country: str, text: str) -> bool:
    """Check if an objective assigned to *country* is actually about a different country."""
    for foreign_label, pattern in _CONTAMINATION_RES:
        if foreign_label.lower() != country.lower() and pattern.search(text):
            return True
    return False


# Query expansion dictionary for domain-specific terms
_QUERY_EXPANSIONS = {
    # Indigenous terms - enhanced for better Sámediggi matching
    "indigenous": [
        "indigenous",
        "Sami",
        "Sámi",
        "Samediggi",
        "Sámediggi",
        "reindeer",
        "herding",
        "consultation",
        "self-determination",
        "traditional",
        "lands",
        "rights",
        "peoples",
        "protection",
    ],
    "sami": [
        "Sami",
        "Sámi",
        "Samediggi",
        "Sámediggi",
        "indigenous",
        "reindeer",
        "herding",
        "traditional",
        "rights",
        "peoples",
        "parliament",
    ],
    "sámi": [
        "Sami",
        "Sámi",
        "Samediggi",
        "Sámediggi",
        "indigenous",
        "reindeer",
        "herding",
        "traditional",
        "rights",
        "peoples",
        "parliament",
    ],
    "samediggi": [
        "Samediggi",
        "Sámediggi",
        "Sami",
        "Sámi",
        "parliament",
        "indigenous",
        "consultation",
        "rights",
        "reindeer",
        "herding",
        "peoples",
        "traditional",
    ],
    "sámediggi": [
        "Samediggi",
        "Sámediggi",
        "Sami",
        "Sámi",
        "parliament",
        "indigenous",
        "consultation",
        "rights",
        "reindeer",
        "herding",
        "peoples",
        "traditional",
    ],
    "consultation": [
        "consultation",
        "indigenous",
        "Sami",
        "Sámi",
        "Samediggi",
        "community",
        "engagement",
        "participation",
        "rights",
        "peoples",
        "involvement",
        "dialogue",
    ],
    "community": [
        "community",
        "local",
        "indigenous",
        "Sami",
        "peoples",
        "consultation",
        "participation",
        "engagement",
        "rights",
    ],
    "delay": ["delay", "postpone", "consultation", "review", "reconsider", "pause"],
    "formal": ["formal", "official", "consultation", "procedure", "process", "rights"],
    "training": [
        "training",
        "military",
        "exercise",
        "deployment",
        "base",
        "access",
        "rotational",
    ],
    "access": ["access", "rights", "permission", "entry", "use", "territory"],
    # Enforcement terms
    "enforcement": [
        "enforcement",
        "patrol",
        "inspection",
        "detention",
        "arrest",
        "prosecution",
        "investigation",
    ],
    "sanctions": [
        "sanctions",
        "enforcement",
        "penalties",
        "compliance",
        "violations",
        "evasion",
        "Treasury",
        "OFAC",
    ],
    "detention": [
        "detention",
        "arrest",
        "enforcement",
        "Coast Guard",
        "police",
        "patrol",
        "inspection",
    ],
    # Security terms
    "sabotage": [
        "sabotage",
        "attack",
        "security",
        "infrastructure",
        "critical",
        "investigation",
        "threat",
        "DHS",
    ],
    "espionage": [
        "espionage",
        "intelligence",
        "surveillance",
        "security",
        "threat",
        "investigation",
    ],
    "interference": [
        "interference",
        "jamming",
        "disruption",
        "GPS",
        "GNSS",
        "navigation",
        "security",
        "DHS",
    ],
    # Maritime/shipping
    "vessel": [
        "vessel",
        "ship",
        "maritime",
        "shipping",
        "Coast Guard",
        "patrol",
        "inspection",
        "navigation",
    ],
    "shipping": [
        "shipping",
        "maritime",
        "vessel",
        "commercial",
        "operator",
        "transit",
        "Commerce",
    ],
    "fishing": [
        "fishing",
        "fisheries",
        "vessel",
        "quota",
        "stock",
        "enforcement",
        "patrol",
    ],
    # Legal/Justice
    "investigation": [
        "investigation",
        "enforcement",
        "police",
        "prosecution",
        "Justice",
        "legal",
        "authority",
    ],
    "legal": [
        "legal",
        "Justice",
        "law",
        "enforcement",
        "prosecution",
        "authority",
        "court",
    ],
}

# Agency-specific keywords for boosting
_AGENCY_KEYWORDS = {
    "DHS": [
        "homeland",
        "security",
        "critical",
        "infrastructure",
        "border",
        "aviation",
        "maritime",
        "cybersecurity",
        "TSA",
    ],
    "Treasury": [
        "sanctions",
        "financial",
        "enforcement",
        "OFAC",
        "money",
        "laundering",
        "evasion",
    ],
    "Commerce": [
        "shipping",
        "operator",
        "commercial",
        "trade",
        "economic",
        "burden",
        "impact",
        "industry",
    ],
    "Sámediggi": [
        "Sami",
        "Sámi",
        "Samediggi",
        "Sámediggi",
        "indigenous",
        "reindeer",
        "herding",
        "consultation",
        "traditional",
        "lands",
        "rights",
        "peoples",
        "protection",
        "parliament",
    ],
    "Ministry of Justice": [
        "legal",
        "enforcement",
        "investigation",
        "police",
        "prosecution",
        "law",
    ],
    "Norwegian Coast Guard": [
        "maritime",
        "patrol",
        "vessel",
        "inspection",
        "fisheries",
        "enforcement",
    ],
    "Coast Guard": ["maritime", "patrol", "vessel", "inspection", "SAR", "enforcement"],
}


@dataclass
class Objective:
    objective_id: str
    country: str
    agency: str
    objective_text: str
    source_id: str
    chunk_id: str
    location: str


def _expand_query_terms(query: str) -> List[str]:
    """Expand query with domain-specific synonyms and related terms."""
    clean = _FTS_STRIP.sub(" ", query)
    tokens = [t for t in clean.split() if t.lower() not in _STOP_WORDS and len(t) > 1]

    expanded_tokens = set(tokens)
    for token in tokens:
        token_lower = token.lower()
        if token_lower in _QUERY_EXPANSIONS:
            expanded_tokens.update(_QUERY_EXPANSIONS[token_lower])

    return list(expanded_tokens)


def _detect_agencies(query: str) -> List[str]:
    """Detect if specific agencies are mentioned in the query."""
    query_lower = query.lower()
    detected = []

    for agency, keywords in _AGENCY_KEYWORDS.items():
        if agency.lower() in query_lower:
            detected.append(agency)
        elif any(kw.lower() in query_lower for kw in keywords):
            detected.append(agency)

    return detected


def _build_boosted_fts_query(query: str) -> str:
    """Build FTS5 query with term boosting for agencies and expanded terms."""
    expanded_tokens = _expand_query_terms(query)
    detected_agencies = _detect_agencies(query)

    if not expanded_tokens:
        return "policy"

    # Build base query with OR for all expanded terms
    base_terms = []

    # Add agency-specific boosting
    for agency in detected_agencies:
        if agency in _AGENCY_KEYWORDS:
            for keyword in _AGENCY_KEYWORDS[agency]:
                # Use FTS5 column weight syntax to boost agency terms
                base_terms.append(keyword)

    # Add all expanded terms
    base_terms.extend(expanded_tokens)

    # Remove duplicates while preserving order
    seen = set()
    unique_terms = []
    for term in base_terms:
        if term.lower() not in seen:
            seen.add(term.lower())
            unique_terms.append(term)

    # Build FTS query with OR logic
    # Quote each term with double-quotes to prevent FTS5 from interpreting them as column names
    # (e.g. "determination" was being parsed as a column reference)
    quoted = [f'"{t}"' for t in unique_terms[:30]]
    return " OR ".join(quoted)


def _condense_objective_query(query: str) -> str:
    """Condense long scenario text into the highest-signal objective terms.

    Objective retrieval performs best when the query emphasizes the legal and
    operational hooks, not every narrative clause from the scenario summary.
    """
    focused_terms: list[str] = []
    for phrase, pattern in _FOCUSED_OBJECTIVE_PATTERNS:
        if pattern.search(query):
            focused_terms.append(phrase)

    if not focused_terms:
        return query

    return " ".join(dict.fromkeys(focused_terms))


def _score_objective_against_query(
    objective_text: str,
    agency: str,
    focused_query: str,
) -> int:
    """Score whether a retrieved objective matches the scenario's tight focus."""
    haystack = f"{agency} {objective_text}"
    haystack_lower = haystack.lower()
    query_lower = focused_query.lower()
    score = 0

    for _, pattern in _FOCUSED_OBJECTIVE_PATTERNS:
        if pattern.search(focused_query) and pattern.search(haystack):
            score += 3

    if (
        "coast guard" in haystack_lower
        and "jurisdiction enforcement coast guard" in query_lower
    ):
        score += 3
    if "fisher" in haystack_lower and "fisheries quota vessel" in query_lower:
        score += 3
    if (
        "detain" in haystack_lower
        or "board" in haystack_lower
        or "inspect" in haystack_lower
    ) and ("detention boarding inspection" in query_lower):
        score += 2

    # Down-rank objective families that are often topically adjacent but not
    # central to a narrow vessel-enforcement scenario unless the query asks for them.
    if "consular diplomatic flag state" not in query_lower and (
        "consular" in haystack_lower or "diplomatic" in haystack_lower
    ):
        score -= 1
    if (
        "sami" not in query_lower
        and "sámi" not in query_lower
        and (
            "sámi" in haystack_lower
            or "sami" in haystack_lower
            or "sámediggi" in haystack_lower
            or "samediggi" in haystack_lower
            or "reindeer" in haystack_lower
            or "indigenous" in haystack_lower
        )
    ):
        score -= 5
    if "barents" not in query_lower and "barents" in haystack_lower:
        score -= 2

    return score


def _targeted_objective_probe(
    con,
    focused_query: str,
    countries: List[str] | None,
    limit: int,
) -> list[Any]:
    """Supplement hybrid retrieval with a narrow SQL probe for concrete legal scenarios."""
    query_lower = focused_query.lower()

    geo_terms: list[str] = []
    op_terms: list[str] = []
    if "svalbard" in query_lower or "spitsbergen" in query_lower:
        geo_terms.extend(["svalbard", "spitsbergen"])
    if "fisheries protection zone" in query_lower or "fpz" in query_lower:
        geo_terms.extend(["fisheries protection zone", "fpz"])

    if "fisheries quota vessel" in query_lower:
        op_terms.extend(["fisher", "quota", "vessel", "trawler"])
    if "detention boarding inspection" in query_lower:
        op_terms.extend(["detention", "detain", "board", "inspect", "arrest"])
    if "jurisdiction enforcement coast guard" in query_lower:
        op_terms.extend(["jurisdiction", "enforce", "coast guard"])
    if "svalbard treaty" in query_lower:
        op_terms.append("svalbard treaty")

    if not geo_terms and not op_terms:
        return []

    params: list[str | int] = []
    where_parts: list[str] = []
    if countries:
        placeholders = ",".join("?" for _ in countries)
        where_parts.append(f"o.country IN ({placeholders})")
        params.extend(c.strip() for c in countries)

    if geo_terms:
        geo_clause = []
        for term in dict.fromkeys(geo_terms):
            geo_clause.append("lower(o.objective_text) LIKE ?")
            params.append(f"%{term}%")
            geo_clause.append("lower(coalesce(o.location, '')) LIKE ?")
            params.append(f"%{term}%")
        where_parts.append("(" + " OR ".join(geo_clause) + ")")

    if op_terms:
        op_clause = []
        for term in dict.fromkeys(op_terms):
            op_clause.append("lower(o.objective_text) LIKE ?")
            params.append(f"%{term}%")
            op_clause.append("lower(o.agency) LIKE ?")
            params.append(f"%{term}%")
        where_parts.append("(" + " OR ".join(op_clause) + ")")

    sql = """
        SELECT o.objective_id, o.country, o.agency, o.objective_text,
               o.source_id, o.chunk_id, o.location
        FROM objectives o
        WHERE {where_clause}
        LIMIT ?
    """.format(where_clause=" AND ".join(where_parts) if where_parts else "1=1")
    params.append(limit)
    return con.execute(sql, params).fetchall()


def _objective_vector_search(
    con, query: str, countries: List[str] | None, k: int
) -> Dict[str, float]:
    """Semantic vector search over objective_embeddings. Returns {objective_id: score}."""
    import struct
    import numpy as np

    try:
        _emb_row = con.execute("SELECT COUNT(*) FROM objective_embeddings").fetchone()
        emb_count = _emb_row[0] if _emb_row else 0
        if emb_count == 0:
            return {}
    except Exception:
        return {}

    # Get query embedding (reuse the chunk embedding function)
    from app.retrievers.embedding import _get_query_embedding

    q_emb = _get_query_embedding(query)
    if q_emb is None:
        return {}

    # Normalize query
    norm = np.linalg.norm(q_emb)
    if norm > 0:
        q_emb = q_emb / norm

    # Fetch objective embeddings (with optional country filter)
    saved_factory = con.row_factory
    try:
        con.row_factory = None
        if countries:
            placeholders = ",".join("?" for _ in countries)
            rows = con.execute(
                f"""SELECT oe.objective_id, oe.embedding
                    FROM objective_embeddings oe
                    JOIN objectives o ON o.objective_id = oe.objective_id
                    WHERE o.country IN ({placeholders})""",
                [c.strip() for c in countries],
            ).fetchall()
        else:
            rows = con.execute(
                "SELECT objective_id, embedding FROM objective_embeddings"
            ).fetchall()
    finally:
        con.row_factory = saved_factory

    if not rows:
        return {}

    # Compute cosine similarities
    scores = {}
    for oid, blob in rows:
        n = len(blob) // 4
        arr = np.array(struct.unpack(f"{n}f", blob), dtype=np.float32)
        arr_norm = np.linalg.norm(arr)
        if arr_norm > 0:
            arr = arr / arr_norm
        sim = float(np.dot(q_emb, arr))
        _MIN_OBJ_SIM = float(os.getenv("OBJ_VECTOR_MIN_SIM", "0.25"))
        if sim > _MIN_OBJ_SIM:
            scores[oid] = sim

    return scores


def retrieve_objectives(
    db_path: str,
    query: str,
    countries: List[str] | None = None,
    k: int = 20,
) -> List[Objective]:
    """
    Hybrid FTS5 + vector retrieval for objectives.
    Uses BM25 for keyword matching and embeddings for semantic matching,
    merged via Reciprocal Rank Fusion (RRF) for robust ranking.
    """
    if not os.path.exists(db_path):
        return []

    focused_query = _condense_objective_query(query)
    expanded = _expand_query(focused_query)
    fts_query = _build_boosted_fts_query(expanded)
    log.debug(
        "retrieve_objectives: fts_query_len=%d, countries=%s, focused=%s",
        len(fts_query),
        countries,
        focused_query != query,
    )

    fetch_k = min(k * 3, 60)

    try:
        from app.db_pool import get_connection

        con = get_connection(db_path)

        # ── BM25 retrieval ──
        if countries:
            placeholders = ",".join("?" for _ in countries)
            fts_rows = con.execute(
                f"""
                SELECT o.objective_id, o.country, o.agency, o.objective_text,
                       o.source_id, o.chunk_id, o.location
                FROM objectives_fts f
                JOIN objectives o ON o.rowid = f.rowid
                WHERE objectives_fts MATCH ?
                  AND o.country IN ({placeholders})
                ORDER BY bm25(objectives_fts)
                LIMIT ?
                """,
                (fts_query, *[c.strip() for c in countries], fetch_k),
            ).fetchall()
        else:
            fts_rows = con.execute(
                """
                SELECT o.objective_id, o.country, o.agency, o.objective_text,
                       o.source_id, o.chunk_id, o.location
                FROM objectives_fts f
                JOIN objectives o ON o.rowid = f.rowid
                WHERE objectives_fts MATCH ?
                ORDER BY bm25(objectives_fts)
                LIMIT ?
                """,
                (fts_query, fetch_k),
            ).fetchall()

        # ── Vector retrieval ──
        vec_scores = _objective_vector_search(con, focused_query, countries, fetch_k)

        # ── Reciprocal Rank Fusion (RRF) ──
        from app.config import RRF_K

        rrf_scores: Dict[str, float] = {}
        obj_data: Dict[str, Any] = {}

        # BM25 ranked list
        for rank, r in enumerate(fts_rows):
            oid = r["objective_id"]
            rrf_scores[oid] = rrf_scores.get(oid, 0) + 1.0 / (RRF_K + rank + 1)
            obj_data[oid] = r

        # Vector ranked list
        vec_sorted = sorted(vec_scores.items(), key=lambda x: -x[1])
        for rank, (oid, _) in enumerate(vec_sorted[:fetch_k]):
            rrf_scores[oid] = rrf_scores.get(oid, 0) + 1.0 / (RRF_K + rank + 1)

        # Fetch any vector-only objectives not already in obj_data
        vec_only_ids = [oid for oid in rrf_scores if oid not in obj_data]
        if vec_only_ids:
            ph = ",".join("?" for _ in vec_only_ids)
            extra_rows = con.execute(
                f"""SELECT objective_id, country, agency, objective_text,
                           source_id, chunk_id, location
                    FROM objectives WHERE objective_id IN ({ph})""",
                vec_only_ids,
            ).fetchall()
            for r in extra_rows:
                obj_data[r["objective_id"]] = r

        probe_rows = _targeted_objective_probe(con, focused_query, countries, fetch_k)
        for rank, r in enumerate(probe_rows):
            oid = r["objective_id"]
            obj_data[oid] = r
            rrf_scores[oid] = rrf_scores.get(oid, 0.0) + 0.20 + 0.01 / (rank + 1)

        # Sort by RRF score and take top-k
        ranked = sorted(rrf_scores.items(), key=lambda x: -x[1])[:k]

        vec_only_count = sum(
            1 for oid, _ in ranked if oid not in {r["objective_id"] for r in fts_rows}
        )
        log.info(
            "retrieve_objectives: fts=%d vec=%d rrf_merged=%d vec_only=%d",
            len(fts_rows),
            len(vec_scores),
            len(ranked),
            vec_only_count,
        )
        if probe_rows:
            log.info("retrieve_objectives: targeted_probe=%d", len(probe_rows))

    except Exception as e:
        log.error(
            "retrieve_objectives failed: %s | fts_query_len=%d", e, len(fts_query)
        )
        return []

    results = []
    _low_quality = 0
    _contaminated = 0
    for original_rank, (oid, score) in enumerate(ranked):
        r = obj_data.get(oid)
        if not r:
            continue
        text = sanitize_text(r["objective_text"])
        country = r["country"]
        if _is_low_quality_objective(text):
            _low_quality += 1
            continue
        if _is_contaminated_objective(country, text):
            _contaminated += 1
            continue
        results.append(
            (
                _score_objective_against_query(text, r["agency"], focused_query),
                original_rank,
                Objective(
                    objective_id=r["objective_id"],
                    country=country,
                    agency=r["agency"],
                    objective_text=text,
                    source_id=r["source_id"],
                    chunk_id=r["chunk_id"],
                    location=r["location"] or "",
                ),
            )
        )
    if _low_quality or _contaminated:
        log.info(
            "retrieve_objectives: filtered %d low-quality, %d contaminated",
            _low_quality,
            _contaminated,
        )
    results.sort(key=lambda item: (-item[0], item[1]))
    return [obj for _, _, obj in results]


def retrieve_objectives_by_country(
    db_path: str,
    country: str,
    k: int = 50,
) -> List[Objective]:
    """Retrieve all objectives for a given country."""
    if not os.path.exists(db_path):
        return []

    try:
        from app.db_pool import get_connection

        con = get_connection(db_path)
        rows = con.execute(
            "SELECT objective_id, country, agency, objective_text, source_id, chunk_id, location FROM objectives WHERE country = ? LIMIT ?",
            (country, k),
        ).fetchall()
    except Exception:
        return []

    results = []
    _low_quality = 0
    _contaminated = 0
    for r in rows:
        text = sanitize_text(r["objective_text"])
        c = r["country"]
        if _is_low_quality_objective(text):
            _low_quality += 1
            continue
        if _is_contaminated_objective(c, text):
            _contaminated += 1
            continue
        results.append(
            Objective(
                objective_id=r["objective_id"],
                country=c,
                agency=r["agency"],
                objective_text=text,
                source_id=r["source_id"],
                chunk_id=r["chunk_id"],
                location=r["location"] or "",
            )
        )
    if _low_quality or _contaminated:
        log.info(
            "retrieve_objectives_by_country(%s): filtered %d low-quality, %d contaminated",
            country,
            _low_quality,
            _contaminated,
        )
    return results
