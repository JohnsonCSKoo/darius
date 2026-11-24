# Exploratory: what separates darius from DTW-kNN on RCAEval

Single-window scores on identical z-score windows, changing one thing at a time. These results were **not** used to change defaults; they point at what to test next on the synthetic dev split.

## RE1-OB

| Variant | R@1 | R@5 | Cross-svc R@1 | Open-set AUROC |
| --- | --- | --- | --- | --- |
| darius (projection, levels+deltas, cosine, temporal) | 0.952 | 0.984 | 0.840 | 0.856 |
| levels+deltas, cosine | 0.952 | 0.992 | 0.824 | 0.859 |
| levels only, cosine | 0.976 | 1.000 | 0.856 | 0.869 |
| levels+0.3 deltas, cosine | 0.968 | 1.000 | 0.856 | 0.868 |
| levels+smoothed deltas, cosine | 0.976 | 1.000 | 0.856 | 0.868 |
| levels only, euclidean (= DTW with band 0) | 0.976 | 1.000 | 0.872 | 0.945 |

## RE1-SS

| Variant | R@1 | R@5 | Cross-svc R@1 | Open-set AUROC |
| --- | --- | --- | --- | --- |
| darius (projection, levels+deltas, cosine, temporal) | 0.672 | 0.952 | 0.560 | 0.640 |
| levels+deltas, cosine | 0.592 | 0.928 | 0.528 | 0.609 |
| levels only, cosine | 0.720 | 0.928 | 0.568 | 0.652 |
| levels+0.3 deltas, cosine | 0.712 | 0.944 | 0.560 | 0.642 |
| levels+smoothed deltas, cosine | 0.712 | 0.936 | 0.576 | 0.649 |
| levels only, euclidean (= DTW with band 0) | 0.712 | 0.944 | 0.576 | 0.670 |

