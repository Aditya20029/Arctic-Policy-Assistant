"""Per-country and per-domain evidence coverage analysis.

Queries the curated SQLite database to produce coverage maps showing
where evidence is strong/thin. Used for health monitoring and to flag
scenarios where thin coverage may degrade answer quality.
"""

import logging
import sqlite3
from datetime import datetime

log = logging.getLogger(__name__)


def _scalar(con: sqlite3.Connection, sql: str, params: tuple = (), default: int = 0) -> int:
    row = con.execute(sql, params).fetchone()
    if row is None or row[0] is None:
        return default
    try:
        return int(row[0])
    except (TypeError, ValueError):
        return default


def compute_coverage_map(db_path: str) -> dict:
    """Compute coverage statistics from the curated database.

    Returns:
        {
            "total_sources": int,
            "total_chunks": int,
            "by_country": {country: {"sources": N, "chunks": N}},
            "by_doc_type": {doc_type: {"sources": N}},
            "by_authority_tier": {"1A": N, "1B": N, "2": N, "3": N},
            "thin_countries": [countries with < 10 sources],
            "freshness": {"sources_last_year": N, "sources_older": N},
        }
    """
    con: sqlite3.Connection | None = None
    try:
        con = sqlite3.connect(db_path)
        con.row_factory = sqlite3.Row

        # Total counts
        total_sources = _scalar(con, "SELECT COUNT(*) FROM sources")
        total_chunks = _scalar(con, "SELECT COUNT(*) FROM chunks")

        # By publisher_country
        by_country: dict[str, dict] = {}
        for row in con.execute(
            "SELECT publisher_country, COUNT(*) as cnt FROM sources "
            "WHERE publisher_country IS NOT NULL AND publisher_country != '' "
            "GROUP BY publisher_country ORDER BY cnt DESC"
        ):
            country = row["publisher_country"]
            chunk_count = _scalar(
                con,
                "SELECT COUNT(*) FROM chunks WHERE source_id IN "
                "(SELECT source_id FROM sources WHERE publisher_country = ?)",
                (country,),
            )
            by_country[country] = {"sources": row["cnt"], "chunks": chunk_count}

        # By doc_type
        by_doc_type: dict[str, dict] = {}
        for row in con.execute(
            "SELECT doc_type, COUNT(*) as cnt FROM sources "
            "WHERE doc_type IS NOT NULL AND doc_type != '' "
            "GROUP BY doc_type ORDER BY cnt DESC"
        ):
            by_doc_type[row["doc_type"]] = {"sources": row["cnt"]}

        # By authority tier
        by_tier: dict[str, int] = {}
        for row in con.execute(
            "SELECT authority_tier, COUNT(*) as cnt FROM sources "
            "WHERE authority_tier IS NOT NULL "
            "GROUP BY authority_tier"
        ):
            tier = str(row["authority_tier"])
            by_tier[tier] = row["cnt"]

        # Thin countries (< 10 sources)
        thin_countries = [c for c, stats in by_country.items() if stats["sources"] < 10]

        # Freshness — "last year" computed dynamically so the boundary doesn't go stale.
        last_year_threshold = datetime.now().year - 1
        sources_last_year = _scalar(
            con,
            "SELECT COUNT(*) FROM sources WHERE published_year >= ?",
            (last_year_threshold,),
        )
        sources_older = total_sources - sources_last_year

        return {
            "total_sources": total_sources,
            "total_chunks": total_chunks,
            "by_country": by_country,
            "by_doc_type": by_doc_type,
            "by_authority_tier": by_tier,
            "thin_countries": thin_countries,
            "freshness": {
                "sources_last_year": sources_last_year,
                "sources_older": sources_older,
            },
        }
    except Exception as e:
        log.warning("Coverage map computation failed: %s", e)
        return {"error": str(e)}
    finally:
        if con is not None:
            try:
                con.close()
            except sqlite3.Error:
                pass


def check_scenario_coverage(
    db_path: str, countries: list[str], min_sources: int = 10
) -> dict:
    """Check if scenario countries have adequate curated coverage.

    Returns per-country coverage status and flags thin coverage.
    """
    con: sqlite3.Connection | None = None
    try:
        con = sqlite3.connect(db_path)
        coverage: dict[str, dict] = {}
        thin: list[str] = []

        for country in countries:
            row = con.execute(
                "SELECT COUNT(*) FROM sources WHERE publisher_country = ?",
                (country,),
            ).fetchone()
            src_count = row[0] if row else 0

            chunk_row = con.execute(
                "SELECT COUNT(*) FROM chunks WHERE source_id IN "
                "(SELECT source_id FROM sources WHERE publisher_country = ?)",
                (country,),
            ).fetchone()
            chunk_count = chunk_row[0] if chunk_row else 0

            adequate = src_count >= min_sources
            coverage[country] = {
                "sources": src_count,
                "chunks": chunk_count,
                "adequate": adequate,
            }
            if not adequate:
                thin.append(country)

        return {
            "coverage": coverage,
            "thin_countries": thin,
            "all_adequate": len(thin) == 0,
        }
    except Exception as e:
        log.warning("Scenario coverage check failed: %s", e)
        return {"error": str(e)}
    finally:
        if con is not None:
            try:
                con.close()
            except sqlite3.Error:
                pass
