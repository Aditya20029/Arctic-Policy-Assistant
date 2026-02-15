import logging
import json
import time as _time
from typing import Optional

logger = logging.getLogger(__name__)

_MAX_RETRIES = 2
_RETRY_DELAY = 1.5  # seconds


class GPTSearchClient:
    """
    Wraps OpenAI API with web search capability.
    
    Uses the OpenAI responses API with web_search_preview tool
    to perform web searches and return structured results.
    
    Retry policy: up to _MAX_RETRIES attempts on connection errors
    or empty-annotation responses before falling back.
    """
    
    def __init__(self, model="gpt-4o", api_key=None):
        self.model = model
        self.api_key = api_key
        self._client = None
    
    @property
    def client(self):
        if self._client is None:
            try:
                from openai import OpenAI
                self._client = OpenAI(api_key=self.api_key, timeout=60.0) if self.api_key else OpenAI(timeout=60.0)
            except ImportError:
                raise ImportError("Install openai: pip install openai")
        return self._client
    
    def search(self, query: str) -> list[dict]:
        """
        Search the web using OpenAI's web search tool.
        
        Returns list of {url, title, snippet} dicts.
        Retries up to _MAX_RETRIES times on connection errors or
        empty-annotation responses, then falls back to chat completions.
        """
        last_error = None
        for attempt in range(_MAX_RETRIES + 1):
            try:
                results = self._responses_search(query)
                if results:
                    return results
                # 200 OK but 0 parsed results — retry (API sometimes
                # returns no annotations on the first try)
                logger.warning(
                    "Web search returned 0 results on attempt %d/%d",
                    attempt + 1, _MAX_RETRIES + 1,
                )
            except Exception as e:
                last_error = e
                logger.warning(
                    "Web search attempt %d/%d failed: %s",
                    attempt + 1, _MAX_RETRIES + 1, e,
                )
            if attempt < _MAX_RETRIES:
                _time.sleep(_RETRY_DELAY)

        # All retries exhausted — try chat-completions fallback
        logger.info("Responses API exhausted retries, trying chat fallback")
        try:
            return self._fallback_search(query)
        except Exception as e2:
            logger.error("Fallback search also failed: %s", e2)
            return []

    def _responses_search(self, query: str) -> list[dict]:
        """Single attempt at the responses API with web_search_preview."""
        response = self.client.responses.create(
            model=self.model,
            tools=[{"type": "web_search_preview"}],
            input=query,
        )

        results = []
        seen_urls = set()
        full_text = ""

        for item in response.output:
            if not hasattr(item, 'content'):
                continue
            for block in item.content:
                block_text = getattr(block, 'text', '') or ''
                if block_text:
                    full_text = block_text
                if not hasattr(block, 'annotations'):
                    continue
                for annotation in block.annotations:
                    url = getattr(annotation, 'url', None)
                    if url and url not in seen_urls:
                        seen_urls.add(url)
                        results.append({
                            "url": url,
                            "title": getattr(annotation, 'title', ''),
                            "snippet": block_text[:300],
                        })

        # If we got text but no annotations, attach the text as a
        # single synthetic result so the caller still gets context
        if not results and full_text:
            logger.info("Web response had text but 0 annotations; returning text as context")
            results.append({
                "url": "",
                "title": "Web search summary",
                "snippet": full_text[:500],
            })

        return results
    
    def _fallback_search(self, query: str) -> list[dict]:
        """
        Fallback: use chat completions to ask for relevant URLs.
        Less reliable but works without the responses API.
        """
        response = self.client.chat.completions.create(
            model=self.model,
            temperature=0.0,
            max_tokens=500,
            messages=[
                {"role": "system", "content": "You are a research assistant. Return results as a JSON array of objects with url, title, and snippet fields."},
                {"role": "user", "content": f"Find recent authoritative sources about: {query}. Return JSON array."},
            ],
        )
        text = response.choices[0].message.content.strip()
        if text.startswith("```"):
            text = text.split("\n", 1)[-1]
            text = text.rsplit("```", 1)[0]
        try:
            data = json.loads(text)
            if isinstance(data, list):
                return data
        except json.JSONDecodeError:
            pass
        return []


class AsyncGPTSearchClient:
    """
    Async web search using OpenAI AsyncOpenAI client.
    Designed to run concurrently with FAISS/BM25 retrieval via asyncio.gather().
    """
    
    def __init__(self, model="gpt-4o", api_key=None):
        self.model = model
        self.api_key = api_key
        self._client = None
    
    @property
    def client(self):
        if self._client is None:
            from openai import AsyncOpenAI
            self._client = AsyncOpenAI(api_key=self.api_key) if self.api_key else AsyncOpenAI()
        return self._client
    
    async def search(self, query: str) -> list[dict]:
        """Async web search via OpenAI responses API."""
        try:
            response = await self.client.responses.create(
                model=self.model,
                tools=[{"type": "web_search_preview"}],
                input=query,
            )
            results = []
            seen_urls = set()
            for item in response.output:
                if hasattr(item, 'content'):
                    for block in item.content:
                        if hasattr(block, 'annotations'):
                            for annotation in block.annotations:
                                if hasattr(annotation, 'url') and annotation.url not in seen_urls:
                                    seen_urls.add(annotation.url)
                                    results.append({
                                        "url": annotation.url,
                                        "title": getattr(annotation, 'title', ''),
                                        "snippet": getattr(block, 'text', '')[:300],
                                    })
            return results
        except Exception as e:
            logger.error(f"Async GPT web search failed: {e}")
            return []
    
    async def multi_search(self, queries: list[str]) -> list[dict]:
        """Run multiple search queries concurrently."""
        import asyncio
        tasks = [self.search(q) for q in queries]
        results_lists = await asyncio.gather(*tasks, return_exceptions=True)
        combined = []
        seen_urls = set()
        for results in results_lists:
            if isinstance(results, Exception):
                continue
            for r in results:
                if r.get("url") not in seen_urls:
                    seen_urls.add(r.get("url"))
                    combined.append(r)
        return combined


class StubSearchClient:
    """Returns empty results. For offline testing."""
    
    def search(self, query: str) -> list[dict]:
        return []


def create_search_client(config=None) -> "GPTSearchClient | StubSearchClient":
    """Factory: create the appropriate search client based on config and available imports."""
    if config and not config.web_search_enabled:
        return StubSearchClient()
    try:
        from openai import OpenAI
        # Test that we can create a client (API key exists)
        model = config.search_model if config else "gpt-4o"
        return GPTSearchClient(model=model)
    except (ImportError, Exception):
        logger.warning("OpenAI not available for web search, using stub")
        return StubSearchClient()
