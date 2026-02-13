"""
Explainability — Full Reasoning Chain Builder
Constructs human-readable reasoning chains for every analysis decision.
"""

import logging
from typing import Dict, Any, List

logger = logging.getLogger(__name__)


class ExplainabilityBuilder:
    """Build full reasoning chains for analysis transparency."""

    def build_chain(
        self,
        query: str,
        retrieved: List[Dict[str, Any]],
        conflicts: List[Dict[str, Any]],
        risk: Dict[str, Any],
        compliance: Dict[str, Any],
    ) -> Dict[str, Any]:
        """
        Construct a complete reasoning chain.

        Args:
            query: Original user query.
            retrieved: Documents retrieved by hybrid search.
            conflicts: Detected policy conflicts.
            risk: Risk scoring output.
            compliance: Compliance determination.

        Returns:
            Dict with step-by-step reasoning chain.
        """
        chain = {
            "query": query,
            "steps": [
                {
                    "layer": "retrieval",
                    "description": f"Retrieved {len(retrieved)} relevant documents",
                    "evidence": [r.get("id") for r in retrieved[:5]],
                },
                {
                    "layer": "conflict_detection",
                    "description": f"Found {len(conflicts)} cross-policy conflicts",
                    "evidence": conflicts[:3],
                },
                {
                    "layer": "risk_scoring",
                    "description": f"Composite risk: {risk.get('composite_score', 'N/A')} ({risk.get('risk_level', 'N/A')})",
                    "evidence": risk.get("dimensions", {}),
                },
                {
                    "layer": "compliance",
                    "description": f"Compliance: {compliance.get('compliant', 'N/A')}",
                    "evidence": compliance.get("findings", [])[:3],
                },
            ],
        }
        logger.info(f"Built reasoning chain with {len(chain['steps'])} steps")
        return chain
