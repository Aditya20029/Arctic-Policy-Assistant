"""Eval-only ablation knobs, read once at import time.

In production these are all True (default). Eval scripts disable them by
setting env vars BEFORE importing app modules — see scripts/eval_config.py.

Runtime code should import from here, never read os.environ directly:

    from app._ablations import RERANK_ENABLED
    if RERANK_ENABLED:
        ...
"""

import os


def _flag(name: str) -> bool:
    return os.environ.get(name, "true").lower() in ("true", "1", "yes")


RERANK_ENABLED: bool = _flag("RERANK_ENABLED")
QUERY_UNDERSTANDING_ENABLED: bool = _flag("QUERY_UNDERSTANDING_ENABLED")
VECTOR_SEARCH_ENABLED: bool = _flag("VECTOR_SEARCH_ENABLED")
QUERY_ROUTING_ENABLED: bool = _flag("QUERY_ROUTING_ENABLED")
DUAL_PROFILE_ENABLED: bool = _flag("DUAL_PROFILE_ENABLED")
