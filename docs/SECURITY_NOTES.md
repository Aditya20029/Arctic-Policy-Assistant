# Security Notes

> Classification: UNCLASSIFIED / OPEN WEB
> Last updated: 2026-03-16

---

## Data Classification

This system operates on **unclassified, open-web data only**.

- All 955+ curated sources are publicly available documents (treaties, government publications, academic papers, IGO reports)
- No classified, CUI, or FOUO material is ingested or stored
- No Personally Identifiable Information (PII) is collected, stored, or transmitted
- Scenario text entered by users is processed in-memory and optionally cached locally; it is never transmitted to third parties beyond the configured LLM provider

---

## API Key Management

| Key | Purpose | Storage |
|-----|---------|---------|
| `OPENAI_API_KEY` | LLM inference (answer generation, verification, synthesis, parsing) | `.env` file, never committed to git |
| `EXA_API_KEY` | Web search enrichment (enabled by default since Phase G) | `.env` file |
| `API_KEY` | Server authentication (optional, empty = dev mode) | `.env` file |

- All API keys are loaded from environment variables via `.env` (git-ignored)
- `.env.example` contains placeholder values only — never real keys
- The `/health` endpoint reports key status (`configured` / `missing_or_invalid`) without exposing key values

---

## Network Security

### Nginx Reverse Proxy
- Security headers enforced: `X-Frame-Options`, `X-Content-Type-Options`, `X-XSS-Protection`, `Referrer-Policy`, `Permissions-Policy`
- Request body limited to 5 MB
- No TLS configured by default — deploy behind a load balancer or add TLS termination for production use

### Container Security
- Backend runs as non-root user (`appuser`, UID 1000)
- Frontend runs as non-root user (`nextjs`, UID 1001)
- No privileged containers
- Docker network isolation via custom bridge (`jag_network`)

### CORS
- CORS middleware enabled on the backend for local development
- Restrict `allow_origins` for production deployment

---

## Allowlist Policy

Web search enrichment is **enabled by default** (Phase G) and gated by a domain allowlist (`data/allowlist_domains.yaml`):
- Only URLs from allowlisted domains are fetched during web enrichment
- The allowlist is curated to include government domains (.gov, .mil), IGO domains, and reputable academic sources
- Domains not on the allowlist are silently skipped
- An adaptive quality guard automatically suppresses web results when they would dilute tier-1 evidence density
- Web retrieval can be disabled via `WEB_RETRIEVAL_ENABLED=false` or `WEB_RETRIEVAL_STRATEGY=off`

---

## LLM Data Flow

```
User Input (scenario text)
    │
    ▼
FastAPI Backend (local)
    │
    ├──► SQLite + FAISS (local retrieval — no external calls)
    │
    ├──► OpenAI API (LLM inference — scenario parsing, evaluation, verification)
    │    └── Data sent: scenario text + retrieved evidence chunks
    │    └── Data received: structured JSON assessments
    │
    └──► Exa API (web search — enabled by default, query terms only)
         └── Data sent: search query strings
         └── Data received: search result URLs + snippets
```

- Scenario text and retrieved evidence are sent to OpenAI for inference
- OpenAI's data usage policy applies — review at https://openai.com/policies/
- No user data is stored by the Exa search API beyond their standard terms
- Langfuse observability (optional) stores LLM traces locally in a self-hosted PostgreSQL instance

---

## Frontend API Key Handling

The frontend optionally stores a server `API_KEY` in the browser's `sessionStorage` (key: `arctic_api_key`). This is used to authenticate requests when the backend has `API_KEY` set.

**Known risk:** `sessionStorage` is accessible to any JavaScript running on the same origin. An XSS vulnerability could expose the key. Mitigations:

- `sessionStorage` is scoped to the tab — the key is cleared when the tab is closed (unlike `localStorage`)
- The `API_KEY` only grants access to the analysis API; it does not control LLM billing or data access
- In development mode (`ENVIRONMENT=development`), `API_KEY` is empty/disabled — no key is stored
- The `/health` endpoint never exposes the actual key value

**Recommended for production:**
- Use HTTP-only cookies or an OAuth/SSO flow instead of `sessionStorage` for API key transport
- Enable Content Security Policy (CSP) headers to limit XSS surface
- Consider a BFF (backend-for-frontend) pattern where the frontend never handles API keys directly

---

## HTTPS / TLS

An HTTPS-ready nginx config is provided at `docker/nginx/nginx-tls.conf`. To enable:

1. Place your TLS certificate and key at `docker/nginx/certs/server.crt` and `server.key`
2. Mount the TLS config in `docker-compose.yml`:
   ```yaml
   volumes:
     - ./docker/nginx/nginx-tls.conf:/etc/nginx/nginx.conf:ro
     - ./docker/nginx/certs:/etc/nginx/certs:ro
   ```
3. Expose port 443 on the nginx service
4. The config includes HTTP→HTTPS redirect, HSTS, and TLS 1.2/1.3 with modern cipher suites

---

## Async Concurrency Safety (SQLite + FastAPI)

FastAPI's `async def` handlers all execute on a single event-loop thread. The SQLite connection pool (`app/db_pool.py`) uses `threading.local()` to give each thread its own connection. If an async handler calls a sync DB function directly, every concurrent request shares the same connection object, risking data corruption, partial reads, and "database is locked" errors under load.

**Mitigation:** All sync DB calls from async handlers are executed via `asyncio.to_thread()`, which dispatches work to the default thread-pool executor. Each pool thread gets its own `threading.local()` connection, restoring proper isolation.

```
                    ┌─ async handler A ──┐
  Event-loop thread │  async handler B   │──► asyncio.to_thread(sync_db_fn)
                    └─ async handler C ──┘          │
                                                    ▼
                                          ┌─── Thread Pool ───┐
                                          │ Thread 1 → conn_1 │
                                          │ Thread 2 → conn_2 │
                                          │ Thread 3 → conn_3 │
                                          └───────────────────┘
```

**Endpoints covered:** feedback (2), history (4), annotations (4), webhooks (4), admin/corpus, admin/treaties, admin/data-status, corpus/freshness, corpus/languages, and the chat endpoint's `log_run()` call.

**Guardrails:**
- **Runtime (dev only):** `db_pool.get_connection()` detects when it is called from a thread with a running event loop and emits a warning with a stack trace. This catches regressions immediately during development.
- **Tests:** `TestAsyncDBConcurrency` fires 25+ parallel requests across read/write endpoints, asserting no "database is locked" errors and consistent row counts.

---

## Recommendations for Production Deployment

1. **Enable TLS** — Use the provided `nginx-tls.conf` or deploy behind a TLS-enabled load balancer
2. **Set `API_KEY`** — Enable server authentication by setting a strong `API_KEY` in `.env`
3. **Restrict CORS** — Limit `allow_origins` to your deployment domain
4. **Rotate API keys** — Rotate OpenAI and search API keys periodically
5. **Network segmentation** — Run the Docker stack in an isolated network segment
6. **Audit logging** — Enable Langfuse for full LLM call traceability
7. **Backup** — Regularly back up `data/curated.db` (the knowledge base is the most valuable asset)
8. **Replace sessionStorage** — Use HTTP-only cookies or SSO for API key transport (see above)
