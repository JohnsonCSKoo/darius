# darius replay benchmark v0.9: dev-traces

Each recording is streamed through the real engine in time order: watermark ingest, daily seal and compaction, the incident library, and the self-calibrated threshold all evolve as it plays. Faults are queried 240 s after they start and labelled 600 s after they end. Repeats and look-alikes come from the run where every fault type is labelled; new failures come from runs that hold one fault type out (never labelled) plus first occurrences. Background alerts are random times (8/day) where the service's newest window has peak |z| >= 3 and no fault is within an hour. Every variant gets its own self-calibrated threshold from the same calibration sample.

Latency below is measured inside the replays, with many replays running in parallel, so it is inflated; see scripts/latency_probe.py for latency measured alone.

Rank-only variants share the gate and tau of their gamma = 0 source; only the confidence that orders alerts (open-set AUROC) includes the novelty term.

## openrca-bank+traces

Baseline: shift.

22.0 days, 14 services, faults: high CPU usage 33, network packet loss 32, network latency 27, high disk I/O read usage 19, high memory usage 10, JVM Out of Memory (OOM) Heap 7, high disk space usage 5, high JVM CPU load 3.

Runs: 8 (holdouts: high CPU usage, high disk I/O read usage, high disk space usage, high memory usage, JVM Out of Memory (OOM) Heap, network latency, network packet loss). Full run: 43 min wall, 1.2M samples, 3.7M log lines, 136 labels; queries skipped for missing data: none. Product query latency p50 62.7 ms, p99 460.2 ms. Store at the end: 534 MiB on disk (segments + z-series), 61 B RAM per stored window, 4080 library windows (2030 B each).

| Variant | Repeats | R@1 | R@3 | Repeats pass tau | Right match and pass | New failures pass | Open-set AUROC | Look-alikes pass | Background alerts pass |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| v0.8 default | 128 | 0.289 | 0.555 | 0.27 | 0.14 | 0.11 (n=180) | 0.618 | - (n=0) | 0.08 (n=51) |
| background own service | 128 | 0.289 | 0.555 | 0.27 | 0.15 | 0.13 (n=180) | 0.599 | - (n=0) | 0.08 (n=51) |
| DTW on live roles | 128 | 0.289 | 0.570 | 0.26 | 0.13 | 0.12 (n=180) | 0.589 | - (n=0) | 0.14 (n=51) |
| background own + DTW live | 128 | 0.289 | 0.570 | 0.24 | 0.13 | 0.17 (n=180) | 0.575 | - (n=0) | 0.14 (n=51) |
| veto own service | 128 | 0.289 | 0.555 | 0.16 | 0.09 | 0.10 (n=180) | 0.602 | - (n=0) | 0.06 (n=51) |
| veto margin by live roles | 128 | 0.289 | 0.555 | 0.16 | 0.12 | 0.06 (n=180) | 0.631 | - (n=0) | 0.10 (n=51) |
| background own + veto own | 128 | 0.289 | 0.555 | 0.08 | 0.05 | 0.07 (n=180) | 0.570 | - (n=0) | 0.06 (n=51) |
| DTW live + veto margin | 128 | 0.289 | 0.570 | 0.13 | 0.09 | 0.12 (n=180) | 0.586 | - (n=0) | 0.08 (n=51) |
| DTW-kNN | 128 | 0.312 | 0.312 | - | - | - (n=-) | - | - (n=-) | - (n=-) |

Per fault type (v0.8 default):

| Fault type | Repeats | R@1 | Pass tau |
| --- | --- | --- | --- |
| JVM Out of Memory (OOM) Heap | 6 | 0.167 | 0.17 |
| high CPU usage | 32 | 0.594 | 0.47 |
| high JVM CPU load | 2 | 0.000 | 0.00 |
| high disk I/O read usage | 18 | 0.000 | 0.50 |
| high disk space usage | 4 | 0.250 | 0.00 |
| high memory usage | 9 | 0.444 | 0.22 |
| network latency | 26 | 0.231 | 0.08 |
| network packet loss | 31 | 0.194 | 0.19 |

Week by week (v0.8 default):

| Week | Repeats | Right match and pass | Background alerts pass | tau at week end | Calibration sample |
| --- | --- | --- | --- | --- | --- |
| 1 | 72 | 0.18 | 0.04 | -1.173 | anomalous unlabelled windows |
| 2 | 13 | 0.00 | 0.14 | -1.165 | anomalous unlabelled windows |
| 3 | 24 | 0.08 | 0.00 | -1.031 | anomalous unlabelled windows |
| 4 | 19 | 0.16 | 1.00 | -1.118 | anomalous unlabelled windows |

## openrca-market-1+traces

Baseline: shift.

2.0 days, 48 services, faults: container read I/O load 8, container memory load 7, container CPU load 7, container network packet corruption 6, node memory consumption 5, node disk read I/O consumption 5, node disk write I/O consumption 5, container network packet retransmission 5, node disk space consumption 5, container network latency 4, node CPU load 4, container process termination 4, node CPU spike 2, container packet loss 2, container write I/O load 1.

Runs: 13 (holdouts: container CPU load, container memory load, container network latency, container network packet corruption, container network packet retransmission, container process termination, container read I/O load, node CPU load, node disk read I/O consumption, node disk space consumption, node disk write I/O consumption, node memory consumption). Full run: 7 min wall, 0.8M samples, 2.2M log lines, 69 labels; queries skipped for missing data: none. Product query latency p50 31.9 ms, p99 569.2 ms. Store at the end: 159 MiB on disk (segments + z-series), 61 B RAM per stored window, 2071 library windows (2030 B each).

| Variant | Repeats | R@1 | R@3 | Repeats pass tau | Right match and pass | New failures pass | Open-set AUROC | Look-alikes pass | Background alerts pass |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| v0.8 default | 53 | 0.358 | 0.679 | 0.19 | 0.11 | 0.07 (n=245) | 0.723 | - (n=0) | 0.15 (n=13) |
| background own service | 53 | 0.358 | 0.679 | 0.30 | 0.13 | 0.09 (n=245) | 0.694 | - (n=0) | 0.23 (n=13) |
| DTW on live roles | 53 | 0.377 | 0.679 | 0.23 | 0.11 | 0.07 (n=245) | 0.745 | - (n=0) | 0.08 (n=13) |
| background own + DTW live | 53 | 0.377 | 0.679 | 0.28 | 0.13 | 0.09 (n=245) | 0.714 | - (n=0) | 0.23 (n=13) |
| veto own service | 53 | 0.358 | 0.679 | 0.25 | 0.17 | 0.07 (n=245) | 0.733 | - (n=0) | 0.08 (n=13) |
| veto margin by live roles | 53 | 0.358 | 0.679 | 0.21 | 0.13 | 0.07 (n=245) | 0.733 | - (n=0) | 0.08 (n=13) |
| background own + veto own | 53 | 0.358 | 0.679 | 0.25 | 0.15 | 0.04 (n=245) | 0.673 | - (n=0) | 0.08 (n=13) |
| DTW live + veto margin | 53 | 0.377 | 0.679 | 0.25 | 0.13 | 0.07 (n=245) | 0.762 | - (n=0) | 0.08 (n=13) |
| DTW-kNN | 53 | 0.358 | 0.358 | - | - | - (n=-) | - | - (n=-) | - (n=-) |

Per fault type (v0.8 default):

| Fault type | Repeats | R@1 | Pass tau |
| --- | --- | --- | --- |
| container CPU load | 6 | 0.667 | 0.17 |
| container memory load | 6 | 0.000 | 0.17 |
| container network latency | 2 | 1.000 | 0.50 |
| container network packet corruption | 5 | 0.200 | 0.00 |
| container network packet retransmission | 4 | 0.000 | 0.00 |
| container packet loss | 1 | 0.000 | 0.00 |
| container process termination | 3 | 0.333 | 0.00 |
| container read I/O load | 7 | 0.571 | 0.57 |
| node CPU load | 2 | 0.500 | 0.00 |
| node CPU spike | 1 | 0.000 | 0.00 |
| node disk read I/O consumption | 4 | 0.500 | 0.00 |
| node disk space consumption | 4 | 0.750 | 0.75 |
| node disk write I/O consumption | 4 | 0.250 | 0.00 |
| node memory consumption | 4 | 0.000 | 0.00 |

## openrca-market-2+traces

Baseline: shift.

2.0 days, 48 services, faults: container read I/O load 9, container network packet retransmission 8, container network packet corruption 7, container memory load 6, container CPU load 6, container packet loss 6, node CPU load 5, node disk space consumption 5, node disk write I/O consumption 5, container write I/O load 4, node disk read I/O consumption 4, container network latency 4, node memory consumption 4, container process termination 3, node CPU spike 2.

Runs: 14 (holdouts: container CPU load, container memory load, container network latency, container network packet corruption, container network packet retransmission, container packet loss, container read I/O load, container write I/O load, node CPU load, node disk read I/O consumption, node disk space consumption, node disk write I/O consumption, node memory consumption). Full run: 7 min wall, 0.8M samples, 2.4M log lines, 78 labels; queries skipped for missing data: none. Product query latency p50 33.4 ms, p99 268.1 ms. Store at the end: 159 MiB on disk (segments + z-series), 61 B RAM per stored window, 2342 library windows (2030 B each).

| Variant | Repeats | R@1 | R@3 | Repeats pass tau | Right match and pass | New failures pass | Open-set AUROC | Look-alikes pass | Background alerts pass |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| v0.8 default | 63 | 0.413 | 0.667 | 0.16 | 0.05 | 0.04 (n=242) | 0.697 | - (n=0) | 0.00 (n=12) |
| background own service | 63 | 0.413 | 0.667 | 0.22 | 0.08 | 0.04 (n=242) | 0.667 | - (n=0) | 0.00 (n=12) |
| DTW on live roles | 63 | 0.413 | 0.683 | 0.25 | 0.08 | 0.03 (n=242) | 0.697 | - (n=0) | 0.00 (n=12) |
| background own + DTW live | 63 | 0.413 | 0.683 | 0.27 | 0.11 | 0.04 (n=242) | 0.671 | - (n=0) | 0.00 (n=12) |
| veto own service | 63 | 0.413 | 0.667 | 0.11 | 0.05 | 0.01 (n=242) | 0.694 | - (n=0) | 0.00 (n=12) |
| veto margin by live roles | 63 | 0.413 | 0.667 | 0.11 | 0.05 | 0.01 (n=242) | 0.728 | - (n=0) | 0.00 (n=12) |
| background own + veto own | 63 | 0.413 | 0.667 | 0.16 | 0.06 | 0.14 (n=242) | 0.611 | - (n=0) | 0.08 (n=12) |
| DTW live + veto margin | 63 | 0.413 | 0.683 | 0.16 | 0.08 | 0.01 (n=242) | 0.734 | - (n=0) | 0.00 (n=12) |
| DTW-kNN | 63 | 0.429 | 0.429 | - | - | - (n=-) | - | - (n=-) | - (n=-) |

Per fault type (v0.8 default):

| Fault type | Repeats | R@1 | Pass tau |
| --- | --- | --- | --- |
| container CPU load | 5 | 0.400 | 0.20 |
| container memory load | 5 | 0.200 | 0.60 |
| container network latency | 3 | 1.000 | 0.00 |
| container network packet corruption | 6 | 0.000 | 0.17 |
| container network packet retransmission | 7 | 0.714 | 0.00 |
| container packet loss | 5 | 0.600 | 0.00 |
| container process termination | 2 | 0.000 | 0.00 |
| container read I/O load | 8 | 0.250 | 0.38 |
| container write I/O load | 3 | 0.667 | 0.33 |
| node CPU load | 4 | 0.750 | 0.00 |
| node CPU spike | 1 | 0.000 | 0.00 |
| node disk read I/O consumption | 3 | 0.333 | 0.00 |
| node disk space consumption | 4 | 0.000 | 0.25 |
| node disk write I/O consumption | 4 | 0.500 | 0.00 |
| node memory consumption | 3 | 0.667 | 0.00 |

## openrca-telecom+traces

Baseline: shift.

51.0 days, 55 services, faults: CPU fault 19, network delay 13, db connection limit 7, network loss 7, db close 5.

Runs: 6 (holdouts: CPU fault, db close, db connection limit, network delay, network loss). Full run: 150 min wall, 1.7M samples, 0.0M log lines, 51 labels; queries skipped for missing data: {'repeat': 2}. Product query latency p50 166.3 ms, p99 477.2 ms. Store at the end: 3191 MiB on disk (segments + z-series), 60 B RAM per stored window, 1530 library windows (2030 B each).

| Variant | Repeats | R@1 | R@3 | Repeats pass tau | Right match and pass | New failures pass | Open-set AUROC | Look-alikes pass | Background alerts pass |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| v0.8 default | 44 | 0.818 | 0.864 | 0.41 | 0.36 | 0.05 (n=66) | 0.842 | - (n=0) | 0.00 (n=26) |
| background own service | 44 | 0.818 | 0.864 | 0.41 | 0.36 | 0.05 (n=66) | 0.820 | - (n=0) | 0.00 (n=26) |
| DTW on live roles | 44 | 0.773 | 0.841 | 0.45 | 0.39 | 0.06 (n=66) | 0.829 | - (n=0) | 0.00 (n=26) |
| background own + DTW live | 44 | 0.773 | 0.841 | 0.45 | 0.39 | 0.06 (n=66) | 0.808 | - (n=0) | 0.00 (n=26) |
| veto own service | 44 | 0.818 | 0.864 | 0.55 | 0.50 | 0.09 (n=66) | 0.761 | - (n=0) | 0.00 (n=26) |
| veto margin by live roles | 44 | 0.818 | 0.864 | 0.52 | 0.45 | 0.14 (n=66) | 0.766 | - (n=0) | 0.00 (n=26) |
| background own + veto own | 44 | 0.818 | 0.864 | 0.36 | 0.34 | 0.09 (n=66) | 0.751 | - (n=0) | 0.00 (n=26) |
| DTW live + veto margin | 44 | 0.773 | 0.841 | 0.50 | 0.45 | 0.09 (n=66) | 0.734 | - (n=0) | 0.00 (n=26) |
| DTW-kNN | 44 | 0.795 | 0.795 | - | - | - (n=-) | - | - (n=-) | - (n=-) |

Per fault type (v0.8 default):

| Fault type | Repeats | R@1 | Pass tau |
| --- | --- | --- | --- |
| CPU fault | 17 | 1.000 | 0.71 |
| db close | 3 | 0.333 | 0.33 |
| db connection limit | 6 | 1.000 | 0.00 |
| network delay | 12 | 0.750 | 0.25 |
| network loss | 6 | 0.500 | 0.33 |

Week by week (v0.8 default):

| Week | Repeats | Right match and pass | Background alerts pass | tau at week end | Calibration sample |
| --- | --- | --- | --- | --- | --- |
| 1 | 3 | 1.00 | - | -2.185 | anomalous unlabelled windows |
| 2 | 0 | - | 0.00 | -101.419 | anomalous unlabelled windows |
| 6 | 1 | 1.00 | 0.00 | -101.030 | anomalous unlabelled windows |
| 7 | 31 | 0.26 | 0.00 | -100.071 | anomalous unlabelled windows |
| 8 | 9 | 0.44 | 0.00 | -95.045 | anomalous unlabelled windows |
