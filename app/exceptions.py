"""
Custom exception hierarchy for the Arctic Policy Intelligence Engine.

Provides specific exception types so handlers can catch narrowly
instead of using broad ``except Exception`` blocks.
"""


class RetrievalError(Exception):
    """Raised when evidence retrieval fails (BM25, FAISS, web search)."""


class LLMError(Exception):
    """Raised when an LLM call fails after retries."""


class EvidenceValidationError(ValueError):
    """Raised when evidence pack fails validation (empty, insufficient, etc.)."""


class CitationValidationError(ValueError):
    """Raised when citation linting or validation fails."""
