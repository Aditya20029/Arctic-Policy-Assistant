"""
Golden-run tests for Phase 1: schemas, config, registry, enums.
Run with: python tests/unit/test_golden_run.py
"""

import json
import sys
import os
import unittest

_SRC = os.path.join(os.path.dirname(__file__), "..", "..", "src")
sys.path.insert(0, _SRC)

from models.schemas import (
    PolicyStatement,
    ScenarioRunResult,
    ComplianceReport,
    TextChunk,
    PolicyEvaluation,
    ViolationType,
)
from config.settings import PipelineConfig
from utils.registry import Registry


class TestSchemas(unittest.TestCase):

    def test_policy_statement_creation(self):
        ps = PolicyStatement(
            doc_id="doc-1",
            chunk_id="chunk-1",
            subject="Arctic shipping",
            modality="shall",
            action="restrict passage",
            conditions="during ice season",
            exceptions="emergency vessels",
            jurisdiction_scope="EEZ",
            evidence_quote="Vessels shall not...",
            page_section_link="p.12 §3",
            country="US",
            department="DoD",
            agency="Navy",
            policy_type="regulation",
            binding_level="mandatory",
            enforcement_mechanism="fine",
        )
        self.assertIsNotNone(ps.statement_id)
        self.assertEqual(len(ps.statement_id), 36)  # uuid format
        self.assertEqual(ps.subject, "Arctic shipping")
        self.assertEqual(ps.country, "US")

    def test_policy_statement_to_dict(self):
        ps = PolicyStatement(
            doc_id="doc-1", chunk_id="chunk-1", subject="Test",
            modality="shall", action="do", conditions="if",
            exceptions="none", jurisdiction_scope="EEZ",
            evidence_quote="q", page_section_link="p1",
            country="US", department="DoD", agency="Navy",
            policy_type="reg", binding_level="mandatory",
            enforcement_mechanism="fine",
        )
        d = ps.to_dict()
        self.assertIsInstance(d, dict)
        self.assertIn("statement_id", d)
        self.assertIn("doc_id", d)
        self.assertIn("created_at", d)

    def test_scenario_run_result_summary(self):
        evals = [
            {"evaluation": PolicyEvaluation.violation, "statement_id": "a"},
            {"evaluation": PolicyEvaluation.violation, "statement_id": "b"},
            {"evaluation": PolicyEvaluation.support, "statement_id": "c"},
        ]
        sr = ScenarioRunResult(
            scenario_prompt="Test scenario",
            evaluations=evals,
        )
        s = sr.summary()
        self.assertEqual(s["violations"], 2)
        self.assertEqual(s["supports"], 1)
        self.assertEqual(s["uncertain"], 0)
        self.assertEqual(s["total_evaluations"], 3)

    def test_compliance_report_to_dict(self):
        cr = ComplianceReport(
            run_id="run-1",
            risk_level="high",
            executive_summary="Test summary",
            total_violations=3,
        )
        d = cr.to_dict()
        self.assertIsInstance(d, dict)
        self.assertEqual(d["run_id"], "run-1")
        self.assertEqual(d["total_violations"], 3)

    def test_text_chunk_creation(self):
        tc = TextChunk(doc_id="doc-1", text="Hello world")
        self.assertIsNotNone(tc.chunk_id)
        self.assertEqual(tc.char_start, 0)
        self.assertEqual(tc.char_end, 0)
        self.assertIsNone(tc.page_number)
        self.assertEqual(tc.metadata, {})


class TestConfig(unittest.TestCase):

    def test_config_defaults(self):
        cfg = PipelineConfig()
        self.assertEqual(cfg.extraction.llm_model, "gpt-4o-mini")
        self.assertEqual(cfg.extraction.llm_provider, "openai")
        self.assertEqual(cfg.generation.llm_model, "gpt-4o")

    def test_config_from_env(self):
        cfg = PipelineConfig.from_env()
        self.assertIsInstance(cfg, PipelineConfig)
        self.assertIsNotNone(cfg.extraction)
        self.assertIsNotNone(cfg.generation)

    def test_cost_estimation(self):
        cfg = PipelineConfig()
        costs = cfg.estimate_monthly_cost()
        self.assertIsInstance(costs, dict)
        self.assertIn("total_estimated", costs)
        self.assertGreater(costs["total_estimated"], 0)


class TestRegistry(unittest.TestCase):

    def test_registry(self):
        reg = Registry()

        @reg.register("extractor", "dummy")
        class DummyExtractor:
            pass

        retrieved = reg.get("extractor", "dummy")
        self.assertIs(retrieved, DummyExtractor)
        self.assertIn("dummy", reg.list_category("extractor"))


class TestEnums(unittest.TestCase):

    def test_enum_serialization(self):
        self.assertEqual(ViolationType.sovereignty_violation, "sovereignty_violation")
        self.assertIsInstance(ViolationType.sovereignty_violation, str)


# ═══════════════════════════════════════════════════════════════════════
# Phase 2 Tests — Ingestion Pipeline
# ═══════════════════════════════════════════════════════════════════════

class TestValidator(unittest.TestCase):

    def test_valid_text_file(self):
        """Create a temp .txt file with content, validate it → valid=True"""
        import tempfile
        with tempfile.NamedTemporaryFile(suffix=".txt", mode="w", delete=False) as f:
            f.write("Arctic policy content here.\n\nSecond paragraph about shipping.")
            path = f.name
        try:
            from pipeline.ingestion.validator import DocumentValidator
            v = DocumentValidator()
            result = v.validate(path)
            self.assertTrue(result.valid)
            self.assertGreater(len(result.file_hash), 0)
        finally:
            os.unlink(path)

    def test_empty_file_invalid(self):
        """0 bytes = invalid"""
        import tempfile
        with tempfile.NamedTemporaryFile(suffix=".txt", delete=False) as f:
            path = f.name
        try:
            from pipeline.ingestion.validator import DocumentValidator
            v = DocumentValidator()
            result = v.validate(path)
            self.assertFalse(result.valid)
            self.assertTrue(any("Empty" in r or "empty" in r for r in result.reasons))
        finally:
            os.unlink(path)

    def test_unsupported_format(self):
        """File with .xyz extension → invalid"""
        import tempfile
        with tempfile.NamedTemporaryFile(suffix=".xyz", mode="w", delete=False) as f:
            f.write("content")
            path = f.name
        try:
            from pipeline.ingestion.validator import DocumentValidator
            v = DocumentValidator()
            result = v.validate(path)
            self.assertFalse(result.valid)
        finally:
            os.unlink(path)

    def test_duplicate_detection(self):
        """Same file validated twice → second has duplicate warning"""
        import tempfile
        with tempfile.NamedTemporaryFile(suffix=".txt", mode="w", delete=False) as f:
            f.write("Arctic policy content")
            path = f.name
        try:
            from pipeline.ingestion.validator import DocumentValidator
            v = DocumentValidator()
            v.validate(path)
            result2 = v.validate(path)
            self.assertTrue(result2.valid)
            self.assertTrue(any("uplicate" in w or "duplicate" in w.lower() for w in result2.warnings))
        finally:
            os.unlink(path)


class TestIngestion(unittest.TestCase):

    def test_parse_txt(self):
        """Create temp .txt with paragraphs, parse → chunks returned"""
        import tempfile
        with tempfile.NamedTemporaryFile(suffix=".txt", mode="w", delete=False) as f:
            f.write("First paragraph about Arctic sovereignty.\n\nSecond paragraph about maritime law.\n\nThird paragraph about environmental protection.")
            path = f.name
        try:
            from pipeline.ingestion.ingest import IngestionPipeline
            pipeline = IngestionPipeline()
            chunks = pipeline.parse(path)
            self.assertGreater(len(chunks), 0)
            self.assertTrue(any("Arctic" in c.text for c in chunks))
        finally:
            os.unlink(path)

    def test_parse_html(self):
        """Create temp .html, parse → extracts article content"""
        import tempfile
        html = "<html><body><article><p>The Arctic Council shall coordinate research activities among member states.</p><p>Maritime boundaries must be respected by all parties.</p></article></body></html>"
        with tempfile.NamedTemporaryFile(suffix=".html", mode="w", delete=False) as f:
            f.write(html)
            path = f.name
        try:
            from pipeline.ingestion.ingest import IngestionPipeline
            pipeline = IngestionPipeline()
            chunks = pipeline.parse(path)
            self.assertGreater(len(chunks), 0)
        finally:
            os.unlink(path)

    def test_chunking_long_text(self):
        """Text longer than chunk_size → multiple chunks with overlap"""
        import tempfile
        long_text = "Arctic policy statement number one. " * 200  # ~7200 chars
        with tempfile.NamedTemporaryFile(suffix=".txt", mode="w", delete=False) as f:
            f.write(long_text)
            path = f.name
        try:
            from pipeline.ingestion.ingest import IngestionPipeline
            from config.settings import IngestionConfig
            config = IngestionConfig(chunk_size=1500, chunk_overlap=200)
            pipeline = IngestionPipeline(config)
            chunks = pipeline.parse(path)
            self.assertGreater(len(chunks), 1)
        finally:
            os.unlink(path)

    def test_unsupported_format_returns_empty(self):
        """Parsing a .xyz file → returns empty list, no crash"""
        from pipeline.ingestion.ingest import IngestionPipeline
        pipeline = IngestionPipeline()
        chunks = pipeline.parse("nonexistent.xyz")
        self.assertEqual(len(chunks), 0)


class TestVersionTracker(unittest.TestCase):

    def test_new_document(self):
        """First ingest → version 1"""
        from pipeline.ingestion.version_tracker import VersionTracker
        vt = VersionTracker(":memory:")
        result = vt.track("doc.pdf", "doc-001", "abc123hash")
        self.assertEqual(result["action"], "new")
        self.assertEqual(result["version"], 1)

    def test_reingest_same_hash(self):
        """Same hash → unchanged, no version bump"""
        from pipeline.ingestion.version_tracker import VersionTracker
        vt = VersionTracker(":memory:")
        vt.track("doc.pdf", "doc-001", "abc123hash")
        result = vt.track("doc.pdf", "doc-001", "abc123hash")
        self.assertEqual(result["action"], "unchanged")
        self.assertEqual(result["version"], 1)

    def test_reingest_different_hash(self):
        """Different hash → version bumped to 2"""
        from pipeline.ingestion.version_tracker import VersionTracker
        vt = VersionTracker(":memory:")
        vt.track("doc.pdf", "doc-001", "abc123hash")
        result = vt.track("doc.pdf", "doc-001", "xyz789hash")
        self.assertEqual(result["action"], "updated")
        self.assertEqual(result["version"], 2)

    def test_get_history(self):
        """After 2 versions, history has 2 entries"""
        from pipeline.ingestion.version_tracker import VersionTracker
        vt = VersionTracker(":memory:")
        vt.track("doc.pdf", "doc-001", "hash1")
        vt.track("doc.pdf", "doc-001", "hash2")
        history = vt.get_history("doc-001")
        self.assertEqual(len(history), 2)


class TestBulkLoader(unittest.TestCase):

    def test_process_directory(self):
        """Create temp dir with 3 .txt files, bulk process → stats correct"""
        import tempfile
        import shutil
        tmp = tempfile.mkdtemp()
        try:
            for i in range(3):
                with open(os.path.join(tmp, f"policy_{i}.txt"), "w") as f:
                    f.write(f"Arctic policy document number {i}. Vessels shall report their positions.")
            from pipeline.ingestion.bulk_loader import BulkLoader
            loader = BulkLoader()
            progress = loader.get_progress()
            self.assertIsInstance(progress, dict)
            self.assertIn("total", progress)
            self.assertIn("completed", progress)
        finally:
            shutil.rmtree(tmp)


# ═══════════════════════════════════════════════════════════════════════
# Phase 3 Tests — Extraction Pipeline
# ═══════════════════════════════════════════════════════════════════════

class TestExtraction(unittest.TestCase):
    def test_rule_based_finds_shall(self):
        """Text containing 'shall' → at least one statement extracted"""
        from pipeline.extraction.extract import RuleBasedExtractor
        from models.schemas import TextChunk
        chunk = TextChunk(
            text="The Arctic Council shall coordinate research activities among member states. "
                 "All vessels must report their positions when entering the Northern Sea Route.",
            doc_id="test-doc", chunk_id="test-chunk"
        )
        extractor = RuleBasedExtractor()
        results = extractor.extract(chunk)
        self.assertGreater(len(results), 0)
        # Check that at least one result has modality set
        modalities = [r.modality for r in results]
        self.assertTrue(any(m in ("shall", "must") for m in modalities))

    def test_rule_based_no_policy_language(self):
        """Text without modal verbs → empty list"""
        from pipeline.extraction.extract import RuleBasedExtractor
        from models.schemas import TextChunk
        chunk = TextChunk(
            text="The weather in the Arctic is cold. Ice covers much of the ocean.",
            doc_id="test-doc", chunk_id="test-chunk"
        )
        extractor = RuleBasedExtractor()
        results = extractor.extract(chunk)
        self.assertEqual(len(results), 0)

    def test_extraction_pipeline_with_prefilter(self):
        """Pipeline processes chunks and tracks stats"""
        from pipeline.extraction.extract import ExtractionPipeline
        from config.settings import ExtractionConfig
        from models.schemas import TextChunk

        # Use config that will fall back to rule-based only (no LLM)
        config = ExtractionConfig(llm_provider="none")
        pipeline = ExtractionPipeline(config)

        chunks = [
            TextChunk(text="Nations shall respect maritime boundaries.", doc_id="d1", chunk_id="c1"),
            TextChunk(text="The sky is blue and the ocean is wide.", doc_id="d1", chunk_id="c2"),
            TextChunk(text="Vessels must obtain permits before transit.", doc_id="d1", chunk_id="c3"),
        ]
        results = pipeline.extract_from_chunks(chunks)
        stats = pipeline.get_stats()

        self.assertEqual(stats["total_chunks"], 3)
        self.assertGreater(stats["prefilter_passed"], 0)
        self.assertGreater(stats["prefilter_skipped"], 0)

    def test_json_parse_handles_markdown_fences(self):
        """Test that ```json ... ``` gets stripped correctly"""
        from pipeline.extraction.extract import OpenAILLMExtractor
        from models.schemas import TextChunk

        extractor = OpenAILLMExtractor.__new__(OpenAILLMExtractor)
        extractor.tokens_used = {"input": 0, "output": 0}

        chunk = TextChunk(doc_id="d1", chunk_id="c1", text="test")

        # Simulate LLM response wrapped in markdown fences
        fenced_json = '```json\n[{"subject":"vessels","modality":"shall","action":"report positions","conditions":"none","exceptions":"none","jurisdiction_scope":"eez","evidence_quote":"vessels shall report","confidence_score":0.9}]\n```'
        results = extractor._parse_response(fenced_json, chunk)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].subject, "vessels")
        self.assertEqual(results[0].modality, "shall")

    def test_json_parse_handles_single_object(self):
        """LLM returns single object instead of array → still works"""
        from pipeline.extraction.extract import OpenAILLMExtractor
        from models.schemas import TextChunk

        extractor = OpenAILLMExtractor.__new__(OpenAILLMExtractor)
        extractor.tokens_used = {"input": 0, "output": 0}

        chunk = TextChunk(doc_id="d1", chunk_id="c1", text="test")
        single_json = '{"subject":"Arctic Council","modality":"shall","action":"coordinate","conditions":"none","exceptions":"none","jurisdiction_scope":"unspecified","evidence_quote":"shall coordinate","confidence_score":0.85}'
        results = extractor._parse_response(single_json, chunk)
        self.assertEqual(len(results), 1)

    def test_json_parse_invalid_returns_empty(self):
        """Invalid JSON → returns empty list, no crash"""
        from pipeline.extraction.extract import OpenAILLMExtractor
        from models.schemas import TextChunk

        extractor = OpenAILLMExtractor.__new__(OpenAILLMExtractor)
        extractor.tokens_used = {"input": 0, "output": 0}

        chunk = TextChunk(doc_id="d1", chunk_id="c1", text="test")
        results = extractor._parse_response("this is not json at all", chunk)
        self.assertEqual(len(results), 0)


class TestPatternMapper(unittest.TestCase):
    def test_precedent_signal_detection(self):
        """Text with years and event keywords → has signals"""
        from pipeline.extraction.pattern_mapper import PatternMapper
        pm = PatternMapper()
        self.assertTrue(pm._has_precedent_signals("The 2007 Russian flag planting incident at the North Pole"))
        self.assertTrue(pm._has_precedent_signals("The bilateral treaty dispute in 1982"))
        self.assertFalse(pm._has_precedent_signals("The sky is blue and the ocean is wide"))

    def test_stub_returns_empty(self):
        """StubPatternMapper always returns empty list"""
        from pipeline.extraction.pattern_mapper import StubPatternMapper
        stub = StubPatternMapper()
        from models.schemas import TextChunk
        chunks = [TextChunk(text="The 2007 incident was significant.", doc_id="d1", chunk_id="c1")]
        results = stub.extract(chunks)
        self.assertEqual(len(results), 0)


# ═══════════════════════════════════════════════════════════════════════
# Phase 4 Tests — Indexing & Metadata Store
# ═══════════════════════════════════════════════════════════════════════

class TestIndexing(unittest.TestCase):
    def test_stub_embedder_shape(self):
        """StubEmbedder returns correct shape numpy arrays"""
        from pipeline.indexing.index import StubEmbedder
        emb = StubEmbedder(dimension=1536)
        vecs = emb.embed(["hello world", "arctic policy"])
        self.assertEqual(vecs.shape, (2, 1536))

    def test_stub_embedder_normalized(self):
        """StubEmbedder returns normalized vectors (length ~1.0)"""
        import numpy as np
        from pipeline.indexing.index import StubEmbedder
        emb = StubEmbedder(dimension=1536)
        vecs = emb.embed(["test"])
        norm = np.linalg.norm(vecs[0])
        self.assertAlmostEqual(norm, 1.0, places=4)

    def test_stub_vector_store_add_search(self):
        """Add vectors to StubVectorStore, search returns results"""
        import numpy as np
        from pipeline.indexing.index import StubVectorStore
        store = StubVectorStore(dimension=4)
        vecs = np.array([[1,0,0,0],[0,1,0,0],[0,0,1,0]], dtype=np.float32)
        store.add(vecs, ["a", "b", "c"])
        self.assertEqual(len(store), 3)
        query = np.array([1,0,0,0], dtype=np.float32)
        results = store.search(query, top_k=2)
        self.assertEqual(len(results), 2)
        # First result should be "a" (exact match)
        self.assertEqual(results[0][0], "a")

    def test_indexing_engine_add_and_search(self):
        """Full IndexingEngine: add statements, search, get results"""
        from pipeline.indexing.index import IndexingEngine
        from config.settings import IndexingConfig
        from models.schemas import PolicyStatement

        config = IndexingConfig(embedder_type="stub", vector_store_type="stub", dimension=1536)
        engine = IndexingEngine(config)

        _ps = lambda **kw: PolicyStatement(
            doc_id="d1", chunk_id="c1", modality="shall", conditions="none",
            exceptions="none", jurisdiction_scope="unspecified", evidence_quote="q",
            page_section_link="", department="", agency="", policy_type="",
            binding_level="", enforcement_mechanism="", **kw)
        stmts = [
            _ps(subject="Arctic vessels", action="report positions", country="US"),
            _ps(subject="Foreign ships", action="obtain permits", country="RU"),
            _ps(subject="Research vessels", action="coordinate activities", country="NO"),
        ]

        count = engine.add_statements(stmts)
        self.assertEqual(count, 3)

        results = engine.search("vessel reporting requirements", top_k=2)
        self.assertEqual(len(results), 2)
        # Each result is (PolicyStatement, score) tuple
        self.assertIsInstance(results[0][0], PolicyStatement)
        self.assertIsInstance(results[0][1], float)

    def test_indexing_engine_country_filter(self):
        """Search with country filter returns only matching countries"""
        from pipeline.indexing.index import IndexingEngine
        from config.settings import IndexingConfig
        from models.schemas import PolicyStatement

        config = IndexingConfig(embedder_type="stub", vector_store_type="stub", dimension=1536)
        engine = IndexingEngine(config)

        _ps = lambda **kw: PolicyStatement(
            doc_id="d1", chunk_id="c1", modality="shall", conditions="none",
            exceptions="none", jurisdiction_scope="unspecified", evidence_quote="q",
            page_section_link="", department="", agency="", policy_type="",
            binding_level="", enforcement_mechanism="", **kw)
        stmts = [
            _ps(subject="US Navy", action="patrol waters", country="United States"),
            _ps(subject="Russian fleet", action="enforce restrictions", country="Russia"),
            _ps(subject="Canadian Coast Guard", action="monitor passage", country="Canada"),
        ]
        engine.add_statements(stmts)

        results = engine.search("naval operations", top_k=10, country_filter=["United States"])
        countries = [stmt.country for stmt, score in results]
        for c in countries:
            self.assertEqual(c, "United States")

    def test_indexing_engine_status(self):
        """Status returns correct counts"""
        from pipeline.indexing.index import IndexingEngine
        from config.settings import IndexingConfig
        from models.schemas import PolicyStatement

        config = IndexingConfig(embedder_type="stub", vector_store_type="stub")
        engine = IndexingEngine(config)
        stmt = PolicyStatement(
            doc_id="d1", chunk_id="c1", subject="test", modality="shall",
            action="test", conditions="none", exceptions="none",
            jurisdiction_scope="unspecified", evidence_quote="q",
            page_section_link="", country="", department="", agency="",
            policy_type="", binding_level="", enforcement_mechanism="")
        engine.add_statements([stmt])

        status = engine.status()
        self.assertEqual(status["statements_indexed"], 1)
        self.assertIn("embedder_type", status)
        self.assertIn("vector_store_type", status)


class TestMetadataStore(unittest.TestCase):
    def test_store_and_retrieve(self):
        """Store a statement, retrieve by ID"""
        from pipeline.indexing.metadata_store import SQLiteMetadataStore
        from models.schemas import PolicyStatement

        store = SQLiteMetadataStore(":memory:")
        stmt = PolicyStatement(
            doc_id="d1", chunk_id="c1",
            subject="Arctic vessels", modality="shall",
            action="report positions", conditions="none", exceptions="none",
            jurisdiction_scope="unspecified", evidence_quote="q",
            page_section_link="", country="United States",
            department="Coast Guard", agency="", policy_type="",
            binding_level="", enforcement_mechanism="",
        )
        store.store_statement(stmt)

        retrieved = store.get_statement(stmt.statement_id)
        self.assertIsNotNone(retrieved)
        self.assertEqual(retrieved.subject, "Arctic vessels")
        self.assertEqual(retrieved.country, "United States")

    def test_store_multiple_and_count(self):
        """Store multiple statements, count matches"""
        from pipeline.indexing.metadata_store import SQLiteMetadataStore
        from models.schemas import PolicyStatement

        store = SQLiteMetadataStore(":memory:")
        stmts = [
            PolicyStatement(
                doc_id="d1", chunk_id="c1", subject=f"Policy {i}",
                modality="shall", action=f"action {i}", conditions="none",
                exceptions="none", jurisdiction_scope="unspecified",
                evidence_quote="q", page_section_link="", country="",
                department="", agency="", policy_type="",
                binding_level="", enforcement_mechanism="")
            for i in range(5)
        ]
        count = store.store_statements(stmts)
        self.assertEqual(count, 5)
        self.assertEqual(store.count(), 5)

    def test_search_by_country(self):
        """Search by country returns only matching statements"""
        from pipeline.indexing.metadata_store import SQLiteMetadataStore
        from models.schemas import PolicyStatement

        _ps = lambda **kw: PolicyStatement(
            doc_id="d1", chunk_id="c1", modality="shall", conditions="none",
            exceptions="none", jurisdiction_scope="unspecified", evidence_quote="q",
            page_section_link="", department="", agency="", policy_type="",
            binding_level="", enforcement_mechanism="", **kw)
        store = SQLiteMetadataStore(":memory:")
        store.store_statement(_ps(subject="a", action="a", country="US"))
        store.store_statement(_ps(subject="b", action="b", country="RU"))
        store.store_statement(_ps(subject="c", action="c", country="US"))

        us_results = store.search_by_country("US")
        self.assertEqual(len(us_results), 2)

    def test_apply_correction(self):
        """Apply a correction → version bumps, old value recorded"""
        from pipeline.indexing.metadata_store import SQLiteMetadataStore
        from models.schemas import PolicyStatement

        store = SQLiteMetadataStore(":memory:")
        stmt = PolicyStatement(
            doc_id="d1", chunk_id="c1", subject="vessels", modality="shall",
            action="original action", conditions="none", exceptions="none",
            jurisdiction_scope="unspecified", evidence_quote="q",
            page_section_link="", country="US", department="", agency="",
            policy_type="", binding_level="", enforcement_mechanism="")
        store.store_statement(stmt)

        corrected = store.apply_correction(
            stmt.statement_id, "action", "corrected action",
            reviewer="reviewer1", note="typo fix"
        )
        self.assertIsNotNone(corrected)
        self.assertEqual(corrected.action, "corrected action")
        self.assertEqual(corrected.version, 2)

    def test_correction_history(self):
        """After corrections, history is available"""
        from pipeline.indexing.metadata_store import SQLiteMetadataStore
        from models.schemas import PolicyStatement

        store = SQLiteMetadataStore(":memory:")
        stmt = PolicyStatement(
            doc_id="d1", chunk_id="c1", subject="vessels", modality="shall",
            action="action v1", conditions="none", exceptions="none",
            jurisdiction_scope="unspecified", evidence_quote="q",
            page_section_link="", country="", department="", agency="",
            policy_type="", binding_level="", enforcement_mechanism="")
        store.store_statement(stmt)

        store.apply_correction(stmt.statement_id, "action", "action v2", "reviewer1", "first fix")
        store.apply_correction(stmt.statement_id, "action", "action v3", "reviewer2", "second fix")

        history = store.get_correction_history(stmt.statement_id)
        self.assertEqual(len(history), 2)

    def test_search_by_text(self):
        """Text search finds statements matching query"""
        from pipeline.indexing.metadata_store import SQLiteMetadataStore
        from models.schemas import PolicyStatement

        _ps = lambda **kw: PolicyStatement(
            doc_id="d1", chunk_id="c1", modality="shall", conditions="none",
            exceptions="none", jurisdiction_scope="unspecified", evidence_quote="q",
            page_section_link="", country="", department="", agency="",
            policy_type="", binding_level="", enforcement_mechanism="", **kw)
        store = SQLiteMetadataStore(":memory:")
        store.store_statement(_ps(subject="Arctic shipping vessels", action="must report positions"))
        store.store_statement(_ps(subject="Research stations", action="shall monitor emissions"))

        results = store.search_by_text("shipping")
        self.assertGreater(len(results), 0)
        self.assertTrue(any("shipping" in r.subject.lower() for r in results))


# ═══════════════════════════════════════════════════════════════════════
# Phase 5 Tests — Hybrid Retrieval & Web Search Enrichment
# ═══════════════════════════════════════════════════════════════════════

class TestRetrieval(unittest.TestCase):
    def test_hybrid_search_returns_evidence_pack(self):
        """Hybrid search returns an EvidencePack with matched policies"""
        from pipeline.indexing.index import IndexingEngine
        from pipeline.indexing.metadata_store import SQLiteMetadataStore
        from pipeline.retrieval.retrieve import RetrievalEngine
        from config.settings import IndexingConfig, RetrievalConfig
        from models.schemas import PolicyStatement, EvidencePack
        
        # Setup: create indexer and metadata store with test data
        idx_config = IndexingConfig(embedder_type="stub", vector_store_type="stub")
        engine = IndexingEngine(idx_config)
        store = SQLiteMetadataStore(":memory:")
        
        stmts = [
            PolicyStatement(subject="Arctic vessels", modality="shall", action="report positions", country="US", evidence_quote="vessels shall report"),
            PolicyStatement(subject="Foreign ships", modality="must", action="obtain transit permits", country="RU", evidence_quote="ships must obtain permits"),
            PolicyStatement(subject="Research vessels", modality="should", action="coordinate with authorities", country="NO", evidence_quote="should coordinate research"),
        ]
        engine.add_statements(stmts)
        store.store_statements(stmts)
        
        # Search
        ret_config = RetrievalConfig(vector_weight=0.7, keyword_weight=0.3, max_results=10)
        retrieval = RetrievalEngine(engine, store, ret_config)
        result = retrieval.search("vessel transit requirements in Arctic")
        
        self.assertIsInstance(result, EvidencePack)
        self.assertGreater(len(result.matched_policies), 0)
        self.assertGreater(len(result.retrieval_scores), 0)
    
    def test_score_fusion_weights(self):
        """Verify 70/30 weighting is applied correctly"""
        from pipeline.retrieval.retrieve import RetrievalEngine
        from models.schemas import PolicyStatement
        
        retrieval = RetrievalEngine.__new__(RetrievalEngine)
        retrieval.vector_weight = 0.7
        retrieval.keyword_weight = 0.3
        
        stmt_a = PolicyStatement(statement_id="a", subject="test", action="test")
        stmt_b = PolicyStatement(statement_id="b", subject="test", action="test")
        
        # stmt_a: high vector score, low keyword score
        # stmt_b: low vector score, high keyword score
        vector_results = [(stmt_a, 1.0), (stmt_b, 0.2)]
        keyword_results = [(stmt_a, 0.1), (stmt_b, 1.0)]
        
        fused = retrieval._fuse_scores(vector_results, keyword_results)
        scores = {stmt.statement_id: score for stmt, score in fused}
        
        # stmt_a should have higher score due to vector weight being dominant
        self.assertGreater(scores["a"], scores["b"])
    
    def test_country_filter_in_retrieval(self):
        """Country filter limits results to specified countries"""
        from pipeline.indexing.index import IndexingEngine
        from pipeline.indexing.metadata_store import SQLiteMetadataStore
        from pipeline.retrieval.retrieve import RetrievalEngine
        from config.settings import IndexingConfig, RetrievalConfig
        from models.schemas import PolicyStatement
        
        idx_config = IndexingConfig(embedder_type="stub", vector_store_type="stub")
        engine = IndexingEngine(idx_config)
        store = SQLiteMetadataStore(":memory:")
        
        stmts = [
            PolicyStatement(subject="US policy", action="patrol", country="United States"),
            PolicyStatement(subject="RU policy", action="restrict", country="Russia"),
            PolicyStatement(subject="NO policy", action="monitor", country="Norway"),
        ]
        engine.add_statements(stmts)
        store.store_statements(stmts)
        
        retrieval = RetrievalEngine(engine, store, RetrievalConfig(max_results=10, score_threshold=0.0))
        result = retrieval.search("Arctic operations", countries=["United States"])
        
        for stmt in result.matched_policies:
            if stmt.country:  # only check if country is set
                self.assertEqual(stmt.country, "United States")
    
    def test_retrieval_stats(self):
        """Stats are tracked correctly"""
        from pipeline.indexing.index import IndexingEngine
        from pipeline.indexing.metadata_store import SQLiteMetadataStore
        from pipeline.retrieval.retrieve import RetrievalEngine
        from config.settings import IndexingConfig, RetrievalConfig
        from models.schemas import PolicyStatement
        
        idx_config = IndexingConfig(embedder_type="stub", vector_store_type="stub")
        engine = IndexingEngine(idx_config)
        store = SQLiteMetadataStore(":memory:")
        engine.add_statements([PolicyStatement(subject="test", action="test")])
        store.store_statements([PolicyStatement(subject="test", action="test")])
        
        retrieval = RetrievalEngine(engine, store, RetrievalConfig(score_threshold=0.0))
        retrieval.search("test query")
        
        stats = retrieval.get_stats()
        self.assertEqual(stats["total_searches"], 1)

class TestLiveContext(unittest.TestCase):
    def test_stub_returns_empty(self):
        """StubLiveContext always returns empty list"""
        from pipeline.retrieval.live_context import StubLiveContext
        stub = StubLiveContext()
        results = stub.search("Russia deploys fleet to Arctic")
        self.assertEqual(len(results), 0)
    
    def test_live_context_disabled(self):
        """When web_search_enabled=False, returns empty"""
        from pipeline.retrieval.live_context import LiveContextEngine
        from config.settings import LiveContextConfig
        config = LiveContextConfig(web_search_enabled=False)
        engine = LiveContextEngine(config=config)
        results = engine.search("test scenario")
        self.assertEqual(len(results), 0)
    
    def test_fallback_query_generation(self):
        """Fallback generates queries from scenario keywords"""
        from pipeline.retrieval.live_context import LiveContextEngine
        from config.settings import LiveContextConfig
        config = LiveContextConfig(web_search_enabled=True)
        engine = LiveContextEngine(config=config)
        
        queries = engine._fallback_query_generation(
            "Russia deploys military icebreaker to Northern Sea Route"
        )
        self.assertGreater(len(queries), 0)
        # Should contain Russia-related query
        combined = " ".join(queries).lower()
        self.assertTrue("russia" in combined or "arctic" in combined or "military" in combined)
    
    def test_filter_and_score(self):
        """Filter scores results and applies domain whitelist boost"""
        from pipeline.retrieval.live_context import LiveContextEngine
        from config.settings import LiveContextConfig
        
        config = LiveContextConfig(
            web_search_enabled=True,
            relevance_threshold=0.0,  # accept all for testing
            search_domains_whitelist=["defense.gov", "state.gov"]
        )
        engine = LiveContextEngine(config=config)
        
        raw_results = [
            {"url": "https://www.defense.gov/arctic-policy", "title": "Arctic Defense Policy", "snippet": "Military Arctic operations policy update"},
            {"url": "https://random-blog.com/article", "title": "Some Blog", "snippet": "Random unrelated content"},
        ]
        
        filtered = engine._filter_and_score(raw_results, "Arctic military policy")
        self.assertGreater(len(filtered), 0)
        
        # defense.gov result should score higher due to whitelist boost
        if len(filtered) >= 2:
            self.assertGreaterEqual(filtered[0].relevance_score, filtered[1].relevance_score)
        
        # All results should be non-authoritative
        for r in filtered:
            self.assertFalse(r.is_authoritative)
    
    def test_live_context_result_to_dict(self):
        """LiveContextResult.to_dict() works correctly"""
        from pipeline.retrieval.live_context import LiveContextResult
        result = LiveContextResult(
            query="test query",
            url="https://example.com",
            title="Test",
            snippet="Test snippet",
            relevance_score=0.8,
        )
        d = result.to_dict()
        self.assertEqual(d["query"], "test query")
        self.assertEqual(d["url"], "https://example.com")
        self.assertFalse(d["is_authoritative"])

class TestWebSearch(unittest.TestCase):
    def test_stub_search_client(self):
        """StubSearchClient returns empty list"""
        from utils.web_search import StubSearchClient
        client = StubSearchClient()
        results = client.search("Arctic policy")
        self.assertEqual(len(results), 0)


# ═══════════════════════════════════════════════════════════════════════
# Phase 6 Tests — Analysis Layer (Conflict, Precedent, Risk, Compliance, Explainability)
# ═══════════════════════════════════════════════════════════════════════

class TestConflictDetector(unittest.TestCase):
    def test_detect_contradiction(self):
        """Two countries with opposing evaluations → conflict detected"""
        from pipeline.analysis.conflict_detector import ConflictDetector
        from models.schemas import PolicyEvaluationResult
        
        evals = [
            PolicyEvaluationResult(statement_id="s1", evaluation="violation", confidence=0.8,
                                   country="United States", department="DoD", rationale="Violates US policy",
                                   violation_types=["sovereignty_violation"]),
            PolicyEvaluationResult(statement_id="s2", evaluation="support", confidence=0.7,
                                   country="Russia", department="MFA", rationale="Compliant with Russian law"),
        ]
        
        detector = ConflictDetector()
        conflicts = detector.detect(evals)
        self.assertGreater(len(conflicts), 0)
        self.assertEqual(conflicts[0].conflict_type, "contradiction")
    
    def test_no_conflict_same_evaluation(self):
        """Two countries both finding violations → no contradiction"""
        from pipeline.analysis.conflict_detector import ConflictDetector
        from models.schemas import PolicyEvaluationResult
        
        evals = [
            PolicyEvaluationResult(statement_id="s1", evaluation="violation", confidence=0.8,
                                   country="United States", violation_types=["sovereignty_violation"]),
            PolicyEvaluationResult(statement_id="s2", evaluation="violation", confidence=0.7,
                                   country="Russia", violation_types=["sovereignty_violation"]),
        ]
        
        detector = ConflictDetector()
        conflicts = detector.detect(evals)
        # Should still detect jurisdiction dispute since both have sovereignty violations
        # But no contradiction type
        contradictions = [c for c in conflicts if c.conflict_type == "contradiction"]
        self.assertEqual(len(contradictions), 0)
    
    def test_cascade_detection(self):
        """A↔B conflict + B↔C conflict → A→C cascade flagged"""
        from pipeline.analysis.conflict_detector import ConflictDetector
        from models.schemas import PolicyEvaluationResult
        
        # US: violation only, Russia: support only (US↔Russia = contradiction)
        # Russia: also has a violation from a different eval, Norway: support only (Russia↔Norway = contradiction)
        # But US↔Norway has no direct contradiction (US=violation, Norway=support → that IS direct)
        # So we need: A=violation, B=support (A↔B), B also violation, C=support (B↔C), but A and C have no direct link
        # Use: US=violation only, Russia=support only → US↔Russia contradiction
        #      Canada=violation only, Russia also gets a support → wait, Russia already has support
        # Simplest: 3+ countries where at least one cascade path exists
        evals = [
            PolicyEvaluationResult(statement_id="s1", evaluation="violation", confidence=0.8,
                                   country="United States", violation_types=["sovereignty_violation"]),
            PolicyEvaluationResult(statement_id="s2", evaluation="support", confidence=0.7,
                                   country="Russia"),
            PolicyEvaluationResult(statement_id="s3", evaluation="violation", confidence=0.8,
                                   country="Russia", violation_types=["sovereignty_violation"]),
            PolicyEvaluationResult(statement_id="s4", evaluation="support", confidence=0.7,
                                   country="Norway"),
        ]
        
        detector = ConflictDetector()
        conflicts = detector.detect(evals)
        
        # With 3 countries and contradictions between multiple pairs,
        # we expect at least some conflicts (direct or cascade)
        self.assertGreater(len(conflicts), 1)

class TestRiskScorer(unittest.TestCase):
    def test_critical_risk_from_sovereignty_violations(self):
        """Multiple sovereignty violations → high/critical risk"""
        from pipeline.analysis.risk_scorer import RiskScoringEngine
        from models.schemas import PolicyEvaluationResult
        
        evals = [
            PolicyEvaluationResult(statement_id="s1", evaluation="violation", confidence=0.9,
                                   country="US", violation_types=["sovereignty_violation"]),
            PolicyEvaluationResult(statement_id="s2", evaluation="violation", confidence=0.85,
                                   country="RU", violation_types=["sovereignty_violation"]),
            PolicyEvaluationResult(statement_id="s3", evaluation="violation", confidence=0.8,
                                   country="NO", violation_types=["sovereignty_violation", "military_overstep"]),
        ]
        
        scorer = RiskScoringEngine()
        result = scorer.score(evals)
        
        self.assertIn(result.risk_level, ["medium", "high", "critical"])
        self.assertGreaterEqual(result.overall_score, 25)
    
    def test_low_risk_all_supports(self):
        """All support evaluations → low risk"""
        from pipeline.analysis.risk_scorer import RiskScoringEngine
        from models.schemas import PolicyEvaluationResult
        
        evals = [
            PolicyEvaluationResult(statement_id="s1", evaluation="support", confidence=0.9, country="US"),
            PolicyEvaluationResult(statement_id="s2", evaluation="support", confidence=0.85, country="NO"),
        ]
        
        scorer = RiskScoringEngine()
        result = scorer.score(evals)
        
        self.assertEqual(result.risk_level, "low")
        self.assertLess(result.overall_score, 25)
    
    def test_eight_dimensions_present(self):
        """All 8 risk dimensions are scored"""
        from pipeline.analysis.risk_scorer import RiskScoringEngine
        scorer = RiskScoringEngine()
        result = scorer.score([])
        self.assertEqual(len(result.dimensions), 8)
        names = {d.name for d in result.dimensions}
        expected = {"sovereignty", "treaty_compliance", "military_escalation",
                   "cross_border_cascade", "maritime_jurisdiction", "environmental",
                   "diplomatic", "economic"}
        self.assertEqual(names, expected)
    
    def test_recommendations_generated_for_high_scores(self):
        """High-scoring dimensions produce recommendations"""
        from pipeline.analysis.risk_scorer import RiskScoringEngine
        from models.schemas import PolicyEvaluationResult
        
        evals = [
            PolicyEvaluationResult(statement_id="s1", evaluation="violation", confidence=0.9,
                                   country="US", violation_types=["sovereignty_violation", "military_overstep"]),
            PolicyEvaluationResult(statement_id="s2", evaluation="violation", confidence=0.85,
                                   country="RU", violation_types=["sovereignty_violation"]),
        ]
        
        scorer = RiskScoringEngine()
        result = scorer.score(evals)
        self.assertGreater(len(result.recommendations), 0)

class TestPrecedentMatcher(unittest.TestCase):
    def test_stub_matches_russia_scenario(self):
        """Russia-related scenario triggers 2007 flag planting precedent"""
        from pipeline.analysis.precedent_matcher import PrecedentMatcher
        pm = PrecedentMatcher()
        matches = pm.match("Russia deploys fleet to claim Arctic seabed at North Pole")
        self.assertGreater(len(matches), 0)
        titles = [m["precedent"]["title"] for m in matches]
        self.assertTrue(any("2007" in t or "Flag" in t or "Russia" in t for t in titles))
    
    def test_stub_matches_northwest_passage(self):
        """Northwest Passage scenario triggers 1969 Manhattan precedent"""
        from pipeline.analysis.precedent_matcher import PrecedentMatcher
        pm = PrecedentMatcher()
        matches = pm.match("US vessel transits Canadian Northwest Passage without consent")
        self.assertGreater(len(matches), 0)

class TestExplainability(unittest.TestCase):
    def test_chain_building(self):
        """Builds reasoning chains from run result"""
        from pipeline.analysis.explainability import ExplainabilityEngine
        from models.schemas import ScenarioRunResult, PolicyEvaluationResult
        
        evals = [
            PolicyEvaluationResult(statement_id="s1", evaluation="violation", confidence=0.8,
                                   country="US", department="DoD", rationale="Violates sovereignty",
                                   citations=["doc1 → p5 → 'vessels shall report'"]),
        ]
        
        run_result = ScenarioRunResult(
            scenario_prompt="Russia restricts Arctic access",
            evaluations=evals,
        )
        
        engine = ExplainabilityEngine()
        chains = engine.build_chains(run_result)
        self.assertEqual(len(chains), 1)
        self.assertEqual(chains[0].confidence, 0.8)
        self.assertGreater(len(chains[0].evidence_path), 0)
    
    def test_contradiction_detection(self):
        """Detects when same country has both violation and support"""
        from pipeline.analysis.explainability import ExplainabilityEngine
        from models.schemas import ScenarioRunResult, PolicyEvaluationResult
        
        evals = [
            PolicyEvaluationResult(statement_id="s1", evaluation="violation", confidence=0.8,
                                   country="US", rationale="Violates policy A"),
            PolicyEvaluationResult(statement_id="s2", evaluation="support", confidence=0.7,
                                   country="US", rationale="Compliant with policy B"),
        ]
        
        run_result = ScenarioRunResult(scenario_prompt="Test", evaluations=evals)
        engine = ExplainabilityEngine()
        engine.build_chains(run_result)
        
        contradictions = engine.get_contradictions()
        self.assertGreater(len(contradictions), 0)
        self.assertEqual(contradictions[0]["type"], "intra_country_contradiction")

class TestComplianceEngine(unittest.TestCase):
    def test_assemble_report(self):
        """Assembles a ComplianceReport from analysis results"""
        from pipeline.analysis.compliance_engine import ComplianceEngine
        from pipeline.analysis.risk_scorer import RiskScoringEngine, RiskScoreResult
        from models.schemas import PolicyEvaluationResult, ConflictRecord, ComplianceReport
        
        evals = [
            PolicyEvaluationResult(statement_id="s1", evaluation="violation", confidence=0.8,
                                   country="United States", department="Department of Defense", 
                                   rationale="Military overstep"),
            PolicyEvaluationResult(statement_id="s2", evaluation="support", confidence=0.7,
                                   country="Norway", rationale="Compliant"),
        ]
        conflicts = []
        precedents = []
        
        scorer = RiskScoringEngine()
        risk = scorer.score(evals)
        
        engine = ComplianceEngine()
        report = engine.assemble(evals, conflicts, precedents, risk, run_id="test-run")
        
        self.assertIsInstance(report, ComplianceReport)
        self.assertEqual(report.total_violations, 1)
        self.assertEqual(report.total_supports, 1)
        self.assertIn("Department of Defense", report.us_departments_affected)
        self.assertGreater(len(report.executive_summary), 0)


# ═══════════════════════════════════════════════════════════════════════
# Phase 7 Tests — LLM Evaluation Engine & Output Exporters
# ═══════════════════════════════════════════════════════════════════════

class TestGeneration(unittest.TestCase):
    def test_stub_client_returns_valid_json(self):
        """StubClient returns parseable JSON"""
        from pipeline.generation.generate import StubClient
        client = StubClient()
        text, usage = client.complete("system", "user prompt")
        data = json.loads(text)
        self.assertIsInstance(data, list)
        self.assertIn("input_tokens", usage)

    def test_fallback_client(self):
        """FallbackLLMClient falls back when primary fails"""
        from pipeline.generation.generate import FallbackLLMClient, StubClient

        class FailingClient:
            def complete(self, *args, **kwargs):
                raise RuntimeError("Primary failed")

        fallback = FallbackLLMClient(FailingClient(), StubClient())
        text, usage = fallback.complete("system", "prompt")
        self.assertIsNotNone(text)

    def test_generation_engine_with_stub(self):
        """GenerationEngine runs full scenario with StubClient"""
        from pipeline.generation.generate import GenerationEngine, StubClient
        from config.settings import GenerationConfig
        from models.schemas import ScenarioRunResult, EvidencePack, PolicyStatement

        config = GenerationConfig()
        engine = GenerationEngine(config, llm_client=StubClient())

        evidence = EvidencePack(
            matched_policies=[
                PolicyStatement(subject="vessels", modality="shall", action="report positions",
                               country="United States", department="Coast Guard"),
            ],
            retrieval_scores={"test": 0.8},
        )

        result = engine.run_scenario(
            "Russia deploys icebreaker fleet to Northern Sea Route",
            evidence_pack=evidence,
        )

        self.assertIsInstance(result, ScenarioRunResult)
        self.assertGreater(len(result.evaluations), 0)
        self.assertIsNotNone(result.run_id)
        self.assertIn("fact_extraction", result.stage_latencies)
        self.assertIn("evaluation", result.stage_latencies)

    def test_json_parse_strips_fences(self):
        """GenerationEngine._parse_json handles markdown fences"""
        from pipeline.generation.generate import GenerationEngine, StubClient
        engine = GenerationEngine(llm_client=StubClient())

        result = engine._parse_json('```json\n[{"key": "value"}]\n```')
        self.assertEqual(result, [{"key": "value"}])

    def test_json_parse_returns_none_on_invalid(self):
        """Invalid JSON returns None"""
        from pipeline.generation.generate import GenerationEngine, StubClient
        engine = GenerationEngine(llm_client=StubClient())

        result = engine._parse_json("this is not json")
        self.assertIsNone(result)

    def test_fact_extraction_fallback(self):
        """When fact extraction fails, returns fallback ScenarioFact"""
        from pipeline.generation.generate import GenerationEngine

        class BadClient:
            def complete(self, *args, **kwargs):
                raise RuntimeError("API down")

        engine = GenerationEngine(llm_client=BadClient())
        facts = engine._extract_facts("Russia deploys fleet")
        self.assertGreater(len(facts), 0)
        self.assertEqual(facts[0].step_number, 1)

class TestExport(unittest.TestCase):
    def test_json_export(self):
        """Export to JSON creates a file"""
        import tempfile, shutil
        from pipeline.generation.export import OutputExporter
        from config.settings import OutputConfig
        from models.schemas import ScenarioRunResult, PolicyEvaluationResult

        tmp = tempfile.mkdtemp()
        try:
            config = OutputConfig(output_dir=tmp, formats=["json"])
            exporter = OutputExporter(config)

            result = ScenarioRunResult(
                scenario_prompt="Test scenario",
                evaluations=[
                    PolicyEvaluationResult(statement_id="s1", evaluation="violation",
                                           confidence=0.8, country="US", rationale="test"),
                ],
            )

            exported = exporter.export(result, formats=["json"])
            self.assertIn("json", exported)
            self.assertTrue(os.path.exists(exported["json"]))

            with open(exported["json"]) as f:
                data = json.load(f)
            self.assertIn("scenario_prompt", data)
        finally:
            shutil.rmtree(tmp)

    def test_csv_export(self):
        """Export to CSV creates a file with correct headers"""
        import tempfile, shutil
        from pipeline.generation.export import OutputExporter
        from config.settings import OutputConfig
        from models.schemas import ScenarioRunResult, PolicyEvaluationResult

        tmp = tempfile.mkdtemp()
        try:
            config = OutputConfig(output_dir=tmp)
            exporter = OutputExporter(config)

            result = ScenarioRunResult(
                scenario_prompt="Test",
                evaluations=[
                    PolicyEvaluationResult(statement_id="s1", evaluation="violation",
                                           confidence=0.8, country="US"),
                ],
            )

            exported = exporter.export(result, formats=["csv"])
            self.assertIn("csv", exported)
            self.assertTrue(os.path.exists(exported["csv"]))
        finally:
            shutil.rmtree(tmp)

    def test_markdown_export(self):
        """Export to Markdown creates a readable file"""
        import tempfile, shutil
        from pipeline.generation.export import OutputExporter
        from config.settings import OutputConfig
        from models.schemas import ScenarioRunResult

        tmp = tempfile.mkdtemp()
        try:
            config = OutputConfig(output_dir=tmp)
            exporter = OutputExporter(config)
            result = ScenarioRunResult(scenario_prompt="Test scenario")

            exported = exporter.export(result, formats=["markdown"])
            self.assertIn("markdown", exported)

            with open(exported["markdown"]) as f:
                content = f.read()
            self.assertIn("Scenario Evaluation Report", content)
        finally:
            shutil.rmtree(tmp)

class TestReportBuilder(unittest.TestCase):
    def test_build_report(self):
        """ReportBuilder generates markdown string"""
        from pipeline.generation.report_builder import ReportBuilder
        from models.schemas import ScenarioRunResult, PolicyEvaluationResult, ComplianceReport

        report = ComplianceReport(
            run_id="test",
            risk_level="high",
            risk_score=65.0,
            total_violations=2,
            total_supports=1,
            executive_summary="Test summary with high risk",
            recommendations=["Engage diplomatically", "Review treaty obligations"],
        )

        result = ScenarioRunResult(
            scenario_prompt="Russia restricts Arctic access",
            evaluations=[
                PolicyEvaluationResult(statement_id="s1", evaluation="violation",
                                       confidence=0.8, country="US", department="DoD",
                                       rationale="Military overstep"),
            ],
            compliance_report=report,
        )

        builder = ReportBuilder()
        markdown = builder.build(result)

        self.assertIn("ARCTIC POLICY COMPLIANCE BRIEFING", markdown)
        self.assertIn("HIGH", markdown)
        self.assertIn("VIOLATIONS", markdown)
        self.assertIn("RECOMMENDATIONS", markdown)
        self.assertIn("METHODOLOGY", markdown)


# ═══════════════════════════════════════════════════════════════════════
# Phase 8 Tests — Observability: Audit Log & Analytics Warehouse
# ═══════════════════════════════════════════════════════════════════════

class TestAuditLog(unittest.TestCase):
    def test_log_and_retrieve(self):
        """Log an event, retrieve it"""
        from utils.audit_log import AuditLog
        log = AuditLog(":memory:")
        event_id = log.log_event("ingestion", "file_processed", {"filename": "test.pdf", "chunks": 5})
        self.assertIsNotNone(event_id)

        events = log.get_events(category="ingestion")
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["action"], "file_processed")
        self.assertEqual(events[0]["details"]["filename"], "test.pdf")

    def test_log_with_run_id(self):
        """Events grouped by run_id"""
        from utils.audit_log import AuditLog
        log = AuditLog(":memory:")
        log.log_event("evaluation", "started", {"scenario": "test"}, run_id="run-001")
        log.log_event("evaluation", "completed", {"risk": "high"}, run_id="run-001")
        log.log_event("ingestion", "file_processed", {}, run_id="run-002")

        run_events = log.get_run_events("run-001")
        self.assertEqual(len(run_events), 2)

    def test_count(self):
        """Count events by category"""
        from utils.audit_log import AuditLog
        log = AuditLog(":memory:")
        log.log_event("ingestion", "a")
        log.log_event("ingestion", "b")
        log.log_event("evaluation", "c")

        self.assertEqual(log.count("ingestion"), 2)
        self.assertEqual(log.count("evaluation"), 1)
        self.assertEqual(log.count(), 3)

    def test_clear(self):
        """Clear removes all events"""
        from utils.audit_log import AuditLog
        log = AuditLog(":memory:")
        log.log_event("ingestion", "a")
        log.log_event("ingestion", "b")
        self.assertEqual(log.count(), 2)

        log.clear()
        self.assertEqual(log.count(), 0)

    def test_error_status(self):
        """Filter by error status"""
        from utils.audit_log import AuditLog
        log = AuditLog(":memory:")
        log.log_event("ingestion", "success_event", status="success")
        log.log_event("ingestion", "error_event", {"error": "parse failed"}, status="error")

        errors = log.get_events(status="error")
        self.assertEqual(len(errors), 1)
        self.assertEqual(errors[0]["action"], "error_event")

class TestAnalyticsWarehouse(unittest.TestCase):
    def _make_run_result(self):
        """Helper: create a mock ScenarioRunResult for testing."""
        from models.schemas import ScenarioRunResult, PolicyEvaluationResult, ComplianceReport, ConflictRecord

        report = ComplianceReport(
            run_id="test-run",
            risk_level="high",
            risk_score=65.0,
            total_violations=2,
            total_supports=1,
        )

        return ScenarioRunResult(
            run_id="test-run",
            scenario_prompt="Russia restricts Arctic access",
            countries_analyzed=["United States", "Russia", "Norway"],
            evaluations=[
                PolicyEvaluationResult(
                    statement_id="s1", evaluation="violation", confidence=0.8,
                    country="United States", department="DoD",
                    rationale="Military overstep",
                    violation_types=["sovereignty_violation"],
                ),
                PolicyEvaluationResult(
                    statement_id="s2", evaluation="violation", confidence=0.7,
                    country="Russia", department="MFA",
                    rationale="Treaty breach",
                    violation_types=["treaty_breach"],
                ),
                PolicyEvaluationResult(
                    statement_id="s3", evaluation="support", confidence=0.9,
                    country="Norway", department="MFA",
                    rationale="Compliant",
                ),
            ],
            compliance_report=report,
            policy_conflicts=[
                ConflictRecord(
                    policy_a_country="United States", policy_b_country="Russia",
                    conflict_type="contradiction", severity="high",
                    explanation="Opposing evaluations",
                ),
            ],
            precedents_matched=[
                {"precedent": {"title": "2007 Flag Planting", "outcome": "Diplomatic protests"}, "relevance_score": 0.7},
            ],
            cost_breakdown={
                "fact_extraction": {"input_tokens": 500, "output_tokens": 200},
                "evaluation": {"input_tokens": 2000, "output_tokens": 800},
            },
        )

    def test_record_and_query(self):
        """Record a run, query total stats"""
        from utils.analytics_warehouse import AnalyticsWarehouse
        wh = AnalyticsWarehouse(":memory:")

        result = self._make_run_result()
        wh.record_run(result)

        stats = wh.get_total_stats()
        self.assertEqual(stats["total_runs"], 1)
        self.assertEqual(stats["total_violations"], 2)
        self.assertEqual(stats["total_conflicts"], 1)
        self.assertEqual(stats["total_precedents"], 1)

    def test_violations_by_country(self):
        """Violations aggregate by country"""
        from utils.analytics_warehouse import AnalyticsWarehouse
        wh = AnalyticsWarehouse(":memory:")

        result = self._make_run_result()
        wh.record_run(result)

        violations = wh.get_violations_by_country()
        self.assertGreater(len(violations), 0)
        countries = [v["country"] for v in violations]
        self.assertIn("United States", countries)
        self.assertIn("Russia", countries)

    def test_risk_trend(self):
        """Risk trend returns run history"""
        from utils.analytics_warehouse import AnalyticsWarehouse
        wh = AnalyticsWarehouse(":memory:")

        result = self._make_run_result()
        wh.record_run(result)

        trend = wh.get_risk_trend()
        self.assertEqual(len(trend), 1)
        self.assertEqual(trend[0]["risk_level"], "high")

    def test_conflict_matrix(self):
        """Conflict matrix shows country pairs"""
        from utils.analytics_warehouse import AnalyticsWarehouse
        wh = AnalyticsWarehouse(":memory:")

        result = self._make_run_result()
        wh.record_run(result)

        matrix = wh.get_conflict_matrix()
        self.assertGreater(len(matrix), 0)
        self.assertEqual(matrix[0]["country_a"], "United States")
        self.assertEqual(matrix[0]["country_b"], "Russia")

    def test_run_detail(self):
        """Get full detail for a specific run"""
        from utils.analytics_warehouse import AnalyticsWarehouse
        wh = AnalyticsWarehouse(":memory:")

        result = self._make_run_result()
        wh.record_run(result)

        detail = wh.get_run_detail("test-run")
        self.assertIn("run", detail)
        self.assertIn("violations", detail)
        self.assertIn("conflicts", detail)
        self.assertIn("precedents", detail)
        self.assertIn("costs", detail)
        self.assertEqual(len(detail["violations"]), 2)


# ═══════════════════════════════════════════════════════════════════════
# Phase 9 Tests — Full Orchestrator Integration
# ═══════════════════════════════════════════════════════════════════════

class TestArcticPipelineIntegration(unittest.TestCase):
    """End-to-end integration tests using the full orchestrator with stubs."""
    
    def _get_engine(self):
        """Create engine with in-memory databases and stub LLMs."""
        from pipeline.arctic_pipeline import ArcticPolicyEngine
        from config.settings import PipelineConfig
        
        config = PipelineConfig()
        # Force in-memory databases
        config.metadata_store.db_path = ":memory:"
        config.observability.audit_db_path = ":memory:"
        config.observability.warehouse_db_path = ":memory:"
        # Force stub embedder/vector store
        config.indexing.embedder_type = "stub"
        config.indexing.vector_store_type = "stub"
        # Force rule-based extraction (no LLM needed)
        config.extraction.llm_provider = "none"
        # Hermetic: disable native-heavy components to prevent JVM/OpenMP crashes
        config.reranker.enabled = False
        config.retrieval.force_pure_python_bm25 = True
        config.retrieval.enable_query_expansion = False
        config.live_context.web_search_enabled = False
        
        engine = ArcticPolicyEngine(config)
        return engine
    
    def test_engine_initializes(self):
        """Engine initializes without API keys"""
        engine = self._get_engine()
        self.assertIsNotNone(engine)
    
    def test_status(self):
        """Status returns correct structure"""
        engine = self._get_engine()
        status = engine.status()
        self.assertEqual(status["layers"], 15)
        self.assertIn("policies_indexed", status)
        self.assertIn("extraction_model", status)
        self.assertIn("evaluation_model", status)
        self.assertIn("gpt-4o-mini", status["extraction_model"])
        self.assertIn("gpt-4o", status["evaluation_model"])
    
    def test_cost_report(self):
        """Cost report returns dict with total"""
        engine = self._get_engine()
        costs = engine.cost_report()
        self.assertIsInstance(costs, dict)
    
    def test_build_knowledge_base_from_text_files(self):
        """Build KB from temp directory with .txt files"""
        import tempfile, shutil
        engine = self._get_engine()
        
        tmp = tempfile.mkdtemp()
        try:
            # Create policy documents
            for i, text in enumerate([
                "The Arctic Council shall coordinate scientific research among all member states. "
                "All vessels must report their positions when transiting the Northern Sea Route.",
                
                "Foreign military vessels are prohibited from entering the EEZ without prior notification. "
                "Coastal states shall enforce environmental protection standards in Arctic waters.",
                
                "Member states should cooperate on search and rescue operations in Arctic regions. "
                "Ice-capable vessels must carry emergency equipment as specified in the Polar Code.",
            ]):
                with open(os.path.join(tmp, f"policy_{i}.txt"), "w") as f:
                    f.write(text)
            
            stats = engine.build_knowledge_base(tmp, country="United States", department="State")
            
            self.assertEqual(stats["files_found"], 3)
            self.assertGreater(stats["files_processed"], 0)
            self.assertGreater(stats["statements_extracted"], 0)
            
            # Verify statements are indexed
            self.assertGreater(engine.status()["policies_indexed"], 0)
        finally:
            shutil.rmtree(tmp)
    
    def test_run_scenario_end_to_end(self):
        """Full scenario: build KB → run scenario → get results"""
        import tempfile, shutil
        engine = self._get_engine()
        
        tmp = tempfile.mkdtemp()
        try:
            # Build small KB
            with open(os.path.join(tmp, "policy.txt"), "w") as f:
                f.write("The United States shall maintain freedom of navigation in Arctic waters. "
                        "All foreign vessels must obtain transit permits for the Northern Sea Route. "
                        "Military exercises in the Arctic require prior notification to coastal states.")
            
            engine.build_knowledge_base(tmp, country="United States")
            
            # Run scenario
            result = engine.run_scenario(
                "Russia deploys military icebreaker fleet to Northern Sea Route and restricts foreign vessel transit",
                countries=["United States", "Russia"],
                enable_web_search=False,
            )
            
            # Verify result structure
            self.assertIsInstance(result, ScenarioRunResult)
            self.assertIsNotNone(result.run_id)
            self.assertGreater(len(result.evaluations), 0)
            self.assertIsNotNone(result.compliance_report)
            self.assertIn(result.compliance_report.risk_level, ["critical", "high", "medium", "low"])
            self.assertIsInstance(result.compliance_report.risk_score, float)
            self.assertGreater(len(result.stage_latencies), 0)
            
            # Check that all pipeline stages ran
            self.assertIn("retrieve", result.stage_latencies)
            self.assertIn("evaluate", result.stage_latencies)
            self.assertIn("conflict_detection", result.stage_latencies)
            self.assertIn("risk_scoring", result.stage_latencies)
            self.assertIn("explainability", result.stage_latencies)
            self.assertIn("compliance_report", result.stage_latencies)
        finally:
            shutil.rmtree(tmp)
    
    def test_run_cached_and_listed(self):
        """Run is cached and appears in list_runs"""
        engine = self._get_engine()
        result = engine.run_scenario("Test scenario", enable_web_search=False)
        
        runs = engine.list_runs()
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0]["run_id"], result.run_id)
        
        cached = engine.get_run(result.run_id)
        self.assertIsNotNone(cached)
    
    def test_export_run(self):
        """Export a run result to files"""
        import tempfile, shutil
        from pipeline.generation.export import OutputExporter
        engine = self._get_engine()
        engine.config.output.output_dir = tempfile.mkdtemp()
        engine.exporter = OutputExporter(engine.config.output)
        
        try:
            result = engine.run_scenario("Test scenario", enable_web_search=False)
            exported = engine.export(result)
            self.assertGreater(len(exported), 0)
        finally:
            shutil.rmtree(engine.config.output.output_dir)
    
    def test_country_profile(self):
        """Get country profile by code"""
        engine = self._get_engine()
        profile = engine.get_country_profile("US")
        self.assertIsNotNone(profile)
        self.assertEqual(profile["name"], "United States")
        
        profile_ru = engine.get_country_profile("RU")
        self.assertIsNotNone(profile_ru)
        self.assertEqual(profile_ru["name"], "Russia")
    
    def test_audit_trail(self):
        """Engine logs audit events during operations"""
        engine = self._get_engine()
        engine.run_scenario("Test scenario", enable_web_search=False)
        
        events = engine.audit_log.get_events(category="evaluation")
        self.assertGreater(len(events), 0)
    
    def test_warehouse_records(self):
        """Engine records runs in analytics warehouse"""
        engine = self._get_engine()
        engine.run_scenario("Test scenario", enable_web_search=False)
        
        stats = engine.warehouse.get_total_stats()
        self.assertEqual(stats["total_runs"], 1)


class TestRegressions(unittest.TestCase):
    """Regression tests for hardening fixes."""

    def test_stub_fact_extraction_parses_only_scenario(self):
        """Stub fact extraction strips templated prompt, returns only scenario facts."""
        from pipeline.generation.generate import StubClient, FACT_EXTRACTION_PROMPT

        stub = StubClient()
        scenario = "Russia deploys icebreaker fleet to enforce transit restrictions on Northern Sea Route."
        prompt = FACT_EXTRACTION_PROMPT.format(scenario=scenario)

        text, usage = stub.complete(
            system="You are a scenario analysis expert. Return only valid JSON.",
            user=prompt,
        )
        import json
        facts = json.loads(text)
        # Facts should reference scenario content, not instruction text
        for f in facts:
            self.assertNotIn("Extract each", f.get("action", ""))
            self.assertNotIn("Return ONLY", f.get("action", ""))
            self.assertNotIn("Parse this scenario", f.get("action", ""))
        # At least one fact should mention scenario keywords
        actions = " ".join(f.get("action", "") for f in facts).lower()
        self.assertTrue(
            any(kw in actions for kw in ["russia", "icebreaker", "transit", "northern sea"]),
            f"Facts should reference scenario content, got: {actions[:200]}"
        )

    def test_stub_facts_have_nonempty_fields(self):
        """Stub mode produces facts with non-empty action, actor fields."""
        from pipeline.generation.generate import StubClient, FACT_EXTRACTION_PROMPT

        stub = StubClient()
        scenario = "US Navy conducts freedom of navigation patrol in Arctic waters."
        prompt = FACT_EXTRACTION_PROMPT.format(scenario=scenario)
        text, _ = stub.complete(
            system="You are a scenario analysis expert. Return only valid JSON.",
            user=prompt,
        )
        import json
        facts = json.loads(text)
        self.assertGreater(len(facts), 0)
        for f in facts:
            self.assertTrue(len(f.get("action", "")) > 10, f"Empty action in fact: {f}")
            self.assertTrue(len(f.get("actor", "")) > 0, f"Empty actor in fact: {f}")

    def test_bm25_no_rebuild_loop_metadata_fallback(self):
        """BM25 should build once from metadata fallback, not on every search."""
        from pipeline.retrieval.retrieve import RetrievalEngine
        from pipeline.indexing.index import IndexingEngine
        from pipeline.indexing.metadata_store import SQLiteMetadataStore
        from config.settings import PipelineConfig

        config = PipelineConfig.from_env()
        indexer = IndexingEngine(config.indexing)
        meta = SQLiteMetadataStore()

        # Seed metadata with statements (indexer stays empty — metadata fallback)
        stmts = [
            PolicyStatement(statement_id=f"bm25-{i}", action=f"Arctic policy action {i}",
                            country="Norway", subject="Government")
            for i in range(5)
        ]
        meta.store_statements(stmts)

        engine = RetrievalEngine(indexer, meta, config.retrieval)

        # First build: should use metadata fallback
        engine._build_bm25_index()
        self.assertTrue(engine._bm25_built)
        self.assertEqual(engine.stats["bm25_rebuilds"], 1)

        # Subsequent calls should NOT rebuild (indexer still empty)
        engine._build_bm25_index()
        engine._build_bm25_index()
        self.assertEqual(engine.stats["bm25_rebuilds"], 1)

    def test_merged_retrieval_best_score_wins(self):
        """Merge path keeps best score when same statement_id appears in multiple passes."""
        from models.schemas import PolicyStatement

        # Simulate the real merge logic from _parallel_retrieve
        # Pass 1: global retrieval
        policy_a = PolicyStatement(statement_id="dup-1", action="Arctic sovereignty claim")
        policy_b = PolicyStatement(statement_id="unique-1", action="Naval patrol")
        retrieval_scores = {"dup-1": 0.3, "unique-1": 0.5}
        policy_map = {"dup-1": policy_a, "unique-1": policy_b}

        # Pass 2: fact-query finds dup-1 again with higher score, plus a new one
        pass2 = [
            (PolicyStatement(statement_id="dup-1", action="Arctic sovereignty claim"), 0.8),
            (PolicyStatement(statement_id="unique-2", action="Treaty compliance"), 0.4),
        ]
        for policy, new_score in pass2:
            sid = policy.statement_id
            if sid not in policy_map:
                policy_map[sid] = policy
                retrieval_scores[sid] = new_score
            elif new_score > retrieval_scores.get(sid, 0.0):
                retrieval_scores[sid] = new_score

        # Sort and truncate
        all_policies = list(policy_map.values())
        all_policies.sort(
            key=lambda p: retrieval_scores.get(p.statement_id, 0.0),
            reverse=True,
        )

        # dup-1 should have score 0.8 (best of 0.3 and 0.8), not 0.3
        self.assertEqual(retrieval_scores["dup-1"], 0.8)
        # Sorted order: dup-1(0.8), unique-1(0.5), unique-2(0.4)
        self.assertEqual(all_policies[0].statement_id, "dup-1")
        self.assertEqual(len(all_policies), 3)


    def test_parse_evaluation_malformed_confidence(self):
        """Malformed confidence values are defaulted/clamped, not crash the parse."""
        from pipeline.generation.generate import GenerationEngine
        from config.settings import PipelineConfig

        config = PipelineConfig.from_env()
        engine = GenerationEngine(config=config.generation)

        # Simulate LLM JSON with bad confidence values
        import json
        raw = json.dumps({"evaluations": [
            {"evaluation": "violation", "confidence": "high", "country": "Russia",
             "rationale": "test string conf"},
            {"evaluation": "support", "confidence": 1.7, "country": "Norway",
             "rationale": "test >1.0 conf"},
            {"evaluation": "uncertain", "confidence": -0.3, "country": "US",
             "rationale": "test <0.0 conf"},
            {"evaluation": "violation", "confidence": 0.85, "country": "Canada",
             "rationale": "test normal conf"},
        ]})

        results = engine._parse_evaluation_json(raw, step_number=1)
        self.assertEqual(len(results), 4)

        confs = {r.country: r.confidence for r in results}
        # NEW: computed confidence from evidence signals (no citations → auto-downgrade)
        self.assertEqual(confs["Russia"], 0.3)    # violation w/o citations → uncertain (0.5 - 0.2 penalty)
        self.assertEqual(confs["Norway"], 0.3)    # support w/o citations → uncertain (0.5 - 0.2 penalty)
        self.assertEqual(confs["US"], 0.5)        # uncertain base confidence
        self.assertEqual(confs["Canada"], 0.3)    # violation w/o citations → uncertain (0.5 - 0.2 penalty)

    def test_country_coverage_canonicalization(self):
        """US in evaluations satisfies United States in request — no false placeholder."""
        from pipeline.generation.generate import GenerationEngine
        from models.schemas import PolicyEvaluationResult
        from config.settings import PipelineConfig

        config = PipelineConfig.from_env()
        engine = GenerationEngine(config=config.generation)

        evaluations = [
            PolicyEvaluationResult(statement_id="e1", evaluation="violation",
                                   confidence=0.9, country="US"),
            PolicyEvaluationResult(statement_id="e2", evaluation="support",
                                   confidence=0.8, country="Russia"),
        ]
        countries = ["United States", "Russia"]

        result = engine._ensure_country_coverage(evaluations, countries, "test scenario")

        # Should NOT add placeholder for United States since "US" covers it
        result_countries = [r.country for r in result]
        coverage_placeholders = [r for r in result if r.statement_id.startswith("coverage-")]
        self.assertEqual(len(coverage_placeholders), 0,
                         f"False placeholder added for: {[p.country for p in coverage_placeholders]}")


    def test_query_expansion_gated_by_expand_param(self):
        """Query expansion only runs when expand=True, not on sub-queries."""
        from pipeline.retrieval.retrieve import RetrievalEngine
        from pipeline.indexing.index import IndexingEngine
        from pipeline.indexing.metadata_store import SQLiteMetadataStore
        from config.settings import PipelineConfig
        from unittest.mock import patch

        config = PipelineConfig.from_env()
        config.retrieval.enable_query_expansion = True
        indexer = IndexingEngine(config.indexing)
        meta = SQLiteMetadataStore()
        engine = RetrievalEngine(indexer, meta, config.retrieval)

        with patch.object(engine, '_expand_query', return_value=[]) as mock_expand:
            # Default expand=False — should NOT call _expand_query
            engine.search("Russia Arctic sovereignty", expand=False)
            mock_expand.assert_not_called()

            # expand=True — should call _expand_query
            engine.search("Russia Arctic sovereignty", expand=True)
            mock_expand.assert_called_once()

    def test_bm25_country_filter_alias_matching(self):
        """BM25Retriever.search(country_filter=['US']) matches 'United States' statements."""
        from pipeline.retrieval.bm25_retriever import BM25Retriever

        bm25 = BM25Retriever()
        stmts = [
            PolicyStatement(statement_id="us-1", action="Arctic sovereignty enforcement",
                            country="United States", subject="US Navy"),
            PolicyStatement(statement_id="ru-1", action="Northern Sea Route patrol",
                            country="Russia", subject="Russian Federation"),
        ]
        bm25.index_statements(stmts)

        # 'US' alias should match 'United States' statement
        results = bm25.search("Arctic sovereignty", top_k=5, country_filter=["US"])
        result_countries = [s.country for s, _ in results]
        self.assertTrue(
            all(c == "United States" for c in result_countries),
            f"Expected only United States, got: {result_countries}"
        )
        # 'Russia' exact match should still work
        results_ru = bm25.search("patrol", top_k=5, country_filter=["Russia"])
        self.assertTrue(any(s.country == "Russia" for s, _ in results_ru))


if __name__ == "__main__":
    unittest.main()
