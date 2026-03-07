"""
Item 30: Paragraph-Level Quotes

Extracts direct paragraph-level quotes from evidence chunks for use in
the report. Ensures quotes are verbatim and properly attributed.

Item 31: Document Type Classifier

Enhanced document type classification using title patterns, domain cues,
and structural analysis. More granular than the existing doc_type field.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field

log = logging.getLogger(__name__)


# ── Item 30: Paragraph-Level Quotes ──


@dataclass
class ParagraphQuote:
    """A verbatim paragraph-level quote from a source."""

    source_id: str
    chunk_id: str
    quote_text: str
    context_before: str = ""  # Preceding sentence for context
    context_after: str = ""  # Following sentence
    page_number: int | None = None
    section_path: str = ""  # e.g., "Article 234 / Paragraph 1"
    relevance_score: float = 0.0
    country_context: str = ""  # Which country this quote is about

    def to_dict(self) -> dict:
        return {
            "source_id": self.source_id,
            "chunk_id": self.chunk_id,
            "quote_text": self.quote_text,
            "context_before": self.context_before,
            "context_after": self.context_after,
            "page_number": self.page_number,
            "section_path": self.section_path,
            "relevance_score": round(self.relevance_score, 3),
            "country_context": self.country_context,
        }


def _split_into_paragraphs(text: str) -> list[str]:
    """Split text into paragraphs (double newline or significant whitespace)."""
    # Split on double newlines
    paragraphs = re.split(r"\n\s*\n", text)
    # Filter out very short fragments
    return [p.strip() for p in paragraphs if len(p.strip()) >= 50]


def _sentence_context(text: str, start: int, end: int) -> tuple[str, str]:
    """Extract the sentence before and after a span."""
    # Find sentence ending before start
    before_text = text[:start]
    before_sentences = re.split(r"[.!?]\s+", before_text)
    context_before = before_sentences[-1].strip() if before_sentences else ""

    # Find sentence starting after end
    after_text = text[end:]
    after_sentences = re.split(r"[.!?]\s+", after_text, maxsplit=1)
    context_after = after_sentences[0].strip() if after_sentences else ""

    return context_before[-200:], context_after[:200]


def extract_paragraph_quotes(
    evidence_chunks: list[dict],
    query_keywords: list[str],
    max_quotes: int = 10,
    min_paragraph_length: int = 80,
    max_paragraph_length: int = 500,
) -> list[ParagraphQuote]:
    """Extract the most relevant paragraph-level quotes from evidence.

    Args:
        evidence_chunks: List of evidence chunk dicts with text, source_id, etc.
        query_keywords: Keywords from the query for relevance scoring.
        max_quotes: Maximum number of quotes to return.
        min_paragraph_length: Minimum paragraph length to consider.
        max_paragraph_length: Maximum paragraph length to extract.

    Returns:
        List of ParagraphQuote objects sorted by relevance.
    """
    candidates: list[ParagraphQuote] = []
    query_kw_lower = [kw.lower() for kw in query_keywords if kw]

    for chunk in evidence_chunks:
        text = chunk.get("text", "")
        source_id = chunk.get("source_id", "")
        chunk_id = chunk.get("chunk_id", "")
        section_path = chunk.get("section_path", "")
        page = chunk.get("page_number")
        pub_country = chunk.get("publisher_country", "")

        paragraphs = _split_into_paragraphs(text)

        for para in paragraphs:
            if len(para) < min_paragraph_length or len(para) > max_paragraph_length:
                continue

            # Score relevance by keyword overlap
            para_lower = para.lower()
            hits = sum(1 for kw in query_kw_lower if kw in para_lower)
            if hits == 0:
                continue

            relevance = hits / max(1, len(query_kw_lower))

            # Boost for official sources
            evidence_class = chunk.get("evidence_class", "secondary")
            if evidence_class == "primary":
                relevance *= 1.3

            # Find context
            start_idx = text.find(para)
            if start_idx >= 0:
                ctx_before, ctx_after = _sentence_context(text, start_idx, start_idx + len(para))
            else:
                ctx_before, ctx_after = "", ""

            candidates.append(
                ParagraphQuote(
                    source_id=source_id,
                    chunk_id=chunk_id,
                    quote_text=para,
                    context_before=ctx_before,
                    context_after=ctx_after,
                    page_number=page,
                    section_path=section_path,
                    relevance_score=relevance,
                    country_context=pub_country,
                )
            )

    # Sort by relevance and deduplicate
    candidates.sort(key=lambda q: q.relevance_score, reverse=True)

    # Deduplicate: no two quotes from the same source within 80% text similarity
    selected = []
    selected_texts = set()
    for cand in candidates:
        # Simple dedup: first 100 chars
        key = cand.quote_text[:100].lower()
        if key not in selected_texts:
            selected.append(cand)
            selected_texts.add(key)
            if len(selected) >= max_quotes:
                break

    return selected


# ── Item 31: Document Type Classifier ──

# Enhanced document type taxonomy (more granular than existing doc_type)
DOCUMENT_TYPES = {
    # Legal instruments
    "treaty_text": "International treaty or convention text",
    "statute_regulation": "Domestic statute, regulation, or executive order",
    "court_decision": "Court ruling, advisory opinion, or arbitral award",
    "legal_commentary": "Legal analysis or commentary on instruments",
    # Official policy
    "official_policy_strategy": "Published government strategy or policy document",
    "doctrine_manual": "Military doctrine, operational manual, or standing order",
    "guidance_memo": "Government guidance, memo, or circular",
    "official_statement": "Official government statement, speech, or press release",
    "parliamentary_record": "Parliamentary debate record, committee report, or testimony",
    # Analytical
    "academic_article": "Peer-reviewed academic journal article",
    "think_tank_report": "Think tank or research institute report",
    "commissioned_study": "Government-commissioned study or report",
    # Media
    "news_article": "News article from a media outlet",
    "opinion_editorial": "Opinion piece, editorial, or commentary",
    "investigative_report": "In-depth investigative journalism",
    # Data / Reference
    "statistical_data": "Statistical dataset, census, or survey data",
    "map_geographic": "Map, chart, or geographic data",
    "reference_material": "Encyclopedia, handbook, or reference guide",
    # Other
    "web_other": "General web content",
    "unknown": "Document type could not be determined",
}

# Enhanced classification patterns (beyond existing _classify_doc_type)
_DOC_TYPE_PATTERNS: list[tuple[str, list[str]]] = [
    # Legal instruments
    ("treaty_text", ["treaty", "convention", "protocol", "charter", "accord"]),
    ("statute_regulation", ["statute", "regulation", "executive order", "decree", "law no.", "act of"]),
    ("court_decision", ["judgment", "ruling", "advisory opinion", "arbitral", "tribunal", "icj", "itlos"]),
    ("legal_commentary", ["legal analysis", "legal commentary", "commentary on", "interpretation of"]),
    # Official policy
    (
        "official_policy_strategy",
        ["strategy", "strategic", "white paper", "policy framework", "roadmap", "action plan"],
    ),
    ("doctrine_manual", ["doctrine", "manual", "field manual", "standing order", "operational guide"]),
    ("guidance_memo", ["guidance", "memorandum", "circular", "directive", "instruction"]),
    ("official_statement", ["statement", "speech", "remarks", "press release", "communique", "declaration"]),
    ("parliamentary_record", ["hearing", "testimony", "committee report", "parliamentary", "session"]),
    # Analytical
    ("academic_article", ["journal", "peer-reviewed", "vol.", "doi:", "issn"]),
    ("think_tank_report", ["report", "brief", "analysis", "assessment", "working paper"]),
    ("commissioned_study", ["commissioned", "study for", "prepared for", "contract"]),
    # Media
    ("opinion_editorial", ["opinion", "editorial", "op-ed", "commentary", "perspective"]),
    ("investigative_report", ["investigation", "investigative", "exposé", "special report"]),
    ("news_article", ["news", "breaking", "exclusive", "update", "latest"]),
    # Data
    ("statistical_data", ["dataset", "statistics", "census", "survey", "indicator"]),
    ("map_geographic", ["map", "chart", "atlas", "geographic"]),
]


def classify_document_type(
    title: str,
    url: str = "",
    text_sample: str = "",
    existing_doc_type: str = "",
) -> str:
    """Classify document type using enhanced pattern matching.

    More granular than the existing doc_type field.

    Args:
        title: Document title.
        url: Source URL.
        text_sample: First ~500 chars of the document.
        existing_doc_type: Existing doc_type from backfill (used as fallback).

    Returns:
        Document type string from DOCUMENT_TYPES keys.
    """
    searchable = f"{title} {text_sample}".lower()

    # Score each type
    best_type = "unknown"
    best_score = 0

    for doc_type, keywords in _DOC_TYPE_PATTERNS:
        score = sum(1 for kw in keywords if kw in searchable)
        # Bonus for title matches (more reliable than body text)
        title_score = sum(2 for kw in keywords if kw in title.lower())
        total = score + title_score

        if total > best_score:
            best_score = total
            best_type = doc_type

    # If no strong match, fall back to existing doc_type if available
    if best_score < 2 and existing_doc_type:
        return existing_doc_type

    return best_type if best_score >= 1 else (existing_doc_type or "unknown")
