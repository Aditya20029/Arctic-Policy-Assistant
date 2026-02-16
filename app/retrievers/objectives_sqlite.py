"""
Retrieve government agency objectives from the objectives_fts table.
"""
import os
import re
import sqlite3
from dataclasses import dataclass
from typing import List, Dict, Any

from app.retrievers.curated_sqlite import _expand_query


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


@dataclass
class Objective:
    objective_id: str
    country: str
    agency: str
    objective_text: str
    source_id: str
    chunk_id: str
    location: str


def _sanitize_fts(query: str) -> str:
    clean = _FTS_STRIP.sub(' ', query)
    tokens = [t for t in clean.split() if t.lower() not in _STOP_WORDS and len(t) > 1]
    if not tokens:
        return clean.strip() or 'policy'
    return ' OR '.join(tokens)


def retrieve_objectives(
    db_path: str,
    query: str,
    countries: List[str] | None = None,
    k: int = 20,
) -> List[Objective]:
    """
    Retrieve objectives matching query via FTS5, optionally filtered by country list.
    """
    if not os.path.exists(db_path):
        return []

    expanded = _expand_query(query)
    fts_query = _sanitize_fts(expanded)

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
            objective_text=r["objective_text"],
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
            "SELECT * FROM objectives WHERE country = ? LIMIT ?",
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
            objective_text=r["objective_text"],
            source_id=r["source_id"],
            chunk_id=r["chunk_id"],
            location=r["location"] or "",
        )
        for r in rows
    ]
