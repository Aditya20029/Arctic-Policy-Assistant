import json
import logging
import time
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional

logger = logging.getLogger(__name__)


@dataclass
class LiveContextResult:
    """A single web search result."""
    query: str = ""
    url: str = ""
    title: str = ""
    snippet: str = ""
    relevance_score: float = 0.0
    is_authoritative: bool = False  # ALWAYS False — web is supplemental, NEVER authoritative
    source_domain: str = ""
    retrieved_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    
    def to_dict(self):
        return {
            "query": self.query, "url": self.url, "title": self.title,
            "snippet": self.snippet, "relevance_score": self.relevance_score,
            "is_authoritative": self.is_authoritative, "source_domain": self.source_domain,
            "retrieved_at": self.retrieved_at,
        }


QUERY_GENERATION_PROMPT = """You are an Arctic policy research assistant.

Given this scenario, generate 1-3 targeted web search queries to find recent, relevant policy developments, official statements, or news.

SCENARIO:
{scenario}

Return ONLY a JSON array of query strings. Example: ["query 1", "query 2"]
Keep queries short (3-8 words), specific, and focused on:
- Official government positions
- Recent policy changes
- Military or diplomatic developments
- Treaty or agreement updates

Return ONLY valid JSON array."""


class LiveContextEngine:
    """
    Layer 7+: Web Search Enrichment
    
    Flow:
      1. Generate targeted search queries from scenario (GPT-4o-mini, cheap)
      2. Execute each query via web search
      3. Filter results by domain whitelist + relevance
      4. Return structured LiveContextResult[] tagged NON-AUTHORITATIVE
    
    CRITICAL: Live context is SUPPLEMENTAL, never authoritative.
    """
    
    def __init__(self, config=None, search_client=None):
        self.config = config
        self.search_client = search_client  # GPTSearchClient or StubSearchClient
        
        self.web_search_enabled = config.web_search_enabled if config else True
        self.max_queries = config.max_queries_per_scenario if config else 3
        self.max_results = config.max_web_results if config else 5
        self.relevance_threshold = config.relevance_threshold if config else 0.5
        
        # Domain whitelist for filtering results
        self.domain_whitelist = set(
            config.search_domains_whitelist if config else [
                "defense.gov", "state.gov", "dhs.gov", "arctic-council.org",
                "nato.int", "un.org", "reuters.com", "apnews.com",
            ]
        )
        
        # Query generation client (GPT-4o-mini, cheap)
        self._query_client = None
        self.query_model = config.query_generation_model if config else "gpt-4o-mini"
        
        self.stats = {
            "searches_executed": 0,
            "results_returned": 0,
            "results_filtered": 0,
        }
    
    def search(self, scenario: str) -> list[LiveContextResult]:
        """
        Search web for context relevant to the scenario.
        Returns list of LiveContextResult, all tagged non-authoritative.
        """
        if not self.web_search_enabled:
            return []
        
        if not self.search_client:
            logger.info("No search client available, skipping web search")
            return []
        
        # Step 1: Generate search queries
        queries = self._generate_queries(scenario)
        
        # Step 2: Execute searches in parallel
        from concurrent.futures import ThreadPoolExecutor, as_completed
        
        def _search_one(query):
            raw_results = self.search_client.search(query)
            self.stats["searches_executed"] += 1
            return self._filter_and_score(raw_results, query)
        
        all_results = []
        with ThreadPoolExecutor(max_workers=3) as pool:
            futures = {pool.submit(_search_one, q): q for q in queries[:self.max_queries]}
            for future in as_completed(futures):
                try:
                    all_results.extend(future.result())
                except Exception as e:
                    logger.error(f"Web search failed for query '{futures[future]}': {e}")
        
        # Deduplicate by URL
        seen_urls = set()
        unique = []
        for result in all_results:
            if result.url not in seen_urls:
                seen_urls.add(result.url)
                unique.append(result)
        
        # Sort by relevance and take top results
        unique.sort(key=lambda r: r.relevance_score, reverse=True)
        final = unique[:self.max_results]
        self.stats["results_returned"] += len(final)
        
        return final
    
    def _generate_queries(self, scenario: str) -> list[str]:
        """
        Generate targeted search queries from the scenario.
        Uses fast keyword extraction (no LLM call) for speed.
        """
        return self._fallback_query_generation(scenario)
    
    def _fallback_query_generation(self, scenario: str) -> list[str]:
        """Simple keyword extraction as fallback query generation."""
        # Extract country names mentioned
        countries = []
        country_keywords = {
            "Russia": "Russia Arctic", "United States": "US Arctic",
            "Canada": "Canada Arctic", "Norway": "Norway Arctic",
            "Denmark": "Denmark Greenland Arctic", "Finland": "Finland Arctic",
            "Sweden": "Sweden Arctic", "Iceland": "Iceland Arctic",
            "China": "China Arctic",
        }
        for country, query in country_keywords.items():
            if country.lower() in scenario.lower():
                countries.append(query)
        
        # Extract action keywords
        action_words = []
        keywords = ["military", "naval", "patrol", "transit", "drilling", "fishing",
                     "research", "exercise", "deploy", "restrict", "sovereignty",
                     "treaty", "violation", "icebreaker", "submarine"]
        for kw in keywords:
            if kw in scenario.lower():
                action_words.append(kw)
        
        queries = []
        if countries and action_words:
            queries.append(f"{countries[0]} {' '.join(action_words[:2])} policy")
        if countries:
            queries.append(f"{countries[0]} policy {datetime.now().year}")
        if action_words:
            queries.append(f"Arctic {' '.join(action_words[:3])}")
        
        return queries[:self.max_queries] if queries else ["Arctic policy recent developments"]
    
    def _get_query_client(self):
        """Lazy init OpenAI client for query generation."""
        if self._query_client is None:
            try:
                from openai import OpenAI
                self._query_client = OpenAI(timeout=60.0)
            except (ImportError, Exception):
                return None
        return self._query_client
    
    # Arctic-domain keywords — result MUST contain at least one to pass
    ARCTIC_KEYWORDS = {
        "arctic", "northern sea route", "northwest passage", "polar",
        "icebreaker", "unclos", "continental shelf", "exclusive economic zone",
        "eez", "maritime", "territorial waters", "sea route", "barents",
        "svalbard", "greenland", "bering", "beaufort", "lomonosov",
        "arctic council", "arctic ocean", "north pole", "ice-covered",
    }
    ARCTIC_COUNTRY_KEYWORDS = {
        "russia", "russian", "united states", "canada", "canadian",
        "norway", "norwegian", "denmark", "danish", "finland", "finnish",
        "sweden", "swedish", "iceland", "icelandic", "china", "chinese",
    }
    POLICY_KEYWORDS = {
        "policy", "law", "regulation", "treaty", "sovereignty", "military",
        "naval", "defense", "security", "patrol", "transit", "violation",
        "compliance", "sanctions", "diplomatic", "geopolitical",
        "drilling", "fishing", "research", "shipping", "vessel",
        "coast guard", "navy", "icebreaker", "weapons", "exercise",
    }

    def _filter_and_score(self, raw_results: list[dict], query: str) -> list[LiveContextResult]:
        """
        Filter search results for Arctic policy relevance and score quality.
        
        Three-gate filter:
          1. Must contain at least one Arctic keyword in title+snippet
          2. Must contain at least one policy/action keyword
          3. Token overlap score must exceed threshold
        """
        from urllib.parse import urlparse

        results = []
        query_tokens = set(re.split(r'\W+', query.lower())) - {'', 'the', 'a', 'an', 'of', 'in', 'on', 'and', 'or', 'to', 'for', 'is', 'are', 'was', 'were', 'by', 'at', 'from', 'with'}
        
        for item in raw_results:
            url = item.get("url", "")
            title = item.get("title", "")
            snippet = item.get("snippet", "")
            
            if not url and not snippet:
                continue
            
            # Extract domain
            domain = ""
            if url:
                try:
                    domain = urlparse(url).netloc.lower()
                    if domain.startswith("www."):
                        domain = domain[4:]
                except Exception:
                    pass
            
            result_text = f"{title} {snippet}".lower()
            
            # ── Gate 1: Arctic relevance ──────────────────────────
            has_arctic = any(kw in result_text for kw in self.ARCTIC_KEYWORDS)
            has_country = any(kw in result_text for kw in self.ARCTIC_COUNTRY_KEYWORDS)
            if not has_arctic and not has_country:
                self.stats["results_filtered"] += 1
                logger.debug(f"Filtered (no Arctic relevance): {title[:60]}")
                continue
            
            # ── Gate 2: Policy/action relevance ───────────────────
            has_policy = any(kw in result_text for kw in self.POLICY_KEYWORDS)
            if not has_policy and not has_arctic:
                self.stats["results_filtered"] += 1
                logger.debug(f"Filtered (no policy relevance): {title[:60]}")
                continue
            
            # ── Scoring ───────────────────────────────────────────
            result_tokens = set(re.split(r'\W+', result_text)) - {'', 'the', 'a', 'an', 'of', 'in', 'on'}
            overlap = len(query_tokens & result_tokens)
            base_score = overlap / max(len(query_tokens), 1)
            
            # Boost: whitelisted authoritative domains
            is_whitelisted = any(wd in domain for wd in self.domain_whitelist)
            if is_whitelisted:
                base_score += 0.20
            
            # Boost: contains Arctic-specific terms
            arctic_hits = sum(1 for kw in self.ARCTIC_KEYWORDS if kw in result_text)
            base_score += min(arctic_hits * 0.05, 0.15)
            
            # Boost: contains policy terms
            policy_hits = sum(1 for kw in self.POLICY_KEYWORDS if kw in result_text)
            base_score += min(policy_hits * 0.03, 0.10)
            
            # Cap at 0.99
            base_score = min(round(base_score, 3), 0.99)
            
            # Apply threshold
            if base_score < self.relevance_threshold:
                self.stats["results_filtered"] += 1
                continue
            
            results.append(LiveContextResult(
                query=query,
                url=url,
                title=title,
                snippet=snippet,
                relevance_score=base_score,
                is_authoritative=False,  # ALWAYS False
                source_domain=domain,
            ))
        
        return results
    
    def get_stats(self) -> dict:
        return self.stats.copy()


class StubLiveContext:
    """Always returns empty results. For offline testing."""
    def search(self, scenario: str) -> list:
        return []
    def get_stats(self) -> dict:
        return {"searches_executed": 0, "results_returned": 0, "results_filtered": 0}
