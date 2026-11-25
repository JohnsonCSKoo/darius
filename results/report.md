# darius benchmark report (synthetic fleet)

Two independent simulated fleets, each 10 services x 14 days at 10 s resolution with 10 occurrences of each of 10 fault types: a **dev** fleet (seed 7) used for every tuning decision and threshold, and a **test** fleet (seed 42) that is only scored. Test has 100 incident queries and 140 look-alike queries (benign deploys, traffic surges, quiet moments).

Each method scores every labelled incident by its best-matching window (windows ending in [start, end + 5 min]). Only incidents that ended before the alert count; a hit is relevant when it has the same fault type. Thresholds (tau) are each method's dev 10th-percentile repeat score, applied unchanged to test.

Chosen on dev: `w_metrics = 0.5`, `background_mode = subtract`, `background_penalty = 1.0`, threshold `-0.040`.

## Test results

| Method | R@1 | R@5 | MRR | Open-set AUROC | Repeats pass tau | Look-alikes pass tau | New failures pass tau | p50 ms | p99 ms |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| darius | 0.944 | 0.989 | 0.968 | 0.990 | 0.93 | 0.043 | 0.060 | 28.6 | 40.5 |
| darius, no background contrast | 0.944 | 0.989 | 0.968 | 0.947 | 0.86 | 0.343 | 0.060 | 28.4 | 40.7 |
| darius, single window | 0.967 | 0.989 | 0.979 | 0.990 | 0.92 | 0.029 | 0.060 | 16.5 | 20.4 |
| darius, metrics only | 0.867 | 0.956 | 0.907 | 0.954 | 0.92 | 0.129 | 0.220 | 21.9 | 33.3 |
| darius, logs only | 0.856 | 0.933 | 0.890 | 0.968 | 0.82 | 0.014 | 0.040 | 21.1 | 27.7 |
| darius, soft norm floor (25 / 3) | 0.922 | 0.967 | 0.942 | 0.990 | 0.93 | 0.236 | 0.060 | 21.2 | 27.4 |
| MASS (matrix profile) | 0.644 | 0.889 | 0.744 | 0.661 | 0.86 | 0.750 | 0.680 | 170.3 | 192.0 |
| Template-set Jaccard | 0.800 | 0.878 | 0.837 | 0.914 | 0.98 | 0.464 | 0.470 | 34.6 | 39.2 |
| MinHash LSH | 0.800 | 0.889 | 0.836 | 0.911 | 0.92 | 0.450 | 0.300 | 88.9 | 96.9 |
| DTW-kNN | 0.933 | 0.956 | 0.947 | 0.912 | 0.91 | 0.436 | 0.250 | 39.4 | 71.0 |

- **Repeats pass tau** should be near 0.90 if the dev threshold transfers; lower means test repeats score lower than dev repeats.
- **Look-alikes / new failures pass tau:** share of benign events and of never-labelled fault types that would be reported as a confident repeat. Lower is better.
- **Open-set AUROC:** two fault types at a time are removed from the labels (5 folds).
- The `darius` row is the full product path (exact incident library + tiered RaBitQ history for the background term). Ablation rows use exact history to isolate the representation.

### Look-alikes passing tau, by kind

| Method | deploy | quiet | surge |
| --- | --- | --- | --- |
| darius | 0.013 | 0.125 | 0.000 |
| darius, no background contrast | 0.000 | 0.675 | 0.840 |
| darius, single window | 0.013 | 0.075 | 0.000 |
| darius, metrics only | 0.013 | 0.225 | 0.320 |
| darius, logs only | 0.013 | 0.025 | 0.000 |
| darius, soft norm floor (25 / 3) | 0.013 | 0.700 | 0.160 |
| MASS (matrix profile) | 0.747 | 0.650 | 0.920 |
| Template-set Jaccard | 0.000 | 1.000 | 1.000 |
| MinHash LSH | 0.000 | 0.975 | 0.960 |
| DTW-kNN | 0.200 | 1.000 | 0.240 |

### Self-calibrated threshold (what a deployment does without a dev split)

The engine sets its own threshold at the 95% quantile of scores for anomalous (peak |z| >= 3) windows outside labelled incidents: 200 samples from a pool of 218244. Half of the look-alike events were kept out of the pool and are the only ones scored for false matches.

| tau (self) | Repeats pass | Held-out look-alikes pass | New failures pass |
| --- | --- | --- | --- |
| -0.010 | 0.92 | 0.01 (n=70) | 0.03 |

## v0.3: darius gates, a magnitude-aware reranker orders the shortlist

Every variant keeps the threshold logic of v0.2: tau is the variant's dev 10th-percentile repeat score, applied unchanged to test. The reranker only re-orders darius's top K; extra A changes darius's scores; extra B can only veto (turn a match into 'looks new').

Chosen on dev: reranker `euclid` (DTW: K=5, alpha=0.75, c=1.0; Euclidean: K=5, alpha=0.75, c=1.0), magnitude beta=0.1, ratio_max=1.25. Default variant (best dev objective among variants that keep dev repeat-pass >= 0.88): **everything (hybrid + A + B)**. Without that constraint dev would pick `everything (hybrid + A + B)` with ratio_max=1.0.

| Variant (test) | R@1 | R@5 | MRR | Cross-svc R@1 | Open-set AUROC | Repeats pass tau | Look-alikes pass tau | New failures pass tau | p50 ms | p99 ms | Library B/window |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| darius v0.2 | 0.944 | 0.989 | 0.968 | 0.922 | 0.990 | 0.93 | 0.043 | 0.060 | 23.5 | 33.0 | 1548 |
| hybrid (DTW) | 0.944 | 0.989 | 0.968 | 0.922 | 0.990 | 0.93 | 0.043 | 0.060 | 26.8 | 40.0 | 2028 |
| hybrid (Euclidean) | 0.944 | 0.989 | 0.968 | 0.922 | 0.990 | 0.93 | 0.043 | 0.060 | 24.8 | 31.8 | 2028 |
| extra A: magnitude | 0.956 | 0.989 | 0.973 | 0.933 | 0.989 | 0.92 | 0.021 | 0.050 | 24.6 | 33.9 | 1550 |
| hybrid (euclid) + A | 0.956 | 0.989 | 0.973 | 0.933 | 0.989 | 0.92 | 0.021 | 0.050 | 24.8 | 33.4 | 2030 |
| hybrid (euclid) + B | 0.944 | 0.989 | 0.968 | 0.922 | 0.983 | 0.91 | 0.007 | 0.040 | 26.1 | 35.1 | 2028 |
| everything (hybrid + A + B) | 0.956 | 0.989 | 0.973 | 0.933 | 0.982 | 0.90 | 0.014 | 0.030 | 27.2 | 35.9 | 2030 |
| DTW-kNN | 0.933 | 0.956 | 0.947 | 0.911 | 0.912 | 0.91 | 0.436 | 0.250 | 60.1 | 125.6 | 2028 |
| DTW-kNN + ratio test (B alone) | 0.933 | 0.956 | 0.947 | 0.911 | 0.478 | 0.79 | 1.000 | 0.970 | 63.1 | 126.4 | 2028 |

Latency is the full per-alert path (library scan, history search, shortlist rerank on stored z windows, background distances when the veto is on), single thread.

### v0.3 dev grids

| beta (extra A) | Objective | AUROC | Look-alikes pass | MRR |
| --- | --- | --- | --- | --- |
| 0.0 | 2.864 | 0.985 | 0.095 | 0.974 |
| 0.1 | 2.921 | 0.985 | 0.036 | 0.973 |
| 0.25 | 2.913 | 0.984 | 0.044 | 0.973 |
| 0.5 | 2.904 | 0.983 | 0.051 | 0.972 |
| 1.0 | 2.873 | 0.981 | 0.080 | 0.972 |
| 2.0 | 2.856 | 0.979 | 0.080 | 0.957 |

| ratio_max (extra B) | Objective | AUROC | Look-alikes pass | Repeats pass |
| --- | --- | --- | --- | --- |
| inf | 2.866 | 0.985 | 0.095 | 0.90 |
| 3.0 | 2.861 | 0.980 | 0.095 | 0.90 |
| 2.0 | 2.865 | 0.977 | 0.088 | 0.90 |
| 1.5 | 2.893 | 0.983 | 0.066 | 0.90 |
| 1.25 | 2.934 | 0.980 | 0.022 | 0.89 |
| 1.0 | 2.960 | 0.984 | 0.000 | 0.81 |

Top reranker settings on dev (dtw, of 60):

| K | alpha | c | MRR | R@1 |
| --- | --- | --- | --- | --- |
| 5 | 0.75 | 1.0 | 0.975 | 0.967 |
| 5 | 0.75 | 5.0 | 0.975 | 0.967 |
| 40 | 0.75 | 1.0 | 0.975 | 0.967 |
| 5 | 1.0 | 1.0 | 0.974 | 0.967 |
| 5 | 1.0 | 5.0 | 0.974 | 0.967 |

Top reranker settings on dev (euclid, of 60):

| K | alpha | c | MRR | R@1 |
| --- | --- | --- | --- | --- |
| 5 | 0.75 | 1.0 | 0.976 | 0.967 |
| 5 | 0.75 | 5.0 | 0.976 | 0.967 |
| 40 | 0.75 | 1.0 | 0.975 | 0.967 |
| 10 | 0.75 | 1.0 | 0.974 | 0.967 |
| 5 | 1.0 | 1.0 | 0.974 | 0.967 |

| Variant (dev) | Objective | MRR | AUROC | Look-alikes pass | Repeats pass |
| --- | --- | --- | --- | --- | --- |
| darius v0.2 | 2.864 | 0.974 | 0.985 | 0.095 | 0.90 |
| hybrid (DTW) | 2.866 | 0.975 | 0.985 | 0.095 | 0.90 |
| hybrid (Euclidean) | 2.866 | 0.976 | 0.985 | 0.095 | 0.90 |
| extra A: magnitude | 2.921 | 0.973 | 0.985 | 0.036 | 0.90 |
| hybrid (euclid) + A | 2.922 | 0.974 | 0.985 | 0.036 | 0.90 |
| hybrid (euclid) + B | 2.934 | 0.976 | 0.980 | 0.022 | 0.89 |
| everything (hybrid + A + B) | 2.953 | 0.974 | 0.979 | 0.000 | 0.89 |
| DTW-kNN | 2.393 | 0.930 | 0.894 | 0.431 | 0.90 |
| DTW-kNN + ratio test (B alone) | 1.392 | 0.930 | 0.463 | 1.000 | 0.90 |

## Dev tuning grid

Objective = open-set AUROC + (1 - look-alike pass rate at the dev p10 threshold) + MRR.

| w_metrics | mode | penalty | Objective | AUROC | Look-alikes pass | MRR | R@5 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 0.5 | subtract | 1.0 | 2.862 | 0.983 | 0.095 | 0.974 | 0.989 |
| 0.6 | subtract | 1.0 | 2.862 | 0.983 | 0.095 | 0.974 | 0.989 |
| 0.8 | subtract | 1.0 | 2.860 | 0.972 | 0.066 | 0.954 | 0.978 |
| 0.7 | subtract | 1.0 | 2.850 | 0.980 | 0.095 | 0.965 | 0.989 |
| 0.8 | subtract | 0.75 | 2.849 | 0.975 | 0.080 | 0.954 | 0.978 |
| 0.5 | subtract | 0.75 | 2.845 | 0.988 | 0.117 | 0.974 | 0.989 |
| 0.6 | subtract | 0.75 | 2.845 | 0.988 | 0.117 | 0.974 | 0.989 |
| 0.7 | subtract | 0.75 | 2.832 | 0.983 | 0.117 | 0.965 | 0.989 |
| 0.6 | subtract | 0.5 | 2.830 | 0.987 | 0.131 | 0.974 | 0.989 |
| 0.7 | subtract | 0.5 | 2.818 | 0.984 | 0.131 | 0.965 | 0.989 |
| 0.7 | hinge | 1.0 | 2.815 | 0.982 | 0.131 | 0.965 | 0.989 |
| 0.8 | hinge | 0.75 | 2.814 | 0.962 | 0.102 | 0.954 | 0.978 |

Top 12 of 36 settings shown; all are in results.json.

## Compression effect: history-only retrieval (test)

Incidents found only through the global top-200 history windows, no incident library.

| History store | R@1 | R@5 | MRR | Open-set AUROC | p50 ms | p99 ms |
| --- | --- | --- | --- | --- | --- | --- |
| exact float32 | 0.911 | 0.922 | 0.917 | 0.940 | 15.4 | 17.4 |
| tiered RaBitQ (FlatView) + fp16 rerank | 0.911 | 0.922 | 0.917 | 0.942 | 19.9 | 29.2 |

## Storage (test fleet)

|  | Segments | Windows | RAM B/window | Disk B/window |
| --- | --- | --- | --- | --- |
| Daily only (after seal) | 140 | 403110 | 60.5 | 831 |
| Tiered (week 1 merged + thinned) | 80 | 363407 | 60.3 | 831 |

RAM is what search keeps resident: 32 B metric code + 16 B log code + 4 x fp16 factors + 4 B uint32 timestamp (+ IVF order and centroids for segments over 20k windows). Float16 vectors for rerank and temporal checks are memory-mapped from disk.

## Fan-out latency (test fleet, daily segments, 3 query windows)

| Segments | Windows | Mode | p50 ms | p99 ms |
| --- | --- | --- | --- | --- |
| 7 | 20151 | per-segment loop | 4.1 | 6.3 |
| 7 | 20151 | FlatView scan | 3.4 | 4.5 |
| 30 | 86373 | per-segment loop | 14.8 | 20.6 |
| 30 | 86373 | FlatView scan | 6.1 | 9.6 |
| 90 | 259137 | per-segment loop | 41.9 | 53.1 |
| 90 | 259137 | FlatView scan | 13.3 | 21.4 |
| 140 | 403110 | per-segment loop | 62.4 | 76.1 |
| 140 | 403110 | FlatView scan | 20.1 | 29.4 |

FlatView scan uses the numba kernel: True.

## Index ablation (metric vectors, all test history windows, single thread)

| Index | Recall@10 vs exact | RAM B/vec | p50 ms | p99 ms | Build s | Note |
| --- | --- | --- | --- | --- | --- | --- |
| exact float32 (numpy) | 1.000 | 1024.0 | 8.41 | 9.88 | 0.0 |  |
| darius IVF256-RaBitQ nprobe32 + fp16 rerank100 | 0.958 | 40.7 | 3.84 | 7.65 | 2.2 | fp16 rerank vectors on disk (512 B/vec) |
| darius IVF256-RaBitQ nprobe32, no rerank | 0.562 | 40.7 | 3.68 | 5.67 | 1.8 |  |
| faiss IndexRaBitQ (flat) + fp16 rerank100 | 0.569 | 40.0 | 5.85 | 6.71 | 0.9 | fp16 rerank vectors on disk |
| faiss IndexIVFRaBitQ256 nprobe32 + fp16 rerank100 | 0.957 | 48.7 | 1.38 | 1.80 | 2.3 | fp16 rerank vectors on disk |
| faiss HNSW M16 float32 (ef64) | 0.843 | 1168.3 | 0.12 | 0.24 | 66.8 | graph alone ~144 B/vec on top of 1024 B of vectors |
| faiss HNSW M16 SQ8 (ef64) + fp16 rerank | 0.836 | 400.3 | 0.33 | 0.61 | 201.5 |  |

## Ingest throughput

| Stage | Rate |
| --- | --- |
| Batch metric featurization | 307,361 windows/s |
| Drain3 templating | 116,919 lines/s |
| Streaming engine (metrics + logs, one service, one core) | 6,438 steps/s |

