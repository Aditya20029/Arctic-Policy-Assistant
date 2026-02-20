# Scripts

## Pipeline Scripts (run in order)

| Script | Purpose |
|--------|---------|
| `init_db.py` | Create/reset the SQLite schema in `data/curated.db` |
| `full_ingest.py` | Read `data/source_registry.csv` (single source of truth) |
| `ingest_curated.py` | Fetch URLs, extract text, chunk into parent/child, store in DB. Use `--full` to re-fetch all, default is incremental |
| `dedup_chunks.py` | Remove duplicate chunks (exact + near-duplicate at 0.85 threshold) |
| `build_objectives.py` | Extract policy objectives from parent chunks. Use `--mode heuristic` |
| `build_embeddings.py` | Generate OpenAI embeddings for chunks + objectives. Use `--objectives-only` for just objectives |
| `load_relationships.py` | Load bilateral relationships from `data/relationship_seed.csv` |

## Typical Full Rebuild

```bash
python scripts/init_db.py
python scripts/full_ingest.py
python scripts/ingest_curated.py
python scripts/dedup_chunks.py
python scripts/build_objectives.py --mode heuristic
python scripts/build_embeddings.py
python scripts/load_relationships.py data/relationship_seed.csv
```

## Incremental Update (add new sources)

1. Add URLs to `data/source_registry.csv`
2. Run `python scripts/ingest_curated.py` (skips existing URLs automatically)
3. Run `python scripts/build_embeddings.py` (only embeds new chunks)

## Evaluation

| Script | Purpose |
|--------|---------|
| `evaluate_scenarios.py` | Run scenario eval suite from `eval/scenario_eval.jsonl` |

## Legacy Scripts (in `scripts/legacy/`)

Archived one-off scripts from early development. Not part of the pipeline.
