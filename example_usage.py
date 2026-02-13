"""
Example Usage — Python API Demo Script
Demonstrates how to use the ARCTIC pipeline programmatically.
"""

from src.pipeline.arctic_pipeline import ArcticPipeline
from src.config.settings import settings, estimate_cost


def main():
    # ── Initialize pipeline ───────────────────────────────────────────
    pipeline = ArcticPipeline(config={
        "openai_api_key": settings.openai.api_key,
        "embedding_model": settings.openai.embedding_model,
        "evaluation_model": settings.openai.evaluation_model,
    })
    pipeline.initialize()

    # ── Run a sample query ────────────────────────────────────────────
    query = "What are the GDPR requirements for cross-border data transfers?"
    print(f"\n{'='*60}")
    print(f"Query: {query}")
    print(f"{'='*60}\n")

    result = pipeline.run(query)

    print(f"Status:  {result.get('status')}")
    print(f"Layers:  {result.get('layers_executed')}")

    # ── Cost estimate ─────────────────────────────────────────────────
    est = estimate_cost("gpt-4o", input_tokens=2000, output_tokens=500)
    print(f"\nEstimated cost for GPT-4o call: ${est:.4f}")

    # ── Health check ──────────────────────────────────────────────────
    health = pipeline.health_check()
    print(f"\nPipeline health: {health}")


if __name__ == "__main__":
    main()
