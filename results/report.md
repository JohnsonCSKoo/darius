# darius benchmark report

Synthetic fleet: 10 services x 14 days at 10 s resolution, 10 occurrences of each of 10 fault types, seed 42. 100 incident queries and 140 look-alike queries (benign deploys, traffic surges, quiet moments). Python 3.12.6, single process.

Each method scores every labelled incident by its best-matching window (windows ending in [start, end + 5 min]). One shared scorer ranks incidents, counts only incidents that ended before the alert, and treats an incident as relevant when it has the same fault type as the query. The query itself is excluded: windows of the same service from incident start to alert time.

## Retrieval quality

| Method | R@1 | R@5 | MRR | R@5 same svc | R@5 reworded logs | Open-set AUROC | False match @tau | Query p50 ms |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| darius (fused, temporal) | 0.967 | 0.989 | 0.977 | 0.718 | 1.000 | 0.956 | 0.300 | 23.2 |
| darius single window | 0.944 | 0.989 | 0.966 | 0.744 | 1.000 | 0.958 | 0.314 | 3.0 |
| darius metrics only | 0.889 | 0.967 | 0.923 | 0.641 | 0.939 | 0.804 | 0.671 | 28.2 |
| darius logs only | 0.856 | 0.933 | 0.890 | 0.590 | 0.818 | 0.892 | 1.000 | 27.3 |
| darius, soft norm floor (25 / 3) | 0.944 | 0.967 | 0.953 | 0.667 | 0.939 | 0.895 | 0.700 | 25.8 |
| MASS (matrix profile) | 0.644 | 0.889 | 0.744 | 0.462 | 0.939 | 0.661 | 0.807 | 209.5 |
| Template-set Jaccard | 0.800 | 0.878 | 0.837 | 0.590 | 0.697 | 0.914 | 0.464 | 29.4 |
| MinHash LSH | 0.800 | 0.889 | 0.836 | 0.590 | 0.727 | 0.911 | 0.450 | 81.6 |
| DTW-kNN | 0.933 | 0.956 | 0.947 | 0.718 | 0.939 | 0.912 | 0.371 | 34.6 |

- **Open-set AUROC:** two fault types at a time are removed from the labels (5 folds). Measures whether the best score separates repeats from never-seen failures.
- **False match @tau:** tau is set so 90% of real repeats clear it; the column is the share of benign deploys, surges and quiet moments that also clear it.
- **R@5 reworded logs:** queries whose log lines use a different wording from most earlier occurrences (30% of incidents).

### Compression effect: history-only retrieval

Same darius vectors, but incidents are found only through the global top-200 history windows (no incident library). This isolates what RaBitQ compression costs.

| Store | R@1 | R@5 | MRR | Open-set AUROC | Query p50 ms | Query p99 ms |
| --- | --- | --- | --- | --- | --- | --- |
| exact float32 | 0.922 | 0.922 | 0.922 | 0.942 | 15.3 | 16.7 |
| tiered IVF-RaBitQ + fp16 rerank | 0.922 | 0.922 | 0.922 | 0.942 | 54.8 | 115.6 |

### False matches by look-alike kind

| Method | deploy | quiet | surge |
| --- | --- | --- | --- |
| darius (fused, temporal) | 0.000 | 0.550 | 0.800 |
| darius single window | 0.000 | 0.575 | 0.840 |
| darius metrics only | 0.867 | 0.150 | 0.920 |
| darius logs only | 1.000 | 1.000 | 1.000 |
| darius, soft norm floor (25 / 3) | 0.987 | 0.075 | 0.840 |
| MASS (matrix profile) | 0.840 | 0.675 | 0.920 |
| Template-set Jaccard | 0.000 | 1.000 | 1.000 |
| MinHash LSH | 0.000 | 0.975 | 0.960 |
| DTW-kNN | 0.080 | 1.000 | 0.240 |

## Fusion weight sweep (exact, temporal)

| w_metrics | R@5 | MRR | Open-set AUROC | False match @tau |
| --- | --- | --- | --- | --- |
| 0.3 | 0.989 | 0.972 | 0.944 | 0.943 |
| 0.4 | 0.989 | 0.971 | 0.943 | 0.757 |
| 0.5 | 0.989 | 0.971 | 0.946 | 0.479 |
| 0.6 | 0.989 | 0.977 | 0.956 | 0.300 |
| 0.7 | 0.989 | 0.975 | 0.946 | 0.186 |
| 0.8 | 0.989 | 0.968 | 0.912 | 0.200 |
| 0.9 | 0.978 | 0.955 | 0.859 | 0.314 |

## Storage

|  | Segments | Windows | RAM B/window | Disk B/window |
| --- | --- | --- | --- | --- |
| Daily only (after seal) | 140 | 403110 | 64.5 | 835 |
| Tiered (week 1 merged + thinned) | 80 | 363407 | 64.3 | 835 |

Seal 19.9 s, weekly compaction 2.0 s. RAM counts what search needs resident: metric codes (32 B) + log codes (16 B) + float16 factors + time offsets + IVF order + centroids. Float16 vectors for rerank stay on disk and are memory-mapped.

## Fan-out latency (daily segments, single thread)

| Segments | Windows | Query windows | p50 ms | p99 ms |
| --- | --- | --- | --- | --- |
| 7 | 20151 | 1 | 5.9 | 7.3 |
| 7 | 20151 | 3 | 8.4 | 9.8 |
| 30 | 86373 | 1 | 25.4 | 29.6 |
| 30 | 86373 | 3 | 28.5 | 34.9 |
| 90 | 259137 | 1 | 75.3 | 85.9 |
| 90 | 259137 | 3 | 78.0 | 94.5 |
| 140 | 403110 | 1 | 117.7 | 126.7 |
| 140 | 403110 | 3 | 121.2 | 140.2 |

## Index ablation (metric vectors, all history windows, single thread)

| Index | Recall@10 vs exact | RAM B/vec | p50 ms | p99 ms | Build s | Note |
| --- | --- | --- | --- | --- | --- | --- |
| exact float32 (numpy) | 1.000 | 1024.0 | 8.02 | 9.20 | 0.0 |  |
| darius IVF256-RaBitQ nprobe32 + fp16 rerank100 | 0.920 | 40.7 | 15.44 | 18.57 | 2.2 | fp16 rerank vectors on disk (512 B/vec) |
| darius IVF256-RaBitQ nprobe32, no rerank | 0.525 | 40.7 | 15.39 | 18.56 | 1.8 |  |
| faiss IndexRaBitQ (flat) + fp16 rerank100 | 0.606 | 40.0 | 5.82 | 6.54 | 0.9 | fp16 rerank vectors on disk |
| faiss IndexIVFRaBitQ256 nprobe32 + fp16 rerank100 | 0.919 | 48.7 | 1.41 | 2.06 | 2.4 | fp16 rerank vectors on disk |
| faiss HNSW M16 float32 (ef64) | 0.735 | 1168.3 | 0.19 | 0.65 | 86.9 | graph alone ~144 B/vec on top of 1024 B of vectors |
| faiss HNSW M16 SQ8 (ef64) + fp16 rerank | 0.729 | 400.3 | 0.34 | 0.63 | 289.9 |  |

## Ingest throughput

| Stage | Rate |
| --- | --- |
| Batch metric featurization | 293,083 windows/s |
| Drain3 templating | 114,094 lines/s |
| Streaming engine (metrics + logs, one service) | 7,604 steps/s (~76,039 services in real time) |

