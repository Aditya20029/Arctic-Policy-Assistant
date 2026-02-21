# Arctic Policy Engine — Gap Analysis

## What the System Does Well
- **Multi-jurisdictional analysis**: Evaluates scenarios across 8 Arctic nations simultaneously
- **450 real policy documents**: Ingested from 565 URLs across Iceland, Norway, Russia, Sweden, USA, Arctic Council, NATO, EU
- **Hybrid retrieval**: LLM query expansion → FAISS vector search (OpenAI 1536d) + BM25 keyword search (Pyserini/Lucene) → cross-encoder reranker → document diversity enforcement
- **Async web search enrichment**: Real-time web search runs in parallel with local retrieval via AsyncOpenAI
- **Quantitative risk scoring**: 8-dimension weighted scoring (sovereignty, treaty, military, cascade, maritime, environmental, diplomatic, economic)
- **Cross-country conflict detection**: Identifies contradictions, jurisdiction disputes, and cascading conflicts between national policies
- **Historical precedent matching**: Contextualizes scenarios with relevant past events
- **Full audit trail**: SQLite audit log + 5-table analytics warehouse for BI
- **Multi-LLM architecture**: Fast parsing/verification (gpt-5-nano) + evaluation/composition (gpt-5-mini) + escalation (gpt-5.1-chat) with retry/backoff
- **Embedding cache**: Avoids re-embedding identical queries (saves API cost)
- **15-layer production pipeline**: Document ingestion → validation → version tracking → embedding → indexing → API → retrieval → conflict detection → risk scoring → evaluation → explainability → audit → analytics → export → dashboard

## Current Corpus

| Jurisdiction | Documents | Chunks |
|-------------|-----------|--------|
| USA | 1,799 | — |
| Norway | 1,262 | — |
| Russia | 1,229 | — |
| Sweden | 868 | — |
| Arctic Council | 798 | — |
| Iceland | 474 | — |
| NATO | 95 | — |
| EU | 54 | — |
| Nordic | 38 | — |
| **Total** | **6,617** | **6,623 vectors** |

## Known Limitations

| Limitation | Severity | Mitigation |
|-----------|----------|------------|
| Chunk-based index lacks structured extraction | Medium | GPT sees raw text; future: run LLM extraction on retrieved chunks at query time |
| English-only document processing | Medium | Some Icelandic/Russian/Norwegian docs are in native language |
| LLM hallucination risk in evaluation | Medium | Rule-based pre-filter + confidence thresholds + citation requirements |
| No real-time document monitoring | Medium | URL manifest + async downloader supports re-ingestion |
| Single-user SQLite (not concurrent) | Low | PostgreSQL migration path documented in docker/database/init.sql |
| No classified document handling | Low | Out of scope for academic capstone |

## Benchmark Results
See `evaluation/results/benchmark_report.md` for pipeline benchmark metrics.
See `evaluation/results/bm25_eval_report.md` for retrieval strategy evaluation.

## Future Work
- **Near-term**: Run LLM extraction on top-N retrieved chunks at query time (late extraction), multi-language support
- **Medium-term**: PostgreSQL backend, real-time document monitoring, streaming API responses
- **Long-term**: Multi-agent evaluation, scenario simulation, policy recommendation generation
