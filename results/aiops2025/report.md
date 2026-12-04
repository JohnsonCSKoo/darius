# darius replay of the 2025 CCF AIOps Challenge recording

Each recording is streamed through the real engine in time order: watermark ingest, daily seal and compaction, the incident library, and the self-calibrated threshold all evolve as it plays. Faults are queried 240 s after they start and labelled 600 s after they end. Repeats and look-alikes come from the run where every fault type is labelled; new failures come from runs that hold one fault type out (never labelled) plus first occurrences. Background alerts are random times (8/day) where the service's newest window has peak |z| >= 3 and no fault is within an hour. Every variant gets its own self-calibrated threshold from the same calibration sample.

Latency below is measured inside the replays, with many replays running in parallel, so it is inflated; see scripts/latency_probe.py for latency measured alone.

Rank-only variants share the gate and tau of their gamma = 0 source; only the confidence that orders alerts (open-set AUROC) includes the novelty term.

## aiops2025

Baseline: shift.

24.0 days, 42 services, faults: pod failure 45, node memory stress 38, io fault 28, network corrupt 27, network delay 25, node cpu stress 23, cpu stress 22, network loss 21, node disk fill 21, code error 21, dns error 21, memory stress 20, target port misconfig 18, pod kill 15, jvm latency 15, jvm gc 14, jvm cpu 13, jvm exception 13.

Runs: 19 (holdouts: code error, cpu stress, dns error, io fault, jvm cpu, jvm exception, jvm gc, jvm latency, memory stress, network corrupt, network delay, network loss, node cpu stress, node disk fill, node memory stress, pod failure, pod kill, target port misconfig). Full run: 49 min wall, 6.5M samples, 17.6M log lines, 400 labels; queries skipped for missing data: {'new': 1, 'repeat': 22}. Product query latency p50 93.4 ms, p99 2629.1 ms. Store at the end: 2025 MiB on disk (segments + z-series), 60 B RAM per stored window, 16859 library windows (2030 B each).

| Repeats | Right type first | In the first 3 incidents | In the 3 listed types | First is right and confident | New faults: any listed is confident |
| --- | --- | --- | --- | --- | --- |
| default | 0.558 | 0.714 | 0.778 | 0.186 | 0.133 |
| DTW-kNN | 0.544 | 0.544 | - | - | - |
| 3 commonest types so far | 0.103 | 0.247 | 0.247 | - | - |

| Variant | Repeats | R@1 | R@3 | Repeats pass tau | Right match and pass | New failures pass | Open-set AUROC | Look-alikes pass | Background alerts pass |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| default | 360 | 0.558 | 0.714 | 0.30 | 0.21 | 0.14 (n=664) | 0.716 | - (n=0) | 0.08 (n=99) |
| DTW-kNN | 360 | 0.544 | 0.544 | - | - | - (n=-) | - | - (n=-) | - (n=-) |
| 3 commonest types so far | 360 | 0.103 | 0.247 | - | - | - (n=-) | - | - (n=-) | - (n=-) |

Per fault type (default):

| Fault type | Repeats | R@1 | Pass tau |
| --- | --- | --- | --- |
| code error | 20 | 0.400 | 0.00 |
| cpu stress | 21 | 0.810 | 0.76 |
| dns error | 19 | 0.316 | 0.32 |
| io fault | 27 | 0.704 | 0.07 |
| jvm cpu | 12 | 0.833 | 0.83 |
| jvm exception | 12 | 0.417 | 0.58 |
| jvm gc | 13 | 0.462 | 0.23 |
| jvm latency | 14 | 0.286 | 0.29 |
| memory stress | 19 | 0.368 | 0.37 |
| network corrupt | 17 | 0.353 | 0.59 |
| network delay | 18 | 0.556 | 0.33 |
| network loss | 16 | 0.312 | 0.25 |
| node cpu stress | 21 | 0.667 | 0.43 |
| node disk fill | 20 | 0.900 | 0.30 |
| node memory stress | 37 | 0.838 | 0.38 |
| pod failure | 43 | 0.605 | 0.05 |
| pod kill | 14 | 0.429 | 0.14 |
| target port misconfig | 17 | 0.176 | 0.06 |

Week by week (default):

| Week | Repeats | Right match and pass | Background alerts pass | tau at week end | Calibration sample |
| --- | --- | --- | --- | --- | --- |
| 1 | 132 | 0.30 | 0.14 | -0.927 | anomalous unlabelled windows |
| 2 | 112 | 0.18 | 0.06 | -0.694 | anomalous unlabelled windows |
| 3 | 72 | 0.11 | 0.00 | -0.715 | anomalous unlabelled windows |
| 4 | 44 | 0.18 | 0.10 | -0.035 | anomalous unlabelled windows |
