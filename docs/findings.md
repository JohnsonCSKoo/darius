# Findings (v0.2)

What the benchmarks say, and what was decided because of them. Numbers come from [results/report.md](../results/report.md) (synthetic), [results/rcaeval-re1/rcaeval.md](../results/rcaeval-re1/rcaeval.md) and [results/rcaeval-re2/rcaeval.md](../results/rcaeval-re2/rcaeval.md) (RCAEval), and [results/rcaeval-re1/rcaeval_explore.md](../results/rcaeval-re1/rcaeval_explore.md) (diagnostics).

## Method

- **Synthetic:** two independent fleets. Dev (seed 7) sets every tunable value: fusion weight, background penalty and mode, thresholds. Test (seed 42) is only scored.
- **RCAEval:** real fault-injection recordings from three microservice systems:

  | System | App | Cases | Data |
  | --- | --- | --- | --- |
  | RE1-OB | Online Boutique | 125 | Metrics |
  | RE1-SS | Sock Shop | 125 | Metrics |
  | RE2-SS | Sock Shop | 90 | Metrics + logs |

  RCAEval settings were carried over from the synthetic dev split; nothing was fitted on RCAEval.
- **One exception, stated up front:** the delta weight was changed from 1.0 to 0.3 after the RE1 diagnostics below. The synthetic dev split showed no meaningful difference (objective 2.864 vs 2.860), and RE2-SS had not been run yet, so RE2-SS is the held-out check for that decision.

## 1. Background contrast fixes look-alikes on synthetic data; on real data it is mixed

The score becomes incident similarity − best similarity to unlabelled history. A shape that normal history is full of (traffic surges, quiet periods) stops counting as a repeat.

| Data | Without contrast | With contrast |
| --- | --- | --- |
| Synthetic test, look-alikes passing the dev threshold | 0.343 | 0.043 |
| Synthetic test, open-set AUROC | 0.947 | 0.990 |
| RE2-SS, open-set AUROC | 0.596 | 0.625 |
| RE1-OB, open-set AUROC | 0.856 | 0.710 |
| RE1-SS, open-set AUROC | 0.640 | 0.577 |

**Why it varies:** RCAEval's only look-alikes are quiet pre-injection windows, which darius already rejects without contrast (0% pass on RE1-OB and RE2-SS). Meanwhile, subtle faults (delay, loss) resemble normal traffic, so contrast pushes their scores down.

**Decision:** keep it on by default (dev chose it). Synthetic confounders are exactly the case it targets, and the self-calibrated threshold (below) adapts to it. Turn it off with `background_penalty = 0` if your fleet has few routine look-alikes.

## 2. Raw first differences hurt on real metrics (fixed: delta weight 0.3)

Diagnostics on RE1 used the same z-score windows and changed one thing at a time. Results are R@1 / open-set AUROC:

| Variant | RE1-OB | RE1-SS |
| --- | --- | --- |
| levels + deltas, cosine | 0.952 / 0.859 | 0.592 / 0.609 |
| levels only, cosine | 0.976 / 0.869 | 0.720 / 0.652 |
| levels + 0.3 × deltas, cosine | 0.968 / 0.868 | 0.712 / 0.642 |
| levels only, Euclidean (no normalization) | 0.976 / 0.945 | 0.712 / 0.670 |

- Real metrics are noisy step to step, so 29 deltas per role swamp the 30 levels.
- Time warping is not what makes DTW strong: Euclidean without warping does as well.
- Keeping magnitude (no L2 normalization) raises open-set AUROC.

Held-out check on RE2-SS, delta weight 0.3 vs 1.0:

| Metric | 0.3 | 1.0 |
| --- | --- | --- |
| R@5 | 0.944 | 0.911 |
| Cross-service R@1 | 0.578 | 0.467 |
| Open-set AUROC | 0.625 | 0.590 |

## 3. A fixed threshold does not transfer between deployments; self-calibration does

- **Across systems:** RE1-SS's 10th-percentile repeat score, used as RE1-OB's threshold, lets only 2% of RE1-OB repeats pass.
- **The demo:** a 3-service, 4-day fleet scores everything on a different scale from the 10-service dev fleet.

v0.2 therefore calibrates per deployment, with no extra labels:

1. Sample about 200 anomalous windows (peak |z| ≥ 3) outside labelled incidents.
2. Score them like alerts.
3. Set τ at their 95th percentile.

It runs after each label and at each daily seal. On the synthetic test fleet, with half the look-alike events held out of calibration:

| τ (self) | Repeats pass | Held-out look-alikes pass | New fault types pass |
| --- | --- | --- | --- |
| −0.010 | 0.92 | 0.01 (n=70) | 0.03 |

## 4. DTW-kNN ranks well on real data but cannot say "no"

| | RE1-OB R@1 | RE1-SS R@1 | RE2-SS R@1 | Look-alikes passing own τ (OB / RE2) |
| --- | --- | --- | --- | --- |
| darius | 0.952 | 0.672 | 0.567 | 0.00 / 0.00 |
| DTW-kNN | 0.984 | 0.752 | 0.656 | 0.56 / 0.98 |

DTW also scans every incident window per query (O(library)), and cannot index months of history. The useful lesson from it is magnitude (finding 2), not warping.

**Next step (v0.3):** add a magnitude-aware rerank of the top incidents, e.g. Euclidean on the z-windows of the top 20. Choose it on the synthetic dev split and check it on RCAEval.

## 5. Logs pay off on real data

On RE2-SS, fused metrics + logs reaches R@5 0.944, against 0.878 for metrics only and 0.644 for logs only. Open-set AUROC is 0.625 vs 0.544 for metrics only. Logs alone are weak there because Sock Shop's logs are dominated by request traces, not error messages.

## 6. Temporal check: no measurable gain, keep it cheap

Single-window queries match or beat the 3-window temporal check in every benchmark:

| | Single window | Temporal (3 windows) |
| --- | --- | --- |
| Synthetic test R@1 | 0.967 | 0.944 |
| RE1-OB R@1 | 0.984 | 0.952 |

It stays in the product path (it can help against one-window coincidences), but it is the first thing to remove if latency matters.

## 7. Storage and latency

| | v0.1 | v0.2 |
| --- | --- | --- |
| RAM per window | 64.5 B (missed an 8 B int64 timestamp array) | 60.3 B (uint32 timestamps, no IVF order or centroids on flat segments) |
| Query p99, 140 daily segments | 164 ms (per-segment loop) | 64 ms (FlatView, one numba scan across all flat segments) |
| Query p99, 90 segments | 108 ms | 48 ms |
| History-only retrieval, exact vs compressed | — | identical: R@5 0.922 both, AUROC 0.940 vs 0.942 |

Throughput numbers in the v0.2 report were measured while the RCAEval benchmark ran on the same machine, so they are lower than v0.1's (176k vs 293k windows/s for featurization).
