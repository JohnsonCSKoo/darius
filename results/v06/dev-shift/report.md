# darius replay benchmark v0.6: dev split, baseline shift

Each recording is streamed through the real engine in time order: watermark ingest, daily seal and compaction, the incident library, and the self-calibrated threshold all evolve as it plays. Faults are queried 240 s after they start and labelled 600 s after they end. Repeats and look-alikes come from the run where every fault type is labelled; new failures come from runs that hold one fault type out (never labelled) plus first occurrences. Background alerts are random times (8/day) where the service's newest window has peak |z| >= 3 and no fault is within an hour. Every variant gets its own self-calibrated threshold from the same calibration sample.

Latency below is measured inside the replays, with many replays running in parallel, so it is inflated; see scripts/latency_probe.py for latency measured alone.

Rank-only variants share the gate and tau of their gamma = 0 source; only the confidence that orders alerts (open-set AUROC) includes the novelty term.

## gaia (queries on days 0-28)

Baseline: shift.

28.0 days, 10 services, faults: memory 1367, file moving 79, access denied 35, normal memory freed 29.

Runs: 4 (holdouts: access denied, file moving, memory). Full run: 45 min wall, 2.1M samples, 0.0M log lines, 639 labels; queries skipped for missing data: {'new': 2, 'repeat': 52, 'lookalike': 3}. Product query latency p50 106.3 ms, p99 280.5 ms. Store at the end: 496 MiB on disk (segments + z-series), 60 B RAM per stored window, 20214 library windows (2030 B each).

| Variant | Repeats | R@1 | R@3 | Repeats pass tau | Right match and pass | New failures pass | Open-set AUROC | Look-alikes pass | Background alerts pass |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| v0.5 default | 584 | 0.959 | 0.974 | 0.38 | 0.38 | 0.02 (n=565) | 0.962 | 0.00 (n=12) | 0.03 (n=87) |
| novelty off | 584 | 0.959 | 0.974 | 0.79 | 0.79 | 0.01 (n=565) | 0.976 | 0.08 (n=12) | 0.02 (n=87) |
| novelty off + history magnitude (size) | 584 | 0.957 | 0.973 | 0.82 | 0.82 | 0.02 (n=565) | 0.973 | 0.08 (n=12) | 0.00 (n=87) |
| novelty off + history magnitude (peak) | 584 | 0.957 | 0.973 | 0.80 | 0.79 | 0.01 (n=565) | 0.977 | 0.08 (n=12) | 0.02 (n=87) |
| novelty for ranking only | 584 | 0.959 | 0.974 | 0.79 | 0.79 | 0.01 (n=565) | 0.962 | 0.08 (n=12) | 0.02 (n=87) |
| novelty for ranking only + history magnitude (size) | 584 | 0.957 | 0.973 | 0.82 | 0.82 | 0.02 (n=565) | 0.963 | 0.08 (n=12) | 0.00 (n=87) |
| DTW-kNN | 584 | 0.954 | 0.954 | - | - | - (n=-) | - | - (n=-) | - (n=-) |

Per fault type (v0.5 default):

| Fault type | Repeats | R@1 | Pass tau |
| --- | --- | --- | --- |
| access denied | 12 | 0.500 | 0.00 |
| file moving | 33 | 0.606 | 0.00 |
| memory | 539 | 0.991 | 0.41 |

Week by week (v0.5 default):

| Week | Repeats | Right match and pass | Background alerts pass | tau at week end | Calibration sample |
| --- | --- | --- | --- | --- | --- |
| 1 | 96 | 0.33 | 0.17 | -0.327 | anomalous unlabelled windows |
| 2 | 173 | 0.31 | 0.03 | -0.273 | anomalous unlabelled windows |
| 3 | 134 | 0.34 | 0.05 | -0.359 | anomalous unlabelled windows |
| 4 | 181 | 0.49 | 0.00 | -0.410 | anomalous unlabelled windows |

## openrca-market-1

Baseline: shift.

2.0 days, 48 services, faults: container read I/O load 8, container memory load 7, container CPU load 7, container network packet corruption 6, node memory consumption 5, node disk read I/O consumption 5, node disk write I/O consumption 5, container network packet retransmission 5, node disk space consumption 5, container network latency 4, node CPU load 4, container process termination 4, node CPU spike 2, container packet loss 2, container write I/O load 1.

Runs: 13 (holdouts: container CPU load, container memory load, container network latency, container network packet corruption, container network packet retransmission, container process termination, container read I/O load, node CPU load, node disk read I/O consumption, node disk space consumption, node disk write I/O consumption, node memory consumption). Full run: 6 min wall, 0.8M samples, 2.2M log lines, 69 labels; queries skipped for missing data: none. Product query latency p50 46.0 ms, p99 460.3 ms. Store at the end: 159 MiB on disk (segments + z-series), 61 B RAM per stored window, 2071 library windows (2030 B each).

| Variant | Repeats | R@1 | R@3 | Repeats pass tau | Right match and pass | New failures pass | Open-set AUROC | Look-alikes pass | Background alerts pass |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| v0.5 default | 53 | 0.472 | 0.717 | 0.15 | 0.13 | 0.06 (n=245) | 0.722 | - (n=0) | 0.11 (n=9) |
| novelty off | 53 | 0.472 | 0.717 | 0.64 | 0.32 | 0.46 (n=245) | 0.711 | - (n=0) | 0.22 (n=9) |
| novelty off + history magnitude (size) | 53 | 0.472 | 0.717 | 0.64 | 0.32 | 0.46 (n=245) | 0.714 | - (n=0) | 0.33 (n=9) |
| novelty off + history magnitude (peak) | 53 | 0.472 | 0.717 | 0.62 | 0.32 | 0.46 (n=245) | 0.720 | - (n=0) | 0.22 (n=9) |
| novelty for ranking only | 53 | 0.472 | 0.717 | 0.64 | 0.32 | 0.46 (n=245) | 0.722 | - (n=0) | 0.22 (n=9) |
| novelty for ranking only + history magnitude (size) | 53 | 0.472 | 0.717 | 0.64 | 0.32 | 0.46 (n=245) | 0.715 | - (n=0) | 0.33 (n=9) |
| DTW-kNN | 53 | 0.472 | 0.472 | - | - | - (n=-) | - | - (n=-) | - (n=-) |

Per fault type (v0.5 default):

| Fault type | Repeats | R@1 | Pass tau |
| --- | --- | --- | --- |
| container CPU load | 6 | 0.833 | 0.17 |
| container memory load | 6 | 0.333 | 0.17 |
| container network latency | 2 | 0.000 | 0.00 |
| container network packet corruption | 5 | 0.200 | 0.00 |
| container network packet retransmission | 4 | 0.500 | 0.00 |
| container packet loss | 1 | 0.000 | 0.00 |
| container process termination | 3 | 0.667 | 0.00 |
| container read I/O load | 7 | 0.857 | 0.57 |
| node CPU load | 2 | 0.500 | 0.00 |
| node CPU spike | 1 | 0.000 | 0.00 |
| node disk read I/O consumption | 4 | 0.500 | 0.00 |
| node disk space consumption | 4 | 0.750 | 0.50 |
| node disk write I/O consumption | 4 | 0.250 | 0.00 |
| node memory consumption | 4 | 0.000 | 0.00 |
