"""
LLM Extraction Layer — Phase 3
Reads document chunks and extracts structured policy statements.
Three extractors: rule-based pre-filter, OpenAI GPT, Anthropic Claude.
"""

import hashlib
import json
import logging
import re
from abc import ABC, abstractmethod
from typing import Dict, Any, List

from models.schemas import PolicyStatement, TextChunk
from utils.registry import registry

logger = logging.getLogger(__name__)


# ─── Extraction prompt sent to every LLM ─────────────────────────────

EXTRACTION_PROMPT = """You are a policy analysis expert. Extract ALL policy statements from the text below.

For each statement, return a JSON object:
- "subject": Who the policy applies to
- "modality": shall/should/may/must/prohibit/recommend
- "action": What is prescribed or prohibited
- "conditions": Under what conditions (or "none")
- "exceptions": Any exceptions (or "none")
- "jurisdiction_scope": eez/international_waters/airspace/territorial_sea/continental_shelf/unspecified
- "evidence_quote": Exact quote from the text
- "confidence_score": 0.0-1.0

Return a JSON array. If no policy statements, return [].

TEXT:
{text}

SECTION: {section}
PAGE: {page}"""


# ─── Base class ───────────────────────────────────────────────────────

class BaseExtractor(ABC):
    @abstractmethod
    def extract(self, chunk: TextChunk) -> List[PolicyStatement]:
        pass


# ─── 1. Rule-based extractor (pre-filter) ────────────────────────────

_MODAL_RE = re.compile(
    r'\b(shall|must|should|may not|prohibit[s]?|require[s]?|mandate[s]?|obligat)\b',
    re.IGNORECASE,
)


@registry.register("extractor", "rule_based")
class RuleBasedExtractor(BaseExtractor):
    """
    No LLM needed — pure regex pattern matching.
    Acts as a cheap pre-filter to identify chunks containing policy language.
    """

    def extract(self, chunk: TextChunk) -> List[PolicyStatement]:
        results: List[PolicyStatement] = []
        text = chunk.text
        for match in _MODAL_RE.finditer(text):
            modal = match.group(0).lower()
            start = match.start()
            end = match.end()

            # Extract surrounding sentence
            sent_start = text.rfind(".", 0, start)
            sent_start = sent_start + 1 if sent_start != -1 else 0
            sent_end = text.find(".", end)
            sent_end = sent_end + 1 if sent_end != -1 else len(text)
            sentence = text[sent_start:sent_end].strip()

            # Subject: text before the modal within the sentence
            before_modal = text[sent_start:start].strip()
            subject = before_modal if before_modal else "Unknown"

            # Action: text after the modal within the sentence
            after_modal = text[end:sent_end].strip().rstrip(".")
            action = after_modal if after_modal else ""

            ps = PolicyStatement(
                doc_id=chunk.doc_id,
                chunk_id=chunk.chunk_id,
                subject=subject,
                modality=modal,
                action=action,
                conditions="none",
                exceptions="none",
                jurisdiction_scope="unspecified",
                evidence_quote=sentence,
                page_section_link="",
                country="",
                department="",
                agency="",
                policy_type="",
                binding_level="",
                enforcement_mechanism="",
                confidence_score=0.5,
            )
            results.append(ps)
        return results


# ─── 2. OpenAI LLM extractor ─────────────────────────────────────────

@registry.register("extractor", "llm_openai")
class OpenAILLMExtractor(BaseExtractor):
    """Extract policy statements via OpenAI chat completions."""

    def __init__(self, api_key=None, model: str = "gpt-4o-mini"):
        self.model = model
        self.api_key = api_key
        self._client = None  # lazy initialization
        self.tokens_used: Dict[str, int] = {"input": 0, "output": 0}

    @property
    def client(self):
        if self._client is None:
            try:
                from openai import OpenAI
                self._client = OpenAI(api_key=self.api_key, timeout=60.0) if self.api_key else OpenAI(timeout=60.0)
            except ImportError:
                raise ImportError("Install openai: pip install openai")
        return self._client

    def extract(self, chunk: TextChunk) -> List[PolicyStatement]:
        prompt = EXTRACTION_PROMPT.format(
            text=chunk.text,
            section=chunk.section_title or "Unknown",
            page=chunk.page_number or "Unknown",
        )
        try:
            response = self.client.chat.completions.create(
                model=self.model,
                temperature=0.0,
                max_tokens=2048,
                messages=[
                    {"role": "system", "content": "You are a policy analysis expert. Return only valid JSON."},
                    {"role": "user", "content": prompt},
                ],
            )
            text = response.choices[0].message.content
            self.tokens_used["input"] += response.usage.prompt_tokens
            self.tokens_used["output"] += response.usage.completion_tokens
            return self._parse_response(text, chunk)
        except Exception as e:
            logger.error(f"OpenAI extraction failed: {e}")
            return []

    def _parse_response(self, text: str, chunk: TextChunk) -> List[PolicyStatement]:
        """Parse LLM JSON response into PolicyStatement objects."""
        text = text.strip()
        # Strip markdown fences if present
        if text.startswith("```"):
            text = text.split("\n", 1)[-1]  # remove first line
            text = text.rsplit("```", 1)[0]  # remove closing fence
        try:
            data = json.loads(text)
            if not isinstance(data, list):
                data = [data]
        except json.JSONDecodeError:
            logger.warning("Failed to parse extraction JSON")
            return []

        results: List[PolicyStatement] = []
        for item in data:
            if not isinstance(item, dict):
                continue
            ps = PolicyStatement(
                doc_id=chunk.doc_id,
                chunk_id=chunk.chunk_id,
                subject=item.get("subject", ""),
                modality=item.get("modality", ""),
                action=item.get("action", ""),
                conditions=item.get("conditions", ""),
                exceptions=item.get("exceptions", ""),
                jurisdiction_scope=item.get("jurisdiction_scope", ""),
                evidence_quote=item.get("evidence_quote", ""),
                page_section_link="",
                country="",
                department="",
                agency="",
                policy_type="",
                binding_level="",
                enforcement_mechanism="",
                confidence_score=float(item.get("confidence_score", 0.0)),
            )
            results.append(ps)
        return results


# ─── 3. Anthropic Haiku LLM extractor (with cache) ───────────────────

@registry.register("extractor", "llm_haiku")
class HaikuLLMExtractor(BaseExtractor):
    """Extract policy statements via Anthropic Claude."""

    def __init__(self, api_key=None, model: str = "claude-haiku-4-5-20251001"):
        self.model = model
        self.api_key = api_key
        self._client = None  # lazy initialization
        self.tokens_used: Dict[str, int] = {"input": 0, "output": 0}
        self._cache: Dict[str, List[PolicyStatement]] = {}

    @property
    def client(self):
        if self._client is None:
            try:
                from anthropic import Anthropic
                self._client = Anthropic(api_key=self.api_key, timeout=60.0) if self.api_key else Anthropic(timeout=60.0)
            except ImportError:
                raise ImportError("Install anthropic: pip install anthropic")
        return self._client

    def extract(self, chunk: TextChunk) -> List[PolicyStatement]:
        # Check cache first
        cache_key = hashlib.sha256(chunk.text.encode()).hexdigest()
        if cache_key in self._cache:
            logger.debug("Cache hit for chunk %s", chunk.chunk_id)
            return self._cache[cache_key]

        prompt = EXTRACTION_PROMPT.format(
            text=chunk.text,
            section=chunk.section_title or "Unknown",
            page=chunk.page_number or "Unknown",
        )
        try:
            message = self.client.messages.create(
                model=self.model,
                max_tokens=2048,
                temperature=0.0,
                messages=[{"role": "user", "content": prompt}],
                system="You are a policy analysis expert. Return only valid JSON.",
            )
            text = message.content[0].text
            self.tokens_used["input"] += message.usage.input_tokens
            self.tokens_used["output"] += message.usage.output_tokens
            results = self._parse_response(text, chunk)
            # Store in cache
            self._cache[cache_key] = results
            return results
        except Exception as e:
            logger.error(f"Haiku extraction failed: {e}")
            return []

    def _parse_response(self, text: str, chunk: TextChunk) -> List[PolicyStatement]:
        """Parse LLM JSON response into PolicyStatement objects."""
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
            logger.warning("Failed to parse Haiku extraction JSON")
            return []

        results: List[PolicyStatement] = []
        for item in data:
            if not isinstance(item, dict):
                continue
            ps = PolicyStatement(
                doc_id=chunk.doc_id,
                chunk_id=chunk.chunk_id,
                subject=item.get("subject", ""),
                modality=item.get("modality", ""),
                action=item.get("action", ""),
                conditions=item.get("conditions", ""),
                exceptions=item.get("exceptions", ""),
                jurisdiction_scope=item.get("jurisdiction_scope", ""),
                evidence_quote=item.get("evidence_quote", ""),
                page_section_link="",
                country="",
                department="",
                agency="",
                policy_type="",
                binding_level="",
                enforcement_mechanism="",
                confidence_score=float(item.get("confidence_score", 0.0)),
            )
            results.append(ps)
        return results


# ─── ExtractionPipeline — orchestrator ────────────────────────────────

class ExtractionPipeline:
    """
    Two-stage extraction:
      1. Rule-based pre-filter (free, fast) — skip chunks with no policy language
      2. LLM extraction (GPT-4o-mini) — only on promising chunks
    """

    def __init__(self, config, llm_client=None):
        self.config = config
        self.use_prefilter = config.use_rule_based_prefilter
        self.rule_extractor = RuleBasedExtractor()

        # LLM extractor based on config
        if config.llm_provider == "anthropic":
            self.llm_extractor = HaikuLLMExtractor(model=config.llm_model)
        elif config.llm_provider == "openai":
            self.llm_extractor = OpenAILLMExtractor(model=config.llm_model)
        else:
            self.llm_extractor = None
            logger.warning(f"No LLM extractor for provider '{config.llm_provider}'. Using rule-based only.")

        self.stats: Dict[str, int] = {
            "total_chunks": 0,
            "prefilter_passed": 0,
            "prefilter_skipped": 0,
            "llm_calls": 0,
            "statements_extracted": 0,
        }

    def extract_from_chunks(self, chunks: List[TextChunk]) -> List[PolicyStatement]:
        """Process all chunks through the extraction pipeline."""
        all_statements: List[PolicyStatement] = []
        for chunk in chunks:
            self.stats["total_chunks"] += 1

            # Step 1: Rule-based pre-filter
            rule_results: List[PolicyStatement] = []
            if self.use_prefilter:
                rule_results = self.rule_extractor.extract(chunk)
                if not rule_results:
                    self.stats["prefilter_skipped"] += 1
                    continue  # no policy language detected, skip LLM
                self.stats["prefilter_passed"] += 1

            # Step 2: LLM extraction on promising chunks
            if self.llm_extractor:
                try:
                    self.stats["llm_calls"] += 1
                    llm_results = self.llm_extractor.extract(chunk)
                    all_statements.extend(llm_results)
                except Exception as e:
                    logger.error(f"LLM extraction failed for chunk {chunk.chunk_id}: {e}")
                    # Fall back to rule-based results
                    if self.use_prefilter:
                        all_statements.extend(rule_results)
            else:
                # No LLM available, use rule-based results
                if self.use_prefilter:
                    all_statements.extend(rule_results)

        self.stats["statements_extracted"] = len(all_statements)
        return all_statements

    def get_stats(self) -> dict:
        return self.stats.copy()

    def reset_stats(self):
        for key in self.stats:
            self.stats[key] = 0
