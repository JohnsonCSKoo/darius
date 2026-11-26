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

---

# v0.5: multi-week replays on real recordings (GAIA, OpenRCA)

Numbers: [results/v05/report.md](../results/v05/report.md) (raw: `results/v05/replay.json`, one JSON per run in `results/v05/runs/`).

v0.4 left one question open: does the product's own threshold work on a long real recording? RCAEval clips are 70 minutes long and have no anomalous unlabelled history, so they cannot test it. v0.5 replays multi-week public recordings through the real engine. Nothing was tuned on them; the defaults are still v0.4's.

## How the replay works

`darius bench-replay` streams each recording through `Engine` in time order. Watermark ingest, the daily seal, compaction, the incident library and self-calibration all run as they would live.

- **Alert:** every fault is queried 240 s after it starts, on its own service.
- **Label:** every fault is labelled 600 s after it ends, as if an operator closed the ticket.
- **Held-out types:** one run per fault type never labels that type, so every occurrence of it is a new failure. Types with fewer than 4 occurrences are not held out.
- **Look-alikes:** events the dataset itself marks as benign are queried and never labelled.
- **Background alerts:** 8 random times a day on a random service, kept only when the newest window has peak |z| ≥ 3 and no fault is within an hour. This is what an anomaly alert would fire on.
- **Threshold:** self-calibration runs when the first labels exist and at each daily seal. Every scoring variant gets its own τ from the same sample.
  - The live engine also recalibrates after every label. On GAIA (about 23 labels a day), doing that cost more than the rest of the replay put together.
- **Excluded:** alerts whose window has no data at all (z = 0 everywhere, just after a recording gap). These are counted separately: 1 on GAIA, 1 on Bank, 2 per Market cloudbed.

**Recordings:**

| Recording | Span | Services | Labelled faults | Notes |
| --- | --- | --- | --- | --- |
| GAIA MicroSS | 62 days (1 Jul–31 Aug 2021) | 10 | memory 1,367; file moving 79; access denied 35 | 29 "normal memory freed" look-alikes. About 10 days of gaps. Logs for every service only in August. CPU faults (~3 s bursts) dropped. |
| OpenRCA Bank | 22 days, 10 of them recorded | 14 | 136 of 8 types | Fault end not given; taken as start + 10 min |
| OpenRCA Market cloudbed-1 / -2 | 2 days each | 48 pods and nodes | 70 / 78 of 15 types | Service-level faults alert on the service's first pod |

The datasets have no per-service latency. darius's 8 slots carry container or host signals (CPU, memory, packets in/out, disk reads/writes, drops or errors, filesystem use); the mapping is in `bench/recordings.py`. Logs are capped at 10 lines per service per 10 s step and truncated to 200 characters.

## Results

All variants share one store per run; they differ only in scoring and in their own self-calibrated τ. "Right and pass" means the top match has the right fault type and clears τ.

| | GAIA (62 d) | Bank (22 d) | Market-1 (2 d) | Market-2 (2 d) |
| --- | --- | --- | --- | --- |
| Repeats queried | 1,469 | 128 | 53 | 63 |
| R@1: v0.4 default / v0.3 / DTW-kNN | 0.961 / 0.969 / 0.951 | 0.312 / 0.312 / 0.297 | **0.396** / 0.283 / 0.396 | **0.365** / 0.206 / 0.365 |
| Right and pass: v0.4 default | **0.32** | 0.07 | 0.09 | 0.03 |
| Right and pass: v0.4 without novelty | **0.79** | 0.12 | 0.25 | 0.17 |
| Right and pass: v0.3 default | 0.79 | 0.12 | 0.23 | 0.13 |
| New failures passing: v0.4 / without novelty | 0.17 / 0.13 | 0.13 / 0.18 | 0.02 / 0.46 | 0.03 / 0.43 |
| Open-set AUROC: v0.4 / without novelty | 0.868 / **0.960** | 0.616 / 0.625 | 0.725 / 0.708 | 0.691 / 0.626 |
| Look-alikes passing: v0.4 / without novelty | 0.18 / 0.32 | - | - | - |
| Background alerts passing: v0.4 | 0.03 | 0.12 | 0.18 (n=11) | 0.00 (n=10) |

## What these runs show

1. **The v0.4 novelty term is the wrong default for the product.** Under the product's own threshold it rejects most real repeats on every recording.
   - Right-and-pass with and without it: 0.32 vs 0.79 (GAIA), 0.07 vs 0.12 (Bank), 0.09 vs 0.25 and 0.03 vs 0.17 (Market).
   - On GAIA it even lets slightly more never-seen faults through (0.17 vs 0.13), and open-set AUROC falls from 0.960 to 0.868. On Bank, AUROC is 0.616 with it and 0.625 without.
   - It helps open-set AUROC only on Market (+0.02, +0.07). There it does so by rejecting nearly everything, new and known alike (2–3% of new failures and 3–9% of repeats pass).
   - It does reject more benign look-alikes on GAIA (0.18 vs 0.32 pass).
   - These recordings are test data, so I have not changed the default. `novelty_gamma = 0` is the setting these numbers support.

2. **Ranking holds up over two months on GAIA, but not on Bank or Market.**
   - GAIA: R@1 stays at 0.96 from week 1 to week 9, with a library of 1,481 incidents (47,697 windows).
   - Bank and Market: the right fault type ranks first only 21–40% of the time, against 8 and 15 types. DTW-kNN does no better.
   - These are host-level and container metrics without latency; network faults in particular barely move them. Per-type R@1 on Bank ranges from 0.50 (high CPU) to 0 (JVM OOM, disk space).
   - v0.4's DTW reranker clearly beats v0.3 on Market (0.40 vs 0.28, 0.37 vs 0.21), consistent with v0.4's RCAEval result.

3. **On real long recordings, background contrast and the ratio veto stop separating repeats from history.** On GAIA, right-and-pass falls from 0.37 in week 1 to 0.01 in week 2, then partly recovers (0.15–0.57).
   - A trace of the first 8 days shows why. Repeats match their incident at 0.90–0.99, but the best unlabelled history window matches nearly as well (0.85–0.99), so the contrast is close to 0.
   - In the full run, 62% of Bank repeats are vetoed as "closer to normal history".
   - The history windows that win are not faults:
     - A memory reading flickering by 0.026 on a service whose memory barely moves.
     - A lasting +0.08 memory step with no logged fault.
     - The first samples after a recording gap.
   - Metric vectors are normalised to unit length, so a small flicker has the same direction as a +0.12 memory fault. The magnitude term protects library scores from this, but not the background score.

4. **Robust z-scores saturate in normal operation on real data.** These steps are outside every fault window (±1 h):

   | Recording | Role | At the ±8 clip | \|z\| ≥ 3 |
   | --- | --- | --- | --- |
   | GAIA | CPU | 19% | 32% |
   | GAIA | memory | 5% | 22% |
   | Bank | inbound packets | 37% | 54% |
   | Bank | filesystem use | 17% | 27% |

   - The scale is the within-hour MAD of the comparison hours. These containers are quiet within an hour but shift level between hours and days (restarts, memory growth).
   - Once a week of history exists, the baseline prefers the same hour last week, so a level shift stays at the clip for hours.
   - An offline check: also counting the spread between the comparison hours' medians cuts normal |z| ≥ 3 from 9.8% to 7.2% (GAIA, all roles) and from 23.7% to 15.9% (Bank). Faults reaching |z| ≥ 3 drop from 84% to 83% and from 96% to 91%. That's a direction, not a fix.

5. **Self-calibration behaves as designed, but what it calibrates against is the problem.**
   - After the first day, τ on GAIA stays between −0.41 and −0.16 for two months, and on Bank between −2.5 and −0.57.
   - Bank's last calibration set τ = −100: more than 95% of its sample was vetoed, so for that day the gate was the veto alone.
   - 60 of GAIA's 61 calibrations used anomalous unlabelled windows.
   - Background alerts rarely pass (GAIA 3%, Bank 12%).
   - Because of points 3 and 4, those anomalous unlabelled windows look as much like incidents as real repeats do, so a τ that rejects them rejects repeats too.

6. **Query latency at two months is over the 100 ms target.** p99 is 165 ms at 1.3 M windows (GAIA), against 50 ms at 0.6 M (Bank). The history scan is linear in windows; the weekly thinning keeps only every third normal window, so a longer retention would need IVF on the merged weeks (each service-week stays under the 20,000-row IVF cutoff and is scanned flat) or more scan threads.

## Engineering at two months

| | GAIA (62 days, 10 services) |
| --- | --- |
| History | 1.30 M windows in 214 segments, 60.3 B RAM per window (78.5 MB), 1.08 GB on disk |
| z-series | 84 MB on disk |
| Incident library | 47,697 windows, 2,030 B each (97 MB) |
| Replay wall time | 5.5 h for 62 days with 14 replays sharing 16 threads; ingest alone takes 20 min (4.5 M samples, 25 M log lines) |
| Query latency, measured alone | p50 139 ms, p99 165 ms (1.29 M windows) |
| Bank query latency, measured alone | p50 32 ms, p99 50 ms (0.63 M windows) |

Latency recorded inside the replays (p50 180–300 ms) is inflated by 14 parallel replays and is not quoted as product latency.

## Bugs found and fixed

The first four affect every deployment, not only these benchmarks.

- **Self-calibration used the wrong score.** τ was the 95th percentile of the top match's contrast score, but the gate compares τ with the *decision* (contrast, minus the novelty term, with veto). The product was stricter than every benchmark measured. The v0.4 demo miss (INC-008 ranked first but "no confident match") was this bug: with the fix, the demo matches INC-008 at 0.49. Calibration now scores samples exactly like live alerts, and a test checks τ against a quantile of decisions.
- **Missing samples became zeros in the seasonal baseline.** An hour with a scrape gap produced a baseline near 0, so real values after it z-scored at the clip. Baseline statistics now ignore missing samples. A role needs data in half an hour's steps, and otherwise falls back to the next seasonal tier. Covered by a test.
- **Live queries were 10–100× slower than the benchmarks measured.**
  - Every lookup of a stored z window reopened a file.
  - After a cross-service seal, every lookup copied a whole day.
  - The hot tier was re-stacked on almost every alert.
  - The segment scan index was rebuilt on the first alert after each seal.
  - Fixes: flushed days are now cached in RAM; z windows are gathered in one vectorised call per service-day; the hot tier lives in growable arrays that queries read without copying; and the index is rebuilt at seal time. DTW has a numba kernel (about 7× faster, identical to 4e-6).
  - Result on GAIA, measured alone: query p50 went from 67 ms to 27 ms over a 4-day store.
- **Labelling rewrote the whole hot tier to disk.** That's up to a day of windows per label. A label now persists only the incidents and the library.
- **Benchmark harness:** queries during recording gaps, and a fault type name containing "/", are now handled.

The v0.2–v0.4 RCAEval and synthetic tables were produced before the missing-sample fix and were not regenerated. Synthetic data has no missing samples, so it is unaffected. RCAEval series with gaps may shift slightly.

## Next

1. **Set `novelty_gamma = 0` as the default**, or keep the term only for the ranking, not for the gate. This is the single change these numbers support.
2. **Apply the magnitude term to background hits too**, so a 0.03 flicker cannot cancel a 0.12 memory fault. Segments already store each window's peak |z|, which can stand in for its size.
3. **Fix the z scale for quiet-then-shifting metrics.** Count between-period spread, and adapt the level after a sustained shift (a deploy or restart).
4. **Exclude gap-edge windows** from history search and calibration.
5. **Re-run this replay after each change.** It is now the benchmark that exercises the product's threshold, on GAIA, Bank and Market.
