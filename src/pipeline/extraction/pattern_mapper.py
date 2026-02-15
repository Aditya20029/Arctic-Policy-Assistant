"""
Historical Precedent Extraction — Phase 3
Extracts historical events, incidents, and disputes from document chunks
using LLM analysis with a pre-filter for efficiency.
"""

import json
import logging
import re
from typing import Dict, Any, List, Optional

from models.schemas import HistoricalPrecedent, TextChunk

logger = logging.getLogger(__name__)


# ─── Precedent extraction prompt ──────────────────────────────────────

PRECEDENT_PROMPT = """You are an Arctic policy historian. Extract ALL historical events, incidents, disputes, or precedents from the text below.

For each precedent, return a JSON object:
- "title": Short descriptive title
- "year": Year it occurred (integer, or 0 if unknown)
- "actor_country": Primary country involved
- "affected_countries": List of other countries affected
- "action_taken": What happened
- "outcome": How it was resolved
- "resolution_mechanism": bilateral/court/diplomatic/military/sanctions/none
- "summary": 2-3 sentence summary

Return a JSON array. If no precedents found, return [].

TEXT:
{text}"""


# ─── Event keywords for pre-filter ───────────────────────────────────

_EVENT_KEYWORDS = [
    "incident", "dispute", "crisis", "agreement", "treaty",
    "conflict", "resolution", "court", "tribunal", "precedent",
    "negotiation", "bilateral", "escalat",
]

_YEAR_RE = re.compile(r'\b(19|20)\d{2}\b')


# ─── PatternMapper ───────────────────────────────────────────────────

class PatternMapper:
    """Extract historical precedents from document chunks via LLM."""

    def __init__(self, config=None, llm_client=None):
        self.model = config.pattern_extraction_model if config else "gpt-4o-mini"
        self._client = llm_client
        self._openai_client = None  # lazy
        self.tokens_used: Dict[str, int] = {"input": 0, "output": 0}

    # ── Public API ────────────────────────────────────────────────────

    def extract(self, chunks: List[TextChunk]) -> List[HistoricalPrecedent]:
        """Extract precedents from a list of text chunks."""
        all_precedents: List[HistoricalPrecedent] = []
        for chunk in chunks:
            # Pre-filter: check for year patterns or event keywords
            if not self._has_precedent_signals(chunk.text):
                continue
            precedents = self._extract_from_chunk(chunk)
            all_precedents.extend(precedents)
        return all_precedents

    # ── Pre-filter ────────────────────────────────────────────────────

    def _has_precedent_signals(self, text: str) -> bool:
        """Quick check for historical content: years, event keywords."""
        # Check for 4-digit years in range 1900-2030
        if _YEAR_RE.search(text):
            return True
        # Check for event keywords
        text_lower = text.lower()
        return any(kw in text_lower for kw in _EVENT_KEYWORDS)

    # ── LLM client (lazy) ────────────────────────────────────────────

    @property
    def client(self):
        """Lazy-initialize OpenAI client."""
        if self._client is not None:
            return self._client
        if self._openai_client is None:
            try:
                from openai import OpenAI
                self._openai_client = OpenAI(timeout=60.0)
            except ImportError:
                raise ImportError("Install openai: pip install openai")
        return self._openai_client

    # ── Per-chunk extraction ──────────────────────────────────────────

    def _extract_from_chunk(self, chunk: TextChunk) -> List[HistoricalPrecedent]:
        """Call LLM to extract precedents from a single chunk."""
        prompt = PRECEDENT_PROMPT.format(text=chunk.text)
        try:
            response = self.client.chat.completions.create(
                model=self.model,
                temperature=0.0,
                max_tokens=2048,
                messages=[
                    {"role": "system", "content": "You are an Arctic policy historian. Return only valid JSON."},
                    {"role": "user", "content": prompt},
                ],
            )
            text = response.choices[0].message.content
            self.tokens_used["input"] += response.usage.prompt_tokens
            self.tokens_used["output"] += response.usage.completion_tokens
            return self._parse_response(text)
        except Exception as e:
            if "429" in str(e) or "quota" in str(e).lower() or "rate" in str(e).lower():
                logger.warning("Precedent extraction quota exhausted, skipping remaining chunks: %s", e)
                self._client = None  # Clear client so future calls fail fast
                self._openai_client = None
            else:
                logger.error("Precedent extraction failed: %s (%s)", e, type(e).__name__)
            return []

    # ── JSON parsing ──────────────────────────────────────────────────

    def _parse_response(self, text: str) -> List[HistoricalPrecedent]:
        """Parse LLM JSON response into HistoricalPrecedent objects."""
        text = text.strip()
        # Strip markdown fences if present
        if text.startswith("```"):
            text = text.split("\n", 1)[-1]
            text = text.rsplit("```", 1)[0]
        try:
            data = json.loads(text)
            if not isinstance(data, list):
                data = [data]
        except json.JSONDecodeError:
            logger.warning("Failed to parse precedent extraction JSON")
            return []

        results: List[HistoricalPrecedent] = []
        for item in data:
            if not isinstance(item, dict):
                continue
            hp = HistoricalPrecedent(
                title=item.get("title", ""),
                year=int(item.get("year", 0)),
                actor_country=item.get("actor_country", ""),
                affected_countries=item.get("affected_countries", []),
                action_taken=item.get("action_taken", ""),
                outcome=item.get("outcome", ""),
                resolution_mechanism=item.get("resolution_mechanism", "none"),
                summary=item.get("summary", ""),
            )
            results.append(hp)
        return results


# ─── StubPatternMapper — for testing / no API key ────────────────────

class StubPatternMapper:
    """Always returns an empty list. Used when no API key is available or in testing."""

    def __init__(self, config=None):
        self.tokens_used: Dict[str, int] = {"input": 0, "output": 0}

    def extract(self, chunks: List[TextChunk]) -> List[HistoricalPrecedent]:
        return []

    def _has_precedent_signals(self, text: str) -> bool:
        return False
