"""
Extract government agency objectives from curated chunks using heuristic keyword matching.
Populates the objectives + objectives_fts tables.

Usage:
    python scripts/build_objectives.py --mode heuristic
"""

import argparse
import hashlib
import logging
import os
import re
import sqlite3
import sys

log = logging.getLogger(__name__)

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app.config import CURATED_DB_PATH, VALID_COUNTRIES
from app.text_utils import sanitize_text

# Heuristic: sentences containing these markers are likely objective statements
OBJECTIVE_MARKERS = re.compile(
    r"\b(objective|aim|priority|shall|will\s+(?:ensure|support|strengthen|promote|protect|maintain|develop|enhance|advance|establish|seek|pursue))"
    r"|(?:must\s+(?:ensure|support|strengthen|protect|maintain))"
    r"|\b(committed\s+to|seeks\s+to|aims\s+to|strives\s+to|endeavo[u]?rs?\s+to)"
    # Legal/policy terms for better recall on formal policy language
    r"|\b(sovereign\s+rights?|territorial\s+(?:claim|integrity|waters?))"
    r"|\b(transit\s+passage|innocent\s+passage|right\s+of\s+(?:passage|navigation|access))"
    r"|\b(exclusive\s+economic\s+zone|continental\s+shelf\s+claim)"
    r"|\b(freedom\s+of\s+navigation|maritime\s+(?:security|sovereignty|jurisdiction|boundary))"
    r"|\b(equal\s+access|non-discriminat|treaty\s+(?:obligation|right|provision))"
    r"|\b(internal\s+waters|international\s+strait|polar\s+code|ice.class)"
    r"|\b(arctic\s+(?:strategy|policy|sovereignty|security|cooperation|council))"
    r"|\b(military\s+(?:presence|exercise|buildup|modernization|patrol))"
    r"|\b(icebreaker|search\s+and\s+rescue|environmental\s+protection)"
    r"|\b(indigenous\s+(?:rights?|people|self[-\s]determination)|reindeer\s+herding)"
    r"|\b(offshore\s+(?:drilling|exploration|leasing)|moratorium)",
    re.IGNORECASE,
)

# Negative filters: sentences matching these are NOT real objectives
_NEGATION_RE = re.compile(
    r"\b(shall\s+not|will\s+not|won\'t|cannot|must\s+not|did\s+not|does\s+not|do\s+not)\b",
    re.IGNORECASE,
)
_PAST_TENSE_RE = re.compile(
    r"\b(was\s+committed|were\s+committed|had\s+sought|previously\s+aimed|formerly|in\s+\d{4}\s*,?\s*(?:the|a))\b",
    re.IGNORECASE,
)
_CONDITIONAL_RE = re.compile(
    r"\b(would\s+(?:ensure|support|strengthen)|could\s+(?:ensure|support)|if\s+(?:the|a)\b.{0,40}\b(?:shall|will|must))",
    re.IGNORECASE,
)
_PROCEDURAL_RE = re.compile(
    r"\b(shall\s+meet|shall\s+convene|shall\s+report|shall\s+submit|shall\s+notify|shall\s+enter\s+into\s+force|committee\s+shall|board\s+shall|council\s+shall)\b",
    re.IGNORECASE,
)


def _is_false_positive(sent: str) -> bool:
    """Filter out sentences that look like objectives but aren't."""
    if _NEGATION_RE.search(sent):
        return True
    if _PAST_TENSE_RE.search(sent):
        return True
    if _CONDITIONAL_RE.search(sent):
        return True
    if _PROCEDURAL_RE.search(sent):
        return True
    return False


# ── Source URL → country mapping ──────────────────────────────────
# Strong signal: if the source URL is from a government domain, trust it.
_URL_COUNTRY_RULES: list[tuple[re.Pattern, str]] = [
    # US government
    (
        re.compile(
            r"(\.gov(/|$)|\.mil(/|$)|whitehouse|state\.gov|arctic\.gov|noaa\.gov|doi\.gov|treasury\.gov|dhs\.gov|epa\.gov|energy\.gov|nsf\.gov|denali\.gov|govinfo\.gov|iarpccollaborations\.org|tedstevensarcticcenter\.org)",
            re.IGNORECASE,
        ),
        "US",
    ),
    # Norway government
    (
        re.compile(
            r"(regjeringen\.no|stortinget\.no|samediggi\.no|sodir\.no|sysselmesteren\.no|domstol\.no|etterretningstjenesten\.no|npolar\.no|hi\.no|barents\.no|pst\.no)",
            re.IGNORECASE,
        ),
        "Norway",
    ),
    # Russia government and Russia-focused English analysis
    (
        re.compile(
            r"(kremlin\.ru|government\.ru|arctic-russia\.ru|mid\.ru|rosatom\.ru|nsr\.rosatom|nsra\.ru|russiamatters\.org|\.ru(/|$))",
            re.IGNORECASE,
        ),
        "Russia",
    ),
    # Sweden government
    (
        re.compile(
            r"(government\.se|riksdagen\.se|naturvardsverket\.se|sweden\.se|umu\.se)",
            re.IGNORECASE,
        ),
        "Sweden",
    ),
    # Finland government
    (
        re.compile(r"(valtioneuvosto\.fi|government\.fi|\.fi(/|$))", re.IGNORECASE),
        "Finland",
    ),
    # Iceland government
    (
        re.compile(
            r"(government\.is|arcticiceland\.is|lhg\.is|rannis\.is|svs\.is|sjavarklasinn\.is)",
            re.IGNORECASE,
        ),
        "Iceland",
    ),
    # Denmark / Greenland government
    (
        re.compile(
            r"(naalakkersuisut\.gl|stm\.dk|um\.dk|fmn\.dk|forsvaret\.dk|a76\.dk|geus\.dk|polarportal\.dk|dmi\.dk|cms\.polsci\.ku\.dk|\.dk(/|$)|\.gl(/|$))",
            re.IGNORECASE,
        ),
        "Denmark",
    ),
    # Canada government
    (
        re.compile(
            r"(canada\.ca|\.gc\.ca|rcaanc-cirnac|dfo-mpo|tc\.canada|cigionline\.org|gordonfoundation\.ca|opencanada\.org|conferenceboard\.ca)",
            re.IGNORECASE,
        ),
        "Canada",
    ),
    # UK government
    (
        re.compile(
            r"(gov\.uk|parliament\.uk|mod\.uk|bas\.ac\.uk|rusi\.org|chathamhouse\.org)",
            re.IGNORECASE,
        ),
        "UK",
    ),
    # China — additional domains beyond .ru-style broad match
    (
        re.compile(
            r"(gov\.cn|fmprc\.gov\.cn|mfa\.gov\.cn|pric\.org\.cn)", re.IGNORECASE
        ),
        "China",
    ),
]


def _detect_country_from_url(url: str) -> str | None:
    """Return country if URL clearly belongs to a national government domain."""
    if not url:
        return None
    for pattern, country in _URL_COUNTRY_RULES:
        if pattern.search(url):
            return country
    return None


# Country detection patterns — text-based (used when URL hint is absent)
# NOTE: "Sámi" alone no longer maps to Sweden — it's ambiguous across NO/SE/FI.
COUNTRY_PATTERNS = {
    "US": re.compile(
        r"\b(United\s+States|U\.?S\.?A?\.?|American|Alaska|US\s+(?:Navy|Coast\s+Guard|DoD|Department|NOAA|EPA|DOI|State\s+Department)|NORTHCOM|INDOPACOM|Denali\s+Commission|Pentagon|Congress(?:ional)?|White\s+House|Beaufort\s+Sea|Bering\s+Strait|USCG)\b",
        re.IGNORECASE,
    ),
    "Russia": re.compile(
        r"\b(Russia|Russian\s+Federation|Kremlin|Rosatom|Northern\s+Fleet|Moscow|Murmansk|Arkhangelsk|Norilsk|Yamal|Kola\s+Peninsula|Lomonosov\s+Ridge|Northern\s+Sea\s+Route|NSR)\b",
        re.IGNORECASE,
    ),
    "Norway": re.compile(
        r"\b(Norway|Norwegian|Svalbard|Barents|Sámediggi|Sysselmester|Kystvakten|Forsvaret|regjeringen|Tromsø|Longyearbyen|Equinor|Statoil|Hammerfest|Jan\s+Mayen|Spitsbergen)\b",
        re.IGNORECASE,
    ),
    "Denmark": re.compile(
        r"\b(Denmark|Danish|Greenland|Naalakkersuisut|Kingdom\s+of\s+Denmark|Inatsisartut|Faroe|Nuuk|Thule|Ilulissat|Pituffik|Kalaallit|Joint\s+Arctic\s+Command|Kangerlussuaq|Station\s+Nord|Sisimiut|Hans\s+Island|Tartupaluk)\b",
        re.IGNORECASE,
    ),
    "Sweden": re.compile(
        r"\b(Sweden|Swedish|Riksdag|Gotland|Kiruna|Luleå|Norrbotten|Sametinget|LKAB)\b",
        re.IGNORECASE,
    ),
    "Finland": re.compile(
        r"\b(Finland|Finnish|Helsinki|Lapland\s+(?:brigade|border)|Rovaniemi|Oulu|Sodankylä|Sámi\s+Parliament\s+(?:of|in)\s+Finland)\b",
        re.IGNORECASE,
    ),
    "Iceland": re.compile(
        r"\b(Iceland|Icelandic|Althingi|Reykjavik|Keflavik|Westfjords|Akureyri|Stefansson\s+Arctic|IACN|Icelandic\s+Coast\s+Guard|Icelandic\s+EEZ|Grimsey|Hornstrandir)\b",
        re.IGNORECASE,
    ),
    "Canada": re.compile(
        r"\b(Canada|Canadian|Ottawa|Northwest\s+Passage|Nunavut|Inuit\s+(?:Tapiriit|Circumpolar)|Yukon|Iqaluit|NORAD|Beaufort\s+(?:Sea\s+)?claim|Canadian\s+Rangers|ANPF|Operation\s+NANOOK|AOPS|RCN|DFO|Transport\s+Canada|AWPPA|ICE\s+Pact|Global\s+Affairs\s+Canada|CIRNAC|Alert\s+(?:station|base)|Resolute\s+Bay|Churchill|HMCS\s+\w+)\b",
        re.IGNORECASE,
    ),
    "China": re.compile(
        r"\b(China|Chinese|PRC|Beijing|Polar\s+Silk\s+Road|Xuelong|Snow\s+Dragon|Belt\s+and\s+Road|near-Arctic\s+state|COSCO|Yamal\s+LNG.*China)\b",
        re.IGNORECASE,
    ),
    "UK": re.compile(
        r"\b(United\s+Kingdom|Britain|British|U\.?K\.?|Royal\s+Navy|Royal\s+Marines|Chatham\s+House|RUSI|HMS\s+\w+|Joint\s+Expeditionary\s+Force|London)\b",
        re.IGNORECASE,
    ),
    "Spain": re.compile(
        r"\b(Spain|Spanish|España|Madrid|Iberian|Spanish\s+(?:government|parliament|navy|fleet|fishing|trawler)|Ministerio|Observer\s+(?:status|State).*(?:Arctic|Council))\b",
        re.IGNORECASE,
    ),
    "EU": re.compile(
        r"\b(European\s+(?:Union|Commission|Parliament|Council)|EU\s+(?:Member|fleet|quota|fishing|vessels|policy|regulation)|Brussels|Svalbard.*EU|EU.*Svalbard)\b",
        re.IGNORECASE,
    ),
}

# Agency detection patterns — TIGHTENED to avoid cross-country bleed.
# Rule: each pattern must include country-specific terms or named entities.
# Generic terms like "emission", "indigenous rights", "economic impact" are REMOVED.
AGENCY_PATTERNS = {
    "US": {
        "DoD": re.compile(
            r"\b(DoD|Department\s+of\s+Defense|Pentagon|U\.?S\.?\s*Navy|USCG|U\.?S\.?\s+(?:military|armed\s+forces)|FONOP|NORTHCOM|INDOPACOM|EUCOM)\b",
            re.IGNORECASE,
        ),
        "State Department": re.compile(
            r"\b(State\s+Department|Secretary\s+of\s+State|U\.?S\.?\s+(?:diplom|foreign\s+policy)|UNCLOS)\b",
            re.IGNORECASE,
        ),
        "DHS": re.compile(
            r"\b(DHS|Department\s+of\s+Homeland\s+Security|TSA|U\.?S\.?\s+(?:homeland|border)\s+security)\b",
            re.IGNORECASE,
        ),
        "Treasury": re.compile(
            r"\b(U\.?S\.?\s+Treasury|Department\s+of\s+the\s+Treasury|OFAC|U\.?S\.?\s+sanctions?)\b",
            re.IGNORECASE,
        ),
        "NOAA": re.compile(
            r"\b(NOAA|National\s+Oceanic|National\s+Weather\s+Service)\b", re.IGNORECASE
        ),
        "DOI": re.compile(
            r"\b(DOI|Department\s+of\s+(?:the\s+)?Interior|BLM|Bureau\s+of\s+Land|Fish\s+and\s+Wildlife|BOEM|wildlife\s+refuge)\b",
            re.IGNORECASE,
        ),
        "DOE": re.compile(
            r"\b(DOE|Department\s+of\s+Energy|U\.?S\.?\s+energy\s+(?:security|independence))\b",
            re.IGNORECASE,
        ),
        "EPA": re.compile(
            r"\b(EPA|Environmental\s+Protection\s+Agency)\b", re.IGNORECASE
        ),
        "NSC": re.compile(
            r"\b(NSC|National\s+Security\s+Council|U\.?S\.?\s+national\s+security)\b",
            re.IGNORECASE,
        ),
        "Commerce Department": re.compile(
            r"\b(Commerce\s+Department|Department\s+of\s+Commerce|U\.?S\.?\s+(?:trade|commercial)\s+(?:policy|interest))\b",
            re.IGNORECASE,
        ),
        "NASA": re.compile(r"\b(NASA)\b", re.IGNORECASE),
        "Coast Guard": re.compile(
            r"\b(U\.?S\.?\s+Coast\s+Guard|USCG)\b", re.IGNORECASE
        ),
        "Arctic Executive Steering Committee": re.compile(
            r"\b(AESC|Arctic\s+Executive|interagency\s+Arctic)\b", re.IGNORECASE
        ),
    },
    "Norway": {
        "Ministry of Defence": re.compile(
            r"\b(Norwegian\s+(?:military|defence|armed\s+forces|Navy)|Forsvaret|Norwegian\s+border\s+guard)\b",
            re.IGNORECASE,
        ),
        "Ministry of Foreign Affairs": re.compile(
            r"\b(Norwegian\s+(?:foreign|diplomacy)|Norway.{0,15}Ministry\s+of\s+Foreign|High\s+North|Barents\s+cooperation|Nordic\s+Council)\b",
            re.IGNORECASE,
        ),
        "Ministry of Justice": re.compile(
            r"\b(Justisdepartementet|Norwegian\s+(?:police|prosecution|Ministry\s+of\s+Justice))\b",
            re.IGNORECASE,
        ),
        "Norwegian Coast Guard": re.compile(
            r"\b(Norwegian\s+Coast\s+Guard|Kystvakten)\b", re.IGNORECASE
        ),
        "Sámediggi": re.compile(
            r"\b(Sámediggi|Norwegian\s+S[aá]mi\s+Parliament)\b", re.IGNORECASE
        ),
        "Ministry of Trade and Fisheries": re.compile(
            r"\b(Norwegian\s+(?:fisher|aquaculture)|Svalbard\s+(?:fisheries|protection\s+zone)|Norway.{0,15}fish)\b",
            re.IGNORECASE,
        ),
        "Ministry of Economic Affairs": re.compile(
            r"\b(Nærings|Norwegian\s+(?:Economic\s+Affairs|trade\s+ministry))\b",
            re.IGNORECASE,
        ),
        "Norwegian Petroleum Directorate": re.compile(
            r"\b(NPD|Norwegian\s+petroleum|Equinor|Statoil|Norway.{0,15}(?:oil\s+and\s+gas|continental\s+shelf))\b",
            re.IGNORECASE,
        ),
        "Norwegian Polar Institute": re.compile(
            r"\b(Norwegian\s+Polar\s+Institute|MOSJ|Svalbard\s+(?:research|science))\b",
            re.IGNORECASE,
        ),
        "Ministry of Climate and Environment": re.compile(
            r"\b(Norway.{0,15}(?:climate|environment)\s+(?:ministry|policy)|Norwegian\s+(?:environment|climate)\s+(?:ministry|agency))\b",
            re.IGNORECASE,
        ),
        "Governor of Svalbard": re.compile(
            r"\b(Sysselmann|Sysselmester|Governor\s+of\s+Svalbard)\b", re.IGNORECASE
        ),
    },
    "Russia": {
        "Ministry of Defence": re.compile(
            r"\b(Russian\s+(?:military|armed\s+forces|navy)|Northern\s+Fleet|Russia.{0,15}(?:military|naval)\s+(?:buildup|modernization|base|doctrine))\b",
            re.IGNORECASE,
        ),
        "Rosatom": re.compile(
            r"\b(Rosatom|nuclear\s+icebreaker|NSR\s+(?:administration|authority)|Northern\s+Sea\s+Route\s+(?:administration|authority))\b",
            re.IGNORECASE,
        ),
        "Ministry of Natural Resources": re.compile(
            r"\b(Russia.{0,15}natural\s+resources|Lomonosov\s+Ridge|Russia.{0,15}(?:continental\s+shelf|seabed)\s+claim)\b",
            re.IGNORECASE,
        ),
        "Ministry of Foreign Affairs": re.compile(
            r"\b(Russian\s+(?:foreign|diplom)|Lavrov|Russia.{0,15}(?:sovereignty|territorial)\s+(?:claim|assertion))\b",
            re.IGNORECASE,
        ),
        "Ministry of Transport": re.compile(
            r"\b(Russia.{0,15}(?:transit|shipping|navigation)\s+(?:law|regulation|permit|requirement))\b",
            re.IGNORECASE,
        ),
    },
    "Denmark": {
        "Ministry of Foreign Affairs": re.compile(
            r"\b(Danish\s+(?:foreign|diplomacy)|Kingdom\s+Strategy|Danish\s+Arctic|Denmark.{0,15}Arctic\s+Council|Kingdom.{0,15}chairship)\b",
            re.IGNORECASE,
        ),
        "Naalakkersuisut": re.compile(
            r"\b(Naalakkersuisut|Greenland\s+(?:government|self-government|Home\s+Rule|parliament|mineral|resource\s+strategy)|Inatsisartut|Nothing\s+About\s+Us\s+Without\s+Us)\b",
            re.IGNORECASE,
        ),
        "Danish Defence": re.compile(
            r"\b(Danish\s+(?:military|defence|navy|armed\s+forces)|Joint\s+Arctic\s+Command|Thule\s+(?:Air|Base)|Station\s+Nord|Pituffik\s+Space\s+Base|Danish\s+Defence\s+Agreement)\b",
            re.IGNORECASE,
        ),
        "GEUS": re.compile(
            r"\b(GEUS|Geological\s+Survey\s+of\s+Denmark|Continental\s+Shelf\s+Project|a76\.dk)\b",
            re.IGNORECASE,
        ),
    },
    "Sweden": {
        "Ministry of Foreign Affairs": re.compile(
            r"\b(Swedish\s+(?:foreign|Arctic|government)\s+(?:policy|strategy|position)|Sweden.{0,20}(?:policy|strategy))\b",
            re.IGNORECASE,
        ),
        "Sami Parliament": re.compile(
            r"\b(Swedish\s+S[aá]mi|Sweden.{0,30}S[aá]mi|S[aá]mi\s+Parliament\s+(?:of|in)\s+Sweden|Sametinget)\b",
            re.IGNORECASE,
        ),
        "Swedish Armed Forces": re.compile(
            r"\b(Swedish\s+(?:military|armed\s+forces|navy|defence)|Gotland|Sweden.{0,15}total\s+defence)\b",
            re.IGNORECASE,
        ),
    },
    "Finland": {
        "Ministry of Foreign Affairs": re.compile(
            r"\b(Finnish\s+(?:foreign|Arctic|government)|Finland.{0,20}(?:policy|strategy))\b",
            re.IGNORECASE,
        ),
        "Finnish Defence Forces": re.compile(
            r"\b(Finnish\s+(?:military|defence|armed|border\s+guard)|Lapland\s+(?:brigade|border))\b",
            re.IGNORECASE,
        ),
    },
    "Iceland": {
        "Ministry of Foreign Affairs": re.compile(
            r"\b(Icelandic\s+(?:foreign|government|Arctic)|Iceland.{0,20}(?:policy|strategy)|Althingi.{0,20}Arctic)\b",
            re.IGNORECASE,
        ),
        "Icelandic Coast Guard": re.compile(
            r"\b(Icelandic\s+Coast\s+Guard|Keflavik\s+(?:base|station)|JRCC\s+Iceland)\b",
            re.IGNORECASE,
        ),
        "Arctic Council Chairmanship": re.compile(
            r"\b(Iceland.{0,20}chair|Reykjavik\s+Declaration|Together\s+Towards\s+a\s+Sustainable\s+Arctic)\b",
            re.IGNORECASE,
        ),
    },
    "Canada": {
        "DND": re.compile(
            r"\b(Canadian\s+(?:military|armed\s+forces|navy|defence)|DND|NORAD|Canadian\s+Arctic\s+(?:sovereignty|patrol)|Operation\s+NANOOK|AOPS|RCN|HMCS\s+\w+|Canadian\s+Rangers)\b",
            re.IGNORECASE,
        ),
        "Global Affairs Canada": re.compile(
            r"\b(Canadian\s+(?:foreign|diplomacy)|Global\s+Affairs\s+Canada|Canada.{0,15}Arctic\s+Council)\b",
            re.IGNORECASE,
        ),
        "Transport Canada": re.compile(
            r"\b(Transport\s+Canada|AWPPA|Arctic\s+(?:Waters\s+Pollution|shipping\s+(?:regulation|pollution))|Northwest\s+Passage\s+(?:regulation|control|transit))\b",
            re.IGNORECASE,
        ),
        "Canadian Coast Guard": re.compile(
            r"\b(Canadian\s+Coast\s+Guard|CCG|ICE\s+Pact|polar\s+icebreaker)\b",
            re.IGNORECASE,
        ),
        "DFO": re.compile(
            r"\b(DFO|Fisheries\s+and\s+Oceans\s+Canada|Canadian\s+(?:fisher|Arctic\s+fish))\b",
            re.IGNORECASE,
        ),
        "CIRNAC": re.compile(
            r"\b(CIRNAC|Crown-Indigenous|Northern\s+Affairs|ANPF|Arctic\s+(?:and\s+)?Northern\s+Policy\s+Framework)\b",
            re.IGNORECASE,
        ),
    },
    "China": {
        "Ministry of Foreign Affairs": re.compile(
            r"\b(Chinese\s+(?:foreign|diplomacy|government)|near-Arctic\s+state|Polar\s+Silk\s+Road|Belt\s+and\s+Road)\b",
            re.IGNORECASE,
        ),
        "PLA Navy": re.compile(
            r"\b(PLA\s+Navy|PLAN|Chinese\s+(?:military|naval|navy)|Xuelong|Snow\s+Dragon)\b",
            re.IGNORECASE,
        ),
    },
    "UK": {
        "Ministry of Defence": re.compile(
            r"\b(Royal\s+Navy|Royal\s+Marines|British\s+(?:military|armed\s+forces|defence|navy)|HMS\s+\w+|UK\s+(?:military|defence|armed\s+forces)|Joint\s+Expeditionary\s+Force)\b",
            re.IGNORECASE,
        ),
        "Foreign Office": re.compile(
            r"\b(British\s+(?:foreign|diplomacy)|UK\s+(?:foreign\s+(?:policy|affairs|office)|diplomacy)|FCDO|Foreign.*Commonwealth.*Development)\b",
            re.IGNORECASE,
        ),
        "DEFRA": re.compile(
            r"\b(DEFRA|Department\s+for\s+Environment|UK\s+(?:environment|climate|conservation))\b",
            re.IGNORECASE,
        ),
        "British Antarctic Survey": re.compile(
            r"\b(British\s+Antarctic\s+Survey|BAS|UK\s+(?:polar|Antarctic)\s+(?:research|science))\b",
            re.IGNORECASE,
        ),
    },
    "Spain": {
        "Ministry of Foreign Affairs": re.compile(
            r"\b(Spanish\s+(?:government|foreign|minister)|Ministerio.*(?:Asuntos|Exteriores)|Spain.*(?:policy|position|government))\b",
            re.IGNORECASE,
        ),
        "Ministry of Agriculture and Fisheries": re.compile(
            r"\b(Spanish\s+(?:fishing|fleet|trawler|fisheries)|Spain.*(?:fish|quota|vessel))\b",
            re.IGNORECASE,
        ),
    },
    "EU": {
        "European Commission": re.compile(
            r"\b(European\s+Commission|Commission.*(?:fisheries|quota|agreement)|EC\s+(?:fisheries|regulation))\b",
            re.IGNORECASE,
        ),
        "European Parliament": re.compile(
            r"\b(European\s+Parliament|MEP|parliamentary\s+question|interpellation)\b",
            re.IGNORECASE,
        ),
    },
}

# Abbreviations that should NOT trigger a sentence split
_ABBREV = r"(?<!\bU\.S)(?<!\bU\.K)(?<!\bE\.U)(?<!\bDr)(?<!\bMr)(?<!\bMs)(?<!\bNo)(?<!\bArt)(?<!\bVol)(?<!\bEq)(?<!\bSt)(?<!\bGen)(?<!\bAdm)(?<!\bSgt)(?<!\bLt)(?<!\bCol)(?<!\bFig)(?<!\bSec)(?<!\bInc)(?<!\bCorp)(?<!\bEst)"
SENTENCE_SPLIT = re.compile(_ABBREV + r"(?<=[.!?])\s+(?=[A-Z])")


def _obj_id(country: str, text: str) -> str:
    h = hashlib.sha256(f"{country}:{text}".encode()).hexdigest()[:10]
    return f"{country[:2].upper()}-{h}"


def _detect_country(text: str, url_hint: str | None = None) -> str:
    """Detect country from text, optionally boosted by source URL hint."""
    scores: dict[str, float] = {}
    for country, pat in COUNTRY_PATTERNS.items():
        matches = pat.findall(text)
        if matches:
            scores[country] = len(matches)
    # URL hint is a strong signal — boost by 3 points
    if url_hint and url_hint in scores:
        scores[url_hint] += 3.0
    elif url_hint and url_hint not in scores:
        # URL says this country but text doesn't mention it at all —
        # still give it a baseline so it can win over weak text matches
        scores[url_hint] = 2.0
    if not scores:
        return "Unknown"
    return max(scores, key=scores.get)


# Soft (topic-based) agency patterns — used ONLY when country is already confirmed.
# These use generic domain terms that would be dangerous without country certainty.
_SOFT_AGENCY_PATTERNS = {
    "US": {
        "DoD": re.compile(
            r"\b(military|armed\s+forces|naval|defense|defence|Coast\s+Guard|freedom\s+of\s+navigation|icebreaker)",
            re.IGNORECASE,
        ),
        "State Department": re.compile(
            r"\b(diplom|foreign\s+(?:policy|affairs|relations)|ambassador|bilateral|multilateral|treaty|international\s+law)",
            re.IGNORECASE,
        ),
        "DHS": re.compile(
            r"\b(homeland\s+security|critical\s+infrastructure|border\s+(?:security|control)|cybersecurity|maritime\s+security)",
            re.IGNORECASE,
        ),
        "Treasury": re.compile(
            r"\b(sanction|financial\s+enforcement|economic\s+sanction)", re.IGNORECASE
        ),
        "NOAA": re.compile(
            r"\b(ocean|marine\s+(?:research|science)|sea\s+ice|climate\s+(?:monitoring|research|observation)|weather|hydrographic)",
            re.IGNORECASE,
        ),
        "DOI": re.compile(
            r"\b(offshore\s+leasing|wildlife\s+refuge|land\s+management|subsistence|indigenous\s+(?:rights|people|community))",
            re.IGNORECASE,
        ),
        "EPA": re.compile(
            r"\b(environmental\s+(?:protection|regulation|standard)|pollution|emission|clean\s+(?:air|water))",
            re.IGNORECASE,
        ),
        "NSC": re.compile(
            r"\b(national\s+security|security\s+(?:strategy|interest|objective|priority))",
            re.IGNORECASE,
        ),
        "Commerce Department": re.compile(
            r"\b(trade\s+(?:route|policy)|shipping\s+(?:lane|operator|industry)|commercial\s+(?:shipping|transit|navigation)|economic\s+(?:impact|interest))",
            re.IGNORECASE,
        ),
    },
    "Norway": {
        "Ministry of Defence": re.compile(
            r"\b(military|defence|defense|armed\s+forces|border\s+guard|surveillance|NATO)",
            re.IGNORECASE,
        ),
        "Ministry of Foreign Affairs": re.compile(
            r"\b(foreign|diplomacy|High\s+North|northern\s+(?:policy|strategy|dimension)|Barents\s+cooperation|Nordic)",
            re.IGNORECASE,
        ),
        "Sámediggi": re.compile(
            r"\b(S[aá]mi|indigenous\s+(?:consultation|rights|people|self-determination)|reindeer\s+(?:herding|grazing)|traditional\s+lands)",
            re.IGNORECASE,
        ),
        "Ministry of Trade and Fisheries": re.compile(
            r"\b(fisher|aquaculture|marine\s+(?:harvest|resource)|fish\s+stock|quota)",
            re.IGNORECASE,
        ),
        "Norwegian Petroleum Directorate": re.compile(
            r"\b(petroleum|oil\s+and\s+gas|continental\s+shelf|offshore\s+(?:drilling|exploration))",
            re.IGNORECASE,
        ),
        "Ministry of Climate and Environment": re.compile(
            r"\b(climate|environment|biodiversity|conservation|marine\s+protected|emission|pollution)",
            re.IGNORECASE,
        ),
        "Norwegian Coast Guard": re.compile(
            r"\b(maritime\s+(?:patrol|enforcement|surveillance)|vessel\s+(?:inspection|detention|control)|fisheries\s+(?:inspection|enforcement))",
            re.IGNORECASE,
        ),
        "Ministry of Justice": re.compile(
            r"\b(legal\s+authority|investigation|law\s+enforcement|criminal\s+justice|police|prosecution)",
            re.IGNORECASE,
        ),
    },
    "Russia": {
        "Ministry of Defence": re.compile(
            r"\b(military|armed\s+forces|navy|naval|buildup|modernization|base|garrison)",
            re.IGNORECASE,
        ),
        "Rosatom": re.compile(
            r"\b(nuclear|icebreaker|Northern\s+Sea\s+Route|NSR)", re.IGNORECASE
        ),
        "Ministry of Natural Resources": re.compile(
            r"\b(natural\s+resources|mineral|continental\s+shelf|seabed|oil\s+and\s+gas|extraction)",
            re.IGNORECASE,
        ),
        "Ministry of Foreign Affairs": re.compile(
            r"\b(foreign|diplomacy|sovereignty|territorial|international)",
            re.IGNORECASE,
        ),
        "Ministry of Transport": re.compile(
            r"\b(transit|shipping|navigation\s+(?:law|regulation|permit)|maritime\s+regulation)",
            re.IGNORECASE,
        ),
    },
    "Denmark": {
        "Ministry of Foreign Affairs": re.compile(
            r"\b(foreign|diplomacy|Arctic\s+(?:strategy|policy)|Kingdom|realm)",
            re.IGNORECASE,
        ),
        "Naalakkersuisut": re.compile(
            r"\b(Greenland|self-government|Home\s+Rule|indigenous|mineral|rare\s+earth|resource\s+extraction)",
            re.IGNORECASE,
        ),
        "Danish Defence": re.compile(
            r"\b(military|defence|defense|navy|Joint\s+Arctic\s+Command|surveillance|patrol)",
            re.IGNORECASE,
        ),
        "GEUS": re.compile(
            r"\b(geological|continental\s+shelf|seabed|ocean\s+floor|bathymetric|mapping)",
            re.IGNORECASE,
        ),
    },
    "Sweden": {
        "Ministry of Foreign Affairs": re.compile(
            r"\b(foreign|Arctic\s+(?:strategy|policy)|government\s+(?:policy|strategy)|cooperation|diplomacy)",
            re.IGNORECASE,
        ),
        "Sami Parliament": re.compile(
            r"\b(S[aá]mi|indigenous|reindeer|herding|traditional\s+lands|mining\s+(?:rights|impact))",
            re.IGNORECASE,
        ),
        "Swedish Armed Forces": re.compile(
            r"\b(military|defence|defense|armed\s+forces|total\s+defence|security\s+policy|NATO)",
            re.IGNORECASE,
        ),
    },
    "Finland": {
        "Ministry of Foreign Affairs": re.compile(
            r"\b(foreign|Arctic\s+(?:strategy|policy)|cooperation|diplomacy|EU)",
            re.IGNORECASE,
        ),
        "Finnish Defence Forces": re.compile(
            r"\b(military|defence|defense|armed|border\s+guard|NATO|security)",
            re.IGNORECASE,
        ),
    },
    "Iceland": {
        "Ministry of Foreign Affairs": re.compile(
            r"\b(foreign|Arctic\s+(?:strategy|policy)|cooperation|diplomacy|parliamentary\s+resolution)",
            re.IGNORECASE,
        ),
        "Icelandic Coast Guard": re.compile(
            r"\b(maritime|coast\s+guard|patrol|SAR|search\s+and\s+rescue|vessel\s+inspection)",
            re.IGNORECASE,
        ),
        "Arctic Council Chairmanship": re.compile(
            r"\b(chairmanship|chairship|ministerial|sustainable\s+Arctic|working\s+group)",
            re.IGNORECASE,
        ),
    },
    "Canada": {
        "DND": re.compile(
            r"\b(military|defence|defense|armed\s+forces|NORAD|sovereignty\s+patrol|Arctic\s+sovereignty|navy|naval)",
            re.IGNORECASE,
        ),
        "Global Affairs Canada": re.compile(
            r"\b(foreign|diplomacy|Arctic\s+Council|cooperation|international)",
            re.IGNORECASE,
        ),
        "Transport Canada": re.compile(
            r"\b(shipping|navigation|pollution\s+prevention|maritime\s+(?:regulation|safety)|vessel\s+(?:standard|requirement))",
            re.IGNORECASE,
        ),
        "Canadian Coast Guard": re.compile(
            r"\b(coast\s+guard|icebreaker|SAR|search\s+and\s+rescue|maritime\s+patrol)",
            re.IGNORECASE,
        ),
        "DFO": re.compile(
            r"\b(fisher|aquaculture|marine\s+(?:resource|habitat|conservation)|fish\s+stock|ocean)",
            re.IGNORECASE,
        ),
        "CIRNAC": re.compile(
            r"\b(indigenous|northern\s+(?:development|affairs|community)|Inuit|First\s+Nations|self-determination)",
            re.IGNORECASE,
        ),
    },
    "China": {
        "Ministry of Foreign Affairs": re.compile(
            r"\b(foreign|diplomacy|near-Arctic|cooperation|Silk\s+Road|observer)",
            re.IGNORECASE,
        ),
        "PLA Navy": re.compile(
            r"\b(military|naval|navy|Xuelong|icebreaker|expedition)", re.IGNORECASE
        ),
    },
    "UK": {
        "Ministry of Defence": re.compile(
            r"\b(military|defence|defense|armed\s+forces|navy|naval|Joint\s+Expeditionary|NATO)",
            re.IGNORECASE,
        ),
        "Foreign Office": re.compile(
            r"\b(foreign|diplomacy|Arctic\s+(?:strategy|policy)|cooperation|international)",
            re.IGNORECASE,
        ),
        "DEFRA": re.compile(
            r"\b(environment|climate|biodiversity|conservation|marine\s+protected|emission|pollution)",
            re.IGNORECASE,
        ),
        "British Antarctic Survey": re.compile(
            r"\b(polar\s+(?:research|science)|Antarctic|ice\s+(?:sheet|core|cap)|climate\s+(?:research|monitoring))",
            re.IGNORECASE,
        ),
    },
}


def _detect_agency(country: str, sentence: str, chunk_text: str = "") -> str:
    """Try to detect agency from sentence first, then fall back to full chunk context.
    Uses strict patterns first, then soft topic-based patterns as fallback."""
    # Pass 1: strict patterns on sentence
    agencies = AGENCY_PATTERNS.get(country, {})
    for agency_name, pat in agencies.items():
        if pat.search(sentence):
            return agency_name
    # Pass 2: strict patterns on chunk context
    if chunk_text and chunk_text != sentence:
        for agency_name, pat in agencies.items():
            if pat.search(chunk_text):
                return agency_name
    # Pass 3: soft (topic-based) patterns on sentence — safe because country is confirmed
    soft = _SOFT_AGENCY_PATTERNS.get(country, {})
    for agency_name, pat in soft.items():
        if pat.search(sentence):
            return agency_name
    # Pass 4: soft patterns on chunk context
    if chunk_text and chunk_text != sentence:
        for agency_name, pat in soft.items():
            if pat.search(chunk_text):
                return agency_name
    return "(unmapped)"


def heuristic_extract(db_path: str) -> int:
    con = sqlite3.connect(db_path)
    con.row_factory = sqlite3.Row
    cur = con.cursor()

    # Clear existing objectives
    cur.execute("DELETE FROM objectives")
    cur.execute("DELETE FROM objectives_fts")

    # Pre-build source_id → URL map for country hints
    source_urls = {}
    for row in cur.execute("SELECT source_id, canonical_url FROM sources").fetchall():
        source_urls[row["source_id"]] = row["canonical_url"] or ""

    # Pre-build source_id → country hint from URL
    source_country_hints: dict[str, str | None] = {}
    for sid, url in source_urls.items():
        source_country_hints[sid] = _detect_country_from_url(url)

    hinted = sum(1 for v in source_country_hints.values() if v)
    print(
        f"Source URL hints: {hinted}/{len(source_country_hints)} sources have country hints"
    )

    # Read from parent_chunks (2048 chars) for better country/agency context.
    # Fall back to chunks table if parent_chunks doesn't exist (backward compat).
    try:
        chunks = cur.execute(
            "SELECT source_id, chunk_id, text, location FROM parent_chunks"
        ).fetchall()
        print(f"Scanning {len(chunks)} parent chunks for objective statements...")
    except Exception as e:
        log.warning("parent_chunks table not available, falling back to chunks: %s", e)
        chunks = cur.execute(
            "SELECT source_id, chunk_id, text, location FROM chunks"
        ).fetchall()
        print(f"Scanning {len(chunks)} chunks for objective statements...")

    count = 0
    seen_text = (
        set()
    )  # Deduplicate by (country, text) to allow same sentence for different countries

    for chunk in chunks:
        text = sanitize_text(chunk["text"] or "")
        source_id = chunk["source_id"]
        url_hint = source_country_hints.get(source_id)
        sentences = SENTENCE_SPLIT.split(text)

        for sent in sentences:
            sent = sanitize_text(sent.strip())
            if len(sent) < 30 or len(sent) > 500:
                continue
            if not OBJECTIVE_MARKERS.search(sent):
                continue
            if _is_false_positive(sent):
                continue

            sent_key = sent.strip().lower()

            # Detect country early so we can deduplicate by (country, text)
            country = _detect_country(sent, url_hint)
            if country == "Unknown":
                country = _detect_country(text, url_hint)

            # Reject detections that don't match a known country — prevents
            # junk values (stale detection rules, typos) from polluting the
            # objectives table. "Unknown" is allowed so cross-cutting
            # objectives (treaty text with no country owner) still land.
            if country != "Unknown" and country not in VALID_COUNTRIES:
                continue

            # Deduplicate by (country, text) — same sentence can be a valid
            # objective for different countries (e.g. "shall maintain security")
            dedup_key = (country, sent_key)
            if dedup_key in seen_text:
                continue
            seen_text.add(dedup_key)

            agency = _detect_agency(country, sent, text)
            obj_id = _obj_id(country, sent)

            cur.execute(
                "INSERT OR REPLACE INTO objectives(objective_id, country, agency, objective_text, source_id, chunk_id, location) VALUES(?,?,?,?,?,?,?)",
                (
                    obj_id,
                    country,
                    agency,
                    sent,
                    source_id,
                    chunk["chunk_id"],
                    chunk["location"],
                ),
            )
            cur.execute(
                "INSERT INTO objectives_fts(rowid, objective_text) VALUES(last_insert_rowid(), ?)",
                (sent,),
            )
            count += 1

    con.commit()
    con.close()
    return count


def main():
    parser = argparse.ArgumentParser(
        description="Build objectives registry from curated chunks"
    )
    parser.add_argument(
        "--mode", choices=["heuristic"], default="heuristic", help="Extraction mode"
    )
    args = parser.parse_args()

    if not os.path.exists(CURATED_DB_PATH):
        print(
            f"ERROR: {CURATED_DB_PATH} not found. Run init_db.py + ingest_curated.py first."
        )
        raise SystemExit(1)

    if args.mode == "heuristic":
        count = heuristic_extract(CURATED_DB_PATH)
        print(f"\nDone: extracted {count} objectives (heuristic mode)")

        # Print country breakdown
        con = sqlite3.connect(CURATED_DB_PATH)
        rows = con.execute(
            "SELECT country, COUNT(*) as cnt FROM objectives GROUP BY country ORDER BY cnt DESC"
        ).fetchall()
        con.close()
        print("\nObjectives by country:")
        for r in rows:
            print(f"  {r[0]:20s} {r[1]:5d}")


if __name__ == "__main__":
    main()
