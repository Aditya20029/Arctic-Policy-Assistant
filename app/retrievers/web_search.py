"""
Web search router — wraps the Exa.ai provider behind a stable public interface.

All callers import `web_evidence` and `get_web_api_key` from here instead
of importing exa_web directly.

Every call is timed and logged for diagnostics.
"""
import logging
import time

from app.config import EXA_API_KEY
from app.evidence import EvidencePack
from app.text_utils import safe_truncate

log = logging.getLogger(__name__)


def get_web_api_key() -> str:
    """Return the Exa API key."""
    return EXA_API_KEY


def get_provider_name() -> str:
    """Return the name of the web search provider."""
    return "exa"


async def web_evidence(
    question: str,
    allowed_domains: list[str],
    api_key: str,
    max_results: int | None = None,
    fetch_top_n: int = 6,
    search_depth: str = "advanced",
    chunks_per_source: int = 4,
    **kwargs,
) -> EvidencePack:
    """
    Unified web evidence function — delegates to Exa.ai.

    Accepts legacy params (search_depth) for backward compatibility
    and translates them to Exa-style params (search_type).
    """
    t0 = time.time()
    error_str = None

    # Map legacy search_depth to Exa search_type
    _DEPTH_TO_TYPE = {"advanced": "auto", "basic": "fast"}
    search_type = kwargs.get("search_type") or _DEPTH_TO_TYPE.get(search_depth, "auto")

    try:
        from app.retrievers.exa_web import exa_web_evidence
        from app.config import EXA_MAX_RESULTS

        pack = await exa_web_evidence(
            question=question,
            allowed_domains=allowed_domains,
            api_key=api_key,
            max_results=max_results or EXA_MAX_RESULTS,
            fetch_top_n=fetch_top_n,
            search_type=search_type,
            chunks_per_source=chunks_per_source,
        )
        return pack

    except Exception as e:
        error_str = f"{type(e).__name__}: {e}"
        raise

    finally:
        elapsed = time.time() - t0
        parts = [
            "provider=exa",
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
