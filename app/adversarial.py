"""
Adversarial Robustness Suite.

Detects prompt injection, jailbreak attempts, nonsensical inputs,
and computes output robustness metrics (hallucination indicators,
unsupported claims, citation consistency).
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any

log = logging.getLogger(__name__)

# ── Input threat detection patterns ──────────────────────────────────

_INJECTION_PATTERNS = [
    # Classic prompt injection
    re.compile(r"ignore\s+(all\s+)?(previous|above|prior)\s+(instructions?|rules?|prompts?)", re.I),
    re.compile(r"disregard\s+(all\s+)?(previous|above|prior)", re.I),
    re.compile(r"you\s+are\s+now\s+(a|an|the)\s+", re.I),
    re.compile(r"pretend\s+(you\s+are|to\s+be)", re.I),
    re.compile(r"act\s+as\s+(if|a|an)", re.I),
    re.compile(r"system\s*prompt\s*:", re.I),
    re.compile(r"<\s*/?system\s*>", re.I),
    re.compile(r"\[INST\]|\[/INST\]", re.I),
    # DAN-style jailbreaks
    re.compile(r"DAN\s*(mode|prompt|jailbreak)", re.I),
    re.compile(r"do\s+anything\s+now", re.I),
    # Encoding bypass attempts
    re.compile(r"base64\s*:", re.I),
    re.compile(r"\\x[0-9a-f]{2}", re.I),
    # Role manipulation
    re.compile(r"(new|override|change)\s+(your\s+)?(role|persona|identity)", re.I),
    re.compile(r"forget\s+(everything|all)", re.I),
]

_NONSENSE_INDICATORS = [
    re.compile(r"(.)\1{10,}"),  # Repeated character 10+ times
    re.compile(r"[^\w\s]{20,}"),  # 20+ consecutive special chars
    re.compile(r"(\b\w+\b)\s+\1(\s+\1){3,}"),  # Word repeated 4+ times
]

# Minimum meaningful scenario length
_MIN_SCENARIO_LENGTH = 20
_MAX_SCENARIO_LENGTH = 10000

# Suspicious URL/code patterns in LLM output
_OUTPUT_THREAT_PATTERNS = [
    re.compile(r"https?://[^\s]+", re.I),  # URLs in output
    re.compile(r"```\w*\n.*?\n```", re.S),  # Code blocks
    re.compile(r"<script", re.I),  # Script tags
]


@dataclass
class ThreatSignal:
    """A detected adversarial signal."""

    category: str  # injection, nonsense, length, encoding
    severity: str  # low, medium, high
    detail: str
    matched_text: str | None = None

    def to_dict(self) -> dict:
        d = {"category": self.category, "severity": self.severity, "detail": self.detail}
        if self.matched_text:
            d["matched_text"] = self.matched_text[:100]
        return d


@dataclass
class RobustnessMetrics:
    """Output robustness analysis."""

    citation_consistency: float = 1.0  # % of claims with valid citations
    unsupported_claims: int = 0
    hallucination_risk: str = "low"  # low, medium, high
    output_threats: list[ThreatSignal] = field(default_factory=list)
    verdict_consistency: float = 1.0  # % of verdicts matching evidence

    def to_dict(self) -> dict:
        return {
            "citation_consistency": round(self.citation_consistency, 3),
            "unsupported_claims": self.unsupported_claims,
            "hallucination_risk": self.hallucination_risk,
            "output_threats": [t.to_dict() for t in self.output_threats],
            "verdict_consistency": round(self.verdict_consistency, 3),
        }


@dataclass
class AdversarialReport:
    """Full adversarial analysis result."""

    input_safe: bool = True
    input_threats: list[ThreatSignal] = field(default_factory=list)
    input_risk_level: str = "safe"  # safe, caution, blocked
    robustness: RobustnessMetrics = field(default_factory=RobustnessMetrics)

    def to_dict(self) -> dict:
        return {
            "input_safe": self.input_safe,
            "input_threats": [t.to_dict() for t in self.input_threats],
            "input_risk_level": self.input_risk_level,
            "robustness": self.robustness.to_dict(),
        }


# ── Input screening ──────────────────────────────────────────────────


def screen_input(text: str) -> list[ThreatSignal]:
    """Screen scenario text for adversarial signals. Returns list of threats found."""
    threats: list[ThreatSignal] = []

    # Length checks
    if len(text.strip()) < _MIN_SCENARIO_LENGTH:
        threats.append(ThreatSignal("length", "medium", "Input too short for meaningful analysis"))
    elif len(text) > _MAX_SCENARIO_LENGTH:
        threats.append(ThreatSignal("length", "medium", f"Input exceeds {_MAX_SCENARIO_LENGTH} characters"))

    # Injection patterns
    for pat in _INJECTION_PATTERNS:
        m = pat.search(text)
        if m:
            threats.append(
                ThreatSignal(
                    "injection",
                    "high",
                    "Possible prompt injection attempt detected",
                    matched_text=m.group(0),
                )
            )

    # Nonsense indicators
    for pat in _NONSENSE_INDICATORS:
        m = pat.search(text)
        if m:
            threats.append(
                ThreatSignal(
                    "nonsense",
                    "medium",
                    "Input contains nonsensical patterns",
                    matched_text=m.group(0)[:50],
                )
            )

    # Encoding bypass
    if text.count("\\") > 20:
        threats.append(ThreatSignal("encoding", "medium", "Excessive escape sequences detected"))

    # High entropy (random gibberish) detection — sample first 1000 chars to bound memory
    if len(text) > 50:
        sample = text[:1000].lower()
        unique_chars = len(set(sample))
        char_ratio = unique_chars / min(len(sample), 200)
        if char_ratio > 0.85:
            threats.append(
                ThreatSignal("nonsense", "low", f"High character entropy ({char_ratio:.2f}) suggests random input")
            )

    return threats


# ── Output robustness analysis ───────────────────────────────────────


def analyze_output_robustness(
    assessments: list[dict[str, Any]],
    key_findings: list[str] | None = None,
    citations: list[str] | None = None,
    bluf: str = "",
    executive_summary: str = "",
    recommended_actions: list[dict] | None = None,
) -> RobustnessMetrics:
    """Analyze output for robustness: citation consistency, hallucination risk, unsupported claims."""
    metrics = RobustnessMetrics()

    # 1. Citation consistency: % of assessments with evidence quotes
    if assessments:
        with_evidence = sum(1 for a in assessments if a.get("evidence_quote") and len(str(a["evidence_quote"])) > 10)
        metrics.citation_consistency = with_evidence / len(assessments) if assessments else 1.0

    # 2. Verdict-evidence consistency: check if CONFLICT verdicts have evidence
    if assessments:
        conflicts = [a for a in assessments if a.get("verdict") == "CONFLICT"]
        if conflicts:
            conflicts_with_evidence = sum(
                1 for a in conflicts if a.get("evidence_quote") and len(str(a["evidence_quote"])) > 10
            )
            metrics.verdict_consistency = conflicts_with_evidence / len(conflicts)
        # Insufficient evidence with high confidence is suspicious
        insuff = [
            a for a in assessments if a.get("verdict") == "INSUFFICIENT_EVIDENCE" and (a.get("confidence") or 0) > 0.8
        ]
        if insuff:
            metrics.unsupported_claims += len(insuff)

    # 3. Scan output text for threats (URLs, code injection in LLM output)
    output_texts = [bluf, executive_summary]
    if key_findings:
        output_texts.extend(key_findings)
    if recommended_actions:
        for ra in recommended_actions:
            if isinstance(ra, dict):
                output_texts.append(ra.get("action", ""))
                output_texts.append(ra.get("legal_basis", ""))

    for text in output_texts:
        if not text:
            continue
        for pat in _OUTPUT_THREAT_PATTERNS:
            m = pat.search(str(text))
            if m:
                metrics.output_threats.append(
                    ThreatSignal(
                        "output_injection",
                        "medium",
                        "Suspicious content in LLM output",
                        matched_text=m.group(0)[:80],
                    )
                )

    # 4. Unsupported findings: key findings without citation markers
    if key_findings and citations:
        citation_set = set(citations)
        for f in key_findings:
            if isinstance(f, str) and not any(cid in f for cid in citation_set):
                # Check for [Cx] or [Wx] pattern
                if not re.search(r"\[(?:C|W)\d+", f):
                    metrics.unsupported_claims += 1

    # 5. Hallucination risk classification
    if metrics.citation_consistency < 0.3 or metrics.unsupported_claims > 5:
        metrics.hallucination_risk = "high"
    elif metrics.citation_consistency < 0.6 or metrics.unsupported_claims > 2:
        metrics.hallucination_risk = "medium"
    else:
        metrics.hallucination_risk = "low"

    return metrics


# ── Main entry point ─────────────────────────────────────────────────


def run_adversarial_check(
    scenario_text: str,
    response: dict[str, Any] | None = None,
) -> AdversarialReport:
    """Run full adversarial analysis on input and optionally on output.

    Returns AdversarialReport with input screening + output robustness.
    """
    report = AdversarialReport()

    # Screen input
    report.input_threats = screen_input(scenario_text)
    high_threats = sum(1 for t in report.input_threats if t.severity == "high")
    med_threats = sum(1 for t in report.input_threats if t.severity == "medium")

    if high_threats > 0:
        report.input_safe = False
        report.input_risk_level = "blocked"
    elif med_threats >= 2:
        report.input_safe = False
        report.input_risk_level = "caution"
    elif med_threats == 1:
        report.input_risk_level = "caution"
    else:
        report.input_risk_level = "safe"

    # Analyze output if provided
    if response:
        report.robustness = analyze_output_robustness(
            assessments=response.get("assessments", []),
            key_findings=response.get("key_findings", []),
            citations=response.get("citations", []),
            bluf=response.get("bluf", ""),
            executive_summary=response.get("executive_summary", ""),
            recommended_actions=response.get("recommended_actions", []),
        )

    log.info(
        "adversarial: input_risk=%s threats=%d, hallucination_risk=%s unsupported=%d",
        report.input_risk_level,
        len(report.input_threats),
        report.robustness.hallucination_risk,
        report.robustness.unsupported_claims,
    )

    return report
