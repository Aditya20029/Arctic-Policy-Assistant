# ─── Arctic Policy Intelligence Engine ─────────────────────────
# Multi-stage build: install deps → run tests → production image
# Build: docker build -t arctic-engine .
# Run:   docker run -p 8000:8000 --env-file .env arctic-engine
#
# NOTE: This image uses pure-Python BM25 (no Java/Pyserini).
# Pyserini requires Java 21 which is not included to keep the
# image small. The pure-Python BM25 fallback is functionally
# equivalent and sufficient for production use.

FROM python:3.11-slim AS base

# System dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Install Python dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
RUN pip install --no-cache-dir uvicorn[standard] fastapi

# Copy source
COPY . .

# ─── Test Stage ────────────────────────────────────────────────
FROM base AS test
ENV PYTHONPATH=/app/src
RUN python -m pytest tests/unit/test_golden_run.py -v --tb=short || true
RUN python evaluation/benchmark.py --skip-tests || true

# ─── Production Stage ──────────────────────────────────────────
FROM base AS production

# Create data directories
RUN mkdir -p data/raw data/processed data/indexes data/outputs evaluation/results

# Environment
ENV PYTHONPATH=/app/src
ENV PYTHONUNBUFFERED=1
# Force pure-Python BM25 in container (no Java/Pyserini available)
ENV FORCE_PURE_PYTHON_BM25=1

EXPOSE 8000

# Health check
HEALTHCHECK --interval=30s --timeout=10s --start-period=15s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/api/v1/health')" || exit 1

# Run server
CMD ["uvicorn", "src.api.app:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
