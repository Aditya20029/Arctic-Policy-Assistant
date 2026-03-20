"""
Treaty Knowledge Graph.

Builds a queryable graph of treaty-country-obligation relationships
from the existing sources, objectives, and treaty_signatories tables.
Exposes nodes (treaties, countries) and edges (obligations, signatories).
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field

from app.config import CURATED_DB_PATH

log = logging.getLogger(__name__)


@dataclass
class GraphNode:
    id: str
    type: str  # "treaty", "country", "agency"
    label: str
    metadata: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "type": self.type,
            "label": self.label,
            "metadata": self.metadata,
        }


@dataclass
class GraphEdge:
    source: str
    target: str
    type: str  # "signatory", "obligation", "conflict"
    label: str = ""
    metadata: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "source": self.source,
            "target": self.target,
            "type": self.type,
            "label": self.label,
            "metadata": self.metadata,
        }


@dataclass
class TreatyGraph:
    nodes: list[GraphNode] = field(default_factory=list)
    edges: list[GraphEdge] = field(default_factory=list)
    stats: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "nodes": [n.to_dict() for n in self.nodes],
            "edges": [e.to_dict() for e in self.edges],
            "stats": self.stats,
        }


def build_treaty_graph(
    db_path: str | None = None, country_filter: list[str] | None = None
) -> TreatyGraph:
    """Build the treaty knowledge graph from DB tables.

    Nodes: treaties (from sources.instrument), countries, agencies
    Edges: signatory relationships, obligation links (from objectives)
    """
    db_path = db_path or CURATED_DB_PATH
    graph = TreatyGraph()

    if not os.path.exists(db_path):
        log.warning("treaty_graph: DB not found at %s", db_path)
        return graph

    try:
        from app.db_pool import get_connection

        con = get_connection(db_path)
    except Exception as e:
        log.warning("treaty_graph: DB connection failed: %s", e)
        return graph

    treaty_nodes: dict[str, GraphNode] = {}
    country_nodes: dict[str, GraphNode] = {}
    agency_nodes: dict[str, GraphNode] = {}

    # 1. Extract treaties from sources table
    try:
        rows = con.execute(
            "SELECT DISTINCT instrument, title, country, authority_tier, doc_type FROM sources WHERE instrument IS NOT NULL AND instrument != ''"
        ).fetchall()

        for r in rows:
            inst = r["instrument"]
            if inst not in treaty_nodes:
                treaty_nodes[inst] = GraphNode(
                    id=f"treaty:{inst}",
                    type="treaty",
                    label=inst,
                    metadata={
                        "authority_tier": r["authority_tier"],
                        "doc_type": r["doc_type"],
                        "title": r["title"],
                    },
                )
            country = r["country"]
            if country and (not country_filter or country in country_filter):
                if country not in country_nodes:
                    country_nodes[country] = GraphNode(
                        id=f"country:{country}", type="country", label=country
                    )
    except Exception as e:
        log.warning("treaty_graph: sources query failed: %s", e)

    # 2. Extract signatory relationships
    try:
        sig_rows = con.execute(
            "SELECT instrument, country, status, date, notes FROM treaty_signatories"
        ).fetchall()

        for sr in sig_rows:
            country = sr["country"]
            inst = sr["instrument"]
            if country_filter and country not in country_filter:
                continue
            if country not in country_nodes:
                country_nodes[country] = GraphNode(
                    id=f"country:{country}", type="country", label=country
                )
            if inst not in treaty_nodes:
                treaty_nodes[inst] = GraphNode(
                    id=f"treaty:{inst}", type="treaty", label=inst
                )

            graph.edges.append(
                GraphEdge(
                    source=f"country:{country}",
                    target=f"treaty:{inst}",
                    type="signatory",
                    label=sr["status"] or "party",
                    metadata={
                        "date": sr["date"],
                        "notes": sr["notes"],
                        "status": sr["status"],
                    },
                )
            )
    except Exception as e:
        log.debug(
            "treaty_graph: signatories query skipped (table may not exist): %s", e
        )

    # 3. Extract obligations from objectives table
    try:
        obj_query = "SELECT country, agency, objective_text, source_id FROM objectives"
        if country_filter:
            placeholders = ",".join("?" for _ in country_filter)
            obj_query += f" WHERE country IN ({placeholders})"
            obj_rows = con.execute(obj_query, country_filter).fetchall()
        else:
            obj_rows = con.execute(obj_query).fetchall()

        # Get source -> instrument mapping
        src_instrument: dict[str, str] = {}
        try:
            inst_rows = con.execute(
                "SELECT source_id, instrument FROM sources WHERE instrument IS NOT NULL AND instrument != ''"
            ).fetchall()
            for ir in inst_rows:
                src_instrument[ir["source_id"]] = ir["instrument"]
        except Exception as e:
            log.debug("treaty_graph: instrument mapping query failed: %s", e)

        obligation_count = 0
        for obj in obj_rows:
            country = obj["country"]
            agency = obj["agency"] or "Unknown"
            source_id = obj["source_id"]

            if country not in country_nodes:
                country_nodes[country] = GraphNode(
                    id=f"country:{country}", type="country", label=country
                )

            agency_key = f"{country}:{agency}"
            if agency_key not in agency_nodes:
                agency_nodes[agency_key] = GraphNode(
                    id=f"agency:{agency_key}",
                    type="agency",
                    label=agency,
                    metadata={"country": country},
                )
                # Country -> agency edge
                graph.edges.append(
                    GraphEdge(
                        source=f"country:{country}",
                        target=f"agency:{agency_key}",
                        type="has_agency",
                        label=agency,
                    )
                )

            # Agency -> treaty obligation edge (if source maps to a treaty)
            inst = src_instrument.get(source_id)
            if inst and inst in treaty_nodes:
                graph.edges.append(
                    GraphEdge(
                        source=f"agency:{agency_key}",
                        target=f"treaty:{inst}",
                        type="obligation",
                        label=obj["objective_text"][:80]
                        if obj["objective_text"]
                        else "",
                        metadata={
                            "source_id": source_id,
                            "full_text": obj["objective_text"][:200],
                        },
                    )
                )
                obligation_count += 1

    except Exception as e:
        log.warning("treaty_graph: objectives query failed: %s", e)
        obligation_count = 0

    # 4. Extract inter-country relationships
    try:
        rel_rows = con.execute(
            "SELECT country_a, country_b, relationship_type, basis_text FROM relationships"
        ).fetchall()
        for rr in rel_rows:
            ca, cb = rr["country_a"], rr["country_b"]
            if country_filter and ca not in country_filter and cb not in country_filter:
                continue
            for c in (ca, cb):
                if c not in country_nodes:
                    country_nodes[c] = GraphNode(
                        id=f"country:{c}", type="country", label=c
                    )
            graph.edges.append(
                GraphEdge(
                    source=f"country:{ca}",
                    target=f"country:{cb}",
                    type=rr["relationship_type"] or "relationship",
                    label=rr["basis_text"][:80] if rr["basis_text"] else "",
                )
            )
    except Exception as e:
        log.debug("treaty_graph: relationships query skipped: %s", e)

    # Assemble nodes
    graph.nodes = (
        list(treaty_nodes.values())
        + list(country_nodes.values())
        + list(agency_nodes.values())
    )

    # Compute stats
    graph.stats = {
        "treaties": len(treaty_nodes),
        "countries": len(country_nodes),
        "agencies": len(agency_nodes),
        "signatory_edges": sum(1 for e in graph.edges if e.type == "signatory"),
        "obligation_edges": sum(1 for e in graph.edges if e.type == "obligation"),
        "relationship_edges": sum(
            1 for e in graph.edges if e.type in ("ally", "opponent", "relationship")
        ),
        "total_nodes": len(graph.nodes),
        "total_edges": len(graph.edges),
    }

    log.info(
        "treaty_graph: %d nodes (%d treaties, %d countries, %d agencies), %d edges",
        len(graph.nodes),
        len(treaty_nodes),
        len(country_nodes),
        len(agency_nodes),
        len(graph.edges),
    )

    return graph
