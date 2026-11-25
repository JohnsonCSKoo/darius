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

---

# v0.3: darius gates, a magnitude-aware reranker orders the shortlist

Numbers: [results/report.md](../results/report.md) (v0.3 section), [results/rcaeval-re1/rcaeval.md](../results/rcaeval-re1/rcaeval.md), [results/rcaeval-re2/rcaeval.md](../results/rcaeval-re2/rcaeval.md), plus the untuned exploration in `results/rcaeval-re*/rcaeval_v3_explore.md`.

## What was built

| Switch | Default (dev-chosen) | What it does |
| --- | --- | --- |
| `rerank` = `dtw` / `euclid` | `euclid` | If darius's gate passes, re-order its top `rerank_k` incidents by the best-window distance on raw z-score windows (30 × 8, not normalised). Rank fusion: `alpha/(c+rank_darius) + (1-alpha)/(c+rank_reranker)` |
| `rerank_k`, `rerank_alpha`, `rerank_rrf_c` | 5, 0.75, 1.0 | Shortlist size and fusion |
| `magnitude_beta` (extra A) | 0.1 | Positive darius scores × exp(−β·\|log(size_alert / size_incident)\|), size = pre-normalisation metric norm |
| `rerank_ratio_max` (extra B) | 1.25 | Veto: if d(alert, best shortlisted incident) / d(alert, nearest unlabelled history window) exceeds this, the answer becomes "looks new". Dividing every candidate by the same per-query constant cannot re-order them, so B acts only on the decision |

**Storage:**
- The incident library now stores each window's z-scores (float16, 480 B) and size (2 B): 1,548 → 2,030 B per library window.
- History stays compressed. Labelling an incident after its day was compressed needs z windows, so the store also keeps a per-step z series on disk: 16 B per 10 s step, about 48 B per stored window. RAM is unchanged.

**Tuning order, synthetic dev only:**
1. Reranker kind, K, alpha and c, by MRR.
2. beta, by the v0.2 objective.
3. ratio_max, by the v0.2 objective.
4. Default variant, by the v0.2 objective.

**One rule change, disclosed:** the v0.2 objective assumes about 90% of dev repeats pass τ (τ is their p10). A veto can only remove passes, so the objective could not see B's cost. Unconstrained, dev picked ratio_max = 1.0, which keeps only 81% of dev repeats.

I added "dev repeat-pass ≥ 0.88" as an eligibility rule. The cost was visible on dev, but I only noticed it because the synthetic test showed it, so the rule was added after seeing the test numbers. With the rule, dev picks ratio_max = 1.25 and the "everything" variant.

## Results

R@1 / open-set AUROC / look-alikes passing τ:

| Variant | Synthetic test | RE1-OB | RE1-SS | RE2-SS |
| --- | --- | --- | --- | --- |
| darius v0.2 | 0.944 / 0.990 / 0.043 | 0.952 / 0.710 / 0.00 | 0.672 / 0.577 / n/a | 0.567 / 0.625 / 0.00 |
| hybrid (DTW) | 0.944 / 0.990 / 0.043 | 0.952 / 0.710 / 0.00 | 0.672 / 0.577 / n/a | 0.567 / 0.625 / 0.00 |
| hybrid (Euclidean) | 0.944 / 0.990 / 0.043 | 0.952 / 0.710 / 0.00 | 0.672 / 0.577 / n/a | 0.567 / 0.625 / 0.00 |
| extra A: magnitude | 0.956 / 0.989 / 0.021 | 0.960 / 0.721 / 0.00 | 0.704 / 0.582 / n/a | 0.578 / 0.634 / 0.00 |
| hybrid + A | 0.956 / 0.989 / 0.021 | 0.960 / 0.721 / 0.00 | 0.704 / 0.582 / n/a | 0.578 / 0.634 / 0.00 |
| hybrid + B | 0.944 / 0.983 / 0.007 | 0.952 / 0.714 / 0.00 | 0.672 / 0.577 / n/a | 0.567 / 0.626 / 0.00 |
| **everything (default)** | **0.956 / 0.982 / 0.014** | **0.960 / 0.724 / 0.00** | **0.704 / 0.582 / n/a** | **0.578 / 0.634 / 0.00** |
| DTW-kNN | 0.933 / 0.912 / 0.436 | 0.984 / 0.965 / 0.56 | 0.752 / 0.684 / n/a | 0.656 / 0.607 / 0.98 |
| DTW-kNN + ratio test (B alone) | 0.933 / 0.478 / 1.000 | 0.984 / 0.871 / 0.00 | 0.752 / 0.691 / n/a | 0.656 / 0.569 / 0.00 |

- **Thresholds:** synthetic thresholds come from dev. RCAEval look-alike rates use each system's own τ.
- **RE1-SS:** has no look-alike queries (recordings start about 6 minutes before injection).
- **Latency, default:** p99 36 ms on synthetic, ≤ 17 ms on RCAEval. DTW-kNN is 126 ms and 16–69 ms respectively.

## Success criteria

| Criterion | Met? | Evidence |
| --- | --- | --- |
| RE2-SS R@1 reaches DTW-kNN's 0.656 | **No** | Default 0.578 (v0.2: 0.567). Even the untuned "reranker leads" settings below reach only 0.633 |
| Look-alikes stay near 0% on RCAEval and do not rise on synthetic test | **Yes** | 0.00 on RE1-OB and RE2-SS. Synthetic test falls from 0.043 to 0.014 |
| Open-set AUROC does not drop versus v0.2 | **Partly** | Up on all three RCAEval systems (+0.005 to +0.014). Down on synthetic test, 0.990 → 0.982, caused by the B veto (hybrid + A alone: 0.989) |
| Query p99 under 100 ms | **Yes** | 36 ms synthetic, ≤ 17 ms RCAEval |

## What did not help

1. **The reranker, as tuned, is a no-op on top-1.** With alpha = 0.75 and c = 1, a candidate the reranker ranks first scores at most 0.75/3 + 0.25/2 = 0.375. Darius's top-1 scores at least 0.375 + 0.25/(1 + its reranker rank), so it can never be displaced.

   Dev chose this setting because on synthetic data the magnitude reranker adds nothing: synthetic DTW-kNN R@1 is 0.933, below darius's 0.944. The result is the same order as v0.2 on every test set.

2. **Synthetic dev cannot see the reranker's value; real data can (exploratory, untuned).** Letting the reranker fully order darius's shortlist (alpha = 0), while keeping darius's gate:

   | | v0.2 | DTW orders top 5 | DTW orders top 10 | DTW-kNN |
   | --- | --- | --- | --- | --- |
   | RE1-OB R@1 | 0.952 | 0.968 | 0.984 | 0.984 |
   | RE1-SS R@1 | 0.672 | 0.776 | 0.760 | 0.752 |
   | RE2-SS R@1 | 0.567 | 0.622 | 0.633 | 0.656 |

   - These rows were run after seeing RCAEval and are not defaults.
   - Look-alike rejection is untouched because the gate is darius's.
   - DTW beats Euclidean as the leader on real data (RE1-SS: 0.776 vs 0.712; RE2-SS: 0.622 vs 0.556), the opposite of dev's narrow preference. The RE1 single-window diagnostics (Euclidean ≈ DTW) did not carry over to shortlist reranking.

3. **Extra B on its own does not work on synthetic data** (look-alikes pass 1.00, AUROC 0.478). In raw z-space, the nearest unlabelled window to a strong alert is usually a near-zero normal window, so the ratio mostly measures the alert's own size.

   On RCAEval it does reject look-alikes (DTW-kNN: 0.56 / 0.98 → 0.00 / 0.00 passing). It still lets 38–82% of never-labelled fault types through.

4. **Extra A costs R@5 on RE2-SS** (0.944 → 0.922) while improving R@1 slightly everywhere.

## A gap these runs exposed (it was there in v0.2 too)

At each RCAEval system's own τ, every darius variant lets **65–87% of never-labelled fault types through as "repeats"**, with open-set AUROC of 0.58–0.72. darius rejects normal traffic (0% look-alikes), but on real data it does not tell a *new* fault from a *known* one.

On synthetic data the same number is 3–6%. The synthetic fault types are more distinct from each other than real cpu / memory / disk / delay / loss faults on one service.

## Next (v0.4)

1. **Tune on real data.** Hold one RCAEval system out as the dev split (e.g. tune on RE1-OB, score RE1-SS and RE2-SS). The synthetic dev split cannot choose reranker weights because it lacks the magnitude structure that makes the reranker useful.
2. **Work on new-vs-known separation.** For example, require the best incident to beat the second-best fault *type* by a margin, or calibrate τ per fault type.

---

# v0.4: tuned on real data, plus a novelty term

Numbers: [results/v04/report.md](../results/v04/report.md) (raw: `results/v04/v04.json`).

## What changed

- **Real dev split.** Every v0.4 parameter is chosen on **RE1-OB** (Online Boutique, leave-one-case-out). RE1-SS and RE2-SS (Sock Shop, a different application) and the synthetic test fleet are only scored.

  Caveat: RE1-OB and RE1-SS were used for the v0.2 delta-weight diagnostics, and RE2-SS results had been looked at in v0.2 and v0.3 (never tuned on). RE2-SS remains the cleanest test.

- **Novelty term:** `decision -= gamma · d_best / ‖z_alert‖`, where `d_best` is the reranker distance to the closest shortlisted incident. It is the relative magnitude-aware mismatch, and needs no fault-type labels.

- **Tuning, in order:**
  1. Reranker kind, K, alpha and c, by RE1-OB MRR.
  2. Background penalty, beta, gamma and ratio_max, by the RE1-OB objective, with RE1-OB repeat-pass ≥ 0.88.
  3. The product's self-calibrated threshold must still pass ≥ 85% of repeats on the synthetic **dev** fleet (seed 7).

**Why step 3 exists (added after the first v0.4 run):** the unconstrained RE1-OB pick (penalty 0, beta 0.25, gamma 4, ratio_max 1.25) looked good on RCAEval's label-based threshold. Under the product's self-calibrated threshold it passed only **46%** of synthetic test repeats.

RE1-OB has almost no anomalous unlabelled windows, so it cannot exercise the product's threshold mechanism. I saw the failure on the synthetic test fleet and in the demo, then added the constraint, measured on the synthetic dev fleet only. 85 RE1-OB settings failed it before one passed.

**Chosen (now the defaults):**

| Setting | Value |
| --- | --- |
| Reranker | `dtw`, K = 20, alpha = 0.25, c = 5 |
| Background penalty | 1.0 |
| beta | 0.5 |
| gamma | 2.0 |
| ratio_max | 1.25 |

## Results

| Held out | v0.3 default | v0.4 | DTW-kNN |
| --- | --- | --- | --- |
| RE1-SS R@1 / R@5 / cross-svc R@1 | 0.704 / 0.952 / 0.584 | **0.768** / 0.928 / **0.608** | 0.752 / 0.936 / 0.608 |
| RE1-SS open-set AUROC / new faults pass | 0.582 / 0.87 | **0.680** / 0.85 | 0.684 / 0.59 |
| RE2-SS R@1 / R@5 / cross-svc R@1 | 0.578 / 0.922 / 0.567 | **0.622** / 0.933 / **0.622** | 0.656 / 0.944 / 0.611 |
| RE2-SS open-set AUROC / new faults pass / look-alikes | 0.634 / 0.84 / 0.00 | 0.616 / **0.74** / 0.00 | 0.607 / 0.73 / 0.98 |
| Synthetic test R@1 / open-set AUROC / look-alikes | 0.956 / 0.982 / 0.014 | 0.933 / 0.952 / 0.014 | 0.933 / 0.912 / 0.436 |
| Synthetic test repeats passing the self-calibrated τ | 0.90 | **0.81** | - |
| p99 query latency (RE1-SS / RE2-SS / synthetic) | 3 / 6 / 41 ms | 6 / 11 / 56 ms | 13 / 23 / 141 ms |

RCAEval thresholds are each system's own p10 repeat score. A threshold carried over from RE1-OB passes 72% of RE2-SS repeats; per-deployment calibration is still needed.

## What helped, what did not

1. **The real dev split chose a reranker that actually moves results.**
   - Setting: DTW, top 20, darius weight 0.25, against synthetic dev's 0.75.
   - R@1: +6.4 points on RE1-SS (now above DTW-kNN), +4.4 on RE2-SS.
   - Cross-service R@1 on RE2-SS (0.622) now beats DTW-kNN (0.611).
   - Cost: R@5 drops on RE1-SS (0.952 → 0.928) and on synthetic (0.989 → 0.967), because the reranker now reorders deeper.

2. **The novelty term is mixed on held-out data.** Open-set AUROC with and without it:

   | | Without | With |
   | --- | --- | --- |
   | RE1-SS | 0.593 | 0.680 (+0.087) |
   | RE2-SS | 0.646 | 0.616 (−0.030) |
   | Synthetic | 0.976 | 0.952 (−0.024) |

   It does cut never-labelled fault types passing on RE2-SS (0.79 → 0.74). New-vs-known on real data is still mostly unsolved: 74–85% of never-labelled RCAEval fault types clear the threshold.

3. **The RE2-SS R@1 target (0.656) is still not met.** It reached 0.622.

4. **The synthetic fleet regresses:**
   - R@1: 0.956 → 0.933.
   - Open-set AUROC: 0.982 → 0.952.
   - Self-calibrated repeat-pass: 0.90 → 0.81. In the product, about one repeat in five is called "may be new", against one in ten before.

   The demo shows exactly this: its real repeat (INC-008) ranks first but misses the threshold (decision −0.21 < τ −0.11).

   **If your fleet behaves more like the simulator than like RCAEval, set `novelty_gamma = 0`.** Without the term, synthetic self-calibrated repeat-pass is 0.87 and open-set AUROC is 0.976.

## Bugs found and fixed while doing this

- **Self-calibration ignored the v0.3/v0.4 scoring.** The engine's calibration sample had no raw z windows or sizes, so the reranker, magnitude and novelty terms silently dropped out of the threshold. In v0.3 the product calibrated on v0.2-style scores while live alerts used the full scoring. Calibration windows now carry z and size, and a test covers it.
- **Late z-score steps were lost across midnight.** When one service crossed midnight first, the seal flushed every service's z series for that day. Later steps from slower services went into a new in-memory array that hid the flushed file. Day lookups and flushes now merge memory and disk.
- **A race between background calibration and labelling** ("dictionary changed size during iteration"). Calibration and the query path now take a snapshot of incidents and the library under the store lock.

## Next

- Measure the product's threshold mechanism on real data. RCAEval has no anomalous unlabelled windows; a longer real recording with deploys and traffic swings would let self-calibration be tested where it matters.
- New-vs-known separation is the main open problem. The novelty term helped on one real system and hurt on the other.
