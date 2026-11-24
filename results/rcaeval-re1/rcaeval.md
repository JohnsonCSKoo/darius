# darius on RCAEval (real fault-injection recordings)

Leave-one-case-out retrieval: each fault case is a labelled incident on its root-cause service; the query is that service 4 minutes after injection; a hit is relevant when the fault type matches. **Cross-service** removes cases on the query's own service from the ranking. Look-alikes are the same service's last window ending 1 minute before injection (normal traffic). Thresholds come from the other system (`tau from`).

Settings carried over from the synthetic dev split: `background_mode = subtract`, `background_penalty = 1.0`, `w_metrics = 0.5`. Nothing was tuned on RCAEval.

## RE1-OB

125 cases; faults: cpu, delay, disk, loss, mem; root-cause services: adservice, cartservice, checkoutservice, currencyservice, productcatalogservice; logs: no (metrics only); tau from RE1-SS.

| Method | R@1 | R@5 | MRR | Cross-svc R@1 | Cross-svc R@5 | Open-set AUROC | Look-alikes pass (own tau) | Repeats pass (transferred tau) | Look-alikes pass (transferred tau) | p50 ms |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| darius | 0.952 | 0.984 | 0.964 | 0.840 | 0.872 | 0.710 | 0.00 | 0.02 | 0.00 | 14.2 |
| darius, no background contrast | 0.952 | 0.984 | 0.964 | 0.840 | 0.872 | 0.856 | 0.00 | 0.93 | 0.02 | 14.1 |
| darius, single window | 0.984 | 1.000 | 0.991 | 0.848 | 0.872 | 0.709 | 0.00 | 0.02 | 0.00 | 7.1 |
| darius, delta weight 1.0 (v0.1 features) | 0.936 | 0.976 | 0.954 | 0.808 | 0.872 | 0.708 | 0.00 | 0.06 | 0.00 | 14.1 |
| MASS (matrix profile) | 0.544 | 0.728 | 0.629 | 0.488 | 0.680 | 0.550 | 0.14 | 0.94 | 0.22 | 2.1 |
| DTW-kNN | 0.984 | 1.000 | 0.989 | 0.880 | 0.912 | 0.965 | 0.56 | 0.97 | 0.88 | 42.0 |

Own tau = this system's p10 repeat score (90% of repeats pass by construction). Transferred tau = the other system's; it shows whether one threshold works across deployments.
Look-alike queries need 6 minutes of pre-injection data (three 5-minute windows 30 s apart); RE1-SS recordings start about 6 minutes before injection, so it has none.

## RE1-SS

125 cases; faults: cpu, delay, disk, loss, mem; root-cause services: carts, catalogue, orders, payment, user; logs: no (metrics only); tau from RE1-OB.

| Method | R@1 | R@5 | MRR | Cross-svc R@1 | Cross-svc R@5 | Open-set AUROC | Look-alikes pass (own tau) | Repeats pass (transferred tau) | Look-alikes pass (transferred tau) | p50 ms |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| darius | 0.672 | 0.952 | 0.787 | 0.560 | 0.856 | 0.577 | - | 1.00 | - | 3.6 |
| darius, no background contrast | 0.672 | 0.952 | 0.787 | 0.560 | 0.856 | 0.640 | - | 0.58 | - | 3.6 |
| darius, single window | 0.688 | 0.944 | 0.794 | 0.584 | 0.872 | 0.572 | - | 1.00 | - | 1.5 |
| darius, delta weight 1.0 (v0.1 features) | 0.616 | 0.912 | 0.740 | 0.528 | 0.896 | 0.577 | - | 1.00 | - | 3.7 |
| MASS (matrix profile) | 0.512 | 0.808 | 0.649 | 0.528 | 0.800 | 0.646 | - | 0.82 | - | 0.7 |
| DTW-kNN | 0.752 | 0.936 | 0.831 | 0.608 | 0.856 | 0.684 | - | 0.19 | - | 13.6 |

Own tau = this system's p10 repeat score (90% of repeats pass by construction). Transferred tau = the other system's; it shows whether one threshold works across deployments.
Look-alike queries need 6 minutes of pre-injection data (three 5-minute windows 30 s apart); RE1-SS recordings start about 6 minutes before injection, so it has none.

