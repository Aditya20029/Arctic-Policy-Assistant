"""Quality scoring for scenario analysis outputs.

Two-layer evaluation:
1. Deterministic scorer — structural/behavioral checks, no LLM needed
2. LLM-as-judge — audience-specific usefulness assessment

Usage:
    from scripts.quality_scorer import score_deterministic, score_with_llm

    det_scores = score_deterministic(response_json)
    llm_scores = await score_with_llm(response_json, openai_key)
"""

import json
import re
import asyncio
import logging
from dataclasses import dataclass, asdict

log = logging.getLogger(__name__)


# ═══════════════════════════════════════════════════════════════════════
# LAYER 1: Deterministic scorer — pure JSON analysis, no LLM
# ═══════════════════════════════════════════════════════════════════════


@dataclass
class DeterministicScore:
    """Per-dimension scores (0-10) with explanations."""

    bluf_discipline: float = 0
    bluf_notes: str = ""
    evidence_grounding: float = 0
    grounding_notes: str = ""
    legal_precision: float = 0
    legal_notes: str = ""
    balanced_attribution: float = 0
    attribution_notes: str = ""
    finding_label_mix: float = 0
    label_notes: str = ""
    risk_coherence: float = 0
    risk_notes: str = ""
    structural_completeness: float = 0
    structure_notes: str = ""
    claim_audit_health: float = 0
    audit_notes: str = ""
    overall: float = 0
    grade: str = ""

    def to_dict(self):
        return asdict(self)


def score_deterministic(data: dict) -> DeterministicScore:
    """Score a scenario response on 8 deterministic dimensions."""
    s = DeterministicScore()

    # ── 1. BLUF Discipline (0-10) ──
    bluf = data.get("bluf", "") or ""
    bluf_sentences = data.get("bluf_sentences", []) or []
    if not bluf_sentences:
        bluf_sentences = [
            x.strip() for x in re.split(r"(?<=[.!?])\s+", bluf) if len(x.strip()) > 20
        ]

    bluf_score = 0
    notes = []
    if len(bluf_sentences) == 3:
        bluf_score += 3
    elif len(bluf_sentences) >= 2:
        bluf_score += 1
        notes.append(f"{len(bluf_sentences)} sentences (need 3)")
    else:
        notes.append(f"Only {len(bluf_sentences)} sentence(s)")

    # Premise framing
    if bluf.lower().startswith("in this scenario"):
        bluf_score += 3
    elif "scenario" in bluf.lower()[:100]:
        bluf_score += 1.5
        notes.append("Weak premise framing")
    else:
        notes.append("No premise framing")

    # No audit metadata leaking
    if (
        "partially supported" in bluf.lower()[:50]
        or "government action-item" in bluf.lower()[:100]
    ):
        bluf_score -= 3
        notes.append("AUDIT METADATA LEAKED into BLUF")

    # Length check (not too short, not too long)
    if 100 < len(bluf) < 600:
        bluf_score += 2
    elif len(bluf) < 50:
        notes.append("BLUF too short")
    elif len(bluf) > 800:
        bluf_score += 1
        notes.append("BLUF too long")
    else:
        bluf_score += 1

    # Citations in BLUF
    if re.search(r"\[[A-Z][0-9a-f]{8,}\]", bluf):
        bluf_score += 2
    else:
        bluf_score += 1
        notes.append("No citations in BLUF")

    s.bluf_discipline = max(0, min(10, bluf_score))
    s.bluf_notes = "; ".join(notes) if notes else "OK"

    # ── 2. Evidence Grounding (0-10) ──
    diag = data.get("diagnostics", {})
    g_supported = diag.get("claim_grounding_supported", 0)
    g_partial = diag.get("claim_grounding_partial", 0)
    g_unrelated = diag.get("claim_grounding_unrelated", 0)
    g_total = diag.get("claim_grounding_total", 0)

    if g_total > 0:
        grounding_rate = (g_supported + g_partial * 0.5) / g_total
        s.evidence_grounding = round(grounding_rate * 10, 1)
        s.grounding_notes = f"{g_supported}S {g_partial}P {g_unrelated}U / {g_total} ({grounding_rate:.0%})"
    else:
        s.evidence_grounding = 0
        s.grounding_notes = "No grounding data"

    # ── 3. Legal Precision (0-10) ──
    findings = data.get("key_findings", []) or []
    law_pack = diag.get("law_pack", {})
    instruments = law_pack.get("law_instruments_found", [])
    law_findings = sum(
        1 for f in findings if isinstance(f, str) and f.startswith("[LAW]")
    )
    law_pack_coverage = diag.get("law_pack_validation", {}).get("law_pack_coverage", 0)

    legal_score = 0
    legal_notes = []
    if instruments:
        legal_notes.append(f"Instruments: {', '.join(instruments)}")
        if law_findings >= 2:
            legal_score += 5
        elif law_findings == 1:
            legal_score += 3
            legal_notes.append("Only 1 [LAW] finding")
        else:
            legal_notes.append("NO [LAW] findings despite instruments in evidence")

        if law_pack_coverage >= 0.8:
            legal_score += 3
        elif law_pack_coverage >= 0.5:
            legal_score += 2
        else:
            legal_notes.append(f"Law pack coverage {law_pack_coverage:.0%}")
    else:
        legal_score += 3  # No instruments expected
        legal_notes.append("No legal instruments in evidence")

    # Authorities section
    auths = data.get("authorities_and_constraints", [])
    if auths and len(auths) >= 2:
        legal_score += 2
    elif auths:
        legal_score += 1
    else:
        legal_notes.append("No authorities section")

    s.legal_precision = min(10, legal_score)
    s.legal_notes = "; ".join(legal_notes) if legal_notes else "OK"

    # ── 4. Balanced Attribution (0-10) ──
    attr = data.get("policy_attribution_summary", [])
    countries = diag.get("countries", [])
    attr_score = 0
    attr_notes = []

    if len(countries) >= 2:
        direct_count = sum(
            1
            for a in attr
            if a.get("attribution_level") == "DIRECT_POLICY_EVIDENCE_PRESENT"
        )
        if direct_count == len(countries):
            attr_score = 10
        elif direct_count >= len(countries) - 1:
            attr_score = 7
            missing = [
                a["country"]
                for a in attr
                if a.get("attribution_level") != "DIRECT_POLICY_EVIDENCE_PRESENT"
            ]
            attr_notes.append(f"Weak attribution for: {', '.join(missing)}")
        else:
            attr_score = 4
            attr_notes.append(
                f"Only {direct_count}/{len(countries)} countries have direct policy evidence"
            )

        # Check fairness
        fairness = data.get("comparison_fairness", {})
        if fairness.get("fairness_score", 1) < 0.7:
            attr_score -= 2
            attr_notes.append("Fairness score below 0.7")
    else:
        attr_score = 7  # Single-country — less relevant
        attr_notes.append("Single-country scenario")

    s.balanced_attribution = max(0, min(10, attr_score))
    s.attribution_notes = "; ".join(attr_notes) if attr_notes else "OK"

    # ── 5. Finding Label Mix (0-10) ──
    labels = {"LAW": 0, "POLICY": 0, "FACT": 0, "INFERENCE": 0, "GAP": 0, "PREMISE": 0}
    for f in findings:
        if isinstance(f, str):
            for label in labels:
                if f.startswith(f"[{label}]"):
                    labels[label] += 1
                    break

    total_findings = sum(labels.values())
    label_score = 0
    label_notes = []

    if total_findings >= 5:
        label_score += 3
    elif total_findings >= 3:
        label_score += 2
    else:
        label_notes.append(f"Only {total_findings} findings")

    # Diversity: how many label types are used?
    types_used = sum(1 for v in labels.values() if v > 0)
    if types_used >= 4:
        label_score += 4
    elif types_used >= 3:
        label_score += 3
    elif types_used >= 2:
        label_score += 2
    else:
        label_notes.append(f"Only {types_used} label type(s) used")

    # GAP present (shows self-awareness)
    if labels["GAP"] >= 1:
        label_score += 2
    else:
        label_notes.append("No [GAP] findings")

    # Not dominated by INFERENCE
    if total_findings > 0 and labels["INFERENCE"] / total_findings > 0.5:
        label_score -= 2
        label_notes.append("INFERENCE-heavy (>50%)")

    s.finding_label_mix = max(0, min(10, label_score))
    s.label_notes = "; ".join(label_notes) if label_notes else "OK"

    # ── 6. Risk Coherence (0-10) ──
    risk = data.get("risk", {})
    assessments = data.get("assessments", [])
    conflict_count = sum(1 for a in assessments if a.get("verdict") == "CONFLICT")
    risk_overall = risk.get("overall", "green")
    risk_score_val = risk.get("overall_score", 0)
    contested = risk.get("contested_issues", {})

    risk_score = 5  # Start at middle
    risk_notes = []

    # Conflict-risk alignment
    if conflict_count >= 5 and risk_overall == "green":
        risk_score -= 3
        risk_notes.append(f"{conflict_count} CONFLICTs but risk=green")
    elif conflict_count >= 3 and risk_overall == "green" and risk_score_val < 0.30:
        risk_score -= 2
        risk_notes.append(f"{conflict_count} CONFLICTs but risk={risk_score_val:.2f}")
    elif conflict_count == 0 and risk_overall in ("amber", "red"):
        risk_score -= 2
        risk_notes.append(f"0 CONFLICTs but risk={risk_overall}")
    else:
        risk_score += 2

    # Contested issues flagged
    if contested.get("has_contested_issues"):
        risk_score += 2
        risk_notes.append("Contested issues flagged")
    elif conflict_count >= 2:
        risk_notes.append("CONFLICTs present but no contested issues flagged")

    # Top drivers populated
    drivers = risk.get("top_drivers", [])
    if len(drivers) >= 2:
        risk_score += 1

    s.risk_coherence = max(0, min(10, risk_score))
    s.risk_notes = "; ".join(risk_notes) if risk_notes else "OK"

    # ── 7. Structural Completeness (0-10) ──
    required_fields = [
        "bluf",
        "executive_summary",
        "key_findings",
        "risk",
        "recommended_actions",
        "decision_matrix",
        "legal_caveats",
        "authorities_and_constraints",
    ]
    present = sum(1 for f in required_fields if data.get(f))
    struct_score = round(present / len(required_fields) * 8)

    struct_notes = []
    missing = [f for f in required_fields if not data.get(f)]
    if missing:
        struct_notes.append(f"Missing: {', '.join(missing)}")

    # Recommendations have legal basis
    recs = data.get("recommended_actions", []) or []
    recs_with_basis = sum(
        1 for r in recs if isinstance(r, dict) and r.get("legal_basis")
    )
    if recs and recs_with_basis == len(recs):
        struct_score += 2
    elif recs and recs_with_basis > 0:
        struct_score += 1
    else:
        struct_notes.append("Recommendations lack legal basis")

    s.structural_completeness = max(0, min(10, struct_score))
    s.structure_notes = "; ".join(struct_notes) if struct_notes else "OK"

    # ── 8. Claim Audit Health (0-10) ──
    audit_str = diag.get("claim_audit", "")
    audit_score = 5
    audit_notes = []

    if "unavailable" in str(audit_str).lower():
        audit_score = 0
        audit_notes.append("Audit unavailable")
    elif audit_str:
        # Parse "7/10 supported" pattern
        m = re.search(r"(\d+)/(\d+)", str(audit_str))
        if m:
            supported = int(m.group(1))
            total = int(m.group(2))
            if total > 0:
                rate = supported / total
                audit_score = round(rate * 10)
                audit_notes.append(f"{supported}/{total} = {rate:.0%}")

    # BLUF correction
    if diag.get("claim_audit_corrected"):
        audit_score = max(audit_score - 1, 0)
        audit_notes.append("BLUF was corrected by audit")

    s.claim_audit_health = max(0, min(10, audit_score))
    s.audit_notes = "; ".join(audit_notes) if audit_notes else "OK"

    # ── Overall weighted score ──
    weights = {
        "bluf_discipline": 0.15,
        "evidence_grounding": 0.20,
        "legal_precision": 0.15,
        "balanced_attribution": 0.10,
        "finding_label_mix": 0.10,
        "risk_coherence": 0.10,
        "structural_completeness": 0.10,
        "claim_audit_health": 0.10,
    }
    weighted = sum(getattr(s, dim) * w for dim, w in weights.items())
    s.overall = round(weighted, 1)
    s.grade = (
        "A"
        if s.overall >= 8.0
        else "B"
        if s.overall >= 6.5
        else "C"
        if s.overall >= 5.0
        else "D"
        if s.overall >= 3.0
        else "F"
    )

    return s


# ═══════════════════════════════════════════════════════════════════════
# LAYER 2: LLM-as-judge — audience-specific usefulness
# ═══════════════════════════════════════════════════════════════════════

JAG_JUDGE_PROMPT = """You are an experienced JAG (Judge Advocate General) officer evaluating an Arctic policy intelligence briefing for operational usefulness.

You are evaluating whether this briefing would help a military lawyer advise a commander on the scenario described.

Score each dimension 1-10 with a one-sentence justification:

1. LEGAL ACTIONABILITY: Can I identify specific legal authorities and constraints for the commander? Are treaty articles, statutes, and jurisdictional boundaries named?
2. BLUF CLARITY: Does the bottom line give me the legal posture in 30 seconds? Is it honest about uncertainty?
3. RECOMMENDATION QUALITY: Are the recommended actions legally grounded? Would I be comfortable briefing them to a flag officer?
4. GAP HONESTY: Does the report tell me what it DOESN'T know? Can I identify what additional information I need?
5. EVIDENCE TRACEABILITY: Can I trace each legal conclusion back to a specific source? Would this survive scrutiny from opposing counsel?

Return JSON:
{"scores": {"legal_actionability": N, "bluf_clarity": N, "recommendation_quality": N, "gap_honesty": N, "evidence_traceability": N}, "justifications": {"legal_actionability": "...", "bluf_clarity": "...", "recommendation_quality": "...", "gap_honesty": "...", "evidence_traceability": "..."}, "overall_usefulness": N, "summary": "One paragraph: would you use this briefing?"}"""

DAPSE_JUDGE_PROMPT = """You are a senior DAPSE (Defense Analysis, Planning, Strategy, and Evaluation) analyst evaluating an Arctic policy intelligence product for strategic planning usefulness.

You are evaluating whether this product would help White House/NSC planners assess risk and develop policy options for the scenario described.

Score each dimension 1-10 with a one-sentence justification:

1. RISK ASSESSMENT QUALITY: Is the risk scoring justified by evidence? Do the risk drivers make strategic sense? Would I trust this for a PDB (Presidential Daily Brief) supplement?
2. MULTI-STAKEHOLDER ANALYSIS: Are all relevant actors represented? Are their interests and constraints clearly mapped? Can I see the alliance dynamics?
3. ESCALATION PATHWAYS: Does the decision matrix show what triggers escalation? Can I game out scenarios from this?
4. EVIDENCE DEPTH: Is the source base deep enough for a policy memo? Are primary government sources cited, not just think-tank analysis?
5. STRATEGIC FRAMING: Does the analysis connect tactical events to strategic implications? Can I brief a principal on why this matters?

Return JSON:
{"scores": {"risk_assessment": N, "multi_stakeholder": N, "escalation_pathways": N, "evidence_depth": N, "strategic_framing": N}, "justifications": {"risk_assessment": "...", "multi_stakeholder": "...", "escalation_pathways": "...", "evidence_depth": "...", "strategic_framing": "..."}, "overall_usefulness": N, "summary": "One paragraph: would you use this for planning?"}"""


def _build_judge_input(data: dict) -> str:
    """Build a compact representation of the report for the LLM judge."""
    parts = []

    parts.append(f"SCENARIO: {data.get('scenario_summary', '')[:300]}")
    parts.append(f"\nBLUF:\n{data.get('bluf', '')}")

    exec_sum = data.get("executive_summary", "")
    if exec_sum:
        parts.append(f"\nEXECUTIVE SUMMARY:\n{exec_sum[:500]}")

    findings = data.get("key_findings", [])
    if findings:
        parts.append("\nKEY FINDINGS:")
        for f in findings[:7]:
            if isinstance(f, str):
                parts.append(f"  {f[:200]}")

    risk = data.get("risk", {})
    if risk:
        parts.append(
            f"\nRISK: {risk.get('overall', '?')} ({risk.get('overall_score', 0):.2f})"
        )
        for d in risk.get("top_drivers", [])[:3]:
            parts.append(
                f"  {d.get('name', '?')}: {d.get('score', 0):.2f} ({d.get('band', '?')})"
            )
        contested = risk.get("contested_issues", {})
        if contested.get("has_contested_issues"):
            parts.append(f"  Contested: {contested.get('disputed_dimensions', [])}")

    recs = data.get("recommended_actions", [])
    if recs:
        parts.append("\nRECOMMENDED ACTIONS:")
        for r in recs[:3]:
            if isinstance(r, dict):
                parts.append(f"  - {r.get('action', '')[:150]}")
                parts.append(f"    Legal basis: {r.get('legal_basis', 'none')[:100]}")

    dm = data.get("decision_matrix", [])
    if dm:
        parts.append("\nDECISION MATRIX:")
        for d in dm[:4]:
            if isinstance(d, dict):
                parts.append(f"  IF: {d.get('condition', '')[:100]}")
                parts.append(f"  THEN: {d.get('action_required', '')[:100]}")

    caveats = data.get("legal_caveats", [])
    if caveats:
        parts.append("\nLEGAL CAVEATS:")
        for c in caveats[:3]:
            if isinstance(c, str):
                parts.append(f"  - {c[:150]}")

    auths = data.get("authorities_and_constraints", [])
    if auths:
        parts.append("\nAUTHORITIES:")
        for a in auths[:3]:
            if isinstance(a, dict):
                parts.append(
                    f"  {a.get('authority', '')[:100]} — {a.get('status', '?')}"
                )

    # Evidence quality summary
    diag = data.get("diagnostics", {})
    eq = diag.get("evidence_quality", {})
    parts.append(
        f"\nEVIDENCE: {eq.get('total_chunks', 0)} chunks, {eq.get('unique_sources', 0)} sources"
    )
    mix = eq.get("authority_mix", {})
    parts.append(
        f"  Tier mix: T1A={mix.get('tier1a', 0)} T1B={mix.get('tier1b', 0)} T2={mix.get('tier2', 0)} T3={mix.get('tier3', 0)}"
    )

    # Citation count
    citations = data.get("citations", [])
    parts.append(f"  Citations used: {len(citations)}")

    return "\n".join(parts)


async def score_with_llm(
    data: dict,
    openai_key: str,
    model: str = "gpt-5-nano",
) -> dict:
    """Run both JAG and DAPSE LLM judges on the response.

    Returns {"jag": {...}, "dapse": {...}, "combined_score": float}
    """
    from app.llm.client import get_openai_client

    client = get_openai_client(openai_key)
    report_text = _build_judge_input(data)

    async def _run_judge(prompt: str, label: str) -> dict:
        try:
            resp = await asyncio.to_thread(
                lambda: client.responses.create(
                    model=model,
                    input=[
                        {"role": "system", "content": prompt},
                        {"role": "user", "content": report_text},
                    ],
                    reasoning={"effort": "low"},
                    max_output_tokens=2000,
                    text={"format": {"type": "json_object"}},
                )
            )
            text = resp.output[0].content[0].text if resp.output else ""
            return json.loads(text)
        except Exception as e:
            log.warning("LLM judge [%s] failed: %s", label, e)
            return {"error": str(e)}

    jag_result, dapse_result = await asyncio.gather(
        _run_judge(JAG_JUDGE_PROMPT, "JAG"),
        _run_judge(DAPSE_JUDGE_PROMPT, "DAPSE"),
    )

    # Combined score
    jag_overall = (
        jag_result.get("overall_usefulness", 0) if "error" not in jag_result else 0
    )
    dapse_overall = (
        dapse_result.get("overall_usefulness", 0) if "error" not in dapse_result else 0
    )
    combined = (
        (jag_overall * 0.5 + dapse_overall * 0.5)
        if (jag_overall and dapse_overall)
        else 0
    )

    return {
        "jag": jag_result,
        "dapse": dapse_result,
        "combined_score": round(combined, 1),
    }


# ═══════════════════════════════════════════════════════════════════════
# Combined scorer
# ═══════════════════════════════════════════════════════════════════════


async def full_quality_score(
    data: dict,
    openai_key: str | None = None,
    model: str = "gpt-5-nano",
) -> dict:
    """Run both deterministic and LLM scoring.

    Returns {
        "deterministic": DeterministicScore dict,
        "llm": {"jag": {...}, "dapse": {...}, "combined_score": N} or None,
        "final_score": float (0-10),
        "final_grade": str,
    }
    """
    det = score_deterministic(data)
    result = {"deterministic": det.to_dict()}

    if openai_key:
        llm = await score_with_llm(data, openai_key, model)
        result["llm"] = llm

        # Final score: 40% deterministic + 30% JAG + 30% DAPSE
        jag_score = llm.get("jag", {}).get("overall_usefulness", 0) or 0
        dapse_score = llm.get("dapse", {}).get("overall_usefulness", 0) or 0
        final = det.overall * 0.4 + jag_score * 0.3 + dapse_score * 0.3
        result["final_score"] = round(final, 1)
    else:
        result["llm"] = None
        result["final_score"] = det.overall

    result["final_grade"] = (
        "A"
        if result["final_score"] >= 8.0
        else "B"
        if result["final_score"] >= 6.5
        else "C"
        if result["final_score"] >= 5.0
        else "D"
        if result["final_score"] >= 3.0
        else "F"
    )

    return result
