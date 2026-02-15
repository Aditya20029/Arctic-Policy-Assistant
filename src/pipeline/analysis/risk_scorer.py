import logging
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)


DEFAULT_WEIGHTS = {
    "sovereignty": 5.0,
    "treaty_compliance": 4.5,
    "military_escalation": 4.0,
    "cross_border_cascade": 4.0,
    "maritime_jurisdiction": 3.5,
    "environmental": 3.5,
    "diplomatic": 3.0,
    "economic": 2.5,
}


@dataclass
class RiskDimension:
    name: str = ""
    weight: float = 0.0
    score: float = 0.0  # 0-100
    contributing_factors: list = field(default_factory=list)
    description: str = ""
    
    def to_dict(self):
        return {
            "name": self.name, "weight": self.weight, "score": self.score,
            "contributing_factors": self.contributing_factors,
            "description": self.description,
        }


@dataclass
class RiskScoreResult:
    overall_score: float = 0.0  # 0-100
    risk_level: str = "low"  # critical/high/medium/low
    dimensions: list = field(default_factory=list)
    recommendations: list = field(default_factory=list)
    
    def to_dict(self):
        return {
            "overall_score": self.overall_score, "risk_level": self.risk_level,
            "dimensions": [d.to_dict() if hasattr(d, 'to_dict') else d for d in self.dimensions],
            "recommendations": self.recommendations,
        }


class RiskScoringEngine:
    """
    Layer 9: 8-Dimension Weighted Risk Scoring
    
    Dimensions (default weights):
      sovereignty (5.0), treaty_compliance (4.5), military_escalation (4.0),
      cross_border_cascade (4.0), maritime_jurisdiction (3.5),
      environmental (3.5), diplomatic (3.0), economic (2.5)
    
    Each dimension scored 0-100. Overall = weighted average.
    Risk level: ≥75 critical, ≥50 high, ≥25 medium, <25 low.
    """
    
    def __init__(self, weights=None, config=None):
        self.weights = weights or DEFAULT_WEIGHTS.copy()
        self.config = config
    
    def score(self, evaluations: list, conflicts: list = None, precedents: list = None) -> RiskScoreResult:
        """
        Calculate risk across all 8 dimensions.
        
        Args:
            evaluations: list of PolicyEvaluationResult
            conflicts: list of ConflictRecord
            precedents: list of matched precedent dicts
        
        Returns:
            RiskScoreResult with overall score, dimensions, and recommendations
        """
        conflicts = conflicts or []
        precedents = precedents or []
        
        dims = []
        dims.append(self._score_sovereignty(evaluations, conflicts))
        dims.append(self._score_treaty(evaluations, conflicts))
        dims.append(self._score_military(evaluations))
        dims.append(self._score_cascade(conflicts))
        dims.append(self._score_maritime(evaluations, conflicts))
        dims.append(self._score_environmental(evaluations))
        dims.append(self._score_diplomatic(evaluations, conflicts, precedents))
        dims.append(self._score_economic(evaluations))
        
        # Weighted average
        total_weight = sum(d.weight for d in dims)
        if total_weight > 0:
            overall = sum(d.score * d.weight for d in dims) / total_weight
        else:
            overall = 0.0
        
        # ── Structural severity assessment ──────────────────────
        # The weighted average across 8 dimensions dilutes scores when only
        # 2-3 dimensions are affected. We detect strong structural signals
        # and enforce minimum risk floors so high-severity scenarios are not
        # understated by inactive dimensions.
        all_violations = [e for e in evaluations if e.evaluation == "violation"]
        violation_countries = set(e.country for e in all_violations if e.country)
        high_conf_violations = [e for e in all_violations if e.confidence >= 0.75]
        active_dims = sum(1 for d in dims if d.score > 0)
        peak_dim = max((d.score for d in dims), default=0)
        
        # Count severity signals
        severity_signals = 0
        if len(all_violations) >= 2: severity_signals += 1
        if len(all_violations) >= 4: severity_signals += 1
        if len(violation_countries) >= 2: severity_signals += 1
        if len(violation_countries) >= 3: severity_signals += 1
        if len(high_conf_violations) >= 2: severity_signals += 1
        if len(conflicts) >= 1: severity_signals += 1
        if len(conflicts) >= 2: severity_signals += 1
        if active_dims >= 3: severity_signals += 1
        if active_dims >= 5: severity_signals += 1
        if peak_dim >= 60: severity_signals += 1
        
        # Enforce minimum risk floors based on severity signals AND base score.
        # Both conditions must be met — signal count alone can be inflated by
        # many low-severity violations, and base score alone is diluted by
        # inactive dimensions.
        if severity_signals >= 6 and overall >= 40:
            overall = max(overall, 75.0)
        elif severity_signals >= 4 and overall >= 25:
            overall = max(overall, 50.0)
        elif severity_signals >= 2 and overall >= 15:
            overall = max(overall, 25.0)
        
        risk_level = self._level(overall)
        recommendations = self._generate_recommendations(dims)
        
        return RiskScoreResult(
            overall_score=round(overall, 1),
            risk_level=risk_level,
            dimensions=dims,
            recommendations=recommendations,
        )
    
    def _score_sovereignty(self, evaluations, conflicts):
        """Score based on sovereignty violations and disputes."""
        score = 0
        factors = []
        
        # 1. Explicit violation types
        sov_violations = [e for e in evaluations if e.evaluation == "violation" and 
                          any(t in (e.violation_types or []) for t in ["sovereignty_violation", "territorial_dispute"])]
        if sov_violations:
            score += min(len(sov_violations) * 30, 80)
            factors.append(f"{len(sov_violations)} sovereignty violation(s) detected")
        
        # 2. Rationale keywords (broader match)
        sov_keywords = [
            "sovereignty", "territorial", "sovereign", "national claim", "passage", 
            "jurisdiction", "control", "access", "permit", "unauthorized", "border",
            "exclusive", "internal waters"
        ]
        sov_rationale = [e for e in evaluations if e.evaluation == "violation" and
                         any(kw in (e.rationale or "").lower() for kw in sov_keywords)]
        
        # Avoid double counting if already caught by violation type
        new_rationale_hits = [e for e in sov_rationale if e not in sov_violations]
        if new_rationale_hits:
            score += min(len(new_rationale_hits) * 20, 60)
            factors.append(f"{len(new_rationale_hits)} violation(s) implying sovereignty issues")
            
        # 3. Cross-dimension impact: Military overstep implies sovereignty risk
        mil_violations = [e for e in evaluations if e.evaluation == "violation" and 
                          "military_overstep" in (e.violation_types or [])]
        if mil_violations and not sov_violations and not new_rationale_hits:
            score += 20
            factors.append("Military violations imply sovereignty risk")
        
        # 4. Conflicts
        if conflicts:
            score += 15
            factors.append(f"{len(conflicts)} active conflict(s) heighten sovereignty risk")
        
        score = min(score, 100)
        return RiskDimension(
            name="sovereignty", weight=self.weights.get("sovereignty", 5.0),
            score=score, contributing_factors=factors,
            description="Territorial sovereignty and national claims"
        )

    def _score_treaty(self, evaluations, conflicts):
        """Score based on treaty compliance violations."""
        score = 0
        factors = []
        
        treaty_violations = [e for e in evaluations if e.evaluation == "violation" and
                            any("treaty" in vt for vt in (e.violation_types or []))]
        if treaty_violations:
            score += min(len(treaty_violations) * 25, 70)
            factors.append(f"{len(treaty_violations)} treaty breach(es)")
        
        treaty_keywords = ["treaty", "unclos", "agreement", "convention", "protocol", "obligation", "international law", "article"]
        treaty_rationale = [e for e in evaluations if e.evaluation == "violation" and
                           any(kw in (e.rationale or "").lower() for kw in treaty_keywords)]
        new_hits = [e for e in treaty_rationale if e not in treaty_violations]
        if new_hits:
            score += min(len(new_hits) * 20, 50)
            factors.append(f"{len(new_hits)} violation(s) with treaty context")
        
        all_violations = [e for e in evaluations if e.evaluation == "violation"]
        avg_conf = sum(e.confidence for e in all_violations) / max(len(all_violations), 1) if all_violations else 0
        if avg_conf > 0.7:
            score += 20
            factors.append(f"High average violation confidence ({avg_conf:.0%})")
        
        score = min(score, 100)
        return RiskDimension(
            name="treaty_compliance", weight=self.weights.get("treaty_compliance", 4.5),
            score=score, contributing_factors=factors,
            description="Compliance with international treaties and agreements"
        )
    
    def _score_military(self, evaluations):
        """Score based on military escalation risk."""
        score = 0
        factors = []
        
        military_violations = [e for e in evaluations if e.evaluation == "violation" and
                              any("military" in vt for vt in (e.violation_types or []))]
        if military_violations:
            score += min(len(military_violations) * 35, 85)
            factors.append(f"{len(military_violations)} military overstep(s)")
        
        military_keywords = ["military", "naval", "weapon", "submarine", "fleet", "deploy", "armed", "icebreaker", "escort", "patrol"]
        mil_rationale = [e for e in evaluations if e.evaluation == "violation" and
                        any(kw in (e.rationale or "").lower() for kw in military_keywords)]
        new_mil = [e for e in mil_rationale if e not in military_violations]
        if new_mil:
            score += min(len(new_mil) * 25, 65)
            factors.append(f"{len(new_mil)} violation(s) with military context")
        
        mil_mentions = sum(1 for e in evaluations if any(kw in (e.rationale or "").lower() for kw in military_keywords))
        if mil_mentions > 2:
            score += 15
            factors.append(f"Significant military context ({mil_mentions} mentions)")
        
        score = min(score, 100)
        return RiskDimension(
            name="military_escalation", weight=self.weights.get("military_escalation", 4.0),
            score=score, contributing_factors=factors,
            description="Risk of military confrontation or escalation"
        )
    
    def _score_cascade(self, conflicts):
        """Score based on cross-border cascade effects."""
        score = 0
        factors = []
        
        cascades = [c for c in conflicts if c.conflict_type == "cascade"]
        direct = [c for c in conflicts if c.conflict_type != "cascade"]
        
        if cascades:
            score += min(len(cascades) * 25, 60)
            factors.append(f"{len(cascades)} cascading conflict(s)")
        if direct:
            score += min(len(direct) * 15, 40)
            factors.append(f"{len(direct)} direct conflict(s)")
        
        critical = [c for c in conflicts if c.severity == "critical"]
        if critical:
            score += 20
            factors.append(f"{len(critical)} critical-severity conflict(s)")
        
        score = min(score, 100)
        return RiskDimension(
            name="cross_border_cascade", weight=self.weights.get("cross_border_cascade", 4.0),
            score=score, contributing_factors=factors,
            description="Risk of conflicts cascading across multiple nations"
        )
    
    def _score_maritime(self, evaluations, conflicts):
        """Score based on maritime jurisdiction disputes."""
        score = 0
        factors = []
        
        maritime_violations = [e for e in evaluations if e.evaluation == "violation" and
                              any("maritime" in vt or "jurisdiction" in vt for vt in (e.violation_types or []))]
        if maritime_violations:
            score += min(len(maritime_violations) * 25, 70)
            factors.append(f"{len(maritime_violations)} maritime jurisdiction issue(s)")
        
        maritime_keywords = ["maritime", "jurisdiction", "eez", "territorial waters", "sea route",
                            "continental shelf", "passage", "fishing", "transit", "navigation"]
        maritime_rationale = [e for e in evaluations if e.evaluation == "violation" and
                            any(kw in (e.rationale or "").lower() for kw in maritime_keywords)]
        new_mar = [e for e in maritime_rationale if e not in maritime_violations]
        if new_mar:
            score += min(len(new_mar) * 20, 50)
            factors.append(f"{len(new_mar)} violation(s) with maritime context")
        
        juris_conflicts = [c for c in conflicts if c.conflict_type == "jurisdiction_dispute"]
        if juris_conflicts:
            score += min(len(juris_conflicts) * 20, 40)
            factors.append(f"{len(juris_conflicts)} jurisdiction dispute(s)")
        
        score = min(score, 100)
        return RiskDimension(
            name="maritime_jurisdiction", weight=self.weights.get("maritime_jurisdiction", 3.5),
            score=score, contributing_factors=factors,
            description="Maritime boundary and jurisdiction disputes"
        )
    
    def _score_environmental(self, evaluations):
        """Score based on environmental compliance."""
        score = 0
        factors = []
        
        env_violations = [e for e in evaluations if e.evaluation == "violation" and
                         "environmental_non_compliance" in (e.violation_types or [])]
        if env_violations:
            score += min(len(env_violations) * 30, 80)
            factors.append(f"{len(env_violations)} environmental violation(s)")
        
        env_keywords = [
            "environmental", "pollution", "ecosystem", "wildlife", "polar code", 
            "arctic environment", "weapons testing", "contamination", "drilling", 
            "oil spill", "conservation", "marine life", "impact assessment", "damage"
        ]
        env_rationale = [e for e in evaluations if e.evaluation == "violation" and
                        any(kw in (e.rationale or "").lower() for kw in env_keywords)]
        new_env = [e for e in env_rationale if e not in env_violations]
        if new_env:
            score += min(len(new_env) * 20, 60)
            factors.append(f"{len(new_env)} violation(s) with environmental context")
            
        score = min(score, 100)
        return RiskDimension(
            name="environmental", weight=self.weights.get("environmental", 3.5),
            score=score, contributing_factors=factors,
            description="Environmental protection and compliance"
        )
    
    def _score_diplomatic(self, evaluations, conflicts, precedents):
        """Score based on diplomatic risk."""
        score = 0
        factors = []
        
        if conflicts:
            countries_involved = set()
            for c in conflicts:
                countries_involved.add(c.policy_a_country)
                countries_involved.add(c.policy_b_country)
            score += min(len(countries_involved) * 10, 50)
            factors.append(f"{len(countries_involved)} countries in conflict")
        
        # Historical precedents with bad outcomes increase diplomatic risk
        escalated = [p for p in precedents if p.get("precedent", {}).get("outcome", "").lower() in 
                     ("escalated_to_court", "diplomatic_incident", "military_response")]
        if escalated:
            score += 20
            factors.append(f"Historical precedents suggest escalation risk")
        
        all_violations = [e for e in evaluations if e.evaluation == "violation"]
        if len(all_violations) >= 3:
            score += 15
            factors.append(f"{len(all_violations)} total violations raise diplomatic concerns")
        
        score = min(score, 100)
        return RiskDimension(
            name="diplomatic", weight=self.weights.get("diplomatic", 3.0),
            score=score, contributing_factors=factors,
            description="Diplomatic relations and cooperation risk"
        )
    
    def _score_economic(self, evaluations):
        """Score based on economic impact."""
        score = 0
        factors = []
        
        # Economic keywords in evaluations
        econ_keywords = ["economic", "trade", "sanctions", "shipping", "resource", "oil", "gas", "mineral", "fishing"]
        econ_count = sum(1 for e in evaluations if any(kw in (e.rationale or "").lower() for kw in econ_keywords))
        if econ_count > 0:
            score += min(econ_count * 10, 50)
            factors.append(f"Economic implications in {econ_count} evaluation(s)")
        
        violations = [e for e in evaluations if e.evaluation == "violation"]
        if len(violations) >= 2:
            score += 15
            factors.append("Multiple violations may trigger economic consequences")
        
        score = min(score, 100)
        return RiskDimension(
            name="economic", weight=self.weights.get("economic", 2.5),
            score=score, contributing_factors=factors,
            description="Economic impact and trade implications"
        )
    
    def _level(self, score):
        if score >= 75: return "critical"
        if score >= 50: return "high"
        if score >= 25: return "medium"
        return "low"
    
    def _generate_recommendations(self, dimensions):
        """Generate actionable recommendations for high-scoring dimensions."""
        recs = []
        for dim in sorted(dimensions, key=lambda d: d.score, reverse=True):
            if dim.score < 40:
                continue
            
            rec_map = {
                "sovereignty": f"URGENT: Address sovereignty concerns ({dim.score:.0f}/100). Recommend immediate diplomatic consultation with affected nations.",
                "treaty_compliance": f"HIGH: Treaty compliance issues detected ({dim.score:.0f}/100). Review obligations under UNCLOS, Arctic Council agreements, and bilateral treaties.",
                "military_escalation": f"ALERT: Military escalation risk ({dim.score:.0f}/100). Recommend de-escalation channels and confidence-building measures.",
                "cross_border_cascade": f"WARNING: Cross-border cascade risk ({dim.score:.0f}/100). Multiple nations affected — coordinate multilateral response.",
                "maritime_jurisdiction": f"REVIEW: Maritime jurisdiction dispute ({dim.score:.0f}/100). Consider CLCS ruling timeline and interim measures.",
                "environmental": f"ACTION: Environmental compliance gaps ({dim.score:.0f}/100). Review Arctic Environmental Protection Strategy obligations.",
                "diplomatic": f"ENGAGE: Diplomatic risk elevated ({dim.score:.0f}/100). Recommend Arctic Council emergency consultation.",
                "economic": f"MONITOR: Economic implications ({dim.score:.0f}/100). Assess impact on Arctic shipping, resource extraction, and trade.",
            }
            
            if dim.name in rec_map:
                recs.append(rec_map[dim.name])
        
        return recs
    
    def add_dimension(self, name, scorer_fn, weight=1.0):
        """Add a custom risk dimension."""
        self.weights[name] = weight
