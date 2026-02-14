import logging
import re
from collections import defaultdict
from models.schemas import EvidencePack, PolicyStatement
from pipeline.retrieval.bm25_retriever import BM25Retriever
from pipeline.retrieval.reranker import CrossEncoderReranker

logger = logging.getLogger(__name__)


class RetrievalEngine:
    """
    Layer 7: Hybrid Retrieval
    
    Combines:
      - Vector search (FAISS, weight 0.7): semantic similarity
      - Keyword search (SQLite, weight 0.3): exact term matching
    
    Returns EvidencePack with ranked policy matches.
    """
    
    def __init__(self, indexing_engine, metadata_store, config=None, reranker=None):
        self.indexer = indexing_engine
        self.metadata = metadata_store
        self.vector_weight = config.vector_weight if config else 0.7
        self.keyword_weight = config.keyword_weight if config else 0.3
        self.max_results = config.max_results if config else 15
        self.score_threshold = config.score_threshold if config else 0.1
        
        # BM25 keyword retriever (lazy-built on first search)
        self.bm25 = BM25Retriever()
        self._bm25_built = False
        
        # Cross-encoder reranker (optional)
        self.reranker = reranker
        
        self.stats = {
            "total_searches": 0,
            "vector_results": 0,
            "keyword_results": 0,
            "bm25_results": 0,
            "fused_results": 0,
            "reranked": 0,
        }
    
    def search(self, query: str, countries: list = None, top_k: int = None) -> EvidencePack:
        """
        Hybrid search: vector + keyword, with optional country filter.
        
        Args:
            query: scenario text or search query
            countries: optional list of country names/codes to filter by
            top_k: override max results
        
        Returns:
            EvidencePack with matched_policies, retrieval_scores
        """
        top_k = top_k or self.max_results
        self.stats["total_searches"] += 1
        
        # Step 0: Query expansion — generate additional retrieval queries
        expanded_queries = self._expand_query(query)
        
        # Step 1: Vector search (semantic) — original + expanded queries
        vector_results = self._vector_search(query, top_k * 2, countries)
        for eq in expanded_queries:
            extra = self._vector_search(eq, top_k, countries)
            vector_results.extend(extra)
        # Deduplicate by statement_id, keep highest score
        seen = {}
        for stmt, score in vector_results:
            if stmt.statement_id not in seen or score > seen[stmt.statement_id][1]:
                seen[stmt.statement_id] = (stmt, score)
        vector_results = list(seen.values())
        self.stats["vector_results"] += len(vector_results)
        
        # Step 2: Keyword search (exact terms)
        keyword_results = self._keyword_search(query, countries)
        self.stats["keyword_results"] += len(keyword_results)
        
        # Step 3: Score fusion
        fused = self._fuse_scores(vector_results, keyword_results)
        
        # Step 4: Apply score threshold
        fused = [(stmt, score) for stmt, score in fused if score >= self.score_threshold]
        
        # Step 5: Rerank with cross-encoder (if available)
        if self.reranker is not None and fused:
            fused = self.reranker.rerank(query, fused, top_k=top_k)
            self.stats["reranked"] += 1
        
        # Step 6: Diversity enforcement — max 2 chunks per source document
        top = self._diversify(fused, top_k, max_per_doc=2)
        self.stats["fused_results"] += len(top)
        
        # Build EvidencePack
        return EvidencePack(
            scenario_facts=[],
            matched_policies=[stmt for stmt, _ in top],
            matched_precedents=[],
            web_context=[],
            retrieval_scores={stmt.statement_id: score for stmt, score in top},
        )
    
    def _expand_query(self, query: str) -> list:
        """
        Use GPT-4o-mini to generate additional retrieval queries from the scenario.
        Returns 2-3 targeted queries that find documents the original wouldn't match.
        Falls back to empty list on failure (no API key, timeout, etc.).
        """
        try:
            import os, json as _json
            api_key = os.environ.get("OPENAI_API_KEY", "")
            if not api_key or len(api_key) < 10:
                return []
            from openai import OpenAI
            client = OpenAI()
            response = client.chat.completions.create(
                model="gpt-4o-mini",
                temperature=0.0,
                max_tokens=200,
                messages=[
                    {"role": "system", "content": "Generate 3 short retrieval queries (5-10 words each) to find Arctic policy documents relevant to this scenario. Focus on specific treaties, laws, jurisdiction terms. Return JSON array of strings only."},
                    {"role": "user", "content": query[:500]},
                ],
            )
            text = response.choices[0].message.content.strip()
            if text.startswith("```"):
                text = text.split("\n", 1)[-1].rsplit("```", 1)[0]
            queries = _json.loads(text)
            if isinstance(queries, list):
                logger.info("Query expansion: %d additional queries", len(queries))
                return queries[:3]
        except Exception as e:
            logger.debug("Query expansion failed: %s", e)
        return []
    
    @staticmethod
    def _diversify(results, top_k, max_per_doc=2):
        """Enforce document diversity: max N chunks per source document."""
        doc_counts = defaultdict(int)
        diverse = []
        for stmt, score in results:
            doc_id = stmt.doc_id or stmt.statement_id
            if doc_counts[doc_id] < max_per_doc:
                diverse.append((stmt, score))
                doc_counts[doc_id] += 1
                if len(diverse) >= top_k:
                    break
        return diverse
    
    def _vector_search(self, query: str, top_k: int, countries: list = None):
        """Run vector similarity search via IndexingEngine."""
        try:
            results = self.indexer.search(query, top_k=top_k, country_filter=countries)
            return results  # list of (PolicyStatement, score)
        except Exception as e:
            logger.error(f"Vector search failed: {e}")
            return []
    
    def _build_bm25_index(self):
        """Lazily build the BM25 index from the indexer's loaded statements."""
        if self._bm25_built:
            return
        try:
            # Prefer statements from the indexer (loaded from FAISS chunk index)
            all_stmts = list(self.indexer.id_to_statement.values())
            if not all_stmts:
                # Fallback to metadata store
                all_stmts = self.metadata.get_all_statements()
            if all_stmts:
                self.bm25.index_statements(all_stmts)
                logger.info("BM25 index built with %d statements", len(all_stmts))
            self._bm25_built = True
        except Exception as e:
            logger.warning("Failed to build BM25 index: %s", e)
            self._bm25_built = True
    
    def rebuild_bm25_index(self):
        """Force rebuild of the BM25 index (call after ingesting new docs)."""
        self._bm25_built = False
        self._build_bm25_index()
    
    def _keyword_search(self, query: str, countries: list = None):
        """
        BM25 keyword search against all indexed policy statements.
        
        Uses Okapi BM25 scoring which accounts for term frequency,
        inverse document frequency, and document length normalization.
        Falls back to simple token overlap if BM25 index is empty.
        """
        # Ensure BM25 index is built
        self._build_bm25_index()
        
        # Try BM25 search
        if self.bm25.corpus_size > 0:
            results = self.bm25.search(query, top_k=self.max_results * 2, country_filter=countries)
            self.stats["bm25_results"] += len(results)
            if results:
                return results
        
        # Fallback: simple token overlap against metadata store
        return self._fallback_keyword_search(query, countries)
    
    def _fallback_keyword_search(self, query: str, countries: list = None):
        """
        Simple token-overlap keyword search as fallback when BM25 index is empty.
        """
        stopwords = {"the", "a", "an", "in", "on", "at", "to", "for", "of", "and", 
                     "or", "is", "are", "was", "were", "be", "been", "being",
                     "have", "has", "had", "do", "does", "did", "will", "would",
                     "could", "should", "may", "might", "can", "this", "that",
                     "with", "from", "by", "as", "into", "through", "during",
                     "before", "after", "above", "below", "between", "under", "all"}
        
        tokens = set()
        for word in re.split(r'\W+', query.lower()):
            if len(word) >= 3 and word not in stopwords:
                tokens.add(word)
        
        if not tokens:
            return []
        
        all_statements = []
        for token in list(tokens)[:10]:
            try:
                matches = self.metadata.search_by_text(token)
                all_statements.extend(matches)
            except Exception:
                continue
        
        if countries:
            all_statements = [s for s in all_statements if s.country in countries or not s.country]
        
        scored = {}
        for stmt in all_statements:
            if stmt.statement_id in scored:
                continue
            stmt_text = f"{stmt.subject} {stmt.action} {stmt.conditions} {stmt.evidence_quote}".lower()
            stmt_tokens = set(re.split(r'\W+', stmt_text))
            overlap = len(tokens & stmt_tokens)
            if overlap > 0:
                score = overlap / max(len(tokens), 1)
                scored[stmt.statement_id] = (stmt, score)
        
        results = sorted(scored.values(), key=lambda x: x[1], reverse=True)
        return results
    
    def _fuse_scores(self, vector_results, keyword_results):
        """
        Combine vector and keyword scores:
          final_score = vector_weight * vector_score + keyword_weight * keyword_score
        
        Normalize each set of scores to [0, 1] range before fusion.
        """
        # Collect all statement IDs
        all_stmts = {}  # statement_id → PolicyStatement
        vector_scores = {}  # statement_id → score
        keyword_scores = {}  # statement_id → score
        
        for stmt, score in vector_results:
            all_stmts[stmt.statement_id] = stmt
            vector_scores[stmt.statement_id] = score
        
        for stmt, score in keyword_results:
            all_stmts[stmt.statement_id] = stmt
            keyword_scores[stmt.statement_id] = score
        
        # Normalize vector scores to [0, 1]
        if vector_scores:
            v_max = max(vector_scores.values())
            v_min = min(vector_scores.values())
            v_range = v_max - v_min if v_max != v_min else 1.0
            vector_norm = {sid: (s - v_min) / v_range for sid, s in vector_scores.items()}
        else:
            vector_norm = {}
        
        # Normalize keyword scores (already in [0, 1] range but normalize anyway)
        if keyword_scores:
            k_max = max(keyword_scores.values())
            k_min = min(keyword_scores.values())
            k_range = k_max - k_min if k_max != k_min else 1.0
            keyword_norm = {sid: (s - k_min) / k_range for sid, s in keyword_scores.items()}
        else:
            keyword_norm = {}
        
        # Fuse
        fused = []
        for sid, stmt in all_stmts.items():
            v_score = vector_norm.get(sid, 0.0)
            k_score = keyword_norm.get(sid, 0.0)
            final = self.vector_weight * v_score + self.keyword_weight * k_score
            fused.append((stmt, final))
        
        # Sort by fused score descending
        fused.sort(key=lambda x: x[1], reverse=True)
        return fused
    
    def get_stats(self) -> dict:
        return self.stats.copy()
