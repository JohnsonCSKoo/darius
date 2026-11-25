# Exploratory (untuned): letting the reranker order darius's shortlist on RCAEval

The synthetic dev split chose alpha = 0.75, c = 1, which can never move a candidate above darius's top-1 (0.75/3 + 0.25/2 < 0.75/2), so the dev-chosen hybrid cannot change R@1. These rows set alpha = 0 (the reranker fully orders darius's top K). They were run after seeing RCAEval and are **not** used for defaults; the gate (repeat vs new) is unchanged in every row.

## RE1-OB

| Variant | R@1 | R@5 | MRR | Cross-svc R@1 |
| --- | --- | --- | --- | --- |
| darius v0.2 | 0.952 | 0.984 | 0.964 | 0.840 |
| dev-chosen hybrid (euclid, K=5, alpha=0.75, c=1) | 0.952 | 0.984 | 0.964 | 0.840 |
| reranker orders top 5 (euclid, alpha=0) | 0.960 | 0.984 | 0.971 | 0.840 |
| reranker orders top 10 (euclid, alpha=0) | 0.976 | 1.000 | 0.985 | 0.856 |
| reranker orders top 5 (dtw, alpha=0) | 0.968 | 0.984 | 0.977 | 0.848 |
| reranker orders top 10 (dtw, alpha=0) | 0.984 | 1.000 | 0.989 | 0.864 |
| reranker orders top 5 (euclid, alpha=0) + A (beta=0.1) | 0.960 | 0.984 | 0.971 | 0.848 |

## RE1-SS

| Variant | R@1 | R@5 | MRR | Cross-svc R@1 |
| --- | --- | --- | --- | --- |
| darius v0.2 | 0.672 | 0.952 | 0.787 | 0.560 |
| dev-chosen hybrid (euclid, K=5, alpha=0.75, c=1) | 0.672 | 0.952 | 0.788 | 0.560 |
| reranker orders top 5 (euclid, alpha=0) | 0.712 | 0.952 | 0.809 | 0.568 |
| reranker orders top 10 (euclid, alpha=0) | 0.712 | 0.944 | 0.808 | 0.576 |
| reranker orders top 5 (dtw, alpha=0) | 0.776 | 0.952 | 0.851 | 0.600 |
| reranker orders top 10 (dtw, alpha=0) | 0.760 | 0.936 | 0.834 | 0.632 |
| reranker orders top 5 (euclid, alpha=0) + A (beta=0.1) | 0.712 | 0.952 | 0.811 | 0.560 |

