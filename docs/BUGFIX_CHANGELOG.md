# Bug Fix Changelog — Arctic Policy Intelligence Engine

All production bug fixes are recorded here in reverse-chronological order.
Format: `[YYYY-MM-DD]` — date the fix was confirmed resolved on the VM.

---

## [2026-04-03] — `POST /api/scenario/confirm` returns 500 Internal Server Error

### Symptom
Clicking **"Confirm and Begin Legal Assessment"** in the UI returned a `500 Internal Server Error`.
`/api/scenario/parse` succeeded (session created, countries/actions extracted), but
`/api/scenario/confirm` consistently failed with no visible error in the browser.

Network tab:
- Request URL: `http://<VM-IP>/api/scenario/confirm`
- Status: `500 Internal Server Error`
- Content-Type: `text/plain; charset=utf-8`
- Content-Length: `21` (Starlette production error body: `"Internal Server Error"`)

### Root Cause
```
sqlite3.OperationalError: attempt to write a readonly database
File "/app/app/job_manager.py", line 243, in _insert_job
    con.execute(...)
File "/app/app/job_manager.py", line 451, in submit
    await asyncio.to_thread(...)
File "/app/app/routers/scenarios.py", line 364, in scenario_confirm
    job_id, deduped = await _job_manager.submit(...)
```

**Call chain:**
`/scenario/confirm` → `_job_manager.submit()` → `asyncio.to_thread(_insert_job)` →
`get_connection(OPS_DB_PATH)` → `con.execute(INSERT INTO jobs ...)` →
`sqlite3.OperationalError: attempt to write a readonly database`

**Underlying cause — file permission mismatch on Docker volume mount:**

The VM's host directory `~/watchtower/data/` was created by Docker (or a root process)
and was owned by `root:root`. The `docker-compose.yml` mounts it as `./data:/app/data`.
Inside the container the application runs as `appuser` (UID 1000).

| Operation | Outcome |
|---|---|
| Read `ops.db` (health checks, `/parse`, curated reads) | ✅ Worked — file is world-readable |
| Write to `ops.db` (`INSERT INTO jobs` on `/confirm`) | ❌ Failed — `appuser` has no write permission |

The FastAPI lifespan startup creates `ops.db` via `sqlite3.connect(OPS_DB_PATH)`, which
succeeded because startup ran under a process with sufficient privileges. Subsequent write
attempts from `asyncio.to_thread` worker threads running as `appuser` were denied by the
OS, which SQLite surfaces as `OperationalError: attempt to write a readonly database`.

This is why `/parse` worked (read-only session dict, no DB write) while `/confirm` failed
(requires `INSERT INTO jobs` via `JobManager.submit()`).

### Solution Applied
Fix ownership of the data directory on the VM host so `appuser` (UID 1000) can write:

```bash
sudo chown -R 1000:1000 ~/watchtower/data/
docker compose restart app

# Verify fix
docker compose logs app --tail=30
```

### Alternate Solutions

**Option A — Pre-create the data directory before `docker compose up` (recommended for fresh deployments):**
```bash
sudo mkdir -p ~/watchtower/data
sudo chown -R 1000:1000 ~/watchtower/data/
sudo chmod 755 ~/watchtower/data/
docker compose up -d
```

**Option B — Add an entrypoint ownership fix to the Dockerfile:**
```dockerfile
# In docker/app/Dockerfile, before USER appuser:
RUN chown -R appuser:appuser /app/data
USER appuser
```
This bakes the fix into the image so every deployment starts with correct ownership.

**Option C — Use a named Docker volume instead of a bind mount (most portable):**
```yaml
# In docker-compose.yml, replace:
#   - ./data:/app/data
# with:
volumes:
  app_data:
    driver: local

services:
  app:
    volumes:
      - app_data:/app/data
```
Named volumes are owned by the container user by default, eliminating host-permission issues.

### Files Involved
- `app/job_manager.py` — `_insert_job()` performs the failing `INSERT INTO jobs`
- `app/db_pool.py` — `get_connection()` opens the SQLite connection (read-only if host perms wrong)
- `app/main.py` — lifespan creates `ops.db` at startup (succeeds but leaves root ownership)
- `docker-compose.yml` — bind mount `./data:/app/data` (root-owned on fresh VM clone)

---

## [2026-04-03] — Production `.env` used relative DB paths causing potential path validation failure

### Symptom
The `.env` file on the VM used relative paths (`data/curated.db`, `data/ops.db`).
When the application is started from a working directory other than `/app`, the `_validate_path`
function in `app/config/core.py` resolves these relative paths against the process CWD — not
the project root — and raises `RuntimeError` if they fall outside the project directory.

### Root Cause
```python
# app/config/core.py
def _validate_path(name: str, path: str) -> str:
    resolved = os.path.abspath(path)          # resolves relative to CWD, not project root
    project_root = os.path.abspath(
        os.path.dirname(os.path.dirname(os.path.dirname(__file__)))
    )
    if not resolved.startswith(project_root):
        raise RuntimeError(f"{name} path resolves outside project directory: {resolved!r}")
    return resolved
```

If `CURATED_DB_PATH=data/curated.db` and CWD ≠ `/app`, the resolved path does not start
with the project root and the application refuses to start.

### Solution Applied
Created `.env.production` with absolute paths for all data files inside the Docker container
(WORKDIR `/app`, volume mounted at `/app/data`):

```ini
CURATED_DB_PATH=/app/data/curated.db
OPS_DB_PATH=/app/data/ops.db
ALLOWLIST_PATH=/app/data/allowlist_domains.yaml
SOURCE_REGISTRY_PATH=/app/data/source_registry.csv
DEMO_RUNS_PATH=/app/data/demo_runs
```

### Alternate Solution
Keep relative paths in `.env` but explicitly set the working directory in the container
entrypoint so `os.path.abspath` always resolves against `/app`:

```dockerfile
WORKDIR /app
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
```
The Dockerfile already sets `WORKDIR /app`, so relative paths work correctly as long as
uvicorn is launched from that directory (which Docker guarantees). The absolute-path `.env`
is still preferred for explicitness.

### Files Involved
- `app/config/core.py` — `_validate_path()`, `CURATED_DB_PATH`, `OPS_DB_PATH`
- `.env` — relative paths (development)
- `.env.production` — absolute paths (production, created as fix)
- `docker/app/Dockerfile` — `WORKDIR /app`
- `docker-compose.yml` — `env_file: .env`, volume `./data:/app/data`

---

*Changelog maintained by the development team. Add new entries at the top of this file.*
