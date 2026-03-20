import re
from typing import Set

from app.evidence import EvidencePack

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
