"""
Configuration — All pipeline config as dataclasses.
Master class PipelineConfig contains all sub-configs.
Includes pricing table, cost estimator, and env-override classmethod.
"""

import os
from dataclasses import dataclass, field
from typing import Dict, List, Any, Optional


# ─── Exception ────────────────────────────────────────────────────────

class StubInProductionError(Exception):
    """Raised when a stub/mock is called in production mode."""
    pass


# ─── Pricing Table (input_per_1M, output_per_1M) ─────────────────────

PRICING = {
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4o": (2.50, 10.00),
    "claude-haiku-4-5-20251001": (0.80, 4.00),
    "claude-sonnet-4-5-20250929": (3.00, 15.00),
    "text-embedding-3-small": (0.02, 0.0),
}


# ─── 1. IngestionConfig ──────────────────────────────────────────────

@dataclass
class IngestionConfig:
    supported_formats: List[str] = field(default_factory=lambda: [
        ".pdf", ".html", ".docx", ".txt", ".json", ".csv", ".xml",
    ])
    chunk_size: int = 1500
    chunk_overlap: int = 200
    max_file_size_mb: int = 50


# ─── 2. ExtractionConfig ─────────────────────────────────────────────

@dataclass
class ExtractionConfig:
    llm_provider: str = "openai"
    llm_model: str = "gpt-4o-mini"
    max_tokens: int = 2048
    temperature: float = 0.0
    use_rule_based_prefilter: bool = True
    extraction_fields: List[str] = field(default_factory=lambda: [
        "subject", "modality", "action", "conditions", "exceptions",
        "jurisdiction_scope", "evidence_quote", "page_section_link",
        "confidence_score",
    ])
    jurisdiction_scopes: List[str] = field(default_factory=lambda: [
        "EEZ", "international_waters", "airspace",
        "territorial_sea", "continental_shelf",
    ])


# ─── 3. IndexingConfig ───────────────────────────────────────────────

@dataclass
class IndexingConfig:
    embedding_model: str = "text-embedding-3-small"
    embedder_type: str = "openai"
    vector_store_type: str = "faiss"
    dimension: int = 1536
    index_path: str = "data/indexes/faiss.index"
    metadata_db_path: str = "data/indexes/metadata.db"
    batch_size: int = 100


# ─── 4. RetrievalConfig ──────────────────────────────────────────────

@dataclass
class RetrievalConfig:
    """Hybrid retrieval configuration.
    
    vector_weight / keyword_weight: base RRF fusion weights (adaptive fusion
        may override these based on query characteristics).
    enable_query_expansion: if True, primary search uses LLM to generate
        additional retrieval queries (requires OpenAI API key; no-ops without).
    max_expansion_queries: cap on expanded queries per primary search (1-3).
    """
    vector_weight: float = 0.7
    keyword_weight: float = 0.3
    max_results: int = 15
    score_threshold: float = 0.001
    enable_reranker: bool = True
    enable_query_expansion: bool = True
    max_expansion_queries: int = 2
    force_pure_python_bm25: bool = False
    no_external_mode: bool = False  # Production Quality Mode: disable all external calls


# ─── 4b. RerankerConfig ────────────────────────────────────────────

@dataclass
class RerankerConfig:
    enabled: bool = True
    model_name: str = "cross-encoder/ms-marco-MiniLM-L-6-v2"


# ─── 5. GenerationConfig ─────────────────────────────────────────────

@dataclass
class GenerationConfig:
    """LLM generation configuration.
    
    temperature: controls randomness in evaluation outputs (0.0 = deterministic,
        higher = more creative). Fact extraction always uses 0.0.
    max_tokens: max output tokens for evaluation and JSON-fix retry calls.
        Fact extraction is capped at min(max_tokens, 1024).
    require_evidence_ids: if True, violation/support must have retrieval evidence IDs
    uncertainty_first: if True, weak/conflicting evidence defaults to uncertain
    """
    llm_provider: str = "openai"
    llm_model: str = "gpt-4o"
    max_tokens: int = 4096
    temperature: float = 0.1
    max_json_retries: int = 3
    strict_citation_check: bool = True
    fact_extraction_provider: str = "openai"
    fact_extraction_model: str = "gpt-4o-mini"
    require_evidence_ids: bool = False  # Production Quality Mode: hard evidence gating
    uncertainty_first: bool = False  # Production Quality Mode: default to uncertain if weak


# ─── 6. LiveContextConfig ────────────────────────────────────────────

@dataclass
class LiveContextConfig:
    web_search_enabled: bool = True
    search_provider: str = "openai"
    search_model: str = "gpt-4o"
    query_generation_model: str = "gpt-4o-mini"
    max_web_results: int = 5
    max_queries_per_scenario: int = 2
    treat_as_authoritative: bool = False
    relevance_threshold: float = 0.5
    search_domains_whitelist: List[str] = field(default_factory=lambda: [
        "defense.gov", "state.gov", "dhs.gov", "arctic-council.org",
        "nato.int", "un.org", "reuters.com", "apnews.com",
    ])
    strict_domain_allowlist: bool = False  # Production Quality Mode: hard reject non-whitelisted domains


# ─── 7. OutputConfig ─────────────────────────────────────────────────

@dataclass
class OutputConfig:
    output_dir: str = "data/outputs"
    formats: List[str] = field(default_factory=lambda: [
        "json", "csv", "markdown",
    ])


# ─── 8. AnalysisConfig ───────────────────────────────────────────────

@dataclass
class AnalysisConfig:
    enable_conflict_detection: bool = True
    conflict_severity_threshold: float = 0.3
    max_conflict_pairs: int = 100
    cascade_depth: int = 3
    enable_precedent_matching: bool = True
    precedent_relevance_threshold: float = 0.2
    max_precedents_per_scenario: int = 5
    pattern_extraction_model: str = "gpt-4o-mini"
    use_precedent_prefilter: bool = True


# ─── 9. BulkIngestionConfig ──────────────────────────────────────────

@dataclass
class BulkIngestionConfig:
    batch_size: int = 50
    checkpoint_path: str = "data/indexes/bulk_checkpoint.json"
    resume_on_restart: bool = True
    extract_precedents: bool = True
    max_retries_per_file: int = 2


# ─── 10. MetadataStoreConfig ─────────────────────────────────────────

@dataclass
class MetadataStoreConfig:
    db_path: str = "data/indexes/metadata.db"
    enable_corrections: bool = True
    max_correction_history: int = 50


# ─── 11. ObservabilityConfig ─────────────────────────────────────────

@dataclass
class ObservabilityConfig:
    log_level: str = "INFO"
    audit_db_path: str = "data/indexes/audit.db"
    enable_cost_tracking: bool = True
    warehouse_db_path: str = "data/indexes/warehouse.db"


# ─── 12. RegionProfileConfig ─────────────────────────────────────────

@dataclass
class RegionProfileConfig:
    arctic_8: List[str] = field(default_factory=lambda: [
        "US", "RU", "CA", "NO", "DK", "FI", "SE", "IS",
    ])


# ─── Master: PipelineConfig ──────────────────────────────────────────

@dataclass
class PipelineConfig:
    ingestion: IngestionConfig = field(default_factory=IngestionConfig)
    extraction: ExtractionConfig = field(default_factory=ExtractionConfig)
    indexing: IndexingConfig = field(default_factory=IndexingConfig)
    retrieval: RetrievalConfig = field(default_factory=RetrievalConfig)
    generation: GenerationConfig = field(default_factory=GenerationConfig)
    live_context: LiveContextConfig = field(default_factory=LiveContextConfig)
    output: OutputConfig = field(default_factory=OutputConfig)
    analysis: AnalysisConfig = field(default_factory=AnalysisConfig)
    bulk_ingestion: BulkIngestionConfig = field(default_factory=BulkIngestionConfig)
    metadata_store: MetadataStoreConfig = field(default_factory=MetadataStoreConfig)
    observability: ObservabilityConfig = field(default_factory=ObservabilityConfig)
    reranker: RerankerConfig = field(default_factory=RerankerConfig)
    region: RegionProfileConfig = field(default_factory=RegionProfileConfig)
    production: bool = False

    # ── from_env ──────────────────────────────────────────────────────

    @classmethod
    def from_env(cls) -> "PipelineConfig":
        """
        Load config with overrides from environment variables.
        Loads .env file via python-dotenv if present.
        """
        try:
            from dotenv import load_dotenv
            load_dotenv()
        except ImportError:
            pass

        cfg = cls()

        # Extraction overrides
        if os.getenv("EXTRACTION_MODEL"):
            cfg.extraction.llm_model = os.environ["EXTRACTION_MODEL"]
        if os.getenv("EXTRACTION_PROVIDER"):
            cfg.extraction.llm_provider = os.environ["EXTRACTION_PROVIDER"]

        # Evaluation / generation overrides
        if os.getenv("EVALUATION_MODEL"):
            cfg.generation.llm_model = os.environ["EVALUATION_MODEL"]
        if os.getenv("EVALUATION_PROVIDER"):
            cfg.generation.llm_provider = os.environ["EVALUATION_PROVIDER"]

        # Embedding overrides
        if os.getenv("EMBEDDING_MODEL"):
            cfg.indexing.embedding_model = os.environ["EMBEDDING_MODEL"]
        if os.getenv("EMBEDDER_TYPE"):
            cfg.indexing.embedder_type = os.environ["EMBEDDER_TYPE"]
        if os.getenv("VECTOR_STORE"):
            cfg.indexing.vector_store_type = os.environ["VECTOR_STORE"]

        # Reranker overrides
        if os.getenv("RERANKER_MODEL"):
            cfg.reranker.model_name = os.environ["RERANKER_MODEL"]
        if os.getenv("RERANKER_ENABLED"):
            cfg.reranker.enabled = os.environ["RERANKER_ENABLED"].lower() in ("1", "true", "yes")

        # BM25 overrides
        if os.getenv("FORCE_PURE_PYTHON_BM25"):
            cfg.retrieval.force_pure_python_bm25 = os.environ["FORCE_PURE_PYTHON_BM25"].lower() in ("1", "true", "yes")

        # Live context overrides
        if os.getenv("WEB_SEARCH_ENABLED"):
            cfg.live_context.web_search_enabled = os.environ["WEB_SEARCH_ENABLED"].lower() in ("1", "true", "yes")
        if os.getenv("WEB_SEARCH_MODEL"):
            cfg.live_context.search_model = os.environ["WEB_SEARCH_MODEL"]
        if os.getenv("WEB_MAX_RESULTS"):
            try:
                cfg.live_context.max_web_results = max(1, min(50, int(os.environ["WEB_MAX_RESULTS"])))
            except (ValueError, TypeError):
                pass  # keep default
        if os.getenv("WEB_MAX_QUERIES"):
            try:
                cfg.live_context.max_queries_per_scenario = max(1, min(10, int(os.environ["WEB_MAX_QUERIES"])))
            except (ValueError, TypeError):
                pass  # keep default
        if os.getenv("WEB_RELEVANCE_THRESHOLD"):
            try:
                cfg.live_context.relevance_threshold = max(0.0, min(1.0, float(os.environ["WEB_RELEVANCE_THRESHOLD"])))
            except (ValueError, TypeError):
                pass  # keep default
        
        # Production Quality Mode overrides
        if os.getenv("NO_EXTERNAL_MODE"):
            cfg.retrieval.no_external_mode = os.environ["NO_EXTERNAL_MODE"].lower() in ("1", "true", "yes")
        if os.getenv("STRICT_DOMAIN_ALLOWLIST"):
            cfg.live_context.strict_domain_allowlist = os.environ["STRICT_DOMAIN_ALLOWLIST"].lower() in ("1", "true", "yes")
        if os.getenv("REQUIRE_EVIDENCE_IDS"):
            cfg.generation.require_evidence_ids = os.environ["REQUIRE_EVIDENCE_IDS"].lower() in ("1", "true", "yes")
        if os.getenv("UNCERTAINTY_FIRST"):
            cfg.generation.uncertainty_first = os.environ["UNCERTAINTY_FIRST"].lower() in ("1", "true", "yes")

        return cfg

    # ── estimate_monthly_cost ─────────────────────────────────────────

    def estimate_monthly_cost(
        self, num_docs: int = 50, scenarios_per_day: int = 10
    ) -> Dict[str, Any]:
        """
        Estimate monthly API cost based on usage assumptions.

        Assumptions per document: ~4000 input tokens extraction, ~1000 output.
        Assumptions per scenario: ~3000 input tokens eval, ~2000 output,
                                  ~1000 input tokens fact extraction, ~500 output,
                                  ~500 tokens embedding.
        """
        days = 30

        def _cost(model: str, input_tok: int, output_tok: int) -> float:
            inp_rate, out_rate = PRICING.get(model, (0.0, 0.0))
            return (input_tok / 1_000_000) * inp_rate + (output_tok / 1_000_000) * out_rate

        # Extraction cost (once per doc)
        extraction_cost = num_docs * _cost(
            self.extraction.llm_model, 4000, 1000
        )

        # Embedding cost (once per doc, ~10 chunks × 500 tokens)
        embedding_cost = num_docs * _cost(
            self.indexing.embedding_model, 5000, 0
        )

        # Evaluation cost (per scenario per day)
        total_scenarios = scenarios_per_day * days
        evaluation_cost = total_scenarios * _cost(
            self.generation.llm_model, 3000, 2000
        )

        # Fact extraction cost
        fact_cost = total_scenarios * _cost(
            self.generation.fact_extraction_model, 1000, 500
        )

        # Web search cost (if enabled)
        web_cost = 0.0
        if self.live_context.web_search_enabled:
            web_cost = total_scenarios * self.live_context.max_queries_per_scenario * _cost(
                self.live_context.search_model, 500, 500
            )

        total = extraction_cost + embedding_cost + evaluation_cost + fact_cost + web_cost

        return {
            "extraction": round(extraction_cost, 4),
            "embedding": round(embedding_cost, 4),
            "evaluation": round(evaluation_cost, 4),
            "fact_extraction": round(fact_cost, 4),
            "web_search": round(web_cost, 4),
            "total_estimated": round(total, 4),
            "assumptions": {
                "num_docs": num_docs,
                "scenarios_per_day": scenarios_per_day,
                "days": days,
            },
        }

    # ── Preset classmethods ───────────────────────────────────────────

    @classmethod
    def budget_config(cls) -> "PipelineConfig":
        """Production defaults — cost-optimized."""
        cfg = cls(production=True)
        cfg.extraction.llm_model = "gpt-4o-mini"
        cfg.generation.llm_model = "gpt-4o"
        cfg.generation.fact_extraction_model = "gpt-4o-mini"
        cfg.live_context.search_model = "gpt-4o"
        cfg.live_context.query_generation_model = "gpt-4o-mini"
        return cfg

    @classmethod
    def premium_config(cls) -> "PipelineConfig":
        """Uses Claude Sonnet for everything."""
        cfg = cls(production=True)
        cfg.extraction.llm_provider = "anthropic"
        cfg.extraction.llm_model = "claude-sonnet-4-5-20250929"
        cfg.generation.llm_provider = "anthropic"
        cfg.generation.llm_model = "claude-sonnet-4-5-20250929"
        cfg.generation.fact_extraction_model = "claude-sonnet-4-5-20250929"
        cfg.analysis.pattern_extraction_model = "claude-sonnet-4-5-20250929"
        return cfg
