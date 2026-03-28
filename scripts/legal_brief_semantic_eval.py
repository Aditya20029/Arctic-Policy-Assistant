"""Tier 3 semantic verification for legal brief evaluation.

Initial scope is intentionally narrow:
- Only `[LAW]` key findings
- Advisory only (does not block release on its own)
- Prompt-versioned local cache to control cost/latency
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
from pathlib import Path

from app.config import (
    MAX_VERIFY_OUTPUT_TOKENS,
    OPENAI_API_KEY,
    VERIFY_MODEL,
    VERIFY_REASONING_EFFORT,
    VERIFY_TIMEOUT_S,
)
from app.llm.client import (
    extract_response_text,
    get_openai_client,
    llm_call_with_retry,
    record_usage,
)

log = logging.getLogger(__name__)

TIER3_PROMPT_VERSION = "law_semantic_v1"
_LAW_PREFIX_RE = re.compile(r"^\s*\[LAW\]\s*", re.I)
_SOURCE_ID_RE = re.compile(r"\[([CLW][a-f0-9][A-Za-z0-9_]*)\]")

TIER3_SCHEMA = {
    "type": "object",
    "properties": {
        "support": {
            "type": "string",
            "enum": ["supports", "partial", "not_supported", "citation_mismatch"],
        },
        "instrument_match": {"type": "boolean"},
        "authority_ok": {"type": "boolean"},
        "traceable": {"type": "boolean"},
        "reason": {"type": "string"},
    },
    "required": [
        "support",
        "instrument_match",
        "authority_ok",
        "traceable",
        "reason",
    ],
    "additionalProperties": False,
}

TIER3_PROMPT = """
You verify a single [LAW] finding from an Arctic legal brief.

Your task is narrow:
- Judge whether the cited evidence actually supports the legal finding.
- Judge whether the cited evidence matches the same legal instrument, article, or rule.
- Judge whether the cited evidence is an appropriate legal authority for a [LAW] finding.

Return:
- supports: evidence directly supports the legal finding
- partial: evidence supports part of it or supports it more cautiously than written
- not_supported: cited evidence does not support the finding
- citation_mismatch: the cited evidence is unrelated, missing, or clearly mismatched

Rules:
- Be conservative. Do not upgrade weak support to "supports".
- "instrument_match" should be true only if the evidence discusses the same treaty,
  article, statute, or legal rule as the finding.
- "authority_ok" should be true only if the cited material is a plausible legal
  authority for a [LAW] finding (for example treaty text, official legal position,
  or clearly legal analysis closely tied to the rule).
- "traceable" should be false if the cited source IDs do not resolve to the provided evidence.
- Do not judge the whole report. Judge only this one [LAW] finding against the provided evidence.

Return only JSON matching the schema.
""".strip()


def build_law_claims(response: dict, max_claims: int | None = None) -> list[dict]:
    """Extract `[LAW]` findings and inline source citations from a response."""
    claims = []
    for idx, finding in enumerate(response.get("key_findings") or []):
        if not isinstance(finding, str):
            continue
        if not finding.strip().upper().startswith("[LAW]"):
            continue
        citations = sorted(set(_SOURCE_ID_RE.findall(finding)))
        claim_text = _SOURCE_ID_RE.sub("", _LAW_PREFIX_RE.sub("", finding)).strip()
        claims.append(
            {
                "claim_id": f"law-{idx}",
                "claim_type": "law_finding",
                "claim_index": idx,
                "claim_text": claim_text,
                "raw_text": finding,
                "citations": citations,
            }
        )
        if max_claims is not None and len(claims) >= max_claims:
            break
    return claims


def resolve_claim_evidence(
    claim: dict,
    response: dict,
    *,
    max_chunks_per_source: int = 2,
    max_total_chunks: int = 6,
) -> dict:
    """Resolve cited source IDs to response evidence metadata and excerpts."""
    source_map = {
        s.get("source_id"): s
        for s in (response.get("evidence_sources") or [])
        if s.get("source_id")
    }
    chunks_by_source: dict[str, list[str]] = {}
    for chunk in response.get("evidence_chunks") or []:
        sid = chunk.get("source_id")
        text = (chunk.get("text") or "").strip()
        if not sid or not text:
            continue
        chunks_by_source.setdefault(sid, [])
        if len(chunks_by_source[sid]) < max_chunks_per_source:
            chunks_by_source[sid].append(text)

    evidence = []
    chunk_budget = max_total_chunks
    for sid in claim.get("citations") or []:
        source = source_map.get(sid)
        if not source:
            continue
        excerpts = (chunks_by_source.get(sid) or [])[:chunk_budget]
        chunk_budget -= len(excerpts)
        evidence.append(
            {
                "source_id": sid,
                "title": source.get("title", ""),
                "tier": source.get("tier", ""),
                "source_perspective": source.get("source_perspective", ""),
                "url": source.get("url", ""),
                "excerpts": excerpts,
            }
        )
        if chunk_budget <= 0:
            break

    return {
        "traceable": bool(evidence)
        and len(evidence) == len(claim.get("citations") or []),
        "evidence": evidence,
    }


def make_cache_key(
    claim: dict,
    resolved_evidence: dict,
    *,
    model: str,
    prompt_version: str = TIER3_PROMPT_VERSION,
) -> str:
    """Build a prompt-versioned cache key for a semantic verification result."""
    payload = {
        "prompt_version": prompt_version,
        "model": model,
        "claim_type": claim.get("claim_type"),
        "claim_text": claim.get("claim_text"),
        "citations": claim.get("citations") or [],
        "evidence": [
            {
                "source_id": item.get("source_id"),
                "title": item.get("title"),
                "tier": item.get("tier"),
                "source_perspective": item.get("source_perspective"),
                "excerpts": item.get("excerpts") or [],
            }
            for item in (resolved_evidence.get("evidence") or [])
        ],
    }
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class SemanticEvalCache:
    """Tiny JSON-backed cache for Tier 3 claim verification."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self._dirty = False
        if self.path.exists():
            try:
                self._data = json.loads(self.path.read_text())
            except Exception:
                self._data = {}
        else:
            self._data = {}

    def get(self, key: str) -> dict | None:
        value = self._data.get(key)
        return value if isinstance(value, dict) else None

    def put(self, key: str, value: dict) -> None:
        self._data[key] = value
        self._dirty = True

    def flush(self) -> None:
        if not self._dirty:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self._data, indent=2, sort_keys=True))
        self._dirty = False


async def _semantic_verify_claim_async(
    claim: dict,
    resolved_evidence: dict,
    *,
    model: str,
) -> dict:
    if not OPENAI_API_KEY:
        raise RuntimeError("OPENAI_API_KEY is required for Tier 3 semantic evaluation")

    client = get_openai_client(OPENAI_API_KEY)
    user_payload = {
        "claim_type": claim.get("claim_type"),
        "claim_text": claim.get("claim_text"),
        "citations": claim.get("citations") or [],
        "resolved_evidence": resolved_evidence,
    }

    resp = await llm_call_with_retry(
        lambda: client.responses.create(
            model=model,
            input=[
                {"role": "system", "content": TIER3_PROMPT},
                {
                    "role": "user",
                    "content": json.dumps(user_payload, ensure_ascii=False),
                },
            ],
            reasoning={"effort": VERIFY_REASONING_EFFORT},
            max_output_tokens=min(MAX_VERIFY_OUTPUT_TOKENS, 400),
            text={
                "format": {
                    "type": "json_schema",
                    "name": "tier3_law_semantic_verify",
                    "strict": True,
                    "schema": TIER3_SCHEMA,
                }
            },
        ),
        timeout=min(VERIFY_TIMEOUT_S, 30.0),
    )
    record_usage(resp, model)
    raw = extract_response_text(resp)
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return {
            "support": "not_supported",
            "instrument_match": False,
            "authority_ok": False,
            "traceable": True,
            "reason": "Semantic verifier returned malformed JSON; treating the claim as advisory-not-supported.",
        }


def semantic_verify_claim(
    claim: dict,
    resolved_evidence: dict,
    *,
    model: str,
) -> dict:
    return asyncio.run(
        _semantic_verify_claim_async(
            claim,
            resolved_evidence,
            model=model,
        )
    )


def _advisory_failure_reasons(result: dict) -> list[str]:
    failures = []
    if not result.get("traceable", False):
        failures.append("untraceable")
    if result.get("support") in ("not_supported", "citation_mismatch"):
        failures.append(result["support"])
    if not result.get("instrument_match", False):
        failures.append("instrument_mismatch")
    if not result.get("authority_ok", False):
        failures.append("authority_not_ok")
    return failures


def summarize_law_results(results: list[dict]) -> dict:
    checked = [r for r in results if not r.get("skipped_by_budget")]
    cached = sum(1 for r in checked if r.get("cached"))
    semantic_pass = [
        r
        for r in checked
        if not _advisory_failure_reasons(r)
        and r.get("support") in ("supports", "partial")
    ]
    mismatches = sum(1 for r in checked if r.get("support") == "citation_mismatch")
    advisory_failures = [
        {"claim_id": r.get("claim_id"), "reasons": _advisory_failure_reasons(r)}
        for r in checked
        if _advisory_failure_reasons(r)
    ]

    return {
        "claims_checked": len(checked),
        "claims_cached": cached,
        "claims_skipped_budget": sum(1 for r in results if r.get("skipped_by_budget")),
        "law_support_rate": round(len(semantic_pass) / len(checked), 3)
        if checked
        else 1.0,
        "citation_mismatch_count": mismatches,
        "not_supported_count": sum(
            1 for r in checked if r.get("support") == "not_supported"
        ),
        "instrument_mismatch_count": sum(
            1 for r in checked if not r.get("instrument_match", False)
        ),
        "authority_not_ok_count": sum(
            1 for r in checked if not r.get("authority_ok", False)
        ),
        "advisory_failures": advisory_failures,
        "advisory_pass": not advisory_failures and mismatches == 0,
    }


class LawSemanticEvaluator:
    """Run Tier 3 semantic verification for `[LAW]` findings with caching."""

    def __init__(
        self,
        *,
        cache_path: str | Path,
        model: str = VERIFY_MODEL,
        prompt_version: str = TIER3_PROMPT_VERSION,
        max_claims_total: int = 150,
    ):
        self.cache = SemanticEvalCache(cache_path)
        self.model = model
        self.prompt_version = prompt_version
        self.max_claims_total = max_claims_total
        self.claims_processed = 0

    def evaluate_response(self, response: dict) -> dict:
        results = []
        for claim in build_law_claims(response):
            if self.claims_processed >= self.max_claims_total:
                results.append(
                    {
                        "claim_id": claim["claim_id"],
                        "claim_text": claim["claim_text"],
                        "citations": claim["citations"],
                        "skipped_by_budget": True,
                    }
                )
                continue

            resolved = resolve_claim_evidence(claim, response)
            self.claims_processed += 1

            if not resolved["traceable"]:
                results.append(
                    {
                        "claim_id": claim["claim_id"],
                        "claim_type": claim["claim_type"],
                        "claim_text": claim["claim_text"],
                        "citations": claim["citations"],
                        "support": "citation_mismatch",
                        "instrument_match": False,
                        "authority_ok": False,
                        "traceable": False,
                        "reason": "Cited source IDs could not be fully resolved to response evidence.",
                        "cached": False,
                    }
                )
                continue

            key = make_cache_key(
                claim,
                resolved,
                model=self.model,
                prompt_version=self.prompt_version,
            )
            cached = self.cache.get(key)
            if cached:
                results.append({**cached, "cached": True})
                continue

            try:
                verdict = semantic_verify_claim(
                    claim,
                    resolved,
                    model=self.model,
                )
            except json.JSONDecodeError:
                verdict = {
                    "support": "not_supported",
                    "instrument_match": False,
                    "authority_ok": False,
                    "traceable": True,
                    "reason": "Semantic verifier returned malformed JSON; treating the claim as advisory-not-supported.",
                }
            row = {
                "claim_id": claim["claim_id"],
                "claim_type": claim["claim_type"],
                "claim_text": claim["claim_text"],
                "citations": claim["citations"],
                "support": verdict["support"],
                "instrument_match": verdict["instrument_match"],
                "authority_ok": verdict["authority_ok"],
                "traceable": verdict["traceable"] and resolved["traceable"],
                "reason": verdict["reason"],
                "cached": False,
            }
            self.cache.put(key, {k: v for k, v in row.items() if k != "cached"})
            results.append(row)

        summary = summarize_law_results(results)
        return {
            "claims": results,
            "summary": summary,
        }

    def flush(self) -> None:
        self.cache.flush()
