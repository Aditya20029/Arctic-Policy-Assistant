"""
Configuration — 14 config blocks + cost estimator
Centralizes all engine settings with environment variable overrides.
"""

import os
from dataclasses import dataclass, field
from typing import Dict, Any, Optional


def _env(key: str, default: str = "") -> str:
    return os.getenv(key, default)


def _env_int(key: str, default: int = 0) -> int:
    return int(os.getenv(key, str(default)))


def _env_float(key: str, default: float = 0.0) -> float:
    return float(os.getenv(key, str(default)))


def _env_bool(key: str, default: bool = False) -> bool:
    return os.getenv(key, str(default)).lower() in ("true", "1", "yes")


# ── 1. General ────────────────────────────────────────────────────────
@dataclass
class GeneralConfig:
    project_name: str = "ARCTIC Policy Analysis Engine"
    version: str = "5.0.0"
    debug: bool = _env_bool("DEBUG", False)
    log_level: str = _env("LOG_LEVEL", "INFO")


# ── 2. API ────────────────────────────────────────────────────────────
@dataclass
class APIConfig:
    host: str = _env("API_HOST", "0.0.0.0")
    port: int = _env_int("API_PORT", 8000)
    workers: int = _env_int("API_WORKERS", 4)
    cors_origins: str = _env("CORS_ORIGINS", "*")


# ── 3. OpenAI ─────────────────────────────────────────────────────────
@dataclass
class OpenAIConfig:
    api_key: str = _env("OPENAI_API_KEY")
    embedding_model: str = _env("EMBEDDING_MODEL", "text-embedding-3-small")
    evaluation_model: str = _env("EVALUATION_MODEL", "gpt-4o")
    extraction_model: str = _env("EXTRACTION_MODEL", "claude-3-haiku-20240307")
    max_tokens: int = _env_int("MAX_TOKENS", 4096)
    temperature: float = _env_float("TEMPERATURE", 0.1)


# ── 4. Ingestion ──────────────────────────────────────────────────────
@dataclass
class IngestionConfig:
    raw_data_dir: str = _env("RAW_DATA_DIR", "data/raw")
    max_file_size_mb: int = _env_int("MAX_FILE_SIZE_MB", 100)
    ocr_enabled: bool = _env_bool("OCR_ENABLED", True)
    supported_formats: str = ".pdf,.docx,.txt,.md,.html,.csv,.json,.xlsx"


# ── 5. Validation ─────────────────────────────────────────────────────
@dataclass
class ValidationConfig:
    check_magic_bytes: bool = True
    check_encoding: bool = True
    check_dedup: bool = True
    max_file_size_bytes: int = 100 * 1024 * 1024


# ── 6. Indexing ────────────────────────────────────────────────────────
@dataclass
class IndexingConfig:
    index_dir: str = _env("INDEX_DIR", "data/indexes")
    faiss_index_file: str = "faiss.index"
    metadata_db_file: str = "metadata.db"
    embedding_dimension: int = 1536
    chunk_size: int = _env_int("CHUNK_SIZE", 512)
    chunk_overlap: int = _env_int("CHUNK_OVERLAP", 64)


# ── 7. Retrieval ──────────────────────────────────────────────────────
@dataclass
class RetrievalConfig:
    vector_weight: float = _env_float("VECTOR_WEIGHT", 0.70)
    keyword_weight: float = _env_float("KEYWORD_WEIGHT", 0.30)
    top_k: int = _env_int("TOP_K", 10)


# ── 8. Analysis ───────────────────────────────────────────────────────
@dataclass
class AnalysisConfig:
    risk_weights: Dict[str, float] = field(default_factory=lambda: {
        "regulatory": 0.20,
        "operational": 0.15,
        "financial": 0.15,
        "reputational": 0.10,
        "legal": 0.15,
        "security": 0.10,
        "compliance": 0.10,
        "strategic": 0.05,
    })


# ── 9. Generation ─────────────────────────────────────────────────────
@dataclass
class GenerationConfig:
    max_retries: int = _env_int("GPT_MAX_RETRIES", 3)
    output_dir: str = _env("OUTPUT_DIR", "data/outputs")


# ── 10. Export ─────────────────────────────────────────────────────────
@dataclass
class ExportConfig:
    formats: str = "json,csv,parquet,markdown"
    output_dir: str = _env("EXPORT_DIR", "data/outputs")


# ── 11. Audit ──────────────────────────────────────────────────────────
@dataclass
class AuditConfig:
    enabled: bool = _env_bool("AUDIT_ENABLED", True)
    log_dir: str = _env("AUDIT_LOG_DIR", "logs")


# ── 12. Analytics ──────────────────────────────────────────────────────
@dataclass
class AnalyticsConfig:
    warehouse_path: str = _env("WAREHOUSE_PATH", "data/indexes/warehouse.db")
    enabled: bool = _env_bool("ANALYTICS_ENABLED", True)


# ── 13. Live Context ──────────────────────────────────────────────────
@dataclass
class LiveContextConfig:
    web_search_enabled: bool = _env_bool("WEB_SEARCH_ENABLED", True)


# ── 14. Dashboard ─────────────────────────────────────────────────────
@dataclass
class DashboardConfig:
    static_dir: str = "src/gui"
    demo_mode: bool = _env_bool("DEMO_MODE", False)


# ── Master Config ─────────────────────────────────────────────────────
@dataclass
class Settings:
    general: GeneralConfig = field(default_factory=GeneralConfig)
    api: APIConfig = field(default_factory=APIConfig)
    openai: OpenAIConfig = field(default_factory=OpenAIConfig)
    ingestion: IngestionConfig = field(default_factory=IngestionConfig)
    validation: ValidationConfig = field(default_factory=ValidationConfig)
    indexing: IndexingConfig = field(default_factory=IndexingConfig)
    retrieval: RetrievalConfig = field(default_factory=RetrievalConfig)
    analysis: AnalysisConfig = field(default_factory=AnalysisConfig)
    generation: GenerationConfig = field(default_factory=GenerationConfig)
    export: ExportConfig = field(default_factory=ExportConfig)
    audit: AuditConfig = field(default_factory=AuditConfig)
    analytics: AnalyticsConfig = field(default_factory=AnalyticsConfig)
    live_context: LiveContextConfig = field(default_factory=LiveContextConfig)
    dashboard: DashboardConfig = field(default_factory=DashboardConfig)


# ── Cost Estimator ────────────────────────────────────────────────────
COST_PER_1K_TOKENS = {
    "gpt-4o": {"input": 0.005, "output": 0.015},
    "gpt-4o-mini": {"input": 0.00015, "output": 0.0006},
    "text-embedding-3-small": {"input": 0.00002, "output": 0.0},
    "claude-3-haiku-20240307": {"input": 0.00025, "output": 0.00125},
}


def estimate_cost(model: str, input_tokens: int, output_tokens: int = 0) -> float:
    """Estimate API cost in USD."""
    rates = COST_PER_1K_TOKENS.get(model, {"input": 0.0, "output": 0.0})
    return (input_tokens / 1000) * rates["input"] + (output_tokens / 1000) * rates["output"]


# Singleton
settings = Settings()
