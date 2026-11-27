# darius replay benchmark v0.7: test

Each recording is streamed through the real engine in time order: watermark ingest, daily seal and compaction, the incident library, and the self-calibrated threshold all evolve as it plays. Faults are queried 240 s after they start and labelled 600 s after they end. Repeats and look-alikes come from the run where every fault type is labelled; new failures come from runs that hold one fault type out (never labelled) plus first occurrences. Background alerts are random times (8/day) where the service's newest window has peak |z| >= 3 and no fault is within an hour. Every variant gets its own self-calibrated threshold from the same calibration sample.

Latency below is measured inside the replays, with many replays running in parallel, so it is inflated; see scripts/latency_probe.py for latency measured alone.

Rank-only variants share the gate and tau of their gamma = 0 source; only the confidence that orders alerts (open-set AUROC) includes the novelty term.

## openrca-telecom

Baseline: shift.

51.0 days, 55 services, faults: CPU fault 19, network delay 13, db connection limit 7, network loss 7, db close 5.

Runs: 6 (holdouts: CPU fault, db close, db connection limit, network delay, network loss). Full run: 240 min wall, 1.7M samples, 0.0M log lines, 51 labels; queries skipped for missing data: {'repeat': 2}. Product query latency p50 397.5 ms, p99 1039.7 ms. Store at the end: 3184 MiB on disk (segments + z-series), 60 B RAM per stored window, 1530 library windows (2030 B each).

| Variant | Repeats | R@1 | R@3 | Repeats pass tau | Right match and pass | New failures pass | Open-set AUROC | Look-alikes pass | Background alerts pass |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| v0.6 default | 44 | 0.773 | 0.864 | 0.16 | 0.14 | 0.03 (n=66) | 0.834 | - (n=0) | 0.00 (n=26) |
| novelty in gate | 44 | 0.773 | 0.864 | 0.16 | 0.14 | 0.03 (n=66) | 0.831 | - (n=0) | 0.00 (n=26) |
| auto strictness | 44 | 0.773 | 0.864 | 0.16 | 0.14 | 0.03 (n=66) | 0.730 | - (n=0) | 0.00 (n=26) |
| gap edges out | 44 | 0.773 | 0.864 | 0.16 | 0.14 | 0.03 (n=66) | 0.835 | - (n=0) | 0.00 (n=26) |
| auto strictness + gap edges out | 44 | 0.773 | 0.864 | 0.16 | 0.14 | 0.03 (n=66) | 0.730 | - (n=0) | 0.00 (n=26) |
| DTW-kNN | 44 | 0.773 | 0.773 | - | - | - (n=-) | - | - (n=-) | - (n=-) |

Per fault type (v0.6 default):

| Fault type | Repeats | R@1 | Pass tau |
| --- | --- | --- | --- |
| CPU fault | 17 | 0.941 | 0.06 |
| db close | 3 | 0.333 | 0.33 |
| db connection limit | 6 | 0.833 | 0.17 |
| network delay | 12 | 0.750 | 0.25 |
| network loss | 6 | 0.500 | 0.17 |

Week by week (v0.6 default):

| Week | Repeats | Right match and pass | Background alerts pass | tau at week end | Calibration sample |
| --- | --- | --- | --- | --- | --- |
| 1 | 3 | 0.00 | - | -0.192 | anomalous unlabelled windows |
| 2 | 0 | - | 0.00 | -100.087 | anomalous unlabelled windows |
| 6 | 1 | 0.00 | 0.00 | -100.065 | anomalous unlabelled windows |
| 7 | 31 | 0.10 | 0.00 | -0.192 | anomalous unlabelled windows |
| 8 | 9 | 0.33 | 0.00 | -0.207 | anomalous unlabelled windows |

## openrca-telecom+traces

Baseline: shift.

51.0 days, 55 services, faults: CPU fault 19, network delay 13, db connection limit 7, network loss 7, db close 5.

Runs: 6 (holdouts: CPU fault, db close, db connection limit, network delay, network loss). Full run: 241 min wall, 1.7M samples, 0.0M log lines, 51 labels; queries skipped for missing data: {'repeat': 2}. Product query latency p50 378.3 ms, p99 1143.3 ms. Store at the end: 3191 MiB on disk (segments + z-series), 60 B RAM per stored window, 1530 library windows (2030 B each).

| Variant | Repeats | R@1 | R@3 | Repeats pass tau | Right match and pass | New failures pass | Open-set AUROC | Look-alikes pass | Background alerts pass |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| v0.6 default | 44 | 0.818 | 0.864 | 0.41 | 0.36 | 0.05 (n=66) | 0.852 | - (n=0) | 0.00 (n=26) |
| novelty in gate | 44 | 0.818 | 0.864 | 0.41 | 0.36 | 0.05 (n=66) | 0.852 | - (n=0) | 0.00 (n=26) |
| auto strictness | 44 | 0.818 | 0.864 | 0.41 | 0.36 | 0.05 (n=66) | 0.842 | - (n=0) | 0.00 (n=26) |
| gap edges out | 44 | 0.818 | 0.864 | 0.41 | 0.36 | 0.05 (n=66) | 0.854 | - (n=0) | 0.00 (n=26) |
| auto strictness + gap edges out | 44 | 0.818 | 0.864 | 0.41 | 0.36 | 0.05 (n=66) | 0.842 | - (n=0) | 0.00 (n=26) |
| DTW-kNN | 44 | 0.795 | 0.795 | - | - | - (n=-) | - | - (n=-) | - (n=-) |

Per fault type (v0.6 default):

| Fault type | Repeats | R@1 | Pass tau |
| --- | --- | --- | --- |
| CPU fault | 17 | 1.000 | 0.71 |
| db close | 3 | 0.333 | 0.33 |
| db connection limit | 6 | 1.000 | 0.00 |
| network delay | 12 | 0.750 | 0.25 |
| network loss | 6 | 0.500 | 0.33 |

Week by week (v0.6 default):

| Week | Repeats | Right match and pass | Background alerts pass | tau at week end | Calibration sample |
| --- | --- | --- | --- | --- | --- |
| 1 | 3 | 1.00 | - | -0.248 | anomalous unlabelled windows |
| 2 | 0 | - | 0.00 | -100.177 | anomalous unlabelled windows |
| 6 | 1 | 1.00 | 0.00 | -100.049 | anomalous unlabelled windows |
| 7 | 31 | 0.26 | 0.00 | -100.079 | anomalous unlabelled windows |
| 8 | 9 | 0.44 | 0.00 | -95.052 | anomalous unlabelled windows |
