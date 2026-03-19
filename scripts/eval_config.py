"""Ablation controls for evaluation scripts.

Sets env vars that app/_ablations.py reads at import time. Must be called
BEFORE importing any app modules.

Usage:
    from scripts.eval_config import apply_offline_ablations
    apply_offline_ablations()  # then import app modules

Or selectively:
    from scripts.eval_config import apply_ablation
    apply_ablation("RERANK_ENABLED", False)
"""

import os

# Eval-only ablation knobs — these map to env vars that app/_ablations.py
# reads at import time.  Default = True (matches production behavior).
ABLATION_DEFAULTS = {
    "RERANK_ENABLED": "true",
    "QUERY_UNDERSTANDING_ENABLED": "true",
    "VECTOR_SEARCH_ENABLED": "true",
    "QUERY_ROUTING_ENABLED": "true",
    "DUAL_PROFILE_ENABLED": "true",
}


def apply_ablation(name: str, enabled: bool) -> None:
    """Set a single ablation knob via env var.

    Must be called BEFORE importing app modules (app/_ablations.py reads at import time).
    """
    if name not in ABLATION_DEFAULTS:
        raise ValueError(f"Unknown ablation knob: {name!r}. Valid: {sorted(ABLATION_DEFAULTS)}")
    os.environ[name] = "true" if enabled else "false"


def apply_offline_ablations() -> None:
    """Disable LLM-dependent features for offline eval.

    Sets RERANK, QUERY_UNDERSTANDING, VECTOR_SEARCH, and DUAL_PROFILE to
    false.  Call BEFORE importing any app modules.
    """
    os.environ.setdefault("RERANK_ENABLED", "false")
    os.environ.setdefault("QUERY_UNDERSTANDING_ENABLED", "false")
    os.environ.setdefault("VECTOR_SEARCH_ENABLED", "false")
    os.environ.setdefault("DUAL_PROFILE_ENABLED", "false")
    # Provide a placeholder key so imports don't warn
    os.environ.setdefault("EXA_API_KEY", "offline-eval-not-used")
