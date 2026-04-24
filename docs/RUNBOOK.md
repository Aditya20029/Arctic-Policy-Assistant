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

# Web retrieval (default: on with adaptive suppression)
# WEB_RETRIEVAL_ENABLED=true        # Kill switch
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

Control via environment variable:
- `WEB_RETRIEVAL_ENABLED=true` — kill switch (set to `false` to disable globally)

---

## 9. Release Checklist

Before a release or demo:

- [ ] `docker compose up -d --build` succeeds
- [ ] `curl http://localhost:8000/health` returns `"status": "healthy"`
- [ ] `curl http://localhost:8000/health/ready` returns `status: ok` or `degraded`
- [ ] `curl http://localhost:8000/version` returns correct git SHA
- [ ] Frontend loads at http://localhost:80
- [ ] Run a test scenario through the UI
- [ ] Check `docker compose logs app` for errors
- [ ] Verify `data/curated.db` is present (~1.7 GB)
- [ ] Run evidence-first eval: `python scripts/eval_phase_e.py` (all 6 criteria pass)
- [ ] Verify web retrieval diagnostics appear in scenario response (`web_policy` block)
- [ ] Quality gates green — see §10


## 10. Quality Gates (Phase 4)

Two tiers of eval:

### Smoke (every PR, no secrets, seconds)

Validates the eval harness itself: gold files parse, required fields present,
eval scripts still import. Does **not** measure quality — that's the release
job below.

```bash
python scripts/eval_smoke.py
```

Exits 0 on success, 1 on any structural break. Wired to every PR via
`.github/workflows/eval-gates.yml` → `smoke` job.

### Release (manual / nightly, needs secrets + curated DB)

Runs the real quality thresholds. Gated behind secrets so a misconfigured
CI environment can never silently pass.

Required secrets in GitHub repo settings:

| Secret | Purpose |
|---|---|
| `OPENAI_API_KEY` | LLM calls for online retrieval + chat + legal brief evals |
| `CURATED_DB_URL` | Presigned URL to production `data/curated.db` (~4 GB) |
| `EXA_API_KEY` | Only if web retrieval is part of the gated suite |

Triggers:
- **Manual**: GitHub Actions → *Eval gates* → *Run workflow* → choose
  `retrieval_only` (fast) or `all` (retrieval + chat + brief, ~15 min).
- **Nightly**: cron `0 7 * * *` UTC. Always runs the full `all` suite.

Local dry-run equivalent (requires `data/curated.db` + `OPENAI_API_KEY`):

```bash
# Retrieval gates (strict thresholds on source hit / evidence hit / authority@k)
python scripts/eval_labeled_retrieval.py --online

# Chat quality (requires a running backend at :8000)
uvicorn app.main:app --port 8000 &
python scripts/eval_chat_quality.py --gold eval/chat_gold.jsonl

# Legal brief quality (requires a running backend at :8000)
python scripts/eval_legal_brief_quality.py \
  --gold eval/legal_brief_eval.jsonl \
  --url http://localhost:8000
```

PR mode equivalent (no secrets, no DB):

```bash
python scripts/eval_smoke.py
```

**Release-mode exit codes**
- `0` — all thresholds passed.
- `1` — at least one threshold missed. See the step output for which metric
  and current vs expected value.
- `1` (guard) — `OPENAI_API_KEY` or `CURATED_DB_URL` missing. This is
  intentional: a release-mode run must never silently pass on empty data.


## 11. Rate Limiting (Phase 6)

Two backends, selectable at startup via env vars. Default preserves
single-process behaviour; prod with multiple replicas should flip to
Redis so one abusive client can't multiply its budget across pods.

| Env var | Default | Description |
|---|---|---|
| `RATE_LIMIT_BACKEND` | `memory` | `memory` or `redis` |
| `REDIS_URL` | *(empty)* | e.g. `redis://user:pass@host:6379/0` |
| `RATE_LIMIT_REDIS_KEY_PREFIX` | `ratelimit:` | Key namespace in Redis |
| `RATE_LIMIT_IDENTITY` | `ip` | `ip` / `api_key` / `api_key_or_ip` |
| `RATE_LIMIT_PER_MINUTE` | `300` | Limit in requests / window |
| `RATE_WINDOW_S` | `60` | Sliding window size (seconds) |

**Enabling Redis in prod:**

1. Install the optional dep in your container image:

   ```bash
   pip install 'redis>=5'
   ```

2. Set env vars:

   ```bash
   RATE_LIMIT_BACKEND=redis
   REDIS_URL=redis://:${REDIS_PASSWORD}@redis.svc:6379/0
   RATE_LIMIT_IDENTITY=api_key_or_ip    # recommended for multi-tenant
   ```

3. Verify at startup — logs should show `Rate limiter: redis backend @ ...`.
   If you see `falling back to memory`, the `redis` lib isn't installed or
   `REDIS_URL` is unset; fix and restart.

**Degradation behaviour.** If Redis becomes unreachable *after* startup,
`RedisRateLimiter.check()` catches the exception, logs a warning, and
falls through to an in-process memory limiter (`X-RateLimit-Backend:
memory_fallback` header). This trades strict consistency for uptime.

**Response headers:**
- `X-RateLimit-Remaining` — requests remaining in current window.
- `X-RateLimit-Backend` — `memory`, `redis`, `memory_fallback`, or
  `redis_degraded`. Useful for dashboards that want to flag the
  fallback state.
- `Retry-After` — present on 429 responses.

**Per-key quotas.** Today there is a single `API_KEY`. Setting
`RATE_LIMIT_IDENTITY=api_key_or_ip` already buckets hits under a
hash of the key (never the raw value), which makes the rollout to
multi-tenant keys a schema-only change: issuing per-tenant keys and
looking them up in a table during auth does not require further
changes to the limiter.


## 12. Ingestion & Index Hardening (Phase 7)

Three layers guard against serving a corrupt or mismatched corpus.

### Metadata validation

`app/ingestion/validators.py` is the single source of truth for what a
`sources` row must look like — `source_id` pattern, `tier`, `canonical_url`,
`instrument`, `source_perspective`, authority tier/sub-tier, ISO dates,
and a bare-host `domain`.

Use from an ingestion script:

```python
from app.ingestion.validators import validate_rows

report = validate_rows(con.execute("SELECT * FROM sources").fetchall())
if report["invalid"]:
    print(f"{report['invalid']}/{report['total']} rows invalid")
    for ex in report["examples"]:
        print(" ", ex["source_id"], ex["violations"])
```

The validator never raises — it returns a compact report including
examples (capped at 20) so an operator can eyeball a batch.

### Artifact manifest

After each ingestion / embedding build, write a pinned manifest:

```bash
python scripts/build_artifact_manifest.py --db-path data/curated.db
# → data/curated.db.manifest.json
```

The manifest captures:

| Field | Source |
|---|---|
| `manifest_version` | `ARTIFACT_MANIFEST_VERSION` constant |
| `db_sha256` | whole-file hash (omit with `--skip-hash` for speed) |
| `db_size_bytes` | `os.path.getsize` |
| `sources` / `chunks` / `embeddings` / `objectives` | `SELECT COUNT(*)` each |
| `ingestion_meta.embedding_model` / `embedding_dim` | `ingestion_meta` table |
| `ingestion_meta.last_ingest_run` / `last_embedding_build` | same |
| `ingestion_meta.corpus_version` / `commit_sha` | same (operator-supplied) |

Writes atomically via `os.replace`, so a crashed run never leaves a
half-written manifest for the runtime to read.

### Startup / readiness verification

`/health/ready` now includes an `artifact_manifest` component. It runs
`verify_manifest(db, expected_embedding_dim=EMBED_DIM)` on every probe:

- **`ok`** — stored manifest matches the live DB within the drift
  tolerances.
- **`degraded`** (HTTP 200) — no stored manifest, row-count drift
  > 10 %, or a newer `manifest_version` than the code understands.
- **`error`** (HTTP 503) — the one fatal case: `embedding_dim` drift
  between the stored vectors and the code constant. A dim mismatch
  makes every inner-product meaningless, so retrieval would silently
  return garbage. Startup refuses rather than serve broken results.

### Recommended ingestion pipeline ordering

```bash
python scripts/ingest_curated.py           # populate sources + chunks
python scripts/build_embeddings.py         # fill chunk_embeddings
python scripts/build_artifact_manifest.py  # pin the manifest
# deploy
```

### Rollback behaviour (roadmap)

Full blue-green swaps are out of scope for this pass. What the
manifest layer gives you today:

- A **hard fail at `/health/ready`** on embedding-dim mismatch so a
  deploy that shipped mismatched code + data can never pass its
  readiness gate.
- A **soft warning** on row-count drift so an operator notices a
  silent re-ingestion race.
- A **stable file hash** so two replicas can confirm they're serving
  the same corpus by comparing `db_sha256` from the manifest.


## 13. /metrics Endpoint Policy

Prometheus conventionally scrapes `/metrics` over an internal/trusted
network and does not carry an API key. We default `/metrics` to
unauthenticated and let deployments opt into auth:

| Env var | Default | Meaning |
|---|---|---|
| `METRICS_REQUIRE_API_KEY` | `false` | Skip the API-key guard for `/metrics`. |
| `METRICS_REQUIRE_API_KEY` | `true`  | Same auth as the rest of the API. |

### Recommended per topology

- **Docker Compose / Kubernetes with private network** (bundled
  `docker-compose.yml` scrape at `app:8000/metrics`): leave the
  default. Expose `/metrics` only on the internal network and put the
  backend behind a reverse proxy or ingress that terminates public
  traffic.
- **Backend published directly to the public internet**: set
  `METRICS_REQUIRE_API_KEY=true`. The middleware only accepts the
  `x-api-key` header (it does **not** parse `Authorization: ApiKey …`),
  so the scraper must be configured to send that exact header name.
  Prometheus 2.26+ has `http_headers` for this:

  ```yaml
  # docker/prometheus/prometheus.yml
  scrape_configs:
    - job_name: "jag-backend"
      metrics_path: /metrics
      http_headers:
        X-Api-Key:
          values: ["${API_KEY}"]   # or files: ["/etc/prometheus/api_key"]
      static_configs:
        - targets: ["app:8000"]
  ```

  If your Prometheus build is older than 2.26, terminate the auth at a
  sidecar reverse proxy (nginx, Envoy) that injects `x-api-key` into the
  scrape request before it reaches the backend. **Do not** use the
  `authorization:` block — that sets an `Authorization: …` header which
  the backend ignores, and scrapes will fail closed with 401.

### Tradeoffs

Enabling `METRICS_REQUIRE_API_KEY` makes the metrics endpoint share the
same rate-limit bucket as user traffic — set `RATE_LIMIT_PER_MINUTE`
high enough to absorb scrape frequency (`RATE_LIMIT_PER_MINUTE` ≥ 60 /
`scrape_interval`).

If you choose **not** to enable the flag, make sure the metrics port is
reachable *only* from the scraper: a misconfigured ingress that
forwards `/metrics` to the public internet leaks LLM-usage histograms,
cost totals, and retrieval latency distributions. Those aren't secrets
individually but they give an attacker enough traffic signal to inform
probing attacks.
