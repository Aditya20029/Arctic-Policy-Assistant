"""LLM configuration: model names, token budgets, reasoning efforts, timeouts, cost."""

import os

from app.config.core import _safe_int, _safe_float

# Chat models
ANSWER_MODEL = os.getenv("ANSWER_MODEL", "gpt-5.4-mini")
VERIFY_MODEL = os.getenv("VERIFY_MODEL", "gpt-5.4-mini")
ESCALATE_MODEL = os.getenv("ESCALATE_MODEL", "gpt-5.4")

# Scenario pipeline models
PARSER_MODEL = os.getenv("PARSER_MODEL", "gpt-5.4-nano")
EVALUATOR_MODEL = os.getenv("EVALUATOR_MODEL", "gpt-5.4-mini")
COMPOSER_MODEL = os.getenv("COMPOSER_MODEL", "gpt-5.4-mini")
SYNTHESIS_MODEL = os.getenv("SYNTHESIS_MODEL", "gpt-5.4-mini")

# Model fallback chains — if primary model is unavailable, try fallbacks in order.
# Prevents system-wide outage when a model is deprecated or rate-limited.
MODEL_FALLBACKS: dict[str, list[str]] = {}


def _add_model_fallbacks(primary: str, *candidates: str) -> None:
    chain = MODEL_FALLBACKS.setdefault(primary, [])
    for candidate in candidates:
        if candidate != primary and candidate not in chain:
            chain.append(candidate)


_add_model_fallbacks(ANSWER_MODEL, ESCALATE_MODEL)
_add_model_fallbacks(VERIFY_MODEL, ANSWER_MODEL, ESCALATE_MODEL)
_add_model_fallbacks(PARSER_MODEL, ANSWER_MODEL)
_add_model_fallbacks(EVALUATOR_MODEL, ANSWER_MODEL, ESCALATE_MODEL)
_add_model_fallbacks(COMPOSER_MODEL, ESCALATE_MODEL)
_add_model_fallbacks(SYNTHESIS_MODEL, ESCALATE_MODEL)

# Token budgets
MAX_ANSWER_OUTPUT_TOKENS = _safe_int("MAX_ANSWER_OUTPUT_TOKENS", "1200")
MAX_VERIFY_OUTPUT_TOKENS = _safe_int("MAX_VERIFY_OUTPUT_TOKENS", "1200")
INPUT_TOKEN_BUDGET = _safe_int("INPUT_TOKEN_BUDGET", "100000")

# Reasoning effort
ANSWER_REASONING_EFFORT = os.getenv("ANSWER_REASONING_EFFORT", "medium")
VERIFY_REASONING_EFFORT = os.getenv("VERIFY_REASONING_EFFORT", "medium")
EVALUATOR_REASONING_EFFORT = os.getenv("EVALUATOR_REASONING_EFFORT", "medium")
COMPOSER_REASONING_EFFORT = os.getenv("COMPOSER_REASONING_EFFORT", "medium")

# Timeouts
ANSWER_TIMEOUT_S = _safe_float("ANSWER_TIMEOUT_S", "30.0")
VERIFY_TIMEOUT_S = _safe_float("VERIFY_TIMEOUT_S", "10.0")
SCENARIO_TIMEOUT_S = _safe_float("SCENARIO_TIMEOUT_S", "600.0")
EVAL_TIMEOUT_S = _safe_float("EVAL_TIMEOUT_S", "300.0")
EVAL_CONCURRENCY = _safe_int("EVAL_CONCURRENCY", "8")
EVAL_BATCH_SIZE = _safe_int("EVAL_BATCH_SIZE", "4")
CLAIM_AUDIT_TIMEOUT_S = _safe_float("CLAIM_AUDIT_TIMEOUT_S", "120.0")

# Cost alerting (warning only — does not stop requests)
DAILY_COST_ALERT_USD = _safe_float("DAILY_COST_ALERT_USD", "10.0")

# Cost ENFORCEMENT (hard caps — raise BudgetExceededError when crossed).
# 0 disables the cap; opt-in by setting the env var in production.
# REQUEST_COST_LIMIT_USD bounds spend within a single scenario/chat request,
# so a runaway prompt can't drain the day's budget on its own.
# DAILY_COST_LIMIT_USD bounds total spend across all requests in one UTC day.
REQUEST_COST_LIMIT_USD = _safe_float("REQUEST_COST_LIMIT_USD", "0.0")
DAILY_COST_LIMIT_USD = _safe_float("DAILY_COST_LIMIT_USD", "0.0")

# Evidence-first claim composition
EVIDENCE_FIRST_ENABLED = os.getenv("EVIDENCE_FIRST_ENABLED", "true").lower() in (
    "true",
    "1",
    "yes",
)
EVIDENCE_FIRST_TIER1A_THRESHOLD = _safe_int("EVIDENCE_FIRST_TIER1A_THRESHOLD", "2")
EVIDENCE_FIRST_MIN_CHUNKS = _safe_int("EVIDENCE_FIRST_MIN_CHUNKS", "5")
EVIDENCE_FIRST_MIN_ASSERTIONS = _safe_int("EVIDENCE_FIRST_MIN_ASSERTIONS", "3")
EVIDENCE_FIRST_SUPPORT_MAP_COVERAGE_MIN = _safe_float(
    "EVIDENCE_FIRST_SUPPORT_MAP_COVERAGE_MIN", "0.8"
)

# Legal anchor gate
LEGAL_ANCHOR_GATE_ENABLED = os.getenv("LEGAL_ANCHOR_GATE_ENABLED", "true").lower() in (
    "true",
    "1",
    "yes",
)
LEGAL_ANCHOR_GATE_MIN = _safe_int("LEGAL_ANCHOR_GATE_MIN", "1")

# Scenario pipeline stage timeouts
CONFLICT_SNIFF_TIMEOUT_S = _safe_float("CONFLICT_SNIFF_TIMEOUT_S", "8.0")
RERANKER_TIMEOUT_S = _safe_float("RERANKER_TIMEOUT_S", "45.0")
EVIDENCE_SUMMARY_TIMEOUT_S = _safe_float("EVIDENCE_SUMMARY_TIMEOUT_S", "8.0")
REPORT_REWRITE_TIMEOUT_S = _safe_float("REPORT_REWRITE_TIMEOUT_S", "6.0")

# Circuit breaker
CB_FAILURE_THRESHOLD = _safe_int("CB_FAILURE_THRESHOLD", "5")
CB_RESET_TIMEOUT_S = _safe_float("CB_RESET_TIMEOUT_S", "30.0")

# Web retrieval kill switch
WEB_RETRIEVAL_ENABLED = os.getenv("WEB_RETRIEVAL_ENABLED", "true").lower() in (
    "true",
    "1",
    "yes",
)
