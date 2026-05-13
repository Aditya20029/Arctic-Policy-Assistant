"""
Shared scenario evaluation pipeline.

Extracts the common retrieve → rerank → summarize → evaluate → re-search →
stakeholders → compose → risk → citations pipeline used by both
/scenario/analyze and /scenario/confirm endpoints.
"""

import asyncio
import contextvars
import json
import logging
import os
import re
import subprocess as _sp
import time
from collections import defaultdict

from langfuse import observe

from app.config import (
    OPENAI_API_KEY,
    CURATED_DB_PATH,
    EVALUATOR_MODEL,
    COMPOSER_MODEL,
    ANSWER_MODEL,
    COMPOSER_REASONING_EFFORT,
    SCENARIO_TIMEOUT_S,
    EVAL_TIMEOUT_S,
    EVAL_CONCURRENCY,
    EVAL_BATCH_SIZE,
    SCENARIO_MAX_CHUNKS,
    MAX_OBJ_PER_COUNTRY,
    MIN_CONFIDENCE,
    load_allowlist_domains,
    CLAIM_AUDIT_TIMEOUT_S,
    WEB_RETRIEVAL_ENABLED,
    CONFLICT_SNIFF_TIMEOUT_S,
    RERANKER_TIMEOUT_S,
    EVIDENCE_SUMMARY_TIMEOUT_S,
    REPORT_REWRITE_TIMEOUT_S,
)
from app.retrievers.web_search import get_web_api_key
from app.evidence import merge_packs
from app.retrievers.reranker import rerank_chunks
from app.retrievers.relationships import get_allies_opponents
from app.retrievers.objective_web_search import objective_aware_web_search
from app.retrievers.source_quality import boost_evidence_by_source_quality
from app.llm.objective_evaluator import evaluate_objectives
from app.llm.report_composer import compose_report
from app.evidence_gap import (
    EvidenceGap,
)
from app.llm.evidence_summarizer import summarize_evidence_for_country
from app.llm.claim_audit import (
    rewrite_bluf_supported_only,
    deterministic_bluf_rewrite,
    apply_bluf_rewrite,
    correct_unsupported_findings,
    grounding_to_dict,
    validate_assertion_references,
    build_groundings_from_structured_findings,
    audit_and_ground_claims,
)
from app.llm.client import get_openai_client, extract_response_text, llm_call_with_retry
from app.llm.cost_tracker import reset_tracker
from app.analysis.risk_scoring import compute_risk, apply_thresholds, calibrate_risk_result
from app.analysis.confidence_labels import (
    enrich_assessments_with_labels,
    compute_trust_summary,
)
from app.analysis.org_normalization import normalize_agencies_batch
from app.analysis.conflict_detection import (
    CrossCountryConflict,
    detect_cross_country_conflicts,
    detect_policy_gaps,
)
from app.text_utils import sanitize_chunk
from app.temporal import analyze_temporal_context
from app.trust_map import get_trust_map_summary
from app.analysis.policy_graph import build_policy_graph
from app.analysis.calibration_eval import compute_calibration_from_assessments
from app.checkpoint import (
    save_checkpoint as _save_checkpoint_sync,
    delete_checkpoint as _delete_checkpoint_sync,
    cleanup_old_checkpoints as _cleanup_checkpoints_sync,
    load_checkpoint as _load_checkpoint_sync,
    stage_gte,
)
from app.audit import log_run, build_metrics_json
from app.job_manager import PipelineCancelled
from app.pipeline.enforcement import (
    build_authority_maps,
    run_enforcement_gates,
    assemble_evidence_gaps,
)
from app.pipeline.response import (
    compute_status_override,
    build_scorecard,
    compute_gen_quality,
    summarize_evidence_gaps,
    build_source_manifest,
    build_run_manifest,
    enforce_bluf_cap,
)

logger = logging.getLogger(__name__)

# ── Per-session file logging ──
_current_run_id: contextvars.ContextVar[str] = contextvars.ContextVar("_current_run_id", default="")
_LOG_DIR = os.environ.get("LOG_DIR", "logs")
# How many days of per-session logs to keep. Without this, logs/ grows
# without bound — a single day can easily produce hundreds of multi-MB
# session files, and disk pressure kills the FastAPI process.
_LOG_RETENTION_DAYS = int(os.environ.get("LOG_RETENTION_DAYS", "14"))
_LAST_LOG_PRUNE: float = 0.0
_LOG_PRUNE_INTERVAL_S = 3600.0  # at most once per hour


class _RunFileFilter(logging.Filter):
    """Only pass log records from the async context matching this run_id."""

    def __init__(self, target_run_id: str):
        super().__init__()
        self._target = target_run_id

    def filter(self, record):
        return _current_run_id.get("") == self._target


def _prune_old_log_dirs(retention_days: int = _LOG_RETENTION_DAYS) -> None:
    """Delete logs/YYYY-MM-DD directories older than retention_days.

    Called opportunistically at log setup. Writes silently succeed on any
    error — a failed prune should never break a running pipeline.
    """
    global _LAST_LOG_PRUNE
    now = time.time()
    if now - _LAST_LOG_PRUNE < _LOG_PRUNE_INTERVAL_S:
        return
    _LAST_LOG_PRUNE = now
    try:
        if not os.path.isdir(_LOG_DIR):
            return
        cutoff = now - (retention_days * 86400)
        for entry in os.listdir(_LOG_DIR):
            # Only prune dated subdirectories to avoid nuking unrelated files.
            if not re.match(r"^\d{4}-\d{2}-\d{2}$", entry):
                continue
            full = os.path.join(_LOG_DIR, entry)
            try:
                if os.path.isdir(full) and os.path.getmtime(full) < cutoff:
                    import shutil

                    shutil.rmtree(full, ignore_errors=True)
            except OSError:
                continue
    except (OSError, FileNotFoundError) as exc:
        logger.debug("log-dir pruning skipped: %s", exc)


def _setup_session_log(run_id: str) -> logging.FileHandler | None:
    """Create a per-session log file under logs/{date}/session_{run_id}.log."""
    try:
        _prune_old_log_dirs()
        date_dir = os.path.join(_LOG_DIR, time.strftime("%Y-%m-%d"))
        os.makedirs(date_dir, exist_ok=True)
        path = os.path.join(date_dir, f"session_{run_id}.log")
        # RotatingFileHandler caps a single session's log at 10 MB across
        # 3 backups so a runaway pipeline can't fill disk by itself.
        from logging.handlers import RotatingFileHandler

        handler = RotatingFileHandler(
            path, maxBytes=10 * 1024 * 1024, backupCount=3, encoding="utf-8"
        )
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
        handler.addFilter(_RunFileFilter(run_id))
        logging.getLogger().addHandler(handler)
        return handler
    except Exception:
        logger.debug("Failed to create session log file for run=%s", run_id, exc_info=True)
        return None


def _teardown_session_log(handler: logging.FileHandler | None) -> None:
    """Remove and close the per-session file handler."""
    if handler is None:
        return
    try:
        logging.getLogger().removeHandler(handler)
        handler.close()
    except (ValueError, OSError, AttributeError) as exc:
        logger.debug("session log teardown skipped: %s", exc)


def _remaining_stage_budget(
    total_timeout_s: float,
    elapsed_s: float,
    *,
    reserve_s: float = 0.0,
) -> float:
    """Remaining request budget after preserving a reserve for later stages."""
    return max(0.0, total_timeout_s - elapsed_s - reserve_s)


def _bounded_stage_timeout(
    requested_s: float,
    total_timeout_s: float,
    elapsed_s: float,
    *,
    reserve_s: float = 0.0,
    minimum_s: float = 1.0,
) -> float:
    """Cap a stage timeout to the real request time remaining.

    Returns ``0.0`` when the remaining budget is below ``minimum_s`` so callers
    can skip the stage instead of running into the outer request timeout.
    """
    remaining = _remaining_stage_budget(
        total_timeout_s,
        elapsed_s,
        reserve_s=reserve_s,
    )
    if remaining < minimum_s:
        return 0.0
    return min(requested_s, remaining)


# ── Async-safe checkpoint wrappers ──
# The checkpoint module uses sync SQLite.  Running it directly on the
# event-loop thread causes db_pool's async-safety warning and risks
# lock contention under concurrency.  These thin wrappers offload to
# a worker thread.
async def save_checkpoint(
    run_id: str, stage: str, state: dict, stage_data: dict | None = None
) -> None:
    await asyncio.to_thread(_save_checkpoint_sync, run_id, stage, state, stage_data)


async def delete_checkpoint(run_id: str) -> None:
    await asyncio.to_thread(_delete_checkpoint_sync, run_id)


async def cleanup_old_checkpoints() -> None:
    await asyncio.to_thread(_cleanup_checkpoints_sync)


async def load_checkpoint(run_id: str) -> dict | None:
    return await asyncio.to_thread(_load_checkpoint_sync, run_id)


__all__ = [
    # Main pipeline
    "run_scenario_pipeline",
    # Re-exported from app.pipeline.helpers
    "rank_evidence_for_country",
    "build_search_query",
    "build_reasoning_trace",
    "prepare_objectives_by_country",
    "_build_fallback_report",
    "_sync_fetch_source_rows",
    "collect_cited_sources",
    # Re-exported from app.pipeline.re_search
    "compute_re_search_score",
    "RESEARCH_WEIGHT_INSUFFICIENT",
    "RESEARCH_WEIGHT_AUTHORITY_GAP",
    "RESEARCH_WEIGHT_INSTRUMENT_MISMATCH",
    "RESEARCH_WEIGHT_SOURCE_DIVERSITY",
    "RESEARCH_THRESHOLD",
    "RESEARCH_MIN_CANDIDATES",
    # Re-exported from app.pipeline.retrieval
    "retrieve_scenario_evidence",
]

# Cache git SHA at module load — avoids subprocess on every pipeline response
try:
    _GIT_SHA = (
        _sp.check_output(
            ["git", "rev-parse", "--short", "HEAD"], stderr=_sp.DEVNULL, timeout=2
        )
        .decode()
        .strip()
    )
except (_sp.CalledProcessError, OSError):
    _GIT_SHA = "unknown"


# ── Backward-compatible re-exports ──────────────────────────────────────
from app.pipeline.helpers import (  # noqa: E402, F401
    rank_evidence_for_country,
    build_search_query,
    build_reasoning_trace,
    prepare_objectives_by_country,
    _sync_fetch_chunk_rows_for_sources,
    _build_fallback_report,
    _sync_fetch_source_rows,
    _sync_find_primary_legal_source_rows,
    collect_cited_sources,
    infer_legal_instrument_hint,
    infer_legal_reference_hints,
    select_best_law_source_id,
)


from app.pipeline.re_search import (  # noqa: E402, F401
    compute_re_search_score,
    RESEARCH_WEIGHT_INSUFFICIENT,
    RESEARCH_WEIGHT_AUTHORITY_GAP,
    RESEARCH_WEIGHT_INSTRUMENT_MISMATCH,
    RESEARCH_WEIGHT_SOURCE_DIVERSITY,
    RESEARCH_THRESHOLD,
    RESEARCH_MIN_CANDIDATES,
)


from app.pipeline.retrieval import retrieve_scenario_evidence  # noqa: E402, F401


# ── Deterministic [source_id] injection for [LAW] findings ──

_SOURCE_CITE_RE = re.compile(r"\[[CLW][a-f0-9][A-Za-z0-9_]*\]")
_LAW_TAG_RE = re.compile(r"^\[LAW\]", re.IGNORECASE)
_EMPTY_BRACKET_RE = re.compile(r"\[,?\s*\]")


def _build_assertion_source_map(evidence_bundle) -> dict[str, set[str]]:
    """Map assertion_id → set of source_ids from an EvidenceBundle."""
    mapping: dict[str, set[str]] = {}
    for ea in evidence_bundle.assertions:
        sids: set[str] = set()
        for span in getattr(ea, "evidence_spans", []):
            sid = (
                span.get("source_id")
                if isinstance(span, dict)
                else getattr(span, "source_id", None)
            )
            if sid:
                sids.add(sid)
        if hasattr(ea, "source_ids") and ea.source_ids:
            sids.update(ea.source_ids)
        if hasattr(ea, "source_id") and ea.source_id:
            sids.add(ea.source_id)
        mapping[ea.assertion_id] = sids
    return mapping


def _inject_source_ids_into_findings(
    report: dict,
    candidate_sids_by_finding: dict[int, set[str]] | None,
    pack_sources: list,
    source_meta_by_id: dict[str, dict],
    label: str,
) -> int:
    """Inject [source_id] into [LAW] key_findings that lack citations.

    For each uncited [LAW] finding, tries candidate_sids_by_finding first,
    then falls back to the best pack source by authority tier.
    Returns the number of citations injected.
    """
    kf = report.get("key_findings")
    if not kf:
        return 0

    ranked_sources = (
        sorted(
            pack_sources,
            key=lambda s: source_meta_by_id.get(s.source_id, {}).get(
                "authority_tier", 3
            ),
        )
        if pack_sources
        else []
    )
    pack_sid_set = {
        getattr(s, "source_id", None) for s in (pack_sources or [])
    }
    pack_sid_set.discard(None)

    injected = 0
    refused = 0
    for i, finding in enumerate(kf):
        if not isinstance(finding, str):
            continue
        if not _LAW_TAG_RE.match(finding.strip()):
            continue
        if _SOURCE_CITE_RE.search(finding):
            continue

        # Try finding-specific candidates first
        sids = (candidate_sids_by_finding or {}).get(i, set())

        # Fallback: best pack source
        if not sids and ranked_sources:
            sids = {ranked_sources[0].source_id}

        if not sids:
            continue

        best_sid = select_best_law_source_id(
            finding,
            sids,
            source_meta_by_id,
            pack_sources,
        )
        if best_sid and best_sid not in pack_sid_set:
            refused += 1
            continue
        if best_sid:
            cleaned = _EMPTY_BRACKET_RE.sub("", finding).rstrip()
            kf[i] = f"{cleaned} [{best_sid}]"
            injected += 1

    if injected:
        logger.info(
            "  ├ Source-ID injection (%s): added %d citation(s)", label, injected
        )
    if refused:
        logger.warning(
            "  ├ Source-ID injection (%s): refused %d citation(s) not in pack",
            label,
            refused,
        )
    return injected


def derive_citation_map(report: dict, evidence_bundle) -> dict | None:
    """Build a structured, authoritative citation map from the evidence bundle.

    Returns::

        {
          "findings": [{"claim_id": "cf_0", "source_ids": [...]}, ...],
          "bluf_sentences": [{"sentence_index": 0, "source_ids": [...]}, ...],
          "all_cited_source_ids": [... union ...],
        }

    Uses the plan's ``structured_findings[].evidence_ids`` and
    ``support_map`` alongside the bundle's assertion→source mapping — so
    the result cannot contain any source_id that wasn't actually in the
    evidence (no regex, no LLM re-extraction).

    Returns ``None`` when the report lacks structured findings (classic V1
    path); callers should fall back to regex-based extraction in that
    regime.
    """
    structured_findings = report.get("structured_findings")
    if not evidence_bundle or not structured_findings:
        return None

    assertion_sources = _build_assertion_source_map(evidence_bundle)
    support_map = report.get("support_map") or {}
    finding_supports = (
        support_map.get("finding_supports", [])
        if isinstance(support_map, dict)
        else []
    )
    bluf_supports = (
        support_map.get("bluf_supports", [])
        if isinstance(support_map, dict)
        else []
    )

    findings: list[dict] = []
    all_ids: set[str] = set()

    for sf in structured_findings:
        cid = sf.get("claim_id", "")
        sids: set[str] = set()
        for eid in sf.get("evidence_ids", []) or []:
            sids.update(assertion_sources.get(eid, set()))
        for fs in finding_supports:
            if fs.get("claim_id") == cid:
                for aid in fs.get("assertion_ids", []) or []:
                    sids.update(assertion_sources.get(aid, set()))
        findings.append(
            {"claim_id": cid, "source_ids": sorted(sids)}
        )
        all_ids.update(sids)

    bluf_entries: list[dict] = []
    for bs in bluf_supports:
        if not isinstance(bs, dict):
            continue
        idx = bs.get("sentence_index")
        sids: set[str] = set()
        for aid in bs.get("assertion_ids", []) or []:
            sids.update(assertion_sources.get(aid, set()))
        bluf_entries.append(
            {"sentence_index": idx, "source_ids": sorted(sids)}
        )
        all_ids.update(sids)

    return {
        "findings": findings,
        "bluf_sentences": bluf_entries,
        "all_cited_source_ids": sorted(all_ids),
    }


def inject_law_source_ids(
    report: dict,
    pack,
    source_meta_by_id: dict[str, dict],
    evidence_bundle=None,
) -> int:
    """Inject [source_id] citations into all uncited [LAW] findings.

    Runs three passes:
    1. Evidence-bundle path: uses assertion→source mapping from EF bundle
    2. Classic/fallback path: uses pack sources directly (when no bundle)
    3. Safety net: catches any remaining uncited [LAW] findings

    Mutates report["key_findings"] in place. Returns total injections.
    """
    total = 0

    # Pass 1: Evidence-first path — use bundle assertions for precise mapping
    if evidence_bundle and report.get("structured_findings"):
        assertion_sources = _build_assertion_source_map(evidence_bundle)

        # Map structured_findings → source_ids via support_map
        finding_sources: dict[int, set[str]] = {}
        support_map = report.get("support_map", {})
        finding_supports = (
            support_map.get("finding_supports", [])
            if isinstance(support_map, dict)
            else []
        )
        unknown_aids: set[str] = set()
        for idx, sf in enumerate(report.get("structured_findings", [])):
            cid = sf.get("claim_id", "")
            sids: set[str] = set()
            for eid in sf.get("evidence_ids", []):
                if eid not in assertion_sources:
                    unknown_aids.add(eid)
                    continue
                sids.update(assertion_sources[eid])
            for fs in finding_supports:
                if fs.get("claim_id") == cid:
                    for aid in fs.get("assertion_ids", []):
                        if aid not in assertion_sources:
                            unknown_aids.add(aid)
                            continue
                        sids.update(assertion_sources[aid])
            finding_sources[idx] = sids

        if unknown_aids:
            sample = sorted(unknown_aids)[:5]
            logger.warning(
                "  ├ Source-ID injection (ef-bundle): %d hallucinated "
                "assertion_id(s) skipped (sample: %s)",
                len(unknown_aids),
                sample,
            )

        total += _inject_source_ids_into_findings(
            report,
            finding_sources,
            pack.sources,
            source_meta_by_id,
            "ef-bundle",
        )

    # Pass 2: Classic/fallback — no bundle, use pack sources
    if not evidence_bundle and pack.sources:
        total += _inject_source_ids_into_findings(
            report,
            None,
            pack.sources,
            source_meta_by_id,
            "fallback",
        )

    # Pass 3: Safety net — catch anything still uncited
    if pack.sources:
        total += _inject_source_ids_into_findings(
            report,
            None,
            pack.sources,
            source_meta_by_id,
            "safety-net",
        )

    return total


# ── Attribution confidence cap helper ──


def _apply_attribution_confidence_caps(
    assessments: list[dict],
    policy_attribution_results: dict,
    query_intent,
) -> dict:
    """Cap per-assessment confidence when nation-authored sources are missing.

    When *query_intent.requires_nation_authored* is True AND a country has
    ONLY_SECONDARY_EVIDENCE or NO_POLICY_BASIS, cap all assessments for that
    country at 0.50 (producing a "Low" confidence label).

    Returns ``{"nation_authored_cap_applied": {country: count}}``.
    """
    from app.guardrails.policy_attribution_gate import PolicyAttributionLevel

    result: dict[str, int] = {}
    if query_intent is None or not getattr(
        query_intent, "requires_nation_authored", False
    ):
        return {"nation_authored_cap_applied": result}

    _WEAK_LEVELS = {
        PolicyAttributionLevel.ONLY_SECONDARY_EVIDENCE,
        PolicyAttributionLevel.NO_POLICY_BASIS,
    }
    weak_countries: set[str] = set()
    for country, par in (policy_attribution_results or {}).items():
        if par.level in _WEAK_LEVELS:
            weak_countries.add(country)

    if not weak_countries:
        return {"nation_authored_cap_applied": result}

    _CAP = 0.50
    for a in assessments:
        c = a.get("country", "")
        if c not in weak_countries:
            continue
        old_conf = a.get("confidence", 0)
        if old_conf <= _CAP:
            continue  # already below cap
        a["confidence"] = _CAP
        # Recalculate label
        from app.analysis.confidence_labels import confidence_label, evidence_strength

        a["confidence_label"] = confidence_label(_CAP)
        drivers = a.get("confidence_drivers")
        if drivers and isinstance(drivers, dict):
            drivers["label"] = confidence_label(_CAP)
            drivers["strength"] = evidence_strength(_CAP)
        # Annotate reasoning
        note = f" [No {c} primary sources \u2014 confidence capped]"
        reasoning = a.get("reasoning", "")
        if note not in reasoning:
            a["reasoning"] = reasoning + note
        result[c] = result.get(c, 0) + 1

    return {"nation_authored_cap_applied": result}


def _apply_summary_repair(
    report: dict,
    scenario_text: str,
    actions: list[dict],
) -> None:
    """Append constrained fact-sheet repair hints to the executive summary.

    This must run on the final composed report as well as any classic fallback
    re-compose, otherwise repairs applied to an evidence-first draft can be
    lost when the pipeline switches composition modes.
    """
    try:
        from app.pipeline.fact_sheet import (
            extract_fact_sheet,
            validate_summary_coverage,
        )

        fact_sheet = extract_fact_sheet(
            scenario_text,
            actions,
            structured_findings=report.get("structured_findings"),
        )
        summary_check = validate_summary_coverage(
            report.get("executive_summary", ""), fact_sheet
        )
        repair_hints = summary_check.get("repair_hints", [])
        if repair_hints and report.get("executive_summary"):
            repair_text = " ".join(repair_hints)
            report["executive_summary"] = (
                report["executive_summary"].rstrip() + " " + repair_text
            )
            logger.info(
                "  ├ Summary repair: appended %d hint(s) for missing facts",
                len(repair_hints),
            )
    except (ValueError, KeyError, TypeError):
        logger.exception("  ├ Summary validation failed (non-fatal)")


_LAW_TAG_RE = re.compile(r"^\[LAW\]\s*", re.IGNORECASE)
_FINDING_TAG_RE = re.compile(
    r"^\[(?:LAW|POLICY|FACT|INFERENCE|GAP)\]\s*", re.IGNORECASE
)
_SOURCE_CITE_RE = re.compile(r"\[[CLW][a-f0-9][A-Za-z0-9_]*\]")
_LEGAL_FINDING_CUE_RE = re.compile(
    r"\b(?:unc(?:los)?|article\s+\d+|art\.?\s*\d+|polar code|imo|marpol|solas|"
    r"un charter|self-defense|self-defence|freedom of navigation|navigation|"
    r"treaty|statute|regulation|legal)\b",
    re.IGNORECASE,
)


def _preserve_one_law_finding(
    report: dict,
    scenario_text: str,
    pack,
    source_meta_by_id: dict[str, dict],
    evidence_bundle=None,
) -> bool:
    """Deterministically preserve one LAW finding for legal-provision cases.

    Some otherwise strong runs still compose zero ``[LAW]`` findings even when
    the support map and pack clearly contain binding legal authority. This
    helper promotes a single best-supported finding to ``[LAW]`` *before*
    enforcement, so the normal compliance/provenance/tier gates still get the
    final say.
    """
    if pack.diagnostics.get("query_type") != "legal_provision":
        return False

    findings = report.get("key_findings") or []
    structured = report.get("structured_findings") or []
    if not findings or not structured:
        return False
    if any(isinstance(f, str) and _LAW_TAG_RE.match(f.strip()) for f in findings):
        return False

    pack_sources = list(getattr(pack, "sources", []) or [])
    if not pack_sources:
        return False

    instrument_hint = infer_legal_instrument_hint(
        " ".join(
            part
            for part in (
                scenario_text,
                report.get("executive_summary", ""),
                report.get("bluf", ""),
            )
            if part
        )
    )
    reference_hints = {
        ref.lower() for ref in infer_legal_reference_hints(scenario_text) if ref
    }

    def _meta_for_sid(sid: str) -> dict:
        meta = dict(source_meta_by_id.get(sid) or {})
        src = next(
            (s for s in pack_sources if getattr(s, "source_id", None) == sid),
            None,
        )
        if src:
            meta.setdefault("title", getattr(src, "title", "") or "")
            meta.setdefault("instrument", getattr(src, "instrument", "") or "")
            meta.setdefault("doc_type", getattr(src, "doc_type", "") or "")
            meta.setdefault("authority_tier", getattr(src, "authority_tier", None))
            meta.setdefault(
                "authority_sub_tier", getattr(src, "authority_sub_tier", "") or ""
            )
        return meta

    binding_source_ids: set[str] = set()
    for src in pack_sources:
        sid = getattr(src, "source_id", None)
        if not sid:
            continue
        meta = _meta_for_sid(sid)
        doc_type = str(meta.get("doc_type") or "").lower()
        authority_tier = meta.get("authority_tier") or 3
        authority_sub_tier = str(meta.get("authority_sub_tier") or "")
        if (
            doc_type in {"treaty_text", "statute_regulation"}
            or authority_sub_tier == "1A"
        ):
            binding_source_ids.add(sid)
        elif authority_tier <= 1 and doc_type == "official_policy_strategy":
            binding_source_ids.add(sid)

    if not binding_source_ids:
        return False

    support_map = (
        report.get("support_map") if isinstance(report.get("support_map"), dict) else {}
    )
    finding_supports = {
        fs.get("claim_id"): fs
        for fs in support_map.get("finding_supports", [])
        if isinstance(fs, dict) and fs.get("claim_id")
    }

    assertion_labels: dict[str, set[str]] = {}
    assertion_sources: dict[str, set[str]] = {}
    if evidence_bundle is not None:
        for ea in evidence_bundle.assertions:
            assertion_labels[ea.assertion_id] = set(
                getattr(ea, "eligible_labels", []) or []
            )
            sids: set[str] = set()
            for span in getattr(ea, "evidence_spans", []) or []:
                sid = (
                    span.get("source_id")
                    if isinstance(span, dict)
                    else getattr(span, "source_id", None)
                )
                if sid:
                    sids.add(sid)
            assertion_sources[ea.assertion_id] = sids

    best_choice: tuple | None = None
    for idx, sf in enumerate(structured):
        if idx >= len(findings):
            break
        if not isinstance(sf, dict):
            continue
        if str(sf.get("draft_label", "")).upper() == "GAP":
            continue

        finding = findings[idx]
        if not isinstance(finding, str):
            continue

        stripped_finding = _FINDING_TAG_RE.sub("", finding).strip()
        claim_text = str(sf.get("claim_text") or "").strip()
        combined_text = f"{claim_text} {stripped_finding}".strip()
        combined_lower = combined_text.lower()

        fs_entry = finding_supports.get(sf.get("claim_id"))
        assertion_ids = list(sf.get("evidence_ids") or [])
        if fs_entry:
            assertion_ids.extend(fs_entry.get("assertion_ids", []))
        assertion_ids = [aid for aid in dict.fromkeys(assertion_ids) if aid]

        has_law_support = any(
            "LAW" in assertion_labels.get(aid, set()) for aid in assertion_ids
        )
        candidate_sids: set[str] = set()
        for aid in assertion_ids:
            candidate_sids.update(assertion_sources.get(aid, set()))

        best_sid = select_best_law_source_id(
            combined_text,
            candidate_sids or None,
            source_meta_by_id,
            pack_sources,
        )
        binding_match = bool(best_sid and best_sid in binding_source_ids)
        mentions_hint = bool(
            instrument_hint and instrument_hint.lower() in combined_lower
        )
        mentions_ref = any(
            ref in combined_lower or ref.replace("article", "art.") in combined_lower
            for ref in reference_hints
        )
        legal_cue = bool(_LEGAL_FINDING_CUE_RE.search(combined_text))

        if not has_law_support and not binding_match:
            continue

        score = (
            (100 if has_law_support else 0)
            + (40 if mentions_ref else 0)
            + (30 if mentions_hint else 0)
            + (25 if binding_match else 0)
            + (10 if legal_cue else 0)
            + (5 if str(sf.get("draft_label", "")).upper() == "INFERENCE" else 0)
        )
        choice = (score, idx, best_sid, stripped_finding)
        if best_choice is None or choice > best_choice:
            best_choice = choice

    if best_choice is None:
        return False

    _, chosen_idx, best_sid, stripped_finding = best_choice
    structured[chosen_idx]["draft_label"] = "LAW"
    findings[chosen_idx] = f"[LAW] {stripped_finding}".strip()
    if best_sid and not _SOURCE_CITE_RE.search(findings[chosen_idx]):
        findings[chosen_idx] = f"{findings[chosen_idx]} [{best_sid}]"
    logger.info(
        "  ├ LAW preservation: promoted finding %d to [LAW]%s",
        chosen_idx,
        f" using {best_sid}" if best_sid else "",
    )
    return True


async def _augment_pack_with_primary_legal_sources(
    pack,
    scenario_text: str,
    scenario_summary: str,
) -> int:
    """Backfill pack.sources with primary legal sources for inferred article refs.

    This keeps the fix narrow: only augment when the scenario strongly implies a
    specific article-level legal anchor (for example UNCLOS Article 234 in NSR
    pollution-control disputes) and the retrieved pack has not surfaced the
    source on its own.
    """
    instrument_hint = pack.diagnostics.get(
        "instrument_detected"
    ) or infer_legal_instrument_hint(scenario_text or scenario_summary)
    reference_hints = infer_legal_reference_hints(scenario_text or scenario_summary)
    if not instrument_hint or not reference_hints:
        return 0

    rows = await asyncio.to_thread(
        _sync_find_primary_legal_source_rows,
        instrument_hint,
        reference_hints,
        3,
    )
    if not rows:
        return 0

    from app.evidence import Chunk, Source, derive_authority_sub_tier

    existing_ids = {s.source_id for s in pack.sources}
    chunk_rows = await asyncio.to_thread(
        _sync_fetch_chunk_rows_for_sources,
        [row["source_id"] for row in rows if row.get("source_id")],
        1,
        reference_hints,
    )
    chunk_rows_by_source: dict[str, list[dict]] = {}
    for row in chunk_rows:
        chunk_rows_by_source.setdefault(row.get("source_id", ""), []).append(row)

    added = 0
    added_chunks = 0
    for row in rows:
        sid = row.get("source_id")
        if not sid or sid in existing_ids:
            continue
        pack.sources.append(
            Source(
                source_id=sid,
                title=row.get("title") or "",
                canonical_url=row.get("canonical_url") or "",
                tier=row.get("tier") or "curated",
                source_perspective=row.get("source_perspective") or "official_primary",
                source_country=row.get("country") or None,
                authority_sub_tier=derive_authority_sub_tier(
                    row.get("authority_tier"),
                    row.get("policy_expression_type"),
                ),
            )
        )
        existing_ids.add(sid)
        added += 1
        for chunk_row in chunk_rows_by_source.get(sid, []):
            pack.chunks.append(
                Chunk(
                    source_id=sid,
                    chunk_id=chunk_row.get("chunk_id") or f"{sid}:augmented",
                    text=chunk_row.get("text") or "",
                    location={"type": "html"},
                    section_path=chunk_row.get("section_path"),
                    heading=chunk_row.get("heading"),
                )
            )
            added_chunks += 1

    if added:
        pack.diagnostics["legal_authority_augmented"] = True
        pack.diagnostics["legal_authority_augmented_ids"] = [
            r.get("source_id") for r in rows if r.get("source_id") in existing_ids
        ]
        logger.info(
            "  ├ Legal authority augmentation: added %d primary %s source(s) and %d chunk(s) for %s",
            added,
            instrument_hint,
            added_chunks,
            ", ".join(reference_hints),
        )
    return added


# ── Main Pipeline ──


_CONDITIONAL_ACTION_RE = re.compile(
    r"^\s*(?:if|when|unless)\b|\b(?:trigger|only if|contingency|if mission requires|"
    r"if coordinates|if evidence|if legal advice)\b",
    re.IGNORECASE,
)
_ESCALATORY_ACTION_RE = re.compile(
    r"\b(?:planned fon passage|rules for escalation|roe|interdict|interdiction|"
    r"enforce denial|deny authorization|coast guard monitoring|fines|suspend logistic support|"
    r"military|armed|seizure)\b",
    re.IGNORECASE,
)


def _align_recommendation_posture(report: dict, risk_result: dict) -> dict:
    """Separate high-risk conditional/escalatory COAs from the recommended posture."""
    decision = str(risk_result.get("decision") or "").upper()
    overall = str(risk_result.get("overall") or "").lower()
    if decision not in {"GO", "CONDITIONAL GO", "CAUTION"} or overall not in {
        "low",
        "medium",
    }:
        return {"moved_to_contingency": 0}

    moved = 0
    for rec in report.get("recommended_actions", []) or []:
        if not isinstance(rec, dict):
            continue
        if str(rec.get("risk_level") or "").lower() != "high":
            continue
        text = " ".join(
            str(rec.get(k) or "")
            for k in ("action", "trigger", "considerations", "escalation_risk")
        )
        if _CONDITIONAL_ACTION_RE.search(text) or _ESCALATORY_ACTION_RE.search(text):
            rec["confidence_flag"] = "contingency_posture"
            rec["risk_note"] = (
                "Separated from recommended posture because this is a conditional "
                "or escalatory course of action relative to the current risk assessment."
            )
            moved += 1
    return {"moved_to_contingency": moved}


async def _apply_llm_risk_correction(risk_result: dict, report: dict) -> dict:
    """Apply LLM-based risk correction to keyword-scored risk results.

    Reads the BLUF + findings and asks a nano model to rate each risk dimension.
    Uses the LLM assessment as a correction factor (blend 60% keyword + 40% LLM)
    to produce more contextually accurate risk scores.
    """
    bluf = report.get("bluf", "")
    findings = report.get("key_findings", [])
    if not bluf or not findings:
        return risk_result

    try:
        from app.llm.client import get_openai_client, llm_call_with_retry, extract_response_text, record_usage
        from app.config import OPENAI_API_KEY

        client = get_openai_client(OPENAI_API_KEY)
        dims = [d["name"] for d in risk_result.get("dimensions", [])]
        findings_text = "\n".join(findings[:7])

        user_text = f"BLUF: {bluf}\n\nFINDINGS:\n{findings_text}\n\nRate each dimension 0.0-1.0:"
        prompt = (
            "Given a legal analysis BLUF and findings, rate the risk level for each dimension.\n"
            f"Dimensions: {', '.join(dims)}\n"
            "Return JSON: {{\"scores\": {{\"sovereignty\": 0.X, \"treaty\": 0.X, ...}}}}\n"
            "Score meaning: 0.0=no risk, 0.3=low, 0.5=moderate, 0.7=high, 1.0=critical."
        )

        resp = await llm_call_with_retry(
            lambda: client.responses.create(
                model=ANSWER_MODEL,
                input=[
                    {"role": "system", "content": prompt},
                    {"role": "user", "content": user_text},
                ],
                reasoning={"effort": "low"},
                max_output_tokens=500,
                text={"format": {"type": "json_object"}},
            ),
            timeout=10.0,
        )
        record_usage(resp, ANSWER_MODEL, stage="risk_correction")
        raw = extract_response_text(resp)
        llm_scores = json.loads(raw).get("scores", {})

        # Blend: 60% keyword + 40% LLM
        _corrected = 0
        for dim_dict in risk_result.get("dimensions", []):
            name = dim_dict["name"]
            if name in llm_scores:
                llm_score = min(1.0, max(0.0, float(llm_scores[name])))
                keyword_score = dim_dict["score"]
                blended = round(0.6 * keyword_score + 0.4 * llm_score, 3)
                if abs(blended - keyword_score) > 0.05:
                    dim_dict["score"] = blended
                    dim_dict["llm_correction"] = round(llm_score - keyword_score, 3)
                    _corrected += 1

        # Recalculate overall score
        if _corrected > 0:
            total = sum(d["score"] for d in risk_result["dimensions"])
            risk_result["overall_score"] = round(total / len(risk_result["dimensions"]), 3)
            calibrate_risk_result(risk_result)
            logger.info("risk_llm_correction: corrected %d/%d dimensions", _corrected, len(dims))

    except Exception as e:
        logger.info("risk_llm_correction: skipped (%s)", e)

    return risk_result


@observe(name="scenario-pipeline")
async def run_scenario_pipeline(
    scenario_text: str,
    scenario_summary: str,
    actions: list[dict],
    countries: list[str],
    use_web: bool,
    include_evidence: bool,
    run_id: str,
    parser_reasoning: list | None = None,
    parse_ms: int = 0,
    endpoint_name: str = "scenario",
    risk_profile: str = "balanced",
    progress_callback=None,
    cancel_check=None,
    resume_checkpoint: dict | None = None,
    is_generic_scenario: bool = False,
    country_inference_reasoning: str = "",
) -> dict:
    """Wrapper that guarantees session-log teardown even on exceptions.

    Previously, the pipeline set up per-session logging + a ContextVar at
    the start of its ~2500-line body and tore them down at the end — but
    only on the happy path. Any exception mid-pipeline leaked the file
    handler and left the ContextVar token unreset, which cross-polluted
    logs across subsequent jobs on reused event-loop threads.
    """
    _run_id_token = _current_run_id.set(run_id)
    _session_handler = _setup_session_log(run_id)
    # Tag retrieval Prometheus metrics with path="scenario" for the
    # duration of this pipeline run. Reset on every exit branch to keep
    # the label clean across jobs sharing an event-loop worker.
    from app.metrics import set_retrieval_path, reset_retrieval_path

    _retrieval_path_token = set_retrieval_path("scenario")
    try:
        return await _run_scenario_pipeline_impl(
            scenario_text=scenario_text,
            scenario_summary=scenario_summary,
            actions=actions,
            countries=countries,
            use_web=use_web,
            include_evidence=include_evidence,
            run_id=run_id,
            parser_reasoning=parser_reasoning,
            parse_ms=parse_ms,
            endpoint_name=endpoint_name,
            risk_profile=risk_profile,
            progress_callback=progress_callback,
            cancel_check=cancel_check,
            resume_checkpoint=resume_checkpoint,
            is_generic_scenario=is_generic_scenario,
            country_inference_reasoning=country_inference_reasoning,
        )
    finally:
        _teardown_session_log(_session_handler)
        try:
            _current_run_id.reset(_run_id_token)
        except ValueError:
            # Token was already reset (e.g. impl path cleaned up early); ignore.
            pass
        reset_retrieval_path(_retrieval_path_token)


async def _run_scenario_pipeline_impl(
    scenario_text: str,
    scenario_summary: str,
    actions: list[dict],
    countries: list[str],
    use_web: bool,
    include_evidence: bool,
    run_id: str,
    parser_reasoning: list | None = None,
    parse_ms: int = 0,
    endpoint_name: str = "scenario",
    risk_profile: str = "balanced",
    progress_callback=None,
    cancel_check=None,
    resume_checkpoint: dict | None = None,
    is_generic_scenario: bool = False,
    country_inference_reasoning: str = "",
) -> dict:
    """Run the full scenario evaluation pipeline: retrieve → rerank → eval → compose → risk.

    This is the shared pipeline used by both /scenario/analyze and /scenario/confirm.
    Returns the complete response dict.

    Optional job orchestration hooks:
      progress_callback(stage_name, detail) — called at each of the 7 stage boundaries
      cancel_check() → bool — checked at each boundary; raises PipelineCancelled if True

    Resume support:
      resume_checkpoint — checkpoint dict from a previous failed run. When the
      checkpoint stage is >= "evaluated" and contains stored assessments, the
      pipeline skips retrieve + rerank + evaluate (the most expensive stages)
      and jumps straight to compose.
    """

    async def _report(stage_name: str, detail: str | None = None):
        """Report stage entry and check for cancellation.

        Offloads sync DB work to a thread so the event loop stays clean.
        """
        if cancel_check:
            cancelled = await asyncio.to_thread(cancel_check)
            if cancelled:
                raise PipelineCancelled()
        if progress_callback:
            await asyncio.to_thread(progress_callback, stage_name, detail)

    cost = reset_tracker()
    t_start = time.time()
    # Monotonic clock for deadline/budget math — immune to wall-clock jumps
    # (NTP adjustments, manual clock changes, container clock skew), which
    # would otherwise make _elapsed_s go negative or balloon stage timeouts.
    # t_start stays on wall-clock time for logging/diagnostic durations.
    t_start_mono = time.monotonic()
    parser_reasoning = parser_reasoning or []
    _FINALIZATION_RESERVE_S = 20.0
    _MIN_COMPOSE_BUDGET_S = 30.0
    _MIN_OPTIONAL_STAGE_BUDGET_S = 5.0

    # ── Run-scoped logging: auto-prepend run_id for traceability ──
    # Rebind `logger` within this function scope so ALL existing log calls
    # automatically include the run_id. No need to change 80+ individual lines.
    class _RunLogger(logging.LoggerAdapter):
        def process(self, msg, kwargs):
            return f"[run={self.extra['run_id']}] {msg}", kwargs

    logger = _RunLogger(logging.getLogger(__name__), extra={"run_id": run_id})

    # Per-session file logging + ContextVar are set up in the outer
    # run_scenario_pipeline wrapper (which guarantees teardown in a
    # finally block, even on exceptions). Kept as a no-op here so the
    # rest of the function body remains untouched.
    def _cleanup_session_log():
        return None

    logger.info("Pipeline started (countries=%s, actions=%d)", countries, len(actions))

    def _elapsed_s() -> float:
        return time.monotonic() - t_start_mono

    def _time_left(reserve_s: float = 0.0) -> float:
        return _remaining_stage_budget(
            SCENARIO_TIMEOUT_S,
            _elapsed_s(),
            reserve_s=reserve_s,
        )

    def _stage_timeout(
        requested_s: float,
        *,
        reserve_s: float = 0.0,
        minimum_s: float = _MIN_OPTIONAL_STAGE_BUDGET_S,
    ) -> float:
        return _bounded_stage_timeout(
            requested_s,
            SCENARIO_TIMEOUT_S,
            _elapsed_s(),
            reserve_s=reserve_s,
            minimum_s=minimum_s,
        )

    # ── Request tracing ──
    try:
        from app.main_shared import _request_id_var

        _trace_id = _request_id_var.get("")
    except (ImportError, LookupError):
        _trace_id = run_id  # Fallback to run_id

    # ── Phase 2.2: Query Intent Classification (runs immediately, no LLM) ──
    from app.analysis.query_intent import classify_query_intent

    query_intent = classify_query_intent(scenario_text, actions)
    logger.info(
        "  ├ Query intent: %s (sensitivity=%.1f, countries=%s)",
        query_intent.intent.value,
        query_intent.attribution_sensitivity,
        query_intent.detected_countries,
    )

    await save_checkpoint(
        run_id,
        "started",
        {
            "scenario_text": scenario_text,
            "scenario_summary": scenario_summary,
            "actions": actions,
            "countries": countries,
        },
    )

    # ── Stage 0: Retrieve ──
    await _report("retrieve")
    t_ret = time.time()
    search_query = build_search_query(scenario_summary, actions)
    objectives, pack = await retrieve_scenario_evidence(
        search_query,
        scenario_summary,
        actions,
        countries,
        use_web,
    )

    _retrieval_elapsed = time.time() - t_ret
    logger.info(
        f"  ├ Retrieval: {len(objectives)} objectives, {len(pack.chunks)} evidence chunks  ({_retrieval_elapsed:.2f}s)"
    )

    # Prometheus: total retrieval window for this scenario run. Individual
    # lanes (curated, web, rerank) are already recorded via decorator at
    # their entry points; this captures the end-to-end roll-up.
    from app.metrics import record_retrieval as _record_retrieval
    from app.metrics import record_rescue as _record_rescue

    _record_retrieval(
        "total",
        _retrieval_elapsed,
        pack=pack,
        status="ok" if pack.chunks else "degraded",
    )
    # Surface the rescue signals that live in pack.diagnostics so they
    # show up as low-cardinality counters on the dashboard.
    if pack.diagnostics.get("legal_anchor_corrective"):
        _record_rescue("legal_anchor")

    # ── Scenario coverage check (thin-country warning) ──
    try:
        from app.analysis.coverage_map import check_scenario_coverage

        _coverage = check_scenario_coverage(str(CURATED_DB_PATH), countries)
        pack.diagnostics["scenario_coverage"] = _coverage
        if _coverage.get("thin_countries"):
            logger.info(
                "  ├ Coverage warning: thin evidence for %s",
                _coverage["thin_countries"],
            )
    except Exception as e:
        logger.debug("Coverage check failed (non-fatal): %s", e)

    # ── Chunk quality filter — remove metadata, TOCs, garbled text ──
    try:
        from app.analysis.chunk_quality import filter_chunks

        pack.chunks, _quality_removed = filter_chunks(pack.chunks)
        if _quality_removed:
            pack.diagnostics["chunk_quality_removed"] = _quality_removed
            logger.info(
                "  ├ Chunk quality: removed %d low-quality chunks", _quality_removed
            )
    except Exception as e:
        logger.debug("Chunk quality filter failed (non-fatal): %s", e)

    await save_checkpoint(
        run_id,
        "retrieved",
        {
            "scenario_text": scenario_text,
            "scenario_summary": scenario_summary,
            "actions": actions,
            "countries": countries,
            "objectives_count": len(objectives),
            "evidence_chunks": len(pack.chunks),
        },
    )

    if not pack.chunks and not objectives:
        await delete_checkpoint(run_id)
        total_ms = round((time.time() - t_start) * 1000)
        return {
            "status": "insufficient_evidence",
            "scenario_summary": scenario_summary,
            "parsed_actions": actions,
            "assessments": [],
            "violations_by_country": {},
            "executive_summary": "Insufficient evidence to analyze this scenario.",
            "key_findings": [],
            "diagnostics": {
                "total_ms": total_ms,
                "countries": countries,
                "evidence_chunks": 0,
                "objectives_retrieved": 0,
            },
        }

    # ── Curated-vs-web conflict detection (runs in parallel with reranker) ──
    conflict_sniff_task = None
    if use_web and pack.chunks:
        try:
            from app.evidence import (
                detect_tier_overlap,
                prepare_conflict_sniff_input,
                CONFLICT_SNIFF_SCHEMA,
                CONFLICT_SNIFF_PROMPT,
            )

            tier_overlap = detect_tier_overlap(pack)
            pack.diagnostics["tier_overlap"] = tier_overlap
            if tier_overlap.get("has_overlap"):
                sniff_input = prepare_conflict_sniff_input(pack)
                if sniff_input:

                    async def _sniff_conflicts():
                        try:
                            client = get_openai_client(OPENAI_API_KEY)
                            user_msg = (
                                f"CURATED EVIDENCE (authoritative baseline):\n{sniff_input['curated_text']}\n\n"
                                f"WEB EVIDENCE (recent):\n{sniff_input['web_text']}"
                            )
                            from app.config import VERIFY_MODEL as _sniff_model

                            resp = await llm_call_with_retry(
                                lambda: client.responses.create(
                                    model=_sniff_model,
                                    input=[
                                        {
                                            "role": "system",
                                            "content": CONFLICT_SNIFF_PROMPT,
                                        },
                                        {"role": "user", "content": user_msg},
                                    ],
                                    reasoning={"effort": "low"},
                                    max_output_tokens=400,
                                    text={
                                        "format": {
                                            "type": "json_schema",
                                            "name": "conflict_sniff",
                                            "strict": True,
                                            "schema": CONFLICT_SNIFF_SCHEMA,
                                        }
                                    },
                                )
                            )
                            return json.loads(extract_response_text(resp))
                        except (
                            asyncio.TimeoutError,
                            RuntimeError,
                            OSError,
                            ConnectionError,
                            json.JSONDecodeError,
                            ValueError,
                        ):
                            logger.exception("  ├ Conflict sniff failed")
                            return {"conflict_detected": False, "conflicts": []}

                    conflict_sniff_task = asyncio.create_task(
                        asyncio.wait_for(
                            _sniff_conflicts(), timeout=CONFLICT_SNIFF_TIMEOUT_S
                        )
                    )
                    logger.info(
                        f"  ├ Tier overlap detected: {tier_overlap.get('overlap_topics', [])[:3]} — sniffing conflicts"
                    )
        except (ValueError, KeyError, TypeError):
            logger.exception("  ├ Tier overlap detection failed")

    # ── Stage 1: Rerank ──
    await _report("rerank", f"{len(pack.chunks)} chunks")
    reranker_reasoning = []
    # Start stakeholder retrieval early (DB-only, fast) to overlap with LLM work
    stakeholders_task = asyncio.create_task(
        asyncio.to_thread(get_allies_opponents, CURATED_DB_PATH, countries)
    )

    try:
        country_hint = ", ".join(countries) if countries else None
        if not country_hint:
            _qu_actors = pack.diagnostics.get("query_constraints", {}).get("actors", [])
            if _qu_actors:
                country_hint = ", ".join(_qu_actors[:4])
        _query_type = pack.diagnostics.get("query_type")
        _instrument_hint = pack.diagnostics.get("instrument_detected")
        _qc = pack.diagnostics.get("query_constraints", {})
        _timeframe_hint = _qc.get("timeframe")
        _jurisdiction_hint = _qc.get("jurisdiction")
        _post_max = pack.diagnostics.get("post_rerank_max_per_src")
        _DEFAULT_AUTHORITY_HINT = (
            "Treaty text, statutes, and official government instruments are more authoritative "
            "than secondary analysis or commentary. Prefer primary legal sources."
        )
        _AUTHORITY_HINTS = {
            "legal_provision": "This query targets primary legal text. Treaties and official provisions are more authoritative than secondary analysis.",
            "factual": "Official government sources and primary documents are preferred over commentary.",
            "comparison": "When comparing positions, prefer official policy documents and treaty text over third-party analysis.",
            "analytical": "Ground analysis in primary legal and policy sources where available.",
        }
        _authority_hint = _AUTHORITY_HINTS.get(_query_type, _DEFAULT_AUTHORITY_HINT)
        pack = await asyncio.wait_for(
            rerank_chunks(
                OPENAI_API_KEY,
                search_query,
                pack,
                country_hint=country_hint,
                query_type=_query_type,
                instrument_hint=_instrument_hint,
                timeframe_hint=_timeframe_hint,
                jurisdiction_hint=_jurisdiction_hint,
                post_rerank_max_per_src=_post_max,
                authority_hint=_authority_hint,
            ),
            timeout=RERANKER_TIMEOUT_S,
        )
        reranker_reasoning = pack.diagnostics.get("reranker_reasoning", [])
    except (asyncio.TimeoutError, RuntimeError, OSError, ConnectionError) as _rr_exc:
        logger.exception("  ├ Reranker failed/timed out — using original order")
        # Downstream consumers read pack.diagnostics["reranker_reasoning"]
        # unconditionally; make sure the key exists on the failure path so
        # we don't turn a reranker timeout into a KeyError later.
        pack.diagnostics.setdefault("reranker_reasoning", [])
        pack.diagnostics["reranker_failed"] = True
        pack.diagnostics["reranker_failure_reason"] = type(_rr_exc).__name__
        reranker_reasoning = []

    # Collect conflict sniff result (launched in parallel with reranker)
    if conflict_sniff_task:
        try:
            conflict_result = await conflict_sniff_task
            pack.diagnostics["conflict_sniff"] = conflict_result
            if conflict_result.get("conflict_detected"):
                logger.info(
                    f"  ├ Conflict detected: {len(conflict_result.get('conflicts', []))} curated-vs-web contradictions"
                )
        except (asyncio.TimeoutError, asyncio.CancelledError, RuntimeError):
            logger.exception("  ├ Conflict sniff timed out")
            pack.diagnostics["conflict_sniff"] = {
                "conflict_detected": False,
                "conflicts": [],
            }

    # ── Post-rerank source hygiene ──
    # Option A: Drop sources whose title is clearly irrelevant to the scenario
    # (e.g., TASS articles about Armenia/Iran in an Arctic military scenario)
    _scenario_lower = scenario_summary.lower()
    _scenario_countries = {c.lower() for c in countries} if countries else set()
    # Add common Arctic/scenario terms for relevance matching
    _scenario_terms = set()
    for _w in _scenario_lower.split():
        if len(_w) > 4:
            _scenario_terms.add(_w)
    _irrelevant_sources: set[str] = set()
    _OFF_TOPIC_COUNTRIES = {
        "armenia", "iran", "iraq", "syria", "yemen", "libya", "sudan",
        "venezuela", "colombia", "brazil", "argentina", "chile", "peru",
        "thailand", "vietnam", "philippines", "indonesia", "malaysia",
        "nigeria", "kenya", "ethiopia", "somalia", "congo",
        "pakistan", "afghanistan", "bangladesh", "myanmar",
    }
    for s in pack.sources:
        title_lower = (s.title or "").lower()
        if not title_lower or len(title_lower) < 10:
            continue
        # Check if title mentions a clearly off-topic country
        _title_mentions_offtopic = any(
            c in title_lower for c in _OFF_TOPIC_COUNTRIES
            if c not in _scenario_lower
        )
        # Check if title has ANY overlap with scenario terms
        _title_words = {w for w in title_lower.split() if len(w) > 4}
        _has_scenario_overlap = bool(_title_words & _scenario_terms) or bool(
            {w for w in title_lower.split() if len(w) > 3} & _scenario_countries
        )
        if _title_mentions_offtopic and not _has_scenario_overlap:
            _irrelevant_sources.add(s.source_id)

    # NOTE: Option B (score-based source pruning) was removed because Chunk
    # objects don't carry hybrid_score/rerank_score attributes — the scores
    # live in retrieval dicts that are discarded when Chunk dataclasses are
    # created. The score check was returning 0 for all sources and dropping
    # everything non-1A/1B. Title-based filtering (Option A) is sufficient.

    if _irrelevant_sources:
        _before = len(pack.sources)
        pack.sources = [s for s in pack.sources if s.source_id not in _irrelevant_sources]
        pack.chunks = [c for c in pack.chunks if c.source_id not in _irrelevant_sources]
        logger.info(
            "  ├ Source hygiene: dropped %d/%d irrelevant sources (%s)",
            _before - len(pack.sources),
            _before,
            ", ".join(sorted(_irrelevant_sources)[:5]),
        )

    # ── Stage 2: Evaluate ──
    # Resume fast-path: if checkpoint has cached assessments, skip the expensive
    # evaluate stage entirely (saves 30-60s of LLM calls on retry).
    _resume_stage = resume_checkpoint.get("stage") if resume_checkpoint else None
    _resume_data = (
        (resume_checkpoint.get("stage_data") or {}) if resume_checkpoint else {}
    )
    _eval_resumed = (
        _resume_stage is not None
        and stage_gte(_resume_stage, "evaluated")
        and isinstance(_resume_data.get("assessments"), list)
        and len(_resume_data["assessments"]) > 0
    )

    valid_source_ids, combined_evidence, by_country = prepare_objectives_by_country(
        objectives,
        pack,
        scenario_summary=scenario_summary,
        actions=actions,
    )

    # Default timing — overridden below if the stage actually runs
    t_eval = time.time()

    if _eval_resumed:
        all_assessments = _resume_data["assessments"]
        relevant_assessments = [
            a for a in all_assessments if a["verdict"] != "NOT_RELEVANT"
        ]
        _CONFLICT_MIN_CONFIDENCE = max(MIN_CONFIDENCE + 0.1, 0.5)
        relevant_assessments = [
            a
            for a in relevant_assessments
            if a["verdict"] == "INSUFFICIENT_EVIDENCE"
            or (
                a["verdict"] == "CONFLICT"
                and a.get("confidence", 0) >= _CONFLICT_MIN_CONFIDENCE
            )
            or (a["verdict"] != "CONFLICT" and a.get("confidence", 0) >= MIN_CONFIDENCE)
        ]
        evaluator_reasoning = []
        summarizer_reasoning = []
        assessments_backfilled_count = 0
        logger.info(
            "  ├ RESUME: restored %d assessments (%d relevant) from checkpoint — skipping evaluate",
            len(all_assessments),
            len(relevant_assessments),
        )

    if not _eval_resumed:
        await _report("evaluate", f"{len(objectives)} objectives")
        t_eval = time.time()

        # Evidence summarization (parallel per country)
        country_evidence_cache = {}
        summarizer_reasoning = []
        summarize_tasks = {}
        for country in by_country:
            ranked = rank_evidence_for_country(country, combined_evidence)
            summarize_tasks[country] = asyncio.create_task(
                summarize_evidence_for_country(
                    OPENAI_API_KEY, scenario_summary, country, ranked
                )
            )
        summarize_countries = list(summarize_tasks.keys())
        summarize_results = await asyncio.gather(
            *[
                asyncio.wait_for(summarize_tasks[c], timeout=EVIDENCE_SUMMARY_TIMEOUT_S)
                for c in summarize_countries
            ],
            return_exceptions=True,
        )
        for country, result in zip(summarize_countries, summarize_results):
            if isinstance(result, Exception):
                logger.info(f"  ├ Summarization for {country}: skipped ({result})")
                country_evidence_cache[country] = rank_evidence_for_country(
                    country, combined_evidence
                )
            else:
                chunks_list, reasoning_list = result
                country_evidence_cache[country] = chunks_list
                if reasoning_list:
                    summarizer_reasoning.extend(
                        [f"[{country}] {r}" for r in reasoning_list]
                    )

        # Evaluate in batches — semaphore limits concurrency to avoid API rate-limit cascades
        logger.info(
            f"  ├ Eval config: batch_size={EVAL_BATCH_SIZE}, concurrency={EVAL_CONCURRENCY}, timeout={EVAL_TIMEOUT_S}s, countries={len(by_country)}"
        )
        eval_semaphore = asyncio.Semaphore(EVAL_CONCURRENCY)

        async def _eval_with_timeout(batch, country_evidence, batch_label: str):
            async with eval_semaphore:
                try:
                    return await asyncio.wait_for(
                        evaluate_objectives(
                            OPENAI_API_KEY,
                            EVALUATOR_MODEL,
                            scenario_summary,
                            actions,
                            batch,
                            country_evidence[:15],
                            valid_source_ids,
                        ),
                        timeout=EVAL_TIMEOUT_S,
                    )
                except (
                    asyncio.TimeoutError,
                    RuntimeError,
                    OSError,
                    ConnectionError,
                ) as e:
                    logger.info(
                        f"  ├ Eval batch [{batch_label}] {type(e).__name__}: {e}"
                    )
                    # Return INSUFFICIENT_EVIDENCE for all objectives in the timed-out batch.
                    # Mark with _timeout so risk scoring can distinguish timeout artifacts
                    # from genuine evidence insufficiency.
                    fallback = [
                        {
                            "objective_id": obj["objective_id"],
                            "country": obj["country"],
                            "agency": obj["agency"],
                            "objective_text": obj["objective_text"],
                            "verdict": "INSUFFICIENT_EVIDENCE",
                            "confidence": 0.0,
                            "evidence_quote": "",
                            "citations": [],
                            "reasoning": f"Evaluation timed out ({type(e).__name__}).",
                            "_timeout": True,
                        }
                        for obj in batch
                    ]
                    return fallback, [], len(batch)

        eval_tasks = []
        for country, country_objs in by_country.items():
            country_evidence = country_evidence_cache.get(
                country, rank_evidence_for_country(country, combined_evidence)
            )
            for batch_start in range(0, len(country_objs), EVAL_BATCH_SIZE):
                batch = country_objs[batch_start : batch_start + EVAL_BATCH_SIZE]
                eval_tasks.append(
                    _eval_with_timeout(
                        batch, country_evidence, f"{country}/{batch_start}"
                    )
                )

        eval_results = await asyncio.gather(*eval_tasks)

        all_assessments = []
        evaluator_reasoning = []
        assessments_backfilled_count = 0
        for res in eval_results:
            if isinstance(res, Exception):
                logger.warning(f"  ├ Eval batch failed: {res}")
                continue
            assessments_batch, reasoning_batch, batch_backfilled = res
            all_assessments.extend(assessments_batch)
            evaluator_reasoning.extend(reasoning_batch)
            assessments_backfilled_count += batch_backfilled

        relevant_assessments = [
            a for a in all_assessments if a["verdict"] != "NOT_RELEVANT"
        ]
        before_thresh = len(relevant_assessments)

        # Asymmetric confidence thresholds:
        # CONFLICT verdicts need higher bar (false CONFLICT = bad for JAG officers)
        _CONFLICT_MIN_CONFIDENCE = max(MIN_CONFIDENCE + 0.1, 0.5)

        relevant_assessments = [
            a
            for a in relevant_assessments
            if a["verdict"] == "INSUFFICIENT_EVIDENCE"
            or (
                a["verdict"] == "CONFLICT"
                and a.get("confidence", 0) >= _CONFLICT_MIN_CONFIDENCE
            )
            or (a["verdict"] != "CONFLICT" and a.get("confidence", 0) >= MIN_CONFIDENCE)
        ]
        filtered_by_conf = before_thresh - len(relevant_assessments)
        # Per-country breakdown for debugging
        _country_eval_counts: dict[str, dict] = {}
        for a in all_assessments:
            c = a.get("country", "?")
            _country_eval_counts.setdefault(
                c, {"total": 0, "relevant": 0, "not_relevant": 0, "filtered": 0}
            )
            _country_eval_counts[c]["total"] += 1
            if a["verdict"] == "NOT_RELEVANT":
                _country_eval_counts[c]["not_relevant"] += 1
            elif a in relevant_assessments:
                _country_eval_counts[c]["relevant"] += 1
            else:
                _country_eval_counts[c]["filtered"] += 1
        _eval_breakdown = " | ".join(
            f"{c}: {v['relevant']}rel/{v['not_relevant']}nr/{v['filtered']}filt of {v['total']}"
            for c, v in sorted(_country_eval_counts.items())
        )
        logger.info(
            f"  ├ Evaluated: {len(all_assessments)} total, {len(relevant_assessments)} relevant, {filtered_by_conf} filtered  ({time.time() - t_eval:.2f}s)"
        )
        logger.info(f"  ├ Eval breakdown: {_eval_breakdown}")

    # ── Post-hoc calibration remap ──
    # Apply the isotonic calibration curve (derived from 100-scenario empirical
    # baseline) to raw LLM confidences.  This corrects systematic under/over-
    # confidence so the numeric value better matches actual positive-verdict rate.
    # Applied AFTER filtering (so threshold checks use raw values) but BEFORE
    # composition (so the report shows calibrated confidence).
    from app.analysis.calibration_eval import calibrate_confidence

    for a in relevant_assessments:
        raw_conf = a.get("confidence", 0)
        if raw_conf > 0:
            a["raw_confidence"] = raw_conf
            a["confidence"] = round(calibrate_confidence(raw_conf), 4)

    # ── Minimum assessment floor per country ──
    # In bilateral scenarios, ensure each detected country has at least 2
    # relevant assessments.  If a country has fewer (typically because all
    # its objectives were marked NOT_RELEVANT), add INSUFFICIENT_EVIDENCE
    # placeholders so the report acknowledges the country's interests.
    _MIN_ASSESSMENTS_PER_COUNTRY = 2
    _assessed_countries = {}
    for a in relevant_assessments:
        c = a.get("country", "")
        _assessed_countries[c] = _assessed_countries.get(c, 0) + 1
    for c in countries:
        if _assessed_countries.get(c, 0) < _MIN_ASSESSMENTS_PER_COUNTRY:
            _deficit = _MIN_ASSESSMENTS_PER_COUNTRY - _assessed_countries.get(c, 0)
            logger.info(
                "  ├ Assessment floor: %s has %d relevant assessments (min %d) — "
                "adding %d INSUFFICIENT_EVIDENCE placeholder(s)",
                c,
                _assessed_countries.get(c, 0),
                _MIN_ASSESSMENTS_PER_COUNTRY,
                _deficit,
            )
            for _i in range(_deficit):
                _placeholder = {
                    "objective_id": f"FLOOR-{c}-{_i}",
                    "country": c,
                    "agency": "(affected party)",
                    "objective_text": f"{c}'s interests as an affected party in this scenario.",
                    "verdict": "INSUFFICIENT_EVIDENCE",
                    "confidence": 0.3,
                    "evidence_quote": "",
                    "citations": [],
                    "reasoning": f"[GAP] {c} is an affected party but no specific policy objectives "
                    f"were evaluated as relevant. Further evidence on {c}'s position is needed.",
                    "_floor_placeholder": True,
                    "confidence_label": "Low",
                    "confidence_drivers": {
                        "label": "Low",
                        "strength": "Weak",
                        "authority": False,
                        "agreement": "Low",
                        "freshness": "Aging",
                        "coverage": False,
                        "tooltip": f"No specific {c} objectives evaluated — placeholder for bilateral coverage.",
                    },
                }
                relevant_assessments.append(_placeholder)
                all_assessments.append(_placeholder)

    await save_checkpoint(
        run_id,
        "evaluated",
        {
            "scenario_text": scenario_text,
            "scenario_summary": scenario_summary,
            "actions": actions,
            "countries": countries,
            "assessments_total": len(all_assessments),
            "relevant": len(relevant_assessments),
        },
        stage_data={
            "assessments": all_assessments,
            "chunk_ids": sorted({c.chunk_id for c in pack.chunks}),
            "source_ids": sorted({s.source_id for s in pack.sources}),
        },
    )

    # ── Adaptive re-search ──
    re_search_performed = False
    insuf_assessments = [
        a for a in relevant_assessments if a["verdict"] == "INSUFFICIENT_EVIDENCE"
    ]
    # Also target weak CONFLICT verdicts (confidence < 0.5) — these need stronger evidence
    weak_conflict_assessments = [
        a
        for a in relevant_assessments
        if a["verdict"] == "CONFLICT" and a.get("confidence", 0) < 0.5
    ]
    re_search_candidates = insuf_assessments + weak_conflict_assessments

    # Time budget gate: skip re-search when too little request time remains
    time_budget_ok = _time_left(reserve_s=60.0) >= _MIN_OPTIONAL_STAGE_BUDGET_S

    # Compute severity-weighted re-search score using metadata signals
    query_constraints = pack.diagnostics.get("query_constraints", {})
    _pre_research_ids = sorted({c.source_id for c in pack.chunks})
    _pre_research_rows = await asyncio.to_thread(
        _sync_fetch_source_rows,
        _pre_research_ids,
        "source_id, authority_tier, instrument, source_perspective, country",
    )
    re_search_score, re_search_signals = compute_re_search_score(
        relevant_assessments,
        pack,
        query_constraints,
        _prefetched_rows=_pre_research_rows,
    )

    # Trigger re-search when score exceeds threshold.
    # Candidate count gate relaxed: if the score is well above threshold (>0.45),
    # even 1 candidate is enough — the score already integrates authority gaps,
    # instrument mismatches, and source diversity signals.
    _min_candidates = RESEARCH_MIN_CANDIDATES if re_search_score < 0.45 else 1
    # Check Exa budget — re-search is useless without API calls
    from app.retrievers.exa_web import exa_call_budget as _exa_budget_var

    _exa_budget_remaining = _exa_budget_var.get()
    if (
        use_web
        and time_budget_ok
        and re_search_score > RESEARCH_THRESHOLD
        and len(re_search_candidates) >= _min_candidates
        and _exa_budget_remaining >= 1
    ):
        logger.info(
            f"  ├ ⟳ Adaptive re-search triggered: score={re_search_score:.2f}, "
            f"{len(insuf_assessments)} INSUFFICIENT + {len(weak_conflict_assessments)} weak CONFLICT "
            f"out of {len(relevant_assessments)} relevant, signals={re_search_signals}"
        )
        t_research = time.time()

        research_objectives = [
            {
                "country": a.get("country", ""),
                "agency": a.get("agency", ""),
                "objective_text": a.get("objective_text", ""),
            }
            for a in re_search_candidates
        ]

        try:
            _research_timeout = _stage_timeout(
                SCENARIO_TIMEOUT_S * 0.15,
                reserve_s=_FINALIZATION_RESERVE_S + 30.0,
            )
            if _research_timeout <= 0:
                raise TimeoutError("insufficient_request_budget_for_research")
            research_pack = await asyncio.wait_for(
                objective_aware_web_search(
                    research_objectives,
                    [
                        {
                            "source_id": c.source_id,
                            "text": sanitize_chunk(c.text),
                            "source_perspective": {
                                s.source_id: s.source_perspective for s in pack.sources
                            }.get(c.source_id, "unknown"),
                        }
                        for c in pack.chunks
                    ],
                    load_allowlist_domains(),
                    get_web_api_key(),
                    max_queries=min(len(insuf_assessments), 3),
                ),
                timeout=_research_timeout,
            )
            if research_pack.chunks:
                pack = merge_packs(pack, research_pack)
                logger.info(f"  ├ ⟳ Re-search: {len(research_pack.chunks)} new chunks")

                _re_persp_map = {
                    s.source_id: s.source_perspective for s in pack.sources
                }
                evidence_chunks_dicts = [
                    {
                        "source_id": c.source_id,
                        "text": sanitize_chunk(c.text),
                        "source_perspective": _re_persp_map.get(c.source_id, "unknown"),
                    }
                    for c in pack.chunks
                ]
                combined_evidence = boost_evidence_by_source_quality(
                    evidence_chunks_dicts, pack.sources
                )
                valid_source_ids = {s.source_id for s in pack.sources} | {
                    obj.source_id for obj in objectives
                }

                insuf_obj_ids = {a["objective_id"] for a in insuf_assessments}
                retry_objs_by_country = defaultdict(list)
                for od in [o for objs in by_country.values() for o in objs]:
                    if od["objective_id"] in insuf_obj_ids:
                        retry_objs_by_country[od["country"]].append(od)

                retry_tasks = []
                for country, retry_objs in retry_objs_by_country.items():
                    country_evidence = rank_evidence_for_country(
                        country, combined_evidence
                    )
                    for batch_start in range(0, len(retry_objs), EVAL_BATCH_SIZE):
                        batch = retry_objs[batch_start : batch_start + EVAL_BATCH_SIZE]
                        retry_tasks.append(
                            evaluate_objectives(
                                OPENAI_API_KEY,
                                EVALUATOR_MODEL,
                                scenario_summary,
                                actions,
                                batch,
                                country_evidence,
                                valid_source_ids,
                            )
                        )

                retry_results = await asyncio.gather(
                    *retry_tasks, return_exceptions=True
                )
                retry_map = {}
                for res in retry_results:
                    if isinstance(res, Exception):
                        continue
                    retry_batch, retry_reasoning, _retry_backfilled = res
                    evaluator_reasoning.extend(retry_reasoning)
                    for a in retry_batch:
                        if a["verdict"] != "INSUFFICIENT_EVIDENCE":
                            retry_map[a["objective_id"]] = a

                upgraded = 0
                for i, a in enumerate(relevant_assessments):
                    if a["objective_id"] in retry_map:
                        relevant_assessments[i] = retry_map[a["objective_id"]]
                        upgraded += 1
                for i, a in enumerate(all_assessments):
                    if a.get("objective_id") in retry_map:
                        all_assessments[i] = retry_map[a["objective_id"]]

                re_search_performed = True
                from app.metrics import record_rescue as _record_rescue_inner

                _record_rescue_inner("re_search")
                logger.info(
                    f"  ├ ⟳ Re-search complete: {upgraded} upgraded  ({round((time.time() - t_research) * 1000)}ms)"
                )
        except (asyncio.TimeoutError, RuntimeError, OSError, ConnectionError) as e:
            logger.info(f"  ├ ⟳ Re-search failed: {type(e).__name__}: {e}")

    # ── Batch DB fetch for source metadata (thread-safe) ──
    # All downstream code uses _source_meta_rows instead of calling get_connection() directly.
    await _augment_pack_with_primary_legal_sources(
        pack, scenario_text, scenario_summary
    )
    _all_source_ids = sorted(
        {c.source_id for c in pack.chunks} | {s.source_id for s in pack.sources}
    )
    _source_meta_rows: list[dict] = await asyncio.to_thread(
        _sync_fetch_source_rows,
        _all_source_ids,
        "source_id, title, canonical_url, tier, authority_tier, instrument, source_perspective, country, doc_type",
    )
    _source_meta_by_id: dict[str, dict] = {r["source_id"]: r for r in _source_meta_rows}

    # ── Runtime source classification guard ──
    # Analytical papers (think tanks, academic) cannot inherit official_primary
    # or legal_instrument doc_type from ingestion errors.
    _ANALYTICAL_DOMAINS = {
        "belfercenter.org",
        "csis.org",
        "rand.org",
        "carnegie",
        "chathamhouse.org",
        "cfr.org",
        "iiss.org",
        "sipri.org",
        "rusi.org",
        "asil.org",
        "thearcticinstitute.org",
        "brookings.edu",
        "wilsoncenter.org",
    }
    _guard_fixes = 0
    for _sid, _meta in _source_meta_by_id.items():
        _url = _meta.get("canonical_url", "")
        if any(d in _url for d in _ANALYTICAL_DOMAINS):
            if _meta.get("source_perspective") == "official_primary":
                _meta["source_perspective"] = "analytical_secondary"
                _meta["authority_tier"] = 3
                _guard_fixes += 1
            if _meta.get("doc_type") in (
                "statute_regulation",
                "treaty_text",
                "legal_instrument",
            ):
                _meta["doc_type"] = "analysis_report"
                _guard_fixes += 1
    if _guard_fixes:
        logger.info(
            "  ├ Source classification guard: corrected %d analytical sources",
            _guard_fixes,
        )

    # ── Legal-authority lane: extract binding law from evidence ──
    from app.pipeline.law_pack import (
        plan_legal_anchors,
        extract_law_pack,
        augment_pack_with_law_retrieval,
    )

    _instrument_hints = (
        [pack.diagnostics.get("instrument_detected", "")]
        if pack.diagnostics.get("instrument_detected")
        else []
    )
    _legal_plan = plan_legal_anchors(scenario_text, actions, _instrument_hints)

    # Dedicated law retrieval: pull treaty/statute chunks from curated DB
    # even if the main retrieval missed them
    _law_augment = augment_pack_with_law_retrieval(
        pack, _legal_plan, _source_meta_by_id, CURATED_DB_PATH
    )
    if _law_augment.get("added_chunks"):
        logger.info(
            "  ├ Law retrieval: +%d sources, +%d chunks",
            _law_augment["added_sources"],
            _law_augment["added_chunks"],
        )

    _law_pack = extract_law_pack(pack, _legal_plan, _source_meta_by_id)

    # ── Structured analysis (stakeholders already fetching in background) ──
    t_analysis = time.time()
    violations_by_country = defaultdict(list)
    for a in relevant_assessments:
        if a["verdict"] == "CONFLICT":
            violations_by_country[a["country"]].append(a)

    # Build source tier map early — used by both conflict detection and confidence labels
    _source_tiers: dict[str, int] = {}
    _source_dates: dict[str, str] = {}
    # doc_type map — used to exempt legal instruments from freshness penalties
    _source_doc_types: dict[str, str] = {}
    for _sid, _meta in _source_meta_by_id.items():
        _dt = _meta.get("doc_type") or ""
        if _dt:
            _source_doc_types[_sid] = _dt
    # Perspective-aware tier mapping for web sources:
    _WEB_PERSPECTIVE_TIERS = {
        "official_primary": 1,  # gov sites, treaty bodies, IGOs
        "official_adjacent": 2,  # official but not primary policy
        "analytical_secondary": 2,  # think tanks, research institutes
        "academic_research": 2,  # .edu, .ac.uk, etc.
    }
    for _s in pack.sources:
        _s_tier = getattr(_s, "tier", "")
        if _s_tier == "curated":
            _tier_val = 1
        elif _s_tier == "web":
            _persp = getattr(_s, "source_perspective", "unknown") or "unknown"
            _tier_val = _WEB_PERSPECTIVE_TIERS.get(_persp, 3)
        else:
            _tier_val = 2
        _source_tiers[_s.source_id] = _tier_val
        _date_val = getattr(_s, "publish_date", None) or getattr(_s, "fetched_at", None)
        if _date_val:
            _source_dates[_s.source_id] = str(_date_val)

    # ── Pre-compose staleness warnings (lightweight, no LLM) ──
    from app.temporal import compute_staleness as _compute_staleness_early

    _sources_for_staleness = [
        {
            "source_id": _s.source_id,
            "title": _s.title,
            "publish_date": getattr(_s, "publish_date", None),
            "fetched_at": getattr(_s, "fetched_at", None),
            "authority_tier": (
                int(_s.authority_sub_tier[0])
                if getattr(_s, "authority_sub_tier", None)
                and _s.authority_sub_tier[0].isdigit()
                else 3
            ),
            "policy_state": getattr(_s, "policy_state", None),
            "doc_type": getattr(_s, "policy_expression_type", None),
        }
        for _s in pack.sources
    ]
    _pre_staleness_warnings, _ = _compute_staleness_early(_sources_for_staleness)

    structured_conflicts = detect_cross_country_conflicts(
        relevant_assessments, actions, source_tiers=_source_tiers
    )

    # Fallback: synthesize lightweight conflicts from verdict CONFLICTs when
    # bilateral detection finds nothing (e.g. only one country has assessments).
    if not structured_conflicts and violations_by_country:
        for _country, _viols in violations_by_country.items():
            # Determine the other country for country_b
            _other_countries = [c for c in countries if c != _country]
            _country_b = (
                _other_countries[0] if _other_countries else "International Community"
            )
            for _v in _viols[:3]:
                _obj_text = sanitize_chunk(_v.get("objective_text", "policy objective"))
                # Determine contradiction type from objective text
                _obj_lower = _obj_text.lower()
                _contradiction = (
                    "jurisdictional_dispute"
                    if any(
                        kw in _obj_lower
                        for kw in (
                            "jurisdiction",
                            "zone",
                            "eez",
                            "continental shelf",
                            "territorial",
                            "waters",
                            "boundary",
                        )
                    )
                    else "sovereignty_dispute"
                )
                # Build a readable description truncated to 150 chars
                _desc_raw = f"{_country} policy conflicts with {_country_b} regarding {_obj_text}"
                _description = (
                    _desc_raw[:150].rsplit(" ", 1)[0]
                    if len(_desc_raw) > 150
                    else _desc_raw
                )
                structured_conflicts.append(
                    CrossCountryConflict(
                        country_a=_country,
                        country_b=_country_b,
                        tension_type="policy_friction",
                        description=_description,
                        severity="medium",
                        citations=_v.get("citations", [])[:3],
                        evidence_balance="asymmetric",
                        conflict_confidence=max(_v.get("confidence", 0.5) * 0.8, 0.3),
                        conflict_confidence_label="Tentative",
                        evidence_explanation=(
                            f"Synthesized from verdict-level CONFLICT ({_contradiction}); "
                            "no bilateral pair available."
                        ),
                        contradiction_type=_contradiction,
                    )
                )
        if structured_conflicts:
            logger.info(
                "  ├ Synthesized %d conflicts from verdict CONFLICTs (no bilateral pairs)",
                len(structured_conflicts),
            )

    policy_gaps = detect_policy_gaps(all_assessments, actions)

    # ── Phase 3.4: Comparison fairness enforcement ──
    from app.analysis.comparison_fairness import assess_comparison_fairness

    fairness_report = assess_comparison_fairness(
        countries,
        combined_evidence,
        relevant_assessments,
        query_intent=query_intent,
    )
    if fairness_report.imbalances:
        logger.info(
            "  ├ Comparison fairness: %.2f (%d imbalances)",
            fairness_report.fairness_score,
            len(fairness_report.imbalances),
        )

    try:
        stakeholders = await stakeholders_task
    except (asyncio.TimeoutError, RuntimeError, OSError, ConnectionError):
        logger.exception("Stakeholders retrieval failed")
        stakeholders = {"allies": [], "opponents": []}

    # ── Phase 1.3: Policy Attribution Gate ──
    from app.guardrails.policy_attribution_gate import (
        evaluate_policy_attribution_batch,
        build_policy_attribution_summary,
    )

    policy_attribution_results = evaluate_policy_attribution_batch(
        countries, pack.sources
    )
    logger.info(
        "  ├ Policy attribution gate: %s",
        {c: r.level.value for c, r in policy_attribution_results.items()},
    )

    # ── Phase 1.6: Policy Timeline / Supersession ──
    from app.guardrails.policy_timeline import (
        build_policy_timelines_batch,
        enrich_evidence_with_timeline,
    )

    policy_timelines = build_policy_timelines_batch(countries, pack.sources)
    _tl_summary = {
        c: f"{len(tl.entries)} entries ({len(tl.current_policy_source_ids)} current)"
        for c, tl in policy_timelines.items()
    }
    logger.info("  ├ Policy timelines: %s", _tl_summary)

    # ── Stage 3: Compose ──
    await _report("compose", f"{len(relevant_assessments)} assessments")
    t_compose = time.time()
    remaining_budget = _time_left(reserve_s=_FINALIZATION_RESERVE_S)

    # Pre-compute authority tiers and evidence quality BEFORE composition
    # so the composer can hedge appropriately and routing can decide EF vs classic
    _pre_authority_tiers: dict[str, int] = {}
    _pre_authority_sub_tiers: dict[str, str] = {}
    for _sid, _meta in _source_meta_by_id.items():
        _pre_authority_tiers[_sid] = _meta.get("authority_tier") or 3
    # Extract sub-tiers from Source objects (populated by retriever/ingestion)
    for _s in pack.sources:
        if _s.authority_sub_tier:
            _pre_authority_sub_tiers[_s.source_id] = _s.authority_sub_tier

    from app.llm.report_gates import compute_evidence_quality

    pre_evidence_quality = compute_evidence_quality(
        pack.chunks,
        _pre_authority_tiers,
        sources=pack.sources,
        authority_sub_tiers=_pre_authority_sub_tiers,
    )

    # Build evidence chunks with Phase 1.1 metadata + balanced country budget
    _source_meta = {s.source_id: s for s in pack.sources}
    _all_evidence_dicts = []
    for c in pack.chunks:
        _src = _source_meta.get(c.source_id)
        _chunk_dict = {
            "source_id": c.source_id,
            "chunk_id": c.chunk_id,
            "text": sanitize_chunk(c.text),
            "section_path": c.section_path or "",
            "heading": c.heading or "",
            "source_perspective": _src.source_perspective if _src else "unknown",
            "evidence_class": (
                getattr(_src, "evidence_class", "secondary") if _src else "secondary"
            ),
            "nation_position_strength": (
                getattr(_src, "nation_position_strength", "unknown")
                if _src
                else "unknown"
            ),
            "publisher_country": (
                getattr(_src, "publisher_country", None) if _src else None
            ),
            "publisher_type": getattr(_src, "publisher_type", None) if _src else None,
        }
        _all_evidence_dicts.append(_chunk_dict)

    # Role-based evidence selection: prioritize legal authority, contradictions,
    # policy positions over generic top-k. Country-balanced within each role.
    from app.llm.evidence_selector import select_evidence

    _conflict_countries: set[str] = set()
    for _cf in structured_conflicts:
        _conflict_countries.add(_cf.country_a.lower())
        _conflict_countries.add(_cf.country_b.lower())

    _evidence_chunks_for_composer = select_evidence(
        _all_evidence_dicts,
        max_evidence=40,
        countries=countries,
        authority_tiers=_pre_authority_tiers,
        authority_sub_tiers=_pre_authority_sub_tiers,
        conflict_countries=_conflict_countries or None,
    )

    # Enrich evidence chunks with timeline metadata (supersession markers)
    _evidence_chunks_for_composer = enrich_evidence_with_timeline(
        _evidence_chunks_for_composer,
        policy_timelines,
    )

    # ── Evidence-first routing decision ──
    from app.config import (
        EVIDENCE_FIRST_ENABLED,
        EVIDENCE_FIRST_TIER1A_THRESHOLD,
        EVIDENCE_FIRST_MIN_CHUNKS,
        EVIDENCE_FIRST_MIN_ASSERTIONS,
    )

    def _should_use_evidence_first() -> tuple[bool, str, str | None]:
        """Per-request routing: decide whether to use evidence-first composition.

        Returns (use_ef, reason_code, blocker_code).
        """
        if not EVIDENCE_FIRST_ENABLED:
            return False, "disabled", "kill_switch_off"

        total_chunks = len(pack.chunks)
        if total_chunks < EVIDENCE_FIRST_MIN_CHUNKS:
            return False, "disabled", "insufficient_chunks"

        # Check for severe evidence sparsity (no tier 1/2 sources)
        eq = pre_evidence_quality
        _amix = eq.get("authority_mix", {})
        tier1_count = _amix.get("tier1", 0)
        tier2_count = _amix.get("tier2", 0)
        tier1a_count = _amix.get("tier1a", 0)
        tier1b_count = _amix.get("tier1b", 0)
        # Use sub-tier counts as fallback when integer tiers disagree
        effective_authority = tier1_count + tier2_count + tier1a_count + tier1b_count
        if effective_authority == 0:
            return False, "disabled", "no_authority_sources"

        # Positive triggers (any one suffices)
        _query_type = pack.diagnostics.get("query_type")
        _intent = getattr(query_intent, "intent", None)
        _intent_val = _intent.value if _intent else ""

        # Trigger 1: Strong Tier 1A coverage (or 1B as secondary signal)
        if tier1a_count >= EVIDENCE_FIRST_TIER1A_THRESHOLD:
            return True, "tier1a_threshold", None
        # Also trigger if enough 1B sources (official non-binding)
        if tier1b_count >= EVIDENCE_FIRST_TIER1A_THRESHOLD + 1:
            return True, "tier1b_threshold", None

        # Trigger 2: Legal interpretation / legal provision query
        if _query_type == "legal_provision" or _intent_val == "LEGAL_INTERPRETATION":
            return True, "legal_interpretation", None

        # Trigger 3: Conflict detected WITH sufficient authority
        conflict_sniff = pack.diagnostics.get("conflict_sniff", {})
        if conflict_sniff.get("conflict_detected") and effective_authority >= 2:
            return True, "conflict_with_authority", None

        # No triggers matched — check if binding authority absent and intent is not legal/policy
        if not eq.get("binding_authority_present") and _intent_val not in (
            "LEGAL_INTERPRETATION",
            "POLICY_POSITION",
            "POLICY_COMPARISON",
        ):
            return False, "disabled", "no_binding_authority_non_legal"

        return False, "disabled", "no_trigger_matched"

    _use_ef, _ef_reason, _ef_blocker = _should_use_evidence_first()
    _ef_attempted = _use_ef
    _ef_fallback = False
    _ef_fallback_stage = None

    logger.info(
        "  ├ Evidence-first routing: use=%s reason=%s blocker=%s",
        _use_ef,
        _ef_reason,
        _ef_blocker,
    )

    evidence_bundle = None

    # ── Evidence-first synthesis + Report composition ──
    async def _run_synthesis():
        from app.llm.evidence_synthesis import synthesize_evidence_bundle

        try:
            synthesis_budget_s = _stage_timeout(
                min(90.0, max(0.0, remaining_budget) * 0.50),
                reserve_s=_FINALIZATION_RESERVE_S + _MIN_COMPOSE_BUDGET_S,
                minimum_s=6.0,
            )
            if synthesis_budget_s <= 0:
                logger.warning(
                    "  ├ Evidence synthesis skipped — insufficient request budget remains"
                )
                return None
            bundle = await synthesize_evidence_bundle(
                OPENAI_API_KEY,
                pack,
                scenario_summary,
                actions,
                query_intent=query_intent,
                time_budget_s=synthesis_budget_s,
            )
            logger.info(
                f"  ├ Evidence synthesis: {len(bundle.assertions)} assertions, "
                f"{len(bundle.gap_topics)} gaps in {bundle.diagnostics.get('synthesis_time_s', 0):.1f}s"
            )
            return bundle
        except (asyncio.TimeoutError, RuntimeError, OSError, ConnectionError):
            logger.exception(
                "  ├ Evidence synthesis failed — falling back to classic path"
            )
            return None

    def _check_bundle_sufficiency(bundle) -> tuple[bool, str | None]:
        """Post-synthesis check: is the bundle strong enough for evidence-first?"""
        if bundle is None or not bundle.assertions:
            return False, "synthesis_failed"
        if len(bundle.assertions) < EVIDENCE_FIRST_MIN_ASSERTIONS:
            return False, "too_few_assertions"
        # For legal queries, require at least one LAW or POLICY-eligible assertion.
        # POLICY alone is sufficient — a structured evidence-first report with
        # [POLICY] findings is strictly better than a classic-path fallback where
        # the LLM invents [LAW] findings without assertion backing.
        _intent_val = getattr(query_intent, "intent", None)
        _intent_str = _intent_val.value if _intent_val else ""
        if _intent_str in ("LEGAL_INTERPRETATION", "POLICY_POSITION"):
            has_law = any("LAW" in ea.eligible_labels for ea in bundle.assertions)
            has_policy = any("POLICY" in ea.eligible_labels for ea in bundle.assertions)
            if not has_law and not has_policy:
                return False, "no_law_policy_assertions"
            if not has_law and has_policy:
                logger.info(
                    "  ├ Bundle has POLICY but no LAW assertions — proceeding with evidence-first (structured POLICY > unstructured fallback)"
                )
        return True, None

    async def _run_compose(ef_bundle=None):
        try:
            compose_budget_s = _stage_timeout(
                max(0.0, remaining_budget),
                reserve_s=_FINALIZATION_RESERVE_S,
                minimum_s=_MIN_COMPOSE_BUDGET_S,
            )
            if compose_budget_s <= 0:
                logger.warning(
                    "  ├ Report composition skipped — only %.1fs remain before reserve",
                    _time_left(reserve_s=_FINALIZATION_RESERVE_S),
                )
                return _build_fallback_report(
                    scenario_summary,
                    relevant_assessments,
                    structured_conflicts,
                    stakeholders,
                    actions,
                )
            return await asyncio.wait_for(
                compose_report(
                    OPENAI_API_KEY,
                    COMPOSER_MODEL,
                    scenario_summary,
                    actions,
                    relevant_assessments,
                    stakeholders,
                    sorted(valid_source_ids),
                    structured_conflicts=[c.to_dict() for c in structured_conflicts],
                    reasoning_effort=COMPOSER_REASONING_EFFORT,
                    evidence_chunks=_evidence_chunks_for_composer,
                    policy_attribution_results=policy_attribution_results,
                    fairness_report=fairness_report,
                    evidence_quality=pre_evidence_quality,
                    evidence_bundle=ef_bundle,
                    evidence_pack=pack if ef_bundle is not None else None,
                    is_generic_scenario=is_generic_scenario,
                    country_inference_reasoning=country_inference_reasoning,
                    staleness_notes=_pre_staleness_warnings
                    if _pre_staleness_warnings
                    else None,
                    query_type=pack.diagnostics.get("query_type"),
                    query_intent=getattr(
                        getattr(query_intent, "intent", None), "value", None
                    ),
                    law_pack_instruments=_law_pack.diagnostics().get(
                        "law_instruments_found"
                    )
                    if _law_pack
                    else None,
                ),
                timeout=compose_budget_s,
            )
        except asyncio.TimeoutError:
            logger.warning(
                f"  ├ Report composer TIMED OUT after {compose_budget_s:.0f}s (pipeline elapsed={time.time() - t_start:.0f}s)"
            )
            return _build_fallback_report(
                scenario_summary,
                relevant_assessments,
                structured_conflicts,
                stakeholders,
                actions,
            )
        except (RuntimeError, OSError, ConnectionError, ValueError):
            logger.exception("  ├ Report composer failed")
            return _build_fallback_report(
                scenario_summary,
                relevant_assessments,
                structured_conflicts,
                stakeholders,
                actions,
            )

    if _use_ef:
        # Sequential: synthesis first, then compose with bundle (or fallback)
        evidence_bundle = await _run_synthesis()
        _sufficient, _insuf_reason = _check_bundle_sufficiency(evidence_bundle)
        if _sufficient:
            report = await _run_compose(ef_bundle=evidence_bundle)
        else:
            logger.info(
                f"  ├ Bundle insufficiency ({_insuf_reason}), falling back to classic composition"
            )
            _ef_fallback = True
            _ef_fallback_stage = f"bundle_sufficiency:{_insuf_reason}"
            report = await _run_compose(ef_bundle=None)
    else:
        # Classic path only
        report = await _run_compose(ef_bundle=None)

    compose_ms = round((time.time() - t_compose) * 1000)

    # ── Deterministic LAW preservation before enforcement ──
    _preserve_one_law_finding(
        report,
        scenario_text,
        pack,
        _source_meta_by_id,
        evidence_bundle=evidence_bundle,
    )

    # ── Deterministic [source_id] injection for [LAW] findings ──
    inject_law_source_ids(report, pack, _source_meta_by_id, evidence_bundle)

    # ── Structured citation_map (authoritative, no regex) ──
    # Derived from the plan's assertion_ids + bundle's assertion→source map.
    # This becomes the primary source of truth for phantom-citation checks
    # and claim-audit; inline [Cxxx] in prose is now decorative/display-only.
    _cmap = derive_citation_map(report, evidence_bundle)
    if _cmap is not None:
        report["citation_map"] = _cmap
        logger.info(
            "  ├ Citation map: %d findings, %d bluf sentences, %d unique sources",
            len(_cmap["findings"]),
            len(_cmap["bluf_sentences"]),
            len(_cmap["all_cited_source_ids"]),
        )

    # ── Summary coverage validation + targeted repair ──
    _apply_summary_repair(report, scenario_text, actions)

    # ── Post-composition enforcement gates ──
    authority_maps = build_authority_maps(pack, _source_meta_by_id, evidence_bundle)
    enforcement_result = run_enforcement_gates(
        report,
        pack,
        authority_maps,
        query_intent,
        policy_attribution_results,
    )
    law_check = enforcement_result.law_check
    snippet_check = enforcement_result.snippet_check
    tier_check = enforcement_result.tier_check
    evidence_quality = enforcement_result.evidence_quality
    confidence_decomp = enforcement_result.confidence_decomp
    abstention_decisions = enforcement_result.abstention_decisions
    no_primary_policy = enforcement_result.no_primary_policy
    rec_gate = enforcement_result.rec_gate
    _law_findings_before = enforcement_result.law_findings_before

    # ── Post-downgrade tag sync: align key_findings with enforced draft_labels ──
    # Enforcement gates may have downgraded [LAW]→[INFERENCE] in structured_findings.
    # This deterministic step ensures key_findings[i] prefix matches the current label.
    from app.llm.report_composer import _sync_finding_tags

    _tags_corrected = _sync_finding_tags(report)
    if _tags_corrected:
        logger.info(
            "  ├ Tag sync: corrected %d key_findings tags post-enforcement",
            _tags_corrected,
        )

    # ── Law-pack enforcement: downgrade [LAW] findings not backed by law_pack ──
    from app.pipeline.law_pack import validate_law_citations
    from app.llm.report_gates import _downgrade_law_finding

    _source_doc_types = {
        s.source_id: getattr(s, "doc_type", "") or "" for s in pack.sources
    }
    _law_validation = validate_law_citations(
        report, _law_pack, source_doc_types=_source_doc_types
    )
    _law_outside = _law_validation.get("law_findings_outside_pack", [])
    if _law_outside and not _law_pack.is_empty():
        # Only enforce when law_pack is non-empty (otherwise there's nothing to cite)
        for item in _law_outside:
            _downgrade_law_finding(report, item["index"])
        logger.info(
            "  ├ Law-pack enforcement: downgraded %d [LAW] finding(s) not in law_pack",
            len(_law_outside),
        )
    elif _law_outside:
        logger.info(
            "  ├ Law-pack enforcement: skipped (%d [LAW] findings, but law_pack is empty)",
            len(_law_outside),
        )

    # ── Claim↔citation audit + claim-to-span grounding (gated by feature flag + time budget) ──
    bluf_structured_gaps: list[EvidenceGap] = []
    claim_audit_result = None
    claim_groundings: list = []
    # Capture original BLUF sentence count BEFORE any rewrite so that
    # correct_unsupported_findings() maps claim indices correctly.
    from app.llm.report_gates import split_bluf_sentences as _split_bluf_fn

    _bluf_sents_orig = report.get("bluf_sentences")
    if isinstance(_bluf_sents_orig, list) and _bluf_sents_orig:
        _original_bluf_sentence_count = len(_bluf_sents_orig)
    else:
        _original_bluf = (report.get("bluf", "") or "").strip()
        _original_bluf_sentence_count = len(_split_bluf_fn(_original_bluf))

    _evidence_first_active = (
        evidence_bundle is not None
        and not _ef_fallback
        and report.get("structured_findings")
    )
    _sm_validation: dict = {}
    _auth_discipline: dict = {}
    _ef_validation: dict = {}

    if _evidence_first_active:
        # ── Evidence-first path: deterministic validation + grounding ──
        _ef_validation = validate_assertion_references(report, evidence_bundle)
        if _ef_validation["corrections"]:
            logger.info(
                f"  ├ Evidence-first validation: {len(_ef_validation['corrections'])} corrections applied"
            )

        # ── Support map rebuild + validation ──
        from app.llm.report_gates import (
            validate_support_map,
            repair_bluf,
            rebuild_support_map_from_evidence_ids,
        )

        # Rebuild support_map from evidence_ids if LLM hallucinated assertion_ids
        _sm_rebuilt = rebuild_support_map_from_evidence_ids(report, evidence_bundle)
        if _sm_rebuilt:
            logger.info(
                f"  ├ Support map rebuilt from evidence_ids: {_sm_rebuilt} finding(s) repaired"
            )

        _sm_validation = validate_support_map(report, evidence_bundle)
        if _sm_validation["issues"]:
            logger.info(
                f"  ├ Support map: {len(_sm_validation['issues'])} issue(s), "
                f"coverage={_sm_validation['coverage_ratio']:.2f}"
            )

        # ── Soft-repair vs hard-fallback split ──
        from app.config import EVIDENCE_FIRST_SUPPORT_MAP_COVERAGE_MIN

        _bluf_issues = [i for i in _sm_validation["issues"] if "BLUF sentence" in i]
        _finding_issues = [
            i for i in _sm_validation["issues"] if "BLUF sentence" not in i
        ]
        _has_hard_failure = (
            _sm_validation["coverage_ratio"] < EVIDENCE_FIRST_SUPPORT_MAP_COVERAGE_MIN
            or len(_finding_issues) > 0
        )
        _has_bluf_only_issues = len(_bluf_issues) > 0 and not _has_hard_failure

        if _has_bluf_only_issues:
            # ── BLUF-only issues: accept the report as-is ──
            # The findings are valid and well-evidenced.  BLUF traceability
            # to specific assertion IDs is a metadata concern — the repair
            # loop fails more often than it succeeds (positional-index
            # mismatch creates empty assertion_ids that re-fail validation)
            # and wastes the entire remaining budget on a re-composition
            # that can never run.  Accepting the report preserves the
            # high-quality composed output instead of discarding it.
            logger.info(
                f"  ├ BLUF support issues ({len(_bluf_issues)}) — accepted (findings valid, skipping repair)"
            )

        elif _has_hard_failure:
            # ── Hard fallback: finding-level support failures ──
            logger.warning(
                f"  ├ Support map hard failure (coverage={_sm_validation['coverage_ratio']:.2f}, "
                f"finding_issues={len(_finding_issues)}) — fallback triggered"
            )
            _ef_fallback = True
            _ef_fallback_stage = f"support_map_validation:coverage={_sm_validation['coverage_ratio']:.2f}"

        # ── Post-validation fallback: if EF validation failed, re-compose classic ──
        if _ef_fallback:
            logger.warning(
                f"  ├ EF validation fallback ({_ef_fallback_stage}) — re-composing with classic path"
            )
            report = await _run_compose(ef_bundle=None)
            _apply_summary_repair(report, scenario_text, actions)
            evidence_bundle = None  # prevent EF artifacts in response

        if not _ef_fallback:
            # ── Authorities source discipline ──
            from app.llm.report_gates import validate_authorities_source_discipline

            _auth_discipline = validate_authorities_source_discipline(
                report, evidence_bundle
            )
            if _auth_discipline["violations"]:
                logger.info(
                    f"  ├ Authority discipline: {len(_auth_discipline['violations'])} violation(s), "
                    f"caveat_added={_auth_discipline['caveat_added']}"
                )

            claim_groundings = build_groundings_from_structured_findings(
                report, evidence_bundle
            )
            _grounded_count = len(claim_groundings)
            logger.info(
                f"  ├ Evidence-first grounding: {_grounded_count} groundings built deterministically"
            )

    # ── Self-critique: quick check for overstatement before formal audit ──
    # Reads BLUF + findings against evidence and hedges any claims that
    # go beyond what the evidence directly supports.
    _critique_timeout = _stage_timeout(8.0, reserve_s=15.0)
    if _critique_timeout >= 3.0 and report.get("key_findings"):
        try:
            from app.llm.self_critique import critique_and_hedge

            report = await asyncio.wait_for(
                critique_and_hedge(OPENAI_API_KEY, report, pack),
                timeout=_critique_timeout,
            )
            logger.info("  ├ Self-critique: applied hedging to overstatements")
        except (asyncio.TimeoutError, Exception) as e:
            logger.info(f"  ├ Self-critique: skipped ({type(e).__name__})")

    # Classic audit runs when: (a) EF was never active, or (b) EF validation triggered fallback
    # Use a tighter reserve (2s vs 5s) to maximize the chance audit runs —
    # an unaudited report is worse than a slightly late response.
    _audit_timeout = _stage_timeout(
        CLAIM_AUDIT_TIMEOUT_S,
        reserve_s=2.0,
    )
    # Run claim audit on ALL composition paths (EF and classic).
    # EF reports have structured_findings with evidence_ids, but the BLUF
    # and key_findings still benefit from independent grounding verification.
    # Claim audit minimum is 3s (lower than the general 5s minimum for optional stages)
    # because an unaudited report with claim_grounding_total=0 is a quality failure.
    _CLAIM_AUDIT_MIN_BUDGET_S = 3.0
    logger.info(
        f"  ├ Claim audit budget: {_audit_timeout:.1f}s (min={_CLAIM_AUDIT_MIN_BUDGET_S}s, ef_active={_evidence_first_active})"
    )
    if _audit_timeout >= _CLAIM_AUDIT_MIN_BUDGET_S:
        # ── Combined audit + grounding (single LLM call) ──
        # Use ANSWER_MODEL for claim audit; nano-class models can truncate
        # large structured JSON outputs because reasoning tokens consume the budget
        from app.config import ANSWER_MODEL as _claim_audit_model

        try:
            _combined = await asyncio.wait_for(
                audit_and_ground_claims(
                    OPENAI_API_KEY, report, pack, model=_claim_audit_model
                ),
                timeout=_audit_timeout,
            )
            _ef_groundings_backup = list(claim_groundings)  # preserve EF groundings
            _llm_groundings = _combined.pop("groundings", [])
            # Use LLM groundings only if they contain actual support data;
            # if all are SKIPPED (LLM truncation), prefer the deterministic EF groundings.
            _has_real_groundings = any(
                getattr(g, "support_type", "SKIPPED") not in ("SKIPPED", "")
                for g in (_llm_groundings or [])
            )
            claim_groundings = (
                _llm_groundings
                if _has_real_groundings
                else (_ef_groundings_backup or _llm_groundings)
            )
            claim_audit_result = _combined
            if claim_audit_result and claim_audit_result.get("any_unsupported_bluf"):
                # Corrective rewrite instead of [CAUTION] flag
                try:
                    rewrite = await asyncio.wait_for(
                        rewrite_bluf_supported_only(
                            OPENAI_API_KEY, report, claim_audit_result
                        ),
                        timeout=REPORT_REWRITE_TIMEOUT_S,
                    )
                    gap_count = apply_bluf_rewrite(
                        report, claim_audit_result, rewrite, bluf_structured_gaps
                    )
                    logger.info(
                        f"  ├ Claim audit: corrected BLUF, {gap_count} evidence gaps added"
                    )
                except (
                    asyncio.TimeoutError,
                    RuntimeError,
                    OSError,
                    ConnectionError,
                ) as rewrite_err:
                    rewrite = deterministic_bluf_rewrite(report, claim_audit_result)
                    gap_count = apply_bluf_rewrite(
                        report, claim_audit_result, rewrite, bluf_structured_gaps
                    )
                    logger.info(
                        f"  ├ Claim audit: rewrite failed ({type(rewrite_err).__name__}), used deterministic fallback with {gap_count} evidence gaps"
                    )
            elif claim_audit_result:
                logger.info(
                    f"  ├ Claim audit: {claim_audit_result.get('audit_summary', 'ok')}"
                )
            # Log grounding stats from combined result
            if claim_groundings:
                _grounded_count = sum(
                    1
                    for g in claim_groundings
                    if g.support_type in ("SUPPORTS", "PARTIALLY_SUPPORTS")
                )
                _skipped_count = sum(
                    1 for g in claim_groundings if g.support_type == "SKIPPED"
                )
                logger.info(
                    f"  ├ Claim grounding: {len(claim_groundings)} claims, {_grounded_count} grounded, {_skipped_count} skipped"
                )

            # Post-grounding BLUF check: if any BLUF grounding is UNRELATED,
            # trigger corrective rewrite even if claim audit didn't flag it.
            # This catches operational recommendations that slipped past the
            # claim extraction filter and got grounded as UNRELATED.
            if (
                claim_audit_result
                and not claim_audit_result.get("any_unsupported_bluf")
                and claim_groundings
            ):
                _bluf_groundings = [
                    g
                    for g in claim_groundings
                    if getattr(g, "report_section", "") == "bluf"
                    and getattr(g, "support_type", "") == "UNRELATED"
                ]
                if _bluf_groundings:
                    claim_audit_result["any_unsupported_bluf"] = True
                    logger.info(
                        f"  ├ Post-grounding: {len(_bluf_groundings)} BLUF sentence(s) grounded as UNRELATED — triggering corrective rewrite"
                    )
                    try:
                        rewrite = await asyncio.wait_for(
                            rewrite_bluf_supported_only(
                                OPENAI_API_KEY, report, claim_audit_result
                            ),
                            timeout=REPORT_REWRITE_TIMEOUT_S,
                        )
                        gap_count = apply_bluf_rewrite(
                            report, claim_audit_result, rewrite, bluf_structured_gaps
                        )
                        logger.info(
                            f"  ├ Post-grounding BLUF rewrite: corrected, {gap_count} evidence gaps added"
                        )
                    except (
                        asyncio.TimeoutError,
                        RuntimeError,
                        OSError,
                        ConnectionError,
                    ) as rewrite_err:
                        rewrite = deterministic_bluf_rewrite(report, claim_audit_result)
                        gap_count = apply_bluf_rewrite(
                            report, claim_audit_result, rewrite, bluf_structured_gaps
                        )
                        logger.info(
                            f"  ├ Post-grounding BLUF rewrite: fallback ({type(rewrite_err).__name__}), {gap_count} evidence gaps"
                        )

        except (
            asyncio.TimeoutError,
            RuntimeError,
            OSError,
            ConnectionError,
            ValueError,
        ) as e:
            logger.info(
                f"  ├ Combined audit+grounding: skipped ({type(e).__name__}: {e})"
            )

    from app.analysis.abstention import AbstentionDecision, AbstentionLevel

    # ── Post-grounding abstention feedback ──
    if claim_groundings:
        _non_skipped = [g for g in claim_groundings if g.support_type != "SKIPPED"]
        if _non_skipped:
            _grounding_rate = sum(
                1
                for g in _non_skipped
                if g.support_type in ("SUPPORTS", "PARTIALLY_SUPPORTS")
            ) / len(_non_skipped)
            if _grounding_rate < 0.1:
                abstention_decisions.append(
                    AbstentionDecision(
                        level=AbstentionLevel.ABSTAIN,
                        reason=f"Claim grounding rate is critically low ({_grounding_rate:.0%}) — most claims lack evidence support.",
                        aspect="claim_grounding",
                        evidence_signals={"grounding_rate": round(_grounding_rate, 3)},
                    )
                )
            elif _grounding_rate < 0.3:
                abstention_decisions.append(
                    AbstentionDecision(
                        level=AbstentionLevel.HEDGE,
                        reason=f"Claim grounding rate is low ({_grounding_rate:.0%}) — many claims are not directly supported by retrieved evidence.",
                        aspect="claim_grounding",
                        evidence_signals={"grounding_rate": round(_grounding_rate, 3)},
                    )
                )

    # ── Corrective key_findings re-tagging (deterministic, no LLM) ──
    # Skip in evidence-first mode — labels are constrained at composition time
    findings_correction = {"findings_corrected": 0, "findings_moved_to_gaps": []}
    if claim_audit_result and not _evidence_first_active:
        try:
            findings_correction = correct_unsupported_findings(
                report,
                claim_audit_result,
                original_bluf_sentence_count=_original_bluf_sentence_count,
            )
            if findings_correction["findings_corrected"] > 0:
                logger.info(
                    f"  ├ Key findings: {findings_correction['findings_corrected']} unsupported finding(s) re-tagged to [GAP]"
                )
        except (ValueError, KeyError, TypeError) as e:
            logger.info(
                f"  ├ Key findings correction: skipped ({type(e).__name__}: {e})"
            )

    # ── Deterministic citation floor ──
    # The LLM-based claim audit above *can* flag fabricated source_ids but
    # misses them under truncation or low reasoning effort. This pass is
    # pure-Python, always runs, and records anything that cites outside
    # the evidence pack so telemetry and the frontend have a signal that
    # cannot be silently skipped. Non-blocking by design — we surface,
    # we don't reject.
    try:
        from app.guardrails.validators import find_phantom_citations

        _phantoms = find_phantom_citations(report, pack)
        if _phantoms:
            logger.warning(
                "  ├ Phantom citations (cited but absent from pack): %s",
                _phantoms,
            )
            pack.diagnostics["phantom_citations"] = _phantoms
            from app.metrics import record_citation_failure as _record_cf

            _record_cf("phantom")
    except (AttributeError, TypeError) as _pc_err:
        logger.debug(
            "  ├ Phantom citation scan skipped (%s)", type(_pc_err).__name__
        )

    # ── F: Assemble structured evidence gaps ──
    all_structured_gaps = assemble_evidence_gaps(
        enforcement_result,
        findings_correction,
        bluf_structured_gaps,
        pack,
        relevant_assessments,
        countries,
        authority_maps,
    )

    # ── Stage 4: Analyze (risk scoring) ──
    await _report("analyze", f"{len(structured_conflicts)} conflicts, risk scoring")
    all_cross_impacts = report.get("cross_country_impacts", []) + [
        c.to_dict() for c in structured_conflicts
    ]
    risk = compute_risk(
        relevant_assessments,
        all_cross_impacts,
        scenario_text=scenario_text,
        actions=actions,
        risk_preset=risk_profile,
    )

    # ── Items 23 + 25: Calibration eval + Policy graph ──
    calibration_report = compute_calibration_from_assessments(relevant_assessments)
    policy_graph = build_policy_graph(
        countries,
        all_cross_impacts,
        relevant_assessments,
        policy_timelines=policy_timelines,
    )

    analysis_ms = round((time.time() - t_analysis) * 1000)
    logger.info(
        f"  ├ Analysis: {len(structured_conflicts)} conflicts, {len(policy_gaps)} gaps, risk={risk.overall.value} ({risk.overall_score:.2f})  ({analysis_ms}ms)"
    )

    # ── Enrich assessments with qualitative confidence labels ──
    # _source_tiers already built above (before conflict detection)
    enrich_assessments_with_labels(
        relevant_assessments, _source_tiers, _source_dates, _source_doc_types
    )

    # ── Attribution confidence caps for missing nation-authored sources ──
    _attr_caps = _apply_attribution_confidence_caps(
        relevant_assessments, policy_attribution_results, query_intent
    )
    if _attr_caps.get("nation_authored_cap_applied"):
        logger.info(
            "  ├ Attribution confidence caps: %s",
            _attr_caps["nation_authored_cap_applied"],
        )

    trust_summary = compute_trust_summary(relevant_assessments)
    normalize_agencies_batch(relevant_assessments)

    # ── Backfill source_tiers for any cited IDs missing after fallback ──
    import re as _re_st
    _cited_in_report: set[str] = set()
    for _kf in report.get("key_findings", []):
        _kf_text = _kf if isinstance(_kf, str) else _kf.get("text", "")
        for _m in _re_st.findall(r"\[([CLW]\w+(?::\w+)?)\]", _kf_text):
            _cited_in_report.add(_m.split(":")[0])
    for _a in relevant_assessments:
        for _cid in _a.get("citations", []):
            _cited_in_report.add(_cid.split(":")[0] if ":" in _cid else _cid)
    _missing_tier_ids = _cited_in_report - set(_source_tiers)
    if _missing_tier_ids:
        for _mid in _missing_tier_ids:
            _meta = _source_meta_by_id.get(_mid)
            if _meta:
                _at = _meta.get("authority_tier")
                _source_tiers[_mid] = int(_at) if _at else 2
            else:
                # Check pack sources as fallback
                for _ps in pack.sources:
                    if _ps.source_id == _mid:
                        _st = getattr(_ps, "tier", "")
                        if _st == "curated":
                            _source_tiers[_mid] = 1
                        elif _st == "web":
                            _persp = getattr(_ps, "source_perspective", "unknown") or "unknown"
                            _source_tiers[_mid] = _WEB_PERSPECTIVE_TIERS.get(_persp, 3)
                        else:
                            _source_tiers[_mid] = 2
                        break
        logger.debug("  ├ Backfilled %d missing source_tiers entries", len(_missing_tier_ids))

    # ── Grounding lint (both EF and classic paths) ──
    _grounding_lint = {"passed": True, "issues": [], "stats": {}}
    try:
        from app.analysis.grounding_lint import lint_report_grounding

        _grounding_lint = lint_report_grounding(
            report, relevant_assessments, _source_tiers
        )
        if not _grounding_lint["passed"]:
            logger.info(
                "  ├ Grounding lint: %d issues — %s",
                len(_grounding_lint["issues"]),
                _grounding_lint["issues"][:3],
            )
    except Exception as e:
        logger.debug("Grounding lint failed (non-fatal): %s", e)

    # ── Post-audit recommendation gating (cross-reference claim audit verdicts) ──
    if claim_audit_result:
        _unsupported_reasons = set()
        for _v in claim_audit_result.get("claim_verdicts", []):
            if _v.get("verdict") == "NOT_SUPPORTED":
                _reason_text = (_v.get("reason") or "").lower()
                _unsupported_reasons.add(_reason_text)

        if _unsupported_reasons:
            _audit_gated = 0
            for _rec in report.get("recommended_actions", []):
                if not isinstance(_rec, dict):
                    continue
                # Skip already-gated recommendations
                if _rec.get("confidence_flag", "supported") != "supported":
                    continue
                _rec_basis = (_rec.get("legal_basis") or "").lower()
                _rec_action = (_rec.get("action") or "").lower()
                _rec_text = _rec_basis + " " + _rec_action
                # Check if any NOT_SUPPORTED verdict's reasoning references the same legal basis
                for _ur in _unsupported_reasons:
                    # Match if the unsupported claim reason overlaps with the recommendation's legal basis
                    _basis_terms = [t for t in _rec_basis.split() if len(t) > 4]
                    if _basis_terms and any(term in _ur for term in _basis_terms):
                        _rec["confidence_flag"] = "unverified_citation"
                        _rec["risk_note"] = (
                            "Claim audit found NOT_SUPPORTED evidence for the legal basis cited in this recommendation. "
                            "Verify legal authority before acting."
                        )
                        _audit_gated += 1
                        break
            if _audit_gated:
                logger.info(
                    "  ├ Post-audit recommendation gate: %d recommendation(s) downgraded via claim audit cross-reference",
                    _audit_gated,
                )

    # ── Stage 5: Audit ──
    await _report("audit")

    # ── Stage 6: Finalize ──
    await _report("finalize")
    all_cited, citation_details = collect_cited_sources(
        relevant_assessments,
        report,
        stakeholders,
        structured_conflicts,
        pack,
        evidence_bundle=evidence_bundle,
        claim_groundings=claim_groundings,
        _prefetched_rows=_source_meta_rows,
    )

    total_ms = round((time.time() - t_start) * 1000)
    n_viols = sum(len(v) for v in violations_by_country.values())
    logger.info(
        f"  └ Done  {total_ms}ms  assessments={len(all_assessments)}  violations={n_viols}  risk={risk.overall.value}"
    )

    await delete_checkpoint(run_id)
    await cleanup_old_checkpoints()

    composer_reasoning = report.pop("_reasoning", [])
    reasoning_trace = build_reasoning_trace(
        parser_reasoning,
        reranker_reasoning,
        summarizer_reasoning,
        evaluator_reasoning,
        composer_reasoning,
    )
    if claim_audit_result:
        from app.config import VERIFY_MODEL as _audit_model

        # Build rich audit thoughts: summary + per-claim reasoning
        _audit_thoughts = []
        _audit_summary = claim_audit_result.get("audit_summary", "")
        if _audit_summary:
            _audit_thoughts.append(f"Summary: {_audit_summary}")
        # Include per-claim verdicts with reasoning
        for v in claim_audit_result.get("claim_verdicts", []):
            _verdict = v.get("verdict", "?")
            _reason = v.get("reason", "")
            _idx = v.get("claim_index", "?")
            if _reason:
                _audit_thoughts.append(f"[Claim {_idx}] {_verdict}: {_reason}")
        # Include LLM reasoning trace from audit model
        _audit_thoughts.extend(claim_audit_result.get("_reasoning", []))
        # Include numerical/temporal issues
        for ni in claim_audit_result.get("numerical_issues", []):
            _audit_thoughts.append(
                f"[Numerical] {ni.get('type', '?')}: \"{ni.get('context', '')}\" — number '{ni.get('number', '?')}' not found in evidence"
            )
        for ti in claim_audit_result.get("temporal_issues", []):
            _audit_thoughts.append(
                f"[Temporal] {ti.get('type', '?')}: {ti.get('context', ti.get('claimed_year', ''))}"
            )

        reasoning_trace.append(
            {
                "stage": "Claim Audit",
                "model": _audit_model,
                "thoughts": _audit_thoughts
                if _audit_thoughts
                else [_audit_summary or "audit completed"],
            }
        )

    # ── E1: Legal Defensibility Scorecard ──
    defensibility_scorecard, _scorecard_summary = build_scorecard(
        report,
        pack,
        evidence_quality,
        law_check,
        snippet_check,
        tier_check,
        no_primary_policy,
        rec_gate,
        findings_correction,
        claim_audit_result,
        all_assessments,
        authority_maps,
        policy_timelines,
        _attr_caps,
        _law_findings_before,
    )

    # ── F: Evidence gap diagnostics summary ──
    (
        _evidence_gaps_total,
        _evidence_gaps_by_source,
        _evidence_gaps_by_type,
        _evidence_gaps_summary,
    ) = summarize_evidence_gaps(all_structured_gaps)

    # ── Aggregate status override (trust + abstention downgrade, guarded upgrade) ──
    _final_status = compute_status_override(
        report,
        relevant_assessments,
        all_structured_gaps,
        abstention_decisions=abstention_decisions,
        trust_summary=trust_summary,
    )

    # ── Temporal intelligence (lightweight, no LLM) ──
    try:
        _sources_for_temporal = [
            {
                "source_id": s.source_id,
                "title": s.title,
                "publish_date": s.publish_date,
                "fetched_at": s.fetched_at,
                # Authority metadata for legal-instrument-aware staleness scoring
                "authority_tier": (
                    int(s.authority_sub_tier[0])
                    if s.authority_sub_tier and s.authority_sub_tier[0].isdigit()
                    else 3
                ),
                "policy_state": s.policy_state,
                "doc_type": s.policy_expression_type,
            }
            for s in pack.sources
        ]
        _evidence_texts = [c.text for c in pack.chunks[:20]]
        temporal_context = analyze_temporal_context(
            scenario_text=scenario_text,
            sources=_sources_for_temporal,
            evidence_texts=_evidence_texts,
            assessments=relevant_assessments,
        )
        temporal_data = {
            "recency_score": temporal_context.recency_score,
            "staleness_warnings": temporal_context.staleness_warnings,
            "evidence_dates": temporal_context.evidence_dates,
            "timeline": temporal_context.timeline[:15],
            "temporal_range": temporal_context.temporal_range,
        }
    except (ValueError, KeyError, TypeError, AttributeError):
        logger.exception("  ├ Temporal analysis failed (non-fatal)")
        temporal_data = {}

    from app.analysis.abstention import compute_confidence_decomposition

    # ── Late-stage confidence update with temporal + conflict signals ──
    if temporal_data or structured_conflicts:
        confidence_decomp = compute_confidence_decomposition(
            pack_diagnostics=pack.diagnostics,
            policy_attribution_results=policy_attribution_results,
            evidence_quality=evidence_quality,
            temporal_data=temporal_data,
            query_intent=query_intent,
        )
        # Conflict penalty: reduce composite confidence when confirmed conflicts exist
        _confirmed_conflicts = sum(
            1
            for c in structured_conflicts
            if getattr(c, "conflict_confidence_label", "") == "Confirmed"
        )
        if _confirmed_conflicts > 0:
            # Each confirmed conflict reduces attribution confidence by 0.05 (capped)
            _conflict_penalty = min(0.15, _confirmed_conflicts * 0.05)
            confidence_decomp.attribution = max(
                0.2, confidence_decomp.attribution - _conflict_penalty
            )
            logger.info(
                f"  ├ Conflict penalty: -{_conflict_penalty:.2f} attribution for {_confirmed_conflicts} confirmed conflict(s)"
            )

    # ── BLUF hard cap + Generation quality metrics ──
    _bluf_sents = enforce_bluf_cap(report)

    _gen_quality = compute_gen_quality(
        report,
        pack,
        evidence_bundle,
        claim_audit_result,
        ef_attempted=_ef_attempted,
        ef_reason=_ef_reason,
        ef_blocker=_ef_blocker,
        ef_fallback=_ef_fallback,
        ef_fallback_stage=_ef_fallback_stage,
        evidence_first_active=_evidence_first_active,
        ef_validation=_ef_validation,
        sm_validation=_sm_validation,
        auth_discipline=_auth_discipline,
        law_check=law_check,
        snippet_check=snippet_check,
        abstention_decisions=abstention_decisions,
        bluf_sents=_bluf_sents,
    )
    pack.diagnostics["generation_quality"] = _gen_quality

    # ── Ensure structural fields exist even on classic fallback path ──
    if not report.get("bluf_sentences") and report.get("bluf"):
        from app.llm.report_gates import split_bluf_sentences as _split_fn

        report["bluf_sentences"] = _split_fn(report["bluf"])
    if not report.get("structured_findings") and report.get("key_findings"):
        import re as _sf_re

        _TAG_RE = _sf_re.compile(r"^\[([A-Z]+)\]\s*")
        report["structured_findings"] = []
        for i, f in enumerate(report.get("key_findings", [])):
            if isinstance(f, str):
                m = _TAG_RE.match(f)
                label = m.group(1) if m else "INFERENCE"
                report["structured_findings"].append(
                    {
                        "claim_id": f"f_{i}",
                        "claim_text": f,
                        "draft_label": label,
                        "claim_type": label.lower(),
                        "support_type": "direct"
                        if label in ("LAW", "FACT")
                        else "inferred",
                        "authority_requirement": "binding_required"
                        if label == "LAW"
                        else "any_supported",
                        "evidence_ids": [],
                    }
                )

    # ── Final sanitization: strip any remaining diagnostic text from user-facing fields ──
    # All patterns lowercase — compared against f.lower() for case-insensitive matching
    _FINAL_DIAGNOSTIC_PATTERNS = (
        "finding(s) lacked",
        "finding(s) contained",
        "were downgraded from",
        "based on secondary analysis only",
        "should be framed as",
        "contention rather than",
        "this claim should",
        "this should be treated as",
        "evidence is insufficient to support",
        "[evidence gap]",
        "scope hook absent",
        "quote partially verified",
        "confidence capped",
    )
    # Evaluator meta-commentary that should not appear in [LAW]/[FACT]/[INFERENCE] findings.
    # If detected, re-tag the finding as [GAP] since it's really about missing evidence.
    _EVALUATOR_META_RE = re.compile(
        r"the finding states|the evidence cited does not|the evidence does not directly|"
        r"does not directly demonstrate|does not directly support|"
        r"the assertion is not|this finding should be|the claim is not supported|"
        r"no primary binding legal text was provided|no authoritative treaty text",
        re.IGNORECASE,
    )
    _TAG_RE = re.compile(r"^\[(?:LAW|POLICY|FACT|INFERENCE)\]\s*", re.IGNORECASE)
    _CITATION_NOISE_RE = re.compile(
        r"\s*\[\s*,\s*\]\s*"    # [, ]
        r"|\s*\[\s*\]\s*"       # []
        r"|\s*\(\s*\)\s*"       # ()
        r"|\s*\[\s*;\s*\]\s*"   # [;]
    )
    # Defense-in-depth against prompt disobedience. Every hit here is a
    # composer-prompt failure — we count them per-run so we can measure
    # whether raising reasoning_effort actually fixes the root cause.
    _sanitize_stats = {"dropped": 0, "retagged": 0, "citation_noise": 0}
    for _field in ("key_findings", "legal_caveats"):
        _items = report.get(_field, [])
        if _items:
            _cleaned = []
            for f in _items:
                if not isinstance(f, str) or not f.strip():
                    continue
                _matched_pat = next(
                    (pat for pat in _FINAL_DIAGNOSTIC_PATTERNS if pat in f.lower()),
                    None,
                )
                if _matched_pat:
                    _sanitize_stats["dropped"] += 1
                    logger.warning(
                        "  ├ Sanitizer dropped %s finding (pattern=%r): %s",
                        _field,
                        _matched_pat,
                        f[:120],
                    )
                    continue
                _before_cit = f
                f = _CITATION_NOISE_RE.sub("", f).strip()
                if f != _before_cit:
                    _sanitize_stats["citation_noise"] += 1
                # Re-tag evaluator meta-commentary as [GAP] — these are about
                # missing evidence, not analytical conclusions
                if _field == "key_findings" and _TAG_RE.match(f) and _EVALUATOR_META_RE.search(f):
                    f = _TAG_RE.sub("[GAP] ", f)
                    _sanitize_stats["retagged"] += 1
                    logger.warning(
                        "  ├ Sanitizer re-tagged evaluator-meta finding to [GAP]: %s",
                        f[:120],
                    )
                if f.strip():
                    _cleaned.append(f)
            report[_field] = _cleaned
    if any(_sanitize_stats.values()):
        pack.diagnostics["composer_sanitize_stats"] = _sanitize_stats
        logger.warning(
            "  ├ Composer output sanitizer fired: %s — prompt disobedience, investigate",
            _sanitize_stats,
        )
    # Also clean citation noise from bluf, executive_summary, and bluf_sentences
    for _field in ("bluf", "executive_summary"):
        _val = report.get(_field)
        if isinstance(_val, str):
            report[_field] = _CITATION_NOISE_RE.sub("", _val).strip()
    if isinstance(report.get("bluf_sentences"), list):
        report["bluf_sentences"] = [
            _CITATION_NOISE_RE.sub("", s).strip()
            for s in report["bluf_sentences"]
            if isinstance(s, str)
        ]
    # Clean citation noise from nested string fields in structured arrays
    for _arr_field in ("authorities_and_constraints", "decision_matrix"):
        for _item in report.get(_arr_field, []):
            if isinstance(_item, dict):
                for _k, _v in _item.items():
                    if isinstance(_v, str):
                        _item[_k] = _CITATION_NOISE_RE.sub("", _v).strip()

    _risk_response = await _apply_llm_risk_correction(
        apply_thresholds(
            risk,
            preset=risk_profile,
            assessments=relevant_assessments,
            source_tiers=_source_tiers,
            actions=actions,
        ),
        report,
    )
    _posture_alignment = _align_recommendation_posture(report, _risk_response)
    if _posture_alignment.get("moved_to_contingency"):
        pack.diagnostics["recommendation_posture_alignment"] = _posture_alignment
        logger.info(
            "  ├ Recommendation posture alignment: moved %d high-risk conditional COA(s) to contingency",
            _posture_alignment["moved_to_contingency"],
        )

    response = {
        "status": _final_status,
        "scenario_summary": scenario_summary,
        "parsed_actions": actions,
        "assessments": relevant_assessments,
        "violations_by_country": dict(violations_by_country),
        "cross_country_impacts": report.get("cross_country_impacts", []),
        "structured_conflicts": [c.to_dict() for c in structured_conflicts],
        "policy_gaps": [g.to_dict() for g in policy_gaps],
        "risk": _risk_response,
        "bluf": report.get("bluf", ""),
        "bluf_sentences": report.get("bluf_sentences", []),
        "executive_summary": report.get("executive_summary", ""),
        "authorities_and_constraints": report.get("authorities_and_constraints", []),
        "contested_positions": report.get("contested_positions", []),
        "recommended_actions": [
            r
            for r in report.get("recommended_actions", [])
            if r.get("confidence_flag", "supported") == "supported"
        ],
        "contingency_actions": [
            r
            for r in report.get("recommended_actions", [])
            if r.get("confidence_flag", "supported") != "supported"
        ],
        "key_findings": report.get("key_findings", []),
        "decision_matrix": report.get("decision_matrix", []),
        "legal_caveats": report.get("legal_caveats", []),
        "strategic_implications": report.get("strategic_implications", {}),
        "decision_urgency": report.get("decision_urgency", {}),
        "second_order_effects": report.get("second_order_effects", []),
        "historical_precedent": report.get("historical_precedent", {}),
        "talking_points": report.get("talking_points", []),
        "evidence_gaps": [g.to_dict() for g in all_structured_gaps],
        "temporal_context": temporal_data,
        "defensibility_scorecard": defensibility_scorecard,
        "law_pack": _law_pack.diagnostics(),
        "law_pack_validation": _law_validation,
        "trust_summary": trust_summary,
        "generation_quality": pack.diagnostics.get("generation_quality", {}),
        "policy_attribution": {
            c: {"level": r.level.value, "signals": r.signals}
            for c, r in policy_attribution_results.items()
        },
        "support_map": report.get("support_map", {}),
        "claim_groundings": [grounding_to_dict(g) for g in claim_groundings],
        "policy_timelines": {c: tl.to_dict() for c, tl in policy_timelines.items()},
        "policy_attribution_summary": build_policy_attribution_summary(
            policy_attribution_results
        ),
        "query_intent": query_intent.to_dict(),
        "confidence_decomposition": confidence_decomp.to_dict(),
        "abstention_decisions": [d.to_dict() for d in abstention_decisions],
        "comparison_fairness": fairness_report.to_dict(),
        "policy_graph": policy_graph.to_dict(),
        "calibration": calibration_report.to_dict(),
        "stakeholders": stakeholders,
        "citations": sorted(all_cited),
        "citation_details": citation_details,
        "reasoning_trace": reasoning_trace,
        "diagnostics": {
            "run_id": run_id,
            "trace_id": _trace_id,
            "total_ms": total_ms,
            "parse_ms": parse_ms,
            "retrieval_ms": round((t_eval - t_ret) * 1000),
            "evaluation_ms": round((t_compose - t_eval) * 1000),
            "composition_ms": compose_ms,
            "composition_mode": report.get("_composition_mode", "unknown"),
            "evidence_first_attempted": _ef_attempted,
            "evidence_first_active": _evidence_first_active,
            "evidence_first_fallback": _ef_fallback,
            "evidence_first_fallback_stage": _ef_fallback_stage,
            "evidence_first_reason": _ef_reason if _ef_attempted else None,
            "evidence_first_blocker": _ef_blocker if not _ef_attempted else None,
            "analysis_ms": analysis_ms,
            "countries": countries,
            "objectives_retrieved": len(objectives),
            "evidence_chunks": len(pack.chunks),
            "assessments_total": len(all_assessments),
            "assessments_backfilled": assessments_backfilled_count,
            "assessments_relevant": len(relevant_assessments),
            "violations_count": n_viols,
            "bilateral_tensions_count": len(structured_conflicts),
            "conflicts_count": sum(
                1 for a in relevant_assessments if a.get("verdict") == "CONFLICT"
            ),
            "gaps_count": len(policy_gaps),
            "risk_level": _risk_response.get("overall", risk.overall.value),
            "risk_score": round(
                float(_risk_response.get("overall_score", risk.overall_score)), 3
            ),
            "re_search": re_search_performed,
            "re_search_score": re_search_score,
            "re_search_signals": re_search_signals,
            "claim_audit": (
                claim_audit_result.get("audit_summary") if claim_audit_result else None
            ),
            "claim_audit_unsupported_bluf": (
                claim_audit_result.get("any_unsupported_bluf")
                if claim_audit_result
                else None
            ),
            "claim_audit_corrected": "bluf_original" in report,
            "evidence_gaps_added": len(
                [
                    c
                    for c in (report.get("legal_caveats") or [])
                    if c.startswith("[EVIDENCE GAP]")
                ]
            ),
            "law_tag_violations": law_check.get("violations", []),
            "law_tag_downgrades": law_check.get("downgrades_applied", 0),
            "snippet_provenance_checks": snippet_check.get("provenance_checks", 0),
            "snippet_provenance_failures": snippet_check.get("provenance_failures", []),
            "snippet_provenance_downgrades": snippet_check.get(
                "provenance_downgrades", 0
            ),
            "law_tier_checks": tier_check.get("tier_checks", 0),
            "law_tier_downgrades": tier_check.get("tier_downgrades", 0),
            "evidence_quality": evidence_quality,
            "law_pack": _law_pack.diagnostics(),
            "law_pack_validation": _law_validation,
            "web_cascade": pack.diagnostics.get("web_cascade", {}),
            "web_policy": pack.diagnostics.get("web_policy", {}),
            "multi_query_count": pack.diagnostics.get("multi_query_count"),
            "multi_query_successful": pack.diagnostics.get("multi_query_successful"),
            "findings_corrected": findings_correction.get("findings_corrected", 0),
            "no_primary_authority_policy_applied": no_primary_policy.get(
                "no_primary_authority_policy_applied", False
            ),
            "no_primary_authority_law_downgrades": no_primary_policy.get(
                "no_primary_authority_law_downgrades", 0
            ),
            "defensibility_scorecard_summary": _scorecard_summary,
            "evidence_gaps_total": _evidence_gaps_total,
            "evidence_gaps_by_source": _evidence_gaps_by_source,
            "evidence_gaps_by_type": _evidence_gaps_by_type,
            "evidence_gaps_summary": _evidence_gaps_summary,
            "grounding_lint": _grounding_lint,
            "recency_score": temporal_data.get("recency_score", None),
            "staleness_warnings_count": len(
                temporal_data.get("staleness_warnings", [])
            ),
            "numerical_issues": (
                claim_audit_result.get("numerical_issues", [])
                if claim_audit_result
                else []
            ),
            "temporal_issues": (
                claim_audit_result.get("temporal_issues", [])
                if claim_audit_result
                else []
            ),
            "claim_grounding_total": len(claim_groundings),
            "claim_grounding_supported": sum(
                1 for g in claim_groundings if g.support_type == "SUPPORTS"
            ),
            "claim_grounding_partial": sum(
                1 for g in claim_groundings if g.support_type == "PARTIALLY_SUPPORTS"
            ),
            "claim_grounding_unrelated": sum(
                1 for g in claim_groundings if g.support_type == "UNRELATED"
            ),
            "claim_grounding_with_offsets": sum(
                1 for g in claim_groundings if g.start_char is not None
            ),
            "trust_map": get_trust_map_summary(),
            "cost": cost.summary(),
        },
    }

    # ── Evidence-first response fields ──
    if evidence_bundle is not None:
        response["structured_findings"] = report.get("structured_findings", [])
        response["evidence_assertions"] = [
            a.to_dict() for a in evidence_bundle.assertions
        ]
        response["diagnostics"]["evidence_synthesis"] = evidence_bundle.diagnostics
        if "shadow_audit_comparison" in pack.diagnostics:
            response["diagnostics"]["shadow_audit_comparison"] = pack.diagnostics[
                "shadow_audit_comparison"
            ]

    # ── Report quality signals (Stage 1/2 defense outputs) ──
    # Surface citation_map, phantom_citations, and any parse-error signal so
    # the frontend and ops can see when fallback layers engaged. Inline prose
    # citations are advisory; these fields are authoritative.
    if report.get("citation_map"):
        response["citation_map"] = report["citation_map"]
    _phantoms = pack.diagnostics.get("phantom_citations") or []
    if _phantoms:
        response["diagnostics"]["phantom_citations"] = _phantoms
    if report.get("_parse_error"):
        response["diagnostics"]["composer_parse_error"] = True
        from app.metrics import record_citation_failure as _record_cf_scenario

        _record_cf_scenario("parse_error")
        if report.get("_stop_reason"):
            response["diagnostics"]["composer_stop_reason"] = report["_stop_reason"]
    if pack.diagnostics.get("composer_sanitize_stats"):
        response["diagnostics"]["composer_sanitize_stats"] = pack.diagnostics[
            "composer_sanitize_stats"
        ]

    # ── Response fingerprint for consistency tracking ──
    try:
        from app.analysis.consistency import fingerprint_response

        response["fingerprint"] = fingerprint_response(response)
    except Exception as e:
        logger.debug("Fingerprint failed (non-fatal): %s", e)

    # ── Failure mode classification ──
    try:
        from app.analysis.failure_modes import classify_failure_modes

        _failure_modes = classify_failure_modes(response)
        if _failure_modes:
            response["failure_modes"] = _failure_modes
            logger.info(
                "  ├ Failure modes: %s",
                [fm["mode"] for fm in _failure_modes],
            )
    except Exception as e:
        logger.debug("Failure mode classification failed (non-fatal): %s", e)

    response["source_manifest"] = build_source_manifest(pack)
    response["run_manifest"] = build_run_manifest(
        run_id,
        pack,
        _GIT_SHA,
        EVALUATOR_MODEL,
        COMPOSER_MODEL,
        trust_summary,
        scenario_timeout_s=SCENARIO_TIMEOUT_S,
        max_chunks=SCENARIO_MAX_CHUNKS,
        max_obj_per_country=MAX_OBJ_PER_COUNTRY,
        min_confidence=MIN_CONFIDENCE,
        eval_concurrency=EVAL_CONCURRENCY,
        eval_batch_size=EVAL_BATCH_SIZE,
        db_path=str(CURATED_DB_PATH),
        risk_profile=risk_profile,
        use_web=use_web,
        web_retrieval_enabled=WEB_RETRIEVAL_ENABLED,
        enforcement_result=enforcement_result,
    )

    # ── Promote best contingency to recommended when recommended is empty ──
    if not response.get("recommended_actions") and response.get("contingency_actions"):
        _risk_rank = {"low": 0, "medium": 1, "high": 2, "contingency": 3}
        _sorted_contingencies = sorted(
            response["contingency_actions"],
            key=lambda a: _risk_rank.get(a.get("risk_level", "high"), 3),
        )
        if _sorted_contingencies:
            response["recommended_actions"] = [_sorted_contingencies[0]]
            response["contingency_actions"] = _sorted_contingencies[1:]
            logger.info("  ├ Promoted 1 contingency action to recommended_actions")

    cost_info = cost.summary()
    await asyncio.to_thread(
        log_run,
        endpoint=endpoint_name,
        request_text=scenario_text,
        response_status=_final_status,
        total_ms=total_ms,
        llm_calls=cost_info.get("llm_calls", 0),
        cost_usd=cost_info.get("total_cost_usd", 0),
        evidence_chunks=len(pack.chunks),
        assessments=len(all_assessments),
        violations=n_viols,
        metrics_json=build_metrics_json(pack.diagnostics),
        reasoning_trace=reasoning_trace,
        pipeline_run_id=run_id,
    )

    if include_evidence:
        # Rebuild from current pack state to ensure consistency after potential re-search
        _final_persp_map = {s.source_id: s.source_perspective for s in pack.sources}
        evidence_chunks_final = [
            {
                "source_id": c.source_id,
                "text": sanitize_chunk(c.text),
                "source_perspective": _final_persp_map.get(c.source_id, "unknown"),
            }
            for c in pack.chunks
        ]
        final_evidence = boost_evidence_by_source_quality(
            evidence_chunks_final, pack.sources
        )
        response["evidence_sources"] = [
            {
                "source_id": s.source_id,
                "title": s.title,
                "url": s.canonical_url,
                "tier": s.tier,
                "source_perspective": s.source_perspective,
            }
            for s in pack.sources
        ]
        response["evidence_chunks"] = final_evidence

    # Cache DISABLED (re-enable when ready)
    # if response.get("status") == "ok":
    #     response_cache.put(
    #         scenario_text,
    #         countries,
    #         use_web,
    #         response,
    #         include_evidence=include_evidence,
    #         risk_profile=risk_profile,
    #     )

    # ── Teardown per-session file logging ──
    _cleanup_session_log()

    return response
