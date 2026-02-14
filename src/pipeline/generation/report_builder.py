"""
Compliance Briefing Report Builder
Generates markdown-formatted compliance briefing reports.
"""

import logging
from datetime import datetime, timezone

logger = logging.getLogger(__name__)


class ReportBuilder:
    """
    Generates a comprehensive Markdown compliance briefing
    from a ScenarioRunResult.

    Sections:
      1. Header & Classification
      2. Executive Summary
      3. Risk Assessment (with dimension breakdown)
      4. Violations by Country
      5. Cross-Country Conflicts
      6. Historical Precedents
      7. Recommendations
      8. Methodology Note
    """

    def __init__(self):
        pass

    def build(self, run_result) -> str:
        """Build complete Markdown report from ScenarioRunResult."""
        sections = []

        report = run_result.compliance_report if hasattr(run_result, 'compliance_report') else None
        evaluations = run_result.evaluations if hasattr(run_result, 'evaluations') else []
        conflicts = run_result.policy_conflicts if hasattr(run_result, 'policy_conflicts') else []
        precedents = run_result.precedents_matched if hasattr(run_result, 'precedents_matched') else []
        latencies = run_result.stage_latencies if hasattr(run_result, 'stage_latencies') else {}

        # 1. Header
        sections.append(self._build_header(run_result))

        # 2. Executive Summary
        sections.append(self._build_executive_summary(report, evaluations, conflicts))

        # 3. Risk Assessment
        sections.append(self._build_risk_assessment(report))

        # 4. Violations by Country
        sections.append(self._build_violations_section(evaluations))

        # 5. Cross-Country Conflicts
        sections.append(self._build_conflicts_section(conflicts))

        # 6. Historical Precedents
        sections.append(self._build_precedents_section(precedents))

        # 7. Recommendations
        sections.append(self._build_recommendations(report))

        # 8. Methodology
        sections.append(self._build_methodology(latencies, run_result))

        return "\n\n".join(s for s in sections if s)

    def _build_header(self, run_result):
        lines = []
        lines.append("# ARCTIC POLICY COMPLIANCE BRIEFING")
        lines.append(f"**Classification:** UNCLASSIFIED // FOR OFFICIAL USE ONLY")
        lines.append(f"**Run ID:** {run_result.run_id if hasattr(run_result, 'run_id') else 'N/A'}")
        lines.append(f"**Generated:** {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}")
        lines.append(f"**Scenario:** {run_result.scenario_prompt if hasattr(run_result, 'scenario_prompt') else 'N/A'}")
        countries = run_result.countries_analyzed if hasattr(run_result, 'countries_analyzed') else []
        if countries:
            lines.append(f"**Countries Analyzed:** {', '.join(countries)}")
        return "\n".join(lines)

    def _build_executive_summary(self, report, evaluations, conflicts):
        lines = ["## EXECUTIVE SUMMARY", ""]
        if report and hasattr(report, 'executive_summary') and report.executive_summary:
            lines.append(report.executive_summary)
        else:
            violations = sum(1 for e in evaluations if (e.evaluation if hasattr(e, 'evaluation') else e.get('evaluation', '')) == "violation")
            supports = sum(1 for e in evaluations if (e.evaluation if hasattr(e, 'evaluation') else e.get('evaluation', '')) == "support")
            lines.append(f"This analysis identified {violations} policy violation(s) and {supports} compliant finding(s) across {len(set(e.country if hasattr(e,'country') else e.get('country','') for e in evaluations))} country/countries.")
            if conflicts:
                lines.append(f"Additionally, {len(conflicts)} cross-country conflict(s) were detected.")
        return "\n".join(lines)

    def _build_risk_assessment(self, report):
        lines = ["## RISK ASSESSMENT", ""]
        if report:
            risk_level = report.risk_level if hasattr(report, 'risk_level') else "unknown"
            risk_score = report.risk_score if hasattr(report, 'risk_score') else 0
            lines.append(f"**Overall Risk Level: {risk_level.upper()} ({risk_score:.1f}/100)**")
            lines.append("")

            dimensions = report.dimensions if hasattr(report, 'dimensions') else []
            if dimensions:
                lines.append("### Risk Dimensions")
                lines.append("")
                lines.append("| Dimension | Score | Weight | Key Factors |")
                lines.append("|-----------|-------|--------|-------------|")
                for dim in dimensions:
                    if isinstance(dim, dict):
                        name = dim.get("name", "")
                        score = dim.get("score", 0)
                        weight = dim.get("weight", 0)
                        factors = "; ".join(dim.get("contributing_factors", [])[:2])
                    else:
                        name = dim.name
                        score = dim.score
                        weight = dim.weight
                        factors = "; ".join(dim.contributing_factors[:2]) if dim.contributing_factors else ""
                    lines.append(f"| {name} | {score:.0f}/100 | {weight:.1f} | {factors} |")
        else:
            lines.append("Risk assessment data not available.")
        return "\n".join(lines)

    def _build_violations_section(self, evaluations):
        violations = [e for e in evaluations if (e.evaluation if hasattr(e, 'evaluation') else e.get('evaluation', '')) == "violation"]
        if not violations:
            return "## VIOLATIONS\n\nNo violations detected."

        lines = [f"## VIOLATIONS ({len(violations)})", ""]

        # Group by country
        by_country = {}
        for v in violations:
            country = v.country if hasattr(v, 'country') else v.get('country', 'Unknown')
            by_country.setdefault(country, []).append(v)

        for country, country_violations in sorted(by_country.items()):
            lines.append(f"### {country} ({len(country_violations)} violation(s))")
            lines.append("")
            for v in country_violations:
                dept = v.department if hasattr(v, 'department') else v.get('department', '')
                conf = v.confidence if hasattr(v, 'confidence') else v.get('confidence', 0)
                rationale = v.rationale if hasattr(v, 'rationale') else v.get('rationale', '')
                vtypes = v.violation_types if hasattr(v, 'violation_types') else v.get('violation_types', [])
                lines.append(f"- **{dept or 'General'}** (confidence: {conf:.0%})")
                if vtypes:
                    lines.append(f"  Types: {', '.join(vtypes)}")
                if rationale:
                    lines.append(f"  {rationale[:200]}")
                lines.append("")

        return "\n".join(lines)

    def _build_conflicts_section(self, conflicts):
        if not conflicts:
            return "## CROSS-COUNTRY CONFLICTS\n\nNo cross-country conflicts detected."

        lines = [f"## CROSS-COUNTRY CONFLICTS ({len(conflicts)})", ""]
        for c in conflicts:
            if isinstance(c, dict):
                a = c.get("policy_a_country", "")
                b = c.get("policy_b_country", "")
                ctype = c.get("conflict_type", "")
                sev = c.get("severity", "")
                exp = c.get("explanation", "")
            else:
                a = c.policy_a_country
                b = c.policy_b_country
                ctype = c.conflict_type
                sev = c.severity
                exp = c.explanation
            lines.append(f"### {a} ⇋ {b}")
            lines.append(f"**Type:** {ctype} | **Severity:** {sev}")
            lines.append(f"{exp}")
            lines.append("")

        return "\n".join(lines)

    def _build_precedents_section(self, precedents):
        if not precedents:
            return "## HISTORICAL PRECEDENTS\n\nNo matching historical precedents found."

        lines = [f"## HISTORICAL PRECEDENTS ({len(precedents)})", ""]
        for p in precedents:
            prec = p.get("precedent", p) if isinstance(p, dict) else p
            if isinstance(prec, dict):
                title = prec.get("title", "Unknown")
                year = prec.get("year", "")
                outcome = prec.get("outcome", "")
            else:
                title = prec.title if hasattr(prec, 'title') else str(prec)
                year = prec.year if hasattr(prec, 'year') else ""
                outcome = prec.outcome if hasattr(prec, 'outcome') else ""
            relevance = p.get("relevance_score", 0) if isinstance(p, dict) else 0
            lines.append(f"- **{title}** ({year}) — Relevance: {relevance:.0%}")
            if outcome:
                lines.append(f"  Outcome: {outcome}")
            lines.append("")

        return "\n".join(lines)

    def _build_recommendations(self, report):
        lines = ["## RECOMMENDATIONS", ""]
        if report and hasattr(report, 'recommendations') and report.recommendations:
            for i, rec in enumerate(report.recommendations, 1):
                lines.append(f"{i}. {rec}")
        else:
            lines.append("No specific recommendations generated.")
        return "\n".join(lines)

    def _build_methodology(self, latencies, run_result):
        lines = ["## METHODOLOGY", ""]
        lines.append("This analysis was generated by the Arctic Policy Intelligence Engine v5 using a 15-layer pipeline:")
        lines.append("LLM query expansion → hybrid retrieval (70% FAISS vector + 30% BM25 keyword) → cross-encoder reranker → ")
        lines.append("async web search enrichment → GPT-4o-mini fact extraction → GPT-4o policy evaluation → ")
        lines.append("8-dimension weighted risk scoring, cross-country conflict detection, and historical precedent matching.")
        lines.append("")
        if latencies:
            lines.append("### Pipeline Latency")
            lines.append("")
            for stage, duration in latencies.items():
                lines.append(f"- {stage}: {duration:.2f}s" if isinstance(duration, float) else f"- {stage}: {duration}")
        lines.append("")
        lines.append("---")
        lines.append("*Arctic Policy Intelligence Engine v5 — 15-Layer Production Architecture*")
        return "\n".join(lines)
