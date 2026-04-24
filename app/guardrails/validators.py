import re
from typing import Iterable, Set

from app.evidence import EvidencePack

# Matches source_id tokens the composer embeds in report text: a single
# prefix letter (C=curated, L=local-ingested, W=web) followed by 10–11
# lowercase hex characters. Tight on purpose — the claim-audit regex in
# ``app/llm/claim_audit.py`` (``\b[CW][A-Za-z0-9_]+\b``) over-matches
# English acronyms like "CLCS" or "Continental" and silently treats them
# as cited source_ids; we avoid that here so the phantom-citation check
# has zero false positives.
_REPORT_SOURCE_ID_RE = re.compile(r"\b[CLW][0-9a-f]{10,11}\b")

URL_RE = re.compile(r"(https?://|www\.)", re.IGNORECASE)


def strip_urls(text: str) -> tuple[str, bool]:
    """Remove any URLs from text. Returns (cleaned_text, had_urls)."""
    if not text:
        return text, False
    had = bool(URL_RE.search(text))
    cleaned = re.sub(r"https?://\S+", "[source removed]", text)
    cleaned = re.sub(r"www\.\S+", "[source removed]", cleaned)
    return cleaned, had


def validate_no_urls(text: str) -> None:
    if URL_RE.search(text or ""):
        raise ValueError(
            "Model output contains a URL. URLs are not allowed in model output."
        )


def validate_pack_nonempty(pack: EvidencePack) -> None:
    if not pack.sources or not pack.chunks:
        raise ValueError("Insufficient evidence. No evidence → no answer.")


def validate_citations(draft: dict, pack: EvidencePack) -> None:
    status = draft.get("status")
    citations = draft.get("citations") or []
    allowed: Set[str] = {s.source_id for s in pack.sources}

    if status == "ok":
        if not citations:
            raise ValueError("status=ok requires citations (no-citation = no-claim).")

    # Always validate citation IDs against the evidence pack, regardless of status
    if citations:
        bad = [c for c in citations if c not in allowed]
        if bad:
            raise ValueError(
                f"Unknown citation IDs: {bad}. Must cite only source_ids in EvidencePack."
            )


def _iter_report_text_fields(report: dict) -> Iterable[str]:
    """Yield every free-text field the composer emits citations into."""
    for field in ("bluf", "executive_summary"):
        val = report.get(field)
        if isinstance(val, str):
            yield val
    for field in ("key_findings", "legal_caveats", "bluf_sentences"):
        for item in report.get(field, []) or []:
            if isinstance(item, str):
                yield item
            elif isinstance(item, dict):
                for v in item.values():
                    if isinstance(v, str):
                        yield v
    for field in ("recommended_actions", "authorities_and_constraints"):
        for item in report.get(field, []) or []:
            if isinstance(item, dict):
                for v in item.values():
                    if isinstance(v, str):
                        yield v


def find_phantom_citations(report: dict, pack: EvidencePack) -> list[str]:
    """Return source_ids cited in the report but absent from the evidence pack.

    Preference order:
      1. ``report["citation_map"]["all_cited_source_ids"]`` — built from the
         plan's authoritative assertion→source map. Authoritative when present.
      2. Regex scan of report prose — fallback when the structured map is
         absent (V1 classic path, pre-Stage-2 reports, etc.).

    Pure Python, non-raising: the scenario pipeline's composition path already
    has an LLM-based audit that *can* catch this, but that check is not a
    hard gate and misses under truncation. This gives it a deterministic floor.
    """
    allowed: Set[str] = {s.source_id for s in pack.sources}

    cmap = report.get("citation_map")
    if isinstance(cmap, dict):
        structured = cmap.get("all_cited_source_ids")
        if isinstance(structured, (list, tuple)):
            return sorted({sid for sid in structured if sid not in allowed})

    cited: Set[str] = set()
    for text in _iter_report_text_fields(report):
        cited.update(_REPORT_SOURCE_ID_RE.findall(text))
    return sorted(cited - allowed)
