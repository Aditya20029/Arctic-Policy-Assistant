"""
Shared query expansion utilities for Arctic policy retrieval.

Single source of truth for stop words, thesaurus, country aliases,
IDF-weighted token selection, and FTS5 query sanitization.
Used by both curated_sqlite.py and objectives_sqlite.py.
"""

import json
import logging
import math
import os
import re
import sqlite3

log = logging.getLogger(__name__)

# FTS5 special chars that break MATCH syntax
_FTS_STRIP = re.compile(r"[^\w\s]", re.UNICODE)

STOP_WORDS = {
    "a",
    "an",
    "the",
    "is",
    "are",
    "was",
    "were",
    "be",
    "been",
    "being",
    "have",
    "has",
    "had",
    "do",
    "does",
    "did",
    "will",
    "would",
    "could",
    "should",
    "may",
    "might",
    "shall",
    "can",
    "need",
    "dare",
    "ought",
    "used",
    "to",
    "of",
    "in",
    "for",
    "on",
    "with",
    "at",
    "by",
    "from",
    "as",
    "into",
    "through",
    "during",
    "before",
    "after",
    "above",
    "below",
    "between",
    "out",
    "off",
    "over",
    "under",
    "again",
    "further",
    "then",
    "once",
    "here",
    "there",
    "when",
    "where",
    "why",
    "how",
    "all",
    "each",
    "every",
    "both",
    "few",
    "more",
    "most",
    "other",
    "some",
    "such",
    "no",
    "not",
    "only",
    "own",
    "same",
    "so",
    "than",
    "too",
    "very",
    "just",
    "because",
    "but",
    "and",
    "or",
    "if",
    "while",
    "about",
    "what",
    "which",
    "who",
    "whom",
    "this",
    "that",
    "these",
    "those",
    "am",
    "it",
    "its",
    "say",
    "says",
    "said",
    "tell",
    "tells",
    "told",
}

# Arctic-domain thesaurus: bidirectional synonym/abbreviation expansion
THESAURUS: dict[str, list[str]] = {
    # ── Routes & passages ──
    "nsr": ["northern sea route"],
    "northern sea route": ["nsr", "northeast passage"],
    "northeast passage": ["northern sea route", "nsr"],
    "nwp": ["northwest passage"],
    "northwest passage": ["nwp"],
    # ── Military / navigation ──
    "fonop": ["freedom of navigation", "freedom of navigation operation"],
    "freedom of navigation": ["fonop"],
    "northern fleet": ["russian arctic military", "kola fleet"],
    "kola fleet": ["northern fleet"],
    "a2ad": ["anti-access area denial", "bastion defense"],
    "anti-access area denial": ["a2ad"],
    "giuk": ["greenland iceland uk gap"],
    "giuk gap": ["giuk"],
    # ── Legal frameworks ──
    "unclos": ["united nations convention on the law of the sea", "law of the sea"],
    "law of the sea": ["unclos"],
    "article 234": ["ice-covered areas", "arctic shipping regulation"],
    "ice-covered areas": ["article 234", "unclos"],
    "article 76": ["continental shelf", "clcs"],
    "eez": ["exclusive economic zone"],
    "exclusive economic zone": ["eez"],
    "innocent passage": ["right of innocent passage"],
    # ── Treaties & agreements ──
    "spitsbergen": ["svalbard", "spitsbergen treaty"],
    "svalbard": ["spitsbergen"],
    "svalbard treaty": ["spitsbergen treaty"],
    "spitsbergen treaty": ["svalbard treaty"],
    "bbnj": ["biodiversity beyond national jurisdiction", "high seas treaty"],
    "biodiversity beyond national jurisdiction": ["bbnj"],
    # ── Organizations ──
    "imo": ["international maritime organization"],
    "nato": ["north atlantic treaty organization"],
    "norad": ["north american aerospace defense"],
    "icc": ["inuit circumpolar council"],
    "inuit circumpolar council": ["icc"],
    "isa": ["international seabed authority"],
    "international seabed authority": ["isa"],
    # ── Shipping & maritime ──
    "polar code": ["international code for ships operating in polar waters"],
    "hfo": ["heavy fuel oil", "bunker fuel"],
    "heavy fuel oil": ["hfo"],
    "sar": ["search and rescue"],
    "sloc": ["sea line of communication", "sea lines of communication"],
    # ── Geopolitical features ──
    "continental shelf": ["article 76", "clcs"],
    "clcs": ["commission on the limits of the continental shelf", "continental shelf"],
    "lomonosov ridge": ["arctic continental shelf claim", "seabed claim"],
    "lomonosov": ["lomonosov ridge"],
    # ── Icebreakers & programs ──
    "icebreaker": ["ice breaker", "ice-breaker"],
    "polar security cutter": ["psc", "icebreaker program", "heavy icebreaker"],
    "psc": ["polar security cutter"],
    # ── Indigenous & rights ──
    "fpic": ["free prior and informed consent"],
    "free prior and informed consent": ["fpic"],
    "sovereignty": ["territorial claim", "sovereign rights"],
    # ── US Policy ──
    "nspd-66": [
        "national security presidential directive",
        "homeland security presidential directive",
        "arctic policy directive",
    ],
    "nspd 66": [
        "national security presidential directive",
        "homeland security presidential directive",
    ],
    "national security presidential directive": ["nspd-66", "nspd 66"],
    # ── Arctic Council ──
    "ottawa declaration": ["arctic council", "1996"],
    "arctic council": ["ottawa declaration"],
    # ── Environmental ──
    "black carbon": ["soot", "particulate emissions"],
    "permafrost": ["frozen ground", "permafrost thaw"],
    "nuclear waste": ["radioactive waste", "nuclear contamination"],
    "radioactive": ["nuclear waste", "nuclear contamination"],
    # ── Resources ──
    "rare earth": ["rare earth minerals", "critical minerals"],
    "critical minerals": ["rare earth"],
    "deep-sea mining": ["seabed mining", "deep sea mining"],
    "seabed mining": ["deep-sea mining", "deep sea mining"],
    # ── Climate ──
    "tipping point": ["tipping element", "climate threshold"],
    "methane": ["methane release", "methane emissions", "greenhouse gas"],
}

# Country name aliases (adjectival forms, abbreviations, common variants)
COUNTRY_ALIASES: dict[str, list[str]] = {
    "us": ["united states", "america", "american", "u.s."],
    "united states": ["us", "american", "u.s."],
    "russia": ["russian", "russian federation", "moscow"],
    "russian": ["russia", "russian federation"],
    "norway": ["norwegian", "oslo"],
    "norwegian": ["norway"],
    "canada": ["canadian", "ottawa"],
    "canadian": ["canada"],
    "denmark": ["danish", "greenland", "greenlandic", "kingdom of denmark"],
    "greenland": ["denmark", "danish"],
    "china": ["chinese", "prc", "beijing"],
    "chinese": ["china", "prc"],
    "sweden": ["swedish"],
    "finnish": ["finland"],
    "finland": ["finnish"],
    "iceland": ["icelandic"],
    "uk": ["united kingdom", "britain", "british"],
    "british": ["uk", "united kingdom"],
}


# ── Auto-thesaurus: load corpus-mined acronyms/aliases if available ──
_AUTO_THESAURUS_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "data",
    "auto_thesaurus.json",
)
_auto_thesaurus: dict[str, list[str]] = {}


def _load_auto_thesaurus() -> dict[str, list[str]]:
    """Load auto-mined thesaurus from data/auto_thesaurus.json, merging with
    the manual THESAURUS (manual wins on conflicts)."""
    global _auto_thesaurus
    if _auto_thesaurus:
        return _auto_thesaurus
    if not os.path.exists(_AUTO_THESAURUS_PATH):
        return {}
    try:
        with open(_AUTO_THESAURUS_PATH, "r") as f:
            raw = json.load(f)
        # Flatten: each key → list of term strings
        for key, entries in raw.items():
            key_lower = key.lower()
            if key_lower in THESAURUS:
                continue  # manual thesaurus takes precedence
            terms = []
            for e in entries:
                if isinstance(e, dict):
                    terms.append(e["term"])
                elif isinstance(e, str):
                    terms.append(e)
            if terms:
                _auto_thesaurus[key_lower] = terms
        log.info(
            "auto_thesaurus: loaded %d entries from %s",
            len(_auto_thesaurus),
            _AUTO_THESAURUS_PATH,
        )
    except Exception as exc:
        log.warning("auto_thesaurus: failed to load: %s", exc)
    return _auto_thesaurus


# ── IDF computation from fts5vocab ──

# Country tokens that should always be forced into BM25 queries
_COUNTRY_TOKENS = frozenset(
    {
        "russia",
        "russian",
        "norway",
        "norwegian",
        "canada",
        "canadian",
        "denmark",
        "danish",
        "greenland",
        "china",
        "chinese",
        "sweden",
        "swedish",
        "finland",
        "finnish",
        "iceland",
        "icelandic",
        "us",
        "united",
        "states",
        "american",
        "america",
        "uk",
        "britain",
        "british",
    }
)

# Instrument/legal tokens that should always be forced into BM25 queries
_INSTRUMENT_TOKENS = frozenset(
    {
        "unclos",
        "article",
        "section",
        "treaty",
        "convention",
        "eez",
        "polar",
        "code",
        "svalbard",
        "spitsbergen",
        "bbnj",
        "imo",
        "nsr",
        "nwp",
        "fonop",
        "clcs",
        "sar",
        "nato",
    }
)


def get_idf_scores(db_path: str, tokens: list[str]) -> dict[str, float]:
    """Compute IDF scores for tokens using the fts5vocab table.

    Uses BM25-style IDF: log((N - df + 0.5) / (df + 0.5) + 1)
    where N = total docs and df = document frequency of term.

    Falls back gracefully if chunks_vocab table doesn't exist.
    """
    if not tokens or not db_path:
        return {}
    try:
        con = sqlite3.connect(db_path)
        # Get total document count
        row = con.execute("SELECT COUNT(*) FROM chunks_fts").fetchone()
        N = row[0] if row else 0
        if N == 0:
            con.close()
            return {}
        # Get document frequency for each token
        lower_tokens = [t.lower() for t in tokens]
        placeholders = ",".join("?" * len(lower_tokens))
        rows = con.execute(
            f"SELECT term, doc FROM chunks_vocab WHERE term IN ({placeholders})",
            lower_tokens,
        ).fetchall()
        con.close()

        df_map = {r[0]: r[1] for r in rows}
        idf_scores = {}
        for t in tokens:
            tl = t.lower()
            df = df_map.get(tl, 0)
            # BM25 IDF: high for rare terms, low for common terms
            idf_scores[t] = math.log((N - df + 0.5) / (df + 0.5) + 1)
        return idf_scores
    except Exception as exc:
        log.debug("idf_scores: fts5vocab unavailable (%s), skipping IDF selection", exc)
        return {}


def idf_select_tokens(
    tokens: list[str],
    idf_scores: dict[str, float],
    top_k: int = 12,
    must_terms: int = 2,
    force_country: bool = True,
    force_instrument: bool = True,
) -> tuple[list[str], list[str]]:
    """Select the most discriminating tokens using IDF scores.

    Returns (must_tokens, should_tokens) where:
    - must_tokens: top IDF terms + forced anchors (country/instrument)
    - should_tokens: remaining selected terms for OR matching

    When IDF scores are empty, falls back to returning all tokens as should_tokens.
    """
    if not idf_scores:
        return [], tokens[:top_k]

    # Separate forced anchor tokens
    forced: list[str] = []
    regular: list[str] = []
    for t in tokens:
        tl = t.lower()
        if force_country and tl in _COUNTRY_TOKENS:
            forced.append(t)
        elif force_instrument and tl in _INSTRUMENT_TOKENS:
            forced.append(t)
        else:
            regular.append(t)

    # Sort regular tokens by IDF descending
    regular_sorted = sorted(regular, key=lambda t: idf_scores.get(t, 0), reverse=True)

    # Build must group: forced anchors + top IDF terms up to must_terms
    must = list(dict.fromkeys(forced))  # dedupe preserving order
    slots_for_idf_must = max(0, must_terms - len(must))
    if slots_for_idf_must > 0 and regular_sorted:
        must.extend(regular_sorted[:slots_for_idf_must])
        regular_sorted = regular_sorted[slots_for_idf_must:]

    # Build should group: remaining top IDF terms
    remaining_slots = max(0, top_k - len(must))
    should = regular_sorted[:remaining_slots]

    return must, should


# ── Phrase detection for legal/policy terms ──

# Legal instrument article references: "Article 234", "Art. 76", "Section 5"
_ARTICLE_RE = re.compile(
    r"\b((?:article|art\.?|section|sec\.?|paragraph|para\.?|rule|annex)\s+\d+(?:\s*\(\d+\))?)",
    re.IGNORECASE,
)

# Domain-specific multi-word phrases that should be matched as FTS5 phrases
_LEGAL_PHRASES = [
    "innocent passage",
    "transit passage",
    "freedom of navigation",
    "continental shelf",
    "exclusive economic zone",
    "northern sea route",
    "northwest passage",
    "law of the sea",
    "high seas",
    "territorial sea",
    "search and rescue",
    "polar code",
    "ice-covered waters",
    "extended continental shelf",
    "outer continental shelf",
    "freedom of the seas",
    "flag state",
    "port state",
    "marine scientific research",
    "marine protected area",
    "baselines",
    "archipelagic waters",
]
_LEGAL_PHRASE_RES = [
    (re.compile(r"\b" + re.escape(p) + r"\b", re.IGNORECASE), p) for p in _LEGAL_PHRASES
]


def _sanitize_fts_phrase(phrase: str) -> str:
    """Strip characters that could break FTS5 MATCH syntax from a phrase.

    Removes double quotes (would break phrase boundaries), parentheses
    (FTS5 grouping operators), and other FTS5 metacharacters (* ^ { }).
    Collapses whitespace.
    """
    # Strip FTS5 metacharacters
    cleaned = re.sub(r'["\(\)\*\^{}\[\]]', " ", phrase)
    # Collapse whitespace
    return " ".join(cleaned.split()).strip()


def extract_phrases(query: str) -> list[str]:
    """Extract legal/policy phrases from a query for FTS5 phrase matching.

    Detects:
    1. User-quoted phrases: "innocent passage"
    2. Article/section references: Article 234, Art. 76
    3. Known domain phrases: continental shelf, freedom of navigation, etc.

    All extracted phrases are sanitized to remove FTS5 metacharacters
    (quotes, parens, operators) before returning.

    Returns list of phrase strings (lowercased) suitable for FTS5 phrase queries.
    """
    phrases = []

    # 1. User-quoted phrases
    for m in re.finditer(r'"([^"]{3,60})"', query):
        phrase = _sanitize_fts_phrase(m.group(1).strip().lower())
        if len(phrase.split()) >= 2:
            phrases.append(phrase)

    # 2. Article/section references
    for m in _ARTICLE_RE.finditer(query):
        phrase = _sanitize_fts_phrase(m.group(1).strip().lower())
        if phrase:
            phrases.append(phrase)

    # 3. Known domain phrases (hardcoded, inherently safe)
    ql = query.lower()
    for pattern, phrase in _LEGAL_PHRASE_RES:
        if pattern.search(ql):
            phrases.append(phrase)

    # Deduplicate while preserving order
    seen = set()
    unique = []
    for p in phrases:
        if p not in seen:
            seen.add(p)
            unique.append(p)
    return unique


def build_idf_fts_query(
    must: list[str], should: list[str], phrases: list[str] | None = None
) -> str:
    """Build an FTS5 MATCH expression with MUST + SHOULD groups + phrase boosts.

    Output format: ("must1" AND "must2") AND ("should1" OR "should2" OR "phrase term" OR ...)
    Phrases are injected into the SHOULD group as FTS5 phrase queries to boost
    precision without reducing recall (they're OR'd, not AND'd).

    If no must terms, falls back to all OR.
    If no should terms, uses only must terms with AND.
    """
    if not must and not should and not phrases:
        return '"arctic"'

    must_expr = ""
    if must:
        must_expr = " AND ".join(f'"{t}"' for t in must)

    # Build SHOULD group: single-word terms + multi-word phrase boosts
    should_parts = [f'"{t}"' for t in (should or [])]
    for phrase in phrases or []:
        # Belt-and-suspenders: strip any remaining quotes/parens from phrases
        safe = phrase.replace('"', "").replace("(", "").replace(")", "")
        safe = safe.strip()
        if safe:
            should_parts.append(f'"{safe}"')

    should_expr = " OR ".join(should_parts) if should_parts else ""

    if must_expr and should_expr:
        return f"({must_expr}) AND ({should_expr})"
    elif must_expr:
        return must_expr
    else:
        return should_expr


def expand_query(
    query: str, max_synonyms_per_term: int = 2, max_total_expansions: int = 15
) -> str:
    """
    Expand query with Arctic-domain synonyms and country aliases.

    Both thesaurus and country alias expansions are capped per term
    (max_synonyms_per_term=2) and globally (max_total_expansions=15) to prevent
    query explosion that degrades FTS5 relevance ranking.
    """
    lower = query.lower()
    expansions: list[str] = []

    for term, synonyms in THESAURUS.items():
        if re.search(r"\b" + re.escape(term) + r"\b", lower):
            expansions.extend(synonyms[:max_synonyms_per_term])

    # Auto-thesaurus (corpus-mined acronyms/aliases)
    auto = _load_auto_thesaurus()
    for term, synonyms in auto.items():
        if re.search(r"\b" + re.escape(term) + r"\b", lower):
            expansions.extend(synonyms[:max_synonyms_per_term])

    for alias, variants in COUNTRY_ALIASES.items():
        if re.search(r"\b" + re.escape(alias) + r"\b", lower):
            expansions.extend(variants[:max_synonyms_per_term])

    if expansions:
        unique = list(dict.fromkeys(expansions))
        unique = unique[:max_total_expansions]
        return query + " " + " ".join(unique)
    return query


def selective_expand_query(
    query: str,
    db_path: str,
    anchor_threshold: float = 0.6,
    probe_k: int = 5,
    max_synonyms_per_term: int = 2,
    max_total_expansions: int = 15,
) -> tuple[str, dict]:
    """Expand query only when retrieval is poorly anchored.

    Runs a cheap BM25 probe on the raw query. If anchor hit rate >= threshold,
    skips synonym expansion (retrieval is already anchored).

    Returns (expanded_query, expansion_info) where expansion_info contains:
    - synonyms_applied: bool
    - anchor_hit_rate: float
    - synonyms_added_count: int
    """
    # Extract anchor terms from query (country names, instrument terms)
    lower = query.lower()
    query_anchors: set[str] = set()
    for t in lower.split():
        clean_t = _FTS_STRIP.sub("", t)
        if clean_t in _COUNTRY_TOKENS or clean_t in _INSTRUMENT_TOKENS:
            query_anchors.add(clean_t)

    if not query_anchors:
        # No anchors to check — always expand
        expanded = expand_query(query, max_synonyms_per_term, max_total_expansions)
        added = len(expanded.split()) - len(query.split()) if expanded != query else 0
        return expanded, {
            "synonyms_applied": expanded != query,
            "anchor_hit_rate": 0.0,
            "synonyms_added_count": added,
            "reason": "no_anchors_to_probe",
        }

    # Run cheap BM25 probe with raw query (no expansion)
    raw_fts = sanitize_fts_query(query)
    anchor_hits = 0
    try:
        con = sqlite3.connect(db_path)
        con.row_factory = sqlite3.Row
        rows = con.execute(
            """SELECT c.text FROM chunks_fts f
               JOIN chunks c ON c.rowid = f.rowid
               WHERE chunks_fts MATCH ?
               ORDER BY bm25(chunks_fts) LIMIT ?""",
            (raw_fts, probe_k),
        ).fetchall()
        con.close()

        for row in rows:
            text_lower = (row["text"] or "").lower()
            if any(a in text_lower for a in query_anchors):
                anchor_hits += 1
    except Exception as exc:
        log.debug("selective_expand: probe failed (%s), falling back to expand", exc)
        expanded = expand_query(query, max_synonyms_per_term, max_total_expansions)
        added = len(expanded.split()) - len(query.split()) if expanded != query else 0
        return expanded, {
            "synonyms_applied": expanded != query,
            "anchor_hit_rate": 0.0,
            "synonyms_added_count": added,
            "reason": "probe_failed",
        }

    hit_rate = anchor_hits / max(len(rows), 1)

    if hit_rate >= anchor_threshold:
        # Retrieval is well-anchored, skip expansion
        return query, {
            "synonyms_applied": False,
            "anchor_hit_rate": round(hit_rate, 2),
            "synonyms_added_count": 0,
            "reason": "well_anchored",
        }

    # Low anchor rate — apply expansion
    expanded = expand_query(query, max_synonyms_per_term, max_total_expansions)
    added = len(expanded.split()) - len(query.split()) if expanded != query else 0
    return expanded, {
        "synonyms_applied": expanded != query,
        "anchor_hit_rate": round(hit_rate, 2),
        "synonyms_added_count": added,
        "reason": "low_anchor_rate",
    }


def sanitize_fts_query(query: str, max_tokens: int = 40) -> str:
    """Strip punctuation, remove stop words, join with OR for broad FTS5 matching.

    Each token is double-quoted to prevent FTS5 operator interpretation
    (words like NOT, AND, NEAR, OR are valid in user queries but are FTS5 syntax).
    """
    clean = _FTS_STRIP.sub(" ", query)
    tokens = [t for t in clean.split() if t.lower() not in STOP_WORDS and len(t) > 1]
    if not tokens:
        clean_stripped = clean.strip() or "arctic"
        return f'"{clean_stripped}"'
    tokens = tokens[:max_tokens]
    return " OR ".join(f'"{t}"' for t in tokens)


# ── Token hygiene: filter junk tokens before IDF selection ──
_ANCHOR_ALLOWLIST = _COUNTRY_TOKENS | _INSTRUMENT_TOKENS


def _is_clean_token(token: str) -> bool:
    """Return True if the token passes hygiene checks.

    Filters out:
    - Digit-heavy tokens (>40% digits) unless in anchor allowlist
    - Tokens longer than 24 chars unless in anchor allowlist
    - Low alpha ratio (<60%) — catches OCR/UUID junk
    """
    tl = token.lower()
    if tl in _ANCHOR_ALLOWLIST:
        return True  # always keep anchors
    n = len(token)
    if n == 0:
        return False
    if n > 24:
        return False
    digit_ratio = sum(c.isdigit() for c in token) / n
    if digit_ratio > 0.4:
        return False
    alpha_ratio = sum(c.isalpha() for c in token) / n
    if alpha_ratio < 0.6:
        return False
    return True


def sanitize_fts_query_idf(
    query: str,
    db_path: str,
    top_idf: int = 12,
    must_terms: int = 2,
    force_country: bool = True,
    force_instrument: bool = True,
    max_tokens: int = 40,
) -> tuple[str, dict]:
    """IDF-weighted FTS5 query builder.

    Instead of OR-joining all tokens equally, selects the most discriminating
    tokens by IDF score and builds a MUST + SHOULD FTS5 expression.

    Includes token hygiene filtering (digit-heavy, too-long, low-alpha tokens
    are removed) and fallback-on-empty (reverts to plain OR query if IDF
    selection produces an empty or invalid result).

    Returns (fts_query, idf_info) where idf_info contains diagnostic data.
    """
    clean = _FTS_STRIP.sub(" ", query)
    tokens = [t for t in clean.split() if t.lower() not in STOP_WORDS and len(t) > 1]
    if not tokens:
        clean_stripped = clean.strip() or "arctic"
        return f'"{clean_stripped}"', {
            "bm25_tokens_in": 0,
            "bm25_tokens_used": 0,
            "idf_selected_terms": [],
        }

    tokens = tokens[:max_tokens]
    tokens_in = len(tokens)

    # Token hygiene: drop junk before IDF computation
    clean_tokens = [t for t in tokens if _is_clean_token(t)]
    hygiene_dropped = tokens_in - len(clean_tokens)
    if not clean_tokens:
        # All tokens failed hygiene — use generic Arctic fallback instead
        # of re-submitting junk tokens that would pollute BM25 rankings.
        fts = '"arctic"'
        return fts, {
            "bm25_tokens_in": tokens_in,
            "bm25_tokens_used": 1,
            "idf_selected_terms": ["arctic"],
            "idf_fallback": True,
            "hygiene_dropped": hygiene_dropped,
            "hygiene_all_dropped": True,
        }

    idf_scores = get_idf_scores(db_path, clean_tokens)

    if not idf_scores:
        # Fallback: no vocab table, use regular OR join
        fts = " OR ".join(f'"{t}"' for t in clean_tokens)
        return fts, {
            "bm25_tokens_in": tokens_in,
            "bm25_tokens_used": len(clean_tokens),
            "idf_selected_terms": [t.lower() for t in clean_tokens],
            "idf_fallback": True,
            "hygiene_dropped": hygiene_dropped,
        }

    must, should = idf_select_tokens(
        clean_tokens,
        idf_scores,
        top_k=top_idf,
        must_terms=must_terms,
        force_country=force_country,
        force_instrument=force_instrument,
    )

    # Extract legal/policy phrases from original query for phrase boosting
    phrases = extract_phrases(query)

    fts = build_idf_fts_query(must, should, phrases=phrases)
    all_selected = must + should

    # Fallback-on-empty: if IDF selection produced nothing usable, revert to OR
    if not all_selected or fts == '"arctic"':
        fts = " OR ".join(f'"{t}"' for t in clean_tokens)
        # Still add phrases if we have them
        if phrases:
            phrase_parts = " OR ".join(
                f'"{p.replace(chr(34), "")}"'
                for p in phrases
                if p.replace('"', "").strip()
            )
            if phrase_parts:
                fts = f"({fts}) OR ({phrase_parts})"
        return fts, {
            "bm25_tokens_in": tokens_in,
            "bm25_tokens_used": len(clean_tokens),
            "idf_selected_terms": [t.lower() for t in clean_tokens],
            "idf_fallback": True,
            "hygiene_dropped": hygiene_dropped,
            "phrases_detected": phrases,
            "reason": "idf_selection_empty",
        }

    return fts, {
        "bm25_tokens_in": tokens_in,
        "bm25_tokens_used": len(all_selected),
        "idf_selected_terms": [t.lower() for t in all_selected],
        "idf_must_terms": [t.lower() for t in must],
        "idf_should_terms": [t.lower() for t in should],
        "hygiene_dropped": hygiene_dropped,
        "phrases_detected": phrases,
    }
