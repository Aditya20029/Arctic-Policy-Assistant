"""
BM25 Retrieval Engine — Okapi BM25 keyword ranking for policy statements.

Replaces the naive token-overlap keyword search with proper BM25 scoring
that accounts for term frequency, inverse document frequency, and
document length normalization.

Backend priority:
  1. Pyserini (Lucene BM25 via Java 21) — production-grade, fastest
  2. Pure-Python fallback — zero external dependencies
"""

import json
import logging
import math
import os
import re
import shutil
import tempfile
from collections import Counter
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)


# ─── Shared tokenizer ────────────────────────────────────────────────

STOPWORDS = frozenset({
    "the", "a", "an", "in", "on", "at", "to", "for", "of", "and",
    "or", "is", "are", "was", "were", "be", "been", "being",
    "have", "has", "had", "do", "does", "did", "will", "would",
    "could", "should", "may", "might", "can", "this", "that",
    "with", "from", "by", "as", "into", "through", "during",
    "before", "after", "above", "below", "between", "under", "all",
    "its", "it", "not", "no", "but", "so", "if", "then", "than",
    "too", "very", "just", "about", "also", "each", "which", "their",
    "there", "these", "those", "other", "such", "only", "own", "same",
    "any", "both", "some", "most", "more", "many", "much", "how",
    "what", "when", "where", "who", "whom", "why",
})

_TOKEN_RE = re.compile(r'\w+')


def tokenize(text: str) -> List[str]:
    """Lowercase tokenize, remove stopwords and short tokens."""
    return [
        tok for tok in _TOKEN_RE.findall(text.lower())
        if len(tok) >= 2 and tok not in STOPWORDS
    ]


# ─── Pure-Python BM25 (no external deps) ─────────────────────────────

class PureBM25:
    """
    Okapi BM25 implementation.

    Parameters:
        k1: Term frequency saturation parameter (default 1.5).
        b:  Document length normalization (default 0.75).
    """

    def __init__(self, k1: float = 1.5, b: float = 0.75):
        self.k1 = k1
        self.b = b
        self.corpus_size = 0
        self.avgdl = 0.0
        self.doc_len: List[int] = []
        self.doc_freqs: List[Counter] = []  # per-doc term frequencies
        self.idf: Dict[str, float] = {}
        self._fitted = False

    def fit(self, tokenized_corpus: List[List[str]]) -> "PureBM25":
        """Build the BM25 index from a pre-tokenized corpus."""
        self.corpus_size = len(tokenized_corpus)
        self.doc_freqs = [Counter(doc) for doc in tokenized_corpus]
        self.doc_len = [len(doc) for doc in tokenized_corpus]
        self.avgdl = sum(self.doc_len) / max(self.corpus_size, 1)

        # Document frequency: how many docs contain each term
        df: Dict[str, int] = {}
        for tf in self.doc_freqs:
            for term in tf:
                df[term] = df.get(term, 0) + 1

        # IDF with smoothing (Robertson-Sparck-Jones formula)
        self.idf = {}
        for term, freq in df.items():
            self.idf[term] = math.log(
                (self.corpus_size - freq + 0.5) / (freq + 0.5) + 1.0
            )

        self._fitted = True
        return self

    def score(self, query_tokens: List[str]) -> List[float]:
        """Score every document against the query. Returns list of floats."""
        if not self._fitted or self.corpus_size == 0:
            return []

        scores = [0.0] * self.corpus_size
        for q_term in query_tokens:
            if q_term not in self.idf:
                continue
            q_idf = self.idf[q_term]
            for i in range(self.corpus_size):
                tf = self.doc_freqs[i].get(q_term, 0)
                if tf == 0:
                    continue
                dl = self.doc_len[i]
                numerator = tf * (self.k1 + 1)
                denominator = tf + self.k1 * (1 - self.b + self.b * dl / self.avgdl)
                scores[i] += q_idf * numerator / denominator

        return scores

    def get_top_n(self, query_tokens: List[str], n: int = 15) -> List[Tuple[int, float]]:
        """Return top-n (doc_index, score) pairs, sorted descending."""
        scores = self.score(query_tokens)
        indexed = [(i, s) for i, s in enumerate(scores) if s > 0]
        indexed.sort(key=lambda x: x[1], reverse=True)
        return indexed[:n]


# ─── Pyserini Backend ────────────────────────────────────────────────

class PyseriniBM25:
    """
    Wraps Pyserini's LuceneSearcher for BM25 retrieval.

    Pyserini uses Lucene under the hood (requires Java 21).
    Documents are written to a temp JSONL collection, indexed via
    Pyserini's built-in indexer, then searched with LuceneSearcher.
    """

    def __init__(self, k1: float = 1.5, b: float = 0.75, index_dir: str = None):
        self.k1 = k1
        self.b = b
        self._index_dir = index_dir  # if None, use a temp directory
        self._tmp_dir = None         # only set if we created a temp dir
        self._searcher = None
        self._id_map: Dict[str, int] = {}  # docid string -> list index
        self._indexed = False

    def build_index(self, doc_ids: List[str], doc_texts: List[str]) -> None:
        """
        Build a Lucene index from document IDs and text contents.

        Args:
            doc_ids: list of unique document identifiers (statement_id)
            doc_texts: list of document text (one per doc_id)
        """
        from pyserini.index.lucene import LuceneIndexer

        # Prepare index directory
        if self._index_dir is None:
            self._tmp_dir = tempfile.mkdtemp(prefix="arctic_bm25_")
            idx_path = self._tmp_dir
        else:
            idx_path = self._index_dir
            # Clear existing index for a fresh build
            if os.path.isdir(idx_path):
                shutil.rmtree(idx_path)
            os.makedirs(idx_path, exist_ok=True)

        # Build index using LuceneIndexer (append=False for fresh index)
        indexer = LuceneIndexer(index_dir=idx_path, append=False)
        for doc_id, text in zip(doc_ids, doc_texts):
            doc = json.dumps({"id": doc_id, "contents": text})
            indexer.add_doc_raw(doc)
            self._id_map[doc_id] = True
        indexer.close()

        # Open searcher
        from pyserini.search.lucene import LuceneSearcher
        self._searcher = LuceneSearcher(idx_path)
        self._searcher.set_bm25(self.k1, self.b)
        self._indexed = True
        logger.info("PyseriniBM25: Lucene index built at %s (%d docs, k1=%.1f, b=%.2f)",
                     idx_path, len(doc_ids), self.k1, self.b)

    def search(self, query: str, top_k: int = 15) -> List[Tuple[str, float]]:
        """
        Search the Lucene index.

        Returns:
            List of (doc_id, bm25_score) tuples, sorted descending.
        """
        if not self._indexed or self._searcher is None:
            return []
        hits = self._searcher.search(query, k=top_k)
        return [(hit.docid, hit.score) for hit in hits]

    def close(self):
        """Close searcher and clean up temp directory if we created one."""
        self._searcher = None
        if self._tmp_dir and os.path.isdir(self._tmp_dir):
            try:
                shutil.rmtree(self._tmp_dir)
            except Exception:
                pass
            self._tmp_dir = None

    def __del__(self):
        self.close()


# ─── BM25Retriever — main interface ─────────────────────────────────

class BM25Retriever:
    """
    BM25 keyword retriever for PolicyStatement objects.

    Backend priority:
      1. Pyserini (Lucene BM25) — if pyserini + Java 21 available
      2. Pure-Python BM25 — always available

    Usage:
        retriever = BM25Retriever()
        retriever.index_statements(statements)
        results = retriever.search("Russia Northern Sea Route", top_k=15)
        # returns [(PolicyStatement, score), ...]
    """

    def __init__(self, k1: float = 1.5, b: float = 0.75, index_dir: str = None, force_pure_python: bool = False):
        self.k1 = k1
        self.b = b
        self.index_dir = index_dir
        self.force_pure_python = force_pure_python
        self._statements: List = []       # ordered list of PolicyStatement
        self._id_to_idx: Dict[str, int] = {}  # statement_id -> list index
        self._backend = None              # PyseriniBM25 or PureBM25
        self._backend_name = "none"
        self._tokenized: List[List[str]] = []  # only used for PureBM25
        self._indexed = False

    # ── Indexing ──────────────────────────────────────────────────────

    def index_statements(self, statements: list) -> int:
        """
        Build BM25 index over a list of PolicyStatement objects.
        Returns number of statements indexed.
        """
        self._statements = list(statements)
        self._id_to_idx = {s.statement_id: i for i, s in enumerate(self._statements)}

        doc_ids = [s.statement_id for s in self._statements]
        doc_texts = [self._statement_to_text(s) for s in self._statements]

        # Try Pyserini first (unless forced to pure-Python)
        if not self.force_pure_python and self._try_pyserini(doc_ids, doc_texts):
            self._indexed = True
            return len(self._statements)

        # Fallback: pure-Python BM25
        self._tokenized = [tokenize(t) for t in doc_texts]
        self._backend = PureBM25(k1=self.k1, b=self.b)
        self._backend.fit(self._tokenized)
        self._backend_name = "pure_python"
        logger.info("BM25Retriever: using pure-Python BM25 (%d docs)", len(self._statements))

        self._indexed = True
        return len(self._statements)

    def _try_pyserini(self, doc_ids: List[str], doc_texts: List[str]) -> bool:
        """Attempt to build a Pyserini Lucene index. Returns True on success."""
        try:
            backend = PyseriniBM25(k1=self.k1, b=self.b, index_dir=self.index_dir)
            backend.build_index(doc_ids, doc_texts)
            self._backend = backend
            self._backend_name = "pyserini"
            return True
        except ImportError:
            logger.info("Pyserini not available, falling back to pure-Python BM25")
            return False
        except Exception as e:
            logger.warning("Pyserini index build failed: %s — falling back to pure-Python BM25", e)
            return False

    def add_statements(self, statements: list) -> int:
        """Add more statements and rebuild the entire index."""
        self._statements.extend(statements)
        # Full rebuild (Lucene indexes are immutable-ish, simpler to rebuild)
        return self.index_statements(self._statements)

    # ── Search ────────────────────────────────────────────────────────

    def search(self, query: str, top_k: int = 15,
               country_filter: List[str] = None) -> List[Tuple]:
        """
        Search indexed statements using BM25 scoring.

        Args:
            query: free-text query string
            top_k: maximum results to return
            country_filter: optional list of country names to restrict results

        Returns:
            List of (PolicyStatement, bm25_score) tuples, sorted descending.
        """
        if not self._indexed or not self._statements:
            return []

        # Canonicalize country filter so aliases like 'US' match 'United States'
        if country_filter:
            country_filter = [self._canon_country(c) for c in country_filter]

        if self._backend_name == "pyserini":
            return self._search_pyserini(query, top_k, country_filter)
        else:
            return self._search_pure(query, top_k, country_filter)

    def _search_pyserini(self, query: str, top_k: int,
                         country_filter: List[str] = None) -> List[Tuple]:
        """Search via Pyserini Lucene backend."""
        # Fetch extra results if we need to filter by country
        fetch_k = top_k * 3 if country_filter else top_k
        hits = self._backend.search(query, top_k=fetch_k)

        results = []
        for doc_id, score in hits:
            idx = self._id_to_idx.get(doc_id)
            if idx is None:
                continue
            stmt = self._statements[idx]
            if country_filter and stmt.country and self._canon_country(stmt.country) not in country_filter:
                continue
            results.append((stmt, float(score)))
            if len(results) >= top_k:
                break
        return results

    def _search_pure(self, query: str, top_k: int,
                     country_filter: List[str] = None) -> List[Tuple]:
        """Search via pure-Python BM25 backend."""
        query_tokens = tokenize(query)
        if not query_tokens:
            return []

        indexed = self._backend.get_top_n(query_tokens, n=top_k * 3)

        results = []
        for idx, score in indexed:
            stmt = self._statements[idx]
            if country_filter and stmt.country and self._canon_country(stmt.country) not in country_filter:
                continue
            results.append((stmt, score))
            if len(results) >= top_k:
                break
        return results

    # ── Helpers ───────────────────────────────────────────────────────

    @staticmethod
    def _canon_country(name: str) -> str:
        """Normalize country name/code for filter comparison."""
        from pipeline.retrieval.retrieve import canonicalize_country
        return canonicalize_country(name)

    @staticmethod
    def _statement_to_text(stmt) -> str:
        """Convert a PolicyStatement to a single text string for indexing."""
        parts = [
            stmt.subject or "",
            stmt.modality or "",
            stmt.action or "",
            stmt.conditions or "",
            stmt.jurisdiction_scope or "",
            stmt.evidence_quote or "",
            stmt.country or "",
            stmt.department or "",
        ]
        return " ".join(parts)

    @staticmethod
    def _statement_to_tokens(stmt) -> List[str]:
        """Convert a PolicyStatement to a token list (for pure-Python backend)."""
        return tokenize(BM25Retriever._statement_to_text(stmt))

    @property
    def corpus_size(self) -> int:
        return len(self._statements)

    def status(self) -> dict:
        return {
            "indexed": self._indexed,
            "corpus_size": len(self._statements),
            "backend": self._backend_name,
            "k1": self.k1,
            "b": self.b,
        }

    def close(self):
        """Clean up resources (Pyserini temp index)."""
        if self._backend_name == "pyserini" and hasattr(self._backend, 'close'):
            self._backend.close()
