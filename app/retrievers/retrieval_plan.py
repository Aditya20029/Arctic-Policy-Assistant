"""RetrievalPlan — the contract between query planning and retrieval execution.

The planner (query_pipeline) builds this; the executor (curated_sqlite) consumes it.
Frozen to prevent shared-mutation bugs between planning and execution phases.
"""

from dataclasses import dataclass, field


@dataclass(frozen=True)
class RetrievalPlan:
    """Immutable plan produced by query understanding, consumed by retrieval."""

    # ── Query classification ──
    query: str
    query_type: str  # "legal_provision" | "factual" | "analytical" | "comparison" | "exploratory"
    type_confidence: str  # "high" | "medium" | "low"
    qu_mode: str  # "llm" | "llm_degraded" | "rule_based"

    # ── Query variants for multi-query retrieval ──
    query_variants: tuple[str, ...]  # frozen — tuple not list
    hyde_doc: str | None = None

    # ── Constraints extracted from query ──
    constraints: dict = field(default_factory=dict)
    # constraints shape: {"instrument": str|None, "actors": list[str], "timeframe": str|None, "jurisdiction": str|None}

    # ── Routing profile (from query type) ──
    profile: dict = field(default_factory=dict)
    effective_k: int = 20
    fetch_k: int = 60

    # ── RRF lane weights ──
    lane_weight_bm25: float = 1.0
    lane_weight_vec: float = 1.5
    sub_q_weight: float = 0.35
    rrf_weights_origin: str = "profile"

    # ── Ablation flags ──
    vector_search_enabled: bool = True
    dual_profile_enabled: bool = True

    # ── Diagnostics (planning-phase metadata for the response) ──
    hyde_fallback_used: bool = False
    hyde_fallback_reason: str | None = None
    hyde_llm_len: int = 0
    sub_queries_fallback_used: bool = False
