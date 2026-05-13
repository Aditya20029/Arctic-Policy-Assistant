"""
Evidence-first synthesis: cluster chunks by topic, extract constrained assertions.

Two-step LLM process:
  1. Topic clustering (single call) — assign chunks to topic labels
  2. Assertion extraction (parallel, one per cluster) — extract EvidenceAssertions

All label eligibility is computed deterministically after LLM calls.
"""

import asyncio
import json
import logging
import re
import time
from collections import Counter, defaultdict

from langfuse import observe

from app.evidence import (
    EvidenceAssertion,
    EvidenceBundle,
    _best_sub_tier,
    normalize_assertion_confidence,
    validate_assertion,
)
from app.llm.client import (
    get_openai_client,
    llm_call_with_retry,
    record_usage,
    extract_response_text,
)
from app.text_utils import sanitize_prompt_field, safe_truncate

log = logging.getLogger(__name__)


def _remaining_budget_s(deadline: float | None) -> float | None:
    """Seconds remaining until deadline, or None if unbounded."""
    if deadline is None:
        return None
    return max(0.0, deadline - time.time())


def _cap_chunks_by_authority(chunks: list[dict], max_chunks: int) -> list[dict]:
    """Cap a chunk list while preserving strongest-authority items first."""
    if max_chunks <= 0 or len(chunks) <= max_chunks:
        return chunks

    tier1_chunks = [c for c in chunks if c.get("authority_sub_tier") in ("1A", "1B")]
    other_chunks = [
        c for c in chunks if c.get("authority_sub_tier") not in ("1A", "1B")
    ]

    if len(tier1_chunks) >= max_chunks:
        return tier1_chunks[:max_chunks]

    remaining = max_chunks - len(tier1_chunks)
    return tier1_chunks + other_chunks[:remaining]


# ── Schemas ──

CLUSTER_SCHEMA = {
    "type": "object",
    "properties": {
        "assignments": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "chunk_id": {"type": "string"},
                    "topic": {
                        "type": "string",
                        "description": "Short topic label, e.g. 'UNCLOS_navigation'",
                    },
                    "confidence": {
                        "type": "number",
                        "description": "0.0-1.0 confidence in topic assignment",
                    },
                },
                "required": ["chunk_id", "topic", "confidence"],
                "additionalProperties": False,
            },
        },
        "gap_topics": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Scenario-critical topics with NO matching evidence chunks. Only action-linked or legally material topics.",
        },
    },
    "required": ["assignments", "gap_topics"],
    "additionalProperties": False,
}

ASSERTION_SCHEMA = {
    "type": "object",
    "properties": {
        "assertions": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "assertion_text": {
                        "type": "string",
                        "description": "What this evidence proves. Must be a quoted proposition, near-paraphrase, or labeled inference. NOT a mini-conclusion.",
                    },
                    "assertion_mode": {
                        "type": "string",
                        "enum": ["quoted_proposition", "near_paraphrase", "inference"],
                        "description": "quoted_proposition = verbatim from source. near_paraphrase = close restatement. inference = synthesis across sources.",
                    },
                    "span_chunk_ids": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "chunk_ids that back this assertion",
                    },
                    "span_texts": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Verbatim excerpts (max 200 chars each) from the chunks that support this assertion",
                    },
                    "support_type": {
                        "type": "string",
                        "enum": ["direct", "partial", "inferred"],
                    },
                    "confidence": {
                        "type": "number",
                        "description": "0.0-1.0 confidence in this assertion",
                    },
                    "reasoning_note": {
                        "type": "string",
                        "description": "Brief explanation of why these chunks support this assertion. If a lower-tier chunk was chosen over a higher-tier chunk, explain why.",
                    },
                },
                "required": [
                    "assertion_text",
                    "assertion_mode",
                    "span_chunk_ids",
                    "span_texts",
                    "support_type",
                    "confidence",
                    "reasoning_note",
                ],
                "additionalProperties": False,
            },
        },
    },
    "required": ["assertions"],
    "additionalProperties": False,
}

# ── Prompts ──

CLUSTER_PROMPT = """You are a topic clustering engine for Arctic policy evidence.

Given scenario context and a list of evidence chunks, assign each chunk to a topic label.

Rules:
- Topic labels should be short (1-4 words), e.g. "UNCLOS_navigation", "Russia_NSR_permits", "fisheries_regulation"
- Use the scenario actions and legal instruments to seed your topic vocabulary
- Each chunk gets exactly ONE primary topic
- If a chunk doesn't clearly fit any topic, assign topic "misc_relevant" with lower confidence
- Only list gap_topics for topics that are scenario-critical (action-linked or legally material) but have NO matching chunks
- Do NOT invent gap_topics for every conceivable subtopic
- Aim for 3-8 topic clusters total. Merge closely related topics into a single label.

EXAMPLE:
Scenario: "US Navy vessel conducts FONOP through Russian-claimed waters on NSR"
Chunks: [La1b2c3d4e5:C1] UNCLOS Art. 87 freedom text, [Cf6a7b8c9d0:C2] Russia NSR permit law, [La1b2c3d4e5:C3] US FONOP policy, [Ld4e5f6a7b8:C4] UNCLOS Art. 234 ice-covered, [Cf6a7b8c9d0:C5] Russia icebreaker fleet stats

Output:
{"assignments": [
  {"chunk_id": "La1b2c3d4e5:C1", "topic": "UNCLOS_navigation_rights", "confidence": 0.95},
  {"chunk_id": "Cf6a7b8c9d0:C2", "topic": "Russia_NSR_regulation", "confidence": 0.9},
  {"chunk_id": "La1b2c3d4e5:C3", "topic": "US_FONOP_policy", "confidence": 0.85},
  {"chunk_id": "Ld4e5f6a7b8:C4", "topic": "UNCLOS_navigation_rights", "confidence": 0.8},
  {"chunk_id": "Cf6a7b8c9d0:C5", "topic": "Russia_NSR_regulation", "confidence": 0.7}
], "gap_topics": ["bilateral_transit_agreements"]}

IMPORTANT: chunk_id must be the EXACT full ID shown in brackets (e.g. "La1b2c3d4e5:C1"), NOT a shortened version (e.g. "C1").

Return JSON matching the schema.""".strip()

ASSERTION_PROMPT = """You are an evidence assertion extractor for Arctic policy analysis.

Given a cluster of evidence chunks on the same topic, extract 1-3 constrained assertions.

AUTHORITY-FIRST SELECTION (HARD RULE — not a suggestion):
Chunks are presented in authority-tier order. You MUST follow this selection priority:
1. Use Tier 1A chunks (treaties, statutes, regulations) FIRST when they contain relevant support.
2. Use Tier 1B chunks (official government statements, doctrine) only when no Tier 1A chunk supports the assertion.
3. Use Tier 2/3 chunks only for supplementation, background, or when no Tier 1 chunk supports the claim.
4. If a lower-tier chunk is chosen over a higher-tier chunk available in this cluster, you MUST explain why in reasoning_note.
5. For legal, jurisdictional, treaty, or navigation-rights claims: ground the assertion in treaty text, statute, regulation, or other Tier 1A authority if ANY is present. Do NOT draft a legal assertion from commentary or analysis when primary authority is available.

ASSERTION MODES — assertions are NOT mini-conclusions:
- quoted_proposition: Reproduces text almost verbatim from a source. Use when a chunk explicitly states the proposition. CRITICAL: If a single Tier 1A chunk contains treaty/statute text that directly states a legal rule (e.g., "States shall enjoy the right of innocent passage"), use quoted_proposition even if you reference additional context from other chunks.
- near_paraphrase: Closely restates what a source says. Must stay very close to original wording. Use when a Tier 1A chunk states the proposition but you need to slightly condense or adapt it.
- inference: Synthesizes across multiple sources to derive a NEW proposition not stated by any single source. ONLY use when NO single source states the proposition directly. Do NOT use inference for treaty provisions that are stated in a chunk — that is quoted_proposition or near_paraphrase.

TIER 1A ASSERTION MODE RULE (HARD — not a suggestion):
When ANY Tier 1A chunk in this cluster contains text that directly states a legal rule, right, or obligation, you MUST use quoted_proposition or near_paraphrase for that assertion. Using "inference" for a single-source Tier 1A legal provision is WRONG — it strips LAW eligibility downstream and degrades the report. Only use "inference" for Tier 1A when the assertion genuinely synthesizes across multiple sources to derive a proposition that no single chunk states on its own.

For each assertion:
- assertion_text: What the evidence proves (one clear proposition)
- assertion_mode: One of the three modes above
- span_chunk_ids: Which chunks back this assertion — prefer highest-tier chunks
- span_texts: Verbatim excerpts (max 200 chars each) from those chunks
- support_type: "direct" (chunk explicitly states it), "partial" (chunk supports part), "inferred" (derived across chunks)
- confidence: 0.0-1.0
- reasoning_note: Explain chunk selection. If you used a lower-tier chunk when higher-tier was available, state why.

Do NOT fabricate quotes. span_texts must be actual text from the provided chunks.
Do NOT produce more than 3 assertions per cluster.

Return JSON matching the schema.""".strip()


# ── Topic Clustering ──


def _build_cluster_input(
    chunks: list[dict],
    scenario_summary: str,
    actions: list[dict],
) -> str:
    """Build user text for the clustering LLM call."""
    parts = [f"SCENARIO: {safe_truncate(scenario_summary, 300)}"]

    if actions:
        action_labels = [a.get("action", a.get("label", "")) for a in actions[:10]]
        parts.append(f"ACTIONS: {', '.join(action_labels)}")

    # Scale clustering input with pack size.  Hardcoded 20 was too small
    # for larger packs (50+ chunks): the LLM would assign only 20 chunk IDs
    # but the downstream loop expects assignments for all ~36-50 capped
    # chunks, causing an ID mismatch and clustering_failed fallback.
    # Use min(len, 50) so larger packs get adequate coverage while staying
    # within token limits.
    # Chunk text truncated to 150 chars — enough for topic assignment while
    # keeping the clustering prompt under token limits.
    _cluster_cap = min(len(chunks), 50)
    capped_chunks = chunks[:_cluster_cap]
    parts.append(f"\nCHUNKS ({len(capped_chunks)}):")
    for c in capped_chunks:
        chunk_id = c.get("chunk_id", "?")
        text = safe_truncate(sanitize_prompt_field(c.get("text", "")), 150)
        source_id = c.get("source_id", "?")
        parts.append(f"[{chunk_id}] (src={source_id}) {text}")

    return "\n".join(parts)


@observe(name="evidence-cluster-topics")
async def _cluster_topics(
    client,
    model: str,
    chunks: list[dict],
    scenario_summary: str,
    actions: list[dict],
    timeout_s: float = 45.0,
) -> tuple[dict[str, str], dict[str, float], list[str]]:
    """Cluster chunks into topics. Returns (chunk_id→topic, chunk_id→confidence, gap_topics)."""
    user_text = _build_cluster_input(chunks, scenario_summary, actions)

    resp = await llm_call_with_retry(
        lambda: client.responses.create(
            model=model,
            input=[
                {"role": "system", "content": CLUSTER_PROMPT},
                {"role": "user", "content": user_text},
            ],
            reasoning={"effort": "low"},  # Clustering is classification, low is fine
            max_output_tokens=4000,
            text={
                "format": {
                    "type": "json_schema",
                    "name": "topic_clustering",
                    "strict": True,
                    "schema": CLUSTER_SCHEMA,
                }
            },
        ),
        max_retries=0,  # Single attempt — retries would eat extraction budget
        timeout=timeout_s,
    )

    record_usage(resp, model, stage="evidence_synthesis")
    raw_text = extract_response_text(resp)
    try:
        raw = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        log.warning(
            "Cluster JSON parse failed (model=%s, len=%d): %s | head=%r",
            model,
            len(raw_text or ""),
            exc,
            (raw_text or "")[:200],
        )
        # Re-raise so the caller's chunk_to_topic-is-None guard triggers and
        # the pipeline correctly marks clustering as failed. Returning empty
        # dicts silently routed every chunk to misc_relevant and produced
        # zero-assertion bundles that looked valid downstream.
        raise

    chunk_to_topic: dict[str, str] = {}
    chunk_to_conf: dict[str, float] = {}

    for assignment in raw.get("assignments", []):
        cid = assignment.get("chunk_id", "").strip(
            "[]"
        )  # LLM sometimes wraps IDs in brackets
        topic = assignment.get("topic", "misc_relevant")
        conf = assignment.get("confidence", 0.5)
        # Escape hatch: weak assignments go to misc_relevant
        if conf < 0.3:
            topic = "misc_relevant"
        chunk_to_topic[cid] = topic
        chunk_to_conf[cid] = conf

    gap_topics = raw.get("gap_topics", [])
    return chunk_to_topic, chunk_to_conf, gap_topics


# ── Assertion Extraction ──


_TIER_SORT_ORDER = {"1A": 0, "1B": 1, "2": 2, "3": 3}


def _build_assertion_input(cluster_chunks: list[dict], topic: str) -> str:
    """Build user text for assertion extraction from a single cluster.

    Chunks are sorted by authority tier (1A first) so the model sees the
    highest-authority evidence at the top of the prompt window.
    """
    # Sort: highest authority first, stable within tier
    sorted_chunks = sorted(
        cluster_chunks,
        key=lambda c: _TIER_SORT_ORDER.get(c.get("authority_sub_tier", "3"), 3),
    )

    parts = [
        f"TOPIC: {topic}",
        f"\nCLUSTER CHUNKS ({len(sorted_chunks)}) — ordered by authority tier, highest first:",
    ]

    current_tier_group = None
    for c in sorted_chunks:
        chunk_id = c.get("chunk_id", "?")
        source_id = c.get("source_id", "?")
        sub_tier = c.get("authority_sub_tier", "?")
        perspective = c.get("source_perspective", "?")
        text = safe_truncate(sanitize_prompt_field(c.get("text", "")), 700)

        # Insert tier group header for visual separation
        tier_group = sub_tier if sub_tier in ("1A", "1B") else "lower"
        if tier_group != current_tier_group:
            current_tier_group = tier_group
            if sub_tier == "1A":
                parts.append(
                    "\n── TIER 1A (binding authority: treaties, statutes, regulations) ──"
                )
            elif sub_tier == "1B":
                parts.append(
                    "\n── TIER 1B (official non-binding: government statements, doctrine) ──"
                )
            else:
                parts.append(
                    "\n── TIER 2-3 (secondary/tertiary: commentary, analysis, reporting) ──"
                )

        parts.append(
            f"[{chunk_id}] (source={source_id}, tier={sub_tier}, perspective={perspective})\n{text}"
        )
    return "\n".join(parts)


@observe(name="evidence-extract-assertions")
async def _extract_cluster_assertions(
    client,
    model: str,
    cluster_chunks: list[dict],
    topic: str,
    assertion_id_start: int,
    timeout_s: float = 90.0,
    cluster_chunk_cap: int | None = None,
) -> list[EvidenceAssertion]:
    """Extract assertions from a single topic cluster."""
    effective_chunks = (
        _cap_chunks_by_authority(cluster_chunks, cluster_chunk_cap)
        if cluster_chunk_cap is not None
        else cluster_chunks
    )
    user_text = _build_assertion_input(effective_chunks, topic)

    resp = await llm_call_with_retry(
        lambda: client.responses.create(
            model=model,
            input=[
                {"role": "system", "content": ASSERTION_PROMPT},
                {"role": "user", "content": user_text},
            ],
            reasoning={"effort": "medium"},
            max_output_tokens=3000,
            text={
                "format": {
                    "type": "json_schema",
                    "name": "assertion_extraction",
                    "strict": True,
                    "schema": ASSERTION_SCHEMA,
                }
            },
        ),
        timeout=timeout_s,
    )

    record_usage(resp, model, stage="evidence_synthesis")
    raw_text = extract_response_text(resp)
    try:
        raw = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        log.warning(
            "Assertion JSON parse failed (model=%s, topic=%s, len=%d): %s | head=%r",
            model,
            topic,
            len(raw_text or ""),
            exc,
            (raw_text or "")[:200],
        )
        return []

    # Build chunk_id → metadata lookup for this cluster
    chunk_meta: dict[str, dict] = {}
    for c in effective_chunks:
        chunk_meta[c.get("chunk_id", "")] = c

    # Track unresolved chunk IDs so silent fallback (empty meta → blank source_id,
    # default authority "3") surfaces in logs and diagnostics instead of producing
    # ungrounded-but-valid-looking assertions.
    unresolved_stats = {"missing": 0, "ambiguous": 0, "too_short": 0, "ids": []}

    def _resolve_chunk_meta(cid: str) -> dict:
        """Resolve chunk metadata with prefix-match fallback for LLM-truncated IDs."""
        meta = chunk_meta.get(cid)
        if meta:
            return meta
        # Prefix match: LLM may truncate chunk IDs (e.g., "Lf029abc90d:C29" → "Lf029abc90d")
        # Only match forward (our ID starts with LLM's prefix) to avoid ambiguity.
        base = cid.split(":")[0] if ":" in cid else cid
        if len(base) < 6:
            unresolved_stats["too_short"] += 1
            if len(unresolved_stats["ids"]) < 10:
                unresolved_stats["ids"].append(cid)
            return {}
        candidates = [
            (full_id, m)
            for full_id, m in chunk_meta.items()
            if full_id.startswith(base)
        ]
        if len(candidates) == 1:
            return candidates[0][1]
        if not candidates:
            unresolved_stats["missing"] += 1
        else:
            unresolved_stats["ambiguous"] += 1
        if len(unresolved_stats["ids"]) < 10:
            unresolved_stats["ids"].append(cid)
        return {}

    assertions: list[EvidenceAssertion] = []
    for i, raw_a in enumerate(raw.get("assertions", [])[:3]):  # cap at 3
        # Build evidence_spans from span_chunk_ids + span_texts
        span_chunk_ids = raw_a.get("span_chunk_ids", [])
        span_texts = raw_a.get("span_texts", [])
        evidence_spans: list[dict] = []
        assertion_unresolved = 0
        for j, cid in enumerate(span_chunk_ids):
            meta = _resolve_chunk_meta(cid)
            if not meta:
                assertion_unresolved += 1
            span = {
                "chunk_id": cid,
                "source_id": meta.get("source_id", ""),
                "text": span_texts[j] if j < len(span_texts) else "",
                "authority_sub_tier": meta.get("authority_sub_tier", "3"),
                "unresolved": not meta,
            }
            evidence_spans.append(span)

        # Compute authority_mix and best_authority_sub_tier
        tiers = [s["authority_sub_tier"] for s in evidence_spans]
        authority_mix = dict(Counter(tiers))
        best_tier = _best_sub_tier(tiers) if tiers else "3"

        raw_conf = raw_a.get("confidence", 0.5)

        note = raw_a.get("reasoning_note", "")
        if assertion_unresolved:
            # Surface unresolved-span count in the reasoning note so auditors
            # and the claim_audit stage can see which assertions lost grounding.
            marker = f"[unresolved_spans={assertion_unresolved}/{len(span_chunk_ids)}]"
            note = f"{note} {marker}".strip() if note else marker

        ea = EvidenceAssertion(
            assertion_id=f"ea_{assertion_id_start + i}",
            assertion_text=raw_a.get("assertion_text", ""),
            assertion_mode=raw_a.get("assertion_mode", "inference"),
            evidence_spans=evidence_spans,
            best_authority_sub_tier=best_tier,
            authority_mix=authority_mix,
            support_type=raw_a.get("support_type", "inferred"),
            confidence=raw_conf,  # will be normalized later
            raw_confidence=raw_conf,
            topic_cluster=topic,
            reasoning_note=note,
        )
        assertions.append(ea)

    total_unresolved = (
        unresolved_stats["missing"]
        + unresolved_stats["ambiguous"]
        + unresolved_stats["too_short"]
    )
    if total_unresolved:
        log.warning(
            "Assertion extraction: %d unresolved chunk IDs (missing=%d ambiguous=%d too_short=%d) "
            "topic=%s model=%s sample=%s",
            total_unresolved,
            unresolved_stats["missing"],
            unresolved_stats["ambiguous"],
            unresolved_stats["too_short"],
            topic,
            model,
            unresolved_stats["ids"][:5],
        )

    return assertions


# ── Main Entry Point ──


@observe(name="synthesize-evidence-bundle")
async def synthesize_evidence_bundle(
    api_key: str,
    pack,  # EvidencePack
    scenario_summary: str,
    actions: list[dict],
    query_intent: str = "",
    time_budget_s: float | None = None,
) -> EvidenceBundle:
    """Synthesize evidence assertions from an EvidencePack.

    Two-step process:
    1. Topic clustering (single LLM call)
    2. Assertion extraction (parallel, one per cluster)

    Returns EvidenceBundle with validated, confidence-normalized assertions.
    """
    from app.config import SYNTHESIS_MODEL, VERIFY_MODEL

    t0 = time.time()
    deadline = (t0 + time_budget_s) if time_budget_s is not None else None
    client = get_openai_client(api_key)
    model = SYNTHESIS_MODEL
    # Use the configured synthesis model for clustering — it's a classification
    # task, not analytical. This cuts clustering latency from 25-40s to 5-15s.
    cluster_model = VERIFY_MODEL

    # Build chunk dicts with metadata for LLM input
    source_map = {s.source_id: s for s in pack.sources}
    chunk_dicts: list[dict] = []
    for c in pack.chunks:
        src = source_map.get(c.source_id)
        chunk_dicts.append(
            {
                "chunk_id": c.chunk_id,
                "source_id": c.source_id,
                "text": c.text,
                "authority_sub_tier": getattr(src, "authority_sub_tier", "3") or "3"
                if src
                else "3",
                "source_perspective": getattr(src, "source_perspective", "unknown")
                or "unknown"
                if src
                else "unknown",
            }
        )

    if not chunk_dicts:
        return EvidenceBundle(
            assertions=[],
            gap_topics=[],
            diagnostics={"synthesis_time_s": 0, "error": "no_chunks"},
        )

    # Phase F: Cap chunks entering synthesis to reduce timeout risk.
    # Chunks are already ranked by rerank score (pack.chunks order).
    # Priority: keep all tier 1A/1B chunks, then fill from top-ranked.
    _MAX_SYNTHESIS_CHUNKS = 50
    _MAX_EXTRACTION_CLUSTERS = 8
    _MAX_CLUSTER_CHUNKS = 12
    if time_budget_s is not None:
        if time_budget_s <= 40:
            _MAX_SYNTHESIS_CHUNKS = 40
            _MAX_EXTRACTION_CLUSTERS = 5
            _MAX_CLUSTER_CHUNKS = 8
        elif time_budget_s <= 55:
            _MAX_SYNTHESIS_CHUNKS = 45
            _MAX_EXTRACTION_CLUSTERS = 6
            _MAX_CLUSTER_CHUNKS = 10
        elif time_budget_s <= 70:
            _MAX_SYNTHESIS_CHUNKS = 50
            _MAX_EXTRACTION_CLUSTERS = 7
            _MAX_CLUSTER_CHUNKS = 11
    if len(chunk_dicts) > _MAX_SYNTHESIS_CHUNKS:
        original_count = len(chunk_dicts)
        chunk_dicts = _cap_chunks_by_authority(chunk_dicts, _MAX_SYNTHESIS_CHUNKS)
        log.info(
            "Capped synthesis input: %d → %d chunks (kept %d tier-1, %d other)",
            original_count,
            len(chunk_dicts),
            sum(1 for c in chunk_dicts if c.get("authority_sub_tier") in ("1A", "1B")),
            sum(
                1
                for c in chunk_dicts
                if c.get("authority_sub_tier") not in ("1A", "1B")
            ),
        )

    # Step 1: Topic clustering
    # Cap chunks for clustering to reduce prompt size and LLM response time.
    # Full chunk set is still used for extraction (which needs all evidence).
    _MAX_CLUSTER_INPUT = 50
    cluster_input = (
        chunk_dicts[:_MAX_CLUSTER_INPUT]
        if len(chunk_dicts) > _MAX_CLUSTER_INPUT
        else chunk_dicts
    )
    if len(cluster_input) < len(chunk_dicts):
        log.info(
            "Clustering input capped: %d → %d chunks",
            len(chunk_dicts),
            len(cluster_input),
        )

    t1 = time.time()
    cluster_timeout_s = 45.0
    remaining_s = _remaining_budget_s(deadline)
    if remaining_s is not None:
        # Clustering is fast relative to assertion extraction — give it 35% of budget, cap at 40s.
        # Nano typically completes in 5-15s, but allow headroom for cold starts.
        cluster_timeout_s = min(40.0, max(10.0, remaining_s * 0.35))

    chunk_to_topic = None
    chunk_to_conf = {}
    gap_topics = []
    _cluster_error = None

    for _attempt in range(2):
        try:
            chunk_to_topic, chunk_to_conf, gap_topics = await _cluster_topics(
                client,
                cluster_model,
                cluster_input,
                scenario_summary,
                actions,
                timeout_s=cluster_timeout_s,
            )
            break  # Success
        except asyncio.TimeoutError:
            elapsed = time.time() - t1
            if _attempt == 0 and len(cluster_input) > 15:
                # Retry with halved input — fewer chunks = faster LLM response
                cluster_input = cluster_input[: len(cluster_input) // 2]
                remaining_s = _remaining_budget_s(deadline)
                if remaining_s is not None and remaining_s > 5.0:
                    cluster_timeout_s = min(20.0, max(5.0, remaining_s * 0.60))
                    log.warning(
                        "Clustering timed out after %.1fs, retrying with %d chunks (budget=%.1fs)",
                        elapsed,
                        len(cluster_input),
                        cluster_timeout_s,
                    )
                    continue
            _cluster_error = f"timeout after {elapsed:.1f}s (budget={cluster_timeout_s:.1f}s, chunks={len(cluster_input)})"
            log.error("Evidence synthesis clustering timed out: %s", _cluster_error)
        except Exception as e:
            _cluster_error = f"{type(e).__name__}: {e}"
            log.error("Evidence synthesis clustering failed: %s", _cluster_error)
            break  # Non-timeout errors don't retry

    if chunk_to_topic is None:
        return EvidenceBundle(
            assertions=[],
            gap_topics=[],
            diagnostics={
                "synthesis_time_s": time.time() - t0,
                "error": f"clustering_failed: {_cluster_error}",
            },
        )
    cluster_time = time.time() - t1

    # ── Suffix-matching fallback for LLM-truncated chunk IDs ──
    # The LLM sometimes returns short IDs (e.g. "C3") instead of full IDs
    # (e.g. "Leebf4f6a2d:C3"). Build a suffix→full_id lookup to recover.
    _actual_ids = {cd["chunk_id"] for cd in chunk_dicts}
    _suffix_map: dict[str, str] = {}  # "C3" → "Leebf4f6a2d:C3"
    for full_id in _actual_ids:
        if ":" in full_id:
            suffix = full_id.split(":")[-1]  # e.g. "C3" from "Leebf4f6a2d:C3"
            # Only use suffix if unambiguous (no two chunks share the same suffix)
            if suffix in _suffix_map:
                _suffix_map[suffix] = None  # ambiguous — mark as unusable
            else:
                _suffix_map[suffix] = full_id

    _resolved_topics: dict[str, str] = {}
    _suffix_recoveries = 0
    for cid, topic in chunk_to_topic.items():
        if cid in _actual_ids:
            _resolved_topics[cid] = topic
        elif cid in _suffix_map and _suffix_map[cid] is not None:
            _resolved_topics[_suffix_map[cid]] = topic
            _suffix_recoveries += 1
    if _suffix_recoveries:
        log.info("Clustering: recovered %d chunk assignments via suffix matching", _suffix_recoveries)
    chunk_to_topic = _resolved_topics

    # Group chunks by topic (uncapped chunks that weren't sent to clustering get misc_relevant)
    clusters: dict[str, list[dict]] = defaultdict(list)
    _assigned_count = 0
    for cd in chunk_dicts:
        topic = chunk_to_topic.get(cd["chunk_id"], "misc_relevant")
        if cd["chunk_id"] in chunk_to_topic:
            _assigned_count += 1
        clusters[topic].append(cd)

    # If LLM didn't return matching chunk_ids, all chunks end up in misc_relevant
    if _assigned_count == 0 and chunk_dicts:
        log.warning(
            "Clustering returned 0 matching chunk_ids (LLM returned: %s, actual: %s). "
            "Falling back to single-cluster extraction.",
            list(chunk_to_topic.keys())[:5],
            [cd["chunk_id"] for cd in chunk_dicts[:5]],
        )
        clusters = defaultdict(list)
        clusters["all_evidence"] = chunk_dicts

    # Log clustering results for debugging
    log.info(
        "Clustering: %d chunks → %d topics (%s), %d assigned, %d unassigned",
        len(chunk_dicts),
        len(clusters),
        ", ".join(f"{t}:{len(cs)}" for t, cs in sorted(clusters.items())),
        sum(1 for cid in chunk_to_topic if chunk_to_topic[cid] != "misc_relevant"),
        sum(1 for cid in chunk_to_topic if chunk_to_topic[cid] == "misc_relevant"),
    )

    # Step 2: Parallel assertion extraction (skip misc_relevant as standalone cluster)
    t2 = time.time()
    extraction_tasks = []
    assertion_id_counter = 0
    topic_order: list[str] = []

    non_misc_clusters = {t: cs for t, cs in clusters.items() if t != "misc_relevant"}
    misc_chunks = clusters.get("misc_relevant", [])

    if not non_misc_clusters and clusters:
        # All chunks assigned to misc_relevant — run extraction on misc_relevant
        log.warning(
            "All chunks assigned to misc_relevant — extracting from full cluster"
        )
        non_misc_clusters = clusters
        misc_chunks = []  # already included

    # If clustering produced too few real clusters (< 3) but there are many
    # misc_relevant chunks, split misc into authority-based groups and add them.
    # This prevents nano's weak clustering from starving the extraction stage.
    _MIN_REAL_CLUSTERS = 3
    if len(non_misc_clusters) < _MIN_REAL_CLUSTERS and len(misc_chunks) >= 5:
        log.info(
            "Clustering produced only %d real clusters with %d misc chunks — splitting misc by authority",
            len(non_misc_clusters),
            len(misc_chunks),
        )
        # Split misc by authority tier: 1A/1B chunks together, tier 2/3 together
        _high_auth = [
            c for c in misc_chunks if c.get("authority_sub_tier") in ("1A", "1B")
        ]
        _low_auth = [
            c for c in misc_chunks if c.get("authority_sub_tier") not in ("1A", "1B")
        ]
        if _high_auth:
            non_misc_clusters["misc_high_authority"] = _high_auth
        if _low_auth:
            non_misc_clusters["misc_analytical"] = _low_auth

    _merged_clusters: dict[str, list[dict]] = {}
    for topic, topic_chunks in non_misc_clusters.items():
        _merged_clusters[topic] = topic_chunks

    # Sort clusters by authority: clusters with Tier 1A/1B chunks go first.
    # This ensures high-authority evidence is extracted first and survives
    # timeout cancellation (which drops the last clusters in the queue).
    def _cluster_authority_score(topic_chunks):
        """Higher score = higher authority = extracted first."""
        _TIER_SCORE = {"1A": 4, "1B": 3, "2": 2, "3": 1}
        return sum(
            _TIER_SCORE.get(c.get("authority_sub_tier", "3"), 1) for c in topic_chunks
        )

    _sorted_clusters = sorted(
        _merged_clusters.items(),
        key=lambda x: (-_cluster_authority_score(x[1]), -len(x[1])),
    )[:_MAX_EXTRACTION_CLUSTERS]
    if len(_merged_clusters) > _MAX_EXTRACTION_CLUSTERS:
        log.info(
            "Capping extraction to %d of %d clusters",
            _MAX_EXTRACTION_CLUSTERS,
            len(_merged_clusters),
        )

    _LLM_CONCURRENCY = asyncio.Semaphore(
        4
    )  # cap concurrent LLM calls to avoid rate limits

    async def _rate_limited_extract(topic_chunks, topic, id_start):
        async with _LLM_CONCURRENCY:
            remaining_s = _remaining_budget_s(deadline)
            extract_timeout_s = 90.0
            if remaining_s is not None:
                extract_timeout_s = min(90.0, max(1.0, remaining_s))
            return await _extract_cluster_assertions(
                client,
                model,
                topic_chunks,
                topic,
                id_start,
                timeout_s=extract_timeout_s,
                cluster_chunk_cap=_MAX_CLUSTER_CHUNKS,
            )

    for topic, topic_chunks in _sorted_clusters:
        topic_order.append(topic)
        extraction_tasks.append(
            _rate_limited_extract(topic_chunks, topic, assertion_id_counter)
        )
        assertion_id_counter += len(topic_chunks)  # generous ID spacing

    all_assertions: list[EvidenceAssertion] = []
    cancelled_clusters = 0
    if extraction_tasks:
        pending = {
            asyncio.create_task(task): topic_order[idx]
            for idx, task in enumerate(extraction_tasks)
        }
        try:
            while pending:
                remaining_s = _remaining_budget_s(deadline)
                if remaining_s is not None and remaining_s <= 0.5:
                    break
                wait_timeout = (
                    5.0 if remaining_s is None else max(0.1, min(5.0, remaining_s))
                )
                current_pending = pending
                done, still_pending = await asyncio.wait(
                    current_pending.keys(),
                    timeout=wait_timeout,
                    return_when=asyncio.FIRST_COMPLETED,
                )
                done_topics = {task: current_pending[task] for task in done}
                pending = {task: current_pending[task] for task in still_pending}
                if not done:
                    continue
                for task in done:
                    topic = done_topics.get(task, "unknown")
                    try:
                        result = task.result()
                    except Exception as e:
                        log.warning(
                            "Assertion extraction failed for topic '%s': %s",
                            topic,
                            e,
                        )
                        continue
                    all_assertions.extend(result)
        finally:
            if pending:
                cancelled_clusters = len(pending)
                for task in pending:
                    task.cancel()
                await asyncio.gather(*pending.keys(), return_exceptions=True)
                log.warning(
                    "Evidence synthesis: deadline reached, returning partial bundle (%d assertions, %d cluster(s) cancelled)",
                    len(all_assertions),
                    cancelled_clusters,
                )

    extraction_time = time.time() - t2

    # Re-number assertion IDs sequentially
    for i, ea in enumerate(all_assertions):
        ea.assertion_id = f"ea_{i}"

    # Normalize confidence and compute labels
    for ea in all_assertions:
        ea.confidence = normalize_assertion_confidence(ea.raw_confidence, ea)
        ea.recompute_eligible_labels()

    # ── Post-extraction correction: rescue 1A assertions mismarked as "inference" ──
    # If a Tier 1A assertion was marked "inference" by the LLM but has meaningful
    # token overlap with its source span, it's a paraphrase the LLM mislabeled.
    # Correcting before validation prevents the demotion cascade that strips LAW.
    _tier1a_corrections = 0
    for ea in all_assertions:
        if (
            ea.best_authority_sub_tier == "1A"
            and ea.assertion_mode == "inference"
            and ea.evidence_spans
        ):
            best_overlap = 0.0
            for span in ea.evidence_spans:
                span_text = span.get("text", "")
                if span_text and span.get("authority_sub_tier") == "1A":
                    tokens_a = set(ea.assertion_text.lower().split())
                    tokens_b = set(span_text.lower().split())
                    if tokens_a and tokens_b:
                        overlap = len(tokens_a & tokens_b) / min(len(tokens_a), len(tokens_b))
                        best_overlap = max(best_overlap, overlap)
            if best_overlap >= 0.25:
                ea.assertion_mode = "near_paraphrase"
                ea.recompute_eligible_labels()
                _tier1a_corrections += 1
                log.info(
                    "  ├ Corrected %s: inference → near_paraphrase (1A, overlap=%.2f)",
                    ea.assertion_id, best_overlap,
                )
    if _tier1a_corrections:
        log.info("  ├ Post-extraction: corrected %d Tier-1A inference → near_paraphrase", _tier1a_corrections)

    # Run pre-composition validator
    total_corrections: list[str] = []
    for ea in all_assertions:
        corrections = validate_assertion(ea)
        total_corrections.extend(corrections)

    total_time = time.time() - t0

    diagnostics = {
        "synthesis_time_s": round(total_time, 2),
        "cluster_time_s": round(cluster_time, 2),
        "extraction_time_s": round(extraction_time, 2),
        "total_chunks": len(chunk_dicts),
        "total_clusters": len(clusters),
        "extraction_clusters": len(_sorted_clusters),
        "cluster_sizes": {t: len(cs) for t, cs in _sorted_clusters},
        "extraction_cluster_cap": _MAX_EXTRACTION_CLUSTERS,
        "cluster_chunk_cap": _MAX_CLUSTER_CHUNKS,
        "time_budget_s": time_budget_s,
        "partial_extraction": cancelled_clusters > 0,
        "cancelled_clusters": cancelled_clusters,
        "total_assertions": len(all_assertions),
        "gap_topics": gap_topics,
        "validator_corrections": total_corrections,
        "assertion_modes": dict(Counter(ea.assertion_mode for ea in all_assertions)),
        "assertion_tiers": dict(
            Counter(ea.best_authority_sub_tier for ea in all_assertions)
        ),
    }

    log.info(
        "Evidence synthesis: %d chunks → %d clusters → %d assertions in %.1fs (%d corrections)",
        len(chunk_dicts),
        len(clusters),
        len(all_assertions),
        total_time,
        len(total_corrections),
    )

    return EvidenceBundle(
        assertions=all_assertions,
        gap_topics=gap_topics,
        diagnostics=diagnostics,
    )


def _normalize_for_provenance(text: str) -> str:
    """Normalize text for provenance substring matching (lowercase, collapse whitespace)."""
    return re.sub(r"\s+", " ", text.lower().strip())


def _extract_best_snippet(span_text: str, max_words: int = 20) -> str | None:
    """Extract a provenance-safe snippet from span text.

    Removes chunk-header prefixes like [ChunkID:C4] and leading metadata,
    then takes up to max_words from the clean text.
    """
    if not span_text:
        return None

    # Remove common chunk-header patterns: [source_id:C##], [SECTION HEADERS]
    cleaned = re.sub(r"^\[[^\]]{1,40}\]\s*", "", span_text.strip())
    # Remove leading section-header-style ALL-CAPS prefixes
    cleaned = re.sub(r"^[A-Z][A-Z _/]{2,40}\]\s*", "", cleaned)

    if len(cleaned) < 15:
        return None

    # Take up to max_words, preferring sentence boundaries
    words = cleaned.split()
    if len(words) <= max_words:
        return cleaned.strip()

    # Try to end at a sentence boundary within max_words
    candidate = " ".join(words[:max_words])
    # Look for last sentence-end within the candidate
    for end_marker in [". ", "? ", "! "]:
        last_end = candidate.rfind(end_marker)
        if last_end > 20:
            return candidate[: last_end + 1].strip()

    return candidate.strip()


def extract_approved_quotes(
    bundle,
    pack=None,
    max_quotes: int = 12,
) -> list[dict]:
    """Extract provenance-verified verbatim quotes from evidence assertions.

    Phase B3: Uses actual span_texts (verbatim from source chunks) rather than
    assertion_text (model's distillation). Each quote is pre-verified against
    the source chunk text using the same normalization as the provenance checker.

    The composer should use ONLY these pre-approved quotes for verbatim citation.
    Anything not in this pool should be paraphrased.

    Args:
        bundle: EvidenceBundle with assertions
        pack: Optional EvidencePack with source chunks for provenance verification
        max_quotes: Maximum approved quotes to return

    Returns:
        List of {
            "assertion_id": str,
            "quote_text": str (≤20 words, provenance-verified),
            "source_id": str,
            "chunk_id": str,
            "authority_sub_tier": str,
            "provenance_verified": bool,
        }
    """
    if bundle is None or not bundle.assertions:
        return []

    # Build chunk text lookup for provenance verification
    chunk_text_map: dict[str, str] = {}  # chunk_id -> full text
    source_text_map: dict[str, str] = {}  # source_id -> concatenated text
    if pack is not None:
        for c in pack.chunks:
            cid = getattr(c, "chunk_id", None) or (
                c.get("chunk_id") if isinstance(c, dict) else None
            )
            sid = getattr(c, "source_id", None) or (
                c.get("source_id") if isinstance(c, dict) else None
            )
            text = getattr(c, "text", None) or (
                c.get("text") if isinstance(c, dict) else None
            )
            if cid and text:
                chunk_text_map[cid] = text
            if sid and text:
                existing = source_text_map.get(sid, "")
                source_text_map[sid] = existing + " " + text

    candidates = []
    for ea in bundle.assertions:
        # Accept quoted_proposition and near_paraphrase for quote extraction
        if ea.assertion_mode not in ("quoted_proposition", "near_paraphrase"):
            continue
        if not ea.evidence_spans:
            continue

        for span in ea.evidence_spans:
            span_text = span.get("text", "")
            if not span_text or len(span_text) < 15:
                continue

            source_id = span.get("source_id", "")
            chunk_id = span.get("chunk_id", "")

            # Extract a clean, word-bounded snippet from the span text
            snippet = _extract_best_snippet(span_text, max_words=45)
            if not snippet or len(snippet) < 15:
                continue

            # Pre-verify provenance: does this snippet appear in the actual chunk?
            provenance_verified = False
            norm_snippet = _normalize_for_provenance(snippet)

            # Check chunk text first (most precise)
            if chunk_id and chunk_id in chunk_text_map:
                norm_chunk = _normalize_for_provenance(chunk_text_map[chunk_id])
                if norm_snippet in norm_chunk:
                    provenance_verified = True

            # Fallback: check all text from the source
            if not provenance_verified and source_id and source_id in source_text_map:
                norm_source = _normalize_for_provenance(source_text_map[source_id])
                if norm_snippet in norm_source:
                    provenance_verified = True

            # If no pack provided, trust span_text at 0.7 overlap threshold
            if not pack:
                from app.evidence import _token_overlap_ratio

                overlap = _token_overlap_ratio(snippet, span_text)
                provenance_verified = overlap >= 0.7

            candidates.append(
                {
                    "assertion_id": ea.assertion_id,
                    "quote_text": snippet,
                    "source_id": source_id,
                    "chunk_id": chunk_id,
                    "authority_sub_tier": ea.best_authority_sub_tier,
                    "confidence": ea.confidence,
                    "provenance_verified": provenance_verified,
                    "is_law_eligible": "LAW" in ea.eligible_labels,
                    "word_count": len(snippet.split()),
                }
            )

    # Prioritize: LAW-eligible first, then provenance-verified, then confidence
    candidates.sort(
        key=lambda c: (
            -int(c["is_law_eligible"]),
            -int(c["provenance_verified"]),
            -c["confidence"],
            c["word_count"],
        )
    )

    # Deduplicate by normalized text (keep first = highest priority)
    seen_texts: set[str] = set()
    deduped = []
    for c in candidates:
        norm = _normalize_for_provenance(c["quote_text"])
        if norm not in seen_texts:
            seen_texts.add(norm)
            deduped.append(c)

    return [
        {
            "assertion_id": c["assertion_id"],
            "quote_text": c["quote_text"],
            "source_id": c["source_id"],
            "chunk_id": c["chunk_id"],
            "authority_sub_tier": c["authority_sub_tier"],
            "provenance_verified": c["provenance_verified"],
        }
        for c in deduped[:max_quotes]
    ]
