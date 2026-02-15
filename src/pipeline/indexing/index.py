"""
Layer 4-5: Embedding + Vector Indexing — Phase 4
Embedders (Stub, OpenAI), vector stores (FAISS, Stub), and IndexingEngine orchestrator.
"""

import json
import logging
import os
from typing import Dict, List

from models.schemas import PolicyStatement
from utils.registry import registry

logger = logging.getLogger(__name__)


# ─── 1. StubEmbedder ─────────────────────────────────────────────────

@registry.register("embedder", "stub")
class StubEmbedder:
    """Returns random normalized vectors. For testing without API key."""

    def __init__(self, dimension: int = 1536):
        self.dimension = dimension
        self.calls = 0

    def embed(self, texts: List[str]) -> "np.ndarray":
        import numpy as np
        self.calls += 1
        vectors = np.random.randn(len(texts), self.dimension).astype(np.float32)
        # Normalize for cosine similarity
        norms = np.linalg.norm(vectors, axis=1, keepdims=True)
        norms[norms == 0] = 1  # avoid division by zero
        return vectors / norms


# ─── 2. OpenAIEmbedder ───────────────────────────────────────────────

@registry.register("embedder", "openai")
class OpenAIEmbedder:
    """Calls OpenAI text-embedding-3-small API."""

    def __init__(self, model: str = "text-embedding-3-small", api_key=None, batch_size: int = 100):
        self.model = model
        self.api_key = api_key
        self.batch_size = batch_size
        self._client = None  # lazy init
        self.tokens_used = 0
        self._cache: Dict[str, List[float]] = {}  # text hash → embedding
        self._cache_max = 256
        self.cache_hits = 0

    @property
    def client(self):
        if self._client is None:
            try:
                from openai import OpenAI
                self._client = OpenAI(api_key=self.api_key, timeout=60.0) if self.api_key else OpenAI(timeout=60.0)
            except ImportError:
                raise ImportError("Install openai: pip install openai")
        return self._client

    def embed(self, texts: List[str]) -> "np.ndarray":
        """Embed texts in batches. Returns numpy array of shape (n, dimension).
        Uses an in-memory cache to avoid re-embedding identical texts."""
        import hashlib
        import numpy as np
        
        all_vectors: List[List[float]] = []
        uncached_texts: List[str] = []
        uncached_indices: List[int] = []
        
        # Check cache first
        for i, text in enumerate(texts):
            key = hashlib.md5(text.encode()).hexdigest()
            if key in self._cache:
                all_vectors.append(self._cache[key])
                self.cache_hits += 1
            else:
                all_vectors.append(None)
                uncached_texts.append(text if text.strip() else "empty")
                uncached_indices.append(i)
        
        # Embed only uncached texts
        if uncached_texts:
            embedded = []
            for i in range(0, len(uncached_texts), self.batch_size):
                batch = uncached_texts[i : i + self.batch_size]
                try:
                    response = self.client.embeddings.create(model=self.model, input=batch)
                    batch_vecs = [item.embedding for item in response.data]
                    embedded.extend(batch_vecs)
                    self.tokens_used += response.usage.total_tokens
                except Exception as e:
                    logger.error(f"Embedding batch failed: {e}")
                    embedded.extend([[0.0] * self.dimension] * len(batch))
            
            # Fill in results and update cache
            for j, idx in enumerate(uncached_indices):
                all_vectors[idx] = embedded[j]
                text = texts[idx]
                key = hashlib.md5(text.encode()).hexdigest()
                if len(self._cache) < self._cache_max:
                    self._cache[key] = embedded[j]
        
        arr = np.array(all_vectors, dtype=np.float32)
        norms = np.linalg.norm(arr, axis=1, keepdims=True)
        norms[norms == 0] = 1
        return arr / norms


# ─── 3. SBERTEmbedder ────────────────────────────────────────────────

@registry.register("embedder", "sbert")
class SBERTEmbedder:
    """Local sentence-transformers embedder. Free, no API key needed."""

    def __init__(self, model_name: str = "all-MiniLM-L6-v2", dimension: int = 384):
        self.model_name = model_name
        self.dimension = dimension
        self._model = None  # lazy init
        self.calls = 0

    @property
    def model(self):
        if self._model is None:
            from sentence_transformers import SentenceTransformer
            self._model = SentenceTransformer(self.model_name)
            self.dimension = self._model.get_sentence_embedding_dimension()
        return self._model

    def embed(self, texts: List[str]) -> "np.ndarray":
        import numpy as np
        self.calls += 1
        texts = [t if t.strip() else "empty" for t in texts]
        vectors = self.model.encode(texts, normalize_embeddings=True, show_progress_bar=False)
        return np.array(vectors, dtype=np.float32)


# ─── 4. FAISSVectorStore ─────────────────────────────────────────────

class FAISSVectorStore:
    """Wraps FAISS IndexFlatIP (inner product = cosine on normalized vectors)."""

    def __init__(self, dimension: int = 1536):
        self.dimension = dimension
        self._index = None  # lazy init
        self.id_map: List[str] = []  # index position → statement_id
        self._id_to_pos: Dict[str, int] = {}  # statement_id → index position

    @property
    def index(self):
        if self._index is None:
            try:
                import faiss
                self._index = faiss.IndexFlatIP(self.dimension)
            except ImportError:
                raise ImportError("Install faiss-cpu: pip install faiss-cpu")
        return self._index

    def add(self, vectors: "np.ndarray", ids: List[str]):
        """Add vectors with corresponding statement IDs."""
        import numpy as np
        if len(vectors) == 0:
            return
        vectors = np.ascontiguousarray(vectors, dtype=np.float32)
        start_pos = len(self.id_map)
        self.index.add(vectors)
        for i, sid in enumerate(ids):
            self.id_map.append(sid)
            self._id_to_pos[sid] = start_pos + i

    def search(self, query_vector: "np.ndarray", top_k: int = 15) -> List[tuple]:
        """Search for nearest neighbors. Returns list of (statement_id, score)."""
        import numpy as np
        if len(self.id_map) == 0:
            return []
        query_vector = np.ascontiguousarray(query_vector.reshape(1, -1), dtype=np.float32)
        k = min(top_k, len(self.id_map))
        scores, indices = self.index.search(query_vector, k)
        results = []
        for score, idx in zip(scores[0], indices[0]):
            if idx < 0 or idx >= len(self.id_map):
                continue
            results.append((self.id_map[idx], float(score)))
        return results

    def save(self, path: str):
        """Save FAISS index and ID mapping to disk."""
        import faiss
        os.makedirs(os.path.dirname(path) if os.path.dirname(path) else ".", exist_ok=True)
        faiss.write_index(self.index, path)
        map_path = path + ".ids.json"
        with open(map_path, "w") as f:
            json.dump(self.id_map, f)

    def load(self, path: str):
        """Load FAISS index and ID mapping from disk."""
        import faiss
        self._index = faiss.read_index(path)
        map_path = path + ".ids.json"
        with open(map_path) as f:
            self.id_map = json.load(f)
        self._id_to_pos = {sid: i for i, sid in enumerate(self.id_map)}

    def __len__(self):
        return len(self.id_map)


# ─── 4. StubVectorStore ──────────────────────────────────────────────

class StubVectorStore:
    """In-memory dict with dot-product scores. For testing without FAISS."""

    def __init__(self, dimension: int = 1536):
        self.dimension = dimension
        self.id_map: List[str] = []
        self._vectors: Dict[str, "np.ndarray"] = {}  # id → vector

    def add(self, vectors, ids: List[str]):
        for vec, sid in zip(vectors, ids):
            self._vectors[sid] = vec
            if sid not in self.id_map:
                self.id_map.append(sid)

    def search(self, query_vector, top_k: int = 15) -> List[tuple]:
        """Return all stored IDs with scores based on dot product."""
        import numpy as np
        results = []
        q = query_vector.flatten()
        for sid in self.id_map:
            vec = self._vectors[sid].flatten()
            min_len = min(len(q), len(vec))
            score = float(np.dot(q[:min_len], vec[:min_len]))
            results.append((sid, score))
        results.sort(key=lambda x: x[1], reverse=True)
        return results[:top_k]

    def save(self, path: str):
        os.makedirs(os.path.dirname(path) if os.path.dirname(path) else ".", exist_ok=True)
        with open(path, "w") as f:
            json.dump({"ids": self.id_map}, f)

    def load(self, path: str):
        with open(path) as f:
            data = json.load(f)
        self.id_map = data.get("ids", [])

    def __len__(self):
        return len(self.id_map)


# ─── 5. IndexingEngine — combines embedder + vector store ────────────

class IndexingEngine:
    """
    Layer 4-5: Embedding + Vector Indexing

    Embeds policy statement text, stores in FAISS for similarity search.
    Falls back to stubs if FAISS or OpenAI not available.
    """

    @staticmethod
    def _canon_country(name: str) -> str:
        """Normalize country name/code for filter comparison."""
        from pipeline.retrieval.retrieve import canonicalize_country
        return canonicalize_country(name)

    def __init__(self, config=None):
        self.config = config
        dimension = config.dimension if config else 1536

        # Choose embedder
        self.embedder = self._create_embedder(config)

        # Choose vector store
        self.vector_store = self._create_vector_store(config, dimension)

        # Statement cache: statement_id → PolicyStatement
        self.id_to_statement: Dict[str, PolicyStatement] = {}

        # Stats
        self.stats: Dict[str, int] = {
            "statements_indexed": 0,
            "embedding_calls": 0,
            "searches": 0,
        }

    def _create_embedder(self, config):
        """Create embedder, falling back to stub if imports fail."""
        if config and config.embedder_type == "stub":
            return StubEmbedder(config.dimension if config else 1536)
        if config and config.embedder_type == "sbert":
            try:
                return SBERTEmbedder(
                    model_name=config.embedding_model if config else "all-MiniLM-L6-v2",
                )
            except ImportError:
                logger.warning("sentence-transformers not available, using StubEmbedder")
                return StubEmbedder(config.dimension if config else 1536)
        try:
            from openai import OpenAI
            return OpenAIEmbedder(
                model=config.embedding_model if config else "text-embedding-3-small",
                batch_size=config.batch_size if config else 100,
            )
        except ImportError:
            logger.warning("OpenAI not available, using StubEmbedder")
            return StubEmbedder(config.dimension if config else 1536)

    def _create_vector_store(self, config, dimension: int):
        """Create vector store, falling back to stub if FAISS not available."""
        if config and config.vector_store_type == "stub":
            return StubVectorStore(dimension)
        try:
            import faiss  # noqa: F401
            return FAISSVectorStore(dimension)
        except ImportError:
            logger.warning("FAISS not available, using StubVectorStore")
            return StubVectorStore(dimension)

    def add_statements(self, statements: List[PolicyStatement]) -> int:
        """Embed and index a list of PolicyStatements. Returns count added."""
        if not statements:
            return 0

        # Build text for embedding: combine key fields
        texts: List[str] = []
        ids: List[str] = []
        for s in statements:
            text = f"{s.subject} {s.modality} {s.action}"
            if s.conditions and s.conditions != "none":
                text += f" {s.conditions}"
            if s.jurisdiction_scope:
                text += f" {s.jurisdiction_scope}"
            if s.country:
                text += f" {s.country}"
            texts.append(text)
            ids.append(s.statement_id)
            self.id_to_statement[s.statement_id] = s

        # Embed
        self.stats["embedding_calls"] += 1
        vectors = self.embedder.embed(texts)

        # Index
        self.vector_store.add(vectors, ids)
        self.stats["statements_indexed"] += len(statements)

        return len(statements)

    def search(self, query: str, top_k: int = 15, country_filter: List[str] = None) -> List[tuple]:
        """Search for similar policy statements. Returns list of (PolicyStatement, score)."""
        self.stats["searches"] += 1

        # Embed query
        query_vec = self.embedder.embed([query])[0]

        # Search vector store
        results = self.vector_store.search(query_vec, top_k=top_k * 2 if country_filter else top_k)

        # Map back to PolicyStatements and optionally filter by country
        matched = []
        for sid, score in results:
            if sid not in self.id_to_statement:
                continue
            stmt = self.id_to_statement[sid]
            stmt_country = self._canon_country(stmt.country) if stmt.country else ""
            if country_filter and (not stmt_country or stmt_country not in country_filter):
                continue
            matched.append((stmt, score))

        return matched[:top_k]

    def save(self, path: str = None):
        """Save index and statement cache to disk."""
        path = path or (self.config.index_path if self.config else "data/indexes/faiss.index")
        self.vector_store.save(path)
        # Save statement cache
        cache_path = path + ".statements.json"
        cache = {sid: s.to_dict() for sid, s in self.id_to_statement.items()}
        with open(cache_path, "w") as f:
            json.dump(cache, f)

    def load(self, path: str = None):
        """Load index and statement cache from disk.
        
        Supports two formats:
          1. Standard: flat ID list (.ids.json) + statements cache (.statements.json)
          2. Chunk-based: {chunk_ids, chunk_texts, chunk_metadata} from bulk ingestion
        """
        path = path or (self.config.index_path if self.config else "data/indexes/faiss.index")
        
        ids_path = path + ".ids.json"
        cache_path = path + ".statements.json"
        
        if not os.path.exists(ids_path):
            logger.warning("No index mapping found at %s", ids_path)
            return
        
        with open(ids_path) as f:
            ids_data = json.load(f)
        
        # Detect format: chunk-based (dict with chunk_ids) vs flat list
        if isinstance(ids_data, dict) and "chunk_ids" in ids_data:
            self._load_chunk_format(path, ids_data)
        else:
            # Standard format: flat list of IDs
            self.vector_store.load(path)
            if os.path.exists(cache_path):
                with open(cache_path) as f:
                    cache = json.load(f)
                for sid, data in cache.items():
                    self.id_to_statement[sid] = PolicyStatement(**data)
    
    def _load_chunk_format(self, index_path: str, mapping: dict):
        """Load chunk-based index format from bulk ingestion pipeline."""
        try:
            import faiss
        except ImportError:
            logger.error("faiss not installed — cannot load chunk-based index format")
            return
        
        self.vector_store._index = faiss.read_index(index_path)
        
        chunk_ids = mapping["chunk_ids"]
        chunk_texts = mapping.get("chunk_texts", [])
        chunk_metadata = mapping.get("chunk_metadata", [])
        
        self.vector_store.id_map = chunk_ids
        self.vector_store._id_to_pos = {cid: i for i, cid in enumerate(chunk_ids)}
        
        # Create PolicyStatement objects from chunks
        for i, cid in enumerate(chunk_ids):
            text = chunk_texts[i] if i < len(chunk_texts) else ""
            meta = chunk_metadata[i] if i < len(chunk_metadata) else {}
            
            # Extract key fields from metadata
            jurisdiction = meta.get("jurisdiction", "")
            filename = meta.get("filename", "")
            source_url = meta.get("source_url", "")
            
            # Build a PolicyStatement from the chunk
            stmt = PolicyStatement(
                statement_id=cid,
                doc_id=filename,
                chunk_id=cid,
                subject=filename,
                modality="",
                action=text[:500] if text else "",
                conditions="none",
                exceptions="none",
                jurisdiction_scope="",
                evidence_quote=text[:300] if text else "",
                page_section_link=source_url,
                country=jurisdiction,
                department=meta.get("category", ""),
                agency="",
                policy_type="policy_document",
                binding_level="",
                enforcement_mechanism="",
                confidence_score=1.0,
            )
            self.id_to_statement[cid] = stmt
        
        self.stats["statements_indexed"] = len(chunk_ids)
        logger.info(
            "Loaded chunk-based index: %d vectors, %d statements from %s",
            self.vector_store._index.ntotal, len(self.id_to_statement), index_path,
        )

    def status(self) -> dict:
        return {
            "statements_indexed": len(self.id_to_statement),
            "vector_store_size": len(self.vector_store),
            "embedder_type": type(self.embedder).__name__,
            "vector_store_type": type(self.vector_store).__name__,
            **self.stats,
        }
