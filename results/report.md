# darius benchmark report (synthetic fleet)

Two independent simulated fleets, each 10 services x 14 days at 10 s resolution with 10 occurrences of each of 10 fault types: a **dev** fleet (seed 7) used for every tuning decision and threshold, and a **test** fleet (seed 42) that is only scored. Test has 100 incident queries and 140 look-alike queries (benign deploys, traffic surges, quiet moments).

Each method scores every labelled incident by its best-matching window (windows ending in [start, end + 5 min]). Only incidents that ended before the alert count; a hit is relevant when it has the same fault type. Thresholds (tau) are each method's dev 10th-percentile repeat score, applied unchanged to test.

Chosen on dev: `w_metrics = 0.5`, `background_mode = subtract`, `background_penalty = 1.0`, threshold `-0.040`.

## Test results

| Method | R@1 | R@5 | MRR | Open-set AUROC | Repeats pass tau | Look-alikes pass tau | New failures pass tau | p50 ms | p99 ms |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| darius | 0.944 | 0.989 | 0.968 | 0.990 | 0.93 | 0.043 | 0.060 | 49.6 | 74.7 |
| darius, no background contrast | 0.944 | 0.989 | 0.968 | 0.947 | 0.86 | 0.343 | 0.060 | 53.0 | 77.1 |
| darius, single window | 0.967 | 0.989 | 0.979 | 0.990 | 0.92 | 0.029 | 0.060 | 41.6 | 52.2 |
| darius, metrics only | 0.867 | 0.956 | 0.907 | 0.954 | 0.92 | 0.129 | 0.220 | 48.5 | 64.7 |
| darius, logs only | 0.856 | 0.933 | 0.890 | 0.968 | 0.82 | 0.014 | 0.040 | 48.5 | 76.2 |
| darius, soft norm floor (25 / 3) | 0.922 | 0.967 | 0.942 | 0.990 | 0.93 | 0.236 | 0.060 | 50.8 | 64.9 |
| MASS (matrix profile) | 0.644 | 0.889 | 0.744 | 0.661 | 0.86 | 0.750 | 0.680 | 299.6 | 351.2 |
| Template-set Jaccard | 0.800 | 0.878 | 0.837 | 0.914 | 0.98 | 0.464 | 0.470 | 60.0 | 74.0 |
| MinHash LSH | 0.800 | 0.889 | 0.836 | 0.911 | 0.92 | 0.450 | 0.300 | 149.4 | 171.6 |
| DTW-kNN | 0.933 | 0.956 | 0.947 | 0.912 | 0.91 | 0.436 | 0.250 | 46.8 | 85.5 |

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
| exact float32 | 0.911 | 0.922 | 0.917 | 0.940 | 40.0 | 48.5 |
| tiered RaBitQ (FlatView) + fp16 rerank | 0.911 | 0.922 | 0.917 | 0.942 | 40.3 | 58.7 |

## Storage (test fleet)

|  | Segments | Windows | RAM B/window | Disk B/window |
| --- | --- | --- | --- | --- |
| Daily only (after seal) | 140 | 403110 | 60.5 | 831 |
| Tiered (week 1 merged + thinned) | 80 | 363407 | 60.3 | 831 |

RAM is what search keeps resident: 32 B metric code + 16 B log code + 4 x fp16 factors + 4 B uint32 timestamp (+ IVF order and centroids for segments over 20k windows). Float16 vectors for rerank and temporal checks are memory-mapped from disk.

## Fan-out latency (test fleet, daily segments, 3 query windows)

| Segments | Windows | Mode | p50 ms | p99 ms |
| --- | --- | --- | --- | --- |
| 7 | 20151 | per-segment loop | 9.5 | 12.4 |
| 7 | 20151 | FlatView scan | 6.8 | 7.7 |
| 30 | 86373 | per-segment loop | 31.0 | 53.1 |
| 30 | 86373 | FlatView scan | 13.6 | 18.8 |
| 90 | 259137 | per-segment loop | 85.9 | 107.9 |
| 90 | 259137 | FlatView scan | 28.1 | 48.1 |
| 140 | 403110 | per-segment loop | 130.9 | 163.8 |
| 140 | 403110 | FlatView scan | 43.0 | 64.0 |

FlatView scan uses the numba kernel: True.

## Index ablation (metric vectors, all test history windows, single thread)

| Index | Recall@10 vs exact | RAM B/vec | p50 ms | p99 ms | Build s | Note |
| --- | --- | --- | --- | --- | --- | --- |
| exact float32 (numpy) | 1.000 | 1024.0 | 17.08 | 25.76 | 0.0 |  |
| darius IVF256-RaBitQ nprobe32 + fp16 rerank100 | 0.958 | 40.7 | 10.56 | 14.22 | 3.7 | fp16 rerank vectors on disk (512 B/vec) |
| darius IVF256-RaBitQ nprobe32, no rerank | 0.562 | 40.7 | 10.60 | 13.01 | 3.3 |  |
| faiss IndexRaBitQ (flat) + fp16 rerank100 | 0.569 | 40.0 | 11.31 | 26.65 | 1.4 | fp16 rerank vectors on disk |
| faiss IndexIVFRaBitQ256 nprobe32 + fp16 rerank100 | 0.957 | 48.7 | 2.61 | 3.16 | 4.7 | fp16 rerank vectors on disk |
| faiss HNSW M16 float32 (ef64) | 0.843 | 1168.3 | 0.18 | 0.38 | 95.6 | graph alone ~144 B/vec on top of 1024 B of vectors |
| faiss HNSW M16 SQ8 (ef64) + fp16 rerank | 0.836 | 400.3 | 0.66 | 1.07 | 388.5 |  |

## Ingest throughput

| Stage | Rate |
| --- | --- |
| Batch metric featurization | 176,292 windows/s |
| Drain3 templating | 59,692 lines/s |
| Streaming engine (metrics + logs, one service, one core) | 3,534 steps/s |

