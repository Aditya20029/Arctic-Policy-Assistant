"""
Arctic Policy Intelligence Engine — 15-Layer Production Pipeline

Layer 1:   Document Ingestion (PDF, HTML, DOCX, TXT, JSON, CSV, XML)
Layer 2:   Validation Gate (magic bytes, encoding, dedup)
Layer 3:   Version Tracking (SHA-256, SQLite)
Layer 4:   Embedding (OpenAI text-embedding-3-small, 1536d)
Layer 5:   Vector Indexing (FAISS IndexFlatIP, 6600+ vectors)
Layer 6:   API Server (FastAPI + REST)
Layer 7:   Hybrid Retrieval (adaptive fusion + query expansion + BM25 + FAISS + cross-encoder reranker + LiveContextEngine web search)
Layer 8:   Conflict Detection + Precedent Matching
Layer 9:   Risk Scoring (8 weighted dimensions)
Layer 10:  LLM Evaluation (GPT-4o-mini extraction, GPT-4o evaluation)
Layer 11:  Explainability (full reasoning chains)
Layer 12:  Audit Log (SQLite event trail)
Layer 13:  Analytics Warehouse (5 BI tables)
Layer 14:  Export (JSON, CSV, Markdown)
Layer 15:  Client Dashboard (HTML/JS)
"""

import json
import logging
import os
import sys
import time
import uuid
from typing import Callable, Optional

# Ensure src/ is on path
_SRC = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

from config.settings import PipelineConfig
from models.schemas import (
    DocumentMetadata, TextChunk, PolicyStatement, HistoricalPrecedent,
    ScenarioFact, EvidencePack, PolicyEvaluationResult, ConflictRecord,
    ComplianceReport, ScenarioRunResult, CountryProfile,
)

from pipeline.ingestion.ingest import IngestionPipeline
from pipeline.ingestion.validator import DocumentValidator
from pipeline.ingestion.version_tracker import VersionTracker
from pipeline.ingestion.bulk_loader import BulkLoader
from pipeline.ingestion.url_downloader import URLDownloader
from pipeline.ingestion.manifest_builder import ManifestBuilder

from pipeline.extraction.extract import ExtractionPipeline
from pipeline.extraction.pattern_mapper import PatternMapper, StubPatternMapper

from pipeline.indexing.index import IndexingEngine
from pipeline.indexing.metadata_store import SQLiteMetadataStore

from pipeline.retrieval.retrieve import RetrievalEngine
from pipeline.retrieval.reranker import CrossEncoderReranker
from pipeline.retrieval.live_context import LiveContextEngine, StubLiveContext

from pipeline.generation.generate import (
    GenerationEngine, FallbackLLMClient, AnthropicClient, OpenAIClient, StubClient,
)
from pipeline.generation.export import OutputExporter
from pipeline.generation.report_builder import ReportBuilder

from pipeline.analysis.conflict_detector import ConflictDetector
from pipeline.analysis.precedent_matcher import PrecedentMatcher
from pipeline.analysis.compliance_engine import ComplianceEngine
from pipeline.analysis.risk_scorer import RiskScoringEngine
from pipeline.analysis.explainability import ExplainabilityEngine

from utils.audit_log import AuditLog
from utils.analytics_warehouse import AnalyticsWarehouse
from utils.web_search import GPTSearchClient, StubSearchClient

logger = logging.getLogger(__name__)


# ─── Default Country Profiles ─────────────────────────────────

DEFAULT_COUNTRY_PROFILES = [
    CountryProfile(code="US", name="United States",
                   arctic_claims=["EEZ off Alaska", "Continental shelf claims", "Freedom of navigation"],
                   key_policies=["National Strategy for the Arctic Region", "NSPD-66/HSPD-25"],
                   military_posture="Active — Coast Guard, Navy Arctic operations",
                   environmental_stance="Moderate — balances development with protection"),
    CountryProfile(code="RU", name="Russia",
                   arctic_claims=["Northern Sea Route jurisdiction", "Lomonosov Ridge claim", "Largest Arctic coastline"],
                   key_policies=["Russian Arctic Strategy 2035", "NSR Federal Law"],
                   military_posture="Aggressive — largest Arctic military buildup",
                   environmental_stance="Development-focused — resource extraction priority"),
    CountryProfile(code="CA", name="Canada",
                   arctic_claims=["Northwest Passage as internal waters", "Arctic Archipelago sovereignty"],
                   key_policies=["Arctic and Northern Policy Framework", "Arctic Waters Pollution Prevention Act"],
                   military_posture="Moderate — Canadian Rangers, limited naval presence",
                   environmental_stance="Strong — Indigenous rights and environmental protection"),
    CountryProfile(code="NO", name="Norway",
                   arctic_claims=["Svalbard sovereignty", "Barents Sea EEZ", "Continental shelf"],
                   key_policies=["Norway's Arctic Strategy", "Svalbard Treaty obligations"],
                   military_posture="NATO-aligned — increasing Arctic presence",
                   environmental_stance="Balanced — oil/gas with strict environmental standards"),
    CountryProfile(code="DK", name="Denmark",
                   arctic_claims=["Greenland/Faroe self-governance", "Lomonosov Ridge claim", "Hans Island (resolved 2022)"],
                   key_policies=["Kingdom of Denmark Strategy for the Arctic", "Greenland Self-Governance Act"],
                   military_posture="Limited — relies on NATO, Joint Arctic Command",
                   environmental_stance="Strong — emphasis on climate change adaptation"),
    CountryProfile(code="FI", name="Finland",
                   arctic_claims=["No Arctic Ocean coastline", "Arctic Council member", "Barents cooperation"],
                   key_policies=["Finland's Strategy for Arctic Policy", "EU Arctic Policy contributions"],
                   military_posture="NATO member (2023) — increasing Arctic cooperation",
                   environmental_stance="Strong — sustainability and research focus"),
    CountryProfile(code="SE", name="Sweden",
                   arctic_claims=["No Arctic Ocean coastline", "Arctic Council member", "Barents cooperation"],
                   key_policies=["Sweden's Strategy for the Arctic Region"],
                   military_posture="NATO member (2024) — Arctic defense cooperation",
                   environmental_stance="Strong — climate leadership"),
    CountryProfile(code="IS", name="Iceland",
                   arctic_claims=["EEZ around Iceland", "Banana Hole fishing rights", "Arctic Council founding member"],
                   key_policies=["Iceland's Arctic Policy", "Parliamentary Resolution on Arctic"],
                   military_posture="No military — relies on NATO/bilateral agreements",
                   environmental_stance="Strong — marine protection, sustainable fisheries"),
]


class ArcticPolicyEngine:
    """
    Arctic Policy Intelligence Engine v5
    
    Main orchestrator that wires all 15 layers into a single interface.
    
    Usage:
        engine = ArcticPolicyEngine()
        engine.build_knowledge_base("data/raw/US", country="United States")
        result = engine.run_scenario("Russia restricts Northern Sea Route")
        print(result.compliance_report.risk_level)
    """
    
    def __init__(self, config: PipelineConfig = None):
        self.config = config or PipelineConfig.from_env()
        self._run_cache = {}  # run_id → (timestamp, ScenarioRunResult)
        self._run_cache_ttl = 3600  # 1 hour TTL
        self._run_cache_counter = 0  # deterministic cleanup counter
        self._web_timeouts = 0
        self._thread_pool = None  # lazy-init reusable thread pool
        self._country_profiles = {p.code: p for p in DEFAULT_COUNTRY_PROFILES}
        self._nsar_objectives = []
        self._entity_registry = []
        
        # ─── Layer 1-3: Ingestion ──────────────────────────────
        self.validator = DocumentValidator(self.config.ingestion)
        self.ingestion = IngestionPipeline(self.config.ingestion)
        self.version_tracker = VersionTracker(
            db_path=self.config.metadata_store.db_path.replace("metadata.db", "versions.db")
            if self.config.metadata_store.db_path != ":memory:" else ":memory:"
        )
        
        # ─── Layer LLM: Extraction ─────────────────────────────
        self.extractor = ExtractionPipeline(self.config.extraction)
        try:
            self.pattern_mapper = PatternMapper(self.config.analysis)
        except Exception:
            self.pattern_mapper = StubPatternMapper()
        
        # ─── Layer 4-5: Indexing ───────────────────────────────
        self.indexer = IndexingEngine(self.config.indexing)
        self.metadata_store = SQLiteMetadataStore(self.config.metadata_store.db_path)
        
        # Auto-load existing index if available
        idx_path = self.config.indexing.index_path
        ids_path = idx_path + ".ids.json"
        if os.path.exists(idx_path) and os.path.exists(ids_path):
            try:
                self.indexer.load(idx_path)
                logger.info(f"Loaded existing index: {self.indexer.status()['statements_indexed']} statements")
            except Exception as e:
                logger.warning(f"Failed to load index from {idx_path}: {e}")
        
        # ─── Layer 7: Retrieval + Reranker ───────────────────
        reranker = None
        if self.config.reranker.enabled:
            try:
                reranker = CrossEncoderReranker(model_name=self.config.reranker.model_name)
                logger.info(f"Cross-encoder reranker enabled: {self.config.reranker.model_name}")
            except Exception as e:
                logger.warning(f"Reranker init failed ({e}), continuing without reranker")
        
        self.retrieval = RetrievalEngine(
            self.indexer, self.metadata_store, self.config.retrieval, reranker=reranker
        )
        
        # R-5: Eager BM25 index warming — build immediately instead of on first query
        if len(self.indexer.id_to_statement) > 0:
            try:
                self.retrieval._build_bm25_index()
                logger.info("BM25 index warmed at startup (%d statements)", self.retrieval.bm25.corpus_size)
            except Exception as e:
                logger.debug("BM25 warm-up skipped: %s", e)
        
        # ─── Layer 7+: Live Context ───────────────────────────
        try:
            search_client = GPTSearchClient(model=self.config.live_context.search_model)
        except Exception:
            search_client = StubSearchClient()
        
        self.live_context = LiveContextEngine(
            config=self.config.live_context,
            search_client=search_client,
        )
        
        # ─── Layer 10: Generation ──────────────────────────────
        self.generation = GenerationEngine(
            config=self.config.generation,
            live_context_config=self.config.live_context,
        )
        
        # ─── Layer 8-9: Analysis ───────────────────────────────
        self.conflict_detector = ConflictDetector(self.config.analysis)
        self.precedent_matcher = PrecedentMatcher(self.config.analysis)
        self.compliance_engine = ComplianceEngine(self.config.analysis)
        self.risk_scorer = RiskScoringEngine()
        
        # ─── Layer 11: Explainability ──────────────────────────
        self.explainability = ExplainabilityEngine()
        
        # ─── Layer 14: Export ──────────────────────────────────
        self.exporter = OutputExporter(self.config.output)
        self.report_builder = ReportBuilder()
        
        # ─── Layer 12-13: Observability ────────────────────────
        self.audit_log = AuditLog(self.config.observability.audit_db_path)
        self.warehouse = AnalyticsWarehouse(self.config.observability.warehouse_db_path)
        
        # ─── Bulk Loader ───────────────────────────────────────
        self.bulk_loader = BulkLoader(self.config.bulk_ingestion, engine=self)
        
        logger.info(f"ArcticPolicyEngine initialized — extraction: {self.config.extraction.llm_provider}/{self.config.extraction.llm_model}, evaluation: {self.config.generation.llm_provider}/{self.config.generation.llm_model}")
    
    # ─── Configuration Helpers ─────────────────────────────────
    
    def load_nsar_objectives(self, objectives: list):
        """Load National Strategy for the Arctic Region objectives."""
        self._nsar_objectives = objectives
    
    def load_entity_registry(self, entities: list):
        """Load entity registry (agencies, departments, organizations)."""
        self._entity_registry = entities
    
    def load_country_profiles(self, profiles: list):
        """Load or override country profiles."""
        for p in profiles:
            self._country_profiles[p.code] = p
    
    # ─── Manifest Download ─────────────────────────────────────
    
    def download_from_manifest(self, manifest_path: str,
                               download_dir: str = "data/raw") -> dict:
        """
        Download policy documents from a JSON URL manifest.
        
        Args:
            manifest_path: Path to url_manifest.json
            download_dir: Directory to save downloaded files
        
        Returns:
            dict with download statistics
        """
        import json as _json
        with open(manifest_path, "r", encoding="utf-8") as f:
            manifest = _json.load(f)
        
        downloader = URLDownloader(download_dir=download_dir)
        results = downloader.download_all(manifest)
        downloader.save_report(results)
        
        stats = {
            "total": len(results),
            "succeeded": sum(1 for r in results if r["status"] == "success"),
            "failed": sum(1 for r in results if r["status"] == "failed"),
            "skipped": sum(1 for r in results if r["status"] == "skipped"),
        }
        logger.info(f"Download complete: {stats}")
        return stats
    
    def build_manifest(self, docx_dir: str,
                       output_dir: str = "data/manifests") -> str:
        """
        Parse .docx files containing policy URLs into a structured manifest.
        
        Args:
            docx_dir: Directory containing .docx files with URLs
            output_dir: Where to save the manifest JSON
        
        Returns:
            Path to the generated manifest JSON file
        """
        builder = ManifestBuilder(source_dir=docx_dir, output_dir=output_dir)
        path = builder.build_and_save()
        return str(path)
    
    def ingest_from_manifest(self, manifest_path: str,
                             download_dir: str = "data/raw",
                             download: bool = False) -> dict:
        """
        Full pipeline: optionally download, then ingest all files by jurisdiction.
        
        Args:
            manifest_path: Path to url_manifest.json
            download_dir: Directory with downloaded files
            download: If True, download files first
        
        Returns:
            dict with ingestion statistics
        """
        if download:
            self.download_from_manifest(manifest_path, download_dir)
        
        # Ingest each jurisdiction directory
        import json as _json
        with open(manifest_path, "r", encoding="utf-8") as f:
            manifest = _json.load(f)
        
        # Map jurisdictions to country names
        jurisdiction_map = {
            "Iceland": "Iceland", "Norway": "Norway", "Russia": "Russia",
            "Sweden": "Sweden", "USA": "United States", "Arctic Council": "",
            "NATO": "", "EU": "", "Nordic": "", "International": "",
        }
        
        total_stats = {
            "jurisdictions_processed": 0, "files_found": 0,
            "files_processed": 0, "statements_extracted": 0,
        }
        
        # Get unique jurisdictions from manifest
        jurisdictions = set(e.get("jurisdiction", "other") for e in manifest)
        
        for jurisdiction in sorted(jurisdictions):
            import re
            safe_name = re.sub(r"[^\w\-]", "_", jurisdiction)
            dir_path = os.path.join(download_dir, safe_name)
            if not os.path.isdir(dir_path):
                continue
            
            country = jurisdiction_map.get(jurisdiction, "")
            logger.info(f"Ingesting jurisdiction: {jurisdiction} ({dir_path})")
            
            stats = self.build_knowledge_base(
                source_dir=dir_path,
                country=country,
                source_type="policy",
                department=jurisdiction,
            )
            total_stats["jurisdictions_processed"] += 1
            total_stats["files_found"] += stats.get("files_found", 0)
            total_stats["files_processed"] += stats.get("files_processed", 0)
            total_stats["statements_extracted"] += stats.get("statements_extracted", 0)
        
        logger.info(f"Manifest ingestion complete: {total_stats}")
        return total_stats
    
    # ─── Layers 1-5: Knowledge Base Construction ───────────────
    
    def build_knowledge_base(self, source_dir: str, source_type: str = "",
                             country: str = "", department: str = "",
                             extract_precedents: bool = True) -> dict:
        """
        Full ingestion pipeline: Parse → Validate → Version → Extract → Index
        
        Args:
            source_dir: directory containing policy documents
            source_type: type label (e.g., "policy", "treaty")
            country: country name for all docs in this directory
            department: department name
            extract_precedents: also extract historical precedents
        
        Returns:
            dict with processing statistics
        """
        stats = {
            "files_found": 0,
            "files_processed": 0,
            "files_skipped": 0,
            "files_failed": 0,
            "chunks_created": 0,
            "statements_extracted": 0,
            "precedents_extracted": 0,
        }
        
        if not os.path.isdir(source_dir):
            logger.error(f"Source directory not found: {source_dir}")
            return stats
        
        # Collect all supported files
        supported = set(self.config.ingestion.supported_formats)
        files = []
        for root, dirs, filenames in os.walk(source_dir):
            for fn in filenames:
                ext = os.path.splitext(fn)[1].lower()
                if ext in supported:
                    files.append(os.path.join(root, fn))
        
        stats["files_found"] = len(files)
        logger.info(f"Found {len(files)} files in {source_dir}")
        
        for filepath in files:
            try:
                # Layer 2: Validate
                validation = self.validator.validate(filepath)
                if not validation.valid:
                    logger.warning(f"Skipping invalid file {filepath}: {validation.reasons}")
                    stats["files_skipped"] += 1
                    continue
                
                # Layer 1: Parse
                metadata = DocumentMetadata(
                    filename=os.path.basename(filepath),
                    source_type=source_type,
                    country=country,
                    department=department,
                    title=os.path.basename(filepath),
                    document_class=source_type or "policy",
                )
                chunks = self.ingestion.parse(filepath, metadata)
                stats["chunks_created"] += len(chunks)
                
                if not chunks:
                    logger.warning(f"No chunks from {filepath}")
                    stats["files_skipped"] += 1
                    continue
                
                # Layer 3: Version
                self.version_tracker.track(filepath, metadata.doc_id, validation.file_hash)
                
                # Layer LLM: Extract policy statements
                statements = self.extractor.extract_from_chunks(chunks)
                for s in statements:
                    s.country = country
                    s.department = department
                    s.doc_id = metadata.doc_id
                stats["statements_extracted"] += len(statements)
                
                # Layer LLM: Extract precedents
                if extract_precedents and self.pattern_mapper:
                    try:
                        precedents = self.pattern_mapper.extract(chunks)
                        if precedents:
                            self.precedent_matcher.load_precedents(precedents)
                        stats["precedents_extracted"] += len(precedents)
                    except Exception as e:
                        logger.warning(f"Precedent extraction failed for {filepath}: {e}")
                
                # Layer 4-5: Embed + Index
                if statements:
                    self.indexer.add_statements(statements)
                    self.metadata_store.store_statements(statements)
                
                stats["files_processed"] += 1
                
                # Layer 12: Audit
                self.audit_log.log_event("ingestion", "file_processed", {
                    "filename": os.path.basename(filepath),
                    "country": country,
                    "chunks": len(chunks),
                    "statements": len(statements),
                })
                
            except Exception as e:
                logger.error(f"Failed to process {filepath}: {e}")
                stats["files_failed"] += 1
                self.audit_log.log_event("ingestion", "file_failed", {
                    "filename": os.path.basename(filepath),
                    "error": str(e)[:200],
                }, status="error")
        
        logger.info(f"Knowledge base build complete: {stats}")
        return stats
    
    def build_knowledge_base_file(self, filepath: str, source_type: str = "",
                                  country: str = "", department: str = "",
                                  extract_precedents: bool = True) -> dict:
        """
        Ingest a single file through the full pipeline.
        
        Used by BulkLoader to process individual files without requiring
        a directory wrapper.
        """
        stats = {
            "files_found": 1, "files_processed": 0, "files_skipped": 0,
            "files_failed": 0, "chunks_created": 0, "statements_extracted": 0,
            "precedents_extracted": 0,
        }
        
        if not os.path.isfile(filepath):
            logger.error(f"File not found: {filepath}")
            stats["files_failed"] = 1
            return stats
        
        try:
            validation = self.validator.validate(filepath)
            if not validation.valid:
                logger.warning(f"Skipping invalid file {filepath}: {validation.reasons}")
                stats["files_skipped"] = 1
                return stats
            
            metadata = DocumentMetadata(
                filename=os.path.basename(filepath),
                source_type=source_type,
                country=country,
                department=department,
                title=os.path.basename(filepath),
                document_class=source_type or "policy",
            )
            chunks = self.ingestion.parse(filepath, metadata)
            stats["chunks_created"] = len(chunks)
            
            if not chunks:
                logger.warning(f"No chunks from {filepath}")
                stats["files_skipped"] = 1
                return stats
            
            self.version_tracker.track(filepath, metadata.doc_id, validation.file_hash)
            
            statements = self.extractor.extract_from_chunks(chunks)
            for s in statements:
                s.country = country
                s.department = department
                s.doc_id = metadata.doc_id
            stats["statements_extracted"] = len(statements)
            
            if extract_precedents and self.pattern_mapper:
                try:
                    precedents = self.pattern_mapper.extract(chunks)
                    if precedents:
                        self.precedent_matcher.load_precedents(precedents)
                    stats["precedents_extracted"] = len(precedents)
                except Exception as e:
                    logger.warning(f"Precedent extraction failed for {filepath}: {e}")
            
            if statements:
                self.indexer.add_statements(statements)
                self.metadata_store.store_statements(statements)
            
            stats["files_processed"] = 1
            
            self.audit_log.log_event("ingestion", "file_processed", {
                "filename": os.path.basename(filepath),
                "country": country,
                "chunks": len(chunks),
                "statements": len(statements),
            })
            
        except Exception as e:
            logger.error(f"Failed to process {filepath}: {e}")
            stats["files_failed"] = 1
            self.audit_log.log_event("ingestion", "file_failed", {
                "filename": os.path.basename(filepath),
                "error": str(e)[:200],
            }, status="error")
        
        return stats
    
    # ─── Bulk Ingestion ────────────────────────────────────────
    
    def bulk_ingest(self, source_dir: str, country: str = "",
                    source_type: str = "", department: str = "") -> dict:
        """Batch process a large directory with checkpoint/resume."""
        return self.bulk_loader.process_directory(
            source_dir, country=country, source_type=source_type, department=department
        )
    
    # ─── Parallel Retrieval (web + FAISS/BM25) ─────────────────
    
    def _parallel_retrieve(self, scenario_prompt: str, countries: list,
                           enable_web_search: bool, latencies: dict,
                           extra_queries: list = None):
        """
        Run web search concurrently with FAISS+BM25 retrieval.
        
        Architecture:
          - Web search: routed through LiveContextEngine (whitelist, filtering, scoring)
          - Local retrieval: runs on main thread (SQLite requires same thread)
          - Both execute in parallel via ThreadPoolExecutor
        
        Returns:
            (evidence_pack, web_context_list, updated_latencies)
        """
        from concurrent.futures import ThreadPoolExecutor
        
        if self._thread_pool is None:
            self._thread_pool = ThreadPoolExecutor(max_workers=2)
        
        # ── Async web search runs on a background thread ──────────
        def _run_async_web_search():
            # Production Quality Mode: no_external_mode disables web search
            no_external = self.config.retrieval.no_external_mode if hasattr(self.config.retrieval, 'no_external_mode') else False
            effective_web = enable_web_search and self.config.live_context.web_search_enabled and not no_external
            if not effective_web:
                if no_external:
                    logger.debug("No-external mode: skipping web search")
                return [], 0.0
            t = time.time()
            try:
                # Route through LiveContextEngine for whitelist, relevance
                # filtering, scoring, and dedup
                results = self.live_context.search(scenario_prompt)
                return results, round(time.time() - t, 3)
            except Exception as e:
                logger.warning(f"Web search failed: {e}")
                return [], round(time.time() - t, 3)
        
        # Fire web search on reusable thread pool
        web_future = self._thread_pool.submit(_run_async_web_search)
        
        # Local retrieval runs on main thread (safe for SQLite/BM25)
        t0 = time.time()
        # Global search (all countries) — expand=True for primary search only
        evidence = self.retrieval.search(scenario_prompt, countries, expand=True)
        
        # Fact-based retrieval — use extracted facts as additional queries
        # True best-score merge: keep policy, update score if higher
        policy_map = {p.statement_id: p for p in evidence.matched_policies}
        for eq in (extra_queries or [])[:3]:
            extra_ev = self.retrieval.search(eq, countries, top_k=5)
            for policy in extra_ev.matched_policies:
                sid = policy.statement_id
                new_score = extra_ev.retrieval_scores.get(sid, 0.0)
                if sid not in policy_map:
                    policy_map[sid] = policy
                    evidence.retrieval_scores[sid] = new_score
                elif new_score > evidence.retrieval_scores.get(sid, 0.0):
                    evidence.retrieval_scores[sid] = new_score
        
        # Per-country targeted retrieval — find policies specific to each country
        for country in countries[:4]:  # Top 4 countries to limit latency
            country_evidence = self.retrieval.search(
                scenario_prompt, countries=[country], top_k=5
            )
            for policy in country_evidence.matched_policies:
                sid = policy.statement_id
                new_score = country_evidence.retrieval_scores.get(sid, 0.0)
                if sid not in policy_map:
                    policy_map[sid] = policy
                    evidence.retrieval_scores[sid] = new_score
                elif new_score > evidence.retrieval_scores.get(sid, 0.0):
                    evidence.retrieval_scores[sid] = new_score
        
        # ── Re-sort merged results by best score, truncate ──
        all_policies = list(policy_map.values())
        all_policies.sort(
            key=lambda p: evidence.retrieval_scores.get(p.statement_id, 0.0),
            reverse=True,
        )
        evidence.matched_policies = all_policies[:30]
        
        latencies["retrieve"] = round(time.time() - t0, 3)
        
        # Collect web results (bounded wait — 30s max to allow retries, then abandon)
        try:
            web_results, web_time = web_future.result(timeout=30)
        except Exception as e:
            logger.warning(f"Web search timed out or failed: {e}")
            web_results, web_time = [], 0.0
            self._web_timeouts += 1
        latencies["web_search"] = web_time
        
        # Web results are already LiveContextResult objects from LiveContextEngine
        web_context = web_results if web_results else []
        
        logger.info(
            f"Parallel retrieve: {len(evidence.matched_policies)} policies + "
            f"{len(web_context)} web results "
            f"(retrieve={latencies['retrieve']}s, web={latencies['web_search']}s)"
        )
        
        return evidence, web_context, latencies
    
    # ─── Layers 6-15: Scenario Evaluation ──────────────────────
    
    def run_scenario(self, scenario_prompt: str,
                     countries: list = None,
                     enable_web_search: bool = True) -> ScenarioRunResult:
        """
        Full scenario evaluation — Layers 7 through 15.
        
        Flow:
          1. ASYNC: Web search (OpenAI responses API) fires concurrently
          2. SYNC:  FAISS + BM25 hybrid retrieval runs in parallel
          3. MERGE: Combine web results + retrieval results
          4. GPT:   LLM synthesizes best answer from all combined evidence
        
        Args:
            scenario_prompt: free-text scenario description
            countries: list of country names to analyze (default: all Arctic 8)
            enable_web_search: whether to enrich with live web context
        
        Returns:
            ScenarioRunResult with evaluations, compliance report, conflicts,
            precedents, risk scores, reasoning chains, and stage latencies
        """
        run_id = str(uuid.uuid4())
        latencies = {}
        countries = countries or [
            "United States", "Russia", "Canada", "Norway",
            "Denmark", "Finland", "Sweden", "Iceland"
        ]
        
        self.audit_log.log_event("evaluation", "scenario_started", {
            "run_id": run_id,
            "scenario": scenario_prompt[:200],
            "countries": countries,
        }, run_id=run_id)
        
        # ─── Layer 10a: Extract Facts First (drives better retrieval) ──
        t0 = time.time()
        facts = self.generation._extract_facts(scenario_prompt)
        latencies["fact_extraction"] = round(time.time() - t0, 3)
        
        # Build fact-based retrieval queries (replaces separate query expansion API call)
        fact_queries = [f.action[:200] for f in facts if f.action and len(f.action) > 20]
        
        # ─── Layer 7: Async Web Search + Retrieval (parallel) ────
        evidence, web_context, latencies = self._parallel_retrieve(
            scenario_prompt, countries, enable_web_search, latencies,
            extra_queries=fact_queries,
        )
        evidence.web_context = [
            ctx.to_dict() if hasattr(ctx, 'to_dict') else ctx
            for ctx in web_context
        ]
        
        # ─── Layer 10b: GPT Evaluation from Combined Evidence ────
        t0 = time.time()
        run_result = self.generation.run_scenario(
            scenario_prompt, evidence, countries=countries, prefetched_facts=facts
        )
        run_result.run_id = run_id
        run_result.scenario_prompt = scenario_prompt
        run_result.countries_analyzed = countries
        run_result.web_references = getattr(evidence, 'web_context', []) or []
        latencies["evaluate"] = round(time.time() - t0, 3)
        
        # ─── Confidence Calibration ────────────────────────────
        self._calibrate_confidence(run_result.evaluations, evidence)
        
        # ─── Layer 8: Conflict Detection ──────────────────────
        t0 = time.time()
        conflicts = self.conflict_detector.detect(run_result.evaluations)
        run_result.policy_conflicts = [
            c.to_dict() if hasattr(c, 'to_dict') else c.__dict__
            for c in conflicts
        ]
        latencies["conflict_detection"] = round(time.time() - t0, 3)
        
        # ─── Layer 8: Precedent Matching ──────────────────────
        t0 = time.time()
        precedents = self.precedent_matcher.match(scenario_prompt, countries)
        run_result.precedents_matched = precedents
        latencies["precedent_matching"] = round(time.time() - t0, 3)
        
        # ─── Layer 9: Risk Scoring ────────────────────────────
        t0 = time.time()
        risk = self.risk_scorer.score(run_result.evaluations, conflicts, precedents)
        latencies["risk_scoring"] = round(time.time() - t0, 3)
        
        # ─── Layer 11: Explainability ─────────────────────────
        t0 = time.time()
        chains = self.explainability.build_chains(run_result)
        latencies["explainability"] = round(time.time() - t0, 3)
        
        # ─── Compliance Report Assembly ───────────────────────
        t0 = time.time()
        report = self.compliance_engine.assemble(
            run_result.evaluations, conflicts, precedents, risk, run_id=run_id
        )
        run_result.compliance_report = report
        latencies["compliance_report"] = round(time.time() - t0, 3)
        
        # Set latencies
        run_result.stage_latencies = latencies
        
        # ─── Layer 12: Audit ──────────────────────────────────
        self.audit_log.log_event("evaluation", "scenario_complete", {
            "run_id": run_id,
            "risk_level": report.risk_level,
            "risk_score": report.risk_score,
            "violations": report.total_violations,
            "supports": report.total_supports,
            "conflicts": len(conflicts),
            "precedents": len(precedents),
        }, run_id=run_id)
        
        # ─── Layer 13: Analytics Warehouse ────────────────────
        try:
            self.warehouse.record_run(run_result)
        except Exception as e:
            logger.warning(f"Warehouse recording failed: {e}")
        
        # Cache result with timestamp
        self._run_cache[run_id] = (time.time(), run_result)
        
        # Deterministic cleanup: evict stale entries every 10 runs
        self._run_cache_counter += 1
        if self._run_cache_counter % 10 == 0 and len(self._run_cache) > 10:
            now = time.time()
            self._run_cache = {k: v for k, v in self._run_cache.items() if now - v[0] < self._run_cache_ttl}
        
        return run_result
    
    def run_scenario_streaming(self, scenario_prompt: str,
                               countries: list = None,
                               enable_web_search: bool = True):
        """
        Generator version of run_scenario() that yields progress dicts.
        
        Used by the SSE endpoint to stream stage-by-stage progress without
        duplicating the pipeline logic.
        
        Yields dicts with 'stage' key indicating progress:
          facts, facts_done, retrieval, retrieval_done, evaluation,
          eval_item, evaluation_done, analysis, complete, error
        """
        run_id = str(uuid.uuid4())
        latencies = {}
        countries = countries or [
            "United States", "Russia", "Canada", "Norway",
            "Denmark", "Finland", "Sweden", "Iceland"
        ]
        
        self.audit_log.log_event("evaluation", "scenario_started", {
            "run_id": run_id,
            "scenario": scenario_prompt[:200],
            "countries": countries,
        }, run_id=run_id)
        
        # Stage 1: Fact extraction
        yield {"stage": "facts", "message": "Extracting scenario facts..."}
        t0 = time.time()
        facts = self.generation._extract_facts(scenario_prompt)
        latencies["fact_extraction"] = round(time.time() - t0, 3)
        fact_dicts = [
            {"step_number": f.step_number, "action": f.action, "actor": f.actor, "location": f.location}
            for f in facts
        ]
        yield {"stage": "facts_done", "facts": fact_dicts, "time": latencies["fact_extraction"]}
        
        # Stage 2: Retrieval
        yield {"stage": "retrieval", "message": "Searching knowledge base..."}
        fact_queries = [f.action[:200] for f in facts if f.action and len(f.action) > 20]
        evidence, web_context, latencies = self._parallel_retrieve(
            scenario_prompt, countries, enable_web_search, latencies,
            extra_queries=fact_queries,
        )
        evidence.web_context = [
            ctx.to_dict() if hasattr(ctx, 'to_dict') else ctx
            for ctx in web_context
        ]
        # Build source lists for frontend
        policy_sources = []
        for p in evidence.matched_policies[:20]:
            policy_sources.append({
                "doc_id": p.doc_id or "",
                "country": p.country or "",
                "department": p.department or "",
                "subject": (p.subject or "")[:100],
                "action": (p.action or "")[:150],
                "evidence_quote": (p.evidence_quote or "")[:200],
                "score": round(evidence.retrieval_scores.get(p.statement_id, 0), 4),
            })
        web_source_list = []
        for ctx in web_context[:10]:
            if hasattr(ctx, 'to_dict'):
                cd = ctx.to_dict()
            elif isinstance(ctx, dict):
                cd = ctx
            else:
                cd = {}
            web_source_list.append({
                "title": cd.get("title", ""),
                "url": cd.get("url", ""),
                "snippet": (cd.get("snippet", "") or "")[:200],
                "source_domain": cd.get("source_domain", ""),
            })
        yield {
            "stage": "retrieval_done",
            "policies_found": len(evidence.matched_policies),
            "web_sources": len(web_context),
            "time_kb": round(latencies.get("retrieve", 0), 2),
            "time_web": round(latencies.get("web_search", 0), 2),
            "time": round(latencies.get("retrieve", 0) + latencies.get("web_search", 0), 2),
            "policy_sources": policy_sources,
            "web_source_list": web_source_list,
        }
        
        # Stage 3: Evaluation
        yield {"stage": "evaluation", "message": "Evaluating against policies..."}
        t0 = time.time()
        run_result = self.generation.run_scenario(
            scenario_prompt, evidence, countries=countries, prefetched_facts=facts
        )
        run_result.run_id = run_id
        run_result.scenario_prompt = scenario_prompt
        run_result.countries_analyzed = countries
        run_result.web_references = getattr(evidence, 'web_context', []) or []
        latencies["evaluate"] = round(time.time() - t0, 3)
        
        # Stream each evaluation
        for ev in run_result.evaluations:
            ev_dict = ev.to_dict() if hasattr(ev, 'to_dict') else ev.__dict__
            yield {"stage": "eval_item", "evaluation": ev_dict}
        
        yield {"stage": "evaluation_done", "total_evals": len(run_result.evaluations), "time": latencies["evaluate"]}
        
        # Stage 4: Analysis
        yield {"stage": "analysis", "message": "Detecting conflicts and scoring risk..."}
        
        self._calibrate_confidence(run_result.evaluations, evidence)
        
        t0 = time.time()
        conflicts = self.conflict_detector.detect(run_result.evaluations)
        run_result.policy_conflicts = [
            c.to_dict() if hasattr(c, 'to_dict') else c.__dict__ for c in conflicts
        ]
        latencies["conflict_detection"] = round(time.time() - t0, 3)
        
        t0 = time.time()
        precedents = self.precedent_matcher.match(scenario_prompt, countries)
        run_result.precedents_matched = precedents
        latencies["precedent_matching"] = round(time.time() - t0, 3)
        
        t0 = time.time()
        risk = self.risk_scorer.score(run_result.evaluations, conflicts, precedents)
        latencies["risk_scoring"] = round(time.time() - t0, 3)
        
        t0 = time.time()
        chains = self.explainability.build_chains(run_result)
        latencies["explainability"] = round(time.time() - t0, 3)
        
        t0 = time.time()
        report = self.compliance_engine.assemble(
            run_result.evaluations, conflicts, precedents, risk, run_id=run_id
        )
        run_result.compliance_report = report
        latencies["compliance_report"] = round(time.time() - t0, 3)
        
        run_result.stage_latencies = latencies
        run_result.cost_breakdown = self.generation.get_costs()
        
        # Audit + cache + warehouse
        self.audit_log.log_event("evaluation", "scenario_complete", {
            "run_id": run_id,
            "risk_level": report.risk_level,
            "risk_score": report.risk_score,
            "violations": report.total_violations,
            "supports": report.total_supports,
            "conflicts": len(conflicts),
            "precedents": len(precedents),
        }, run_id=run_id)
        
        try:
            self.warehouse.record_run(run_result)
        except Exception as e:
            logger.warning(f"Warehouse recording failed: {e}")
        
        self._run_cache[run_id] = (time.time(), run_result)
        self._run_cache_counter += 1
        if self._run_cache_counter % 10 == 0 and len(self._run_cache) > 10:
            now = time.time()
            self._run_cache = {k: v for k, v in self._run_cache.items() if now - v[0] < self._run_cache_ttl}
        
        yield {"stage": "complete", "result": run_result.to_dict()}
    
    # ─── Export ────────────────────────────────────────────────
    
    def export(self, run_result: ScenarioRunResult) -> dict:
        """Layer 14: Export run results to all configured formats."""
        return self.exporter.export(run_result)
    
    def build_report(self, run_result: ScenarioRunResult) -> str:
        """Generate a Markdown compliance briefing."""
        return self.report_builder.build(run_result)
    
    # ─── Confidence Calibration ──────────────────────────────
    
    def _calibrate_confidence(self, evaluations: list, evidence):
        """
        Post-process LLM confidence scores based on evidence quality.
        
        Adjustments:
          - Boost if evaluation's country has high-scoring KB matches
          - Penalize if no KB evidence was found for that country
          - Boost if multiple citations provided
          - Cap at 0.95 max (nothing is 100% certain)
        """
        # Build country → max retrieval score map
        country_scores = {}
        if evidence and evidence.matched_policies:
            for policy in evidence.matched_policies:
                c = policy.country or ""
                score = evidence.retrieval_scores.get(policy.statement_id, 0.0)
                if c not in country_scores or score > country_scores[c]:
                    country_scores[c] = score
        
        for ev in evaluations:
            raw = ev.confidence
            country = ev.country or ""
            
            # Evidence quality adjustment
            if country in country_scores:
                kb_score = country_scores[country]
                if kb_score > 0.5:
                    raw = min(raw * 1.1, 0.95)  # Boost for strong KB match
                elif kb_score > 0.3:
                    pass  # No adjustment for moderate match
            else:
                # No KB evidence for this country — penalize slightly
                if raw > 0.7:
                    raw = raw * 0.9
            
            # Citation quality adjustment
            citations = ev.citations if hasattr(ev, 'citations') else []
            if len(citations) >= 2:
                raw = min(raw * 1.05, 0.95)  # Multiple citations = more reliable
            elif not citations:
                raw = raw * 0.95  # No citations = less reliable
            
            # Clamp
            ev.confidence = round(max(min(raw, 0.95), 0.05), 3)
    
    # ─── Corrections ──────────────────────────────────────────
    
    def apply_correction(self, statement_id: str, field_name: str,
                         new_value: str, reviewer: str = "", note: str = ""):
        """Apply a human correction to a policy statement."""
        result = self.metadata_store.apply_correction(
            statement_id, field_name, new_value, reviewer, note
        )
        if result:
            self.audit_log.log_event("correction", "applied", {
                "statement_id": statement_id,
                "field": field_name,
                "new_value": new_value[:100],
                "reviewer": reviewer,
            })
        return result
    
    def get_correction_history(self, statement_id: str):
        """Get correction history for a statement."""
        return self.metadata_store.get_correction_history(statement_id)
    
    # ─── Run History ──────────────────────────────────────────
    
    def get_run(self, run_id: str) -> Optional[ScenarioRunResult]:
        """Retrieve a cached run result, or summary from warehouse."""
        if run_id in self._run_cache:
            timestamp, result = self._run_cache[run_id]
            # Check if still valid
            if time.time() - timestamp < self._run_cache_ttl:
                return result
            else:
                del self._run_cache[run_id]  # evict stale entry
        # Fallback: check warehouse for persisted run summary
        detail = self.warehouse.get_run_detail(run_id)
        if detail and detail.get("run"):
            return None  # Full ScenarioRunResult not available, only summary
        return None
    
    def list_runs(self) -> list:
        """List all runs — merges in-memory cache with persisted warehouse history."""
        seen = set()
        runs = []
        # In-memory cache first (most recent, full detail)
        for rid, cached_entry in self._run_cache.items():
            _, result = cached_entry  # unpack (timestamp, result)
            report = result.compliance_report
            runs.append({
                "run_id": rid,
                "scenario": result.scenario_prompt[:100] if result.scenario_prompt else "",
                "risk_level": report.risk_level if report else "unknown",
                "risk_score": report.risk_score if report else 0,
                "violations": report.total_violations if report else 0,
                "timestamp": result.timestamp if hasattr(result, 'timestamp') else "",
            })
            seen.add(rid)
        # Warehouse (persistent across restarts)
        try:
            trend = self.warehouse.get_risk_trend(limit=50)
            for row in trend:
                rid = row.get("run_id", "")
                if rid and rid not in seen:
                    runs.append({
                        "run_id": rid,
                        "scenario": row.get("scenario", "")[:100] if row.get("scenario") else "",
                        "risk_level": row.get("risk_level", "unknown"),
                        "risk_score": row.get("risk_score", 0),
                        "violations": row.get("total_violations", 0),
                        "timestamp": row.get("timestamp", ""),
                    })
                    seen.add(rid)
        except Exception as e:
            logger.warning(f"Warehouse query failed: {e}")
        return runs
    
    def diff_runs(self, run_a_id: str, run_b_id: str) -> dict:
        """Compare two scenario runs."""
        entry_a = self._run_cache.get(run_a_id)
        entry_b = self._run_cache.get(run_b_id)
        if not entry_a or not entry_b:
            return {"error": "Run not found"}
        
        _, a = entry_a  # unpack (timestamp, result)
        _, b = entry_b
        report_a = a.compliance_report
        report_b = b.compliance_report
        
        return {
            "run_a": {"id": run_a_id, "risk": report_a.risk_level if report_a else "unknown",
                      "violations": report_a.total_violations if report_a else 0},
            "run_b": {"id": run_b_id, "risk": report_b.risk_level if report_b else "unknown",
                      "violations": report_b.total_violations if report_b else 0},
            "risk_delta": (report_a.risk_score if report_a else 0) - (report_b.risk_score if report_b else 0),
            "violation_delta": (report_a.total_violations if report_a else 0) - (report_b.total_violations if report_b else 0),
        }
    
    # ─── Country Analysis ─────────────────────────────────────
    
    def get_country_patterns(self, country: str) -> dict:
        """Get all indexed statements for a country."""
        statements = self.metadata_store.search_by_country(country)
        return {
            "country": country,
            "total_statements": len(statements),
            "statements": [s.to_dict() for s in statements[:50]],
        }
    
    def get_country_profile(self, country_code: str) -> Optional[dict]:
        """Get country profile by code."""
        profile = self._country_profiles.get(country_code.upper())
        if profile:
            return profile.to_dict() if hasattr(profile, 'to_dict') else profile.__dict__
        return None
    
    # ─── Cost & Status ────────────────────────────────────────
    
    def cost_report(self) -> dict:
        """Get estimated cost breakdown."""
        return self.config.estimate_monthly_cost()
    
    def status(self) -> dict:
        """Get engine status across all layers."""
        return {
            "engine": "Arctic Policy Intelligence Engine v5",
            "layers": 15,
            "policies_indexed": len(self.indexer.id_to_statement),
            "metadata_count": self.metadata_store.count(),
            "vector_dimension": self.config.indexing.dimension,
            "extraction_model": f"{self.config.extraction.llm_provider}/{self.config.extraction.llm_model}",
            "evaluation_model": f"{self.config.generation.llm_provider}/{self.config.generation.llm_model}",
            "embedding_model": self.config.indexing.embedding_model,
            "embedder_type": self.config.indexing.embedder_type,
            "reranker_enabled": self.config.reranker.enabled,
            "reranker_model": self.config.reranker.model_name if self.config.reranker.enabled else None,
            "web_search_enabled": self.config.live_context.web_search_enabled,
            "countries": self.config.region.arctic_8,
            "audit_events": self.audit_log.count(),
            "warehouse_runs": self.warehouse.get_total_stats().get("total_runs", 0),
            "cached_runs": len(self._run_cache),
            "web_timeouts": self._web_timeouts,
            "retrieval_stats": self.retrieval.stats,
            "indexer_status": self.indexer.status(),
        }
    
    # ─── Extensibility ────────────────────────────────────────
    
    def add_risk_dimension(self, name: str, scorer_fn: Callable, weight: float = 1.0):
        """Add a custom risk scoring dimension."""
        self.risk_scorer.add_dimension(name, scorer_fn, weight)
    
    def add_validator(self, validator_fn: Callable):
        """Add a custom document validation function."""
        self.validator.add_custom_validator(validator_fn)
    
    def close(self):
        """Clean up resources (thread pool, BM25 index, etc.)."""
        if self._thread_pool is not None:
            self._thread_pool.shutdown(wait=False)
            self._thread_pool = None
        if hasattr(self, 'indexer') and hasattr(self.indexer, 'bm25') and hasattr(self.indexer.bm25, 'close'):
            self.indexer.bm25.close()
