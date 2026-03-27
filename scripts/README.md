# Scripts

## Quick Start

```bash
# First-time setup (creates DB, migrates schema, ingests everything)
python scripts/full_ingest.py

# Incremental update (skips already-ingested sources)
python scripts/full_ingest.py

# Full re-ingest from scratch
python scripts/full_ingest.py --full

# Schema migration + country backfill only (no re-ingest)
python scripts/full_ingest.py --migrate-only

# Skip expensive steps during development
python scripts/full_ingest.py --skip-embed --skip-obj
```

## Pipeline Orchestrator

| Script | Purpose |
|--------|---------|
| `full_ingest.py` | **Single-command orchestrator.** Runs all 5 stages in order: DB init → schema migration → web ingest → local file ingest → embeddings → objectives. Accepts `--full`, `--skip-embed`, `--skip-obj`, `--local-dir`, `--migrate-only`. |

## Individual Stages (called by full_ingest.py)

| Script | Purpose |
|--------|---------|
| `init_db.py` | Create all tables and indexes in `data/curated.db`. Safe to re-run (IF NOT EXISTS). |
| `migrate_schema.py` | Add structure-aware columns (`section_path`, `heading`, `ordinal_in_section`) to existing DB, rebuild FTS5 index with enriched text, and **backfill `sources.country`** for all NULL rows using URL + title patterns. Safe to re-run. |
| `ingest_curated.py` | Fetch URLs from `data/source_registry.csv`, extract text, split into parent (2048 chars) + child (512 chars) chunks with section-aware metadata, store in DB. `--full` re-fetches all; default is incremental. |
| `ingest_local_files.py` | Parse local PDFs/DOCX/TXT/HTML from `data/docx/` (or `--dir`). Detects country from title when URL gives no signal. `--full` re-ingests existing files. |
| `build_embeddings.py` | Generate `text-embedding-3-small` (1536d) embeddings for all chunks without one. `--objectives-only` to embed only objectives. `--batch-size N` (default 100). |
| `build_objectives.py` | Heuristic extraction of country policy objectives from parent chunks into the `objectives` table. `--mode heuristic`. |

## Utilities

| Script | Purpose |
|--------|---------|
| `dedup_chunks.py` | Remove duplicate chunks (exact + near-duplicate at 0.85 Jaccard threshold). Run after a full re-ingest. |
| `load_relationships.py` | Load bilateral country relationships from `data/relationship_seed.csv` into the `relationships` table. |
| `eval_retrieval.py` | Offline retrieval quality evaluation against labelled queries. |

## Evaluation

| Script | Purpose |
|--------|---------|
| `evaluate_scenarios.py` | Run scenario eval suite from `eval/scenario_eval.jsonl` against the live `/scenario/analyze` endpoint. |
| `eval_legal_brief_quality.py` | Run the 50-scenario legal-brief trust benchmark from `eval/legal_brief_eval.jsonl` against the live `/scenario/analyze` endpoint. Scores BLUF, summary, authorities, caveats, grounding hygiene, and recommendations. |
| `eval_phase_e.py` | **Phase E evaluation** — 25-scenario benchmark testing 6 evidence-first pipeline success criteria (EF routing, fallback rate, support coverage, BLUF support, authority violations, LAW findings). |
| `compare_web_ab.py` | **Web A/B comparison** — controlled 25-scenario comparison of web-on vs web-off, producing quality metrics, retrieval composition, per-scenario verdicts, and latency analysis. |
| `run_arm_b.py` | Run Arm B (web-enabled) of the A/B evaluation and save raw results to `data/eval/web_ab_arm_b_raw.json`. Takes ~60 min for 25 scenarios. |

## Incremental Update (add new sources)

1. Append rows to `data/source_registry.csv` (for web sources) or drop files in `data/docx/`
2. `python scripts/full_ingest.py` — incremental by default, only processes new items
3. No manual embedding step needed — `full_ingest.py` handles it

## Source of Truth

- Web sources: `data/source_registry.csv` — single registry, one URL per row
- Local docs: `data/docx/` — PDFs, DOCX, TXT, HTML
- Country tagging: `_URL_COUNTRY_PATTERNS` + `_TITLE_COUNTRY_PATTERNS` in `ingest_curated.py`

## Evaluation Data (in `data/eval/`)

| File | Description |
|------|-------------|
| `evaluation_progression.md` | 4-phase progression table (Pre-B1 → Post-B3 → Post-F → Post-G) with metrics and key findings |
| `web_ab_comparison.json` | Full A/B comparison results with per-arm metrics and per-scenario details |
| `web_ab_arm_b_raw.json` | Raw Arm B (web-enabled) results for 25 scenarios |

## Legacy Scripts (in `scripts/legacy/`)

Archived one-off scripts from early development. Not part of the pipeline.
