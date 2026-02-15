#!/usr/bin/env python3
"""Build FAISS + BM25 indexes from downloaded policy documents."""
import sys, os, time
os.environ["KMP_DUPLICATE_LIB_OK"] = "TRUE"
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "src"))

from dotenv import load_dotenv
load_dotenv()

from pipeline.arctic_pipeline import ArcticPolicyEngine
from config.settings import PipelineConfig

def main():
    t0 = time.time()
    
    # Load config from .env
    config = PipelineConfig.from_env()
    
    print("Initializing engine...")
    engine = ArcticPolicyEngine(config)
    print(f"Engine ready. Status: {engine.status()['engine']}")
    print(f"  Extraction model: {config.extraction.llm_model}")
    print(f"  Embedding model: {config.indexing.embedding_model}")
    print()
    
    # Ingest from manifest (files already downloaded)
    print("Starting knowledge base build from manifest...")
    stats = engine.ingest_from_manifest(
        manifest_path="data/manifests/url_manifest.json",
        download_dir="data/raw",
        download=False,  # Already downloaded
    )
    
    print(f"\n{'='*60}")
    print(f"BUILD COMPLETE in {time.time()-t0:.1f}s")
    print(f"  Jurisdictions processed: {stats['jurisdictions_processed']}")
    print(f"  Files found: {stats['files_found']}")
    print(f"  Files processed: {stats['files_processed']}")
    print(f"  Statements extracted: {stats['statements_extracted']}")
    print(f"{'='*60}")
    
    # Save the index
    idx_path = config.indexing.index_path
    os.makedirs(os.path.dirname(idx_path), exist_ok=True)
    engine.indexer.save(idx_path)
    print(f"\nIndex saved to {idx_path}")
    print(f"Index status: {engine.indexer.status()}")

if __name__ == "__main__":
    main()
