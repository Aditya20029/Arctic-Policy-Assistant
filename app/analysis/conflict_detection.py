"""
Structured cross-country conflict detection with evidence-aware confidence.

Detects tensions between countries based on assessment verdicts:
- Country A has CONFLICT on an objective that Country B has SATISFIED (direct opposition)
- Both countries have CONFLICT on related objectives (shared friction point)
- Multiple countries affected by the same action domain (military, economic, etc.)

Evidence-Aware Layer (March 2026):
Each conflict is scored for confidence based on the evidence quality on BOTH sides.
Partners can now ask "Is this real?" and get a defensible answer.

Rules:
- No conflict can be "Confirmed" if either side lacks tier 1/2 sources
- Asymmetric evidence is explicitly labeled
- Both-weak evidence downgrades to "Insufficient"
"""

import logging
from dataclasses import dataclass, field
from itertools import combinations
from typing import Literal

from app.text_utils import sanitize_text, safe_truncate

log = logging.getLogger(__name__)


# ── Evidence balance + conflict confidence types ──

EvidenceBalance = Literal["symmetric", "asymmetric", "weak"]
ConflictConfidenceLabel = Literal["Confirmed", "Tentative", "Insufficient"]


@dataclass
class CountryEvidenceProfile:
    """Per-country evidence quality snapshot for a conflict."""

    country: str
    assessment_count: int = 0  # total assessments (SATISFIED + CONFLICT)
    conflict_count: int = 0
    satisfied_count: int = 0
    insufficient_count: int = 0
    avg_confidence: float = 0.0
    tier1_citations: int = 0  # treaty, statute
    tier2_citations: int = 0  # official policy
    tier3_citations: int = 0  # analytical, news
    primary_authority_present: bool = False
    evidence_quote_coverage: float = 0.0  # fraction of assessments with quotes
    unique_sources: int = 0

    @property
    def sufficiency_state(self) -> Literal["FULL", "QUALIFIED", "DECLINE"]:
        """Derive sufficiency from evidence quality signals."""
        if self.assessment_count == 0:
            return "DECLINE"
        if (
            self.primary_authority_present
            and self.avg_confidence >= 0.55
            and self.evidence_quote_coverage >= 0.5
        ):
            return "FULL"
        if (
            self.avg_confidence >= 0.50
            or (self.tier1_citations + self.tier2_citations >= 1 and self.avg_confidence >= 0.35)
        ):
            return "QUALIFIED"
        return "DECLINE"

    def to_dict(self) -> dict:
        return {
            "country": self.country,
            "assessment_count": self.assessment_count,
            "conflict_count": self.conflict_count,
            "satisfied_count": self.satisfied_count,
            "insufficient_count": self.insufficient_count,
            "avg_confidence": round(self.avg_confidence, 3),
            "tier1_citations": self.tier1_citations,
            "tier2_citations": self.tier2_citations,
            "tier3_citations": self.tier3_citations,
            "primary_authority_present": self.primary_authority_present,
            "evidence_quote_coverage": round(self.evidence_quote_coverage, 2),
            "unique_sources": self.unique_sources,
            "sufficiency_state": self.sufficiency_state,
        }


# Phase 3.2: Contradiction types (more granular than tension_type)
CONTRADICTION_TYPES = {
    "territorial_claim": "Overlapping or competing territorial/jurisdictional claims",
    "treaty_interpretation": "Different interpretations of the same treaty provision",
    "policy_divergence": "Stated national policies that are mutually incompatible",
    "resource_competition": "Competing claims over resources (oil, gas, fish, minerals, routes)",
    "military_posture": "Conflicting military deployments or exercises in contested areas",
    "legal_framework": "Disagreement over which legal framework applies (e.g. UNCLOS vs domestic law)",
    "sovereignty_dispute": "Fundamental disagreement over sovereignty or governance",
    "environmental_standard": "Different standards for environmental protection in shared areas",
    "navigation_rights": "Competing claims over freedom of navigation or passage rights",
    "temporal_policy_shift": "One country's current policy contradicts the other's historical position",
    "unclassified": "Contradiction type could not be determined",
}


@dataclass
class CrossCountryConflict:
    country_a: str
    country_b: str
    tension_type: str  # "strategic_tension" | "shared_friction" | "domain_clash"
    description: str
    severity: str  # "low" | "medium" | "high"
    citations: list[str]
    # ── Evidence-aware fields ──
    evidence_balance: EvidenceBalance = "weak"
    conflict_confidence: float = 0.0
    conflict_confidence_label: ConflictConfidenceLabel = "Insufficient"
    evidence_explanation: str = ""
    country_a_evidence: dict = field(default_factory=dict)
    country_b_evidence: dict = field(default_factory=dict)
    # ── Phase 3.2: Typed contradiction ──
    contradiction_type: str = "unclassified"  # See CONTRADICTION_TYPES keys
    legal_instruments_involved: list[str] = field(default_factory=list)
    affected_domains: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "country_a": self.country_a,
            "country_b": self.country_b,
            "tension_type": self.tension_type,
            "description": self.description,
            "severity": self.severity,
            "citations": self.citations,
            "evidence_balance": self.evidence_balance,
            "conflict_confidence": round(self.conflict_confidence, 2),
            "conflict_confidence_label": self.conflict_confidence_label,
            "evidence_explanation": self.evidence_explanation,
            "country_a_evidence": self.country_a_evidence,
            "country_b_evidence": self.country_b_evidence,
            "contradiction_type": self.contradiction_type,
            "legal_instruments_involved": self.legal_instruments_involved,
            "affected_domains": self.affected_domains,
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


# ── Per-country evidence profiling ──


def compute_country_evidence_profile(
    country: str,
    assessments: list[dict],
    source_tiers: dict[str, int] | None = None,
) -> CountryEvidenceProfile:
    """
    Aggregate evidence quality signals for one country from its assessments.

    Args:
        country: The country to profile.
        assessments: All assessments for this country.
        source_tiers: Map of source_id → tier (1=treaty, 2=official, 3+=analytical).
    """
    source_tiers = source_tiers or {}
    profile = CountryEvidenceProfile(country=country)

    relevant = [
        a
        for a in assessments
        if a.get("verdict") in ("SATISFIED", "CONSISTENT_WITH", "CONFLICT")
    ]
    insufficient = [
        a for a in assessments if a.get("verdict") == "INSUFFICIENT_EVIDENCE"
    ]

    profile.assessment_count = len(relevant)
    profile.conflict_count = sum(1 for a in relevant if a["verdict"] == "CONFLICT")
    profile.satisfied_count = sum(
        1 for a in relevant if a["verdict"] in ("SATISFIED", "CONSISTENT_WITH")
    )
    profile.insufficient_count = len(insufficient)

    if not relevant:
        return profile

    # Average confidence across SATISFIED + CONFLICT assessments
    confidences = [float(a.get("confidence", 0)) for a in relevant]
    profile.avg_confidence = sum(confidences) / len(confidences)

    # Tier breakdown from cited sources
    all_cited: set[str] = set()
    for a in relevant:
        for sid in a.get("citations") or []:
            all_cited.add(sid)
            tier = source_tiers.get(sid, 3)
            if tier <= 1:
                profile.tier1_citations += 1
            elif tier <= 2:
                profile.tier2_citations += 1
            else:
                profile.tier3_citations += 1

    profile.unique_sources = len(all_cited)
    profile.primary_authority_present = (
        profile.tier1_citations + profile.tier2_citations
    ) > 0

    # Evidence quote coverage
    with_quotes = sum(1 for a in relevant if (a.get("evidence_quote") or "").strip())
    profile.evidence_quote_coverage = with_quotes / len(relevant)

    return profile


# ── Evidence balance and conflict confidence ──


def _assess_evidence_balance(
    profile_a: CountryEvidenceProfile,
    profile_b: CountryEvidenceProfile,
) -> EvidenceBalance:
    """
    Determine whether evidence is symmetric, asymmetric, or weak for a conflict pair.

    Rules:
    - WEAK: both sides DECLINE (no meaningful evidence)
    - ASYMMETRIC: one side FULL/QUALIFIED and the other DECLINE, OR
                  one FULL and the other QUALIFIED with large confidence gap
    - SYMMETRIC: both sides same sufficiency state (FULL/FULL or QUALIFIED/QUALIFIED)
    """
    state_a = profile_a.sufficiency_state
    state_b = profile_b.sufficiency_state

    # Both declined → weak
    if state_a == "DECLINE" and state_b == "DECLINE":
        return "weak"

    # One declined → asymmetric
    if state_a == "DECLINE" or state_b == "DECLINE":
        return "asymmetric"

    # Both have some evidence — check if balanced
    if state_a == state_b:
        # Same tier, but check for large confidence gap
        conf_gap = abs(profile_a.avg_confidence - profile_b.avg_confidence)
        if conf_gap > 0.25:
            return "asymmetric"
        return "symmetric"

    # One FULL, one QUALIFIED
    return "asymmetric"


def _compute_conflict_confidence(
    profile_a: CountryEvidenceProfile,
    profile_b: CountryEvidenceProfile,
    balance: EvidenceBalance,
    tension_type: str,
) -> tuple[float, ConflictConfidenceLabel, str]:
    """
    Score conflict confidence based on evidence quality on both sides.

    Returns:
        (confidence_score, label, explanation)

    Scoring rules:
    - Both FULL + tier1/2 present + avg_conf >= 0.7 → Confirmed (0.80–0.95)
    - Both FULL/QUALIFIED but one weaker → Tentative (0.50–0.75)
    - One DECLINE or both weak → Insufficient (0.15–0.45)
    - Shared friction inherently capped at 0.75 (less direct signal)
    """
    state_a = profile_a.sufficiency_state
    state_b = profile_b.sufficiency_state

    # ── Insufficient: either side has no evidence ──
    if balance == "weak":
        explanation = (
            f"Both {profile_a.country} and {profile_b.country} lack sufficient evidence "
            f"to confirm this tension. Treat as a hypothesis, not an assessed conflict."
        )
        # Score proportional to whatever little evidence exists
        base = max(profile_a.avg_confidence, profile_b.avg_confidence) * 0.4
        score = max(0.10, min(0.40, base))
        return score, "Insufficient", explanation

    if state_a == "DECLINE" or state_b == "DECLINE":
        weak_side = profile_a.country if state_a == "DECLINE" else profile_b.country
        strong_side = profile_b.country if state_a == "DECLINE" else profile_a.country
        strong_profile = profile_b if state_a == "DECLINE" else profile_a
        explanation = (
            f"Strong evidence for {strong_side} "
            f"({strong_profile.unique_sources} source(s), "
            f"tier 1/2: {'yes' if strong_profile.primary_authority_present else 'no'}), "
            f"but weak/missing evidence for {weak_side}. Treat as tentative."
        )
        score = min(0.45, strong_profile.avg_confidence * 0.5)
        return max(0.15, score), "Insufficient", explanation

    # ── Asymmetric: one side significantly stronger ──
    if balance == "asymmetric":
        # Determine strong vs weak
        if profile_a.avg_confidence >= profile_b.avg_confidence:
            strong, weak = profile_a, profile_b
        else:
            strong, weak = profile_b, profile_a

        explanation = (
            f"Stronger evidence for {strong.country} "
            f"(avg confidence {strong.avg_confidence:.0%}, "
            f"{strong.unique_sources} source(s), "
            f"tier 1/2: {'yes' if strong.primary_authority_present else 'no'}); "
            f"weaker evidence for {weak.country} "
            f"(avg confidence {weak.avg_confidence:.0%}, "
            f"{weak.unique_sources} source(s)). "
            f"Conflict is likely real but evidence is imbalanced."
        )
        # Blend: penalize for the weak side
        base = strong.avg_confidence * 0.6 + weak.avg_confidence * 0.4
        # Bonus if strong side has primary authority
        if strong.primary_authority_present:
            base += 0.05
        score = max(0.45, min(0.70, base))
        return score, "Tentative", explanation

    # ── Symmetric: both sides have comparable evidence ──
    # Both FULL
    if state_a == "FULL" and state_b == "FULL":
        avg = (profile_a.avg_confidence + profile_b.avg_confidence) / 2
        both_authority = (
            profile_a.primary_authority_present and profile_b.primary_authority_present
        )

        if both_authority and avg >= 0.65:
            explanation = (
                f"Strong evidence on both sides: {profile_a.country} "
                f"({profile_a.unique_sources} source(s), avg confidence {profile_a.avg_confidence:.0%}) "
                f"and {profile_b.country} "
                f"({profile_b.unique_sources} source(s), avg confidence {profile_b.avg_confidence:.0%}). "
                f"Both cite tier 1/2 authority. This conflict is well-supported."
            )
            # Shared friction is inherently less direct → cap
            cap = 0.75 if tension_type == "shared_friction" else 0.95
            score = min(cap, 0.75 + avg * 0.2)
            return score, "Confirmed", explanation
        else:
            explanation = (
                f"Evidence for both {profile_a.country} and {profile_b.country} is adequate "
                f"but {'neither cites primary authority' if not both_authority else 'confidence is moderate'}. "
                f"The tension is supported but not fully confirmed."
            )
            score = min(0.75, 0.55 + avg * 0.2)
            return score, "Tentative", explanation

    # Both QUALIFIED (less evidence than FULL)
    avg = (profile_a.avg_confidence + profile_b.avg_confidence) / 2
    explanation = (
        f"Both {profile_a.country} and {profile_b.country} have partial evidence "
        f"(avg confidence {avg:.0%}). The tension is plausible but requires "
        f"additional evidence for a definitive assessment."
    )
    score = max(0.45, min(0.65, 0.40 + avg * 0.3))
    return score, "Tentative", explanation


# ── Enriched conflict detection ──


# ── Phase 3.2: Contradiction type classifier ──

import re as _cd_re

_TERRITORIAL_KW = _cd_re.compile(
    r"\b(territorial|territory|border|boundary|continental\s+shelf|EEZ|exclusive\s+economic\s+zone|sovereignty|claim|claimant)\b",
    _cd_re.I,
)
_TREATY_KW = _cd_re.compile(
    r"\b(UNCLOS|treaty|convention|article\s+\d+|interpretation|provision|ratif|accession)\b",
    _cd_re.I,
)
_RESOURCE_KW = _cd_re.compile(
    r"\b(resource|oil|gas|mineral|fish|shipping|route|trade|commercial|economic\s+zone)\b",
    _cd_re.I,
)
_MILITARY_KW = _cd_re.compile(
    r"\b(military|naval|icebreaker|vessel|submarine|deployment|exercise|FONOP|patrol|base)\b",
    _cd_re.I,
)
_NAVIGATION_KW = _cd_re.compile(
    r"\b(navigation|passage|transit|freedom|innocent\s+passage|NSR|Northern\s+Sea\s+Route|Northwest\s+Passage)\b",
    _cd_re.I,
)
_ENVIRONMENTAL_KW = _cd_re.compile(
    r"\b(environment|pollution|emission|climate|conservation|protected\s+area|Arctic\s+Council)\b",
    _cd_re.I,
)
_SOVEREIGNTY_KW = _cd_re.compile(
    r"\b(sovereignty|self-determination|independence|autonomy|Greenland|indigenous)\b",
    _cd_re.I,
)
_LEGAL_FRAMEWORK_KW = _cd_re.compile(
    r"\b(legal\s+framework|domestic\s+law|international\s+law|customary|jurisdiction)\b",
    _cd_re.I,
)


def _classify_contradiction_type(
    conflict: CrossCountryConflict, actions: list[dict] | None = None
) -> str:
    """Classify the type of contradiction using keyword analysis of the description and actions."""
    text = conflict.description.lower()
    # Also incorporate action domains
    action_text = ""
    if actions:
        action_text = " ".join(
            a.get("action", "") + " " + a.get("domain", "") for a in actions
        ).lower()
    combined = text + " " + action_text

    scores: dict[str, int] = {}
    for ctype, pattern in [
        ("territorial_claim", _TERRITORIAL_KW),
        ("treaty_interpretation", _TREATY_KW),
        ("resource_competition", _RESOURCE_KW),
        ("military_posture", _MILITARY_KW),
        ("navigation_rights", _NAVIGATION_KW),
        ("environmental_standard", _ENVIRONMENTAL_KW),
        ("sovereignty_dispute", _SOVEREIGNTY_KW),
        ("legal_framework", _LEGAL_FRAMEWORK_KW),
    ]:
        matches = pattern.findall(combined)
        if matches:
            scores[ctype] = len(matches)

    if not scores:
        return "policy_divergence"  # fallback for general policy conflicts

    return max(scores, key=scores.get)


def _extract_legal_instruments(conflict: CrossCountryConflict) -> list[str]:
    """Extract legal instruments mentioned in the conflict description."""
    text = conflict.description
    instruments = set()

    # UNCLOS articles
    for m in _cd_re.finditer(r"UNCLOS\s*(?:Art(?:icle)?\.?\s*(\d+))?", text, _cd_re.I):
        if m.group(1):
            instruments.add(f"UNCLOS Art. {m.group(1)}")
        else:
            instruments.add("UNCLOS")

    # Other treaties/agreements
    for m in _cd_re.finditer(
        r"\b(Svalbard Treaty|Ilulissat Declaration|CLCS|Arctic Council|NATO|Paris Agreement)\b",
        text,
        _cd_re.I,
    ):
        instruments.add(m.group(0))

    return sorted(instruments)


def _extract_affected_domains(conflict: CrossCountryConflict) -> list[str]:
    """Extract affected domains from the conflict description."""
    domains = set()
    text = conflict.description.lower()

    domain_patterns = {
        "military": r"\b(military|naval|defense|armed|exercise)\b",
        "economic": r"\b(economic|trade|resource|shipping|commercial)\b",
        "legal": r"\b(legal|treaty|law|jurisdiction|sovereignty)\b",
        "environmental": r"\b(environment|climate|pollution|conservation)\b",
        "diplomatic": r"\b(diplomatic|negotiation|bilateral|multilateral)\b",
    }
    for domain, pat in domain_patterns.items():
        if _cd_re.search(pat, text, _cd_re.I):
            domains.add(domain)

    return sorted(domains) if domains else ["general"]


def _enrich_conflict(
    conflict: CrossCountryConflict,
    by_country: dict[str, list[dict]],
    source_tiers: dict[str, int] | None = None,
    actions: list[dict] | None = None,
) -> CrossCountryConflict:
    """Add evidence-aware metadata to a detected conflict."""
    profile_a = compute_country_evidence_profile(
        conflict.country_a,
        by_country.get(conflict.country_a, []),
        source_tiers,
    )
    profile_b = compute_country_evidence_profile(
        conflict.country_b,
        by_country.get(conflict.country_b, []),
        source_tiers,
    )

    balance = _assess_evidence_balance(profile_a, profile_b)
    score, label, explanation = _compute_conflict_confidence(
        profile_a,
        profile_b,
        balance,
        conflict.tension_type,
    )

    conflict.evidence_balance = balance
    conflict.conflict_confidence = score
    conflict.conflict_confidence_label = label
    conflict.evidence_explanation = explanation
    conflict.country_a_evidence = profile_a.to_dict()
    conflict.country_b_evidence = profile_b.to_dict()

    # Phase 3.2: Classify contradiction type
    conflict.contradiction_type = _classify_contradiction_type(conflict, actions)
    conflict.legal_instruments_involved = _extract_legal_instruments(conflict)
    conflict.affected_domains = _extract_affected_domains(conflict)

    # Adjust severity based on evidence confidence (don't over-claim)
    # If evidence says Insufficient, cap severity at "medium"
    if label == "Insufficient" and conflict.severity == "high":
        conflict.severity = "medium"
        log.info(
            "Downgraded severity %s vs %s from 'high' to 'medium' — insufficient evidence",
            conflict.country_a,
            conflict.country_b,
        )

    return conflict


def detect_cross_country_conflicts(
    assessments: list[dict],
    actions: list[dict] | None = None,
    source_tiers: dict[str, int] | None = None,
) -> list[CrossCountryConflict]:
    """
    Detect cross-country tensions from assessment verdicts, enriched with
    evidence-aware confidence scoring.

    Strategy:
    1. Direct opposition: A has CONFLICT where B has SATISFIED on overlapping objectives
    2. Shared friction: Both A and B have CONFLICTs on related topics
    3. Domain clash: Multiple countries with CONFLICTs in the same action domain

    Each conflict gets:
    - evidence_balance: symmetric / asymmetric / weak
    - conflict_confidence: 0.0–1.0
    - conflict_confidence_label: Confirmed / Tentative / Insufficient
    - evidence_explanation: human-readable rationale
    - per-country evidence profiles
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
        b_satisfied = [
            a
            for a in by_country[c_b]
            if a.get("verdict") in ("SATISFIED", "CONSISTENT_WITH")
        ]
        b_conflicts = [a for a in by_country[c_b] if a.get("verdict") == "CONFLICT"]
        a_satisfied = [
            a
            for a in by_country[c_a]
            if a.get("verdict") in ("SATISFIED", "CONSISTENT_WITH")
        ]

        # A has conflict, B has satisfaction → direct opposition
        if a_conflicts and b_satisfied:
            cites = []
            for a in a_conflicts[:2]:
                cites.extend(a.get("citations", []))
            for a in b_satisfied[:2]:
                cites.extend(a.get("citations", []))

            # Severity considers both count AND confidence — two low-confidence
            # conflicts (0.3 each) shouldn't be marked "high" severity.
            _avg_conf = sum(
                float(a.get("confidence", 0.5)) for a in a_conflicts
            ) / len(a_conflicts)
            severity = (
                "high" if len(a_conflicts) >= 2 and _avg_conf >= 0.6
                else "medium"
            )
            a_obj = safe_truncate(
                sanitize_text(a_conflicts[0].get("objective_text", "")), 80
            )
            b_obj = safe_truncate(
                sanitize_text(b_satisfied[0].get("objective_text", "")), 80
            )

            conflicts.append(
                CrossCountryConflict(
                    country_a=c_a,
                    country_b=c_b,
                    tension_type="strategic_tension",
                    description=(
                        f"{c_a} objectives conflict with the scenario while {c_b} objectives are satisfied. "
                        f'{c_a}: "{a_obj}..." vs {c_b}: "{b_obj}..."'
                    ),
                    severity=severity,
                    citations=list(set(cites))[:4],
                )
            )

        # Check reverse direction too
        if b_conflicts and a_satisfied:
            cites = []
            for a in b_conflicts[:2]:
                cites.extend(a.get("citations", []))
            for a in a_satisfied[:2]:
                cites.extend(a.get("citations", []))

            # Don't duplicate if we already found a conflict for this pair
            pair_exists = any(
                (cf.country_a == c_b and cf.country_b == c_a)
                or (
                    cf.country_a == c_a
                    and cf.country_b == c_b
                    and cf.tension_type == "strategic_tension"
                )
                for cf in conflicts
            )
            if not pair_exists:
                _avg_conf_b = sum(
                    float(a.get("confidence", 0.5)) for a in b_conflicts
                ) / len(b_conflicts)
                severity = (
                    "high" if len(b_conflicts) >= 2 and _avg_conf_b >= 0.6
                    else "medium"
                )
                conflicts.append(
                    CrossCountryConflict(
                        country_a=c_b,
                        country_b=c_a,
                        tension_type="strategic_tension",
                        description=(
                            f"{c_b} objectives conflict while {c_a} objectives are satisfied by the scenario."
                        ),
                        severity=severity,
                        citations=list(set(cites))[:4],
                    )
                )

        # 2. Shared friction: both have CONFLICTs on related objectives
        if a_conflicts and b_conflicts:
            pair_has_opposition = any(
                cf.tension_type == "strategic_tension"
                and {cf.country_a, cf.country_b} == {c_a, c_b}
                for cf in conflicts
            )
            if not pair_has_opposition:
                # Only flag shared friction if the CONFLICT objectives share keywords,
                # indicating they're in the same domain (not unrelated issues)
                a_words = set()
                for ac in a_conflicts:
                    a_words.update(
                        w.lower()
                        for w in (
                            ac.get("objective_text", "") + " " + ac.get("reasoning", "")
                        ).split()
                        if len(w) > 3
                    )
                b_words = set()
                for bc in b_conflicts:
                    b_words.update(
                        w.lower()
                        for w in (
                            bc.get("objective_text", "") + " " + bc.get("reasoning", "")
                        ).split()
                        if len(w) > 3
                    )
                shared_keywords = a_words & b_words
                # Require at least 2 shared content words to consider them related
                if len(shared_keywords) >= 2:
                    cites = []
                    for a in (a_conflicts + b_conflicts)[:4]:
                        cites.extend(a.get("citations", []))
                    conflicts.append(
                        CrossCountryConflict(
                            country_a=c_a,
                            country_b=c_b,
                            tension_type="shared_friction",
                            description=(
                                f"Both {c_a} and {c_b} have objectives that conflict with the scenario "
                                f"in related domains, creating shared friction."
                            ),
                            severity="medium",
                            citations=list(set(cites))[:4],
                        )
                    )

    # ── Enrich all conflicts with evidence-aware scoring + Phase 3.2 typing ──
    for i, conflict in enumerate(conflicts):
        conflicts[i] = _enrich_conflict(conflict, by_country, source_tiers, actions)

    confirmed = sum(1 for c in conflicts if c.conflict_confidence_label == "Confirmed")
    tentative = sum(1 for c in conflicts if c.conflict_confidence_label == "Tentative")
    insufficient = sum(
        1 for c in conflicts if c.conflict_confidence_label == "Insufficient"
    )
    log.info(
        "Detected %d cross-country conflicts among %d countries "
        "(Confirmed=%d, Tentative=%d, Insufficient=%d)",
        len(conflicts),
        len(countries),
        confirmed,
        tentative,
        insufficient,
    )
    return conflicts


_GAP_DOMAIN_KEYWORDS: list[tuple[str, list[str]]] = [
    (
        "maritime / navigation",
        [
            "navigation",
            "strait",
            "passage",
            "nsr",
            "nwp",
            "fonop",
            "eez",
            "sea route",
            "transit",
        ],
    ),
    (
        "military / security",
        ["military", "naval", "defense", "defence", "armed", "warship", "patrol"],
    ),
    (
        "environmental / climate",
        [
            "environment",
            "climate",
            "emission",
            "pollution",
            "conservation",
            "oil spill",
        ],
    ),
    (
        "economic / sanctions",
        ["sanction", "trade", "economic", "tariff", "investment", "revenue"],
    ),
    (
        "indigenous rights",
        ["indigenous", "sami", "consultation", "cultural", "reindeer", "traditional"],
    ),
    (
        "treaty compliance",
        [
            "treaty",
            "unclos",
            "convention",
            "obligation",
            "ratif",
            "signatory",
            "article",
        ],
    ),
    (
        "sovereignty / jurisdiction",
        [
            "sovereignty",
            "sovereign",
            "jurisdiction",
            "territorial",
            "continental shelf",
            "baseline",
        ],
    ),
    (
        "fisheries / resources",
        ["fisheries", "fishing", "quota", "bycatch", "stock", "aquaculture"],
    ),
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
        text = f"{a.get('objective_text', '')} {a.get('reasoning', '')}"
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
                    sample_objs.append(
                        safe_truncate(sanitize_text(item.get("objective_text", "")), 60)
                    )
            sample_str = "; ".join(sample_objs[:2])
            gaps.append(
                PolicyGap(
                    description=(
                        f"{len(affected)} countries ({', '.join(affected)}) lack sufficient policy coverage "
                        f"on {domain} ({total_insuf} objectives unresolved). "
                        f"Example objectives: {sample_str}."
                    ),
                    countries_affected=affected,
                    domain=domain,
                )
            )
        elif len(affected) == 1:
            # Single-country gap: only emit if 3+ objectives are unresolved
            country = affected[0]
            items = by_country[country]
            if len(items) >= 3:
                sample_str = safe_truncate(
                    sanitize_text(items[0].get("objective_text", "")), 80
                )
                gaps.append(
                    PolicyGap(
                        description=(
                            f"{country} lacks evidence for {len(items)} {domain} objectives. "
                            f"Example: {sample_str}."
                        ),
                        countries_affected=affected,
                        domain=domain,
                    )
                )

    # Check for actions with no SATISFIED or CONFLICT assessments (uncovered actors)
    if actions:
        covered_countries = set()
        for a in assessments:
            if a.get("verdict") in ("SATISFIED", "CONSISTENT_WITH", "CONFLICT"):
                covered_countries.add(a.get("country", ""))
        for action in actions:
            domain = action.get("domain", "") or "general"
            actor = action.get("actor", "")
            if actor and actor not in covered_countries:
                gaps.append(
                    PolicyGap(
                        description=(
                            f"No policy assessment found for {actor}'s {domain} action: "
                            f"{safe_truncate(sanitize_text(action.get('action', '')), 100)}"
                        ),
                        countries_affected=[actor],
                        domain=domain,
                    )
                )

    log.info("Detected %d policy gaps", len(gaps))
    return gaps
