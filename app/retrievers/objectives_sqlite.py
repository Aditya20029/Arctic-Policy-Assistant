"""
Retrieve government agency objectives from the objectives_fts table.
"""

import logging
import os
import re
import sqlite3
from dataclasses import dataclass
from typing import List, Dict, Any

from app.query_expansion import expand_query as _expand_query, STOP_WORDS as _STOP_WORDS
from app.text_utils import sanitize_text

log = logging.getLogger(__name__)


_FTS_STRIP = re.compile(r"[^\w\s]", re.UNICODE)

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
    "training": ["training", "military", "exercise", "deployment", "base", "access", "rotational"],
    "access": ["access", "rights", "permission", "entry", "use", "territory"],
    # Enforcement terms
    "enforcement": ["enforcement", "patrol", "inspection", "detention", "arrest", "prosecution", "investigation"],
    "sanctions": ["sanctions", "enforcement", "penalties", "compliance", "violations", "evasion", "Treasury", "OFAC"],
    "detention": ["detention", "arrest", "enforcement", "Coast Guard", "police", "patrol", "inspection"],
    # Security terms
    "sabotage": ["sabotage", "attack", "security", "infrastructure", "critical", "investigation", "threat", "DHS"],
    "espionage": ["espionage", "intelligence", "surveillance", "security", "threat", "investigation"],
    "interference": ["interference", "jamming", "disruption", "GPS", "GNSS", "navigation", "security", "DHS"],
    # Maritime/shipping
    "vessel": ["vessel", "ship", "maritime", "shipping", "Coast Guard", "patrol", "inspection", "navigation"],
    "shipping": ["shipping", "maritime", "vessel", "commercial", "operator", "transit", "Commerce"],
    "fishing": ["fishing", "fisheries", "vessel", "quota", "stock", "enforcement", "patrol"],
    # Legal/Justice
    "investigation": ["investigation", "enforcement", "police", "prosecution", "Justice", "legal", "authority"],
    "legal": ["legal", "Justice", "law", "enforcement", "prosecution", "authority", "court"],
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
    "Treasury": ["sanctions", "financial", "enforcement", "OFAC", "money", "laundering", "evasion"],
    "Commerce": ["shipping", "operator", "commercial", "trade", "economic", "burden", "impact", "industry"],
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
    "Ministry of Justice": ["legal", "enforcement", "investigation", "police", "prosecution", "law"],
    "Norwegian Coast Guard": ["maritime", "patrol", "vessel", "inspection", "fisheries", "enforcement"],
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


def _objective_vector_search(con, query: str, countries: List[str] | None, k: int) -> Dict[str, float]:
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
    from app.retrievers.curated_sqlite import _get_query_embedding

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
            rows = con.execute("SELECT objective_id, embedding FROM objective_embeddings").fetchall()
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

    expanded = _expand_query(query)
    fts_query = _build_boosted_fts_query(expanded)
    log.debug("retrieve_objectives: fts_query_len=%d, countries=%s", len(fts_query), countries)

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
        vec_scores = _objective_vector_search(con, query, countries, fetch_k)

        # ── Reciprocal Rank Fusion (RRF) ──
        RRF_K = 60  # standard RRF constant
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

        # Sort by RRF score and take top-k
        ranked = sorted(rrf_scores.items(), key=lambda x: -x[1])[:k]

        vec_only_count = sum(1 for oid, _ in ranked if oid not in {r["objective_id"] for r in fts_rows})
        log.info(
            "retrieve_objectives: fts=%d vec=%d rrf_merged=%d vec_only=%d",
            len(fts_rows),
            len(vec_scores),
            len(ranked),
            vec_only_count,
        )

    except Exception as e:
        log.error("retrieve_objectives failed: %s | fts_query_len=%d", e, len(fts_query))
        return []

    results = []
    for oid, score in ranked:
        r = obj_data.get(oid)
        if not r:
            continue
        results.append(
            Objective(
                objective_id=r["objective_id"],
                country=r["country"],
                agency=r["agency"],
                objective_text=sanitize_text(r["objective_text"]),
                source_id=r["source_id"],
                chunk_id=r["chunk_id"],
                location=r["location"] or "",
            )
        )
    return results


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
