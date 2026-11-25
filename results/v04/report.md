# darius v0.4: tuned on real data

Every v0.4 parameter was chosen on **RE1-OB** (leave-one-case-out). RE1-SS, RE2-SS (a different application) and the synthetic test fleet were only scored.

Chosen on RE1-OB: reranker `dtw` (K=20, alpha=0.25, c=5.0), background penalty 1.0, magnitude beta 0.5, novelty gamma 2.0, ratio_max 1.25.

RCAEval thresholds are each system's own p10 repeat score (deployments self-calibrate). `(dev tau)` columns transfer RE1-OB's threshold instead, for reference.

## RE1-OB (dev, 125 cases)

| Variant | R@1 | R@5 | MRR | Cross-svc R@1 | Open-set AUROC | Look-alikes pass | New faults pass | Repeats pass (dev tau) | p50 ms | p99 ms | Library B/window |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| darius v0.2 | 0.952 | 0.984 | 0.964 | 0.840 | 0.710 | 0.00 | 0.65 | - | 7.7 | 8.9 | - |
| v0.3 default (synthetic-dev tuned) | 0.960 | 0.984 | 0.970 | 0.848 | 0.724 | 0.00 | 0.65 | - | 8.6 | 9.9 | - |
| v0.4 (RE1-OB tuned) | 0.984 | 1.000 | 0.989 | 0.872 | 0.908 | 0.00 | 0.30 | - | 12.6 | 18.8 | - |
| v0.4 unconstrained RE1-OB pick | 0.984 | 1.000 | 0.989 | 0.864 | 0.923 | 0.00 | 0.26 | - | 13.3 | 18.6 | - |
| v0.4 without novelty term | 0.984 | 1.000 | 0.989 | 0.872 | 0.752 | 0.00 | 0.64 | - | 14.5 | 18.0 | - |
| v0.4 novelty term only | 0.952 | 0.984 | 0.964 | 0.840 | 0.900 | 0.00 | 0.34 | - | 11.2 | 17.3 | - |
| DTW-kNN | 0.984 | 1.000 | 0.989 | 0.880 | 0.965 | 0.56 | 0.07 | - | 44.5 | 49.5 | - |

## RE1-SS (test, 125 cases)

| Variant | R@1 | R@5 | MRR | Cross-svc R@1 | Open-set AUROC | Look-alikes pass | New faults pass | Repeats pass (dev tau) | p50 ms | p99 ms | Library B/window |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| darius v0.2 | 0.672 | 0.952 | 0.787 | 0.560 | 0.577 | - | 0.87 | 1.00 | 2.1 | 2.8 | 1548 |
| v0.3 default (synthetic-dev tuned) | 0.704 | 0.952 | 0.808 | 0.584 | 0.582 | - | 0.87 | 1.00 | 2.5 | 3.1 | 2030 |
| v0.4 (RE1-OB tuned) | 0.768 | 0.928 | 0.834 | 0.608 | 0.680 | - | 0.85 | 0.96 | 4.9 | 6.0 | 2030 |
| v0.4 unconstrained RE1-OB pick | 0.768 | 0.928 | 0.834 | 0.616 | 0.690 | - | 0.81 | 0.90 | 4.8 | 5.7 | 2030 |
| v0.4 without novelty term | 0.768 | 0.928 | 0.834 | 0.608 | 0.593 | - | 0.87 | 1.00 | 4.8 | 5.9 | 2030 |
| v0.4 novelty term only | 0.672 | 0.952 | 0.787 | 0.560 | 0.673 | - | 0.85 | 0.97 | 3.8 | 4.7 | 2028 |
| DTW-kNN | 0.752 | 0.936 | 0.831 | 0.608 | 0.684 | - | 0.59 | 0.19 | 10.7 | 12.6 | 2028 |

## RE2-SS (test, 90 cases)

| Variant | R@1 | R@5 | MRR | Cross-svc R@1 | Open-set AUROC | Look-alikes pass | New faults pass | Repeats pass (dev tau) | p50 ms | p99 ms | Library B/window |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| darius v0.2 | 0.567 | 0.944 | 0.716 | 0.578 | 0.625 | 0.00 | 0.86 | 0.97 | 4.5 | 5.1 | 1548 |
| v0.3 default (synthetic-dev tuned) | 0.578 | 0.922 | 0.717 | 0.567 | 0.634 | 0.00 | 0.84 | 0.96 | 5.0 | 6.1 | 2030 |
| v0.4 (RE1-OB tuned) | 0.622 | 0.933 | 0.751 | 0.622 | 0.616 | 0.00 | 0.74 | 0.72 | 9.7 | 10.9 | 2030 |
| v0.4 unconstrained RE1-OB pick | 0.622 | 0.922 | 0.748 | 0.622 | 0.606 | 0.00 | 0.72 | 0.64 | 9.0 | 10.2 | 2030 |
| v0.4 without novelty term | 0.622 | 0.933 | 0.751 | 0.622 | 0.646 | 0.00 | 0.79 | 0.96 | 9.0 | 10.3 | 2030 |
| v0.4 novelty term only | 0.567 | 0.944 | 0.716 | 0.578 | 0.618 | 0.00 | 0.72 | 0.73 | 7.9 | 9.0 | 2028 |
| DTW-kNN | 0.656 | 0.944 | 0.773 | 0.611 | 0.607 | 0.98 | 0.73 | 0.01 | 19.7 | 22.7 | 2028 |

## Synthetic test fleet (regression check; tau from the synthetic dev fleet)

| Variant | R@1 | R@5 | MRR | Cross-svc R@1 | Open-set AUROC | Repeats pass | Look-alikes pass | New failures pass | Repeats pass (self-cal tau) | Held-out look-alikes pass (self-cal tau) | p50 ms | p99 ms |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| darius v0.2 | 0.944 | 0.989 | 0.968 | 0.922 | 0.990 | 0.93 | 0.043 | 0.060 | 0.92 | 0.014 | 27.3 | 38.8 |
| v0.3 default (synthetic-dev tuned) | 0.956 | 0.989 | 0.973 | 0.933 | 0.982 | 0.90 | 0.014 | 0.030 | 0.90 | 0.014 | 30.6 | 41.4 |
| v0.4 (RE1-OB tuned) | 0.933 | 0.967 | 0.951 | 0.922 | 0.952 | 0.88 | 0.014 | 0.070 | 0.81 | 0.000 | 41.9 | 55.7 |
| v0.4 unconstrained RE1-OB pick | 0.944 | 0.967 | 0.957 | 0.933 | 0.933 | 0.87 | 0.007 | 0.070 | 0.46 | 0.000 | 42.0 | 55.0 |
| v0.4 without novelty term | 0.933 | 0.967 | 0.951 | 0.922 | 0.976 | 0.87 | 0.014 | 0.030 | 0.87 | 0.014 | 42.8 | 57.9 |
| v0.4 novelty term only | 0.944 | 0.989 | 0.968 | 0.922 | 0.954 | 0.90 | 0.079 | 0.170 | 0.82 | 0.000 | 39.9 | 52.3 |
| DTW-kNN | 0.933 | 0.956 | 0.947 | 0.911 | 0.912 | 0.91 | 0.436 | 0.250 | - | - | 71.4 | 140.7 |

Self-cal tau = what the product does: the 95th percentile of decision scores for ~200 anomalous (peak |z| >= 3) unlabelled windows of the same fleet; half of the look-alike events are kept out of that sample and are the only ones counted.

## Self-calibration constraint (synthetic dev fleet)

RE1-OB settings in objective order, checked until one keeps the product's self-calibrated repeat-pass >= 0.85 on the synthetic dev fleet (seed 7):

| penalty | beta | gamma | ratio_max | RE1-OB objective | Synthetic-dev self-cal repeat pass |
| --- | --- | --- | --- | --- | --- |
| 0.0 | 0.25 | 4.0 | 1.25 | 2.912 | 0.67 |
| 0.0 | 0.1 | 4.0 | 1.25 | 2.912 | 0.67 |
| 0.0 | 0.5 | 4.0 | 1.25 | 2.911 | 0.69 |
| 0.0 | 0.0 | 4.0 | 1.25 | 2.911 | 0.66 |
| 0.0 | 0.25 | 2.0 | 1.25 | 2.909 | 0.63 |
| 0.5 | 0.25 | 4.0 | 1.25 | 2.909 | 0.77 |
| 0.5 | 0.1 | 4.0 | 1.25 | 2.909 | 0.77 |
| 0.0 | 0.5 | 2.0 | 1.25 | 2.909 | 0.70 |
| 0.0 | 0.1 | 2.0 | 1.25 | 2.909 | 0.63 |
| 0.5 | 0.0 | 4.0 | 1.25 | 2.909 | 0.77 |
| 0.5 | 0.5 | 4.0 | 1.25 | 2.908 | 0.77 |
| 0.0 | 0.0 | 2.0 | 1.25 | 2.908 | 0.63 |
| 1.0 | 0.25 | 4.0 | 1.25 | 2.908 | 0.81 |
| 1.0 | 0.5 | 4.0 | 1.25 | 2.908 | 0.81 |
| 1.0 | 0.1 | 4.0 | 1.25 | 2.908 | 0.81 |
... 71 more rows in v04.json.

## Dev grids

Reranker (top 8 of 90, by MRR):

| kind | K | alpha | c | MRR | R@1 | Cross-svc R@1 |
| --- | --- | --- | --- | --- | --- | --- |
| dtw | 20 | 0.25 | 5.0 | 0.989 | 0.984 | 0.864 |
| dtw | 20 | 0.25 | 20.0 | 0.989 | 0.984 | 0.864 |
| dtw | 10 | 0.0 | 1.0 | 0.989 | 0.984 | 0.864 |
| dtw | 10 | 0.0 | 5.0 | 0.989 | 0.984 | 0.864 |
| dtw | 10 | 0.0 | 20.0 | 0.989 | 0.984 | 0.864 |
| dtw | 20 | 0.0 | 1.0 | 0.989 | 0.984 | 0.864 |
| dtw | 20 | 0.0 | 5.0 | 0.989 | 0.984 | 0.864 |
| dtw | 20 | 0.0 | 20.0 | 0.989 | 0.984 | 0.864 |

Decision settings (top 10 of 288 by objective; the pick also needs repeat-pass >= 0.88):

| penalty | beta | gamma | ratio_max | Objective | AUROC | Look-alikes | New faults | Repeats pass | MRR |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 0.0 | 0.25 | 4.0 | 1.25 | 2.912 | 0.923 | 0.00 | 0.26 | 0.90 | 0.989 |
| 0.0 | 0.1 | 4.0 | 1.25 | 2.912 | 0.922 | 0.00 | 0.26 | 0.90 | 0.989 |
| 0.0 | 0.5 | 4.0 | 1.25 | 2.911 | 0.922 | 0.00 | 0.28 | 0.90 | 0.989 |
| 0.0 | 0.0 | 4.0 | 1.25 | 2.911 | 0.922 | 0.00 | 0.26 | 0.90 | 0.989 |
| 0.0 | 0.25 | 2.0 | 1.25 | 2.909 | 0.920 | 0.00 | 0.28 | 0.90 | 0.989 |
| 0.5 | 0.25 | 4.0 | 1.25 | 2.909 | 0.920 | 0.00 | 0.28 | 0.90 | 0.989 |
| 0.5 | 0.1 | 4.0 | 1.25 | 2.909 | 0.920 | 0.00 | 0.28 | 0.90 | 0.989 |
| 0.0 | 0.5 | 2.0 | 1.25 | 2.909 | 0.919 | 0.00 | 0.28 | 0.90 | 0.989 |
| 0.0 | 0.1 | 2.0 | 1.25 | 2.909 | 0.919 | 0.00 | 0.28 | 0.90 | 0.989 |
| 0.5 | 0.0 | 4.0 | 1.25 | 2.909 | 0.919 | 0.00 | 0.27 | 0.90 | 0.989 |

Effect of the novelty term on dev (other decision settings at their chosen values):

| gamma | AUROC | New faults pass | Look-alikes | MRR |
| --- | --- | --- | --- | --- |
| 0.0 | 0.752 | 0.64 | 0.00 | 0.989 |
| 0.25 | 0.832 | 0.39 | 0.00 | 0.989 |
| 0.5 | 0.856 | 0.34 | 0.00 | 0.989 |
| 1.0 | 0.889 | 0.30 | 0.00 | 0.989 |
| 2.0 | 0.908 | 0.30 | 0.00 | 0.989 |
| 4.0 | 0.919 | 0.30 | 0.00 | 0.989 |
