"""
Layer 9: 8-Dimension Weighted Risk Scoring
Computes a composite risk score across eight policy dimensions.
"""

import logging
from typing import Dict, Any, List

logger = logging.getLogger(__name__)

# Default dimension weights (must sum to 1.0)
DEFAULT_WEIGHTS = {
    "regulatory": 0.20,
    "operational": 0.15,
    "financial": 0.15,
    "reputational": 0.10,
    "legal": 0.15,
    "security": 0.10,
    "compliance": 0.10,
    "strategic": 0.05,
}


class RiskScorer:
    """Compute 8-dimension weighted risk scores."""

    def __init__(self, weights: Dict[str, float] = None):
        self.weights = weights or DEFAULT_WEIGHTS
        assert abs(sum(self.weights.values()) - 1.0) < 0.01, "Weights must sum to 1.0"

    def score(self, analysis: Dict[str, Any]) -> Dict[str, Any]:
        """
        Compute composite risk score.

        Args:
            analysis: Dict with dimension-level risk assessments.

        Returns:
            Dict with per-dimension scores, composite score, and risk level.
        """
        dimension_scores = {}
        for dim, weight in self.weights.items():
            raw = analysis.get(dim, 0.0)
            dimension_scores[dim] = {"raw": raw, "weighted": raw * weight}

        composite = sum(d["weighted"] for d in dimension_scores.values())
        risk_level = self._classify(composite)

        return {
            "dimensions": dimension_scores,
            "composite_score": round(composite, 4),
            "risk_level": risk_level,
        }

    @staticmethod
    def _classify(score: float) -> str:
        """Classify composite score into a risk level."""
        if score >= 0.75:
            return "critical"
        elif score >= 0.50:
            return "high"
        elif score >= 0.25:
            return "medium"
        return "low"
