import hashlib
import logging
import re
import sqlite3
import time as _time
from collections import defaultdict
from models.schemas import EvidencePack, PolicyStatement
from pipeline.retrieval.bm25_retriever import BM25Retriever
from pipeline.retrieval.reranker import CrossEncoderReranker

logger = logging.getLogger(__name__)

# ─── Country Canonicalization ─────────────────────────────────────────
COUNTRY_ALIASES = {
    "us": "United States", "usa": "United States", "united states": "United States",
    "united states of america": "United States", "america": "United States",
    "russia": "Russia", "russian federation": "Russia", "ru": "Russia",
    "canada": "Canada", "ca": "Canada",
    "norway": "Norway", "no": "Norway",
    "denmark": "Denmark", "dk": "Denmark",
    "finland": "Finland", "fi": "Finland",
    "sweden": "Sweden", "se": "Sweden",
    "iceland": "Iceland", "is": "Iceland",
    "china": "China", "cn": "China", "prc": "China",
    "people's republic of china": "China",
}

def canonicalize_country(name: str) -> str:
    """Normalize country name/code to canonical form."""
    if not name:
        return name
    return COUNTRY_ALIASES.get(name.lower().strip(), name)

def canonicalize_countries(countries: list) -> list:
    """Normalize a list of country names/codes."""
    if not countries:
        return countries
    return list(dict.fromkeys(canonicalize_country(c) for c in countries))


# ─── R-7: Arctic Policy Thesaurus ────────────────────────────────────
# Maps abbreviations and common terms to their full forms for query expansion.
ARCTIC_THESAURUS = {
    "nsr": "Northern Sea Route",
    "nwp": "Northwest Passage",
    "eez": "Exclusive Economic Zone",
    "unclos": "United Nations Convention on the Law of the Sea",
    "clcs": "Commission on the Limits of the Continental Shelf",
    "imo": "International Maritime Organization",
    "acs": "Arctic Council Secretariat",
    "aeps": "Arctic Environmental Protection Strategy",
    "amap": "Arctic Monitoring and Assessment Programme",
    "sar": "search and rescue",
    "fonop": "freedom of navigation operation",
    "adiz": "air defense identification zone",
    "sloc": "sea lines of communication",
    "csr": "Continental Shelf Regime",
    "ospar": "Convention for the Protection of the Marine Environment of the North-East Atlantic",
    "neafc": "North East Atlantic Fisheries Commission",
    "nsar": "National Strategy for the Arctic Region",
    "pame": "Protection of the Arctic Marine Environment",
    "caff": "Conservation of Arctic Flora and Fauna",
    "icebreaker": "icebreaker ice-capable vessel",
    "a5": "Arctic Five coastal states",
    "a8": "Arctic Eight Arctic Council member states",
}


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
        self.score_threshold = config.score_threshold if config else 0.001
        self.no_external_mode = config.no_external_mode if config else False
        self.enable_query_expansion = config.enable_query_expansion if config else False
        self.max_expansion_queries = config.max_expansion_queries if config else 2
        
        # BM25 keyword retriever (lazy-built on first search)
        _force_pure = config.force_pure_python_bm25 if config and hasattr(config, 'force_pure_python_bm25') else False
        self.bm25 = BM25Retriever(force_pure_python=_force_pure)
        self._bm25_built = False
        self._bm25_indexer_count = 0
        
        # Cross-encoder reranker (optional)
        self.reranker = reranker
        
        # R-4: Query result cache with TTL
        self._query_cache = {}       # hash → (timestamp, EvidencePack)
        self._cache_ttl = 3600       # 1 hour TTL
        self._cache_max_size = 128   # LRU eviction threshold
        self._cache_hits = 0
        self._cache_misses = 0
        
        self.stats = {
            "total_searches": 0,
            "vector_results": 0,
            "keyword_results": 0,
            "bm25_results": 0,
            "fused_results": 0,
            "reranked": 0,
            "bm25_rebuilds": 0,
            "fallback_keyword_searches": 0,
        }
    
    def search(self, query: str, countries: list = None, top_k: int = None,
               expand: bool = False) -> EvidencePack:
        """
        Hybrid search: vector + keyword, with optional country filter.
        
        Args:
            query: scenario text or search query
            countries: optional list of country names/codes to filter by
            top_k: override max results
            expand: if True and query expansion is enabled, run expansion
                    (only set True for primary scenario search, not sub-queries)
        
        Returns:
            EvidencePack with matched_policies, retrieval_scores
        """
        top_k = top_k or self.max_results
        self.stats["total_searches"] += 1
        
        # Canonicalize country names/codes before any filtering
        countries = canonicalize_countries(countries) if countries else countries
        
        # R-7: Expand thesaurus abbreviations in query
        query = self._expand_thesaurus(query)
        
        # R-4: Check query cache
        cache_key = self._cache_key(query, countries, top_k, expand)
        cached = self._cache_get(cache_key)
        if cached is not None:
            self._cache_hits += 1
            return cached
        self._cache_misses += 1
        
        # Step 1: Vector search (semantic)
        vector_results = self._vector_search(query, top_k * 2, countries)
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
        
        # Step 3: Score fusion (adaptive weights based on query characteristics)
        fused = self._fuse_scores(vector_results, keyword_results, query=query)
        
        # Step 3b: Query expansion — only on primary search (expand=True)
        if expand and self.enable_query_expansion:
            expanded_queries = self._expand_query(query)
            for eq in expanded_queries[:self.max_expansion_queries]:
                eq_vector = self._vector_search(eq, top_k, countries)
                eq_keyword = self._keyword_search(eq, countries)
                eq_fused = self._fuse_scores(eq_vector, eq_keyword, query=eq)
                # Merge: keep best score per statement_id
                existing = {s.statement_id: sc for s, sc in fused}
                for stmt, score in eq_fused:
                    if stmt.statement_id not in existing or score > existing[stmt.statement_id]:
                        existing[stmt.statement_id] = score
                        fused = [(s, sc) for s, sc in fused if s.statement_id != stmt.statement_id]
                        fused.append((stmt, score))
                self.stats["query_expansions"] = self.stats.get("query_expansions", 0) + 1
            fused.sort(key=lambda x: x[1], reverse=True)
        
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
        evidence = EvidencePack(
            scenario_facts=[],
            matched_policies=[stmt for stmt, _ in top],
            matched_precedents=[],
            web_context=[],
            retrieval_scores={stmt.statement_id: score for stmt, score in top},
        )
        
        # R-4: Store in cache
        self._cache_put(cache_key, evidence)
        
        return evidence
    
    def _expand_query(self, query: str) -> list:
        """
        Use GPT-4o-mini to generate additional retrieval queries from the scenario.
        Returns 2-3 targeted queries that find documents the original wouldn't match.
        Falls back to empty list on failure (no API key, timeout, etc.).
        
        PRIVACY NOTE: This sends scenario text (truncated to 500 chars) to OpenAI API.
        Disable web_search_enabled and query expansion if strict data isolation is required.
        """
        # Production Quality Mode: no_external_mode disables all external API calls
        if self.no_external_mode:
            logger.debug("No-external mode: skipping query expansion")
            return []
        
        try:
            import os, json as _json
            api_key = os.environ.get("OPENAI_API_KEY", "")
            if not api_key or len(api_key) < 10:
                return []
            from openai import OpenAI
            if not hasattr(self, '_expansion_client') or self._expansion_client is None:
                self._expansion_client = OpenAI(timeout=60.0)
            response = self._expansion_client.chat.completions.create(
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
        """Lazily build the BM25 index from the indexer's loaded statements.
        
        Auto-rebuilds only if the indexer's statement count has grown since
        the last build. Prevents repeated rebuilds in metadata-fallback mode.
        """
        indexer_count = len(self.indexer.id_to_statement)
        if self._bm25_built and indexer_count <= self._bm25_indexer_count:
            return
        try:
            all_stmts = list(self.indexer.id_to_statement.values())
            if not all_stmts:
                all_stmts = self.metadata.get_all_statements()
            if all_stmts:
                self.bm25.index_statements(all_stmts)
                self.stats["bm25_rebuilds"] += 1
                logger.info("BM25 index built with %d statements", len(all_stmts))
            self._bm25_built = True
            self._bm25_indexer_count = indexer_count
        except Exception as e:
            logger.warning("Failed to build BM25 index: %s", e)
            self._bm25_built = True
            self._bm25_indexer_count = indexer_count
    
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
        self.stats["fallback_keyword_searches"] += 1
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
        token_list = list(tokens)[:10]
        # Batch query: single SQL call instead of N individual calls
        try:
            if hasattr(self.metadata, 'conn'):
                where_clauses = []
                params = []
                for token in token_list:
                    pattern = f"%{token}%"
                    where_clauses.append("(subject LIKE ? OR action LIKE ? OR evidence_quote LIKE ?)")
                    params.extend([pattern, pattern, pattern])
                if where_clauses:
                    sql = f"SELECT data_json FROM statements WHERE {' OR '.join(where_clauses)}"
                    cursor = self.metadata.conn.execute(sql, params)
                    all_statements = [self.metadata._row_to_statement(r) for r in cursor.fetchall()]
            else:
                # Fallback for non-SQLite metadata stores
                for token in token_list:
                    matches = self.metadata.search_by_text(token)
                    all_statements.extend(matches)
        except (sqlite3.OperationalError, sqlite3.DatabaseError) as e:
            logger.warning("Keyword search DB error: %s", e)
        except Exception as e:
            logger.debug("Keyword search failed: %s (%s)", e, type(e).__name__)
        
        if countries:
            all_statements = [s for s in all_statements if s.country and canonicalize_country(s.country) in countries]
        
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
    
    def _adaptive_weights(self, query: str) -> tuple:
        """
        Compute query-aware fusion weights.
        
        Short keyword-heavy queries (≤8 words) favor BM25 (exact term match).
        Long semantic queries (>8 words) favor vector (embedding similarity).
        """
        words = query.split()
        word_count = len(words)
        
        # Count domain-specific keywords that BM25 excels at
        domain_terms = {"sovereignty", "treaty", "unclos", "eez", "arctic",
                        "icebreaker", "military", "naval", "patrol", "drilling",
                        "svalbard", "barents", "lomonosov", "continental",
                        "hydrocarbons", "shipping", "permafrost", "indigenous",
                        "nsr", "nwp", "fonop", "clcs", "imo", "sanctions",
                        "territorial", "jurisdiction", "maritime", "fisheries"}
        keyword_hits = sum(1 for w in words if w.lower() in domain_terms)
        
        if word_count <= 8 and keyword_hits >= 2:
            # Short, keyword-rich → favor BM25
            v_weight, k_weight = 0.4, 0.6
        elif word_count > 20:
            # Long scenario text → favor vector
            v_weight, k_weight = 0.8, 0.2
        else:
            # Default balanced
            v_weight, k_weight = self.vector_weight, self.keyword_weight
        
        return v_weight, k_weight

    def _fuse_scores(self, vector_results, keyword_results, query: str = "", k=60):
        """
        Reciprocal Rank Fusion (RRF) — combines ranked lists robustly.
        
        RRF score = sum over lists of: weight / (k + rank_in_list)
        
        k=60 is the standard constant from the original RRF paper (Cormack et al. 2009).
        Unlike linear weighted fusion, RRF is not sensitive to score distribution outliers.
        Uses adaptive weights when query is provided.
        """
        v_weight, k_weight = self._adaptive_weights(query) if query else (self.vector_weight, self.keyword_weight)
        
        all_stmts = {}  # statement_id → PolicyStatement
        
        # Build ranked lists (sorted by score descending)
        vector_sorted = sorted(vector_results, key=lambda x: x[1], reverse=True)
        keyword_sorted = sorted(keyword_results, key=lambda x: x[1], reverse=True)
        
        # Assign ranks (1-indexed)
        vector_ranks = {}
        for rank, (stmt, score) in enumerate(vector_sorted, 1):
            all_stmts[stmt.statement_id] = stmt
            vector_ranks[stmt.statement_id] = rank
        
        keyword_ranks = {}
        for rank, (stmt, score) in enumerate(keyword_sorted, 1):
            all_stmts[stmt.statement_id] = stmt
            keyword_ranks[stmt.statement_id] = rank
        
        # RRF fusion
        fused = []
        for sid, stmt in all_stmts.items():
            rrf_score = 0.0
            if sid in vector_ranks:
                rrf_score += v_weight / (k + vector_ranks[sid])
            if sid in keyword_ranks:
                rrf_score += k_weight / (k + keyword_ranks[sid])
            fused.append((stmt, rrf_score))
        
        fused.sort(key=lambda x: x[1], reverse=True)
        return fused
    
    # ─── R-7: Thesaurus Expansion ─────────────────────────────────────
    
    @staticmethod
    def _expand_thesaurus(query: str) -> str:
        """Expand known abbreviations inline. E.g. 'NSR transit' → 'Northern Sea Route NSR transit'."""
        words = re.split(r'(\W+)', query)
        expansions = []
        for word in words:
            low = word.lower().strip()
            if low in ARCTIC_THESAURUS:
                expansions.append(ARCTIC_THESAURUS[low])
        if expansions:
            return query + " " + " ".join(expansions)
        return query
    
    # ─── R-4: Query Cache ──────────────────────────────────────────────
    
    def _cache_key(self, query: str, countries: list, top_k: int, expand: bool) -> str:
        """Generate deterministic cache key from query parameters."""
        raw = f"{query}|{sorted(countries) if countries else ''}|{top_k}|{expand}"
        return hashlib.sha256(raw.encode()).hexdigest()[:16]
    
    def _cache_get(self, key: str):
        """Return cached result if exists and not expired, else None."""
        entry = self._query_cache.get(key)
        if entry is None:
            return None
        ts, result = entry
        if _time.time() - ts > self._cache_ttl:
            del self._query_cache[key]
            return None
        return result
    
    def _cache_put(self, key: str, result):
        """Store result in cache with LRU eviction."""
        # Evict oldest entries if over max size
        if len(self._query_cache) >= self._cache_max_size:
            oldest_key = min(self._query_cache, key=lambda k: self._query_cache[k][0])
            del self._query_cache[oldest_key]
        self._query_cache[key] = (_time.time(), result)
    
    def invalidate_cache(self):
        """Clear the query cache (call after ingesting new documents)."""
        self._query_cache.clear()
    
    def get_stats(self) -> dict:
        stats = self.stats.copy()
        stats["cache_hits"] = self._cache_hits
        stats["cache_misses"] = self._cache_misses
        stats["cache_size"] = len(self._query_cache)
        return stats
