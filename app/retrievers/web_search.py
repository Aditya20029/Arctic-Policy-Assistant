"""
Web search router — dispatches to Exa.ai or Tavily based on WEB_SEARCH_PROVIDER config.

All callers import `web_evidence` and `get_web_api_key` from here instead
of importing providers directly. Provider selection is transparent to callers.

Every call is timed and logged for diagnostics.
"""
import logging
import time

from app.config import WEB_SEARCH_PROVIDER, EXA_API_KEY, TAVILY_API_KEY
from app.evidence import EvidencePack
from app.text_utils import safe_truncate

log = logging.getLogger(__name__)


def get_web_api_key() -> str:
    """Return the API key for the active web search provider."""
    if WEB_SEARCH_PROVIDER == "exa":
        return EXA_API_KEY
    return TAVILY_API_KEY


def get_provider_name() -> str:
    """Return the name of the active web search provider."""
    return WEB_SEARCH_PROVIDER


async def web_evidence(
    question: str,
    allowed_domains: list[str],
    api_key: str,
    max_results: int | None = None,
    fetch_top_n: int = 8,
    keep_top_n: int | None = None,
    search_depth: str = "advanced",
    chunks_per_source: int = 4,
    include_domains: list[str] | None = None,
    enable_highlights: bool = False,
    **kwargs,
) -> EvidencePack:
    """
    Unified web evidence function — delegates to the configured provider.

    Accepts params for both providers and translates as needed.
    """
    t0 = time.time()
    error_str = None
    provider = WEB_SEARCH_PROVIDER

    try:
        if provider == "exa":
            from app.retrievers.exa_web import exa_web_evidence
            from app.config import EXA_MAX_RESULTS

            # Map legacy search_depth to Exa search_type
            _DEPTH_TO_TYPE = {"advanced": "auto", "basic": "fast"}
            search_type = kwargs.get("search_type") or _DEPTH_TO_TYPE.get(search_depth, "auto")

            # Backward compat: keep_top_n takes precedence over fetch_top_n
            effective_top_n = keep_top_n if keep_top_n is not None else fetch_top_n

            pack = await exa_web_evidence(
                question=question,
                allowed_domains=allowed_domains,
                api_key=api_key,
                max_results=max_results or EXA_MAX_RESULTS,
                keep_top_n=effective_top_n,
                search_type=search_type,
                chunks_per_source=chunks_per_source,
                include_domains=include_domains,
                enable_highlights=enable_highlights,
            )
        else:
            from app.retrievers.tavily_web import tavily_web_evidence
            from app.config import TAVILY_MAX_RESULTS

            pack = await tavily_web_evidence(
                question=question,
                allowed_domains=allowed_domains,
                api_key=api_key,
                max_results=max_results or TAVILY_MAX_RESULTS,
                fetch_top_n=fetch_top_n,
                search_depth=search_depth,
                chunks_per_source=chunks_per_source,
            )

        return pack

    except Exception as e:
        error_str = f"{type(e).__name__}: {e}"
        raise

    finally:
        elapsed = time.time() - t0
        parts = [
            f"provider={provider}",
            f'query="{safe_truncate(question, 80)}"',
            f"latency={elapsed:.2f}s",
        ]
        if error_str:
            parts.append(f"error={error_str}")
        else:
            try:
                parts.append(f"sources={len(pack.sources)}")
                parts.append(f"chunks={len(pack.chunks)}")
            except Exception:
                pass

        log.info("[WEB] %s", " ".join(parts))
