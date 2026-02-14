# Retrieval Evaluation Report

**Generated:** 2026-02-14T04:12:21.669136+00:00
**Corpus:** 120 policy statements (8 Arctic nations)
**Queries:** 25 ground truth queries
**Query types:** {'keyword': 5, 'paraphrase': 5, 'semantic': 5, 'cross-domain': 5, 'hard': 5}

## Methodology

- **120 documents** with hard negatives (topically similar but irrelevant)
- **25 queries** across 5 types: keyword, paraphrase, semantic, cross-domain, hard
- **Graded relevance** (0-3) with strict judgments
- **Bootstrap 95% confidence intervals** (1000 resamples)
- **6 strategies**: BM25, SBERT, Hybrid, each +/- cross-encoder reranker

## Results

| Metric | bm25 | sbert | hyb_sbert | bm25+rr | sbert+rr | hybrid_sbert+rr |
|--------|--------|--------|--------|--------|--------|--------|
| MRR | 0.766 [0.613-0.920] | 0.933 [0.827-1.000] | 0.873 [0.760-0.973] | 0.880 [0.767-0.980] | 0.904 [0.784-1.000] | 0.885 [0.770-0.980] |
| MAP | 0.497 [0.374-0.629] | 0.588 [0.485-0.690] | 0.594 [0.492-0.692] | 0.611 [0.484-0.731] | 0.632 [0.523-0.730] | 0.623 [0.511-0.724] |
| P@5 | 0.464 [0.344-0.584] | 0.536 [0.448-0.624] | 0.568 [0.480-0.648] | 0.552 [0.440-0.656] | 0.568 [0.464-0.656] | 0.584 [0.480-0.680] |
| R@10 | 0.613 [0.474-0.743] | 0.682 [0.577-0.775] | 0.693 [0.592-0.787] | 0.690 [0.558-0.804] | 0.748 [0.634-0.844] | 0.723 [0.610-0.818] |
| nDCG@5 | 0.587 [0.450-0.720] | 0.691 [0.600-0.770] | 0.691 [0.598-0.773] | 0.664 [0.547-0.771] | 0.694 [0.587-0.791] | 0.695 [0.582-0.790] |
| nDCG@10 | 0.627 [0.495-0.756] | 0.731 [0.637-0.813] | 0.726 [0.628-0.812] | 0.698 [0.578-0.808] | 0.759 [0.659-0.846] | 0.744 [0.640-0.829] |

## nDCG@10 by Query Type

| Type | bm25 | sbert | hyb_sbert | bm25+rr | sbert+rr | hybrid_sbert+rr |
|------|--------|--------|--------|--------|--------|--------|
| keyword | 0.934 | 0.931 | 0.936 | 0.935 | 0.935 | 0.937 |
| paraphrase | 0.238 | 0.633 | 0.563 | 0.398 | 0.648 | 0.551 |
| semantic | 0.333 | 0.638 | 0.611 | 0.420 | 0.568 | 0.569 |
| cross-domain | 0.881 | 0.668 | 0.766 | 0.863 | 0.798 | 0.825 |
| hard | 0.751 | 0.783 | 0.755 | 0.877 | 0.847 | 0.836 |

## Limitations

- Corpus is synthetic (120 hand-crafted statements, not real policy documents)
- Relevance judgments by system developer (potential bias)
- 25 queries is below TREC standard (50+)
- No cross-lingual queries

---
*Arctic Policy Intelligence Engine -- Retrieval Evaluation*