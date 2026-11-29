# darius replay benchmark v0.9: dev-aontraces

Each recording is streamed through the real engine in time order: watermark ingest, daily seal and compaction, the incident library, and the self-calibrated threshold all evolve as it plays. Faults are queried 240 s after they start and labelled 600 s after they end. Repeats and look-alikes come from the run where every fault type is labelled; new failures come from runs that hold one fault type out (never labelled) plus first occurrences. Background alerts are random times (8/day) where the service's newest window has peak |z| >= 3 and no fault is within an hour. Every variant gets its own self-calibrated threshold from the same calibration sample.

Latency below is measured inside the replays, with many replays running in parallel, so it is inflated; see scripts/latency_probe.py for latency measured alone.

Rank-only variants share the gate and tau of their gamma = 0 source; only the confidence that orders alerts (open-set AUROC) includes the novelty term.

## openrca-bank+aontraces

Baseline: shift.

22.0 days, 14 services, faults: high CPU usage 33, network packet loss 32, network latency 27, high disk I/O read usage 19, high memory usage 10, JVM Out of Memory (OOM) Heap 7, high disk space usage 5, high JVM CPU load 3.

Runs: 8 (holdouts: high CPU usage, high disk I/O read usage, high disk space usage, high memory usage, JVM Out of Memory (OOM) Heap, network latency, network packet loss). Full run: 42 min wall, 1.2M samples, 3.7M log lines, 136 labels; queries skipped for missing data: none. Product query latency p50 100.1 ms, p99 346.4 ms. Store at the end: 527 MiB on disk (segments + z-series), 61 B RAM per stored window, 4080 library windows (2030 B each).

| Variant | Repeats | R@1 | R@3 | Repeats pass tau | Right match and pass | New failures pass | Open-set AUROC | Look-alikes pass | Background alerts pass |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| v0.8 default | 128 | 0.305 | 0.562 | 0.15 | 0.08 | 0.12 (n=180) | 0.606 | - (n=0) | 0.08 (n=49) |
| background own service | 128 | 0.305 | 0.562 | 0.18 | 0.09 | 0.11 (n=180) | 0.595 | - (n=0) | 0.08 (n=49) |
| DTW on live roles | 128 | 0.305 | 0.586 | 0.08 | 0.05 | 0.11 (n=180) | 0.594 | - (n=0) | 0.08 (n=49) |
| background own + DTW live | 128 | 0.305 | 0.586 | 0.09 | 0.04 | 0.11 (n=180) | 0.587 | - (n=0) | 0.08 (n=49) |
| veto own service | 128 | 0.305 | 0.562 | 0.08 | 0.05 | 0.11 (n=180) | 0.577 | - (n=0) | 0.08 (n=49) |
| veto margin by live roles | 128 | 0.305 | 0.562 | 0.10 | 0.07 | 0.03 (n=180) | 0.618 | - (n=0) | 0.12 (n=49) |
| background own + veto own | 128 | 0.305 | 0.562 | 0.03 | 0.02 | 0.07 (n=180) | 0.563 | - (n=0) | 0.06 (n=49) |
| DTW live + veto margin | 128 | 0.305 | 0.586 | 0.05 | 0.03 | 0.07 (n=180) | 0.572 | - (n=0) | 0.10 (n=49) |
| DTW-kNN | 128 | 0.312 | 0.312 | - | - | - (n=-) | - | - (n=-) | - (n=-) |

Per fault type (v0.8 default):

| Fault type | Repeats | R@1 | Pass tau |
| --- | --- | --- | --- |
| JVM Out of Memory (OOM) Heap | 6 | 0.167 | 0.17 |
| high CPU usage | 32 | 0.656 | 0.25 |
| high JVM CPU load | 2 | 0.000 | 0.00 |
| high disk I/O read usage | 18 | 0.222 | 0.28 |
| high disk space usage | 4 | 0.250 | 0.00 |
| high memory usage | 9 | 0.556 | 0.22 |
| network latency | 26 | 0.154 | 0.04 |
| network packet loss | 31 | 0.097 | 0.06 |

Week by week (v0.8 default):

| Week | Repeats | Right match and pass | Background alerts pass | tau at week end | Calibration sample |
| --- | --- | --- | --- | --- | --- |
| 1 | 72 | 0.08 | 0.04 | -1.038 | anomalous unlabelled windows |
| 2 | 13 | 0.00 | 0.17 | -0.946 | anomalous unlabelled windows |
| 3 | 24 | 0.04 | 0.07 | -0.869 | anomalous unlabelled windows |
| 4 | 19 | 0.16 | 0.50 | -1.282 | anomalous unlabelled windows |
