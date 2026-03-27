"""Chat pipeline service — owns the full retrieve → answer → verify flow.

Extracted from app/main.py to separate orchestration from HTTP transport.
The /chat route calls run_chat() and translates the result to JSON.
"""

import asyncio
import logging
import os
import re
import time

from langfuse import observe

from app.config import (
    OPENAI_API_KEY,
    CURATED_DB_PATH,
    ANSWER_MODEL,
    VERIFY_MODEL,
    ESCALATE_MODEL,
    ANSWER_REASONING_EFFORT,
    CURATED_TIMEOUT_S,
    CHAT_WEB_TIMEOUT_S,
    ANSWER_TIMEOUT_S,
    VERIFY_TIMEOUT_S,
    CURATED_MAX_CHUNKS,
    load_allowlist_domains,
)
from app.evidence import (
    EvidencePack,
    merge_packs,
    detect_tier_overlap,
    prepare_conflict_sniff_input,
    CONFLICT_SNIFF_SCHEMA,
    CONFLICT_SNIFF_PROMPT,
)
from app.retrievers.curated_sqlite import curated_retrieve
from app.retrievers.query_pipeline import build_retrieval_plan
from app.retrievers.web_search import web_evidence, get_web_api_key
from app.retrievers.web_rrf import fuse_web_rrf, BranchResult
from app.retrievers.reranker import rerank_chunks
from app.llm.openai_answer import generate_answer
from app.llm.openai_verify import verify_answer
from app.llm.chat_provenance import run_chat_provenance
from app.guardrails.validators import (
    validate_pack_nonempty,
    validate_citations,
    strip_urls,
)
from app.llm.cost_tracker import reset_tracker
from app.audit import log_run, build_metrics_json
from app.main_shared import _record_latency, _request_id_var

logger = logging.getLogger(__name__)

# ── Deterministic citation linter ──
_CITATION_PATTERN = re.compile(r"[CW][a-f0-9]{8,}")


# ═══════════════════════════════════════════════════════════════════════
#  Helper functions (moved from main.py)
# ═══════════════════════════════════════════════════════════════════════


def render_citation_details(pack: EvidencePack, cited_ids: list[str]) -> list[dict]:
    by_id = {s.source_id: s for s in pack.sources}
    out = []
    for cid in cited_ids:
        s = by_id.get(cid)
        if s:
            authority_tier = None
            if getattr(s, "authority_sub_tier", None):
                first = str(s.authority_sub_tier)[0]
                if first.isdigit():
                    authority_tier = int(first)
            source_perspective = getattr(s, "source_perspective", None)
            detail = {
                "source_id": s.source_id,
                "title": s.title,
                "url": s.canonical_url,
                "tier": s.tier,
                "source_perspective": (
                    source_perspective
                    if source_perspective and source_perspective != "unknown"
                    else None
                ),
                "authority_tier": authority_tier,
                "evidence_class": getattr(s, "evidence_class", None),
                "policy_expression_type": getattr(s, "policy_expression_type", None),
                "publisher_entity": getattr(s, "publisher_entity", None),
                "publisher_type": getattr(s, "publisher_type", None),
                "effective_date": getattr(s, "effective_date", None),
                "nation_position_strength": getattr(
                    s, "nation_position_strength", None
                ),
            }
            out.append({k: v for k, v in detail.items() if v is not None})
    return out


def _chunk_text_overlap(answer_text: str, chunk_text: str, min_ngram: int = 5) -> float:
    """Fraction of chunk 5-grams found in answer (quotation match)."""
    if not answer_text or not chunk_text:
        return 0.0
    a_norm = re.sub(r"\s+", " ", answer_text.lower().strip())
    c_norm = re.sub(r"\s+", " ", chunk_text.lower().strip())
    c_words = c_norm.split()
    if len(c_words) < min_ngram:
        return 0.0
    chunk_ngrams = set()
    for i in range(len(c_words) - min_ngram + 1):
        chunk_ngrams.add(" ".join(c_words[i : i + min_ngram]))
    if not chunk_ngrams:
        return 0.0
    found = sum(1 for ng in chunk_ngrams if ng in a_norm)
    return found / len(chunk_ngrams)


def lint_grounding(draft: dict, pack: EvidencePack) -> dict:
    """Deterministic pre-verify grounding check."""
    issues: list[str] = []
    must_cite = pack.diagnostics.get("must_cite_source_ids", [])
    must_cite_chunks = pack.diagnostics.get("must_cite_chunk_ids", [])
    cited = set(draft.get("citations") or [])
    answer_text = draft.get("answer", "")
    query_type = pack.diagnostics.get("query_type")

    must_cite_missing = [sid for sid in must_cite if sid not in cited]
    if must_cite_missing:
        issues.append(
            f"MUST_CITE_MISSING: Required sources not cited: {', '.join(must_cite_missing)}"
        )

    chunk_overlap: dict[str, float] = {}
    if must_cite_chunks and answer_text:
        chunk_map = {c.chunk_id: c for c in pack.chunks}
        for cid in must_cite_chunks:
            chunk = chunk_map.get(cid)
            if chunk:
                overlap = _chunk_text_overlap(answer_text, chunk.text)
                chunk_overlap[cid] = round(overlap, 3)
        if chunk_overlap and all(v < 0.02 for v in chunk_overlap.values()):
            issues.append(
                f"ANCHOR_NOT_QUOTED: Answer cites the right sources but doesn't reference content "
                f"from anchor chunks {must_cite_chunks}. Overlap scores: {chunk_overlap}"
            )

    if query_type == "legal_provision" and answer_text:
        has_quote = '"' in answer_text or "\u201c" in answer_text
        if not has_quote:
            issues.append(
                "LEGAL_NO_QUOTE: Legal provision answer contains no direct quote from primary text"
            )

    uncited_info = None
    if answer_text and cited:
        sentences = re.split(r"(?<=[.!?])\s+", answer_text)
        uncited_count = 0
        for sent in sentences:
            if len(sent.strip()) < 20:
                continue
            if not _CITATION_PATTERN.search(sent) and not any(
                sid in sent for sid in cited
            ):
                uncited_count += 1
        total_meaningful = sum(1 for s in sentences if len(s.strip()) >= 20)
        if total_meaningful > 0 and uncited_count == total_meaningful:
            uncited_info = f"NO_INLINE_CITATIONS: {uncited_count}/{total_meaningful} sentences lack inline citation references"

    return {
        "passed": len(issues) == 0,
        "issues": issues,
        "must_cite_missing": must_cite_missing,
        "chunk_overlap": chunk_overlap,
        "info": uncited_info,
    }


# ═══════════════════════════════════════════════════════════════════════
#  Internal pipeline steps
# ═══════════════════════════════════════════════════════════════════════


def _verifier_warnings(verdict: dict) -> list[str]:
    issues = verdict.get("issues", [])
    out = []
    for i in issues:
        if isinstance(i, dict):
            out.append(f"[{i.get('severity', '?')}] {i.get('description', '')}")
        else:
            out.append(str(i))
    return out


def _has_high_severity(verdict: dict) -> bool:
    for i in verdict.get("issues", []):
        if isinstance(i, dict) and i.get("severity") == "HIGH":
            return True
        elif isinstance(i, str):
            return True
    return False


async def _do_web_search(
    question: str, curated_subs: list[str] | None, country_filter: list[str] | None
) -> EvidencePack:
    """Run parallel web searches and fuse via RRF."""
    from app.retrievers.chat_query_builder import (
        build_chat_queries,
        merge_chat_and_curated_queries,
    )

    allowlist = load_allowlist_domains()
    query_type, chat_queries, recency_wt = build_chat_queries(
        question,
        country_filter=country_filter,
    )
    final_queries = merge_chat_and_curated_queries(
        chat_queries, curated_subs, max_total=3
    )
    api_key = get_web_api_key()

    tasks = []
    for i, sq in enumerate(final_queries):
        kw = {
            "max_results": 8 if i == 0 else 5,
            "keep_top_n": 5 if i == 0 else 3,
            "country_filter": country_filter,
            "recency_weight": recency_wt,
        }
        if i == 0:
            kw["enable_highlights"] = True
        tasks.append(
            asyncio.wait_for(
                web_evidence(sq, allowlist, api_key, **kw),
                timeout=CHAT_WEB_TIMEOUT_S,
            )
        )

    results = await asyncio.gather(*tasks, return_exceptions=True)

    branch_results: list[BranchResult] = []
    for i, r in enumerate(results):
        query_str = final_queries[i] if i < len(final_queries) else ""
        if isinstance(r, EvidencePack):
            chunk_scores: dict[str, float] = {}
            for pos, c in enumerate(r.chunks):
                chunk_scores[c.chunk_id] = 1.0 / (1 + pos)
            branch_results.append(
                BranchResult(
                    q_idx=i,
                    query=query_str,
                    ok=True,
                    chunks=r.chunks,
                    sources=r.sources,
                    chunk_scores=chunk_scores,
                )
            )
        else:
            branch_results.append(
                BranchResult(
                    q_idx=i,
                    query=query_str,
                    ok=False,
                    error=str(r) if r is not None else "unknown",
                )
            )

    fused_chunks, fused_sources, rrf_diag = fuse_web_rrf(branch_results)

    diag: dict = {
        "chat_query_type": query_type.value,
        "chat_sub_queries": final_queries,
        "chat_curated_subs_available": curated_subs is not None,
    }
    diag.update(rrf_diag)
    for br in branch_results:
        if br.ok:
            idx = br.q_idx
            if idx < len(results) and isinstance(results[idx], EvidencePack):
                for k, v in results[idx].diagnostics.items():
                    prefixed = f"web_branch{idx}_{k}" if idx > 0 else k
                    if prefixed not in diag:
                        diag[prefixed] = v

    return EvidencePack(sources=fused_sources, chunks=fused_chunks, diagnostics=diag)


async def _do_conflict_sniff(pack: EvidencePack, sniff_input: dict) -> dict:
    """Run tier-overlap conflict detection (nano model, cheap)."""
    try:
        from app.llm.client import (
            get_openai_client,
            extract_response_text,
            llm_call_with_retry,
        )
        import json

        client = get_openai_client(OPENAI_API_KEY)
        user_msg = (
            f"CURATED EVIDENCE (authoritative baseline):\n{sniff_input['curated_text']}\n\n"
            f"WEB EVIDENCE (recent):\n{sniff_input['web_text']}"
        )
        resp = await llm_call_with_retry(
            lambda: client.responses.create(
                model=VERIFY_MODEL,
                input=[
                    {"role": "system", "content": CONFLICT_SNIFF_PROMPT},
                    {"role": "user", "content": user_msg},
                ],
                reasoning={"effort": "minimal"},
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
        raw = extract_response_text(resp)
        return json.loads(raw)
    except Exception as e:
        logger.warning(f"  ├ Conflict sniff failed: {e}")
        return {"conflict_detected": False, "conflicts": []}


async def _validate_and_clean_draft(draft: dict, pack: EvidencePack) -> dict:
    """Strip URLs, validate citations, check status. Returns cleaned draft."""
    answer_text, had_urls = strip_urls(draft.get("answer", ""))
    if had_urls:
        draft["answer"] = answer_text
        logger.warning("  ├ Stripped fabricated URLs from LLM answer")
    try:
        validate_citations(draft, pack)
    except Exception as e:
        logger.warning(f"  ├ Citation validation failed: {e}")
        draft["citations"] = [
            c
            for c in (draft.get("citations") or [])
            if c in {s.source_id for s in pack.sources}
        ]
    if draft.get("status") == "ok" and not draft.get("citations"):
        draft["status"] = "insufficient_evidence"
        logger.warning(
            "  ├ Downgraded status to insufficient_evidence (no valid citations)"
        )

    # ── Status reconciliation: upgrade insufficient_evidence when evidence is strong ──
    # The LLM sometimes returns insufficient_evidence while still providing a
    # substantive cited answer (e.g. when primary treaty text is missing but
    # secondary analysis is solid). Upgrade only when all signals agree:
    if (
        draft.get("status") == "insufficient_evidence"
        and draft.get("citations")
        and len(draft.get("citations", [])) >= 2
        and len(draft.get("answer", "")) >= 300
    ):
        # Check the answer doesn't contain explicit abstention language.
        # The LLM often writes a well-cited "I found nothing" answer — that's
        # a cited abstention, not a substantive answer worth upgrading.
        _answer_lower = draft.get("answer", "").lower()
        _has_explicit_abstention = (
            "cannot answer" in _answer_lower
            or "unable to answer" in _answer_lower
            or "no relevant evidence" in _answer_lower
            or "does not confirm" in _answer_lower
            or "does not contain" in _answer_lower
            or "no evidence" in _answer_lower
            or "not found in the evidence" in _answer_lower
            or ("none of the" in _answer_lower and "sources" in _answer_lower)
            or (
                "no source" in _answer_lower
                and ("confirm" in _answer_lower or "support" in _answer_lower)
            )
        )
        if not _has_explicit_abstention:
            draft["status"] = "ok"
            draft.setdefault("diagnostics", {})["status_reconciled"] = True
            logger.info(
                "  ├ Reconciled status: insufficient_evidence → ok (substantive answer with %d citations)",
                len(draft["citations"]),
            )

    return draft


# ═══════════════════════════════════════════════════════════════════════
#  Verify / rescue / escalation
# ═══════════════════════════════════════════════════════════════════════


async def _verify_and_rescue(
    draft: dict,
    pack: EvidencePack,
    question: str,
    country_filter: list[str] | None,
    t_start: float,
) -> tuple[dict, dict, EvidencePack, bool, bool]:
    """Run verification, evidence rescue on failure, and escalation.

    Returns (draft, verdict, pack, evidence_rescued, should_escalate).
    May mutate pack (merge rescue evidence) and draft (re-generate).
    """
    # ── Verify ──
    t_ver = time.time()
    if draft.get("status") == "ok":
        try:
            verdict = await asyncio.wait_for(
                verify_answer(OPENAI_API_KEY, VERIFY_MODEL, draft, pack),
                timeout=VERIFY_TIMEOUT_S,
            )
        except Exception as e:
            logger.warning(f"  ├ Verifier failed: {e} — flagging for escalation")
            verdict = {
                "ok": False,
                "issues": [{"severity": "HIGH", "description": f"Verifier error: {e}"}],
            }
        logger.info(
            f"  ├ Verify ({VERIFY_MODEL}): ok={verdict.get('ok')}  ({time.time() - t_ver:.2f}s)"
        )
    else:
        verdict = {"ok": True, "issues": []}
        logger.info(f"  ├ Verify skipped (status={draft.get('status')!r}, not 'ok')")

    # ── Evidence rescue ──
    evidence_rescued = False
    if not verdict.get("ok", False) and _has_high_severity(verdict):
        retrieval_hints = [
            i.get("retrieval_hint", "")
            for i in verdict.get("issues", [])
            if isinstance(i, dict)
            and i.get("severity") == "HIGH"
            and i.get("retrieval_hint")
        ]
        elapsed_so_far = time.time() - t_start
        if retrieval_hints and elapsed_so_far < 40:
            rescue_query = " ".join(retrieval_hints[:2])[:200]
            logger.info(
                f"  ├ Evidence rescue: targeted retrieval for: {rescue_query[:80]}..."
            )
            try:
                rescue_pack = await asyncio.wait_for(
                    asyncio.to_thread(
                        curated_retrieve,
                        CURATED_DB_PATH,
                        rescue_query,
                        6,
                        country_filter,
                    ),
                    timeout=CURATED_TIMEOUT_S,
                )
                if rescue_pack.chunks:
                    pack = merge_packs(pack, rescue_pack)
                    evidence_rescued = True
                    logger.info(
                        f"  ├ Evidence rescue: added {len(rescue_pack.chunks)} chunks"
                    )
                    try:
                        draft = await asyncio.wait_for(
                            generate_answer(
                                OPENAI_API_KEY,
                                ANSWER_MODEL,
                                question,
                                pack,
                                reasoning_effort=ANSWER_REASONING_EFFORT,
                            ),
                            timeout=ANSWER_TIMEOUT_S,
                        )
                        draft = await _validate_and_clean_draft(draft, pack)
                        verdict = await asyncio.wait_for(
                            verify_answer(OPENAI_API_KEY, VERIFY_MODEL, draft, pack),
                            timeout=VERIFY_TIMEOUT_S,
                        )
                        logger.info(
                            f"  ├ Evidence rescue verify: ok={verdict.get('ok')}"
                        )
                    except Exception as e:
                        logger.warning(f"  ├ Evidence rescue re-answer failed: {e}")
            except Exception as e:
                logger.warning(f"  ├ Evidence rescue retrieval failed: {e}")

    # ── Escalation ──
    should_escalate = not verdict.get("ok", False) and _has_high_severity(verdict)
    if should_escalate:
        logger.info(f"  ├ Escalating to {ESCALATE_MODEL}...")
        t_esc = time.time()
        try:
            draft = await asyncio.wait_for(
                generate_answer(
                    OPENAI_API_KEY,
                    ESCALATE_MODEL,
                    question,
                    pack,
                    reasoning_effort="medium",
                ),
                timeout=ANSWER_TIMEOUT_S,
            )
        except Exception as e:
            logger.warning(f"  ├ Escalation LLM failed: {e} — keeping original draft")
            should_escalate = False

        if should_escalate:
            draft = await _validate_and_clean_draft(draft, pack)
            try:
                verdict = await asyncio.wait_for(
                    verify_answer(OPENAI_API_KEY, VERIFY_MODEL, draft, pack),
                    timeout=VERIFY_TIMEOUT_S,
                )
            except Exception as e:
                logger.warning(f"  ├ Escalation verifier failed: {e} — assuming ok")
                verdict = {"ok": True, "issues": []}
            logger.info(
                f"  ├ Escalation verify: ok={verdict.get('ok')}  ({time.time() - t_esc:.2f}s)"
            )

    return draft, verdict, pack, evidence_rescued, should_escalate


# ═══════════════════════════════════════════════════════════════════════
#  Provenance chain
# ═══════════════════════════════════════════════════════════════════════


async def _run_provenance(
    draft: dict, pack: EvidencePack, t_start: float
) -> tuple[dict, str]:
    """Run provenance chain + deterministic validators.

    Returns (provenance_result, provenance_status).
    """
    provenance_result: dict = {}
    provenance_status = "skipped_budget"
    elapsed_prov = time.time() - t_start
    time_budget_prov = max(0, 50 - elapsed_prov)
    cited_ids = draft.get("citations") or []

    if draft.get("status") == "ok" and time_budget_prov > 5:
        try:
            provenance_result = await asyncio.wait_for(
                run_chat_provenance(
                    OPENAI_API_KEY,
                    draft.get("answer", ""),
                    cited_ids,
                    pack,
                    model=VERIFY_MODEL,
                ),
                timeout=min(time_budget_prov, 8.0),
            )
            provenance_status = provenance_result.get("status", "completed")
            logger.info(
                f"  ├ Provenance: status={provenance_status}  "
                f"groundings={len(provenance_result.get('claim_groundings', []))}  "
                f"({time.time() - t_start - elapsed_prov:.2f}s)"
            )
        except asyncio.TimeoutError:
            provenance_status = "timed_out"
            logger.warning("  ├ Provenance chain timed out — skipping")
        except Exception as e:
            provenance_status = "failed"
            logger.warning(f"  ├ Provenance chain failed: {e} — skipping")

    # Deterministic validators fallback
    if not provenance_result.get("numerical_issues") and not provenance_result.get(
        "temporal_issues"
    ):
        from app.llm.chat_provenance import _run_deterministic_validators

        det_num, det_temp = _run_deterministic_validators(draft.get("answer", ""), pack)
        if "numerical_issues" not in provenance_result:
            provenance_result["numerical_issues"] = det_num
        if "temporal_issues" not in provenance_result:
            provenance_result["temporal_issues"] = det_temp

    return provenance_result, provenance_status


# ═══════════════════════════════════════════════════════════════════════
#  Main entry point
# ═══════════════════════════════════════════════════════════════════════


@observe(name="chat-service")
async def run_chat(
    question: str, use_web: bool = True, country_filter: list[str] | None = None
) -> dict:
    """Full chat pipeline: retrieve → rerank → answer → verify → provenance.

    Returns a dict ready for JSON serialization by the /chat route.
    Raises on hard failures (answer timeout, generation error).
    """
    cost = reset_tracker()
    t_start = time.time()

    logger.info(f"▶ CHAT  q={question[:80]}...  web={use_web}")

    # ── Build retrieval plan (classification + routing, cached LLM call) ──
    t_ret = time.time()
    plan = None
    try:
        plan = await asyncio.wait_for(
            asyncio.to_thread(build_retrieval_plan, question, CURATED_MAX_CHUNKS),
            timeout=2.0,
        )
    except Exception as e:
        logger.warning(
            "  ├ Retrieval plan failed (non-fatal): %s: %s",
            type(e).__name__,
            e,
        )

    curated_sub_queries = list(plan.query_variants) if plan else None

    # ── Parallel retrieval: curated + web ──
    curated_task = asyncio.create_task(
        asyncio.wait_for(
            asyncio.to_thread(
                curated_retrieve,
                CURATED_DB_PATH,
                question,
                CURATED_MAX_CHUNKS,
                country_filter,
                plan,
            ),
            timeout=CURATED_TIMEOUT_S,
        )
    )

    web_task = None
    if use_web:
        web_task = asyncio.create_task(
            asyncio.wait_for(
                _do_web_search(question, curated_sub_queries, country_filter),
                timeout=CHAT_WEB_TIMEOUT_S,
            )
        )

    try:
        curated_pack = await curated_task
    except asyncio.TimeoutError:
        logger.warning(f"  ├ Curated retrieval timed out after {CURATED_TIMEOUT_S}s")
        curated_pack = EvidencePack(
            sources=[],
            chunks=[],
            diagnostics={"curated_error": f"timeout ({CURATED_TIMEOUT_S}s)"},
        )
    except (ConnectionError, OSError, TimeoutError) as e:
        logger.warning(f"  ├ Curated retrieval network error: {type(e).__name__}: {e}")
        curated_pack = EvidencePack(
            sources=[],
            chunks=[],
            diagnostics={"curated_error": f"{type(e).__name__}: {e}"},
        )
    except Exception as e:
        logger.error(f"  ├ Curated retrieval failed: {type(e).__name__}: {e}")
        curated_pack = EvidencePack(
            sources=[],
            chunks=[],
            diagnostics={"curated_error": f"{type(e).__name__}: {e}"},
        )
        # In test mode, propagate programming errors so they fail loudly
        if os.environ.get("TESTING") == "1":
            raise
    logger.info(
        f"  ├ Curated: {len(curated_pack.chunks)} chunks  ({time.time() - t_ret:.2f}s)"
    )

    pack = curated_pack

    if web_task:
        try:
            web_pack = await web_task
            pack = merge_packs(curated_pack, web_pack)
            logger.info(
                f"  ├ Web: {len(web_pack.chunks)} chunks merged  ({time.time() - t_ret:.2f}s)"
            )
        except Exception as e:
            logger.info(f"  ├ Web: failed ({e})")
    else:
        logger.info("  ├ Web: disabled")

    # ── No evidence gate ──
    try:
        validate_pack_nonempty(pack)
    except Exception:
        logger.info(
            f"  └ No evidence → insufficient_evidence  ({time.time() - t_start:.2f}s)"
        )
        return {
            "status": "insufficient_evidence",
            "answer": "I don't have enough source support to answer from the available evidence.",
            "citations": [],
            "citation_details": [],
            "diagnostics": pack.diagnostics,
        }

    # ── Staleness analysis ──
    try:
        from app.temporal import compute_staleness

        source_dicts = [
            {
                "source_id": s.source_id,
                "title": s.title,
                "publish_date": s.publish_date,
                "fetched_at": s.fetched_at,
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
        staleness_warnings, recency_score = compute_staleness(source_dicts)
        pack.diagnostics["staleness_warnings"] = staleness_warnings
        pack.diagnostics["recency_score"] = recency_score
        if staleness_warnings:
            logger.info(
                f"  ├ Staleness: {len(staleness_warnings)} stale sources (recency={recency_score})"
            )
    except Exception as e:
        logger.warning(f"  ├ Staleness analysis failed: {e}")

    # ── Tier overlap / conflict detection ──
    conflict_sniff_task = None
    try:
        tier_overlap = detect_tier_overlap(pack)
        pack.diagnostics["tier_overlap"] = tier_overlap
        if tier_overlap.get("has_overlap"):
            logger.info(
                f"  ├ Tier overlap: curated+web discuss {tier_overlap['overlap_topics'][:3]}"
            )
            sniff_input = prepare_conflict_sniff_input(pack)
            if sniff_input:
                conflict_sniff_task = asyncio.create_task(
                    asyncio.wait_for(_do_conflict_sniff(pack, sniff_input), timeout=8.0)
                )
    except Exception as e:
        logger.warning(f"  ├ Tier overlap detection failed: {e}")

    # ── Rerank ──
    from app._ablations import RERANK_ENABLED as _rerank_on

    if _rerank_on:
        try:
            _country_hint = ", ".join(country_filter) if country_filter else None
            if not _country_hint:
                _qu_actors = pack.diagnostics.get("query_constraints", {}).get(
                    "actors", []
                )
                if _qu_actors:
                    _country_hint = ", ".join(_qu_actors[:4])
            _query_type = pack.diagnostics.get("query_type")
            _instrument_hint = pack.diagnostics.get("instrument_detected")
            _post_max = pack.diagnostics.get("post_rerank_max_per_src")
            _AUTHORITY_HINTS = {
                "legal_provision": "This query targets primary legal text. Treaties and official provisions are more authoritative than secondary analysis.",
                "factual": "Official government sources and primary documents are preferred over commentary.",
            }
            pack = await asyncio.wait_for(
                rerank_chunks(
                    OPENAI_API_KEY,
                    question,
                    pack,
                    country_hint=_country_hint,
                    query_type=_query_type,
                    instrument_hint=_instrument_hint,
                    post_rerank_max_per_src=_post_max,
                    authority_hint=_AUTHORITY_HINTS.get(_query_type),
                ),
                timeout=10.0,
            )
        except Exception as e:
            logger.warning(f"  ├ Reranker failed/timed out: {e} — using original order")

    # ── Collect conflict sniff ──
    if conflict_sniff_task:
        try:
            conflict_result = await conflict_sniff_task
            pack.diagnostics["conflict_sniff"] = conflict_result
            if conflict_result.get("conflict_detected"):
                logger.info(
                    f"  ├ Conflict detected: {len(conflict_result.get('conflicts', []))} contradictions"
                )
        except Exception as e:
            logger.warning(f"  ├ Conflict sniff timed out: {e}")
            pack.diagnostics["conflict_sniff"] = {
                "conflict_detected": False,
                "conflicts": [],
            }

    # ── Legal anchor gate ──
    from app.config import LEGAL_ANCHOR_GATE_ENABLED, LEGAL_ANCHOR_GATE_MIN

    if LEGAL_ANCHOR_GATE_ENABLED:
        from app.guardrails.legal_anchor_gate import check_legal_anchors

        _lag = check_legal_anchors(
            pack,
            query_type=pack.diagnostics.get("query_type"),
            min_anchors=LEGAL_ANCHOR_GATE_MIN,
        )
        pack.diagnostics["legal_anchor_gate"] = _lag
        if not _lag["sufficient"]:
            logger.info(
                f"  ├ Legal anchor gate: insufficient anchors ({_lag['anchor_count']})"
            )

    # ── Answer generation ──
    t_llm = time.time()
    draft = await asyncio.wait_for(
        generate_answer(
            OPENAI_API_KEY,
            ANSWER_MODEL,
            question,
            pack,
            reasoning_effort=ANSWER_REASONING_EFFORT,
        ),
        timeout=ANSWER_TIMEOUT_S,
    )
    logger.info(
        f"  ├ Answer ({ANSWER_MODEL}): status={draft.get('status')}  ({time.time() - t_llm:.2f}s)"
    )

    draft = await _validate_and_clean_draft(draft, pack)

    # ── Citation lint + retry ──
    lint_result = {"passed": True, "issues": [], "must_cite_missing": []}
    if draft.get("status") == "ok":
        lint_result = lint_grounding(draft, pack)
        if not lint_result["passed"]:
            logger.warning(f"  ├ Grounding lint failed: {lint_result['issues']}")
            if lint_result["must_cite_missing"]:
                logger.info("  ├ Retrying answer with grounding fix prompt...")
                try:
                    draft = await asyncio.wait_for(
                        generate_answer(
                            OPENAI_API_KEY,
                            ANSWER_MODEL,
                            question,
                            pack,
                            reasoning_effort=ANSWER_REASONING_EFFORT,
                        ),
                        timeout=ANSWER_TIMEOUT_S,
                    )
                    draft = await _validate_and_clean_draft(draft, pack)
                    lint_result = lint_grounding(draft, pack)
                    logger.info(f"  ├ Retry lint: passed={lint_result['passed']}")
                except Exception as e:
                    logger.warning(f"  ├ Grounding retry failed: {e}")

    # ── Verify + rescue + escalation ──
    draft, verdict, pack, evidence_rescued, should_escalate = await _verify_and_rescue(
        draft,
        pack,
        question,
        country_filter,
        t_start,
    )
    if should_escalate and not verdict.get("ok", False) and _has_high_severity(verdict):
        logger.warning("  ├ Verifier rejected escalation too — returning with warning")
        return _build_response(
            draft,
            pack,
            verdict,
            lint_result,
            evidence_rescued,
            should_escalate=True,
            t_start=t_start,
            provenance_result={},
            provenance_status="skipped_budget",
            early_return=True,
        )

    # ── Final timing and audit ──
    total_ms = round((time.time() - t_start) * 1000)
    latency_stats = _record_latency(total_ms)
    logger.info(
        f"  └ Done  {total_ms}ms  citations={len(draft.get('citations', []))}  "
        f"p50={latency_stats['p50_ms']}ms p95={latency_stats['p95_ms']}ms"
    )

    cost_info = cost.summary()
    await asyncio.to_thread(
        log_run,
        endpoint="chat",
        request_text=question,
        response_status=draft.get("status", "ok"),
        total_ms=total_ms,
        llm_calls=cost_info.get("llm_calls", 0),
        cost_usd=cost_info.get("total_cost_usd", 0),
        evidence_chunks=len(pack.chunks),
        verifier_ok=verdict.get("ok", True),
        escalated=should_escalate,
        metrics_json=build_metrics_json(pack.diagnostics),
    )

    # ── Provenance chain ──
    provenance_result, provenance_status = await _run_provenance(draft, pack, t_start)

    return _build_response(
        draft,
        pack,
        verdict,
        lint_result,
        evidence_rescued,
        should_escalate=should_escalate,
        t_start=t_start,
        provenance_result=provenance_result,
        provenance_status=provenance_status,
        latency_stats=latency_stats,
        cost_info=cost_info,
    )


def _build_response(
    draft: dict,
    pack: EvidencePack,
    verdict: dict,
    lint_result: dict,
    evidence_rescued: bool,
    *,
    should_escalate: bool,
    t_start: float,
    provenance_result: dict,
    provenance_status: str,
    latency_stats: dict | None = None,
    cost_info: dict | None = None,
    early_return: bool = False,
) -> dict:
    """Assemble final response dict."""
    total_ms = round((time.time() - t_start) * 1000)
    cited_ids = draft.get("citations") or []

    # Build reasoning trace
    reasoning_trace = []
    answer_reasoning = draft.pop("_reasoning", [])
    if answer_reasoning:
        model = ESCALATE_MODEL if should_escalate else ANSWER_MODEL
        reasoning_trace.append(
            {
                "stage": "Answer Generation"
                + (" (Escalated)" if should_escalate else ""),
                "model": model,
                "thoughts": answer_reasoning,
            }
        )
    verifier_reasoning = verdict.pop("_reasoning", [])
    if verifier_reasoning:
        reasoning_trace.append(
            {
                "stage": "Verification",
                "model": VERIFY_MODEL,
                "thoughts": verifier_reasoning,
            }
        )

    result = {
        **draft,
        "verified": verdict.get("ok", True) if not early_return else False,
        "verifier_warnings": _verifier_warnings(verdict),
        "citation_details": render_citation_details(pack, cited_ids),
        "claim_groundings": provenance_result.get("claim_groundings", []),
        "grounding_summary": provenance_result.get("grounding_summary"),
        "reasoning_trace": reasoning_trace,
        "diagnostics": {
            **pack.diagnostics,
            "verifier": verdict,
            "grounding_lint": lint_result,
            "evidence_rescued": evidence_rescued,
            "provenance": {
                "status": provenance_status,
                "numerical_issues": provenance_result.get("numerical_issues", []),
                "temporal_issues": provenance_result.get("temporal_issues", []),
                "grounding_summary": provenance_result.get("grounding_summary"),
            },
            "total_ms": total_ms,
            "escalated": should_escalate,
        },
    }
    if latency_stats:
        result["diagnostics"]["latency_percentiles"] = latency_stats
    if cost_info:
        result["diagnostics"]["cost"] = cost_info
    result["diagnostics"]["request_id"] = _request_id_var.get("")
    return result
