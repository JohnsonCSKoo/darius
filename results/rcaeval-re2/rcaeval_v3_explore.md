# Exploratory (untuned): letting the reranker order darius's shortlist on RCAEval

The synthetic dev split chose alpha = 0.75, c = 1, which can never move a candidate above darius's top-1 (0.75/3 + 0.25/2 < 0.75/2), so the dev-chosen hybrid cannot change R@1. These rows set alpha = 0 (the reranker fully orders darius's top K). They were run after seeing RCAEval and are **not** used for defaults; the gate (repeat vs new) is unchanged in every row.

## RE2-SS

| Variant | R@1 | R@5 | MRR | Cross-svc R@1 |
| --- | --- | --- | --- | --- |
| darius v0.2 | 0.567 | 0.944 | 0.716 | 0.578 |
| dev-chosen hybrid (euclid, K=5, alpha=0.75, c=1) | 0.567 | 0.944 | 0.716 | 0.578 |
| reranker orders top 5 (euclid, alpha=0) | 0.556 | 0.944 | 0.708 | 0.578 |
| reranker orders top 10 (euclid, alpha=0) | 0.556 | 0.922 | 0.713 | 0.578 |
| reranker orders top 5 (dtw, alpha=0) | 0.622 | 0.944 | 0.764 | 0.578 |
| reranker orders top 10 (dtw, alpha=0) | 0.633 | 0.944 | 0.767 | 0.578 |
| reranker orders top 5 (euclid, alpha=0) + A (beta=0.1) | 0.556 | 0.922 | 0.704 | 0.567 |

