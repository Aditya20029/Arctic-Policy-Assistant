"""
Layer 7: Hybrid Retrieval
Combines 70% vector similarity with 30% keyword (BM25) search.
"""

import logging
from typing import Dict, Any, List

logger = logging.getLogger(__name__)

VECTOR_WEIGHT = 0.70
KEYWORD_WEIGHT = 0.30


class HybridRetriever:
    """Hybrid search combining vector similarity and keyword matching."""

    def __init__(self, vector_weight: float = VECTOR_WEIGHT, keyword_weight: float = KEYWORD_WEIGHT):
        self.vector_weight = vector_weight
        self.keyword_weight = keyword_weight

    def retrieve(self, query: str, top_k: int = 10) -> List[Dict[str, Any]]:
        """
        Retrieve documents using hybrid search.

        Args:
            query: The search query.
            top_k: Number of results to return.

        Returns:
            List of result dicts sorted by combined score.
        """
        # TODO: Get vector results
        vector_results = self._vector_search(query, top_k * 2)

        # TODO: Get keyword results
        keyword_results = self._keyword_search(query, top_k * 2)

        # Merge and re-rank
        combined = self._merge_results(vector_results, keyword_results)
        return combined[:top_k]

    def _vector_search(self, query: str, top_k: int) -> List[Dict[str, Any]]:
        """FAISS vector similarity search."""
        # TODO: Wire up VectorIndex.search()
        return []

    def _keyword_search(self, query: str, top_k: int) -> List[Dict[str, Any]]:
        """BM25 keyword search."""
        # TODO: Implement BM25 search
        return []

    def _merge_results(
        self,
        vector_results: List[Dict[str, Any]],
        keyword_results: List[Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        """Merge and re-rank results using weighted scoring."""
        scores: Dict[str, float] = {}
        docs: Dict[str, Dict[str, Any]] = {}

        for r in vector_results:
            doc_id = r["id"]
            scores[doc_id] = scores.get(doc_id, 0) + r["score"] * self.vector_weight
            docs[doc_id] = r

        for r in keyword_results:
            doc_id = r["id"]
            scores[doc_id] = scores.get(doc_id, 0) + r["score"] * self.keyword_weight
            docs[doc_id] = r

        ranked = sorted(scores.items(), key=lambda x: x[1], reverse=True)
        return [{**docs[doc_id], "combined_score": score} for doc_id, score in ranked]
