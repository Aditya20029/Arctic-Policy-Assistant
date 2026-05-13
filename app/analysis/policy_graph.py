"""
Items 25 + 26: Policy Graph & Policy State Store

Builds a graph of policy relationships between countries and instruments:
  - Country → policy positions
  - Country → treaty memberships
  - Policy conflicts between countries
  - Temporal policy evolution

The policy state store caches derived policy states per country
for efficient querying during scenario analysis.

Key structures:
  - PolicyNode: Country or instrument in the graph
  - PolicyEdge: Relationship between nodes (supports, opposes, member_of, etc.)
  - PolicyGraph: Complete graph with query methods
  - PolicyStateStore: Cached policy states per country/domain
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

log = logging.getLogger(__name__)


@dataclass
class PolicyNode:
    """A node in the policy graph (country, organization, or instrument)."""

    id: str  # e.g. "Russia", "UNCLOS", "Arctic Council"
    node_type: str  # "country" | "organization" | "instrument" | "domain"
    label: str = ""
    metadata: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "node_type": self.node_type,
            "label": self.label or self.id,
            "metadata": self.metadata,
        }


@dataclass
class PolicyEdge:
    """A relationship between policy nodes."""

    source_id: str
    target_id: str
    edge_type: str  # "supports" | "opposes" | "member_of" | "party_to" |
    # "claims" | "disputes" | "supersedes" | "implements"
    strength: float = 0.5  # 0.0-1.0 strength of relationship
    confidence: float = 0.5  # 0.0-1.0 confidence in this edge
    evidence_ids: list[str] = field(default_factory=list)
    description: str = ""

    def to_dict(self) -> dict:
        return {
            "source": self.source_id,
            "target": self.target_id,
            "type": self.edge_type,
            "strength": round(self.strength, 2),
            "confidence": round(self.confidence, 2),
            "evidence_count": len(self.evidence_ids),
            "description": self.description,
        }


@dataclass
class PolicyGraph:
    """Complete policy relationship graph."""

    nodes: dict[str, PolicyNode] = field(default_factory=dict)
    edges: list[PolicyEdge] = field(default_factory=list)

    def add_node(self, node: PolicyNode) -> None:
        self.nodes[node.id] = node

    def add_edge(self, edge: PolicyEdge) -> None:
        self.edges.append(edge)

    def get_neighbors(
        self, node_id: str, edge_type: str | None = None
    ) -> list[PolicyNode]:
        """Get nodes connected to a given node, optionally filtered by edge type."""
        neighbor_ids = set()
        for edge in self.edges:
            if edge.source_id == node_id:
                if edge_type is None or edge.edge_type == edge_type:
                    neighbor_ids.add(edge.target_id)
            elif edge.target_id == node_id:
                if edge_type is None or edge.edge_type == edge_type:
                    neighbor_ids.add(edge.source_id)
        return [self.nodes[nid] for nid in neighbor_ids if nid in self.nodes]

    def get_conflicts(self, country_a: str, country_b: str) -> list[PolicyEdge]:
        """Get conflict edges between two countries."""
        return [
            e
            for e in self.edges
            if e.edge_type in ("opposes", "disputes")
            and {e.source_id, e.target_id} == {country_a, country_b}
        ]

    def get_country_positions(self, country: str) -> list[PolicyEdge]:
        """Get all policy position edges for a country."""
        return [
            e
            for e in self.edges
            if e.source_id == country
            and e.edge_type in ("supports", "claims", "opposes")
        ]

    def to_dict(self) -> dict:
        return {
            "nodes": [n.to_dict() for n in self.nodes.values()],
            "edges": [e.to_dict() for e in self.edges],
            "node_count": len(self.nodes),
            "edge_count": len(self.edges),
        }


def build_policy_graph(
    countries: list[str],
    conflicts: list[dict],
    assessments: list[dict],
    policy_timelines: dict | None = None,
) -> PolicyGraph:
    """Build a policy graph from scenario analysis results.

    Args:
        countries: Countries in the scenario.
        conflicts: Cross-country conflict dicts.
        assessments: Objective assessment dicts.
        policy_timelines: Policy timeline data per country.

    Returns:
        PolicyGraph with nodes and edges.
    """
    graph = PolicyGraph()

    # Add country nodes
    for country in countries:
        graph.add_node(
            PolicyNode(
                id=country,
                node_type="country",
                label=country,
            )
        )

    # Add edges from conflicts
    for conflict in conflicts:
        ca = conflict.get("country_a", "")
        cb = conflict.get("country_b", "")
        if ca and cb:
            graph.add_edge(
                PolicyEdge(
                    source_id=ca,
                    target_id=cb,
                    edge_type="opposes"
                    if conflict.get("tension_type") == "direct_opposition"
                    else "disputes",
                    strength={"high": 0.9, "medium": 0.6, "low": 0.3}.get(
                        conflict.get("severity", "medium"), 0.5
                    ),
                    confidence=conflict.get("conflict_confidence", 0.5),
                    evidence_ids=conflict.get("citations", []),
                    description=conflict.get("description", ""),
                )
            )

            # Add instrument nodes from legal instruments
            for instr in conflict.get("legal_instruments_involved", []):
                if instr not in graph.nodes:
                    graph.add_node(
                        PolicyNode(
                            id=instr,
                            node_type="instrument",
                            label=instr,
                        )
                    )

    # Add edges from assessments
    for assessment in assessments:
        country = assessment.get("country", "")
        verdict = assessment.get("verdict", "")
        if country and country in graph.nodes:
            obj_text = assessment.get("objective_text", "")[:100]
            if verdict in ("SATISFIED", "CONSISTENT_WITH"):
                graph.add_edge(
                    PolicyEdge(
                        source_id=country,
                        target_id=f"obj_{hash(obj_text) % 10000}",
                        edge_type="supports",
                        confidence=assessment.get("confidence", 0.5),
                        description=obj_text,
                    )
                )
            elif verdict == "CONFLICT":
                graph.add_edge(
                    PolicyEdge(
                        source_id=country,
                        target_id=f"conflict_{hash(obj_text) % 10000}",
                        edge_type="opposes",
                        confidence=assessment.get("confidence", 0.5),
                        description=obj_text,
                    )
                )

    log.info("policy_graph: nodes=%d edges=%d", len(graph.nodes), len(graph.edges))
    return graph


# ── Item 26: Policy State Store ──


@dataclass
class PolicyState:
    """Cached policy state for a country on a specific domain/topic."""

    country: str
    domain: str  # "arctic", "maritime", "defense", etc.
    current_policy_summary: str = ""
    last_updated_year: int | None = None
    source_ids: list[str] = field(default_factory=list)
    is_stale: bool = False
    supersession_chain: list[str] = field(default_factory=list)  # source_id chain

    def to_dict(self) -> dict:
        return {
            "country": self.country,
            "domain": self.domain,
            "current_policy_summary": self.current_policy_summary,
            "last_updated_year": self.last_updated_year,
            "source_count": len(self.source_ids),
            "is_stale": self.is_stale,
            "supersession_depth": len(self.supersession_chain),
        }


class PolicyStateStore:
    """In-memory cache of derived policy states per country/domain.

    Built from policy timelines and enriched evidence during pipeline execution.
    """

    def __init__(self):
        self._states: dict[tuple[str, str], PolicyState] = {}

    def set(self, state: PolicyState) -> None:
        self._states[(state.country, state.domain)] = state

    def get(self, country: str, domain: str) -> PolicyState | None:
        return self._states.get((country, domain))

    def get_all_for_country(self, country: str) -> list[PolicyState]:
        return [s for (c, _), s in self._states.items() if c == country]

    def populate_from_timelines(
        self, timelines: dict, evidence_chunks: list[dict] | None = None
    ) -> None:
        """Populate store from policy timeline data.

        Args:
            timelines: Dict mapping country → PolicyTimeline.to_dict().
            evidence_chunks: Optional evidence chunks for extracting summaries.
        """
        from datetime import datetime

        current_year = datetime.now().year

        for country, tl in timelines.items():
            entries = (
                tl.get("entries", [])
                if isinstance(tl, dict)
                else getattr(tl, "entries", [])
            )

            # Group by domain
            domain_entries: dict[str, list] = {}
            for entry in entries:
                if isinstance(entry, dict):
                    domain = entry.get("domain", "general")
                    domain_entries.setdefault(domain, []).append(entry)
                else:
                    domain = getattr(entry, "domain", "general")
                    domain_entries.setdefault(domain, []).append(entry)

            for domain, de_list in domain_entries.items():
                # Find current policy source
                [
                    e
                    for e in de_list
                    if (
                        e.get("is_current")
                        if isinstance(e, dict)
                        else getattr(e, "is_current", False)
                    )
                ]
                latest = max(
                    de_list,
                    key=lambda e: (
                        (
                            e.get("published_year", 0)
                            if isinstance(e, dict)
                            else getattr(e, "published_year", 0)
                        )
                        or 0
                    ),
                    default=None,
                )

                if latest:
                    year = (
                        latest.get("published_year")
                        if isinstance(latest, dict)
                        else getattr(latest, "published_year", None)
                    )
                    title = (
                        latest.get("title", "")
                        if isinstance(latest, dict)
                        else getattr(latest, "title", "")
                    )
                    sid = (
                        latest.get("source_id", "")
                        if isinstance(latest, dict)
                        else getattr(latest, "source_id", "")
                    )

                    self.set(
                        PolicyState(
                            country=country,
                            domain=domain,
                            current_policy_summary=title,
                            last_updated_year=year,
                            source_ids=[sid] if sid else [],
                            is_stale=(year is not None and current_year - year > 5),
                            supersession_chain=[
                                (
                                    e.get("source_id", "")
                                    if isinstance(e, dict)
                                    else getattr(e, "source_id", "")
                                )
                                for e in de_list
                            ],
                        )
                    )

    def to_dict(self) -> dict:
        return {
            "total_states": len(self._states),
            "states": [s.to_dict() for s in self._states.values()],
        }
