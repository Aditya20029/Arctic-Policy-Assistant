"""
Web search — thin wrapper around Exa.ai provider.

All callers import `web_evidence` and `get_web_api_key` from here instead
of importing the provider directly.

Every call is timed and logged for diagnostics.
"""

import logging
import time

from app.config import EXA_API_KEY, EXA_MAX_RESULTS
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
    fetch_top_n: int = 8,
    keep_top_n: int | None = None,
    search_depth: str = "advanced",
    chunks_per_source: int = 4,
    include_domains: list[str] | None = None,
    enable_highlights: bool = False,
    country_filter: list[str] | None = None,
    recency_weight: float = 0.15,
    **kwargs,
) -> EvidencePack:
    """
    Fetch web evidence via Exa.ai.

    Timed wrapper around exa_web_evidence with diagnostics logging.
    """
    t0 = time.time()
    error_str = None

    try:
        from app.retrievers.exa_web import exa_web_evidence

        # Map legacy search_depth to Exa search_type
        _DEPTH_TO_TYPE = {"advanced": "auto", "basic": "fast"}
        search_type = kwargs.get("search_type") or _DEPTH_TO_TYPE.get(
            search_depth, "auto"
        )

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
            country_filter=country_filter,
            recency_weight=recency_weight,
            query_type=kwargs.get("query_type"),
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
        # Feed Prometheus before the log-line so the metric is recorded
        # even if the log formatting below throws.
        from app.metrics import record_retrieval

        _metric_pack = pack if not error_str else None
        record_retrieval(
            "web",
            elapsed,
            pack=_metric_pack,
            status="error" if error_str else "ok",
        )
        if error_str:
            parts.append(f"error={error_str}")
        else:
            try:
                parts.append(f"sources={len(pack.sources)}")
                parts.append(f"chunks={len(pack.chunks)}")
            except AttributeError:
                # pack is None or malformed — log-line just loses the counts.
                parts.append("sources=?")
                parts.append("chunks=?")

        log.info("[WEB] %s", " ".join(parts))
