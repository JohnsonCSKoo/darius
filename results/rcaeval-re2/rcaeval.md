# darius on RCAEval (real fault-injection recordings)

Leave-one-case-out retrieval: each fault case is a labelled incident on its root-cause service; the query is that service 4 minutes after injection; a hit is relevant when the fault type matches. **Cross-service** removes cases on the query's own service from the ranking. Look-alikes are the same service's last window ending 1 minute before injection (normal traffic). Thresholds come from the other system (`tau from`).

Settings carried over from the synthetic dev split: `background_mode = subtract`, `background_penalty = 1.0`, `w_metrics = 0.5`. Nothing was tuned on RCAEval.

## RE2-SS

90 cases; faults: cpu, delay, disk, loss, mem, socket; root-cause services: carts, catalogue, orders, payment, user; logs: yes; tau from RE2-SS.

| Method | R@1 | R@5 | MRR | Cross-svc R@1 | Cross-svc R@5 | Open-set AUROC | Look-alikes pass (own tau) | Repeats pass (transferred tau) | Look-alikes pass (transferred tau) | p50 ms |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| darius | 0.567 | 0.944 | 0.716 | 0.578 | 0.867 | 0.625 | 0.00 | 0.90 | 0.00 | 9.3 |
| darius, no background contrast | 0.567 | 0.944 | 0.716 | 0.578 | 0.867 | 0.596 | 0.00 | 0.90 | 0.00 | 9.3 |
| darius, single window | 0.578 | 0.944 | 0.726 | 0.522 | 0.900 | 0.626 | 0.00 | 0.90 | 0.00 | 5.3 |
| darius, metrics only | 0.556 | 0.878 | 0.693 | 0.522 | 0.856 | 0.544 | 0.00 | 0.90 | 0.00 | 9.0 |
| darius, logs only | 0.278 | 0.644 | 0.445 | 0.222 | 0.656 | 0.606 | 0.92 | 0.90 | 0.92 | 8.9 |
| darius, delta weight 1.0 (v0.1 features) | 0.556 | 0.911 | 0.696 | 0.467 | 0.878 | 0.590 | 0.00 | 0.90 | 0.00 | 9.4 |
| MASS (matrix profile) | 0.278 | 0.644 | 0.446 | 0.311 | 0.678 | 0.548 | 0.28 | 0.90 | 0.28 | 1.1 |
| DTW-kNN | 0.656 | 0.944 | 0.773 | 0.611 | 0.922 | 0.607 | 0.98 | 0.90 | 0.98 | 24.6 |

Own tau = this system's p10 repeat score (90% of repeats pass by construction). Transferred tau = the other system's; it shows whether one threshold works across deployments.
Look-alike queries need 6 minutes of pre-injection data (three 5-minute windows 30 s apart); RE1-SS recordings start about 6 minutes before injection, so it has none.

