"""
Shared query expansion utilities for Arctic policy retrieval.

Single source of truth for stop words, thesaurus, country aliases,
and FTS5 query sanitization. Used by both curated_sqlite.py and
objectives_sqlite.py to avoid duplicated expansion logic.
"""

import re

# FTS5 special chars that break MATCH syntax
_FTS_STRIP = re.compile(r'[^\w\s]', re.UNICODE)

STOP_WORDS = {
    'a', 'an', 'the', 'is', 'are', 'was', 'were', 'be', 'been', 'being',
    'have', 'has', 'had', 'do', 'does', 'did', 'will', 'would', 'could',
    'should', 'may', 'might', 'shall', 'can', 'need', 'dare', 'ought',
    'used', 'to', 'of', 'in', 'for', 'on', 'with', 'at', 'by', 'from',
    'as', 'into', 'through', 'during', 'before', 'after', 'above', 'below',
    'between', 'out', 'off', 'over', 'under', 'again', 'further', 'then',
    'once', 'here', 'there', 'when', 'where', 'why', 'how', 'all', 'each',
    'every', 'both', 'few', 'more', 'most', 'other', 'some', 'such', 'no',
    'not', 'only', 'own', 'same', 'so', 'than', 'too', 'very', 'just',
    'because', 'but', 'and', 'or', 'if', 'while', 'about', 'what', 'which',
    'who', 'whom', 'this', 'that', 'these', 'those', 'am', 'it', 'its',
    'say', 'says', 'said', 'tell', 'tells', 'told',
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
    "nspd-66": ["national security presidential directive", "homeland security presidential directive", "arctic policy directive"],
    "nspd 66": ["national security presidential directive", "homeland security presidential directive"],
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


def expand_query(query: str, max_synonyms_per_term: int = 2, max_total_expansions: int = 15) -> str:
    """
    Expand query with Arctic-domain synonyms and country aliases.

    Both thesaurus and country alias expansions are capped per term
    (max_synonyms_per_term=2) and globally (max_total_expansions=15) to prevent
    query explosion that degrades FTS5 relevance ranking.
    """
    lower = query.lower()
    expansions: list[str] = []

    for term, synonyms in THESAURUS.items():
        if re.search(r'\b' + re.escape(term) + r'\b', lower):
            expansions.extend(synonyms[:max_synonyms_per_term])

    for alias, variants in COUNTRY_ALIASES.items():
        if re.search(r'\b' + re.escape(alias) + r'\b', lower):
            expansions.extend(variants[:max_synonyms_per_term])

    if expansions:
        unique = list(dict.fromkeys(expansions))
        unique = unique[:max_total_expansions]
        return query + " " + " ".join(unique)
    return query


def sanitize_fts_query(query: str, max_tokens: int = 40) -> str:
    """Strip punctuation, remove stop words, join with OR for broad FTS5 matching.

    Each token is double-quoted to prevent FTS5 operator interpretation
    (words like NOT, AND, NEAR, OR are valid in user queries but are FTS5 syntax).
    """
    clean = _FTS_STRIP.sub(' ', query)
    tokens = [t for t in clean.split() if t.lower() not in STOP_WORDS and len(t) > 1]
    if not tokens:
        clean_stripped = clean.strip() or 'arctic'
        return f'"{clean_stripped}"'
    tokens = tokens[:max_tokens]
    return ' OR '.join(f'"{t}"' for t in tokens)
