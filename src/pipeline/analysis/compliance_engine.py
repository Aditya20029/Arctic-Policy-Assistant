import logging
from collections import defaultdict
from models.schemas import ComplianceReport

logger = logging.getLogger(__name__)


class ComplianceEngine:
    """
    Assembles the final ComplianceReport from all analysis results.
    
    Aggregates evaluations, conflicts, precedents, and risk scores
    into a structured compliance report.
    """
    
    def __init__(self, config=None):
        self.config = config
    
    def assemble(self, evaluations: list, conflicts: list, precedents: list,
                 risk_result=None, run_id: str = "") -> ComplianceReport:
        """
        Assemble final compliance report from all analysis components.
        """
        # Count evaluations by type
        violations = [e for e in evaluations if e.evaluation == "violation"]
        supports = [e for e in evaluations if e.evaluation == "support"]
        uncertain = [e for e in evaluations if e.evaluation == "uncertain"]
        
        # Identify affected US departments
        us_departments = self._get_us_departments(evaluations)
        
        # Build dimensions list
        dimensions = []
        if risk_result and hasattr(risk_result, 'dimensions'):
            dimensions = [d.to_dict() if hasattr(d, 'to_dict') else d for d in risk_result.dimensions]
        
        # Build recommendations
        recommendations = []
        if risk_result and hasattr(risk_result, 'recommendations'):
            recommendations = risk_result.recommendations
        
        # Generate executive summary
        risk_level = risk_result.risk_level if risk_result else self._estimate_risk_level(evaluations, conflicts)
        risk_score = risk_result.overall_score if risk_result else 0.0
        
        executive_summary = self._generate_executive_summary(
            violations, supports, uncertain, conflicts, precedents, risk_level
        )
        
        # Serialize evaluations and conflicts
        eval_dicts = [e.to_dict() if hasattr(e, 'to_dict') else e.__dict__ for e in evaluations]
        conflict_dicts = [c.to_dict() if hasattr(c, 'to_dict') else c.__dict__ for c in conflicts]
        
        return ComplianceReport(
            run_id=run_id,
            risk_level=risk_level,
            risk_score=risk_score,
            total_violations=len(violations),
            total_supports=len(supports),
            us_departments_affected=us_departments,
            executive_summary=executive_summary,
            dimensions=dimensions,
            recommendations=recommendations,
            evaluations=eval_dicts,
            conflicts=conflict_dicts,
            precedents=precedents,
        )
    
    def _get_us_departments(self, evaluations):
        """Extract unique US departments from evaluations."""
        departments = set()
        us_aliases = {"united states", "us", "u.s.", "usa"}
        for e in evaluations:
            if e.country and e.country.lower() in us_aliases:
                if e.department:
                    departments.add(e.department)
        
        if not departments:
            # Infer from evaluation context
            dept_keywords = {
                "Department of Defense": ["military", "naval", "navy", "defense", "armed"],
                "Department of State": ["diplomatic", "treaty", "bilateral", "foreign"],
                "Coast Guard": ["coast guard", "maritime", "vessel", "patrol", "shipping"],
                "NOAA": ["environmental", "ocean", "climate", "research", "scientific"],
                "Department of Interior": ["resource", "drilling", "mineral", "continental shelf"],
                "Department of Homeland Security": ["security", "border", "surveillance"],
            }
            for e in evaluations:
                if e.country and e.country.lower() in us_aliases:
                    rationale_lower = (e.rationale or "").lower()
                    for dept, keywords in dept_keywords.items():
                        if any(kw in rationale_lower for kw in keywords):
                            departments.add(dept)
        
        return sorted(departments)
    
    def _estimate_risk_level(self, evaluations, conflicts):
        """Fallback risk level estimation when RiskScoringEngine not used."""
        violations = sum(1 for e in evaluations if e.evaluation == "violation")
        if violations >= 5 or len(conflicts) >= 3:
            return "critical"
        if violations >= 3 or len(conflicts) >= 2:
            return "high"
        if violations >= 1 or len(conflicts) >= 1:
            return "medium"
        return "low"
    
    def _generate_executive_summary(self, violations, supports, uncertain, conflicts, precedents, risk_level):
        """Generate executive summary — LLM-powered with template fallback."""
        # Build structured context for LLM
        template_summary = self._template_summary(violations, supports, uncertain, conflicts, precedents, risk_level)
        
        # Try LLM-generated summary for richer, actionable output
        try:
            import os
            api_key = os.environ.get("OPENAI_API_KEY", "")
            if not api_key or len(api_key) < 10:
                return template_summary
            
            from openai import OpenAI
            from utils.retry import retry_with_backoff
            if not hasattr(self, '_llm_client') or self._llm_client is None:
                self._llm_client = OpenAI(timeout=60.0)
            
            # Build concise context block
            v_countries = defaultdict(list)
            for v in violations:
                if v.country:
                    rationale = v.rationale[:150] if v.rationale else ""
                    v_countries[v.country].append(rationale)
            
            conflict_text = ""
            for c in conflicts[:3]:
                conflict_text += f"- {c.policy_a_country} vs {c.policy_b_country}: {c.conflict_type}\n"
            
            context = f"""Risk Level: {risk_level.upper()}
Violations: {len(violations)} | Supports: {len(supports)} | Uncertain: {len(uncertain)}
Conflicts: {len(conflicts)}
Precedents: {len(precedents)}

Violations by country:
"""
            for country, rationales in v_countries.items():
                context += f"  {country}: {rationales[0]}\n"
            if conflict_text:
                context += f"\nConflicts:\n{conflict_text}"
            
            response = self._llm_client.chat.completions.create(
                model="gpt-4o-mini",
                temperature=0.3,
                max_tokens=300,
                messages=[
                    {"role": "system", "content": "Write a 3-4 sentence executive briefing summary for a National Security Council audience. Be specific about which countries are affected and what actions are recommended. Do not use markdown."},
                    {"role": "user", "content": context},
                ],
            )
            llm_summary = response.choices[0].message.content.strip()
            usage = getattr(response, 'usage', None)
            input_tokens = usage.prompt_tokens if usage else len(context) // 4
            output_tokens = usage.completion_tokens if usage else len(llm_summary) // 4
            self._last_summary_cost = {
                "model": "gpt-4o-mini",
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
            }
            logger.info("Executive summary LLM cost: %d input, %d output tokens", input_tokens, output_tokens)
            if len(llm_summary) > 50:
                return llm_summary
        except Exception as e:
            logger.debug(f"LLM summary failed, using template: {e}")
        
        return template_summary
    
    def _template_summary(self, violations, supports, uncertain, conflicts, precedents, risk_level):
        """Fallback template-based executive summary."""
        parts = []
        
        parts.append(f"Risk Assessment: {risk_level.upper()}")
        parts.append(f"Analysis identified {len(violations)} policy violation(s), "
                     f"{len(supports)} compliant finding(s), and {len(uncertain)} uncertain evaluation(s).")
        
        if conflicts:
            countries_in_conflict = set()
            for c in conflicts:
                countries_in_conflict.add(c.policy_a_country)
                countries_in_conflict.add(c.policy_b_country)
            parts.append(f"{len(conflicts)} cross-country conflict(s) detected involving "
                        f"{', '.join(sorted(countries_in_conflict))}.")
        
        if precedents:
            parts.append(f"{len(precedents)} historical precedent(s) matched, "
                        f"providing context for resolution strategies.")
        
        countries_violated = defaultdict(int)
        for v in violations:
            if v.country:
                countries_violated[v.country] += 1
        if countries_violated:
            breakdown = ", ".join(f"{c}: {n}" for c, n in sorted(countries_violated.items(), key=lambda x: -x[1]))
            parts.append(f"Violations by country: {breakdown}.")
        
        return " ".join(parts)
