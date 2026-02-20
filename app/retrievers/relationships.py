"""
Lookup evidence-backed relationships between countries from the relationships table.
"""
import os
import sqlite3
from dataclasses import dataclass
from typing import List

from app.text_utils import sanitize_text


@dataclass
class Relationship:
    rel_id: str
    country_a: str
    country_b: str
    relationship_type: str  # ALLY, PARTNER, ADVERSARY, DISPUTE
    basis_text: str
    source_id: str


def lookup_relationships(
    db_path: str,
    countries: List[str],
) -> List[Relationship]:
    """
    Return all relationships where at least one side is in the countries list.
    """
    if not os.path.exists(db_path) or not countries:
        return []

    placeholders = ','.join('?' for _ in countries)
    norm = [c.strip() for c in countries]

    con = None
    try:
        con = sqlite3.connect(db_path)
        con.row_factory = sqlite3.Row
        rows = con.execute(
            f"""
            SELECT * FROM relationships
            WHERE country_a IN ({placeholders}) OR country_b IN ({placeholders})
            """,
            (*norm, *norm),
        ).fetchall()
    except Exception:
        return []
    finally:
        if con:
            con.close()

    return [
        Relationship(
            rel_id=r["rel_id"],
            country_a=r["country_a"],
            country_b=r["country_b"],
            relationship_type=r["relationship_type"],
            basis_text=sanitize_text(r["basis_text"]),
            source_id=r["source_id"],
        )
        for r in rows
    ]


def get_relationship_queries(
    db_path: str,
    countries: List[str],
    max_queries: int = 3,
) -> List[str]:
    """Generate targeted search queries from known bilateral relationships.

    When a scenario involves countries with DISPUTE or ADVERSARY relationships,
    generate queries that will retrieve evidence about those specific friction points.
    E.g., for Norway-Russia DISPUTE, generates "Svalbard Treaty interpretation dispute
    competing Barents Sea claims fisheries enforcement".
    """
    rels = lookup_relationships(db_path, countries)
    if not rels:
        return []

    # Prioritize adversary/dispute relationships — they're most relevant for scenario analysis
    priority = {"DISPUTE": 0, "ADVERSARY": 1, "PARTNER": 2, "ALLY": 3}
    rels.sort(key=lambda r: priority.get(r.relationship_type, 4))

    queries = []
    for r in rels[:max_queries]:
        # Use basis_text as the search query — it contains the legal/policy specifics
        if r.basis_text and len(r.basis_text) > 20:
            q = f"{r.country_a} {r.country_b} {r.basis_text}"
            queries.append(q[:300])  # cap length
    return queries


def get_allies_opponents(
    db_path: str,
    countries: List[str],
) -> dict:
    """
    Partition relationships into allies and opponents for the given countries.
    Returns {"allies": [...], "opponents": [...]}.
    """
    rels = lookup_relationships(db_path, countries)
    allies = []
    opponents = []

    for r in rels:
        entry = {
            "country_a": r.country_a,
            "country_b": r.country_b,
            "relationship_type": r.relationship_type,
            "basis_text": r.basis_text,
            "citations": [r.source_id],
        }
        if r.relationship_type in ("ALLY", "PARTNER"):
            allies.append(entry)
        elif r.relationship_type in ("ADVERSARY", "DISPUTE"):
            opponents.append(entry)

    return {"allies": allies, "opponents": opponents}
