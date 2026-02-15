import logging
import uuid
from collections import defaultdict
from models.schemas import PolicyEvaluationResult, ConflictRecord

logger = logging.getLogger(__name__)


class ConflictDetector:
    """
    Layer 8: Cross-Country Policy Conflict Detection
    
    Compares evaluations between country pairs to find:
      - Contradictions: one country says legal, another says illegal
      - Jurisdiction disputes: overlapping territorial claims
      - Priority conflicts: different enforcement priorities
      - Cascading effects: A conflicts with B, B conflicts with C → A→C indirect
    """
    
    def __init__(self, config=None):
        self.config = config
        self.severity_threshold = config.conflict_severity_threshold if config else 0.3
        self.max_pairs = config.max_conflict_pairs if config else 100
        self.cascade_depth = config.cascade_depth if config else 3
        self.stats = {
            "pairs_analyzed": 0,
            "conflicts_found": 0,
            "cascades_detected": 0,
        }
    
    def detect(self, evaluations: list) -> list[ConflictRecord]:
        """
        Detect conflicts across all country pairs in the evaluations.
        
        Args:
            evaluations: list of PolicyEvaluationResult from the generation engine
        
        Returns:
            list of ConflictRecord describing each conflict found
        """
        if not evaluations:
            return []
        
        # Group evaluations by country
        by_country = defaultdict(list)
        for ev in evaluations:
            if ev.country:
                by_country[ev.country].append(ev)
        
        countries = list(by_country.keys())
        if len(countries) < 2:
            return []
        
        # Compare each country pair
        conflicts = []
        pairs_checked = 0
        
        for i in range(len(countries)):
            for j in range(i + 1, len(countries)):
                if pairs_checked >= self.max_pairs:
                    break
                
                country_a = countries[i]
                country_b = countries[j]
                evals_a = by_country[country_a]
                evals_b = by_country[country_b]
                
                pair_conflicts = self._compare_country_pair(
                    country_a, evals_a, country_b, evals_b
                )
                conflicts.extend(pair_conflicts)
                pairs_checked += 1
        
        self.stats["pairs_analyzed"] = pairs_checked
        self.stats["conflicts_found"] = len(conflicts)
        
        # Detect cascading conflicts
        cascades = self._detect_cascades(conflicts, countries)
        conflicts.extend(cascades)
        self.stats["cascades_detected"] = len(cascades)
        
        return conflicts
    
    def _compare_country_pair(self, country_a, evals_a, country_b, evals_b):
        """
        Compare evaluations between two countries for conflicts.
        
        Looks for:
          - Contradiction: country A says violation, country B says support (or vice versa)
          - Jurisdiction dispute: both countries claim authority over same area
          - Priority conflict: different severity assessments for same action
        """
        conflicts = []
        
        # Check for contradictions: one says violation, other says support
        a_violations = [e for e in evals_a if e.evaluation == "violation"]
        b_supports = [e for e in evals_b if e.evaluation == "support"]
        a_supports = [e for e in evals_a if e.evaluation == "support"]
        b_violations = [e for e in evals_b if e.evaluation == "violation"]
        
        # A violation + B support = contradiction
        if a_violations and b_supports:
            severity = self._calculate_severity(a_violations, b_supports)
            if severity >= self.severity_threshold:
                conflicts.append(ConflictRecord(
                    conflict_id=str(uuid.uuid4()),
                    policy_a_id=a_violations[0].statement_id if a_violations else "",
                    policy_b_id=b_supports[0].statement_id if b_supports else "",
                    policy_a_country=country_a,
                    policy_b_country=country_b,
                    conflict_type="contradiction",
                    severity=self._severity_label(severity),
                    explanation=f"{country_a} evaluates as violation while {country_b} evaluates as compliant. "
                               f"This indicates a fundamental policy disagreement between the two nations.",
                    cascading_effects=[
                        f"Diplomatic tension between {country_a} and {country_b}",
                        f"Potential escalation if enforcement actions are taken by either party",
                    ],
                    resolution_options=[
                        "Bilateral negotiation between the two countries",
                        "Referral to Arctic Council for mediation",
                        "International arbitration under UNCLOS",
                    ],
                ))
        
        # B violation + A support = contradiction (reverse direction)
        if b_violations and a_supports:
            severity = self._calculate_severity(b_violations, a_supports)
            if severity >= self.severity_threshold:
                conflicts.append(ConflictRecord(
                    conflict_id=str(uuid.uuid4()),
                    policy_a_id=b_violations[0].statement_id if b_violations else "",
                    policy_b_id=a_supports[0].statement_id if a_supports else "",
                    policy_a_country=country_b,
                    policy_b_country=country_a,
                    conflict_type="contradiction",
                    severity=self._severity_label(severity),
                    explanation=f"{country_b} evaluates as violation while {country_a} evaluates as compliant.",
                    cascading_effects=[
                        f"Potential diplomatic friction between {country_a} and {country_b}",
                    ],
                    resolution_options=[
                        "Bilateral consultation",
                        "Arctic Council mediation",
                    ],
                ))
        
        # Jurisdiction dispute: both have violations mentioning jurisdiction
        a_jurisdiction = [e for e in evals_a if any("jurisdiction" in vt or "sovereignty" in vt or "maritime" in vt for vt in (e.violation_types or []))]
        b_jurisdiction = [e for e in evals_b if any("jurisdiction" in vt or "sovereignty" in vt or "maritime" in vt for vt in (e.violation_types or []))]
        
        if a_jurisdiction and b_jurisdiction:
            conflicts.append(ConflictRecord(
                conflict_id=str(uuid.uuid4()),
                policy_a_id=a_jurisdiction[0].statement_id,
                policy_b_id=b_jurisdiction[0].statement_id,
                policy_a_country=country_a,
                policy_b_country=country_b,
                conflict_type="jurisdiction_dispute",
                severity="high",
                explanation=f"Both {country_a} and {country_b} assert jurisdiction claims that overlap or conflict.",
                cascading_effects=[
                    f"Unresolved jurisdiction claims may affect third-party operations in the area",
                    f"Risk of escalation to military posturing",
                ],
                resolution_options=[
                    "UN Commission on the Limits of the Continental Shelf (CLCS) ruling",
                    "International Court of Justice referral",
                    "Bilateral boundary agreement",
                ],
            ))
        
        # Cross-type tension: both countries have violations but with different types
        # e.g., US: military_overstep, Russia: sovereignty_violation — indicates policy friction
        if a_violations and b_violations:
            a_types = set()
            for e in a_violations:
                a_types.update(e.violation_types or [])
            b_types = set()
            for e in b_violations:
                b_types.update(e.violation_types or [])
            
            # Only flag if they have DIFFERENT violation types (same types = shared concern, not conflict)
            diff_types = a_types.symmetric_difference(b_types)
            if diff_types and a_types != b_types:
                severity = self._calculate_severity(a_violations, b_violations)
                if severity >= self.severity_threshold:
                    conflicts.append(ConflictRecord(
                        conflict_id=str(uuid.uuid4()),
                        policy_a_id=a_violations[0].statement_id,
                        policy_b_id=b_violations[0].statement_id,
                        policy_a_country=country_a,
                        policy_b_country=country_b,
                        conflict_type="cross_type_tension",
                        severity=self._severity_label(severity),
                        explanation=(
                            f"{country_a} and {country_b} both identify violations but from different policy angles: "
                            f"{country_a} cites {', '.join(a_types) if a_types else 'unspecified'}, "
                            f"while {country_b} cites {', '.join(b_types) if b_types else 'unspecified'}. "
                            f"This indicates competing policy priorities that may complicate resolution."
                        ),
                        cascading_effects=[
                            f"Competing violation frameworks may block unified Arctic Council response",
                        ],
                        resolution_options=[
                            "Joint working group to harmonize violation categorization",
                            "Multilateral framework for shared enforcement priorities",
                        ],
                    ))
        
        return conflicts
    
    def _calculate_severity(self, group_a, group_b):
        """Calculate conflict severity from evaluation confidence scores.
        
        Uses the maximum confidence from each group (not average) so a single
        high-confidence finding drives severity appropriately.
        """
        max_a = max((e.confidence for e in group_a), default=0.0)
        max_b = max((e.confidence for e in group_b), default=0.0)
        avg_a = sum(e.confidence for e in group_a) / max(len(group_a), 1)
        avg_b = sum(e.confidence for e in group_b) / max(len(group_b), 1)
        # Blend: 60% peak confidence + 40% average — rewards high-confidence findings
        return 0.6 * ((max_a + max_b) / 2) + 0.4 * ((avg_a + avg_b) / 2)
    
    def _severity_label(self, score):
        """Convert numeric severity to label."""
        if score >= 0.75: return "critical"
        if score >= 0.50: return "high"
        if score >= 0.25: return "medium"
        return "low"
    
    def _detect_cascades(self, direct_conflicts, countries):
        """
        Detect cascading conflicts: if A↔B and B↔C, flag A→C indirect cascade.
        
        Searches up to cascade_depth levels deep.
        """
        cascades = []
        
        # Build adjacency: country → set of countries it conflicts with
        conflict_graph = defaultdict(set)
        for c in direct_conflicts:
            conflict_graph[c.policy_a_country].add(c.policy_b_country)
            conflict_graph[c.policy_b_country].add(c.policy_a_country)
        
        # Build O(1) lookup set for existing conflict pairs
        existing_pairs = set()
        for c in direct_conflicts:
            existing_pairs.add((c.policy_a_country, c.policy_b_country))
            existing_pairs.add((c.policy_b_country, c.policy_a_country))
        
        # Find indirect paths
        for country_a in countries:
            visited = {country_a}
            frontier = list(conflict_graph.get(country_a, []))
            depth = 1
            
            while frontier and depth < self.cascade_depth:
                next_frontier = []
                for country_b in frontier:
                    if country_b in visited:
                        continue
                    visited.add(country_b)
                    
                    # Check country_b's neighbors
                    for country_c in conflict_graph.get(country_b, []):
                        if country_c != country_a and country_c not in visited:
                            # Found indirect cascade: A→B→C
                            # Only add if A↔C is not already a direct or cascade conflict
                            if (country_a, country_c) not in existing_pairs:
                                cascades.append(ConflictRecord(
                                    conflict_id=str(uuid.uuid4()),
                                    policy_a_id="cascade",
                                    policy_b_id="cascade",
                                    policy_a_country=country_a,
                                    policy_b_country=country_c,
                                    conflict_type="cascade",
                                    severity="medium",
                                    explanation=f"Indirect cascade: {country_a} conflicts with {country_b}, "
                                               f"and {country_b} conflicts with {country_c}, creating indirect "
                                               f"tension between {country_a} and {country_c}.",
                                    cascading_effects=[
                                        f"Regional destabilization across {country_a}, {country_b}, and {country_c}",
                                    ],
                                    resolution_options=[
                                        "Multilateral Arctic Council discussion",
                                    ],
                                ))
                                existing_pairs.add((country_a, country_c))
                                existing_pairs.add((country_c, country_a))
                            next_frontier.append(country_c)
                
                frontier = next_frontier
                depth += 1
        
        return cascades
    
    def get_stats(self) -> dict:
        return self.stats.copy()
