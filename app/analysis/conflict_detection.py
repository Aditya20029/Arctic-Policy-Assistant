"""
Structured cross-country conflict detection.

Detects tensions between countries based on assessment verdicts:
- Country A has CONFLICT on an objective that Country B has SATISFIED (direct opposition)
- Both countries have CONFLICT on related objectives (shared friction point)
- Multiple countries affected by the same action domain (military, economic, etc.)
"""
import logging
from dataclasses import dataclass
from itertools import combinations

from app.text_utils import sanitize_text, safe_truncate

log = logging.getLogger(__name__)


@dataclass
class CrossCountryConflict:
    country_a: str
    country_b: str
    tension_type: str  # "direct_opposition" | "shared_friction" | "domain_clash"
    description: str
    severity: str  # "low" | "medium" | "high"
    citations: list[str]

    def to_dict(self) -> dict:
        return {
            "country_a": self.country_a,
            "country_b": self.country_b,
            "tension_type": self.tension_type,
            "description": self.description,
            "severity": self.severity,
            "citations": self.citations,
        }


@dataclass
class PolicyGap:
    description: str
    countries_affected: list[str]
    domain: str

    def to_dict(self) -> dict:
        return {
            "description": self.description,
            "countries_affected": self.countries_affected,
            "domain": self.domain,
        }


def detect_cross_country_conflicts(
    assessments: list[dict],
    actions: list[dict] | None = None,
) -> list[CrossCountryConflict]:
    """
    Detect cross-country tensions from assessment verdicts.

    Strategy:
    1. Direct opposition: A has CONFLICT where B has SATISFIED on overlapping objectives
    2. Shared friction: Both A and B have CONFLICTs on related topics
    3. Domain clash: Multiple countries with CONFLICTs in the same action domain
    """
    conflicts: list[CrossCountryConflict] = []

    # Group by country
    by_country: dict[str, list[dict]] = {}
    for a in assessments:
        country = a.get("country", "")
        if country:
            by_country.setdefault(country, []).append(a)

    countries = list(by_country.keys())
    if len(countries) < 2:
        return []

    # 1. Direct opposition: A-CONFLICT vs B-SATISFIED
    for c_a, c_b in combinations(countries, 2):
        a_conflicts = [a for a in by_country[c_a] if a.get("verdict") == "CONFLICT"]
        b_satisfied = [a for a in by_country[c_b] if a.get("verdict") == "SATISFIED"]
        b_conflicts = [a for a in by_country[c_b] if a.get("verdict") == "CONFLICT"]
        a_satisfied = [a for a in by_country[c_a] if a.get("verdict") == "SATISFIED"]

        # A has conflict, B has satisfaction → direct opposition
        if a_conflicts and b_satisfied:
            cites = []
            for a in a_conflicts[:2]:
                cites.extend(a.get("citations", []))
            for a in b_satisfied[:2]:
                cites.extend(a.get("citations", []))

            severity = "high" if len(a_conflicts) >= 2 else "medium"
            a_obj = safe_truncate(sanitize_text(a_conflicts[0].get("objective_text", "")), 80)
            b_obj = safe_truncate(sanitize_text(b_satisfied[0].get("objective_text", "")), 80)

            conflicts.append(CrossCountryConflict(
                country_a=c_a,
                country_b=c_b,
                tension_type="direct_opposition",
                description=(
                    f"{c_a} objectives conflict with the scenario while {c_b} objectives are satisfied. "
                    f"{c_a}: \"{a_obj}...\" vs {c_b}: \"{b_obj}...\""
                ),
                severity=severity,
                citations=list(set(cites))[:4],
            ))

        # Check reverse direction too
        if b_conflicts and a_satisfied:
            cites = []
            for a in b_conflicts[:2]:
                cites.extend(a.get("citations", []))
            for a in a_satisfied[:2]:
                cites.extend(a.get("citations", []))

            # Don't duplicate if we already found a conflict for this pair
            pair_exists = any(
                (cf.country_a == c_b and cf.country_b == c_a) or
                (cf.country_a == c_a and cf.country_b == c_b and cf.tension_type == "direct_opposition")
                for cf in conflicts
            )
            if not pair_exists:
                severity = "high" if len(b_conflicts) >= 2 else "medium"
                conflicts.append(CrossCountryConflict(
                    country_a=c_b,
                    country_b=c_a,
                    tension_type="direct_opposition",
                    description=(
                        f"{c_b} objectives conflict while {c_a} objectives are satisfied by the scenario."
                    ),
                    severity=severity,
                    citations=list(set(cites))[:4],
                ))

        # 2. Shared friction: both have CONFLICTs on related objectives
        if a_conflicts and b_conflicts:
            pair_has_opposition = any(
                cf.tension_type == "direct_opposition" and
                {cf.country_a, cf.country_b} == {c_a, c_b}
                for cf in conflicts
            )
            if not pair_has_opposition:
                # Only flag shared friction if the CONFLICT objectives share keywords,
                # indicating they're in the same domain (not unrelated issues)
                a_words = set()
                for ac in a_conflicts:
                    a_words.update(w.lower() for w in (ac.get("objective_text", "") + " " + ac.get("reasoning", "")).split() if len(w) > 3)
                b_words = set()
                for bc in b_conflicts:
                    b_words.update(w.lower() for w in (bc.get("objective_text", "") + " " + bc.get("reasoning", "")).split() if len(w) > 3)
                shared_keywords = a_words & b_words
                # Require at least 2 shared content words to consider them related
                if len(shared_keywords) >= 2:
                    cites = []
                    for a in (a_conflicts + b_conflicts)[:4]:
                        cites.extend(a.get("citations", []))
                    conflicts.append(CrossCountryConflict(
                        country_a=c_a,
                        country_b=c_b,
                        tension_type="shared_friction",
                        description=(
                            f"Both {c_a} and {c_b} have objectives that conflict with the scenario "
                            f"in related domains, creating shared friction."
                        ),
                        severity="medium",
                        citations=list(set(cites))[:4],
                    ))

    log.info("Detected %d cross-country conflicts among %d countries", len(conflicts), len(countries))
    return conflicts


_GAP_DOMAIN_KEYWORDS: list[tuple[str, list[str]]] = [
    ("maritime / navigation", ["navigation", "strait", "passage", "nsr", "nwp", "fonop", "eez", "sea route", "transit"]),
    ("military / security", ["military", "naval", "defense", "defence", "armed", "warship", "patrol"]),
    ("environmental / climate", ["environment", "climate", "emission", "pollution", "conservation", "oil spill"]),
    ("economic / sanctions", ["sanction", "trade", "economic", "tariff", "investment", "revenue"]),
    ("indigenous rights", ["indigenous", "sami", "consultation", "cultural", "reindeer", "traditional"]),
    ("treaty compliance", ["treaty", "unclos", "convention", "obligation", "ratif", "signatory", "article"]),
    ("sovereignty / jurisdiction", ["sovereignty", "sovereign", "jurisdiction", "territorial", "continental shelf", "baseline"]),
    ("fisheries / resources", ["fisheries", "fishing", "quota", "bycatch", "stock", "aquaculture"]),
]


def _classify_gap_domain(text: str) -> str:
    """Return the domain label that best matches the objective/reasoning text."""
    lower = text.lower()
    best_domain = "general"
    best_count = 0
    for domain_label, keywords in _GAP_DOMAIN_KEYWORDS:
        count = sum(1 for kw in keywords if kw in lower)
        if count > best_count:
            best_count = count
            best_domain = domain_label
    return best_domain


def detect_policy_gaps(
    assessments: list[dict],
    actions: list[dict] | None = None,
) -> list[PolicyGap]:
    """
    Detect policy gaps: areas where INSUFFICIENT_EVIDENCE is common,
    grouped by domain so each gap is specific and actionable.
    """
    gaps: list[PolicyGap] = []

    # Group INSUFFICIENT_EVIDENCE by domain keyword cluster
    insuf_by_domain: dict[str, dict[str, list[dict]]] = {}  # domain → country → list
    for a in assessments:
        if a.get("verdict") != "INSUFFICIENT_EVIDENCE":
            continue
        text = f"{a.get('objective_text','')} {a.get('reasoning','')}"
        domain = _classify_gap_domain(text)
        country = a.get("country", "")
        insuf_by_domain.setdefault(domain, {}).setdefault(country, []).append(a)

    # Emit one gap per domain where 2+ countries lack evidence
    for domain, by_country in insuf_by_domain.items():
        affected = sorted(by_country.keys())
        total_insuf = sum(len(v) for v in by_country.values())
        if len(affected) >= 2:
            sample_objs = []
            for items in by_country.values():
                for item in items[:1]:
                    sample_objs.append(safe_truncate(sanitize_text(item.get("objective_text", "")), 60))
            sample_str = "; ".join(sample_objs[:2])
            gaps.append(PolicyGap(
                description=(
                    f"{len(affected)} countries ({', '.join(affected)}) lack sufficient policy coverage "
                    f"on {domain} ({total_insuf} objectives unresolved). "
                    f"Example objectives: {sample_str}."
                ),
                countries_affected=affected,
                domain=domain,
            ))
        elif len(affected) == 1:
            # Single-country gap: only emit if 3+ objectives are unresolved
            country = affected[0]
            items = by_country[country]
            if len(items) >= 3:
                sample_str = safe_truncate(sanitize_text(items[0].get("objective_text", "")), 80)
                gaps.append(PolicyGap(
                    description=(
                        f"{country} lacks evidence for {len(items)} {domain} objectives. "
                        f"Example: {sample_str}."
                    ),
                    countries_affected=affected,
                    domain=domain,
                ))

    # Check for actions with no SATISFIED or CONFLICT assessments (uncovered actors)
    if actions:
        covered_countries = set()
        for a in assessments:
            if a.get("verdict") in ("SATISFIED", "CONFLICT"):
                covered_countries.add(a.get("country", ""))
        for action in actions:
            domain = action.get("domain", "") or "general"
            actor = action.get("actor", "")
            if actor and actor not in covered_countries:
                gaps.append(PolicyGap(
                    description=(
                        f"No policy assessment found for {actor}'s {domain} action: "
                        f"{safe_truncate(sanitize_text(action.get('action', '')), 100)}"
                    ),
                    countries_affected=[actor],
                    domain=domain,
                ))

    log.info("Detected %d policy gaps", len(gaps))
    return gaps
