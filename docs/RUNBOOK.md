# Arctic Policy Intelligence Engine — Runbook

> Operational guide for cold-start deployment, daily use, and troubleshooting.
> Last updated: 2026-03-16

---

## 1. Prerequisites

| Requirement | Minimum | Recommended |
|-------------|---------|-------------|
| Docker Engine | 24.x | 25.x |
| Docker Compose | v2.20+ | v2.32+ |
| RAM | 4 GB | 8 GB |
| Disk | 5 GB (images + DB) | 10 GB |
| OpenAI API key | `sk-proj-...` | — |

Verify Docker is installed:

```bash
docker --version        # Docker Engine 24+
docker compose version  # Docker Compose v2.20+
```

---

## 2. Cold-Start Deployment (< 5 minutes)

### 2a. Clone and configure

```bash
git clone <repo-url> && cd Capstone
cp .env.example .env
```

Edit `.env` and set your API keys:

```bash
# Required
OPENAI_API_KEY=sk-proj-your-key-here

# Optional (web search enrichment — enabled by default)
EXA_API_KEY=your-exa-key

# Web retrieval policy (default: web-on with adaptive suppression)
# WEB_RETRIEVAL_ENABLED=true        # Kill switch
# WEB_RETRIEVAL_STRATEGY=default_on  # default_on | off | force
```

### 2b. Ensure the knowledge base is present

The SQLite database (`data/curated.db`, ~1.7 GB) must be in the `data/` directory.
If cloning fresh, copy the database from the release bundle:

```bash
ls -lh data/curated.db   # Should show ~1.7 GB
```

### 2c. Build and launch

```bash
docker compose up -d --build
```

This starts three services:

| Service | Container | Port | Purpose |
|---------|-----------|------|---------|
| `app` | `jag_app` | 8000 | FastAPI backend |
| `frontend` | `jag_frontend` | 3000 | Next.js UI |
| `nginx` | `jag_nginx` | 80 | Reverse proxy |

### 2d. Verify health

```bash
# Backend health check
curl http://localhost:8000/health | python -m json.tool

# Version info
curl http://localhost:8000/version | python -m json.tool

# Frontend (via nginx)
curl -s -o /dev/null -w "%{http_code}" http://localhost:80
# Should return 200
```

Expected `/health` response:

```json
{
  "status": "healthy",
  "answer_model": "gpt-5-mini",
  "verify_model": "gpt-5-nano",
  "openai_key": "configured",
  "curated_chunks": 152000,
  "curated_sources": 956
}
```

---

## 3. Access Points

| What | URL | Notes |
|------|-----|-------|
| **Frontend UI** | http://localhost:3000 | Direct Next.js |
| **Frontend (via proxy)** | http://localhost:80 | Production path |
| **Backend API** | http://localhost:8000 | Direct FastAPI |
| **API docs (Swagger)** | http://localhost:8000/docs | Interactive API explorer |
| **Health check** | http://localhost:8000/health | JSON status |
| **Version** | http://localhost:8000/version | Build metadata |
| **Langfuse** | http://localhost:3001 | Optional, see below |

---

## 4. Common Operations

### Stop all services

```bash
docker compose down
```

### Restart after code changes

```bash
docker compose up -d --build
```

### View logs

```bash
# All services
docker compose logs -f

# Backend only
docker compose logs -f app

# Frontend only
docker compose logs -f frontend

# Last 100 lines
docker compose logs --tail 100 app
```

### Start with Langfuse observability

```bash
docker compose --profile observability up -d --build
```

Access Langfuse at http://localhost:3001. Create an account on first visit,
then copy the API keys to your `.env` file.

---

## 5. Development Mode (without Docker)

For local development with hot-reload:

### Backend

```bash
pip install -r requirements.txt
uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
```

### Frontend

```bash
cd frontend
npm install
npm run dev
```

### Run tests

```bash
python -m pytest tests/ -v
```

---

## 6. Data Management

### Database location

The SQLite knowledge base is mounted at `./data/curated.db` and persisted
across container restarts via Docker volume binding.

### Rebuild knowledge base (advanced)

```bash
# Full rebuild — run outside Docker
make full-rebuild
```

This executes: `init_db` -> `full_ingest` -> `ingest_curated` -> `dedup_chunks`
-> `build_objectives` -> `build_embeddings` -> `load_relationships`

### Ingest new documents

```bash
# URL-based sources
python scripts/ingest_curated.py

# Local PDF/DOCX files (place in data/docx/)
python scripts/ingest_local_files.py
```

---

## 7. Troubleshooting

### Container won't start

```bash
# Check container status
docker compose ps

# Check for build errors
docker compose logs app | head -50
```

### "openai_key: missing_or_invalid"

1. Verify `.env` has a valid `OPENAI_API_KEY=sk-proj-...`
2. Restart: `docker compose restart app`

### Frontend shows blank page

1. Check frontend logs: `docker compose logs frontend`
2. Verify backend is healthy: `curl http://localhost:8000/health`
3. Check nginx proxy: `docker compose logs nginx`

### Scenario analysis times out

- Default timeout is 120s (nginx) / 300s (scenario endpoint)
- Large multi-country scenarios may need up to 5 minutes
- Check backend logs for progress: `docker compose logs -f app`

### Database not found

```bash
# Verify the database exists and is mounted
docker exec jag_app ls -lh /app/data/curated.db
```

If missing, copy `curated.db` to the `data/` directory and restart.

### Port conflicts

If ports 80, 3000, or 8000 are in use:

```bash
# Find what's using the port
lsof -i :8000

# Or change ports in docker-compose.yml:
# ports:
#   - "8080:8000"  # Map to different host port
```

---

## 8. Architecture Overview

```
                    +--------+
    Browser ------->| Nginx  |:80
                    +--------+
                    /         \
          +--------+         +----------+
          |Frontend|:3000    | Backend  |:8000
          |Next.js |         | FastAPI  |
          +--------+         +----------+
                                  |
                      +-----------------------+
                      | Scenario Pipeline     |
                      | (16-stage flow)       |
                      |                       |
                      | Retrieve → Rerank →   |
                      | Synthesize → Evaluate |
                      | → Compose → Audit →   |
                      | Risk Score            |
                      +-----------------------+
                          |              |
                   +----------+    +----------+
                   | SQLite   |    | Exa Web  |
                   | curated  |    | Search   |
                   | .db      |    | (opt.)   |
                   +----------+    +----------+
                        |
               +----------------+
               | FAISS indices  |
               | (embeddings)   |
               +----------------+
```

### Composition Paths

The pipeline supports two composition paths:

- **Evidence-First (EF)**: Topic clustering → assertion extraction → structured findings → evidence-grounded report. Activated when sufficient tier-1 evidence is available. Produces `structured_findings`, `support_map`, and approved quotes.
- **Classic**: Direct evidence-to-report composition with post-hoc claim audit and quality gates. Used as fallback when evidence is insufficient for EF routing.

### Web Retrieval Policy

Web retrieval is **enabled by default** (Phase G). An adaptive quality guard automatically suppresses web results when they would dilute tier-1 evidence density by >20 percentage points. Per-request diagnostics are available in `pack.diagnostics["web_policy"]`.

Control via environment variables:
- `WEB_RETRIEVAL_ENABLED=true` — kill switch
- `WEB_RETRIEVAL_STRATEGY=default_on` — `default_on` | `off` | `force`

---

## 9. Release Checklist

Before a release or demo:

- [ ] `docker compose up -d --build` succeeds
- [ ] `curl http://localhost:8000/health` returns `"status": "healthy"`
- [ ] `curl http://localhost:8000/version` returns correct git SHA
- [ ] Frontend loads at http://localhost:80
- [ ] Run a test scenario through the UI
- [ ] Check `docker compose logs app` for errors
- [ ] Verify `data/curated.db` is present (~1.7 GB)
- [ ] Run evidence-first eval: `python scripts/eval_phase_e.py` (all 6 criteria pass)
- [ ] Verify web retrieval diagnostics appear in scenario response (`web_policy` block)
