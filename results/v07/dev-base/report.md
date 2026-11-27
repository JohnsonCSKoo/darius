# darius replay benchmark v0.7: dev-base

Each recording is streamed through the real engine in time order: watermark ingest, daily seal and compaction, the incident library, and the self-calibrated threshold all evolve as it plays. Faults are queried 240 s after they start and labelled 600 s after they end. Repeats and look-alikes come from the run where every fault type is labelled; new failures come from runs that hold one fault type out (never labelled) plus first occurrences. Background alerts are random times (8/day) where the service's newest window has peak |z| >= 3 and no fault is within an hour. Every variant gets its own self-calibrated threshold from the same calibration sample.

Latency below is measured inside the replays, with many replays running in parallel, so it is inflated; see scripts/latency_probe.py for latency measured alone.

Rank-only variants share the gate and tau of their gamma = 0 source; only the confidence that orders alerts (open-set AUROC) includes the novelty term.

## gaia

Baseline: shift.

62.0 days, 10 services, faults: memory 1367, file moving 79, access denied 35, normal memory freed 29.

Runs: 4 (holdouts: access denied, file moving, memory). Full run: 194 min wall, 4.5M samples, 25.1M log lines, 1481 labels; queries skipped for missing data: {'new': 2, 'repeat': 223, 'lookalike': 5}. Product query latency p50 153.3 ms, p99 286.2 ms. Store at the end: 973 MiB on disk (segments + z-series), 60 B RAM per stored window, 47697 library windows (2030 B each).

| Variant | Repeats | R@1 | R@3 | Repeats pass tau | Right match and pass | New failures pass | Open-set AUROC | Look-alikes pass | Background alerts pass |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| v0.6 default | 1254 | 0.970 | 0.985 | 0.89 | 0.88 | 0.01 (n=1235) | 0.986 | 0.12 (n=24) | 0.06 (n=151) |
| novelty in gate | 1254 | 0.970 | 0.985 | 0.61 | 0.61 | 0.02 (n=1235) | 0.972 | 0.00 (n=24) | 0.05 (n=151) |
| auto strictness | 1254 | 0.970 | 0.985 | 0.88 | 0.87 | 0.01 (n=1235) | 0.989 | 0.12 (n=24) | 0.06 (n=151) |
| gap edges out | 1254 | 0.970 | 0.985 | 0.88 | 0.88 | 0.01 (n=1235) | 0.986 | 0.12 (n=24) | 0.05 (n=151) |
| auto strictness + gap edges out | 1254 | 0.970 | 0.985 | 0.88 | 0.87 | 0.01 (n=1235) | 0.989 | 0.12 (n=24) | 0.05 (n=151) |
| DTW-kNN | 1254 | 0.963 | 0.963 | - | - | - (n=-) | - | - (n=-) | - (n=-) |

Per fault type (v0.6 default):

| Fault type | Repeats | R@1 | Pass tau |
| --- | --- | --- | --- |
| access denied | 28 | 0.536 | 0.43 |
| file moving | 66 | 0.727 | 0.50 |
| memory | 1160 | 0.995 | 0.92 |

Week by week (v0.6 default):

| Week | Repeats | Right match and pass | Background alerts pass | tau at week end | Calibration sample |
| --- | --- | --- | --- | --- | --- |
| 1 | 96 | 0.73 | 0.08 | -0.001 | anomalous unlabelled windows |
| 2 | 173 | 0.82 | 0.09 | -0.002 | anomalous unlabelled windows |
| 3 | 134 | 0.85 | 0.06 | -0.000 | anomalous unlabelled windows |
| 4 | 181 | 0.85 | 0.00 | -0.003 | anomalous unlabelled windows |
| 5 | 126 | 0.90 | 0.06 | -0.001 | anomalous unlabelled windows |
| 6 | 143 | 0.92 | 0.00 | 0.004 | anomalous unlabelled windows |
| 7 | 134 | 0.93 | 0.00 | -0.008 | anomalous unlabelled windows |
| 8 | 129 | 0.95 | 0.07 | -0.007 | anomalous unlabelled windows |
| 9 | 138 | 0.94 | 0.20 | -0.010 | anomalous unlabelled windows |

## openrca-bank

Baseline: shift.

22.0 days, 14 services, faults: high CPU usage 33, network packet loss 32, network latency 27, high disk I/O read usage 19, high memory usage 10, JVM Out of Memory (OOM) Heap 7, high disk space usage 5, high JVM CPU load 3.

Runs: 8 (holdouts: high CPU usage, high disk I/O read usage, high disk space usage, high memory usage, JVM Out of Memory (OOM) Heap, network latency, network packet loss). Full run: 26 min wall, 1.2M samples, 3.7M log lines, 136 labels; queries skipped for missing data: none. Product query latency p50 61.9 ms, p99 272.6 ms. Store at the end: 521 MiB on disk (segments + z-series), 61 B RAM per stored window, 4080 library windows (2030 B each).

| Variant | Repeats | R@1 | R@3 | Repeats pass tau | Right match and pass | New failures pass | Open-set AUROC | Look-alikes pass | Background alerts pass |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| v0.6 default | 128 | 0.312 | 0.602 | 0.31 | 0.14 | 0.17 (n=180) | 0.624 | - (n=0) | 0.10 (n=48) |
| novelty in gate | 128 | 0.312 | 0.602 | 0.23 | 0.11 | 0.14 (n=180) | 0.611 | - (n=0) | 0.12 (n=48) |
| auto strictness | 128 | 0.312 | 0.602 | 0.23 | 0.11 | 0.14 (n=180) | 0.611 | - (n=0) | 0.12 (n=48) |
| gap edges out | 128 | 0.312 | 0.602 | 0.31 | 0.14 | 0.17 (n=180) | 0.624 | - (n=0) | 0.10 (n=48) |
| auto strictness + gap edges out | 128 | 0.312 | 0.602 | 0.23 | 0.11 | 0.14 (n=180) | 0.611 | - (n=0) | 0.12 (n=48) |
| DTW-kNN | 128 | 0.297 | 0.297 | - | - | - (n=-) | - | - (n=-) | - (n=-) |

Per fault type (v0.6 default):

| Fault type | Repeats | R@1 | Pass tau |
| --- | --- | --- | --- |
| JVM Out of Memory (OOM) Heap | 6 | 0.167 | 0.33 |
| high CPU usage | 32 | 0.594 | 0.50 |
| high JVM CPU load | 2 | 0.000 | 0.00 |
| high disk I/O read usage | 18 | 0.278 | 0.61 |
| high disk space usage | 4 | 0.250 | 0.25 |
| high memory usage | 9 | 0.444 | 0.33 |
| network latency | 26 | 0.154 | 0.12 |
| network packet loss | 31 | 0.194 | 0.13 |

Week by week (v0.6 default):

| Week | Repeats | Right match and pass | Background alerts pass | tau at week end | Calibration sample |
| --- | --- | --- | --- | --- | --- |
| 1 | 72 | 0.18 | 0.08 | -0.065 | anomalous unlabelled windows |
| 2 | 13 | 0.15 | 0.17 | -0.015 | anomalous unlabelled windows |
| 3 | 24 | 0.04 | 0.00 | -0.027 | anomalous unlabelled windows |
| 4 | 19 | 0.11 | 1.00 | -0.139 | anomalous unlabelled windows |

## openrca-market-1

Baseline: shift.

2.0 days, 48 services, faults: container read I/O load 8, container memory load 7, container CPU load 7, container network packet corruption 6, node memory consumption 5, node disk read I/O consumption 5, node disk write I/O consumption 5, container network packet retransmission 5, node disk space consumption 5, container network latency 4, node CPU load 4, container process termination 4, node CPU spike 2, container packet loss 2, container write I/O load 1.

Runs: 13 (holdouts: container CPU load, container memory load, container network latency, container network packet corruption, container network packet retransmission, container process termination, container read I/O load, node CPU load, node disk read I/O consumption, node disk space consumption, node disk write I/O consumption, node memory consumption). Full run: 6 min wall, 0.8M samples, 2.2M log lines, 69 labels; queries skipped for missing data: none. Product query latency p50 55.1 ms, p99 423.0 ms. Store at the end: 159 MiB on disk (segments + z-series), 61 B RAM per stored window, 2071 library windows (2030 B each).

| Variant | Repeats | R@1 | R@3 | Repeats pass tau | Right match and pass | New failures pass | Open-set AUROC | Look-alikes pass | Background alerts pass |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| v0.6 default | 53 | 0.472 | 0.717 | 0.64 | 0.32 | 0.46 (n=245) | 0.714 | - (n=0) | 0.33 (n=9) |
| novelty in gate | 53 | 0.472 | 0.717 | 0.17 | 0.15 | 0.06 (n=245) | 0.715 | - (n=0) | 0.11 (n=9) |
| auto strictness | 53 | 0.472 | 0.717 | 0.17 | 0.15 | 0.06 (n=245) | 0.715 | - (n=0) | 0.11 (n=9) |
| gap edges out | 53 | 0.472 | 0.717 | 0.64 | 0.32 | 0.46 (n=245) | 0.714 | - (n=0) | 0.33 (n=9) |
| auto strictness + gap edges out | 53 | 0.472 | 0.717 | 0.17 | 0.15 | 0.06 (n=245) | 0.715 | - (n=0) | 0.11 (n=9) |
| DTW-kNN | 53 | 0.472 | 0.472 | - | - | - (n=-) | - | - (n=-) | - (n=-) |

Per fault type (v0.6 default):

| Fault type | Repeats | R@1 | Pass tau |
| --- | --- | --- | --- |
| container CPU load | 6 | 0.833 | 0.33 |
| container memory load | 6 | 0.333 | 0.83 |
| container network latency | 2 | 0.000 | 0.00 |
| container network packet corruption | 5 | 0.200 | 0.40 |
| container network packet retransmission | 4 | 0.500 | 1.00 |
| container packet loss | 1 | 0.000 | 0.00 |
| container process termination | 3 | 0.667 | 1.00 |
| container read I/O load | 7 | 0.857 | 0.86 |
| node CPU load | 2 | 0.500 | 0.00 |
| node CPU spike | 1 | 0.000 | 1.00 |
| node disk read I/O consumption | 4 | 0.500 | 0.50 |
| node disk space consumption | 4 | 0.750 | 0.75 |
| node disk write I/O consumption | 4 | 0.250 | 0.75 |
| node memory consumption | 4 | 0.000 | 0.75 |

## openrca-market-2

Baseline: shift.

2.0 days, 48 services, faults: container read I/O load 9, container network packet retransmission 8, container network packet corruption 7, container memory load 6, container CPU load 6, container packet loss 6, node CPU load 5, node disk space consumption 5, node disk write I/O consumption 5, container write I/O load 4, node disk read I/O consumption 4, container network latency 4, node memory consumption 4, container process termination 3, node CPU spike 2.

Runs: 14 (holdouts: container CPU load, container memory load, container network latency, container network packet corruption, container network packet retransmission, container packet loss, container read I/O load, container write I/O load, node CPU load, node disk read I/O consumption, node disk space consumption, node disk write I/O consumption, node memory consumption). Full run: 6 min wall, 0.8M samples, 2.4M log lines, 78 labels; queries skipped for missing data: none. Product query latency p50 49.8 ms, p99 556.1 ms. Store at the end: 159 MiB on disk (segments + z-series), 61 B RAM per stored window, 2342 library windows (2030 B each).

| Variant | Repeats | R@1 | R@3 | Repeats pass tau | Right match and pass | New failures pass | Open-set AUROC | Look-alikes pass | Background alerts pass |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| v0.6 default | 63 | 0.381 | 0.603 | 0.48 | 0.24 | 0.43 (n=242) | 0.636 | - (n=0) | 0.00 (n=8) |
| novelty in gate | 63 | 0.381 | 0.603 | 0.17 | 0.06 | 0.04 (n=242) | 0.705 | - (n=0) | 0.00 (n=8) |
| auto strictness | 63 | 0.381 | 0.603 | 0.17 | 0.06 | 0.04 (n=242) | 0.705 | - (n=0) | 0.00 (n=8) |
| gap edges out | 63 | 0.381 | 0.603 | 0.48 | 0.24 | 0.43 (n=242) | 0.636 | - (n=0) | 0.00 (n=8) |
| auto strictness + gap edges out | 63 | 0.381 | 0.603 | 0.17 | 0.06 | 0.04 (n=242) | 0.705 | - (n=0) | 0.00 (n=8) |
| DTW-kNN | 63 | 0.397 | 0.397 | - | - | - (n=-) | - | - (n=-) | - (n=-) |

Per fault type (v0.6 default):

| Fault type | Repeats | R@1 | Pass tau |
| --- | --- | --- | --- |
| container CPU load | 5 | 0.600 | 0.80 |
| container memory load | 5 | 0.200 | 1.00 |
| container network latency | 3 | 0.333 | 0.33 |
| container network packet corruption | 6 | 0.167 | 0.33 |
| container network packet retransmission | 7 | 0.571 | 0.43 |
| container packet loss | 5 | 0.200 | 0.00 |
| container process termination | 2 | 0.000 | 0.50 |
| container read I/O load | 8 | 0.375 | 0.75 |
| container write I/O load | 3 | 0.667 | 1.00 |
| node CPU load | 4 | 0.500 | 0.25 |
| node CPU spike | 1 | 0.000 | 0.00 |
| node disk read I/O consumption | 3 | 0.333 | 0.00 |
| node disk space consumption | 4 | 0.250 | 0.25 |
| node disk write I/O consumption | 4 | 0.500 | 0.50 |
| node memory consumption | 3 | 0.667 | 0.33 |
