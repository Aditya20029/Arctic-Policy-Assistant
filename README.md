# Arctic Policy Intelligence Engine — Complete Guide

## 1. What Does This Application Do?

This is an **Arctic Policy Intelligence Engine** — a web-based tool that helps analysts understand and evaluate geopolitical policies related to the Arctic region.

Think of it as a **smart research assistant** that:

- **Answers policy questions** — You type a question like *"What is Russia's policy on the Northern Sea Route?"* and it searches through a curated database of policy documents, finds relevant evidence, generates an answer backed by citations, and then *verifies its own answer* for accuracy.

- **Analyzes "what-if" scenarios** — You describe a hypothetical event like *"The US Navy announces a freedom-of-navigation operation near disputed Arctic waters"* and the system evaluates how each country would be affected, detects conflicts between nations, identifies policy gaps, and computes risk scores across 8 dimensions.

The countries covered are: **US, Russia, Norway, Denmark (including Greenland), Sweden, Finland, Iceland, Canada, China, and the UK**.

---

## 2. Core Features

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

## 3. What You Need Before Starting

### Software Requirements

Python 3.10 - 3.13
`python3 --version`

Git
`git --version`

Docker (only needed for production deployment — see Section 15)
`docker --version`

Important: Python 3.14 is **NOT** supported.

If `python3 --version` shows 3.14, install 3.13:

```bash
# macOS
brew install python@3.13

# Windows — download from python.org/downloads

# Linux
sudo apt install python3.13  # or use pyenv
```

### API Keys You Need (3 Sets)

OpenAI API Key
[platform.openai.com/api-keys](https://platform.openai.com/api-keys)
Pay-per-use (~$0.01–$0.10 per query)

Tavily API Key

[app.tavily.com](https://app.tavily.com) | Free tier (100 searches/month)

Exa.ai Key

[dashboard.exa.ai](https://dashboard.exa.ai) | Free tier (1000 searches/month)

Langfuse Key

[cloud.langfuse.com](https://cloud.langfuse.com) — free tier available

### The Knowledge Base

The application uses a pre-built SQLite database (`data/curated.db`, ~460 MB) containing curated Arctic policy documents. This file is **not stored in Git** due to its size.

**Download it here**: [Google Drive — curated.db](https://drive.google.com/drive/folders/1QSAo9gXdd6md7b7TAIGN_iia6Gh312MX?usp=sharing)

---

## 4. First-Time E2E Setup (Every Step)

Follow these steps **in order**. Each step builds on the previous one.

### Step 1: Clone the Repository

```bash
git clone https://github.com/GMU-DAEN-Program/202610-001-Team-Watchtower.git
cd 202610-001-Team-Watchtower
```

### Step 2: Open Terminal in the Project Folder

If you already cloned the repo, navigate to it:

- **Mac**: 

Press `Cmd + Space`, type "Terminal", press Enter, then:
  ```bash
  cd ~/Desktop/202610-001-Team-Watchtower   # or wherever you cloned it
  ```

- **Windows**: Press `Win + R`, type "cmd", press Enter, then:
  ```cmd
  cd %USERPROFILE%\Desktop\202610-001-Team-Watchtower
  ```

- **Linux**: Press `Ctrl + Alt + T`, then navigate to the folder

### Step 3: Create a Virtual Environment

A virtual environment keeps this project's software separate from the rest of your computer.

**Mac/Linux:**
```bash
python3.13 -m venv .venv
source .venv/bin/activate
```

**Windows (PowerShell):**
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

> After activation, you should see `(.venv)` at the beginning of your terminal prompt. This means you're inside the virtual environment.

### Step 4: Install Dependencies

```bash
pip install --upgrade pip
pip install -r requirements.txt
```

This downloads and installs all the libraries the application needs. It may take 1–3 minutes.

> **If this fails** with errors about `pyo3` or `pydantic-core`, you're on Python 3.14. Delete the venv and recreate with 3.13:

> ```bash
> rm -rf .venv
> python3.13 -m venv .venv
> source .venv/bin/activate
> pip install --upgrade pip && pip install -r requirements.txt
> ```

### Step 5: Configure Environment Variables

```bash
# Mac/Linux
cp .env.example .env

# Windows
copy .env.example .env
```

Open the `.env` file in any text editor and fill in your API keys:

```env
# REQUIRED — paste your real keys here
OPENAI_API_KEY=sk-...
TAVILY_API_KEY=tvly-...
EXA_API_KEY=your-exa-key        # optional, for Exa.ai provider
WEB_SEARCH_PROVIDER=tavily      # "tavily" or "exa"

# Langfuse keys — we'll fill them in Step 6
LANGFUSE_SECRET_KEY=
LANGFUSE_PUBLIC_KEY=
LANGFUSE_HOST=https://cloud.langfuse.com
LANGFUSE_ENABLED=true
```

### Step 6: Set Up Langfuse (LLM Monitoring)

Langfuse is a cloud-based monitoring dashboard that records every AI call the application makes — prompts, responses, token counts, cost, and latency.

1. Go to [cloud.langfuse.com](https://cloud.langfuse.com) and create a free account
2. Create a new project (name it anything, e.g., "Arctic Policy")
3. Go to **Settings** → **API Keys** → click **Create API Key**
4. Copy the **Secret Key** (`sk-lf-...`) and **Public Key** (`pk-lf-...`)
5. Paste them into your `.env`:

```env
LANGFUSE_SECRET_KEY=sk-lf-your-secret-key
LANGFUSE_PUBLIC_KEY=pk-lf-your-public-key
LANGFUSE_HOST=https://cloud.langfuse.com
LANGFUSE_ENABLED=true
```

> **Want to skip Langfuse?** The app works without it — you just won't have the monitoring dashboard. Set `LANGFUSE_ENABLED=false` in your `.env`.

### Step 7: Database Setup

#### Option A — Download Pre-built Database (Recommended for teammates)
After downloading `curated.db` from Google Drive (see Section 3), move it into the `data/` folder:

```bash
# Mac/Linux
mv ~/Downloads/curated.db data/curated.db

# Windows
move %USERPROFILE%\Downloads\curated.db data\curated.db
```
#### Option B — Build from Scratch (First-time full setup only)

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

### Step 8: Verify Everything Before Starting

Run these checks one by one:

```bash
# 1. Check config loads without errors
python -c "from app.config import OPENAI_API_KEY, EXA_API_KEY; print('Config OK')"

# 2. Check database exists and has data
python -c "
import sqlite3
con = sqlite3.connect('data/curated.db')
chunks = con.execute('SELECT COUNT(*) FROM chunks').fetchone()[0]
sources = con.execute('SELECT COUNT(*) FROM sources').fetchone()[0]
objectives = con.execute('SELECT COUNT(*) FROM objectives').fetchone()[0]
embeddings = con.execute('SELECT COUNT(*) FROM chunk_embeddings').fetchone()[0]
print(f'chunks={chunks}  sources={sources}  objectives={objectives}  embeddings={embeddings}')
assert chunks > 0, 'No chunks - database is empty!'
print('Database OK')
"
```

**Expected output:**
```
Config OK
chunks=XXXX  sources=XXX  objectives=XXX  embeddings=XXXX
Database OK
```

If all checks pass, you're ready!

---

## 5. Starting the Application

### Start the Server

Make sure your virtual environment is activated (you see `(.venv)` in your prompt), then run:

```bash
uvicorn app.main:app --reload --port 8000
```

You should see output like:

```
INFO:     Uvicorn running on http://127.0.0.1:8000
INFO:     Langfuse observability initialized (host=https://cloud.langfuse.com)
INFO:     JAG Arctic Legal Intelligence starting up (answer_model=gpt-5-mini, verify_model=gpt-5-nano, rerank=True)
INFO:     Application startup complete.
```

> **If you see `Langfuse disabled (no keys configured)`** — your `.env` Langfuse keys are missing or wrong. Go back to Step 6.
>
> **If you see `Address already in use`** — another process is using port 8000. Kill it:
> ```bash
> lsof -ti :8000 | xargs kill -9    # Mac/Linux
> ```
> Or use a different port: `uvicorn app.main:app --reload --port 8001`

### Open the Dashboard

Open your web browser and go to: **http://127.0.0.1:8000**

You should see the Arctic Policy Intelligence dashboard with a chat interface and scenario analysis panel.

---

## 6. Verify ALL Functionalities

After starting the app for the first time, test each feature to make sure everything works:

### 6a. Health Check

Open **http://127.0.0.1:8000/health** in your browser (or via terminal):

```bash
curl http://127.0.0.1:8000/health | python3 -m json.tool
```

**Verify these fields:**
- `openai_key`: "configured"
- `exa_key`: "configured"
- `curated_chunks`: > 0
- `objectives`: > 0
- `embeddings`: > 0

### 6b. Chat (Policy Q&A)

In the dashboard chat box, ask:

> What is Russia's policy on the Northern Sea Route?

**What should happen:**
- Wait 5–15 seconds
- You get an answer with citations
- Terminal shows: curated retrieval, web search, answer generation, verification
- **Langfuse**: Open [cloud.langfuse.com](https://cloud.langfuse.com) → your project → Traces → you should see a `chat-pipeline` trace

Or via terminal:
```bash
curl -X POST http://127.0.0.1:8000/chat \
  -H "Content-Type: application/json" \
  -d '{"question": "What is Russia policy on the Northern Sea Route?", "use_web": true}'
```

### 6c. Scenario Analysis (One-Shot)

In the dashboard, switch to Scenario Analysis and enter:

> US Navy announces a freedom-of-navigation operation near disputed Arctic waters

**What should happen:**
- Wait 30–90 seconds (this runs 20+ LLM calls)
- You get: per-country assessments, cross-country conflicts, policy gaps, risk scores, a full JAG brief
- **Langfuse**: Open [cloud.langfuse.com](https://cloud.langfuse.com) → Traces → you should see a `scenario-analyze` trace with nested spans

Or via terminal:
```bash
curl -X POST http://127.0.0.1:8000/scenario/analyze \
  -H "Content-Type: application/json" \
  -d '{"scenario_text": "US Navy announces FONOP near disputed Arctic waters.", "use_web": true}'
```

### 6d. Scenario Analysis (Interactive / Human-in-the-Loop)

**Phase 1 — Parse** (fast, ~3 seconds):
```bash
curl -X POST http://127.0.0.1:8000/scenario/parse \
  -H "Content-Type: application/json" \
  -d '{"scenario_text": "Norway expands naval patrols near Svalbard."}'
```

This returns a `session_id`, extracted `countries`, and `actions`. You can review and edit them.

**Phase 2 — Confirm** (use the `session_id` from Phase 1):
```bash
curl -X POST http://127.0.0.1:8000/scenario/confirm \
  -H "Content-Type: application/json" \
  -d '{
    "session_id": "PASTE_SESSION_ID_HERE",
    "countries": ["Norway", "Russia"],
    "actions": [{"actor": "Norway", "action": "Expands naval patrols", "domain": "military", "location": "Svalbard"}],
    "use_web": true
  }'
```

### 6e. Data Status

```bash
curl http://127.0.0.1:8000/admin/data-status | python3 -m json.tool
```

Should show `chunks`, `sources`, `objectives`, `embeddings` all > 0 and `needs_reingest: false`.

### 6f. Feedback

```bash
curl -X POST http://127.0.0.1:8000/feedback \
  -H "Content-Type: application/json" \
  -d '{"endpoint": "chat", "request_text": "test question", "rating": 5, "comment": "Great answer"}'
```

### 6g. Verify Langfuse Traces

1. Open [cloud.langfuse.com](https://cloud.langfuse.com) and go to your project
2. Go to **Traces** in the left sidebar
3. You should see traces for every request you made:
   - `chat-pipeline` — with nested `generate-answer` spans
   - `scenario-analyze` — with nested `scenario-pipeline`, `retrieve-scenario-evidence`, `evaluate-objectives`, `compose-report` spans
4. Click any trace to see: input/output for each LLM call, token counts, estimated cost, latency per step, chain-of-thought reasoning

---

## 7. Setting Up Langfuse (LLM Monitoring Dashboard)

Langfuse lets you see exactly what the AI is doing — every prompt, every response, every cost. We use **Langfuse Cloud**, which requires no installation.

### Step-by-Step Setup

1. Go to [cloud.langfuse.com](https://cloud.langfuse.com) and create a free account
2. Create a new project (name it anything, e.g., "Arctic Policy")
3. Go to **Settings** → **API Keys** → click **Create API Key**
4. Copy the **Secret Key** and **Public Key**
5. Open your `.env` file and set:

```env
LANGFUSE_SECRET_KEY=sk-lf-your-secret-key
LANGFUSE_PUBLIC_KEY=pk-lf-your-public-key
LANGFUSE_HOST=https://cloud.langfuse.com
LANGFUSE_ENABLED=true
```

6. Restart the application (stop it with `Ctrl+C`, then run `uvicorn app.main:app --reload --port 8000` again)
7. Use the app (ask a question or run a scenario)
8. Go back to [cloud.langfuse.com](https://cloud.langfuse.com) → your project → **Traces** — you should see your requests appearing!

### Disabling Langfuse

If you don't want monitoring, set `LANGFUSE_ENABLED=false` in your `.env`. The app works fine without it.

---

## 8. Understanding Langfuse Traces

Once Langfuse is connected, here's what you'll see:

### Traces View

Each user request creates a **trace** — a complete record of everything that happened:

| Column | What It Means |
|---|---|
| **Name** | The pipeline that ran (e.g., `chat-pipeline`, `scenario-analyze`) |
| **Timestamp** | When the request was made |
| **Latency** | Total time from request to response |
| **Cost** | Estimated cost of all AI calls in this request |
| **Tokens** | Total tokens (words) processed |

### Inside a Trace

Click on any trace to see the **nested spans** — each step of the pipeline:

For a **Chat** request:
```
chat-pipeline
  ├── generate-answer      (the AI writing the answer)
  ├── [OpenAI API call]    (the actual API request/response)
  └── [OpenAI API call]    (verification call)
```

For a **Scenario** request:
```
scenario-analyze
  ├── scenario-pipeline
  │   ├── retrieve-scenario-evidence
  │   ├── [OpenAI API call]    (evaluation)
  │   ├── [OpenAI API call]    (composition)
  │   └── [OpenAI API call]    (risk scoring)
  └── ...
```

### What to Look For

- **High latency?** — Check which span is slowest (usually the LLM calls)
- **High cost?** — Look at token counts; long prompts with lots of evidence cost more
- **Errors?** — Failed spans show in red; click to see the error message
- **Quality issues?** — Read the actual prompts and responses to understand what the AI "saw" and "said"

---

## 9. API Reference

You can also interact with the application programmatically (e.g., from scripts or other tools):

| Endpoint | Method | What It Does |
|---|---|---|
| `/` | GET | Opens the web dashboard |
| `/health` | GET | Shows system status, model config, database counts |
| `/chat` | POST | Ask a policy question |
| `/scenario/parse` | POST | Parse a scenario (step 1 of interactive mode) |
| `/scenario/confirm` | POST | Run analysis with confirmed countries/actions (step 2) |
| `/scenario/analyze` | POST | One-shot full scenario analysis |
| `/feedback` | POST | Submit feedback (rating 1–5) on a response |
| `/feedback/summary` | GET | View feedback statistics |
| `/admin/data-status` | GET | Check database health and data freshness |

### Example: Ask a Question via Terminal

```bash
curl -X POST http://127.0.0.1:8000/chat \
  -H "Content-Type: application/json" \
  -d '{"question": "What is Russia policy on the Northern Sea Route?", "use_web": true}'
```

### Example: Run a Scenario via Terminal

```bash
curl -X POST http://127.0.0.1:8000/scenario/analyze \
  -H "Content-Type: application/json" \
  -d '{"scenario_text": "US Navy announces FONOP near disputed Arctic waters.", "use_web": true}'
```

### Example: Check System Health

```bash
curl http://127.0.0.1:8000/health
```

---

## 10. System Architecture

The application is built around **five layers** that work together to answer questions and analyze scenarios.

### High-Level Overview

```
 User (browser or API client)
          │
          ▼
 ┌─────────────────────────────────┐
 │  FastAPI Server  (main.py)      │   Endpoints: /chat, /scenario/*, /health
 │  Port 8000                      │   Middleware: CORS, auth, rate limiting
 └──────────┬──────────────────────┘
            │
   ┌────────┴────────┐
   ▼                 ▼
 /chat           /scenario/analyze
   │                 │
   ▼                 ▼
 ┌─────────────────────────────────┐
 │  Retrieval Layer                │   Searches for relevant evidence
 │  ├─ Local DB (BM25 + FAISS)    │   ← curated.db (SQLite)
 │  ├─ Web search (Exa.ai)        │   ← live internet sources
 │  └─ Objectives + Relationships  │   ← policy goals, country ties
 └──────────┬──────────────────────┘
            │
            ▼
 ┌─────────────────────────────────┐
 │  AI / LLM Layer                 │   All calls go through OpenAI API
 │  ├─ Answer generation           │   gpt-5-mini
 │  ├─ Answer verification         │   gpt-5-nano
 │  ├─ Scenario parsing            │   gpt-5-nano
 │  ├─ Objective evaluation        │   gpt-5-mini
 │  ├─ Report composition          │   gpt-5-mini
 │  └─ Evidence reranking          │   gpt-5-nano
 └──────────┬──────────────────────┘
            │
            ▼
 ┌─────────────────────────────────┐
 │  Analysis Layer (no AI calls)   │   Pure algorithms
 │  ├─ Risk scoring (8 dimensions) │
 │  ├─ Conflict detection          │
 │  └─ Policy gap detection        │
 └──────────┬──────────────────────┘
            │
            ▼
 ┌─────────────────────────────────┐
 │  Safety & Logging               │
 │  ├─ Guardrails (URL strip,      │
 │  │   citation check)            │
 │  ├─ Audit log (SQLite)          │
 │  └─ Langfuse traces (cloud)     │   ← every AI call logged
 └─────────────────────────────────┘
```

### Data Pipeline Architecture

```
                    Arctic Policy Intelligence Engine
                         DATA PIPELINE ARCHITECTURE

                              ↓
                   ┌──────────────────────┐
                   │ ANALYST / DEFENSE    │
                   │ STRATEGIST           │
                   └──────────────────────┘
                              ↓
                        ASKS QUESTION
                              ↓
                   ┌──────────────────────┐
                   │ FRONTEND DASHBOARD   │
                   │ • User Interface     │
                   │ • Query Input        │
                   │ • Response Display   │
                   │ • Visualization      │
                   └──────────────────────┘
                              ↓
                        SENDS QUERY
                              ↓
                   ┌──────────────────────┐
                   │ BACKEND + LLM        │
                   │ • RestAPI            │
                   │ • Query Processing   │
                   │ • Hybrid Retrieval   │
                   │ • Answer Generation  │
                   └──────────────────────┘
                         ↓          ↑
                   QUERY CHUNKS  RETURNS ANSWER
                         ↓          ↑
                   ┌─────────────────────────────────┐         TECH STACK
                   │         DATA LAYER              │         • React
                   │                                 │         • Python
                   │ ┌─────────────────────────────┐ │         • SQL
                   │ │  RDBMS (SQL DATABASE)       │ │         • FAISS + LLM
                   │ │ • chunk records             │ │         • embeddings + LLM
                   │ │ • source IDs                │ │         • HTML
                   │ │ • chunk vectors             │ │
                   │ │ • relationships             │ │
                   │ │ • FAISS vectors             │ │
                   │ │ • FTSS indexes              │ │
                   │ │ • audit logs                │ │
                   │ └─────────────────────────────┘ │
                   │              ↑                  │
                   │    STORES CHUNKS & METADATA    │
                   │              ↑                  │
                   │ ┌─────────────────────────────┐ │
                   │ │ RAG CHUNKS & PROCESS        │ │
                   │ │ • document parsing          │ │
                   │ │ • parent-2048 chars         │ │
                   │ │ • embedding generation      │ │
                   │ │ • hierarchical chunking     │ │
                   │ │ • child-512 chars           │ │
                   │ │ • text-embedding-3-small    │ │
                   │ │ • quality validation        │ │
                   │ └─────────────────────────────┘ │
                   │              ↑                  │
                   │      INGEST & PROCESS          │
                   │              ↑                  │
                   │ ┌─────────────────────────────┐ │
                   │ │ DOC FILES / MANUAL INGESTION│ │
                   │ │ • PDF Files                 │ │
                   │ │ • HTML Web Pages            │ │
                   │ │ • News Releases             │ │
                   │ │ • Arctic Policy Docs        │ │
                   │ └─────────────────────────────┘ │
                   │                                 │
                   │  ┌──────────────────┐           │
                   │  │ CATALOG          │           │
                   │  │ • docx           │           │
                   │  │ • name           │           │
                   │  │ • size           │           │
                   │  │ • language       │           │
                   │  │ • version        │           │
                   │  │ • date           │           │
                   │  │ • entity         │           │
                   │  └──────────────────┘           │
                   └─────────────────────────────────┘

              End-to-End RAG System Architecture
```

### How a Chat Request Flows (step by step)

1. You ask a question (e.g., *"What is Russia's Northern Sea Route policy?"*)
2. The system **searches in parallel**: local database (BM25 keyword + FAISS vector) and Exa.ai web search
3. Results are **merged and reranked** — an AI model scores each evidence chunk for relevance
4. The best evidence is sent to **gpt-5-mini**, which writes a grounded answer with citations
5. **Safety checks** run — fabricated URLs are stripped, citation IDs are validated
6. A **second AI model** (gpt-5-nano) verifies the answer for accuracy
7. If verification finds serious issues, a **stronger model** (gpt-5.1) re-generates the answer
8. The final answer is returned to you, and the entire interaction is logged to Langfuse

### How a Scenario Analysis Flows

1. You describe a scenario (e.g., *"US Navy announces FONOP near disputed Arctic waters"*)
2. AI **parses** the scenario — extracts countries involved, actions, and domains
3. The system **retrieves evidence** from multiple sources in parallel (policies, objectives, relationships, web)
4. Evidence is **summarized per country** if there's too much (8+ chunks)
5. AI **evaluates each country's policy objectives** against the scenario (SATISFIED / CONFLICT / NOT_RELEVANT)
6. If too many objectives lack evidence, the system **searches again** with targeted queries
7. **Conflict detection** identifies where countries' interests clash
8. **Risk scoring** computes risk across 8 dimensions (sovereignty, treaty, military, maritime, environmental, diplomatic, economic, cascade)
9. AI **composes a JAG brief** — executive summary, legal authorities, recommended actions, caveats
10. The full report is returned and cached for 30 minutes

### Folder Structure

```
app/                   Core application code
  main.py              FastAPI server — endpoints, middleware, startup/shutdown
  config.py            Reads .env, validates keys, sets defaults
  scenario_pipeline.py Orchestrates the full scenario evaluation flow
  evidence.py          Data structures for sources, chunks, evidence packs
  llm/                 AI modules — answer, verify, parse, evaluate, compose
  retrievers/          Evidence search — local DB, web, objectives, reranking
  analysis/            Pure algorithms — risk scoring, conflict detection, gap detection
  guardrails/          Safety checks — URL stripping, citation validation
  static/index.html    Web dashboard (served by FastAPI)

data/                  Data files (not in Git)
  curated.db           Knowledge base (~460 MB)
  source_registry.csv  List of source URLs
  relationship_seed.csv Country relationship data

scripts/               Data pipeline (for building the DB from scratch)
  full_ingest.py       Orchestrator — runs all steps in order
  init_db.py           Create empty database schema
  ingest_curated.py    Fetch and chunk web sources
  build_embeddings.py  Generate vector embeddings (OpenAI API)
  build_objectives.py  Extract policy objectives
  dedup_chunks.py      Remove duplicate chunks
  load_relationships.py Load country relationships

tests/                 Automated tests
docker/                Docker config (Dockerfile, nginx)
eval/                  Scenario evaluation test data
```

---

## 11. What Changed — Code Evolution History

This project evolved through ~25 commits. Here are the **major migrations** and why they happened:

### Migration 1: Tavily → Exa.ai (Web Search)

| | Before | After |
|---|---|---|
| **File** | `app/retrievers/tavily_web.py` (deleted) | `app/retrievers/exa_web.py` |
| **Config** | `TAVILY_API_KEY`, `WEB_SEARCH_PROVIDER` | `EXA_API_KEY` (only provider) |
| **Router** | `web_search.py` had dual-provider switch | `web_search.py` always delegates to Exa |

**Why**: Exa.ai provides full page text extraction (not just snippets), which is critical for legal document analysis where you need full paragraphs of treaty text. Tavily only returned short snippets.

### Migration 2: OpenLIT → Langfuse (LLM Observability)

| | Before | After |
|---|---|---|
| **Library** | OpenLIT | `langfuse` package |
| **Client** | `from openai import AsyncOpenAI` | `from langfuse.openai import AsyncOpenAI` |
| **Tracing** | OpenLIT auto-instrumentation | `@observe` decorators + auto-traced client |
| **Dashboard** | OpenLIT UI | Langfuse Cloud ([cloud.langfuse.com](https://cloud.langfuse.com)) |

**Why**: Langfuse provides richer trace visualization (nested spans), cost tracking, and a self-hostable dashboard — better suited for a defense/legal use case where data sovereignty matters.

### Migration 3: Single-Query → Multi-Query RRF Retrieval

| | Before | After |
|---|---|---|
| **Queries** | 1 BM25 query | 3 deterministic rewrites (original, keyword-only, legal-anchor) |
| **Search** | BM25 only | BM25 + FAISS vector search per query |
| **Fusion** | None | Reciprocal Rank Fusion (RRF, k=60) |
| **Quality gate** | None | 3-signal pre-gate (score, source diversity, BM25/vector agreement) |

**Why**: Legal documents have precise language. A single BM25 query misses semantic matches; a single vector query misses exact legal terms. Multi-query + RRF + pre-gate gives high recall with quality control.

### Migration 4: Flat Chunks → Parent-Child Chunking

| | Before | After |
|---|---|---|
| **Structure** | Each chunk independent | Chunks have `parent_chunk_id` linking to parent sections |
| **Retrieval** | Return individual chunks | Windowed expansion: best child ± 2 siblings |

**Why**: Legal clauses need surrounding context. Parent-child expansion provides section-level context without importing unrelated clauses.

### Migration 5: Single Answer → Generate-Verify-Escalate

| | Before | After |
|---|---|---|
| **Pipeline** | Single LLM call | Generate (`gpt-5-mini`) → Verify (`gpt-5-nano`) → Escalate (`gpt-5.1-chat-latest`) |
| **Quality** | No verification | HIGH/LOW severity classification, citation validation |

**Why**: Self-verification catches hallucinations that guardrails miss. The verifier uses different prompting than the answerer, reducing correlated errors. Escalation is expensive but only triggered when verification fails.

### Migration 6: One-Shot Scenario → Human-in-the-Loop

| | Before | After |
|---|---|---|
| **Endpoints** | Only `POST /scenario/analyze` | Added `POST /scenario/parse` + `POST /scenario/confirm` |
| **Flow** | One-shot (no user review) | 2-phase: fast parse → user reviews/edits → full analysis |
| **Sessions** | None | Session store with TTL and max limits |

**Why**: Analysts need to review and correct the AI's interpretation before committing to a 90-second, 20+ LLM call analysis.

---

## 12. Configuration Reference

All settings are in the `.env` file. Here is every option:

### Required

| Variable | Description | Example |
|---|---|---|
| `OPENAI_API_KEY` | Your OpenAI API key | `sk-proj-abc123...` |
| `EXA_API_KEY` | Your Exa.ai API key | `exa-abc123...` |

### Models

| Variable | Default | Description |
|---|---|---|
| `ANSWER_MODEL` | `gpt-5-mini` | Model for generating answers |
| `VERIFY_MODEL` | `gpt-5-nano` | Model for verifying answers |
| `ESCALATE_MODEL` | `gpt-5.1-chat-latest` | Stronger model used when verification fails |
| `PARSER_MODEL` | `gpt-5-nano` | Model for parsing scenarios |
| `EVALUATOR_MODEL` | `gpt-5-mini` | Model for per-country evaluation |
| `COMPOSER_MODEL` | `gpt-5-mini` | Model for composing narrative reports |

### Reasoning & Token Limits

| Variable | Default | Description |
|---|---|---|
| `MAX_ANSWER_OUTPUT_TOKENS` | `1200` | Max tokens in answer output |
| `MAX_VERIFY_OUTPUT_TOKENS` | `300` | Max tokens in verification output |
| `ANSWER_REASONING_EFFORT` | `medium` | How hard the answer model "thinks" (`minimal`, `low`, `medium`, `high`) |
| `VERIFY_REASONING_EFFORT` | `minimal` | How hard the verify model "thinks" |
| `EVALUATOR_REASONING_EFFORT` | `medium` | How hard the evaluator "thinks" |
| `COMPOSER_REASONING_EFFORT` | `medium` | How hard the composer "thinks" |

### Timeouts

| Variable | Default | Description |
|---|---|---|
| `CURATED_TIMEOUT_S` | `2.0` | Max seconds for local database search |
| `WEB_TIMEOUT_S` | `6.0` | Max seconds for web search |
| `ANSWER_TIMEOUT_S` | `30.0` | Max seconds for answer generation |
| `VERIFY_TIMEOUT_S` | `10.0` | Max seconds for verification |
| `SCENARIO_TIMEOUT_S` | `120.0` | Max seconds for full scenario pipeline |

### Retrieval Tuning

| Variable | Default | Description |
|---|---|---|
| `CURATED_MAX_CHUNKS` | `12` | Max evidence chunks for chat |
| `SCENARIO_MAX_CHUNKS` | `20` | Max evidence chunks for scenarios |
| `MAX_OBJ_PER_COUNTRY` | `10` | Max policy objectives per country |
| `MIN_CONFIDENCE` | `0.4` | Minimum confidence threshold for evidence |
| `MAX_WEB_QUERIES` | `3` | Max web search queries per request |
| `EXA_MAX_RESULTS` | `12` | Max results from Exa.ai per query |

### Security & Operations

| Variable | Default | Description |
|---|---|---|
| `API_KEY` | *(empty)* | If set, clients must send `x-api-key` header |
| `ENVIRONMENT` | `development` | Set to `production` to require API_KEY and hide docs |
| `RATE_LIMIT_PER_MINUTE` | `30` | Max requests per IP per minute |
| `RERANK_ENABLED` | `true` | Enable AI-powered evidence reranking |
| `LOG_LEVEL` | `INFO` | Logging verbosity (`DEBUG`, `INFO`, `WARNING`, `ERROR`) |

### Langfuse (Monitoring)

| Variable | Default | Description |
|---|---|---|
| `LANGFUSE_SECRET_KEY` | *(empty)* | Langfuse secret key |
| `LANGFUSE_PUBLIC_KEY` | *(empty)* | Langfuse public key |
| `LANGFUSE_HOST` | `https://cloud.langfuse.com` | Langfuse server URL |
| `LANGFUSE_ENABLED` | `true` | Enable/disable Langfuse tracing |

### Paths

| Variable | Default | Description |
|---|---|---|
| `CURATED_DB_PATH` | `data/curated.db` | Path to the knowledge base |
| `ALLOWLIST_PATH` | `data/allowlist_domains.yaml` | Path to domain allowlist |
| `SOURCE_REGISTRY_PATH` | `data/source_registry.csv` | Path to source metadata |

---

## 13. Troubleshooting

### "Missing env var: OPENAI_API_KEY"

Your `.env` file is missing or the key is not set. Make sure you:
1. Copied `.env.example` to `.env`
2. Replaced the placeholder values with your real API keys
3. Saved the file

### "Address already in use" when starting the server

Another program is using port 8000. Either:
- Stop the other program, OR
- Use a different port: `uvicorn app.main:app --reload --port 8001` (then open `http://127.0.0.1:8001`)

### "uvicorn: command not found"

Your virtual environment isn't activated. Run:
```bash
# Mac/Linux
source .venv/bin/activate

# Windows
.\.venv\Scripts\Activate.ps1
```

Or use: `python -m uvicorn app.main:app --reload --port 8000`

### The dashboard page is blank or won't load

1. Make sure the server is running (check your terminal for errors)
2. Go to `http://127.0.0.1:8000/health` — if this works, the server is fine
3. Do NOT open `app/static/index.html` directly from your file explorer — it must be served by the application

### Langfuse shows "disabled" in startup logs

```
Langfuse disabled (no keys configured)
```

This means `LANGFUSE_SECRET_KEY` is empty in your `.env`. Follow Step 6 to set up Langfuse Cloud.

### Langfuse dashboard shows no traces

1. Verify the app logs show `Langfuse observability initialized`
2. Make at least one request (ask a question)
3. Wait 5–10 seconds (traces are sent asynchronously)
4. Refresh the Langfuse traces page at [cloud.langfuse.com](https://cloud.langfuse.com)
5. Check that your `LANGFUSE_HOST` in `.env` is set to `https://cloud.langfuse.com`

### Empty results / "insufficient evidence"

- Check `/admin/data-status` endpoint: `curl http://127.0.0.1:8000/admin/data-status`
- Verify `curated.db` exists in `data/` and has non-zero chunks
- If chunks are 0, the database wasn't properly downloaded or ingested

### Python 3.14 installation errors

If `pip install` fails with errors about `pyo3` or `pydantic-core`, your Python version is too new. Use Python 3.13:
```bash
rm -rf .venv
python3.13 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

---

## 14. Running Tests

### Smoke Tests

Quick tests to verify the application is wired up correctly:

```bash
pytest tests/test_smoke.py -v
```

### Scenario Evaluation

Run the evaluation harness against a set of predefined scenarios (requires the server to be running):

```bash
python scripts/evaluate_scenarios.py --url http://127.0.0.1:8000 --input eval/scenario_eval.jsonl
```

Results are saved to `eval_runs/run_<timestamp>/`.

---

## 15. Docker Deployment

For production or team deployments, you can run the entire application in Docker:

```bash
# Build and start the application + nginx reverse proxy
docker compose up -d

# View logs
docker compose logs -f app

# Stop everything
docker compose down
```

The app dashboard will be available at **http://localhost:80** (via nginx) or **http://localhost:8000** (direct). Langfuse monitoring is handled via Langfuse Cloud (see Step 6) — no additional Docker services needed.

---

## 16. Stopping and Restarting

### Stopping Everything

```bash
# Stop the app
Ctrl+C in the terminal

# Deactivate virtual environment
deactivate
```

### Restarting Later (Quick Start)

```bash
cd 202610-001-Team-Watchtower
source .venv/bin/activate                       # activate venv
uvicorn app.main:app --reload --port 8000        # start app
```

Your data, Langfuse Cloud traces, and configuration are all preserved between restarts.

---

## 17. Quick Reference Card

| What | Command / URL |
|---|---|
| **Start the app** | `uvicorn app.main:app --reload --port 8000` |
| **Open dashboard** | http://127.0.0.1:8000 |
| **Health check** | http://127.0.0.1:8000/health |
| **Data status** | http://127.0.0.1:8000/admin/data-status |
| **API docs** (dev only) | http://127.0.0.1:8000/docs |
| **Open Langfuse** | [cloud.langfuse.com](https://cloud.langfuse.com) |
| **Run tests** | `pytest tests/test_smoke.py -v` |
| **Stop the app** | `Ctrl + C` in the terminal |
| **Kill port 8000** | `lsof -ti :8000 \| xargs kill -9` |
| **Check Python version** | `python3 --version` |
| **Activate venv** | `source .venv/bin/activate` |
