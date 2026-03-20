"""Frozen canonical stage list for the scenario analysis pipeline.

Stage names are immutable machine identifiers. Labels are human-facing
and may evolve. progress_pct = floor((stage_index + 1) / STAGE_COUNT * 100).

This module is the single source of truth for stage definitions used by:
  - app/job_manager.py (status snapshots)
  - app/scenario_pipeline.py (progress callbacks)
  - frontend stage display
"""

from __future__ import annotations

from dataclasses import dataclass

STAGE_COUNT = 7


@dataclass(frozen=True, slots=True)
class StageSpec:
    index: int
    name: str
    label: str
    max_retries: int = 0
    retry_delay_s: float = 1.0
    retryable: bool = False
    stage_version: int = 1


STAGES: tuple[StageSpec, ...] = (
    StageSpec(
        0,
        "retrieve",
        "Retrieving Legal Authorities",
        max_retries=2,
        retry_delay_s=2.0,
        retryable=True,
    ),
    StageSpec(
        1,
        "rerank",
        "Reranking Evidence",
        max_retries=2,
        retry_delay_s=1.0,
        retryable=True,
    ),
    StageSpec(
        2,
        "evaluate",
        "Legal Compliance Assessment",
        max_retries=2,
        retry_delay_s=2.0,
        retryable=True,
    ),
    StageSpec(
        3,
        "compose",
        "Composing Legal Brief",
        max_retries=2,
        retry_delay_s=2.0,
        retryable=True,
    ),
    StageSpec(
        4, "analyze", "Computing Risk Dimensions", max_retries=0, retryable=False
    ),
    StageSpec(
        5, "audit", "Verifying Claims", max_retries=2, retry_delay_s=2.0, retryable=True
    ),
    StageSpec(6, "finalize", "Building Citation Index", max_retries=0, retryable=False),
)

STAGE_BY_NAME: dict[str, StageSpec] = {s.name: s for s in STAGES}


def progress_pct(stage_name: str) -> int:
    """Return progress percentage (0-100) for a given stage name."""
    spec = STAGE_BY_NAME.get(stage_name)
    if spec is None:
        return 0
    return (spec.index + 1) * 100 // STAGE_COUNT


def initial_stages_json() -> list[dict]:
    """Return initial stages array for a new job (all empty)."""
    return [
        {
            "name": s.name,
            "label": s.label,
            "start_ms": None,
            "end_ms": None,
            "detail": None,
        }
        for s in STAGES
    ]
