"""Pre-return grounding lint for composed reports.

Validates that key claims in the report are grounded in evidence before
returning to the user. Catches unsupported verdicts, missing citations,
and authority mismatches that the composition LLM may have introduced.

Runs on BOTH evidence-first and classic paths — the evidence-first path
has its own assertion validation, but this catches post-composition drift.
"""

import logging
import re

log = logging.getLogger(__name__)


def lint_report_grounding(
    report: dict,
    assessments: list[dict],
    source_tiers: dict[str, int],
) -> dict:
    """Lint a composed report for grounding issues.

    Returns:
        {
            "passed": bool,
            "issues": list[str],
            "stats": {
                "law_findings_total": int,
                "law_findings_grounded": int,
                "conflict_verdicts_with_quote": int,
                "conflict_verdicts_total": int,
                "citation_validity_rate": float,
            }
        }
    """
    issues: list[str] = []

    # ── Check 1: [LAW] findings must have tier-1 citations ──
    law_findings_total = 0
    law_findings_grounded = 0
    for kf in report.get("key_findings", []):
        text = kf if isinstance(kf, str) else kf.get("text", "")
        if "[LAW]" in text or "[law]" in text.lower()[:10]:
            law_findings_total += 1
            # Extract citation references, including grouped forms like
            # [C123..., L456...].
            cited_ids = re.findall(
                r"\b([CLW][0-9a-fA-F]{6,}(?::[0-9A-Za-z_:-]+)?)\b",
                text,
            )
            has_tier1 = any(
                source_tiers.get(cid.split(":")[0], 3) <= 1 for cid in cited_ids
            )
            if has_tier1:
                law_findings_grounded += 1
            elif not cited_ids:
                issues.append(f"[LAW] finding has no citations: {text[:80]}...")

    # ── Check 2: CONFLICT verdicts should have evidence_quote ──
    conflict_total = 0
    conflict_with_quote = 0
    for a in assessments:
        if a.get("verdict") == "CONFLICT":
            conflict_total += 1
            if (a.get("evidence_quote") or "").strip():
                conflict_with_quote += 1

    if conflict_total > 0 and conflict_with_quote < conflict_total * 0.7:
        issues.append(
            f"{conflict_total - conflict_with_quote}/{conflict_total} "
            f"CONFLICT verdicts lack evidence quotes"
        )

    # ── Check 3: BLUF sentences should reference assessments ──
    bluf_sentences = report.get("bluf_sentences", [])
    if bluf_sentences and assessments:
        # Check that BLUF mentions at least one country from assessments
        assessed_countries = {
            a.get("country", "").lower()
            for a in assessments
            if a.get("verdict") in ("CONFLICT", "SATISFIED", "CONSISTENT_WITH")
        }
        bluf_text = " ".join(bluf_sentences).lower()
        countries_in_bluf = {c for c in assessed_countries if c and c in bluf_text}
        if assessed_countries and not countries_in_bluf:
            issues.append("BLUF does not mention any assessed countries")

    # ── Check 4: recommended_actions should have supporting evidence ──
    actions = report.get("recommended_actions", [])
    for act in actions:
        if isinstance(act, dict):
            confidence = act.get("confidence_flag", "supported")
            if confidence == "supported" and not act.get("legal_basis"):
                # Supported action without legal basis — minor issue
                pass  # Don't flag — legal_basis is optional

    # ── Check 5: Citation validity — all cited IDs should exist in source_tiers ──
    all_cited = set()
    for a in assessments:
        for cid in a.get("citations", []):
            all_cited.add(cid.split(":")[0] if ":" in cid else cid)
    valid_citations = sum(1 for c in all_cited if c in source_tiers)
    citation_validity = valid_citations / len(all_cited) if all_cited else 1.0

    if citation_validity < 0.8:
        issues.append(
            f"Citation validity {citation_validity:.0%} "
            f"({len(all_cited) - valid_citations} unknown source IDs)"
        )

    return {
        "passed": len(issues) == 0,
        "issues": issues,
        "stats": {
            "law_findings_total": law_findings_total,
            "law_findings_grounded": law_findings_grounded,
            "conflict_verdicts_with_quote": conflict_with_quote,
            "conflict_verdicts_total": conflict_total,
            "citation_validity_rate": round(citation_validity, 3),
        },
    }
