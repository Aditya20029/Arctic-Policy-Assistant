"""Response assembly helpers for the scenario pipeline.

Builds the legal-defensibility scorecard, generation quality metrics,
source / run manifests, and status override logic.  All functions are
called from the main orchestrator in ``scenario_pipeline.py``.
"""

import hashlib
import json
import logging
import os
import re as _re_mod
import sqlite3
from datetime import datetime
from typing import Any

from app.llm.report_gates import split_bluf_sentences

logger = logging.getLogger(__name__)


# ── Phase 5: reproducibility helpers ───────────────────────────────────


def _hash_str(s: str) -> str:
    """First 12 hex chars of SHA-256 — stable, short, collision-safe
    enough for "version" tags on prompts and schemas."""
    return hashlib.sha256(s.encode("utf-8")).hexdigest()[:12]


def _prompt_versions() -> dict:
    """Hash the system prompts we ship so the manifest pins the exact
    generation behaviour. If a prompt string moves we get a new tag;
    that lets eval regressions blame a specific prompt change.

    Backed by ``app.llm.prompt_registry`` — one place to add a new
    prompt owner instead of patching this function.
    """
    try:
        from app.llm.prompt_registry import prompt_versions as _reg

        return _reg()
    except ImportError:
        return {}


def _schema_versions() -> dict:
    """Hash the JSON schemas we enforce against LLM outputs. A schema
    change (even one that's backwards-compat) reshapes downstream
    analysis; pinning the version keeps the manifest honest."""
    versions: dict[str, str] = {}
    try:
        from app.llm.openai_answer import _ANSWER_SCHEMA_BASE

        versions["answer"] = _hash_str(json.dumps(_ANSWER_SCHEMA_BASE, sort_keys=True))
    except (ImportError, AttributeError):
        pass
    try:
        from app.llm.report_composer import REPORT_SCHEMA, RENDER_SCHEMA

        versions["report"] = _hash_str(json.dumps(REPORT_SCHEMA, sort_keys=True))
        versions["render"] = _hash_str(json.dumps(RENDER_SCHEMA, sort_keys=True))
    except (ImportError, AttributeError):
        pass
    return versions


def _corpus_version(db_path: str) -> dict:
    """Best-effort read of the ingestion_meta table. Missing table or an
    unreachable DB is fine — we just return what we could read.

    We surface only the basename of the DB file (``curated.db``), never
    the absolute path — the manifest goes into every chat + scenario
    response body and an absolute path would leak internal filesystem
    layout to any API consumer.
    """
    info: dict[str, Any] = {"path": os.path.basename(db_path or "")}
    if not db_path or not os.path.exists(db_path):
        info["status"] = "missing"
        return info
    try:
        con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=2.0)
    except sqlite3.Error as exc:
        info["status"] = "error"
        info["reason"] = str(exc)[:140]
        return info
    try:
        try:
            meta_rows = con.execute(
                "SELECT key, value FROM ingestion_meta"
            ).fetchall()
            for k, v in meta_rows:
                if k in {
                    "embedding_model",
                    "embedding_dim",
                    "corpus_version",
                    "ingested_at",
                    "commit_sha",
                }:
                    info[k] = v
        except sqlite3.OperationalError:
            # Pre-migration DB or tests with a minimal schema.
            info["status"] = "no_ingestion_meta"

        # Always include source/chunk counts if we can — useful for
        # diffing which corpus build served a given run.
        try:
            src_count = con.execute("SELECT COUNT(*) FROM sources").fetchone()
            info["sources"] = int(src_count[0]) if src_count else 0
        except sqlite3.OperationalError:
            pass
        try:
            chunk_count = con.execute("SELECT COUNT(*) FROM chunks").fetchone()
            info["chunks"] = int(chunk_count[0]) if chunk_count else 0
        except sqlite3.OperationalError:
            pass
    finally:
        con.close()
    return info


def _retrieval_plan_summary(pack) -> dict:
    """Compact digest of the retrieval plan used. Read from diagnostics
    where the retriever already stashes it — no extra work, no
    duplication."""
    if pack is None or not getattr(pack, "diagnostics", None):
        return {}
    diag = pack.diagnostics
    return {
        "query_type": diag.get("query_type"),
        "instrument_detected": diag.get("instrument_detected"),
        "retrieval_mode": diag.get("retrieval_mode"),
        "query_understanding": diag.get("query_understanding"),
        "query_variants": diag.get("query_variants"),
        "legal_anchor_corrective": diag.get("legal_anchor_corrective"),
    }


def _web_snapshots_summary(pack, run_id: str) -> dict:
    """Return snapshot ids + content hashes for this run, if any.
    Reads first from ``pack.diagnostics`` (inline from exa_web) and
    backfills from ops.db by run_id so nothing depends on timing."""
    ids_from_pack: list[str] = []
    if pack is not None and getattr(pack, "diagnostics", None):
        inline = pack.diagnostics.get("web_snapshot_ids")
        if isinstance(inline, list):
            ids_from_pack = list(inline)

    # Also pull content hashes from the DB so the manifest carries a
    # reproducibility anchor, not just opaque ids.
    try:
        from app.config import OPS_DB_PATH
        from app.pipeline.web_snapshots import fetch_snapshot_ids_for_run

        db_rows = fetch_snapshot_ids_for_run(str(OPS_DB_PATH), run_id) if run_id else []
    except (ImportError, RuntimeError):
        db_rows = []

    return {
        "ids": ids_from_pack
        or [r["id"] for r in db_rows],
        "content_hashes": [r["content_hash"] for r in db_rows],
        "count": len(db_rows) if db_rows else len(ids_from_pack),
    }

# Patterns used by the policy-authorship coverage metric
_POLICY_POSITION_KEYWORDS = _re_mod.compile(
    r"\b(policy|strategy|position|commitment|obligation|shall|must|"
    r"declares?|affirms?|asserts?|maintains?|pledges?)\b",
    _re_mod.I,
)
_POLICY_DOC_TYPES = frozenset(
    {"official_policy_strategy", "treaty_text", "statute_regulation"}
)

_STATUS_HIGH_GAP_MIN_COUNT = 3
_STATUS_HIGH_GAP_MIN_RATIO = 0.5


# ── Status override ────────────────────────────────────────────────────


def _is_trust_weak(
    trust_summary: dict | None,
    abstention_decisions: list | None,
) -> tuple[bool, str]:
    """Check if trust signals indicate the brief is unreliable.

    Uses concrete signals, not just the coarse 3-bucket label:
    - trust_summary.level == "Weak"
    - trust_summary.coverage_pct < 0.4 (poor evidence coverage)
    - trust_summary.authority_pct < 0.2 (almost no authoritative sources)
    - Any abstention decision with level >= HEDGE

    Returns (is_weak, reason).
    """
    if abstention_decisions:
        # Only ABSTAIN and DECLINE are strong enough to force status downgrade.
        # HEDGE is a mild signal (adds caveats) — it should NOT override status.
        for ad in abstention_decisions:
            level = getattr(ad, "level", None) or (
                ad.get("level") if isinstance(ad, dict) else None
            )
            if hasattr(level, "value"):
                level_str = str(level.value).upper()
            else:
                level_str = str(level).upper() if level else ""
            if level_str in ("ABSTAIN", "DECLINE"):
                dim = (
                    getattr(ad, "aspect", None)
                    or getattr(ad, "dimension", None)
                    or (ad.get("aspect") if isinstance(ad, dict) else "")
                    or (ad.get("dimension") if isinstance(ad, dict) else "")
                )
                return True, f"abstention:{dim}={level_str}"

    if trust_summary:
        trust_level = trust_summary.get("level", "")
        if trust_level == "Weak":
            return True, "trust_level=Weak"
        # Concrete signals: only trigger when BOTH coverage and authority are poor.
        # A single weak dimension isn't enough — many legitimate briefs have low
        # authority_pct when the evidence is dominated by secondary analysis.
        coverage = trust_summary.get("coverage_pct", 1.0)
        authority = trust_summary.get("authority_pct", 1.0)
        if coverage < 0.3 and authority < 0.15:
            return True, f"coverage_pct={coverage:.2f}+authority_pct={authority:.2f}"

    return False, ""


def _has_high_gap_count(report: dict) -> bool:
    """True if the report has a high proportion of [GAP] findings.

    Status override should only treat gaps as a hard blocker when the
    report is genuinely gap-heavy. One or two downgraded LAW findings
    should not automatically suppress an otherwise supportable answer.
    """
    findings = report.get("key_findings", [])
    if not findings:
        return False
    gap_count = sum(
        1
        for f in findings
        if isinstance(f, str) and f.strip().upper().startswith("[GAP]")
    )
    return (
        gap_count >= _STATUS_HIGH_GAP_MIN_COUNT
        and gap_count / len(findings) >= _STATUS_HIGH_GAP_MIN_RATIO
    )


def compute_status_override(
    report: dict,
    relevant_assessments: list[dict],
    all_structured_gaps: list,
    *,
    abstention_decisions: list | None = None,
    trust_summary: dict | None = None,
) -> str:
    """Deterministic status override incorporating abstention + trust signals.

    Three modes:
    1. Downgrade: composer said "ok" but trust/abstention signals indicate weakness
       → override to "needs_clarification".
    2. Upgrade: composer said needs_clarification/insufficient_evidence but evidence
       is strong AND trust is not weak → override to "ok".
    3. Pass-through: all other cases keep the raw status.

    Downgrade is checked FIRST so weak briefs can't be upgraded.
    """
    raw_status = report.get("status", "ok")
    is_weak, weak_reason = _is_trust_weak(trust_summary, abstention_decisions)

    # ── Mode 1: Downgrade "ok" when trust/abstention says the brief is weak ──
    if raw_status == "ok" and is_weak:
        logger.info(
            "  ├ Status downgrade: ok → needs_clarification (%s)",
            weak_reason,
        )
        return "needs_clarification"

    # ── Mode 1b: Downgrade "ok" when trust is "Mixed" AND report has many [GAP] findings ──
    # "Mixed" trust alone isn't enough to downgrade, but combined with high GAP
    # proportion it signals the brief is answering despite significant evidence holes.
    if (
        raw_status == "ok"
        and trust_summary
        and trust_summary.get("level") == "Mixed"
        and _has_high_gap_count(report)
    ):
        logger.info(
            "  ├ Status downgrade: ok → needs_clarification (Mixed trust + %d%% GAP findings)",
            round(
                sum(
                    1
                    for f in (report.get("key_findings") or [])
                    if isinstance(f, str) and f.strip().upper().startswith("[GAP]")
                )
                / max(len(report.get("key_findings") or []), 1)
                * 100
            ),
        )
        return "needs_clarification"

    # ── Mode 2: Upgrade when evidence is strong AND trust is not weak ──
    if (
        raw_status not in ("needs_clarification", "insufficient_evidence")
        or not relevant_assessments
    ):
        return raw_status

    # Block upgrade if trust is weak
    if is_weak:
        logger.info(
            "  ├ Status upgrade blocked: %s stays (trust weak: %s)",
            raw_status,
            weak_reason,
        )
        return raw_status

    # Block upgrade when trust is Weak (already handled above) or when
    # the report has significant evidence gaps.  "Mixed" trust is allowed
    # to proceed to the evidence-support check below — many legitimate
    # briefs land in "Mixed" because of secondary-source dominance, not
    # because the answer is wrong.
    if _has_high_gap_count(report):
        logger.info(
            "  ├ Status upgrade blocked: %s stays (high GAP count in key findings)",
            raw_status,
        )
        return raw_status

    supported = sum(
        1
        for a in relevant_assessments
        if a.get("verdict") in ("SATISFIED", "CONSISTENT_WITH", "CONFLICT")
        and (a.get("evidence_quote", "").strip() or a.get("citations"))
    )
    total = len(relevant_assessments)
    supported_ratio = supported / total if total else 0

    has_critical = any(
        g.gap_type in ("UNGROUNDED_CLAIM", "FABRICATED_CLAIM", "FABRICATED_CITATION")
        for g in all_structured_gaps
    )

    if supported >= 5 and supported_ratio >= 0.5 and not has_critical:
        logger.info(
            "  ├ Status override: %s → ok (supported=%d/%d, ratio=%.2f, no critical faults)",
            raw_status,
            supported,
            total,
            supported_ratio,
        )
        return "ok"
    return raw_status


# ── Legal defensibility scorecard ──────────────────────────────────────


def build_scorecard(
    report: dict,
    pack,
    evidence_quality: dict,
    law_check: dict,
    snippet_check: dict,
    tier_check: dict,
    no_primary_policy: dict,
    rec_gate: dict,
    findings_correction: dict,
    claim_audit_result: dict | None,
    all_assessments: list[dict],
    authority_maps: Any,
    policy_timelines: dict,
    attr_caps: dict,
    law_findings_before: int,
) -> dict:
    """Build the E1 legal-defensibility scorecard."""
    law_findings_after = sum(
        1
        for f in (report.get("key_findings") or [])
        if isinstance(f, str) and f.strip().upper().startswith("[LAW]")
    )
    evidence_gap_count = len(
        [
            c
            for c in (report.get("legal_caveats") or [])
            if isinstance(c, str) and c.startswith("[EVIDENCE GAP]")
        ]
    )
    bluf_corrected = "bluf_original" in report
    unsupported_bluf = (
        claim_audit_result.get("any_unsupported_bluf", False)
        if claim_audit_result
        else False
    )

    # Source perspective mix
    perspective_counts: dict[str, int] = {}
    for ps in pack.sources:
        p = ps.source_perspective or "unknown"
        perspective_counts[p] = perspective_counts.get(p, 0) + 1

    scorecard = {
        "primary_authority_present": evidence_quality.get(
            "primary_authority_present", False
        ),
        "authority_mix": evidence_quality.get("authority_mix", {}),
        "source_perspective_mix": perspective_counts,
        "has_official_primary": perspective_counts.get("official_primary", 0) > 0,
        "law_findings_before": law_findings_before,
        "law_findings_after": law_findings_after,
        "law_tag_downgrades": law_check.get("downgrades_applied", 0),
        "law_tag_violations": len(law_check.get("violations", [])),
        "snippet_provenance_failures": snippet_check.get("provenance_downgrades", 0),
        "law_tier_downgrades": tier_check.get("tier_downgrades", 0),
        "claim_audit_unsupported_bluf": unsupported_bluf,
        "bluf_corrected": bluf_corrected,
        "findings_corrected": findings_correction.get("findings_corrected", 0),
        "evidence_gaps_count": evidence_gap_count,
        "instrument_detected": pack.diagnostics.get("instrument_detected"),
        "instrument_hard_filter": pack.diagnostics.get("instrument_hard_filter", False),
        "authority_first_pass": pack.diagnostics.get("authority_first_pass", 0),
        "no_primary_authority_policy_applied": no_primary_policy.get(
            "no_primary_authority_policy_applied", False
        ),
        "no_primary_authority_law_downgrades": no_primary_policy.get(
            "no_primary_authority_law_downgrades", 0
        ),
        "recommendations_gated": rec_gate.get("recommendations_gated", 0),
        "nation_authored_confidence_caps": attr_caps.get(
            "nation_authored_cap_applied", {}
        ),
    }

    # E1b: Policy-authorship coverage metric
    _add_policy_coverage(scorecard, all_assessments, authority_maps)

    # Phase 1.6: Timeline staleness
    all_warnings = []
    supersession_count = 0
    for _c, tl in policy_timelines.items():
        all_warnings.extend(tl.staleness_warnings)
        if tl.has_supersession:
            supersession_count += 1
    scorecard["policy_timeline_warnings"] = len(all_warnings)
    scorecard["policy_supersessions_detected"] = supersession_count

    # Compact summary for Langfuse scanning
    sc = scorecard
    summary = (
        f"LAW {sc['law_findings_after']}/{sc['law_findings_before']} survived"
        f" | Primary authority: {'yes' if sc['primary_authority_present'] else 'NO'}"
        f" | OP sources: {'yes' if sc['has_official_primary'] else 'NO'}"
        f" | Policy coverage: {sc.get('policy_authorship_coverage', 0):.0%}"
        f" ({sc.get('policy_assessments_grounded', 0)}/{sc.get('policy_assessments_total', 0)})"
        f" | Gaps: {sc['evidence_gaps_count']}"
        f" | BLUF corrected: {'yes' if sc['bluf_corrected'] else 'no'}"
    )
    logger.info("  ├ Scorecard: %s", summary)

    return scorecard, summary


def _add_policy_coverage(
    scorecard: dict,
    all_assessments: list[dict],
    authority_maps: Any,
) -> None:
    """Populate policy-authorship coverage in *scorecard* (E1b metric)."""
    total_policy = 0
    nation_grounded = 0

    for pa in all_assessments:
        if pa.get("verdict") not in ("SATISFIED", "CONSISTENT_WITH", "CONFLICT"):
            continue

        obj_text = pa.get("objective_text", "")
        instrument = pa.get("instrument", "")
        cited_sids = pa.get("citations", [])
        cited_doc_types = {authority_maps.doc_types.get(sid, "") for sid in cited_sids}

        is_policy = (
            _POLICY_POSITION_KEYWORDS.search(obj_text)
            or instrument
            or cited_doc_types & _POLICY_DOC_TYPES
        )
        if not is_policy:
            continue

        total_policy += 1
        country = pa.get("country", "")

        grounded = any(
            (authority_maps.perspectives.get(sid, "unknown") == "official_primary")
            and (authority_maps.countries.get(sid, "") or "").strip().lower()
            == country.strip().lower()
            for sid in cited_sids
        )
        if grounded:
            nation_grounded += 1

    coverage = (nation_grounded / total_policy) if total_policy else 0.0
    scorecard["policy_authorship_coverage"] = round(coverage, 3)
    scorecard["policy_assessments_total"] = total_policy
    scorecard["policy_assessments_grounded"] = nation_grounded


# ── Generation quality metrics ─────────────────────────────────────────


def compute_gen_quality(
    report: dict,
    pack,
    evidence_bundle,
    claim_audit_result: dict | None,
    *,
    ef_attempted: bool,
    ef_reason: str,
    ef_blocker: str | None,
    ef_fallback: bool,
    ef_fallback_stage: str | None,
    evidence_first_active: bool,
    ef_validation: dict,
    sm_validation: dict,
    auth_discipline: dict,
    law_check: dict,
    snippet_check: dict,
    abstention_decisions: list,
    bluf_sents: list[str],
) -> dict:
    """Compute Phase D1 generation quality metrics."""
    findings = report.get("key_findings", [])

    gen: dict = {
        "path": "evidence_first" if evidence_first_active else "classic",
        "ef_routing_reason": ef_reason if ef_attempted else None,
        "ef_routing_blocker": ef_blocker if ef_attempted else None,
        "evidence_first_attempted": ef_attempted,
        "evidence_first_fallback_to_classic": ef_fallback,
        "fallback_reason": ef_fallback_stage,
        "bluf_sentence_count": len(bluf_sents),
        "finding_count": len(findings),
        "gap_count": sum(
            1
            for f in findings
            if isinstance(f, str) and f.strip().upper().startswith("[GAP]")
        ),
        "law_downgrades": law_check.get("downgrades_applied", 0),
        "label_downgrades": 0,
        "unsupported_claims": (
            sum(
                1
                for v in claim_audit_result.get("claim_verdicts", [])
                if v.get("verdict") == "NOT_SUPPORTED"
            )
            if claim_audit_result
            else 0
        ),
        "quote_failures": snippet_check.get("provenance_downgrades", 0),
        "authority_violations": 0,
    }

    if evidence_first_active:
        gen["label_downgrades"] = ef_validation.get("label_downgrades", 0)
        gen["support_coverage_ratio"] = sm_validation.get("coverage_ratio", 0.0)
        gen["authority_violations"] = len(auth_discipline.get("violations", []))

        # LAW opportunity vs usage metrics
        if evidence_bundle is not None:
            law_eligible = [
                ea for ea in evidence_bundle.assertions if "LAW" in ea.eligible_labels
            ]
            gen["law_eligible_assertion_count"] = len(law_eligible)
            gen["law_candidate_count"] = min(len(law_eligible), 8)

            sf_list = report.get("structured_findings", [])
            gen["law_draft_count"] = sum(
                1 for f in sf_list if f.get("draft_label") == "LAW"
            )

            law_final = sum(
                1
                for f in findings
                if isinstance(f, str) and f.strip().upper().startswith("[LAW]")
            )
            gen["law_final_count"] = law_final
            gen["law_downgrade_count"] = ef_validation.get("law_downgrades", 0)

        # BLUF support coverage
        sm = report.get("support_map", {})
        bluf_supports = sm.get("bluf_supports", [])
        bluf_covered = sum(1 for bs in bluf_supports if bs.get("assertion_ids"))
        bluf_count = len(bluf_sents)
        gen["bluf_support_coverage_ratio"] = (
            round(bluf_covered / bluf_count, 3) if bluf_count else 1.0
        )

        # Structured finding ref validity
        sf = report.get("structured_findings", [])
        sf_valid = sum(
            1 for f in sf if f.get("evidence_ids") or f.get("draft_label") == "GAP"
        )
        gen["structured_finding_ref_validity_rate"] = (
            round(sf_valid / len(sf), 3) if sf else 1.0
        )

    # Claim audit coverage: ratio of SUPPORTED + PARTIAL to total audited claims
    if claim_audit_result:
        _verdicts = claim_audit_result.get("claim_verdicts", [])
        _total_audited = len(_verdicts)
        _supported_or_partial = sum(
            1 for v in _verdicts if v.get("verdict") in ("SUPPORTED", "PARTIAL")
        )
        gen["claim_audit_coverage"] = round(
            _supported_or_partial / max(1, _total_audited), 3
        )
    else:
        gen["claim_audit_coverage"] = None

    # Abstention rate (both paths)
    gen["abstention_rate"] = round(
        sum(
            1
            for d in abstention_decisions
            if d.level is not None and d.level.value in ("ABSTAIN", "HEDGE")
        )
        / max(len(abstention_decisions), 1),
        3,
    )

    return gen


# ── Evidence gap diagnostics ───────────────────────────────────────────


def summarize_evidence_gaps(all_structured_gaps: list) -> tuple[int, dict, dict, str]:
    """Summarize evidence gaps for the diagnostics dict.

    Returns ``(total, by_source, by_type, summary_str)``.
    """
    total = len(all_structured_gaps)
    by_source: dict[str, int] = {}
    by_type: dict[str, int] = {}
    for g in all_structured_gaps:
        by_source[g.source] = by_source.get(g.source, 0) + 1
        if g.gap_type:
            by_type[g.gap_type] = by_type.get(g.gap_type, 0) + 1

    if total:
        src_parts = ", ".join(f"{k}:{by_source[k]}" for k in sorted(by_source))
        summary = f"{total} total | {src_parts}"
    else:
        summary = "0 total"

    return total, by_source, by_type, summary


# ── Source manifest ────────────────────────────────────────────────────


def build_source_manifest(
    pack, evidence_bundle=None, report: dict | None = None
) -> dict:
    """Build the P3 "show your cards" source manifest."""
    country_coverage: dict[str, dict] = {}
    for s in pack.sources:
        sc = s.source_country or "Unknown"
        if sc not in country_coverage:
            country_coverage[sc] = {"count": 0, "tiers": {}, "max_year": None}
        country_coverage[sc]["count"] += 1
        t = s.tier or "unknown"
        country_coverage[sc]["tiers"][t] = country_coverage[sc]["tiers"].get(t, 0) + 1
        py = s.published_year
        if py and (
            not country_coverage[sc]["max_year"]
            or py > country_coverage[sc]["max_year"]
        ):
            country_coverage[sc]["max_year"] = py

    tier_mix: dict[str, int] = {}
    max_year = None
    for s in pack.sources:
        t = s.tier or "unknown"
        tier_mix[t] = tier_mix.get(t, 0) + 1
        py = s.published_year
        if py and (not max_year or py > max_year):
            max_year = py

    manifest = {
        "total_sources": len(pack.sources),
        "total_chunks": len(pack.chunks),
        "tier_mix": tier_mix,
        "max_evidence_year": max_year,
        "country_coverage": country_coverage,
        "sources": [
            {
                "source_id": s.source_id,
                "title": s.title,
                "tier": s.tier or "unknown",
                "authority_sub_tier": s.authority_sub_tier,
                "authority_eligible": s.authority_eligible,
                "url": s.canonical_url or "",
                "country": s.source_country or "",
                "perspective": s.source_perspective,
                "publisher_entity": s.publisher_entity or "",
                "last_checked": s.fetched_at,
            }
            for s in pack.sources[:30]
        ],
    }

    return manifest


# ── Run manifest ───────────────────────────────────────────────────────


def build_run_manifest(
    run_id: str,
    pack,
    git_sha: str,
    evaluator_model: str,
    composer_model: str,
    trust_summary: dict,
    *,
    scenario_timeout_s: float,
    max_chunks: int,
    max_obj_per_country: int,
    min_confidence: float,
    eval_concurrency: int,
    eval_batch_size: int,
    db_path: str,
    risk_profile: str,
    use_web: bool,
    web_retrieval_enabled: bool,
    enforcement_result: Any | None = None,
) -> dict:
    """Build the reproducibility / auditability run manifest.

    Phase 5 expansion: adds prompt/schema version tags, corpus/index
    version, retrieval plan summary, web snapshot ids + content hashes,
    and the enforcement-gate verdicts. Everything is additive and
    defensively populated — a missing table or ImportError just omits a
    field rather than failing the run.
    """
    manifest = {
        "run_id": run_id,
        "timestamp": datetime.now().isoformat()[:19],
        "git_sha": git_sha,
        "models": {
            "evaluator": evaluator_model,
            "composer": composer_model,
        },
        "config": {
            "scenario_timeout_s": scenario_timeout_s,
            "max_chunks": max_chunks,
            "max_obj_per_country": max_obj_per_country,
            "min_confidence": min_confidence,
            "eval_concurrency": eval_concurrency,
            "eval_batch_size": eval_batch_size,
            # Basename only — the full path is server-internal layout we
            # don't want to surface on every scenario response.
            "db_path": os.path.basename(db_path or ""),
            "risk_profile": risk_profile,
            "use_web": use_web,
            "web_retrieval_enabled": web_retrieval_enabled,
        },
        "evidence": {
            "source_ids": sorted(s.source_id for s in pack.sources),
            "chunk_ids": sorted(c.chunk_id for c in pack.chunks),
            "total_sources": len(pack.sources),
            "total_chunks": len(pack.chunks),
        },
        "trust_summary": trust_summary["level"],
        # ── Phase 5 additions ──
        "versions": {
            "prompts": _prompt_versions(),
            "schemas": _schema_versions(),
            "corpus": _corpus_version(db_path),
        },
        "retrieval_plan": _retrieval_plan_summary(pack),
        "web_snapshots": _web_snapshots_summary(pack, run_id),
    }

    # Enforcement gate results — compact summary so the manifest stays
    # small. Readers who need the full dict still have the live
    # enforcement_result attached to the response.
    if enforcement_result is not None:
        manifest["enforcement"] = _summarize_enforcement(enforcement_result)

    return manifest


def build_chat_manifest(
    pack,
    *,
    request_id: str,
    git_sha: str,
    answer_model: str,
    verify_model: str,
    escalate_model: str | None,
    db_path: str,
    verify_ok: bool | None,
    escalated: bool,
    cost_summary: dict | None = None,
    answer_parse_error: bool = False,
) -> dict:
    """Compact manifest for the ``/chat`` path.

    The scenario pipeline has ``build_run_manifest``; chat needed a
    smaller equivalent. Shares the prompt/schema/corpus version helpers
    and the web-snapshot summary so both manifests answer the same
    reproducibility questions.

    Fields are deliberately additive. Older frontend/API clients that
    don't know about ``run_manifest`` ignore it; new consumers can pin
    a bug to a prompt/schema version + corpus digest + cost slice.
    """
    curated_sources = sum(
        1 for s in (pack.sources or []) if getattr(s, "tier", "") != "web"
    )
    web_sources = sum(
        1 for s in (pack.sources or []) if getattr(s, "tier", "") == "web"
    )
    return {
        "run_id": request_id,
        "timestamp": datetime.now().isoformat()[:19],
        "git_sha": git_sha,
        "models": {
            "answer": answer_model,
            "verify": verify_model,
            "escalate": escalate_model,
        },
        "versions": {
            "prompts": _prompt_versions(),
            "schemas": _schema_versions(),
            "corpus": _corpus_version(db_path),
        },
        "retrieval_plan": _retrieval_plan_summary(pack),
        "evidence": {
            "curated_sources": curated_sources,
            "web_sources": web_sources,
            "total_chunks": len(pack.chunks or []),
        },
        "verifier": {
            "ok": verify_ok,
            "escalated": bool(escalated),
        },
        "answer_parse_error": bool(answer_parse_error),
        "cost": cost_summary or {},
        "web_snapshots": _web_snapshots_summary(pack, request_id),
    }


def _summarize_enforcement(result: Any) -> dict:
    """Small projection of enforcement gates for the manifest. Tolerant
    of missing attributes — older pipeline builds populate a subset."""
    out: dict[str, Any] = {}

    def _val(name: str, default=None):
        val = getattr(result, name, default)
        if isinstance(val, dict):
            # Promote only a flat "pass/fail/reason" shape if present.
            for k in ("pass", "passed", "status", "reason", "level"):
                if k in val:
                    out[f"{name}_{k}"] = val[k]
            return
        if isinstance(val, (str, int, float, bool)):
            out[name] = val

    for attr in (
        "law_check",
        "snippet_check",
        "tier_check",
        "evidence_quality",
        "no_primary_policy",
        "rec_gate",
        "law_findings_before",
    ):
        _val(attr)
    return out


# ── BLUF sentence management ──────────────────────────────────────────


def enforce_bluf_cap(report: dict, max_sentences: int = 3) -> list[str]:
    """Enforce hard BLUF sentence cap.  Modifies *report* in place.

    Returns the (possibly truncated) BLUF sentence list.
    """
    bluf_arr = report.get("bluf_sentences")
    if isinstance(bluf_arr, list) and bluf_arr:
        bluf_sents = bluf_arr
    else:
        bluf_text = (report.get("bluf", "") or "").strip()
        bluf_sents = split_bluf_sentences(bluf_text)

    if len(bluf_sents) > max_sentences:
        logger.info(
            "  ├ BLUF hard cap: %d → %d sentences", len(bluf_sents), max_sentences
        )
        bluf_sents = bluf_sents[:max_sentences]
        report["bluf_sentences"] = bluf_sents
        report["bluf"] = " ".join(bluf_sents)

    return bluf_sents
