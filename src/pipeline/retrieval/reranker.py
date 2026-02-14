"""
Cross-Encoder Reranker for Arctic Policy Retrieval.

Takes initial retrieval results (from BM25, SBERT, or hybrid) and
re-scores each (query, document) pair using a cross-encoder model
that jointly attends to both query and document text.

Cross-encoders are more accurate than bi-encoders (SBERT) because
they see query and document together, but they are slower — hence
used as a second-stage reranker on the top-N candidates.

Default model: cross-encoder/ms-marco-MiniLM-L-6-v2 (~80MB, fast)
"""

import logging
from typing import List, Tuple

logger = logging.getLogger(__name__)


class CrossEncoderReranker:
    """
    Reranks (PolicyStatement, score) lists using a cross-encoder.

    Usage:
        reranker = CrossEncoderReranker()
        reranked = reranker.rerank(query, candidates, top_k=10)
    """

    def __init__(self, model_name: str = "cross-encoder/ms-marco-MiniLM-L-6-v2"):
        self.model_name = model_name
        self._model = None  # lazy init
        self.calls = 0
        self.total_pairs_scored = 0

    @property
    def model(self):
        if self._model is None:
            from sentence_transformers import CrossEncoder
            self._model = CrossEncoder(self.model_name)
            logger.info("CrossEncoderReranker: loaded %s", self.model_name)
        return self._model

    def rerank(self, query: str, candidates: List[Tuple],
               top_k: int = 10) -> List[Tuple]:
        """
        Rerank candidate (PolicyStatement, score) tuples.

        Args:
            query: the search query / scenario text
            candidates: list of (PolicyStatement, initial_score) from first-stage retrieval
            top_k: number of results to return after reranking

        Returns:
            List of (PolicyStatement, cross_encoder_score) sorted descending.
            Falls back to original ranking on any model/runtime failure.
        """
        if not candidates:
            return []

        try:
            self.calls += 1

            # Build (query, document_text) pairs for cross-encoder
            pairs = []
            for stmt, _ in candidates:
                doc_text = self._statement_to_text(stmt)
                pairs.append([query, doc_text])

            # Score all pairs
            scores = self.model.predict(pairs, show_progress_bar=False)
            self.total_pairs_scored += len(pairs)

            # Zip back with statements and sort by cross-encoder score
            reranked = [
                (stmt, float(score))
                for (stmt, _), score in zip(candidates, scores)
            ]
            reranked.sort(key=lambda x: x[1], reverse=True)

            return reranked[:top_k]
        except Exception as e:
            logger.warning("Reranker failed, falling back to original ranking: %s", e)
            return candidates[:top_k]

    @staticmethod
    def _statement_to_text(stmt) -> str:
        """Convert PolicyStatement to text for cross-encoder input.
        
        Prioritizes evidence_quote (richest content) then action text,
        with country/department prefix for context.
        """
        prefix = ""
        if stmt.country:
            prefix += stmt.country
        if stmt.department:
            prefix += f" ({stmt.department})"
        if prefix:
            prefix += ": "
        
        # Use the richest text available — evidence_quote first
        if stmt.evidence_quote and len(stmt.evidence_quote) > 50:
            body = stmt.evidence_quote[:800]
        elif stmt.action:
            body = stmt.action[:600]
            if stmt.conditions and stmt.conditions != "none":
                body += f" [{stmt.conditions}]"
        else:
            parts = []
            if stmt.subject:
                parts.append(stmt.subject)
            if stmt.modality:
                parts.append(stmt.modality)
            if stmt.action:
                parts.append(stmt.action)
            body = " ".join(parts)
        
        return prefix + body

    def status(self) -> dict:
        return {
            "model": self.model_name,
            "loaded": self._model is not None,
            "calls": self.calls,
            "total_pairs_scored": self.total_pairs_scored,
        }
