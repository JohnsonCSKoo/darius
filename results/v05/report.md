# darius replay benchmark (v0.5)

Each recording is streamed through the real engine in time order: watermark ingest, daily seal and compaction, the incident library, and the self-calibrated threshold all evolve as it plays. Faults are queried 240 s after they start and labelled 600 s after they end. Repeats and look-alikes come from the run where every fault type is labelled; new failures come from runs that hold one fault type out (never labelled) plus first occurrences. Background alerts are random times (8/day) where the service's newest window has peak |z| >= 3 and no fault is within an hour. Every variant gets its own self-calibrated threshold from the same calibration sample.

Latency below is measured inside the replays, with many replays running in parallel, so it is inflated. Measured alone (scripts/latency_probe.py, latency.json next to this report), queries on the full stores take p50 139 ms / p99 165 ms on GAIA (1.29 M windows) and p50 32 ms / p99 50 ms on Bank (0.63 M windows).

## gaia

62.0 days, 10 services, faults: memory 1367, file moving 79, access denied 35, normal memory freed 29.

Runs: 4 (holdouts: access denied, file moving, memory). Full run: 332 min wall, 4.5M samples, 25.1M log lines, 1481 labels; queries skipped for missing data: {'new': 1, 'repeat': 8, 'lookalike': 1}. Product query latency p50 302.8 ms, p99 702.9 ms. Store at the end: 1113 MiB on disk (segments + z-series), 60 B RAM per stored window, 47697 library windows (2030 B each).

| Variant | Repeats | R@1 | R@3 | Repeats pass tau | Right match and pass | New failures pass | Open-set AUROC | Look-alikes pass | Background alerts pass |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| v0.4 default | 1469 | 0.961 | 0.977 | 0.33 | 0.32 | 0.17 (n=1450) | 0.868 | 0.18 (n=28) | 0.03 (n=224) |
| v0.4 without novelty term | 1469 | 0.961 | 0.977 | 0.81 | 0.79 | 0.13 (n=1450) | 0.960 | 0.32 (n=28) | 0.02 (n=224) |
| v0.3 default | 1469 | 0.969 | 0.982 | 0.80 | 0.79 | 0.17 (n=1450) | 0.956 | 0.32 (n=28) | 0.01 (n=224) |
| v0.2 scoring | 1469 | 0.970 | 0.981 | 0.79 | 0.77 | 0.10 (n=1450) | 0.963 | 0.29 (n=28) | 0.04 (n=224) |
| DTW-kNN | 1469 | 0.951 | 0.951 | - | - | - (n=-) | - | - (n=-) | - (n=-) |

Per fault type (v0.4 default):

| Fault type | Repeats | R@1 | Pass tau |
| --- | --- | --- | --- |
| access denied | 34 | 0.441 | 0.41 |
| file moving | 78 | 0.654 | 0.17 |
| memory | 1357 | 0.991 | 0.34 |

Week by week (v0.4 default):

| Week | Repeats | Right match and pass | Background alerts pass | tau at week end | Calibration sample |
| --- | --- | --- | --- | --- | --- |
| 1 | 147 | 0.37 | 0.03 | -0.175 | anomalous unlabelled windows |
| 2 | 176 | 0.01 | 0.00 | -0.159 | anomalous unlabelled windows |
| 3 | 148 | 0.17 | 0.07 | -0.234 | anomalous unlabelled windows |
| 4 | 172 | 0.15 | 0.00 | -0.226 | anomalous unlabelled windows |
| 5 | 182 | 0.34 | 0.00 | -0.280 | anomalous unlabelled windows |
| 6 | 172 | 0.50 | 0.00 | -0.266 | anomalous unlabelled windows |
| 7 | 145 | 0.41 | 0.00 | -0.252 | anomalous unlabelled windows |
| 8 | 194 | 0.57 | 0.05 | -0.203 | anomalous unlabelled windows |
| 9 | 133 | 0.35 | 0.14 | -0.293 | anomalous unlabelled windows |

## openrca-bank

22.0 days, 14 services, faults: high CPU usage 33, network packet loss 32, network latency 27, high disk I/O read usage 19, high memory usage 10, JVM Out of Memory (OOM) Heap 7, high disk space usage 5, high JVM CPU load 3.

Runs: 8 (holdouts: high CPU usage, high disk I/O read usage, high disk space usage, high memory usage, JVM Out of Memory (OOM) Heap, network latency, network packet loss). Full run: 93 min wall, 1.2M samples, 3.7M log lines, 136 labels; queries skipped for missing data: none. Product query latency p50 280.0 ms, p99 778.7 ms. Store at the end: 541 MiB on disk (segments + z-series), 61 B RAM per stored window, 4080 library windows (2030 B each).

| Variant | Repeats | R@1 | R@3 | Repeats pass tau | Right match and pass | New failures pass | Open-set AUROC | Look-alikes pass | Background alerts pass |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| v0.4 default | 128 | 0.312 | 0.625 | 0.21 | 0.07 | 0.13 (n=180) | 0.616 | - (n=0) | 0.12 (n=57) |
| v0.4 without novelty term | 128 | 0.312 | 0.625 | 0.35 | 0.12 | 0.18 (n=180) | 0.625 | - (n=0) | 0.16 (n=57) |
| v0.3 default | 128 | 0.312 | 0.617 | 0.33 | 0.12 | 0.18 (n=180) | 0.616 | - (n=0) | 0.12 (n=57) |
| v0.2 scoring | 128 | 0.320 | 0.594 | 0.15 | 0.05 | 0.21 (n=180) | 0.551 | - (n=0) | 0.05 (n=57) |
| DTW-kNN | 128 | 0.297 | 0.297 | - | - | - (n=-) | - | - (n=-) | - (n=-) |

Per fault type (v0.4 default):

| Fault type | Repeats | R@1 | Pass tau |
| --- | --- | --- | --- |
| JVM Out of Memory (OOM) Heap | 6 | 0.000 | 0.00 |
| high CPU usage | 32 | 0.500 | 0.44 |
| high JVM CPU load | 2 | 0.000 | 0.00 |
| high disk I/O read usage | 18 | 0.278 | 0.44 |
| high disk space usage | 4 | 0.000 | 0.25 |
| high memory usage | 9 | 0.444 | 0.33 |
| network latency | 26 | 0.269 | 0.04 |
| network packet loss | 31 | 0.258 | 0.00 |

Week by week (v0.4 default):

| Week | Repeats | Right match and pass | Background alerts pass | tau at week end | Calibration sample |
| --- | --- | --- | --- | --- | --- |
| 1 | 72 | 0.07 | 0.14 | -0.865 | anomalous unlabelled windows |
| 2 | 13 | 0.08 | 0.00 | -0.723 | anomalous unlabelled windows |
| 3 | 26 | 0.08 | 0.11 | -1.215 | anomalous unlabelled windows |
| 4 | 17 | 0.06 | 0.50 | -100.052 | anomalous unlabelled windows |

## openrca-market-1

2.0 days, 48 services, faults: container read I/O load 8, container memory load 7, container CPU load 7, container network packet corruption 6, node memory consumption 5, node disk read I/O consumption 5, node disk write I/O consumption 5, container network packet retransmission 5, node disk space consumption 5, container network latency 4, node CPU load 4, container process termination 4, node CPU spike 2, container packet loss 2, container write I/O load 1.

Runs: 13 (holdouts: container CPU load, container memory load, container network latency, container network packet corruption, container network packet retransmission, container process termination, container read I/O load, node CPU load, node disk read I/O consumption, node disk space consumption, node disk write I/O consumption, node memory consumption). Full run: 22 min wall, 0.8M samples, 2.2M log lines, 69 labels; queries skipped for missing data: none. Product query latency p50 179.5 ms, p99 1581.7 ms. Store at the end: 159 MiB on disk (segments + z-series), 61 B RAM per stored window, 2071 library windows (2030 B each).

| Variant | Repeats | R@1 | R@3 | Repeats pass tau | Right match and pass | New failures pass | Open-set AUROC | Look-alikes pass | Background alerts pass |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| v0.4 default | 53 | 0.396 | 0.698 | 0.15 | 0.09 | 0.02 (n=245) | 0.725 | - (n=0) | 0.18 (n=11) |
| v0.4 without novelty term | 53 | 0.396 | 0.698 | 0.60 | 0.25 | 0.46 (n=245) | 0.708 | - (n=0) | 0.18 (n=11) |
| v0.3 default | 53 | 0.283 | 0.604 | 0.62 | 0.23 | 0.41 (n=245) | 0.722 | - (n=0) | 0.09 (n=11) |
| v0.2 scoring | 53 | 0.283 | 0.623 | 0.74 | 0.23 | 0.93 (n=245) | 0.742 | - (n=0) | 0.27 (n=11) |
| DTW-kNN | 53 | 0.396 | 0.396 | - | - | - (n=-) | - | - (n=-) | - (n=-) |

Per fault type (v0.4 default):

| Fault type | Repeats | R@1 | Pass tau |
| --- | --- | --- | --- |
| container CPU load | 6 | 0.667 | 0.17 |
| container memory load | 6 | 0.167 | 0.17 |
| container network latency | 2 | 0.000 | 0.00 |
| container network packet corruption | 5 | 0.400 | 0.00 |
| container network packet retransmission | 4 | 0.000 | 0.00 |
| container packet loss | 1 | 0.000 | 0.00 |
| container process termination | 3 | 0.667 | 0.00 |
| container read I/O load | 7 | 0.571 | 0.57 |
| node CPU load | 2 | 0.500 | 0.00 |
| node CPU spike | 1 | 0.000 | 0.00 |
| node disk read I/O consumption | 4 | 0.500 | 0.00 |
| node disk space consumption | 4 | 0.750 | 0.50 |
| node disk write I/O consumption | 4 | 0.500 | 0.00 |
| node memory consumption | 4 | 0.000 | 0.00 |

## openrca-market-2

2.0 days, 48 services, faults: container read I/O load 9, container network packet retransmission 8, container network packet corruption 7, container memory load 6, container CPU load 6, container packet loss 6, node CPU load 5, node disk space consumption 5, node disk write I/O consumption 5, container write I/O load 4, node disk read I/O consumption 4, container network latency 4, node memory consumption 4, container process termination 3, node CPU spike 2.

Runs: 14 (holdouts: container CPU load, container memory load, container network latency, container network packet corruption, container network packet retransmission, container packet loss, container read I/O load, container write I/O load, node CPU load, node disk read I/O consumption, node disk space consumption, node disk write I/O consumption, node memory consumption). Full run: 22 min wall, 0.8M samples, 2.4M log lines, 78 labels; queries skipped for missing data: none. Product query latency p50 187.3 ms, p99 1113.7 ms. Store at the end: 159 MiB on disk (segments + z-series), 61 B RAM per stored window, 2342 library windows (2030 B each).

| Variant | Repeats | R@1 | R@3 | Repeats pass tau | Right match and pass | New failures pass | Open-set AUROC | Look-alikes pass | Background alerts pass |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| v0.4 default | 63 | 0.365 | 0.540 | 0.08 | 0.03 | 0.03 (n=242) | 0.691 | - (n=0) | 0.00 (n=10) |
| v0.4 without novelty term | 63 | 0.365 | 0.540 | 0.43 | 0.17 | 0.43 (n=242) | 0.626 | - (n=0) | 0.00 (n=10) |
| v0.3 default | 63 | 0.206 | 0.444 | 0.48 | 0.13 | 0.40 (n=242) | 0.638 | - (n=0) | 0.00 (n=10) |
| v0.2 scoring | 63 | 0.222 | 0.444 | 0.68 | 0.19 | 0.85 (n=242) | 0.621 | - (n=0) | 0.50 (n=10) |
| DTW-kNN | 63 | 0.365 | 0.365 | - | - | - (n=-) | - | - (n=-) | - (n=-) |

Per fault type (v0.4 default):

| Fault type | Repeats | R@1 | Pass tau |
| --- | --- | --- | --- |
| container CPU load | 5 | 0.800 | 0.00 |
| container memory load | 5 | 0.000 | 0.00 |
| container network latency | 3 | 0.333 | 0.00 |
| container network packet corruption | 6 | 0.167 | 0.00 |
| container network packet retransmission | 7 | 0.571 | 0.00 |
| container packet loss | 5 | 0.400 | 0.20 |
| container process termination | 2 | 0.000 | 0.00 |
| container read I/O load | 8 | 0.375 | 0.25 |
| container write I/O load | 3 | 0.667 | 0.67 |
| node CPU load | 4 | 0.500 | 0.00 |
| node CPU spike | 1 | 0.000 | 0.00 |
| node disk read I/O consumption | 3 | 0.333 | 0.00 |
| node disk space consumption | 4 | 0.250 | 0.00 |
| node disk write I/O consumption | 4 | 0.250 | 0.00 |
| node memory consumption | 3 | 0.333 | 0.00 |
