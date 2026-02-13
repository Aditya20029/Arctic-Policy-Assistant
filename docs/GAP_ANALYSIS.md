# Gap Analysis: v4 → v5

## Overview

This document outlines the gaps identified between version 4 and version 5 of the ARCTIC policy analysis engine, along with the planned improvements and migration steps.

---

## Identified Gaps

| Area | v4 Status | v5 Target | Priority |
|------|-----------|-----------|----------|
| Ingestion | Basic PDF/DOCX | 7 formats + OCR fallback | High |
| Validation | Minimal | Magic bytes · encoding · size · dedup | High |
| Versioning | None | SHA-256 · SQLite version history | Medium |
| Extraction | Rule-based | Haiku policy extraction + precedent mapping | High |
| Indexing | Simple keyword | FAISS vectors + OpenAI embeddings | High |
| Retrieval | Keyword only | 70% vector + 30% keyword hybrid | High |
| Analysis | Basic scoring | 8-dimension weighted risk scoring | High |
| Explainability | None | Full reasoning chain builder | Medium |
| Export | JSON only | CSV · Parquet · JSON · Markdown reports | Medium |
| Audit | None | Structured audit trail | Medium |
| Analytics | None | BI-ready warehouse | Low |
| Live Context | None | GPT web search enrichment | Medium |

---

## Migration Steps

1. **Phase 1 — Core Pipeline**: Ingestion, Validation, Extraction, Indexing
2. **Phase 2 — Retrieval & Analysis**: Hybrid search, Conflict detection, Risk scoring
3. **Phase 3 — Generation & Export**: GPT-4o evaluation, Report builder, CSV/Parquet export
4. **Phase 4 — Observability**: Audit logging, Analytics warehouse, Explainability
5. **Phase 5 — Client & API**: FastAPI endpoints, Browser dashboard, Demo mode

---

## Notes

- All layers are designed to be independently testable
- Configuration is centralized in `src/config/settings.py`
- Plugin system via `src/utils/registry.py` allows future extensibility
