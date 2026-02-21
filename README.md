# Arctic Policy Intelligence Engine

Accuracy-first Arctic policy analysis platform built for scenario evaluation across multiple countries.

The system ingests curated policy sources, retrieves evidence with hybrid search, evaluates scenario impact on policy objectives, detects cross-country tensions, computes structured risk, and serves a web dashboard.

## What Is In This Repo

- Main application (active): `app/`, `scripts/`, `tests/`, `data/`, `eval/`
- API + UI runtime entrypoint: `app/main.py`
- Frontend: static single-page dashboard in `app/static/index.html` (served by FastAPI)
- Legacy reference copy: `policy-bot-eval-poc/` (not the primary runtime)

## Core Features

- Hybrid retrieval: SQLite FTS5 (BM25-like) + FAISS vector retrieval
- Web enrichment via Tavily or Exa.ai (configurable via `WEB_SEARCH_PROVIDER`)
- LLM reranking, answering, verification, and scenario analysis
- Two scenario modes:
  - Single call: `POST /scenario/analyze`
  - Human-in-the-loop: `POST /scenario/parse` + `POST /scenario/confirm`
- Guardrails:
  - no-URL output enforcement
  - citation validation
  - no-evidence fallback
- Structured analytics:
  - cross-country conflict detection
  - policy gap detection
  - 8-dimension risk scoring
- Audit + feedback endpoints

## Requirements

- Python 3.10+
- OpenAI API key
- Tavily API key and/or Exa.ai API key

## 1. Setup Environment

### macOS/Linux

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

### Windows (PowerShell)

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env
```

## 2. Configure `.env`

Edit `.env` and set at least:

```env
OPENAI_API_KEY=sk-...
TAVILY_API_KEY=tvly-...
EXA_API_KEY=your-exa-key        # optional, for Exa.ai provider
WEB_SEARCH_PROVIDER=tavily      # "tavily" or "exa"
```

Optional:

```env
API_KEY=
```

If `API_KEY` is non-empty, clients must send `x-api-key`.

## 3. Get the Database

The knowledge base (`data/curated.db`) is **not stored in git** (113 MB SQLite file). You have two options:

### Option A — Download Pre-built Database (Recommended for teammates)

Download the shared database from Google Drive and place it in `data/`:

**[Download curated.db from Google Drive](https://drive.google.com/drive/folders/1QSAo9gXdd6md7b7TAIGN_iia6Gh312MX?usp=sharing)**

```bash
# After downloading, move it to the data/ folder:
mv ~/Downloads/curated.db data/curated.db
```

This gives you the exact same chunks, embeddings, and objectives as the team's production database. Skip to Step 4.

### Option B — Build from Scratch (First-time full setup only)

Run from repository root (~15–30 min, costs ~$0.50–2.00 in OpenAI embedding calls):

```bash
python scripts/init_db.py
python scripts/extract_links_from_docx.py data/docx/*.docx
python scripts/ingest_curated.py
python scripts/build_objectives.py --mode heuristic
python scripts/dedup_chunks.py
python scripts/build_embeddings.py
python scripts/load_relationships.py data/relationship_seed.csv
```

Notes:

- `build_embeddings.py` calls OpenAI and can take time/cost.
- If you already have a populated `data/curated.db`, you can skip rebuild steps.

## 4. Start Backend API

```bash
uvicorn app.main:app --reload --port 8000
```

## 5. Start Frontend (Dashboard)

There is **no separate frontend build step** and no Node/Vite server to start.

The frontend is served by FastAPI from `app/static/index.html` at the root route.

Dashboard commands:

```bash
# 1) Start backend (serves the dashboard)
uvicorn app.main:app --reload --port 8000

# 2) Open dashboard in browser
# macOS
open http://127.0.0.1:8000
# Linux
xdg-open http://127.0.0.1:8000
# Windows (PowerShell)
start http://127.0.0.1:8000
```

After starting Uvicorn, open:

- `http://127.0.0.1:8000`
- or `http://localhost:8000`

That page is the full frontend (Chat + Scenario Analysis + visual/report views).

## Quick Start (One Command)

```bash
cp .env.example .env
# edit .env with real keys
bash scripts/bootstrap_poc.sh
```

This script creates venv, installs dependencies, builds data pipeline, and starts the server.

## API Endpoints

| Endpoint | Method | Purpose |
|---|---|---|
| `/` | GET | Dashboard UI |
| `/health` | GET | Health + key/config + DB counts |
| `/chat` | POST | Grounded policy Q&A |
| `/scenario/parse` | POST | Parse scenario for user review |
| `/scenario/confirm` | POST | Run scenario after user confirmation |
| `/scenario/analyze` | POST | Full one-shot scenario analysis |
| `/feedback` | POST | Store user feedback |
| `/feedback/summary` | GET | Feedback stats |
| `/admin/data-status` | GET | Data freshness + recommendations |

## API Examples

### Health

```bash
curl http://127.0.0.1:8000/health
```

### Chat

```bash
curl -X POST http://127.0.0.1:8000/chat \
  -H "Content-Type: application/json" \
  -d '{"question":"What is Russia policy on the Northern Sea Route?","use_web":true}'
```

### Scenario (one-shot)

```bash
curl -X POST http://127.0.0.1:8000/scenario/analyze \
  -H "Content-Type: application/json" \
  -d '{"scenario_text":"US Navy announces FONOP near disputed Arctic waters.","use_web":true}'
```

### Scenario (interactive)

```bash
curl -X POST http://127.0.0.1:8000/scenario/parse \
  -H "Content-Type: application/json" \
  -d '{"scenario_text":"Norway expands naval patrols near Svalbard."}'
```

Then pass returned `session_id` to `/scenario/confirm` with edited countries/actions.

## Testing

Run smoke tests:

```bash
pytest tests/test_smoke.py -v
```

Run evaluation harness:

```bash
python scripts/evaluate_scenarios.py --url http://127.0.0.1:8000 --input eval/scenario_eval.jsonl
```

Outputs are written to `eval_runs/run_<timestamp>/`.

## Data and Runtime Artifacts

- Main DB: `data/curated.db`
- Checkpoints: `data/checkpoints.db`
- Evaluation runs: `eval_runs/`
- Logs: `logs/`

## Project Structure

```text
app/
  main.py
  config.py
  static/index.html
  retrievers/
  llm/
  analysis/
  guardrails/
scripts/
  init_db.py
  ingest_curated.py
  build_objectives.py
  build_embeddings.py
  dedup_chunks.py
  evaluate_scenarios.py
data/
  docx/
  allowlist_domains.yaml
  source_registry.csv
  relationship_seed.csv
tests/
  test_smoke.py
eval/
  scenario_eval.jsonl
```

## Troubleshooting

### Frontend page does not open

1. Confirm server is running:

```bash
curl http://127.0.0.1:8000/health
```

2. If health works, open exactly `http://127.0.0.1:8000/` in browser.
3. Do not open `app/static/index.html` directly from disk; it must be served by FastAPI.

### `Missing env var` on startup

`app/config.py` requires `OPENAI_API_KEY` and at least one of `TAVILY_API_KEY` or `EXA_API_KEY` (depending on `WEB_SEARCH_PROVIDER`). Set them in `.env`.

### `uvicorn: command not found`

Use activated venv, or run:

```bash
python -m uvicorn app.main:app --reload --port 8000
```

### Empty results / insufficient evidence

- Verify ingestion completed (`/admin/data-status`)
- Ensure `sources`, `chunks`, and `objectives` are non-zero in `data/curated.db`
- Run missing pipeline steps listed in `/admin/data-status` recommendations

## Security and Guardrails

- Optional header auth with `x-api-key` (`API_KEY` env)
- Per-IP rate limiting middleware
- Input length bounds on requests
- URL stripping and citation validation in generation/verification flow

## License

See `LICENSE`.
