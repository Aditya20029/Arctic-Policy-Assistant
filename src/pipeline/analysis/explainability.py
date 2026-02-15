import logging
from dataclasses import dataclass, field
from pipeline.retrieval.retrieve import canonicalize_country

logger = logging.getLogger(__name__)


@dataclass
class ReasoningChain:
    """A single chain of reasoning from scenario to conclusion."""
    scenario_fact: dict = field(default_factory=dict)
    matched_policy: dict = field(default_factory=dict)
    evaluation: dict = field(default_factory=dict)
    evidence_path: list = field(default_factory=list)  # [source_doc → page → section → quote]
    confidence: float = 0.0
    contradictions: list = field(default_factory=list)
    
    def to_dict(self):
        return {
            "scenario_fact": self.scenario_fact,
            "matched_policy": self.matched_policy,
            "evaluation": self.evaluation,
            "evidence_path": self.evidence_path,
            "confidence": self.confidence,
            "contradictions": self.contradictions,
        }


class ExplainabilityEngine:
    """
    Layer 11: Explainability — Full Reasoning Chain Builder
    
    Every conclusion traces back to:
      scenario_fact → matched_policy → evaluation → evidence_quote
    
    Also detects contradictions where evidence supports both sides.
    """
    
    def __init__(self):
        self.chains = []
        self.contradictions = []
    
    def build_chains(self, run_result) -> list[ReasoningChain]:
        """
        Build reasoning chains from a ScenarioRunResult.
        
        For each evaluation, trace back through:
          - Which scenario fact triggered it
          - Which policy was matched
          - What evidence was cited
          - What the conclusion was
        """
        self.chains = []
        
        evaluations = run_result.evaluations if hasattr(run_result, 'evaluations') else []
        scenario_prompt = run_result.scenario_prompt if hasattr(run_result, 'scenario_prompt') else ""
        
        for ev in evaluations:
            # Handle both object and dict evaluations
            if isinstance(ev, dict):
                ev_dict = ev
                statement_id = ev.get("statement_id", "")
                evaluation_type = ev.get("evaluation", "uncertain")
                confidence = ev.get("confidence", 0.0)
                rationale = ev.get("rationale", "")
                citations = ev.get("citations", [])
                country = ev.get("country", "")
                department = ev.get("department", "")
            else:
                ev_dict = ev.to_dict() if hasattr(ev, 'to_dict') else ev.__dict__
                statement_id = ev.statement_id
                evaluation_type = ev.evaluation
                confidence = ev.confidence
                rationale = ev.rationale
                citations = ev.citations if hasattr(ev, 'citations') else []
                country = ev.country
                department = ev.department
            
            # Build evidence path from citations
            evidence_path = []
            if citations:
                for cite in citations:
                    evidence_path.append(str(cite))
            else:
                evidence_path.append(f"Evaluation by {country} {department}: {rationale[:100] if rationale else 'No rationale'}")
            
            chain = ReasoningChain(
                scenario_fact={"prompt": scenario_prompt[:200], "step": ev_dict.get("step_number", 1)},
                matched_policy={"statement_id": statement_id, "country": country, "department": department},
                evaluation={"type": evaluation_type, "rationale": rationale},
                evidence_path=evidence_path,
                confidence=confidence,
            )
            self.chains.append(chain)
        
        # Detect contradictions
        self.contradictions = self.detect_contradictions(self.chains)
        for contradiction in self.contradictions:
            # Mark chains involved in contradictions
            for chain in self.chains:
                sid = chain.matched_policy.get("statement_id", "")
                if sid in [contradiction.get("chain_a_id", ""), contradiction.get("chain_b_id", "")]:
                    chain.contradictions.append(contradiction)
        
        return self.chains
    
    def detect_contradictions(self, chains) -> list[dict]:
        """
        Detect where evidence supports both violation and support
        for the same policy area or country.
        """
        contradictions = []
        
        # Group chains by canonicalized country
        by_country = {}
        for chain in chains:
            raw_country = chain.matched_policy.get("country", "unknown")
            country = canonicalize_country(raw_country) if raw_country else "unknown"
            by_country.setdefault(country, []).append(chain)
        
        # Within each country, check for violation+support pairs
        for country, country_chains in by_country.items():
            violations = [c for c in country_chains if c.evaluation.get("type") == "violation"]
            supports = [c for c in country_chains if c.evaluation.get("type") == "support"]
            
            if violations and supports:
                contradictions.append({
                    "country": country,
                    "type": "intra_country_contradiction",
                    "description": f"{country} has both violation ({len(violations)}) and support ({len(supports)}) findings. "
                                  f"This may indicate nuanced policy positions or conflicting regulations.",
                    "violation_count": len(violations),
                    "support_count": len(supports),
                    "chain_a_id": violations[0].matched_policy.get("statement_id", ""),
                    "chain_b_id": supports[0].matched_policy.get("statement_id", ""),
                })
        
        # Cross-country contradictions
        countries = list(by_country.keys())
        for i in range(len(countries)):
            for j in range(i + 1, len(countries)):
                a_chains = by_country[countries[i]]
                b_chains = by_country[countries[j]]
                a_violations = any(c.evaluation.get("type") == "violation" for c in a_chains)
                b_supports = any(c.evaluation.get("type") == "support" for c in b_chains)
                
                if a_violations and b_supports:
                    contradictions.append({
                        "country_a": countries[i],
                        "country_b": countries[j],
                        "type": "cross_country_contradiction",
                        "description": f"{countries[i]} finds violations while {countries[j]} finds compliance. "
                                      f"This reflects divergent policy frameworks between the two nations.",
                    })
        
        return contradictions
    
    def get_chains(self) -> list[dict]:
        """Return all chains as dicts."""
        return [c.to_dict() for c in self.chains]
    
    def get_contradictions(self) -> list[dict]:
        return self.contradictions
