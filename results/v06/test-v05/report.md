# darius replay benchmark v0.6: test split, baseline v05

Each recording is streamed through the real engine in time order: watermark ingest, daily seal and compaction, the incident library, and the self-calibrated threshold all evolve as it plays. Faults are queried 240 s after they start and labelled 600 s after they end. Repeats and look-alikes come from the run where every fault type is labelled; new failures come from runs that hold one fault type out (never labelled) plus first occurrences. Background alerts are random times (8/day) where the service's newest window has peak |z| >= 3 and no fault is within an hour. Every variant gets its own self-calibrated threshold from the same calibration sample.

Latency below is measured inside the replays, with many replays running in parallel, so it is inflated; see scripts/latency_probe.py for latency measured alone.

Rank-only variants share the gate and tau of their gamma = 0 source; only the confidence that orders alerts (open-set AUROC) includes the novelty term.

## gaia (queries on days 28-end)

Baseline: v05.

62.0 days, 10 services, faults: memory 1367, file moving 79, access denied 35, normal memory freed 29.

Runs: 4 (holdouts: access denied, file moving, memory). Full run: 131 min wall, 4.5M samples, 25.1M log lines, 1481 labels; queries skipped for missing data: {'new': 2, 'repeat': 223, 'lookalike': 5}. Product query latency p50 130.9 ms, p99 308.5 ms. Store at the end: 1115 MiB on disk (segments + z-series), 60 B RAM per stored window, 47697 library windows (2030 B each).

| Variant | Repeats | R@1 | R@3 | Repeats pass tau | Right match and pass | New failures pass | Open-set AUROC | Look-alikes pass | Background alerts pass |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| v0.6 default | 670 | 0.981 | 0.990 | 0.89 | 0.88 | 0.01 (n=670) | 0.995 | 0.25 (n=12) | 0.04 (n=112) |
| v0.5 default | 670 | 0.981 | 0.990 | 0.33 | 0.32 | 0.03 (n=670) | 0.987 | 0.00 (n=12) | 0.04 (n=112) |
| novelty off | 670 | 0.981 | 0.990 | 0.86 | 0.85 | 0.01 (n=670) | 0.994 | 0.17 (n=12) | 0.01 (n=112) |
| novelty for ranking only | 670 | 0.981 | 0.990 | 0.86 | 0.85 | 0.01 (n=670) | 0.987 | 0.17 (n=12) | 0.01 (n=112) |
| DTW-kNN | 670 | 0.967 | 0.967 | - | - | - (n=-) | - | - (n=-) | - (n=-) |

Per fault type (v0.6 default):

| Fault type | Repeats | R@1 | Pass tau |
| --- | --- | --- | --- |
| access denied | 16 | 0.438 | 0.75 |
| file moving | 33 | 0.909 | 0.82 |
| memory | 621 | 0.998 | 0.90 |

Week by week (v0.6 default):

| Week | Repeats | Right match and pass | Background alerts pass | tau at week end | Calibration sample |
| --- | --- | --- | --- | --- | --- |
| 5 | 126 | 0.89 | 0.00 | -0.003 | anomalous unlabelled windows |
| 6 | 143 | 0.92 | 0.00 | -0.000 | anomalous unlabelled windows |
| 7 | 134 | 0.93 | 0.04 | -0.004 | anomalous unlabelled windows |
| 8 | 129 | 0.88 | 0.09 | -0.001 | anomalous unlabelled windows |
| 9 | 138 | 0.79 | 0.10 | -0.001 | anomalous unlabelled windows |

## openrca-bank

Baseline: v05.

22.0 days, 14 services, faults: high CPU usage 33, network packet loss 32, network latency 27, high disk I/O read usage 19, high memory usage 10, JVM Out of Memory (OOM) Heap 7, high disk space usage 5, high JVM CPU load 3.

Runs: 8 (holdouts: high CPU usage, high disk I/O read usage, high disk space usage, high memory usage, JVM Out of Memory (OOM) Heap, network latency, network packet loss). Full run: 24 min wall, 1.2M samples, 3.7M log lines, 136 labels; queries skipped for missing data: none. Product query latency p50 90.8 ms, p99 298.5 ms. Store at the end: 542 MiB on disk (segments + z-series), 61 B RAM per stored window, 4080 library windows (2030 B each).

| Variant | Repeats | R@1 | R@3 | Repeats pass tau | Right match and pass | New failures pass | Open-set AUROC | Look-alikes pass | Background alerts pass |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| v0.6 default | 128 | 0.305 | 0.625 | 0.31 | 0.11 | 0.14 (n=180) | 0.635 | - (n=0) | 0.16 (n=57) |
| v0.5 default | 128 | 0.312 | 0.625 | 0.21 | 0.07 | 0.13 (n=180) | 0.616 | - (n=0) | 0.12 (n=57) |
| novelty off | 128 | 0.312 | 0.625 | 0.35 | 0.12 | 0.18 (n=180) | 0.625 | - (n=0) | 0.16 (n=57) |
| novelty for ranking only | 128 | 0.312 | 0.625 | 0.35 | 0.12 | 0.18 (n=180) | 0.616 | - (n=0) | 0.16 (n=57) |
| DTW-kNN | 128 | 0.297 | 0.297 | - | - | - (n=-) | - | - (n=-) | - (n=-) |

Per fault type (v0.6 default):

| Fault type | Repeats | R@1 | Pass tau |
| --- | --- | --- | --- |
| JVM Out of Memory (OOM) Heap | 6 | 0.000 | 0.33 |
| high CPU usage | 32 | 0.469 | 0.59 |
| high JVM CPU load | 2 | 0.000 | 0.00 |
| high disk I/O read usage | 18 | 0.278 | 0.61 |
| high disk space usage | 4 | 0.000 | 0.50 |
| high memory usage | 9 | 0.444 | 0.44 |
| network latency | 26 | 0.269 | 0.08 |
| network packet loss | 31 | 0.258 | 0.00 |

Week by week (v0.6 default):

| Week | Repeats | Right match and pass | Background alerts pass | tau at week end | Calibration sample |
| --- | --- | --- | --- | --- | --- |
| 1 | 72 | 0.11 | 0.21 | -0.014 | anomalous unlabelled windows |
| 2 | 13 | 0.08 | 0.00 | -0.015 | anomalous unlabelled windows |
| 3 | 24 | 0.12 | 0.11 | -0.109 | anomalous unlabelled windows |
| 4 | 19 | 0.11 | 0.50 | -99.997 | anomalous unlabelled windows |

## openrca-market-2

Baseline: v05.

2.0 days, 48 services, faults: container read I/O load 9, container network packet retransmission 8, container network packet corruption 7, container memory load 6, container CPU load 6, container packet loss 6, node CPU load 5, node disk space consumption 5, node disk write I/O consumption 5, container write I/O load 4, node disk read I/O consumption 4, container network latency 4, node memory consumption 4, container process termination 3, node CPU spike 2.

Runs: 14 (holdouts: container CPU load, container memory load, container network latency, container network packet corruption, container network packet retransmission, container packet loss, container read I/O load, container write I/O load, node CPU load, node disk read I/O consumption, node disk space consumption, node disk write I/O consumption, node memory consumption). Full run: 6 min wall, 0.8M samples, 2.4M log lines, 78 labels; queries skipped for missing data: none. Product query latency p50 67.4 ms, p99 437.4 ms. Store at the end: 159 MiB on disk (segments + z-series), 61 B RAM per stored window, 2342 library windows (2030 B each).

| Variant | Repeats | R@1 | R@3 | Repeats pass tau | Right match and pass | New failures pass | Open-set AUROC | Look-alikes pass | Background alerts pass |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| v0.6 default | 63 | 0.365 | 0.540 | 0.48 | 0.19 | 0.43 (n=242) | 0.632 | - (n=0) | 0.10 (n=10) |
| v0.5 default | 63 | 0.365 | 0.540 | 0.08 | 0.03 | 0.03 (n=242) | 0.691 | - (n=0) | 0.00 (n=10) |
| novelty off | 63 | 0.365 | 0.540 | 0.43 | 0.17 | 0.43 (n=242) | 0.626 | - (n=0) | 0.00 (n=10) |
| novelty for ranking only | 63 | 0.365 | 0.540 | 0.43 | 0.17 | 0.43 (n=242) | 0.691 | - (n=0) | 0.00 (n=10) |
| DTW-kNN | 63 | 0.365 | 0.365 | - | - | - (n=-) | - | - (n=-) | - (n=-) |

Per fault type (v0.6 default):

| Fault type | Repeats | R@1 | Pass tau |
| --- | --- | --- | --- |
| container CPU load | 5 | 0.800 | 0.80 |
| container memory load | 5 | 0.000 | 1.00 |
| container network latency | 3 | 0.333 | 0.33 |
| container network packet corruption | 6 | 0.167 | 0.33 |
| container network packet retransmission | 7 | 0.571 | 0.43 |
| container packet loss | 5 | 0.400 | 0.40 |
| container process termination | 2 | 0.000 | 0.50 |
| container read I/O load | 8 | 0.375 | 0.75 |
| container write I/O load | 3 | 0.667 | 1.00 |
| node CPU load | 4 | 0.500 | 0.25 |
| node CPU spike | 1 | 0.000 | 0.00 |
| node disk read I/O consumption | 3 | 0.333 | 0.00 |
| node disk space consumption | 4 | 0.250 | 0.25 |
| node disk write I/O consumption | 4 | 0.250 | 0.25 |
| node memory consumption | 3 | 0.333 | 0.00 |
