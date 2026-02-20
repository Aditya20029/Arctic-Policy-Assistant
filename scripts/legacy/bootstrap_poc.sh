#!/usr/bin/env bash
set -euo pipefail

echo "=== Policy Bot POC — Bootstrap ==="

# ── 1. Virtual env ──
if [ ! -d ".venv" ]; then
    echo "Creating virtual environment..."
    python3 -m venv .venv
fi
source .venv/bin/activate
echo "Installing dependencies..."
pip install -q -r requirements.txt

# ── 2. .env ──
if [ ! -f ".env" ]; then
    echo "Copying .env.example → .env (fill in your API keys!)"
    cp .env.example .env
fi

# ── 3. Detect DOCX files ──
DOCX_FILES=()
DOCX_NAMES=(
    "Norway_Arctic_Policy_All_Links.docx"
    "Arctic_Policy_Documents_Link_Compendium.docx"
    "Arctic_Policy_ALL_Links_Expanded.docx"
    "Arctic_Policy_Source_Directory_144_Links.docx"
    "Sweden_Arctic_Policy_Complete_Source_Directory.docx"
    "Greenland_Arctic_Policy_Documents.docx"
)

for name in "${DOCX_NAMES[@]}"; do
    if [ -f "/mnt/data/${name}" ]; then
        DOCX_FILES+=("/mnt/data/${name}")
    elif [ -f "data/docx/${name}" ]; then
        DOCX_FILES+=("data/docx/${name}")
    fi
done

if [ ${#DOCX_FILES[@]} -eq 0 ]; then
    echo ""
    echo "WARNING: No DOCX files found."
    echo "  Place them in data/docx/ with these names:"
    for name in "${DOCX_NAMES[@]}"; do
        echo "    data/docx/${name}"
    done
    echo ""
    echo "Continuing without DOCX extraction (curated DB will be empty)."
    echo ""
fi

# ── 4. Init SQLite FTS DB ──
echo ""
echo "Initializing SQLite FTS database..."
python scripts/init_db.py

# ── 5. Extract links from DOCX (if available) ──
if [ ${#DOCX_FILES[@]} -gt 0 ]; then
    echo ""
    echo "Extracting links from ${#DOCX_FILES[@]} DOCX file(s)..."
    python scripts/extract_links_from_docx.py "${DOCX_FILES[@]}"
fi

# ── 6. Ingest curated sources (if registry exists) ──
if [ -f "data/source_registry.csv" ]; then
    echo ""
    echo "Ingesting curated sources..."
    python scripts/ingest_curated.py
else
    echo ""
    echo "Skipping ingestion (no source_registry.csv). Run extract_links_from_docx.py first."
fi

# ── 7. Build objectives registry ──
echo ""
echo "Building objectives registry..."
python scripts/build_objectives.py --mode heuristic

# ── 8. Deduplicate chunks ──
echo ""
echo "Deduplicating chunks..."
python scripts/dedup_chunks.py || echo "  Dedup skipped (non-fatal)"

# ── 9. Build embeddings (optional, improves retrieval accuracy) ──
echo ""
echo "Building chunk embeddings (this calls OpenAI API)..."
python scripts/build_embeddings.py || echo "  Embedding build skipped (non-fatal)"

# ── 10. Start server ──
echo ""
echo "=== Starting Policy Bot on http://127.0.0.1:8000 ==="
echo "    POST /chat  — ask a policy question"
echo "    Docs: http://127.0.0.1:8000/docs"
echo ""
uvicorn app.main:app --reload --port 8000
