"""
Offline / Air-Gapped Mode.

Provides configuration and runtime checks for operating without external
API connections (OpenAI, web search, etc.). In offline mode:
- LLM calls return cached/stub responses
- Web search is disabled
- All data comes from local curated DB only
- System reports its connectivity status
"""

from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass, field
from typing import Any

log = logging.getLogger(__name__)

# ── Environment variable to force offline mode ──
_OFFLINE_ENV = os.environ.get("ARCTIC_OFFLINE", "").lower() in ("1", "true", "yes")

# Runtime override (can be toggled via API)
_offline_override: bool | None = None


def is_offline() -> bool:
    """Check if the system is in offline/air-gapped mode."""
    if _offline_override is not None:
        return _offline_override
    return _OFFLINE_ENV


def set_offline(enabled: bool) -> None:
    """Toggle offline mode at runtime."""
    global _offline_override
    _offline_override = enabled
    log.info("offline_mode: set to %s", enabled)


def reset_offline() -> None:
    """Reset to environment variable default."""
    global _offline_override
    _offline_override = None
    log.info("offline_mode: reset to env default (%s)", _OFFLINE_ENV)


@dataclass
class ConnectivityStatus:
    """System connectivity status report."""
    offline_mode: bool = False
    offline_source: str = "default"  # env, api_override, default
    openai_reachable: bool = False
    web_search_available: bool = False
    curated_db_available: bool = False
    curated_db_sources: int = 0
    curated_db_chunks: int = 0
    checks_performed_at: str = ""
    capabilities: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "offline_mode": self.offline_mode,
            "offline_source": self.offline_source,
            "openai_reachable": self.openai_reachable,
            "web_search_available": self.web_search_available,
            "curated_db_available": self.curated_db_available,
            "curated_db_sources": self.curated_db_sources,
            "curated_db_chunks": self.curated_db_chunks,
            "checks_performed_at": self.checks_performed_at,
            "capabilities": self.capabilities,
        }


def check_connectivity(quick: bool = True) -> ConnectivityStatus:
    """Check system connectivity and report what's available.

    Args:
        quick: If True, skip network checks (just report config state)
    """
    from datetime import datetime
    from app.config import CURATED_DB_PATH, OPENAI_API_KEY

    status = ConnectivityStatus(
        checks_performed_at=datetime.now().isoformat()[:19],
    )

    # Offline mode status
    status.offline_mode = is_offline()
    if _offline_override is not None:
        status.offline_source = "api_override"
    elif _OFFLINE_ENV:
        status.offline_source = "env"
    else:
        status.offline_source = "default"

    # Check curated DB
    if os.path.exists(CURATED_DB_PATH):
        status.curated_db_available = True
        try:
            from app.db_pool import get_connection
            con = get_connection(CURATED_DB_PATH)
            status.curated_db_sources = con.execute("SELECT COUNT(*) FROM sources").fetchone()[0]
            status.curated_db_chunks = con.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
        except Exception:
            pass

    # Check OpenAI key presence (not reachability unless quick=False)
    has_key = bool(OPENAI_API_KEY and len(OPENAI_API_KEY) > 10)
    status.openai_reachable = has_key and not status.offline_mode

    if not quick and has_key and not status.offline_mode:
        try:
            import httpx
            resp = httpx.get("https://api.openai.com/v1/models", headers={"Authorization": f"Bearer {OPENAI_API_KEY}"}, timeout=5.0)
            status.openai_reachable = resp.status_code == 200
        except Exception:
            status.openai_reachable = False

    # Web search availability
    from app.config import load_allowlist_domains
    from app.retrievers.web_search import get_web_api_key
    web_key = get_web_api_key()
    status.web_search_available = bool(web_key) and not status.offline_mode

    # Capabilities summary
    status.capabilities = {
        "scenario_analysis": status.curated_db_available and (status.openai_reachable or status.offline_mode),
        "web_enrichment": status.web_search_available,
        "chat": status.curated_db_available and (status.openai_reachable or status.offline_mode),
        "history": status.curated_db_available,
        "corpus_freshness": status.curated_db_available,
        "treaty_graph": status.curated_db_available,
        "annotations": status.curated_db_available,
        "webhooks": status.curated_db_available,
        "recompose": status.curated_db_available and status.openai_reachable,
        "comparison": status.curated_db_available and status.openai_reachable,
    }

    log.info(
        "connectivity: offline=%s, openai=%s, web=%s, db=%s (%d sources, %d chunks)",
        status.offline_mode, status.openai_reachable, status.web_search_available,
        status.curated_db_available, status.curated_db_sources, status.curated_db_chunks,
    )

    return status


# ── Stub responses for offline mode ──────────────────────────────────

OFFLINE_STUB_RESPONSE = {
    "status": "offline_mode",
    "message": "System is in offline/air-gapped mode. LLM-powered analysis is unavailable. "
               "Only cached results and local data queries are available.",
    "capabilities": {
        "available": ["history", "corpus_freshness", "treaty_graph", "annotations", "temporal_analysis"],
        "unavailable": ["scenario_analysis", "chat", "recompose", "comparison", "web_search"],
    },
}


def get_offline_error_response(endpoint: str = "unknown") -> dict:
    """Return a standard offline mode error response."""
    return {
        **OFFLINE_STUB_RESPONSE,
        "endpoint": endpoint,
    }
