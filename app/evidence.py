from __future__ import annotations
from dataclasses import dataclass
from typing import Any, Dict, List


@dataclass
class Source:
    source_id: str       # C... curated, W... web
    title: str
    canonical_url: str
    tier: str            # curated | web
    publisher: str | None = None
    publish_date: str | None = None
    fetched_at: str | None = None
    hash: str | None = None


@dataclass
class Chunk:
    source_id: str
    chunk_id: str
    text: str
    location: Dict[str, Any]  # {"type":"pdf","page":3} or {"type":"html"}


@dataclass
class EvidencePack:
    sources: List[Source]
    chunks: List[Chunk]
    diagnostics: Dict[str, Any]


def merge_packs(a: EvidencePack, b: EvidencePack) -> EvidencePack:
    # Deduplicate sources by BOTH source_id and URL to prevent mismatches
    by_id: Dict[str, Source] = {}
    by_url: Dict[str, Source] = {}
    for s in (a.sources + b.sources):
        if s.source_id not in by_id and s.canonical_url not in by_url:
            by_id[s.source_id] = s
            by_url[s.canonical_url] = s

    merged_diag: Dict[str, Any] = {}
    for k, v in (a.diagnostics or {}).items():
        merged_diag[k] = v
    for k, v in (b.diagnostics or {}).items():
        if k in merged_diag:
            merged_diag[f"{k}_web"] = v
        else:
            merged_diag[k] = v

    # Deduplicate chunks by chunk_id (multi-query can return same URL/chunks)
    seen_chunks: Dict[str, Chunk] = {}
    for c in (a.chunks + b.chunks):
        if c.chunk_id not in seen_chunks:
            seen_chunks[c.chunk_id] = c

    return EvidencePack(
        sources=list(by_id.values()),
        chunks=list(seen_chunks.values()),
        diagnostics=merged_diag,
    )
