"""Shared cache key helper — single source of truth for request signatures.

Used by both job deduplication (request_hash) and response cache (cache_key).
Invariant: request_hash == cache_key for the same input.

Includes REQUEST_SIG_VERSION to prevent future drift if normalization changes.
No other module should assemble cache keys manually.
"""

from __future__ import annotations

import hashlib
import json

REQUEST_SIG_VERSION = 1


def normalize_text(text: str) -> str:
    """Normalize scenario/query text for signature computation."""
    return " ".join(text.lower().split())


def canonicalize_countries(countries: list[str]) -> list[str]:
    """Sort and lowercase country list for deterministic signatures."""
    return sorted(c.strip().lower() for c in countries)


def make_request_signature_dict(
    scenario_text: str,
    countries: list[str],
    use_web: bool,
    risk_profile: str,
    corpus_version: int,
    rerank_provider: str = "openai",
    demo_mode: bool = False,
    rerank_enabled: bool = True,
    claim_audit_enabled: bool = True,
    legal_anchor_gate_enabled: bool = True,
    freshness_scoring_enabled: bool = True,
    idf_bm25_enabled: bool = True,
    auto_thesaurus_enabled: bool = True,
    vector_search_enabled: bool = True,
    include_evidence: bool = False,
) -> dict:
    """Build the canonical request signature dict.

    Includes all output-affecting flags so that any change in behavior
    produces a different signature (and therefore a cache miss / new job).
    """
    return {
        "sig_v": REQUEST_SIG_VERSION,
        "text": normalize_text(scenario_text),
        "countries": canonicalize_countries(countries),
        "web": use_web,
        "risk": risk_profile,
        "cv": corpus_version,
        "rerank": rerank_provider,
        "demo": demo_mode,
        "rerank_on": rerank_enabled,
        "audit_on": claim_audit_enabled,
        "anchor_gate": legal_anchor_gate_enabled,
        "freshness": freshness_scoring_enabled,
        "idf_bm25": idf_bm25_enabled,
        "auto_thes": auto_thesaurus_enabled,
        "vec_search": vector_search_enabled,
        "evidence": include_evidence,
    }


def hash_signature(sig_dict: dict) -> str:
    """Compute SHA-256 hash (first 24 chars) of a signature dict.

    Returns a deterministic 24-character hex string.
    """
    payload = json.dumps(sig_dict, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode()).hexdigest()[:24]


def make_cache_key(
    scenario_text: str,
    countries: list[str],
    use_web: bool,
    risk_profile: str,
    corpus_version: int,
    **flags,
) -> str:
    """Convenience: build signature dict and hash it in one call."""
    sig = make_request_signature_dict(
        scenario_text=scenario_text,
        countries=countries,
        use_web=use_web,
        risk_profile=risk_profile,
        corpus_version=corpus_version,
        **flags,
    )
    return hash_signature(sig)
