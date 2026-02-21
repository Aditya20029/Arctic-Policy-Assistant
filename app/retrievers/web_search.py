"""
Web search router — dispatches to Tavily or Exa based on WEB_SEARCH_PROVIDER config.

All callers import `web_evidence` and `get_web_api_key` from here instead
of importing provider-specific modules directly.  Switching providers is a
one-line .env change:  WEB_SEARCH_PROVIDER=exa  (or "tavily", the default).

Every call is timed and logged for comparison.
"""
import logging
import time

from app.config import WEB_SEARCH_PROVIDER, TAVILY_API_KEY, EXA_API_KEY
from app.evidence import EvidencePack
from app.text_utils import safe_truncate

log = logging.getLogger(__name__)


def get_web_api_key() -> str:
    """Return the API key for the currently selected web search provider."""
    if WEB_SEARCH_PROVIDER == "exa":
        if not EXA_API_KEY:
            raise RuntimeError("WEB_SEARCH_PROVIDER=exa but EXA_API_KEY is not set")
        return EXA_API_KEY
    else:
        if not TAVILY_API_KEY:
            raise RuntimeError("WEB_SEARCH_PROVIDER=tavily but TAVILY_API_KEY is not set")
        return TAVILY_API_KEY


def get_provider_name() -> str:
    """Return the name of the currently configured provider."""
    return WEB_SEARCH_PROVIDER


# ── Parameter mapping ──
# Tavily uses search_depth="advanced"|"basic"
# Exa uses search_type="auto"|"keyword"
_DEPTH_TO_TYPE = {
    "advanced": "auto",
    "basic": "keyword",
}


async def web_evidence(
    question: str,
    allowed_domains: list[str],
    api_key: str,
    max_results: int | None = None,
    fetch_top_n: int = 6,
    search_depth: str = "advanced",
    chunks_per_source: int = 4,
    extract_depth: str = "advanced",
    **kwargs,
) -> EvidencePack:
    """
    Unified web evidence function — routes to the active provider.

    Accepts BOTH Tavily-style params (search_depth, extract_depth) and
    Exa-style params (search_type).  The router translates as needed.
    """
    t0 = time.time()
    provider = WEB_SEARCH_PROVIDER
    error_str = None

    try:
        if provider == "exa":
            from app.retrievers.exa_web import exa_web_evidence
            from app.config import EXA_MAX_RESULTS

            # Translate Tavily params → Exa params
            search_type = kwargs.get("search_type") or _DEPTH_TO_TYPE.get(search_depth, "auto")
            pack = await exa_web_evidence(
                question=question,
                allowed_domains=allowed_domains,
                api_key=api_key,
                max_results=max_results or EXA_MAX_RESULTS,
                fetch_top_n=fetch_top_n,
                search_type=search_type,
                chunks_per_source=chunks_per_source,
            )
        else:
            try:
                from app.retrievers.tavily_web import tavily_web_evidence
            except (ImportError, ModuleNotFoundError):
                raise RuntimeError(
                    "WEB_SEARCH_PROVIDER=tavily but tavily-python is not installed. "
                    "Install it with: pip install tavily-python  — or switch to exa."
                )
            from app.config import TAVILY_MAX_RESULTS

            pack = await tavily_web_evidence(
                question=question,
                allowed_domains=allowed_domains,
                api_key=api_key,
                max_results=max_results or TAVILY_MAX_RESULTS,
                fetch_top_n=fetch_top_n,
                search_depth=search_depth,
                chunks_per_source=chunks_per_source,
                extract_depth=extract_depth,
            )

        return pack

    except Exception as e:
        error_str = f"{type(e).__name__}: {e}"
        raise

    finally:
        elapsed = time.time() - t0

        # Build log message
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
