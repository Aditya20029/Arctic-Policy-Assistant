# Arctic Policy Intelligence Engine

**Production-grade accuracy-first Arctic policy analysis system.**

Built for GMU DAEN — Ingests policy documents from 8 Arctic nations, evaluates geopolitical scenarios for compliance violations, cross-country conflicts, and escalation risk.

## Quick Start (Windows)

### System Requirements
- **OS**: Windows 10/11
- **RAM**: 4GB minimum, 8GB recommended
- **Disk Space**: ~2GB free (includes dependencies, data, embeddings)
- **Internet**: Required for API calls and package installation

### Prerequisites
- **Python 3.10+** — [Download from python.org](https://www.python.org/downloads/)
  - ✅ During install: Check "Add Python to PATH"
  - Verify: `python --version` in PowerShell/CMD
- **Git** — [Download from git-scm.com](https://git-scm.com/download/win)
  - Verify: `git --version`
- **API Keys** (required):
  - OpenAI API key — [Get here](https://platform.openai.com/api-keys)
  - Tavily API key — [Get here](https://tavily.com/)

### 1. Clone Repository
```powershell
# Replace <repository-url> with your actual GitHub repo URL
git clone https://github.com/your-org/Capstone.git
cd Capstone
```

### 2. Set Up Environment Variables
```powershell
# Copy example file
copy .env.example .env

# Edit .env file with Notepad
notepad .env
```

Add your API keys:
```
OPENAI_API_KEY=sk-proj-...
TAVILY_API_KEY=tvly-...
API_KEY=                    # Optional: leave empty for dev mode
```

### 3. Run Setup (PowerShell)
```powershell
# Create virtual environment
python -m venv .venv

# Activate virtual environment
.\.venv\Scripts\Activate.ps1

# If you get execution policy error, run:
# Set-ExecutionPolicy -ExecutionPolicy RemoteSigned -Scope CurrentUser

# Install dependencies
pip install -r requirements.txt

# Initialize database
python scripts/init_db.py

# Extract policy document links
python scripts/extract_links_from_docx.py data/docx/*.docx

# Ingest documents
python scripts/ingest_curated.py

# Build objectives registry
python scripts/build_objectives.py --mode heuristic

# Deduplicate chunks
python scripts/dedup_chunks.py

# Build embeddings (requires OpenAI API key)
python scripts/build_embeddings.py
```

### 4. Start Server
```powershell
# Make sure virtual environment is activated
uvicorn app.main:app --reload --port 8000
```

Server runs at: **http://localhost:8000**

### 5. Test System
```powershell
# In a new PowerShell window (activate .venv first)
pytest tests/test_smoke.py -v

# Run full evaluation
python scripts/evaluate_scenarios.py --url http://localhost:8000 --input eval/scenario_eval.jsonl
```

### Expected Setup Time
- **First-time setup**: ~10-15 minutes
- **Database initialization**: ~30 seconds
- **Document ingestion**: ~2-3 minutes (depends on document count)
- **Embeddings build**: ~3-5 minutes (depends on chunk count + OpenAI API speed)

### What You Should See
After setup completes:
- Database file: `data/curated.db` (~50-100MB)
- FAISS index: `data/faiss_index/` directory
- Server log: `INFO: Uvicorn running on http://127.0.0.1:8000`
- Access dashboard: Open browser to http://localhost:8000

### Troubleshooting (Windows)

**❌ "python: command not found"**
- Reinstall Python with "Add to PATH" checked
- Or use full path: `C:\Users\YourName\AppData\Local\Programs\Python\Python310\python.exe`

**❌ "Scripts\Activate.ps1 cannot be loaded"**
```powershell
Set-ExecutionPolicy -ExecutionPolicy RemoteSigned -Scope CurrentUser
```

**❌ "pip install fails with SSL error"**
```powershell
python -m pip install --upgrade pip
pip install --trusted-host pypi.org --trusted-host files.pythonhosted.org -r requirements.txt
```

**❌ "No module named 'app'"**
- Make sure you're in the Capstone directory
- Activate virtual environment: `.\.venv\Scripts\Activate.ps1`

**❌ "OpenAI API error: Invalid API key"**
- Check `.env` file has correct key: `OPENAI_API_KEY=sk-proj-...`
- No spaces around `=`
- Key must start with `sk-proj-` or `sk-`

**❌ "uvicorn: command not found"**
```powershell
# Activate venv first
.\.venv\Scripts\Activate.ps1
# Then install uvicorn
pip install uvicorn
```

**❌ Wildcard `*.docx` not working**
```powershell
# PowerShell alternative
Get-ChildItem data\docx\*.docx | ForEach-Object { python scripts/extract_links_from_docx.py $_.FullName }
```

### Using the System

Once the server is running at http://localhost:8000:

**Open the Dashboard**
- Navigate to http://localhost:8000 in your browser
- Two tabs available: **Chat** and **Scenario Analysis**

**Chat Tab** - Ask policy questions:
```
Example: "What are Russia's Arctic sovereignty claims?"
```

**Scenario Analysis Tab** - Evaluate geopolitical scenarios:
```
Example: "US Navy conducts freedom of navigation operation near Russian Arctic waters"
```

**API Examples** (using PowerShell):
```powershell
# Health check
curl http://localhost:8000/health

# Chat endpoint
curl -X POST http://localhost:8000/chat `
  -H "Content-Type: application/json" `
  -d '{"question": "What are Canada Arctic policies?"}'

# Scenario analysis
curl -X POST http://localhost:8000/scenario/analyze `
  -H "Content-Type: application/json" `
  -d '{"scenario": "China requests to build research station in Norwegian Arctic"}'
```

**View Results**:
- Results appear in dashboard UI with citations, violations, risk scores
- Evaluation results saved to `eval_runs/` directory
- Audit logs in SQLite: `data/curated.db` → `audit_log` table

### Daily Usage (After Initial Setup)

If you've already completed setup and just need to start the server:

```powershell
# Navigate to project directory
cd Capstone

# Activate virtual environment
.\.venv\Scripts\Activate.ps1

# Start server
uvicorn app.main:app --reload --port 8000
```

Open http://localhost:8000 in your browser.

To stop the server: Press `Ctrl+C` in PowerShell

### Expected Costs (OpenAI API)

Based on typical usage:

| Operation | Cost per Request | Notes |
|-----------|-----------------|-------|
| **Chat Query** | ~$0.01-0.03 | Depends on context retrieved |
| **Scenario Analysis** | ~$0.05-0.15 | More extensive evaluation |
| **Initial Embeddings** | ~$0.50-2.00 | One-time cost for full document set |
| **Monthly (moderate use)** | ~$5-20 | 100-200 queries/scenarios |

💡 **Tip**: Monitor usage at https://platform.openai.com/usage

## Quick Start (macOS/Linux)

### One-Command Bootstrap
```bash
cp .env.example .env
# Edit .env and add OPENAI_API_KEY, TAVILY_API_KEY

bash scripts/bootstrap_poc.sh
```

Bootstrap automatically:
1. Creates venv + installs dependencies
2. Initializes SQLite database
3. Extracts URLs from DOCX files
4. Ingests curated sources
5. Builds objectives registry
6. Deduplicates chunks
7. Builds FAISS embeddings
8. Starts server on :8000

## Hard Rules Enforced

- LLM **never outputs URLs** (stripped + blocked server-side)
- LLM can only cite **source IDs** (`C...` for curated, `W...` for web)
- **No evidence → no answer** (status=insufficient_evidence) — both chat and scenario
- **status=ok requires citations** (no-citation = auto-downgrade)
- Evidence quotes **verified** against actual chunk text (fuzzy match)
- **Multi-source triangulation** — confidence boosted when 2+ sources agree

## Pipeline Architecture

### Chat (`POST /chat`)
1. **Hybrid retrieval** — BM25 (FTS5) + FAISS vector (cosine sim) + thesaurus expansion — parallel
2. **Tavily web search** — always-on, open web with allowlist preference — parallel with curated
3. **LLM reranker** — gpt-5-nano scores each chunk for relevance
4. **Answer** — gpt-5-mini with Structured Outputs
5. **Verifier** — gpt-5-nano with severity levels (HIGH/LOW), escalation to gpt-5.1 on HIGH issues only

### Scenario (`POST /scenario/analyze`)
1. **Parser** — gpt-5-nano extracts actions + countries
2. **Retrieval** — hybrid BM25+FAISS + web + country-filtered boost + reranker
3. **Evaluation** — per-country evidence ranking, multi-batch (8 obj/batch), parallel
4. **Report** — deterministic summary + gpt-5-mini narrative
5. **Analysis** — 8-dimension risk scoring, cross-country conflict detection, policy gap detection

### Endpoints
| Endpoint | Purpose |
|----------|---------|
| `POST /chat` | Policy Q&A with grounded answers |
| `POST /scenario/analyze` | Full scenario impact analysis |
| `GET /health` | System status + data freshness |
| `POST /feedback` | User feedback (1-5 rating) |
| `GET /feedback/summary` | Feedback analytics |
| `GET /admin/data-status` | Data freshness + recommendations |

## One-Command Bootstrap

```bash
cp .env.example .env
# Fill OPENAI_API_KEY, TAVILY_API_KEY, and optionally API_KEY

bash scripts/bootstrap_poc.sh
```

Bootstrap pipeline:
1. Creates venv + installs deps
2. Initializes SQLite DB (chunks, objectives, embeddings, feedback, audit_log)
3. Extracts URLs from DOCX link directories
4. Ingests curated sources (sentence-boundary chunking + title extraction)
5. Builds objectives registry (heuristic extraction with false-positive filters)
6. Deduplicates chunks (SHA-256 exact + Jaccard near-duplicate)
7. Builds FAISS embeddings (text-embedding-3-small)
8. Starts FastAPI on :8000

## Manual Setup

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env

python scripts/init_db.py
python scripts/extract_links_from_docx.py data/docx/*.docx
python scripts/ingest_curated.py
python scripts/build_objectives.py --mode heuristic
python scripts/dedup_chunks.py
python scripts/build_embeddings.py

uvicorn app.main:app --reload --port 8000
```

## Security

- **API key auth** via `x-api-key` header (set `API_KEY` env var; empty = dev mode)
- **Rate limiting** — 30 requests/minute per IP (configurable via `RATE_LIMIT_PER_MINUTE`)
- **Input validation** — 5000 char max on all inputs
- **URL guardrail** — LLM output stripped of all URLs server-side

## Testing

```bash
# Smoke tests
pytest tests/test_smoke.py -v

# Full 14-scenario evaluation benchmark
python scripts/evaluate_scenarios.py --url http://localhost:8000 --input eval/scenario_eval.jsonl
```

## Design Decisions

| Decision | Rationale |
|----------|-----------|
| **Hybrid BM25 + FAISS + reranker** | BM25 catches keyword matches, FAISS catches semantic, reranker orders by relevance |
| **Always-on web search** | More evidence = better accuracy; curated + web run in parallel |
| **Severity-based verifier** | HIGH issues trigger escalation; LOW issues (temporal hedge, minor phrasing) pass |
| **Multi-source triangulation** | 2+ sources → confidence boost; single source → confidence cap at 0.7 |
| **Per-country evidence ranking** | Each country's eval batch sees its most relevant evidence first |
| **Audit logging** | Every request logged with timing, cost, quality metrics |
| **contextvars cost tracking** | Async-safe per-request cost accumulation |

## License

MIT

---

*Arctic Policy Intelligence Engine — GMU DAEN*

