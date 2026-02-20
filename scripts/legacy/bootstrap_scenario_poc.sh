#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."
echo "=== Arctic Policy Bot — Scenario POC Bootstrap ==="

# ── .env ──
if [ ! -f .env ]; then
    echo "Copying .env.example -> .env (edit API keys!)"
    cp .env.example .env
fi

# ── Resolve DOCX paths ──
DOCX_DIR="data/docx"
ALT_DIR="/mnt/data"
DOCX_FILES=(
    "Norway_Arctic_Policy_All_Links.docx"
    "Arctic_Policy_Documents_Link_Compendium.docx"
    "Arctic_Policy_ALL_Links_Expanded.docx"
    "Arctic_Policy_Source_Directory_144_Links.docx"
    "Sweden_Arctic_Policy_Complete_Source_Directory.docx"
    "Greenland_Arctic_Policy_Documents.docx"
)

mkdir -p "$DOCX_DIR"
for f in "${DOCX_FILES[@]}"; do
    if [ -f "$ALT_DIR/$f" ] && [ ! -f "$DOCX_DIR/$f" ]; then
        echo "  Copying $ALT_DIR/$f -> $DOCX_DIR/$f"
        cp "$ALT_DIR/$f" "$DOCX_DIR/$f"
    fi
done

# ── Init DB ──
echo ""
echo "=== Initializing database ==="
python scripts/init_db.py

# ── Extract links from DOCX ──
DOCX_ARGS=""
for f in "$DOCX_DIR"/*.docx; do
    [ -f "$f" ] && DOCX_ARGS="$DOCX_ARGS $f"
done

if [ -n "$DOCX_ARGS" ]; then
    echo ""
    echo "=== Extracting links from DOCX files ==="
    python scripts/extract_links_from_docx.py $DOCX_ARGS
else
    echo "WARNING: No .docx files found in $DOCX_DIR"
fi

# ── Ingest curated sources ──
echo ""
echo "=== Ingesting curated sources (async HTML+PDF pipelines) ==="
python scripts/ingest_curated.py

# ── Build objectives registry ──
echo ""
echo "=== Building objectives registry (heuristic mode) ==="
python scripts/build_objectives.py --mode heuristic

# ── Load relationships ──
echo ""
echo "=== Loading relationship seed ==="
python scripts/load_relationships.py data/relationship_seed.csv

# ── Summary ──
echo ""
echo "=== Bootstrap complete ==="
python -c "
import sqlite3
con = sqlite3.connect('data/curated.db')
print(f'  Sources:       {con.execute(\"SELECT COUNT(*) FROM sources\").fetchone()[0]}')
print(f'  Chunks:        {con.execute(\"SELECT COUNT(*) FROM chunks\").fetchone()[0]}')
print(f'  Objectives:    {con.execute(\"SELECT COUNT(*) FROM objectives\").fetchone()[0]}')
print(f'  Relationships: {con.execute(\"SELECT COUNT(*) FROM relationships\").fetchone()[0]}')
con.close()
"

echo ""
echo "Start server with:"
echo "  python -m uvicorn app.main:app --reload --port 8000"
echo ""
echo "Open http://localhost:8000 in your browser."
