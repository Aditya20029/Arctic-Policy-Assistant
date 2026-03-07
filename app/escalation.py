"""
Escalation Simulation.

Models how a scenario could escalate through discrete stages based on
risk dimensions, conflict data, and violation severity. Produces a
deterministic escalation ladder with probability estimates per stage.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

log = logging.getLogger(__name__)

# ── Escalation ladder stages ─────────────────────────────────────────

ESCALATION_STAGES = [
    {
        "stage": 1,
        "name": "Diplomatic Protest",
        "description": "Formal diplomatic note or protest filed through ambassadorial channels",
        "threshold": 0.0,
    },
    {
        "stage": 2,
        "name": "Economic Measures",
        "description": "Sanctions, trade restrictions, or asset freezes targeting specific sectors",
        "threshold": 0.25,
    },
    {
        "stage": 3,
        "name": "Naval Posturing",
        "description": "Increased naval presence, freedom-of-navigation operations, or maritime exclusion zones",
        "threshold": 0.40,
    },
    {
        "stage": 4,
        "name": "Military Escalation",
        "description": "Military exercises near contested areas, airspace violations, or troop mobilization",
        "threshold": 0.55,
    },
    {
        "stage": 5,
        "name": "Armed Confrontation",
        "description": "Direct military confrontation, seizure of vessels, or use of force",
        "threshold": 0.75,
    },
    {
        "stage": 6,
        "name": "Regional Conflict",
        "description": "Sustained armed conflict with potential for alliance activation and broader war",
        "threshold": 0.90,
    },
]

# Risk dimension weights for escalation probability
_DIM_WEIGHTS = {
    "military": 0.25,
    "sovereignty": 0.20,
    "treaty": 0.15,
    "cascade": 0.15,
    "maritime": 0.10,
    "diplomatic": 0.08,
    "environmental": 0.04,
    "economic": 0.03,
}


@dataclass
class EscalationStep:
    stage: int
    name: str
    description: str
    probability: float  # 0-1 likelihood of reaching this stage
    triggers: list[str]  # what would trigger this escalation
    mitigations: list[str]  # what could prevent it
    involved_countries: list[str]

    def to_dict(self) -> dict:
        return {
            "stage": self.stage,
            "name": self.name,
            "description": self.description,
            "probability": round(self.probability, 3),
            "triggers": self.triggers,
            "mitigations": self.mitigations,
            "involved_countries": self.involved_countries,
        }


@dataclass
class EscalationResult:
    max_likely_stage: int = 1
    max_likely_name: str = "Diplomatic Protest"
    escalation_score: float = 0.0  # 0-1 composite
    stages: list[EscalationStep] = field(default_factory=list)
    key_drivers: list[str] = field(default_factory=list)
    de_escalation_options: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "max_likely_stage": self.max_likely_stage,
            "max_likely_name": self.max_likely_name,
            "escalation_score": round(self.escalation_score, 3),
            "stages": [s.to_dict() for s in self.stages],
            "key_drivers": self.key_drivers,
            "de_escalation_options": self.de_escalation_options,
        }


# ── Trigger/mitigation templates ─────────────────────────────────────

_TRIGGERS = {
    1: ["Formal protest lodged at UN or through bilateral channels", "Public statements condemning the action"],
    2: [
        "Sanctions on involved entities",
        "Trade restrictions on Arctic-related goods",
        "Suspension of bilateral agreements",
    ],
    3: [
        "Deployment of naval vessels to contested waters",
        "FONOP in disputed maritime zones",
        "Coast guard interdiction operations",
    ],
    4: [
        "Military exercises near border areas",
        "Air defense zone declarations",
        "Mobilization of Arctic-capable forces",
    ],
    5: ["Vessel seizure or boarding", "Warning shots or use of force against intruders", "Direct military engagement"],
    6: [
        "Alliance treaty activation (NATO Art. 5, CSTO)",
        "Sustained combat operations",
        "Blockade of strategic waterways",
    ],
}

_MITIGATIONS = {
    1: ["Engage through Arctic Council dialogue", "Invoke existing bilateral communication channels"],
    2: [
        "Offer diplomatic off-ramps",
        "Propose joint economic development zones",
        "Request mediation through neutral party",
    ],
    3: ["Establish maritime deconfliction protocols", "Propose joint patrols", "Invoke UNCLOS dispute resolution"],
    4: ["Military hotline communications", "Unilateral de-escalation gestures", "Third-party mediation offers"],
    5: [
        "Immediate ceasefire proposals",
        "UN Security Council emergency session",
        "Evacuation of non-essential personnel",
    ],
    6: [
        "International peacekeeping deployment",
        "Comprehensive ceasefire agreement",
        "Strategic arms limitation talks",
    ],
}


# ── Core simulation ──────────────────────────────────────────────────


def simulate_escalation(
    risk: dict[str, Any] | None = None,
    conflicts: list[dict[str, Any]] | None = None,
    violations: dict[str, list] | None = None,
    countries: list[str] | None = None,
    assessments: list[dict[str, Any]] | None = None,
) -> EscalationResult:
    """Simulate escalation ladder based on risk dimensions and conflict data.

    Returns EscalationResult with per-stage probabilities and recommendations.
    """
    result = EscalationResult()
    countries = countries or []
    conflicts = conflicts or []
    violations = violations or {}

    # 1. Compute composite escalation score from risk dimensions
    dims = {}
    if risk:
        for d in risk.get("dimensions", []):
            if isinstance(d, dict):
                dims[d.get("dimension", "")] = d.get("score", 0)

    weighted_score = 0.0
    total_weight = 0.0
    for dim, weight in _DIM_WEIGHTS.items():
        score = dims.get(dim, 0)
        weighted_score += score * weight
        total_weight += weight

    base_score = weighted_score / total_weight if total_weight > 0 else 0

    # 2. Conflict multiplier: more conflicts = higher escalation risk
    n_conflicts = len(conflicts)
    high_sev = sum(1 for c in conflicts if c.get("severity") == "high")
    conflict_boost = min(0.15, n_conflicts * 0.03 + high_sev * 0.05)

    # 3. Violation multiplier: more violations = higher escalation
    n_violations = sum(len(v) for v in violations.values())
    violation_boost = min(0.10, n_violations * 0.02)

    # 4. Multi-country multiplier
    country_boost = min(0.05, (len(countries) - 1) * 0.01) if len(countries) > 1 else 0

    result.escalation_score = min(1.0, base_score + conflict_boost + violation_boost + country_boost)

    # 5. Identify key drivers
    drivers = []
    sorted_dims = sorted(dims.items(), key=lambda x: x[1], reverse=True)
    for dim, score in sorted_dims[:3]:
        if score > 0.3:
            drivers.append(f"{dim.title()} risk ({(score*100):.0f}%)")
    if high_sev > 0:
        drivers.append(f"{high_sev} high-severity cross-country conflict(s)")
    if n_violations > 3:
        drivers.append(f"{n_violations} treaty violations detected")
    result.key_drivers = drivers

    # 6. Build per-stage probabilities
    for stage_info in ESCALATION_STAGES:
        stage_num = stage_info["stage"]
        threshold = stage_info["threshold"]

        # Probability decays exponentially above the threshold
        if result.escalation_score >= threshold:
            excess = result.escalation_score - threshold
            next_threshold = ESCALATION_STAGES[stage_num]["threshold"] if stage_num < len(ESCALATION_STAGES) else 1.0
            range_width = next_threshold - threshold
            prob = min(1.0, 0.5 + 0.5 * (excess / max(range_width, 0.1)))
        else:
            deficit = threshold - result.escalation_score
            prob = max(0.0, 0.3 * (1 - deficit / max(threshold, 0.1)))

        # Determine involved countries for this stage
        involved = list(countries)
        if stage_num >= 4 and conflicts:
            involved = list(
                set(
                    involved + [c.get("country_a", "") for c in conflicts] + [c.get("country_b", "") for c in conflicts]
                )
            )
            involved = [c for c in involved if c]

        step = EscalationStep(
            stage=stage_num,
            name=stage_info["name"],
            description=stage_info["description"],
            probability=prob,
            triggers=_TRIGGERS.get(stage_num, []),
            mitigations=_MITIGATIONS.get(stage_num, []),
            involved_countries=involved[:8],
        )
        result.stages.append(step)

    # 7. Determine max likely stage (probability > 0.5)
    for step in reversed(result.stages):
        if step.probability > 0.5:
            result.max_likely_stage = step.stage
            result.max_likely_name = step.name
            break

    # 8. De-escalation options
    if result.max_likely_stage <= 2:
        result.de_escalation_options = [
            "Engage through Arctic Council working groups",
            "Propose bilateral consultation under existing frameworks",
        ]
    elif result.max_likely_stage <= 4:
        result.de_escalation_options = [
            "Request emergency Arctic Council meeting",
            "Invoke UNCLOS Part XV dispute settlement",
            "Propose confidence-building measures (joint patrols, shared monitoring)",
            "Establish military deconfliction hotline",
        ]
    else:
        result.de_escalation_options = [
            "Request UN Security Council emergency session",
            "Propose immediate ceasefire and third-party mediation",
            "Invoke ICJ provisional measures",
            "Activate Track II diplomatic channels",
            "Deploy neutral observers to contested area",
        ]

    log.info(
        "escalation: score=%.2f, max_stage=%d (%s), drivers=%d",
        result.escalation_score,
        result.max_likely_stage,
        result.max_likely_name,
        len(result.key_drivers),
    )

    return result
