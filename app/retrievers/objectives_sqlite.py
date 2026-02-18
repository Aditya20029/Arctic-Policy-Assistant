"""
Retrieve government agency objectives from the objectives_fts table.
"""
import logging
import os
import re
import sqlite3
from dataclasses import dataclass
from typing import List, Dict, Any

from app.retrievers.curated_sqlite import _expand_query
from app.text_utils import sanitize_text

log = logging.getLogger(__name__)


_FTS_STRIP = re.compile(r'[^\w\s]', re.UNICODE)
_STOP_WORDS = {
    'a', 'an', 'the', 'is', 'are', 'was', 'were', 'be', 'been', 'being',
    'have', 'has', 'had', 'do', 'does', 'did', 'will', 'would', 'could',
    'should', 'may', 'might', 'shall', 'can', 'need', 'to', 'of', 'in',
    'for', 'on', 'with', 'at', 'by', 'from', 'as', 'into', 'through',
    'during', 'before', 'after', 'between', 'out', 'off', 'over', 'under',
    'and', 'or', 'if', 'while', 'about', 'what', 'which', 'who', 'whom',
    'this', 'that', 'these', 'those', 'it', 'its', 'say', 'says', 'said',
}

# Query expansion dictionary for domain-specific terms
_QUERY_EXPANSIONS = {
    # Indigenous terms - enhanced for better Sámediggi matching
    'indigenous': ['indigenous', 'Sami', 'Sámi', 'Samediggi', 'Sámediggi', 'reindeer', 'herding', 'consultation', 'self-determination', 'traditional', 'lands', 'rights', 'peoples', 'protection'],
    'sami': ['Sami', 'Sámi', 'Samediggi', 'Sámediggi', 'indigenous', 'reindeer', 'herding', 'traditional', 'rights', 'peoples', 'parliament'],
    'sámi': ['Sami', 'Sámi', 'Samediggi', 'Sámediggi', 'indigenous', 'reindeer', 'herding', 'traditional', 'rights', 'peoples', 'parliament'],
    'samediggi': ['Samediggi', 'Sámediggi', 'Sami', 'Sámi', 'parliament', 'indigenous', 'consultation', 'rights', 'reindeer', 'herding', 'peoples', 'traditional'],
    'sámediggi': ['Samediggi', 'Sámediggi', 'Sami', 'Sámi', 'parliament', 'indigenous', 'consultation', 'rights', 'reindeer', 'herding', 'peoples', 'traditional'],
    'consultation': ['consultation', 'indigenous', 'Sami', 'Sámi', 'Samediggi', 'community', 'engagement', 'participation', 'rights', 'peoples', 'involvement', 'dialogue'],
    'community': ['community', 'local', 'indigenous', 'Sami', 'peoples', 'consultation', 'participation', 'engagement', 'rights'],
    'delay': ['delay', 'postpone', 'consultation', 'review', 'reconsider', 'pause'],
    'formal': ['formal', 'official', 'consultation', 'procedure', 'process', 'rights'],
    'training': ['training', 'military', 'exercise', 'deployment', 'base', 'access', 'rotational'],
    'access': ['access', 'rights', 'permission', 'entry', 'use', 'territory'],
    
    # Enforcement terms
    'enforcement': ['enforcement', 'patrol', 'inspection', 'detention', 'arrest', 'prosecution', 'investigation'],
    'sanctions': ['sanctions', 'enforcement', 'penalties', 'compliance', 'violations', 'evasion', 'Treasury', 'OFAC'],
    'detention': ['detention', 'arrest', 'enforcement', 'Coast Guard', 'police', 'patrol', 'inspection'],
    
    # Security terms
    'sabotage': ['sabotage', 'attack', 'security', 'infrastructure', 'critical', 'investigation', 'threat', 'DHS'],
    'espionage': ['espionage', 'intelligence', 'surveillance', 'security', 'threat', 'investigation'],
    'interference': ['interference', 'jamming', 'disruption', 'GPS', 'GNSS', 'navigation', 'security', 'DHS'],
    
    # Maritime/shipping
    'vessel': ['vessel', 'ship', 'maritime', 'shipping', 'Coast Guard', 'patrol', 'inspection', 'navigation'],
    'shipping': ['shipping', 'maritime', 'vessel', 'commercial', 'operator', 'transit', 'Commerce'],
    'fishing': ['fishing', 'fisheries', 'vessel', 'quota', 'stock', 'enforcement', 'patrol'],
    
    # Legal/Justice
    'investigation': ['investigation', 'enforcement', 'police', 'prosecution', 'Justice', 'legal', 'authority'],
    'legal': ['legal', 'Justice', 'law', 'enforcement', 'prosecution', 'authority', 'court'],
}

# Agency-specific keywords for boosting
_AGENCY_KEYWORDS = {
    'DHS': ['homeland', 'security', 'critical', 'infrastructure', 'border', 'aviation', 'maritime', 'cybersecurity', 'TSA'],
    'Treasury': ['sanctions', 'financial', 'enforcement', 'OFAC', 'money', 'laundering', 'evasion'],
    'Commerce': ['shipping', 'operator', 'commercial', 'trade', 'economic', 'burden', 'impact', 'industry'],
    'Sámediggi': ['Sami', 'Sámi', 'Samediggi', 'Sámediggi', 'indigenous', 'reindeer', 'herding', 'consultation', 'traditional', 'lands', 'rights', 'peoples', 'protection', 'parliament'],
    'Ministry of Justice': ['legal', 'enforcement', 'investigation', 'police', 'prosecution', 'law'],
    'Norwegian Coast Guard': ['maritime', 'patrol', 'vessel', 'inspection', 'fisheries', 'enforcement'],
    'Coast Guard': ['maritime', 'patrol', 'vessel', 'inspection', 'SAR', 'enforcement'],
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
    clean = _FTS_STRIP.sub(' ', query)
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
        return 'policy'
    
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
    return ' OR '.join(quoted)


def retrieve_objectives(
    db_path: str,
    query: str,
    countries: List[str] | None = None,
    k: int = 20,
) -> List[Objective]:
    """
    Retrieve objectives matching query via FTS5, optionally filtered by country list.
    Uses query expansion and agency boosting for improved recall.
    """
    if not os.path.exists(db_path):
        return []

    # Build FTS query with expansion and boosting
    # Note: _build_boosted_fts_query does its own expansion internally via _expand_query_terms
    # so we only need _expand_query for thesaurus/country aliases
    expanded = _expand_query(query)
    fts_query = _build_boosted_fts_query(expanded)
    log.debug("retrieve_objectives: fts_query_len=%d, countries=%s", len(fts_query), countries)

    con = None
    try:
        con = sqlite3.connect(db_path)
        con.row_factory = sqlite3.Row
        if countries:
            placeholders = ','.join('?' for _ in countries)
            rows = con.execute(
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
                (fts_query, *[c.strip() for c in countries], k),
            ).fetchall()
        else:
            rows = con.execute(
                """
                SELECT o.objective_id, o.country, o.agency, o.objective_text,
                       o.source_id, o.chunk_id, o.location
                FROM objectives_fts f
                JOIN objectives o ON o.rowid = f.rowid
                WHERE objectives_fts MATCH ?
                ORDER BY bm25(objectives_fts)
                LIMIT ?
                """,
                (fts_query, k),
            ).fetchall()
    except Exception as e:
        log.error("retrieve_objectives FTS5 failed: %s | fts_query_len=%d", e, len(fts_query))
        return []
    finally:
        if con:
            con.close()

    return [
        Objective(
            objective_id=r["objective_id"],
            country=r["country"],
            agency=r["agency"],
            objective_text=sanitize_text(r["objective_text"]),
            source_id=r["source_id"],
            chunk_id=r["chunk_id"],
            location=r["location"] or "",
        )
        for r in rows
    ]


def retrieve_objectives_by_country(
    db_path: str,
    country: str,
    k: int = 50,
) -> List[Objective]:
    """Retrieve all objectives for a given country."""
    if not os.path.exists(db_path):
        return []

    con = None
    try:
        con = sqlite3.connect(db_path)
        con.row_factory = sqlite3.Row
        rows = con.execute(
            "SELECT objective_id, country, agency, objective_text, source_id, chunk_id, location FROM objectives WHERE country = ? LIMIT ?",
            (country, k),
        ).fetchall()
    except Exception:
        return []
    finally:
        if con:
            con.close()

    return [
        Objective(
            objective_id=r["objective_id"],
            country=r["country"],
            agency=r["agency"],
            objective_text=sanitize_text(r["objective_text"]),
            source_id=r["source_id"],
            chunk_id=r["chunk_id"],
            location=r["location"] or "",
        )
        for r in rows
    ]
