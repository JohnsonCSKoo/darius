# Findings

The settings were worked out in numbered rounds of experiments, 2 to 10. They are not releases. The recorded results and the benchmark code call round N `v0.N` and keep it in `results/v0N/`.

# Round 2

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

Round 2 therefore calibrates per deployment, with no extra labels:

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

**Next step (round 3):** add a magnitude-aware rerank of the top incidents, e.g. Euclidean on the z-windows of the top 20. Choose it on the synthetic dev split and check it on RCAEval.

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

| | round 1 | Round 2 |
| --- | --- | --- |
| RAM per window | 64.5 B (missed an 8 B int64 timestamp array) | 60.3 B (uint32 timestamps, no IVF order or centroids on flat segments) |
| Query p99, 140 daily segments | 164 ms (per-segment loop) | 64 ms (FlatView, one numba scan across all flat segments) |
| Query p99, 90 segments | 108 ms | 48 ms |
| History-only retrieval, exact vs compressed | — | identical: R@5 0.922 both, AUROC 0.940 vs 0.942 |

Throughput numbers in the round 2 report were measured while the RCAEval benchmark ran on the same machine, so they are lower than round 1's (176k vs 293k windows/s for featurization).

---

# Round 3: darius gates, a magnitude-aware reranker orders the shortlist

Numbers: [results/report.md](../results/report.md) (round 3 section), [results/rcaeval-re1/rcaeval.md](../results/rcaeval-re1/rcaeval.md), [results/rcaeval-re2/rcaeval.md](../results/rcaeval-re2/rcaeval.md), plus the untuned exploration in `results/rcaeval-re*/rcaeval_v3_explore.md`.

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
2. beta, by the round 2 objective.
3. ratio_max, by the round 2 objective.
4. Default variant, by the round 2 objective.

**One rule change, disclosed:** the round 2 objective assumes about 90% of dev repeats pass τ (τ is their p10). A veto can only remove passes, so the objective could not see B's cost. Unconstrained, dev picked ratio_max = 1.0, which keeps only 81% of dev repeats.

I added "dev repeat-pass ≥ 0.88" as an eligibility rule. The cost was visible on dev, but I only noticed it because the synthetic test showed it, so the rule was added after seeing the test numbers. With the rule, dev picks ratio_max = 1.25 and the "everything" variant.

## Results

R@1 / open-set AUROC / look-alikes passing τ:

| Variant | Synthetic test | RE1-OB | RE1-SS | RE2-SS |
| --- | --- | --- | --- | --- |
| darius round 2 | 0.944 / 0.990 / 0.043 | 0.952 / 0.710 / 0.00 | 0.672 / 0.577 / n/a | 0.567 / 0.625 / 0.00 |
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
| RE2-SS R@1 reaches DTW-kNN's 0.656 | **No** | Default 0.578 (round 2: 0.567). Even the untuned "reranker leads" settings below reach only 0.633 |
| Look-alikes stay near 0% on RCAEval and do not rise on synthetic test | **Yes** | 0.00 on RE1-OB and RE2-SS. Synthetic test falls from 0.043 to 0.014 |
| Open-set AUROC does not drop versus round 2 | **Partly** | Up on all three RCAEval systems (+0.005 to +0.014). Down on synthetic test, 0.990 → 0.982, caused by the B veto (hybrid + A alone: 0.989) |
| Query p99 under 100 ms | **Yes** | 36 ms synthetic, ≤ 17 ms RCAEval |

## What did not help

1. **The reranker, as tuned, is a no-op on top-1.** With alpha = 0.75 and c = 1, a candidate the reranker ranks first scores at most 0.75/3 + 0.25/2 = 0.375. Darius's top-1 scores at least 0.375 + 0.25/(1 + its reranker rank), so it can never be displaced.

   Dev chose this setting because on synthetic data the magnitude reranker adds nothing: synthetic DTW-kNN R@1 is 0.933, below darius's 0.944. The result is the same order as round 2 on every test set.

2. **Synthetic dev cannot see the reranker's value; real data can (exploratory, untuned).** Letting the reranker fully order darius's shortlist (alpha = 0), while keeping darius's gate:

   | | round 2 | DTW orders top 5 | DTW orders top 10 | DTW-kNN |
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

## A gap these runs exposed (it was there in round 2 too)

At each RCAEval system's own τ, every darius variant lets **65–87% of never-labelled fault types through as "repeats"**, with open-set AUROC of 0.58–0.72. darius rejects normal traffic (0% look-alikes), but on real data it does not tell a *new* fault from a *known* one.

On synthetic data the same number is 3–6%. The synthetic fault types are more distinct from each other than real cpu / memory / disk / delay / loss faults on one service.

## Next (round 4)

1. **Tune on real data.** Hold one RCAEval system out as the dev split (e.g. tune on RE1-OB, score RE1-SS and RE2-SS). The synthetic dev split cannot choose reranker weights because it lacks the magnitude structure that makes the reranker useful.
2. **Work on new-vs-known separation.** For example, require the best incident to beat the second-best fault *type* by a margin, or calibrate τ per fault type.

---

# Round 4: tuned on real data, plus a novelty term

Numbers: [results/v04/report.md](../results/v04/report.md) (raw: `results/v04/v04.json`).

## What changed

- **Real dev split.** Every round 4 parameter is chosen on **RE1-OB** (Online Boutique, leave-one-case-out). RE1-SS and RE2-SS (Sock Shop, a different application) and the synthetic test fleet are only scored.

  Caveat: RE1-OB and RE1-SS were used for the round 2 delta-weight diagnostics, and RE2-SS results had been looked at in round 2 and round 3 (never tuned on). RE2-SS remains the cleanest test.

- **Novelty term:** `decision -= gamma · d_best / ‖z_alert‖`, where `d_best` is the reranker distance to the closest shortlisted incident. It is the relative magnitude-aware mismatch, and needs no fault-type labels.

- **Tuning, in order:**
  1. Reranker kind, K, alpha and c, by RE1-OB MRR.
  2. Background penalty, beta, gamma and ratio_max, by the RE1-OB objective, with RE1-OB repeat-pass ≥ 0.88.
  3. The product's self-calibrated threshold must still pass ≥ 85% of repeats on the synthetic **dev** fleet (seed 7).

**Why step 3 exists (added after the first round 4 run):** the unconstrained RE1-OB pick (penalty 0, beta 0.25, gamma 4, ratio_max 1.25) looked good on RCAEval's label-based threshold. Under the product's self-calibrated threshold it passed only **46%** of synthetic test repeats.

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

| Held out | round 3 default | Round 4 | DTW-kNN |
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

- **Self-calibration ignored the round 3/round 4 scoring.** The engine's calibration sample had no raw z windows or sizes, so the reranker, magnitude and novelty terms silently dropped out of the threshold. In round 3 the product calibrated on round 2-style scores while live alerts used the full scoring. Calibration windows now carry z and size, and a test covers it.
- **Late z-score steps were lost across midnight.** When one service crossed midnight first, the seal flushed every service's z series for that day. Later steps from slower services went into a new in-memory array that hid the flushed file. Day lookups and flushes now merge memory and disk.
- **A race between background calibration and labelling** ("dictionary changed size during iteration"). Calibration and the query path now take a snapshot of incidents and the library under the store lock.

## Next

- Measure the product's threshold mechanism on real data. RCAEval has no anomalous unlabelled windows; a longer real recording with deploys and traffic swings would let self-calibration be tested where it matters.
- New-vs-known separation is the main open problem. The novelty term helped on one real system and hurt on the other.

---

# Round 5: multi-week replays on real recordings (GAIA, OpenRCA)

Numbers: [results/v05/report.md](../results/v05/report.md) (raw: `results/v05/replay.json`, one JSON per run in `results/v05/runs/`).

**Correction (round 6):** the GAIA column below counts 215 repeat alerts that fired inside recording gaps, with no data in the 5 minutes before the alert. Without them, GAIA R@1 is 0.965, and right-and-pass is 0.21 for the round 4 default and 0.78 without the novelty term. See round 6, "Bugs found and fixed". Bank and Market are unaffected.

Round 4 left one question open: does the product's own threshold work on a long real recording? RCAEval clips are 70 minutes long and have no anomalous unlabelled history, so they cannot test it. Round 5 replays multi-week public recordings through the real engine. Nothing was tuned on them; the defaults are still round 4's.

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
| R@1: round 4 default / round 3 / DTW-kNN | 0.961 / 0.969 / 0.951 | 0.312 / 0.312 / 0.297 | **0.396** / 0.283 / 0.396 | **0.365** / 0.206 / 0.365 |
| Right and pass: round 4 default | **0.32** | 0.07 | 0.09 | 0.03 |
| Right and pass: round 4 without novelty | **0.79** | 0.12 | 0.25 | 0.17 |
| Right and pass: round 3 default | 0.79 | 0.12 | 0.23 | 0.13 |
| New failures passing: round 4 / without novelty | 0.17 / 0.13 | 0.13 / 0.18 | 0.02 / 0.46 | 0.03 / 0.43 |
| Open-set AUROC: round 4 / without novelty | 0.868 / **0.960** | 0.616 / 0.625 | 0.725 / 0.708 | 0.691 / 0.626 |
| Look-alikes passing: round 4 / without novelty | 0.18 / 0.32 | - | - | - |
| Background alerts passing: round 4 | 0.03 | 0.12 | 0.18 (n=11) | 0.00 (n=10) |

## What these runs show

1. **The round 4 novelty term is the wrong default for the product.** Under the product's own threshold it rejects most real repeats on every recording.
   - Right-and-pass with and without it: 0.32 vs 0.79 (GAIA), 0.07 vs 0.12 (Bank), 0.09 vs 0.25 and 0.03 vs 0.17 (Market).
   - On GAIA it even lets slightly more never-seen faults through (0.17 vs 0.13), and open-set AUROC falls from 0.960 to 0.868. On Bank, AUROC is 0.616 with it and 0.625 without.
   - It helps open-set AUROC only on Market (+0.02, +0.07). There it does so by rejecting nearly everything, new and known alike (2–3% of new failures and 3–9% of repeats pass).
   - It does reject more benign look-alikes on GAIA (0.18 vs 0.32 pass).
   - These recordings are test data, so I have not changed the default. `novelty_gamma = 0` is the setting these numbers support.

2. **Ranking holds up over two months on GAIA, but not on Bank or Market.**
   - GAIA: R@1 stays at 0.96 from week 1 to week 9, with a library of 1,481 incidents (47,697 windows).
   - Bank and Market: the right fault type ranks first only 21–40% of the time, against 8 and 15 types. DTW-kNN does no better.
   - These are host-level and container metrics without latency; network faults in particular barely move them. Per-type R@1 on Bank ranges from 0.50 (high CPU) to 0 (JVM OOM, disk space).
   - Round 4's DTW reranker clearly beats round 3 on Market (0.40 vs 0.28, 0.37 vs 0.21), consistent with round 4's RCAEval result.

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

- **Self-calibration used the wrong score.** τ was the 95th percentile of the top match's contrast score, but the gate compares τ with the *decision* (contrast, minus the novelty term, with veto). The product was stricter than every benchmark measured. The round 4 demo miss (INC-008 ranked first but "no confident match") was this bug: with the fix, the demo matches INC-008 at 0.49. Calibration now scores samples exactly like live alerts, and a test checks τ against a quantile of decisions.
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

The round 2–round 4 RCAEval and synthetic tables were produced before the missing-sample fix and were not regenerated. Synthetic data has no missing samples, so it is unaffected. RCAEval series with gaps may shift slightly.

## Next

1. **Set `novelty_gamma = 0` as the default**, or keep the term only for the ranking, not for the gate. This is the single change these numbers support.
2. **Apply the magnitude term to background hits too**, so a 0.03 flicker cannot cancel a 0.12 memory fault. Segments already store each window's peak |z|, which can stand in for its size.
3. **Fix the z scale for quiet-then-shifting metrics.** Count between-period spread, and adapt the level after a sustained shift (a deploy or restart).
4. **Exclude gap-edge windows** from history search and calibration.
5. **Re-run this replay after each change.** It is now the benchmark that exercises the product's threshold, on GAIA, Bank and Market.

---

# Round 6: the round 5 next steps, chosen on a dev split of the replays

Numbers: [dev, round 5 baseline](../results/v06/dev-v05/report.md), [dev, level-corrected baseline](../results/v06/dev-shift/report.md), [test, round 5 baseline](../results/v06/test-v05/report.md), [test, level-corrected baseline](../results/v06/test-shift/report.md). Raw: `replay.json` and `runs/` in each folder.

Round 5 ran every replay as test data and changed nothing. Round 6 acts on its next steps, so it needs replays to choose on. They are split first, and every setting is chosen on dev only.

| Split | Recordings | Repeats |
| --- | --- | --- |
| dev | GAIA weeks 1–4 (July, replayed for 28 days), OpenRCA Market cloudbed-1 | 584 + 53 |
| test | GAIA weeks 5–9 (August, from a full 62-day replay, queries from day 28 on), OpenRCA Bank, OpenRCA Market cloudbed-2 | 670 + 128 + 63 |

- The selection rule was written down before any round 6 replay finished: [results/v06/dev_protocol.md](../results/v06/dev_protocol.md).
- The choice was recorded in [results/v06/dev_choice.json](../results/v06/dev_choice.json) before any test replay was started.
- Test was scored once, with the chosen setting and the two settings it replaces, under both baselines.

**Selection score.** J = (repeats whose top match is the right type and pass τ) − (never-labelled failures that pass τ), at the product's own self-calibrated τ. It is Youden's J at the product's threshold, so it counts both mistakes the gate can make. The dev score is the mean J over GAIA-dev and Market-1.

## What changed

1. **The novelty term is out of the gate** (`novelty_gamma = 0`). The alternative, keeping it only to order alerts (`novelty_mode = "rank"`), gives the same gate and τ, so J cannot separate them. Dev open-set AUROC was 0.844 off vs 0.842 rank-only (0.841 vs 0.840 on the round 5 baseline), so the term is off. Every query result still reports `novelty`, and `novelty_mode = "rank"` remains available.
2. **The magnitude term now applies to history hits** (`history_magnitude = "size"`). Each stored window now keeps its pre-normalisation size as fp16 (2 B per window, on disk, memory-mapped; RAM per window unchanged at 60 B). History hits are discounted by exp(−β |log(size_alert / size_hit)|), as library hits already were. Windows stored before round 6 fall back to the peak |z| ratio.
   - This also fixes a bypass. A labelled incident's windows live both in the library and in the history segments. Only library hits had the magnitude term, and the two rankings are merged by taking the maximum, so the history copy carried the unadjusted score and the magnitude term mostly did nothing.
3. **Baseline level correction** (`baseline = "shift"`). When each of the last 3 complete hours sat more than 3 seasonal scales from its own seasonal baseline on the same side, that role's median becomes the median of those 3 hours. Deviations are always measured against the uncorrected seasonal baseline, so the correction lasts as long as the shift does and stops once the seasonal baseline catches up. A short fault is not absorbed (it needs 3 shifted hours), and the shift itself still shows for those 3 hours. Both constants were fixed before the first measurement and were not tuned.

**The baseline was measured offline first** (`scripts/zscale_probe.py`, dev split, [zscale_dev.json](../results/v06/zscale_dev.json)). The probe counts normal steps (no fault within an hour on that service) and alert windows:

| Dev recording, baseline | Normal steps with any \|z\| ≥ 3 | At the clip | Alert windows reaching \|z\| ≥ 3 | AUROC alert vs normal window, by size / by peak |
| --- | --- | --- | --- | --- |
| GAIA weeks 1–4, round 5 | 0.544 | 0.176 | 0.99 | 0.814 / 0.851 |
| GAIA weeks 1–4, between-hour spread | 0.398 | 0.138 | 0.95 | 0.806 / 0.836 |
| GAIA weeks 1–4, level correction | **0.250** | **0.049** | 0.98 | **0.926 / 0.931** |
| GAIA weeks 1–4, both | 0.175 | 0.037 | 0.94 | 0.904 / 0.905 |
| Market-1, round 5 | 0.548 | 0.197 | 0.97 | 0.819 / 0.808 |
| Market-1, between-hour spread | 0.519 | 0.191 | 0.96 | 0.820 / 0.808 |
| Market-1, level correction | 0.425 | 0.164 | 0.97 | 0.839 / 0.824 |
| Market-1, both | 0.396 | 0.158 | 0.96 | **0.846** / 0.826 |

Counting the spread between comparison hours does quiet normal steps, but it costs as much fault signal as it removes noise (AUROC falls on GAIA). Level correction was the only option that cut normal |z| ≥ 3 without losing separation, so it was the only one replayed.

The same probe on the test split was run after the choice, for the record ([zscale_test.json](../results/v06/zscale_test.json)):

| Test recording | Normal steps with any \|z\| ≥ 3: round 5 / level correction | Alert windows reaching \|z\| ≥ 3 | AUROC by size: round 5 / between / level / both |
| --- | --- | --- | --- |
| GAIA weeks 5–9 | 0.434 / **0.114** | 0.98 / 0.97 | 0.762 / 0.804 / 0.947 / **0.952** |
| Bank | 0.685 / 0.499 | 0.94 / **0.88** | 0.668 / 0.670 / 0.685 / 0.686 |
| Market-2 | 0.533 / 0.366 | 0.99 / 0.99 | 0.865 / 0.865 / 0.902 / 0.903 |

Level correction holds up on test. Two differences from dev:
- Between-hour spread helps on GAIA test (AUROC 0.762 → 0.804), where it hurt on dev.
- On Bank, level correction absorbs some faults: alerts reaching |z| ≥ 3 drop from 0.94 to 0.88. Bank faults have no recorded end (taken as 10 minutes), so some of them may be longer than 3 hours.

## Dev results

Each cell is the mean J over GAIA-dev and Market-1.

| Scoring | Round 5 baseline | Level-corrected baseline |
| --- | --- | --- |
| round 5 default (novelty in the gate) | 0.068 | 0.219 |
| novelty off | 0.228 | 0.320 |
| novelty off + history magnitude (size) | 0.227 | **0.332** |
| novelty off + history magnitude (peak) | 0.221 | 0.320 |

The choice was novelty off, history magnitude by size, and level correction. The size margin is small: +0.012 with level correction, −0.001 without it.

## Test results (scored once)

Mean J over GAIA-test, Bank and Market-2:

| Scoring | Round 5 baseline | Level-corrected baseline |
| --- | --- | --- |
| round 5 default | 0.079 (the round 5 product) | 0.235 |
| novelty off | 0.177 | 0.224 |
| **round 6 default** (novelty off + history magnitude) | 0.200 | **0.238** |

Per recording, round 5 product vs round 6 default:

| | GAIA weeks 5–9 | Bank | Market-2 |
| --- | --- | --- | --- |
| Repeats | 670 | 128 | 63 |
| R@1 | 0.981 → 0.982 | 0.312 → 0.312 | 0.365 → **0.381** |
| Right match and passes τ | 0.32 → **0.93** | 0.07 → 0.14 | 0.03 → 0.24 |
| New failures passing τ | 0.03 → 0.00 | 0.13 → 0.17 | 0.03 → **0.43** |
| J | +0.29 → **+0.93** | −0.06 → −0.03 | +0.00 → −0.19 |
| Open-set AUROC | 0.987 → 0.995 | 0.616 → 0.624 | **0.691** → 0.636 |
| Look-alikes passing τ | 0.00 → 0.17 (2 of 12) | - | - |
| Background anomaly alerts passing τ | 0.04 → 0.06 | 0.12 → 0.10 | 0.00 → 0.00 (n = 8–10) |

On GAIA, 93% of repeats in weeks 5–9 now come back with the right incident type and pass the product's own threshold, against 32% for round 5. Week by week it stays between 0.90 and 0.95.

## Where test agrees with dev, and where it does not

1. **Level correction: agrees.** With round 6 scoring, test J goes from 0.200 to 0.238. R@1 rises on every test recording (GAIA 0.981 → 0.982, Bank 0.305 → 0.312, Market-2 0.365 → 0.381), as it did on dev (GAIA 0.947 → 0.957, Market-1 0.396 → 0.472).
2. **History magnitude: agrees, and the gain is a little larger on test.** J +0.014 with level correction and +0.023 without (dev: +0.012 and −0.001).
3. **Taking novelty out of the gate: it helps one system and hurts another, on both splits; on test, with the new baseline, the two cancel.**
   - GAIA: right-and-pass rises from 0.76 to 0.92 and new failures passing falls from 0.03 to 0.01. J +0.18.
   - Market-2: right-and-pass rises from 0.05 to 0.22, but new failures passing jumps from 0.04 to 0.43. J −0.22.
   - Bank: no change in J (−0.03 both).
   - Mean test J with level correction: 0.235 with the term in the gate, 0.224 without it. Dev said +0.10 for taking it out. On the round 5 baseline, test still shows a gain (+0.10).
   - The term worked on Market by rejecting almost everything: with it, 17% of repeats pass (5% with the right type), and 4% of new failures.
4. **Rank-only vs off: test disagrees with dev.** Dev preferred off by 0.002 AUROC. On test, ranking-only has higher mean AUROC (0.764 vs 0.745 with level correction). That comes entirely from Market-2 (0.701 vs 0.625); on GAIA (0.983 vs 0.995) and Bank (0.608 vs 0.616) off is ahead. The dev rule chose off, and that stays the default; `novelty_mode = "rank"` is the setting to try on a system shaped like Market.

## What did not help

- **Between-hour spread in the z scale.** It reduced normal |z| ≥ 3 less than level correction did and cost fault signal (GAIA dev AUROC by window size 0.814 → 0.806). Both together were worse than level correction alone on GAIA (AUROC 0.904 vs 0.926) and only slightly better on Market-1 (0.846 vs 0.839). Not replayed.
- **Peak |z| as the size of a history window.** Dev J 0.320, the same as no history magnitude at all and below stored size (0.332). The fp16 size column is worth its 2 B.
- **Novelty for ranking only.** No dev AUROC gain (−0.001 to −0.002). See point 4 above for test.
- **History magnitude makes background alerts pass a little more often.** It lowers the normal-history score for every alert, not just repeats. On Market-1 dev, background anomaly alerts passing rose from 0.22 to 0.33 (n = 9). On test it is mixed (GAIA 0.07 → 0.06, Bank 0.08 → 0.10). On GAIA, look-alikes passing went from 1 of 12 to 2 of 12.
- **Nothing here improves ranking on host-level metrics.** R@1 on Bank and Market stays at 0.31–0.47, and on Market, 43–46% of never-labelled failure types still pass τ with the novelty term out of the gate. J on Market is negative under every round 6 setting. New vs known on systems without latency signals remains the main open problem.

## Query latency, measured alone

Measured with `scripts/latency_probe.py` after the replays, with nothing else running ([latency.json](../results/v06/latency.json)). The two scoring settings were interleaved on the same store.

| | GAIA (62 days) | Bank (22 days) |
| --- | --- | --- |
| Stored history windows | 1.11 M (round 5: 1.29 M) | 0.60 M (round 5: 0.63 M) |
| round 5 scoring, p50 / p99 | 135 / 152 ms | 36 / 51 ms |
| round 6 default, p50 / p99 | 135 / 153 ms | 35 / 50 ms |
| round 5 release (round 5 store), p50 / p99 | 139 / 165 ms | 32 / 50 ms |

- History magnitude costs nothing measurable: the stored sizes are read only for the 200 hits.
- The store is 14% smaller on GAIA. Weekly thinning keeps every window with peak |z| ≥ 3; with level correction, fewer normal windows reach that, so more of them are thinned.
- GAIA p99 is still over the 100 ms target.

## Bugs found and fixed

- **The magnitude term was bypassed for history hits** (see "What changed", item 2).
- **The published round 5 GAIA table counted 215 alerts that fired inside recording gaps.** In each case, no data at all reached the service in the 5 minutes before the alert. The replay code in the round 5 commit skips such alerts (it needs a window that closed within 2 minutes and has data), but the published round 5 runs were produced by an earlier revision that did not. The same code on the same cache (the round 6 runs with round 5 baseline and scoring) skips 223 repeat queries on GAIA, against 8 in the published runs.
  - Most of those alerts scored exactly 0, and a decision of 0 clears a slightly negative τ. So with the round 4 novelty term, which pushes real repeats below τ, they inflated right-and-pass.
  - Corrected round 5 GAIA numbers: R@1 0.961 → 0.965; right-and-pass for the round 4 default 0.32 → **0.21**; without the novelty term 0.79 → 0.78. The round 5 conclusion stands and is stronger.
  - Bank and Market have no such gaps and are unaffected. All round 6 numbers exclude these alerts, for every variant.

## Next

1. **New vs known on Market-like systems.** Never-labelled failures pass at 43–46% on Market. The novelty term held them to 2–6% only by rejecting almost every repeat too. A per-deployment choice between `novelty_mode` gate and rank, made by self-calibration rather than by hand, is the next experiment; the replay can measure it on dev first.
2. **Latency.** The history scan is still linear in windows. IVF on merged weeks, or more scan threads.
3. **Exclude gap-edge windows** from history search and calibration (round 5 item 4, not done).
4. **A held-out real system for ranking.** R@1 on host-level metrics has not moved since round 4.

# Round 7: self-calibrated strictness, trace roles, a held-out system, faster queries

Numbers: [dev scores](../results/v07/dev_scores.txt), [test scores](../results/v07/test_scores.txt), reports in [dev-base](../results/v07/dev-base/report.md), [dev-traces](../results/v07/dev-traces/report.md) and [test](../results/v07/test/report.md). Raw: `replay.json` and `runs/` in each folder.

Round 7 acts on the round 6 next steps. Every round 6 recording is now dev, and a system darius had never seen is the test set.

| Split | Recordings | Repeats |
| --- | --- | --- |
| dev | GAIA (all 9 weeks, one 62-day replay), OpenRCA Bank, Market cloudbed-1, Market cloudbed-2 | 1254 + 128 + 53 + 63 |
| test | OpenRCA Telecom (55 components, 3.8 days of data over 51 calendar days, 5 fault types) | 44 |

- The selection rule was written before any round 7 replay finished: [results/v07/dev_protocol.md](../results/v07/dev_protocol.md). Dev margins under 0.01 are ties, and on a tie the option with fewer changes wins.
- The choice was recorded in [results/v07/dev_choice.json](../results/v07/dev_choice.json) before Telecom was replayed. Until then only its structure had been looked at ([telecom_structure.md](../results/v07/telecom_structure.md)).
- Telecom was replayed once, with every variant, with and without trace roles.
- **Telecom is small.** One repeat moves J by about 0.02. Its result is read as a direction: it agrees with dev if the sign is the same, and disagrees if the sign is opposite by more than one repeat's worth.

Selection score: J as in round 6, the mean over the four dev recordings.

## What changed

1. **The engine now chooses how strict to be** (`novelty_mode = "auto"`, `novelty_gamma = 2.0`).
   - At each calibration it measures leave-one-out R@1 over its own incident library (`engine.library_recall`).
     - It takes up to the 60 most recent incidents that share their type with another incident.
     - Each one is queried with its own library window, at the point where its alert would fire, with its own incident and its service's ±6 h excluded.
   - Below 0.7, or with fewer than 5 such incidents, the novelty term goes in the gate (round 5 behaviour). At or above 0.7, it only orders alerts (round 6 behaviour).
   - The 0.7 cut, the 60 incidents and γ = 2.0 were fixed before the replays and not tuned.
2. **Queries are about twice as fast, with the same results** (see "Query latency").

Considered and not adopted: trace-derived latency and error roles (a tie on dev), leaving gap-edge windows out (a tie), and a longer level-correction window (it would not change the faults it was meant to recover).

## Dev results

Mean J over GAIA, Bank, Market-1 and Market-2:

| Variant | Base recordings | With trace roles (Bank, Market) |
| --- | --- | --- |
| round 6 default | 0.129 | 0.097 |
| novelty in the gate (round 5 behaviour) | 0.167 | 0.169 |
| **auto strictness** | **0.235** | 0.237 |
| gap edges out | 0.129 | 0.096 |
| auto strictness + gap edges out | 0.235 | 0.237 |

Per recording, round 6 default → auto strictness (base recordings):

| | GAIA | Bank | Market-1 | Market-2 |
| --- | --- | --- | --- | --- |
| Library LOO R@1 seen at calibration | 0.83–1.0 → rank | 0.22–0.40 → gate | 0.45 → gate | 0.33 → gate |
| R@1 | 0.970 | 0.312 | 0.472 | 0.381 |
| Right match and passes τ | 0.879 → 0.875 | 0.141 → 0.109 | 0.321 → 0.151 | 0.238 → 0.063 |
| New failures passing τ | 0.009 → 0.013 | 0.167 → 0.144 | 0.461 → **0.061** | 0.426 → **0.041** |
| J | +0.870 → +0.862 | −0.026 → −0.035 | −0.140 → **+0.090** | −0.188 → **+0.022** |
| Open-set AUROC | 0.986 → 0.989 | 0.624 → 0.611 | 0.714 → 0.715 | 0.636 → 0.705 |

- **Auto strictness picks the setting each system needed in round 6.** On GAIA the library tells its incidents apart (LOO R@1 0.83–1.0 once it can be measured), so the novelty term stays out of the gate. GAIA loses 0.008 J, all of it in week 1, while the library is still too small to measure and the gate is strict (right-and-pass 0.729 → 0.677). Weeks 2–9 are identical. On Bank and Market (LOO R@1 0.22–0.48) the term goes back in the gate.
- **The engine's own estimate tracks the replay's R@1.** Bank 0.22–0.40 against 0.31, Market 0.33–0.45 against 0.38–0.47, GAIA 0.83–1.0 against 0.97. It is measured without any labels beyond the ones the operator gave.
- **On Market the gain comes from strictness, not better matching.** Never-seen failures passing fall from 43–46% to 4–6%, but repeats passing with the right type fall too, to 6–15%. Darius on Market now mostly says "looks new". That is the honest answer when its library cannot tell its incidents apart, but it is not useful matching.
- On Bank, auto strictness is slightly worse (J −0.009), as the novelty term was in round 6.

## (b) Trace-derived latency and error roles

The rule, fixed before any replay used it ([traces.py](../src/darius/bench/traces.py)):
- Per component and 10 s step, the p50, p95 and p99 of span duration over the spans it served in the trailing 60 s.
- The fraction of non-OK spans goes in error_rate where spans carry a status (Market, Telecom; Bank has none).
- These values replace the slots on application components only: Bank app servers (8 of 14 components), Market pods (40 of 48 each), and Telecom docker containers (8 of 55).

**A correction to the Phase A report:** Bank's and Market's latency and error slots were not empty before. They held proxies: packets out, disk reads and JVM memory on Bank; network packets, disk I/O and receive errors on Market. Trace roles replace those proxies, so the comparison is traces against proxies, not traces against nothing.

With auto strictness, mean dev J with trace roles is 0.237 against 0.235 without. +0.002 is a tie, so trace roles were not adopted. Per recording:

| With auto strictness | Bank | Market-1 | Market-2 |
| --- | --- | --- | --- |
| R@1, proxies → traces | 0.312 → 0.289 | 0.472 → **0.358** | 0.381 → 0.413 |
| J, proxies → traces | −0.035 → **+0.035** | +0.090 → +0.040 | +0.022 → +0.010 |

The stated aim was R@1 on Bank and Market. It fell on two of three. Span latency at the pod is a different signal from the proxies, not a better one for telling these fault types apart. Most of these faults are host-level (node CPU, disk, memory) or JVM-level, where the proxies sit closer to the cause.

## (c) Bank faults absorbed by level correction

Checked first, before any replay, as the plan asked ([scripts/v07_fault_length.py](../scripts/v07_fault_length.py), [fault_length.json](../results/v07/fault_length.json)).
- 8 Bank faults reach |z| ≥ 3 under the round 5 baseline but not with level correction. All 8 are network faults.
- In every case, the round 5 |z| ≥ 3 came from memory or disk-fill levels that had already sat at |z| ≥ 3 for over 94% of the hour before the fault. The correction on those roles had been active for 47–96 h before the fault.
- The fault itself does not show in the mapped metrics. A longer `SHIFT_HOURS` would change none of the 8, so it was not replayed. `SHIFT_HOURS` stays 3.
- Fault durations can't be measured from these metrics: 60 of 128 faulted components were already at |z| ≥ 3 in the hour before. The 0.94 → 0.88 drop in round 6 was the correction removing a stale level, not a fault.

## (d) Gap-edge windows

Windows containing a step with no data in any role, after the 3-step carry, are now marked in the store (`edges.json`). With `gap_edges = "skip"` they are left out of history hits and of the calibration sample. On dev this changed nothing that matters:
- OpenRCA Bank and Market have no such gaps.
- On GAIA, J moved by −0.001 and background alerts passing by −0.007.

The marking stays (it costs a set of timestamps), and the default stays "keep".

## Test: OpenRCA Telecom (scored once)

**Without trace roles,** every variant gives the same J: +0.106.

| Telecom, base recording | Round 6 default | novelty in gate | auto strictness | gap edges out |
| --- | --- | --- | --- | --- |
| R@1 | 0.773 | 0.773 | 0.773 | 0.773 |
| Right match and passes τ | 0.136 | 0.136 | 0.136 | 0.136 |
| New failures passing τ | 0.030 | 0.030 | 0.030 | 0.030 |
| J | +0.106 | +0.106 | +0.106 | +0.106 |
| Open-set AUROC | 0.834 | 0.831 | **0.730** | 0.835 |
| Background alerts passing τ | 0 of 26 | 0 of 26 | 0 of 26 | 0 of 26 |

- **Ranking is good on Telecom.** 77% of repeats rank the right type first, well above Bank and Market (31–47%).
- **The ratio veto rejects almost every repeat.** 37 of 44 repeats are vetoed as "closer to unlabelled normal history than to the best incident", 28 of them with the right top match. The calibration sample is vetoed in the same way, which is why τ sits near −100 (the veto offset) for most of the replay.
  - The veto has been in the default since round 4, and none of the round 7 experiments touch it. That is why every variant ties.
  - It is worst on CPU faults: 16 of 17 are ranked right, and 16 of 17 are vetoed. Telecom's docker containers carry only two live roles (CPU and memory); the other six slots are constant. A CPU fault on one container is about as close to a normal CPU bump on another container as to the earlier CPU faults. In 33 of the 37 vetoes, the nearest unlabelled window is not near any fault, and it is usually on a different container.
- **The engine's own LOO estimate sits on the cut** (0.56–0.74 over the last 9 calibrations). Auto strictness switches between gate and rank from one day to the next. That changes nothing at the gate (the veto decides first), but it makes the confidence ordering inconsistent across days, and open-set AUROC drops from 0.834 to 0.730.

**With trace roles:**

Every variant again gives the same J, +0.318, against +0.106 without trace roles.

| Telecom, auto strictness | Base recording | With trace roles |
| --- | --- | --- |
| R@1 (DTW-kNN baseline) | 0.773 (0.773) | **0.818** (0.795) |
| Right match and passes τ | 0.136 | **0.364** |
| New failures passing τ | 0.030 | 0.045 |
| J | +0.106 | **+0.318** |
| Open-set AUROC (round 6 default) | 0.730 (0.834) | 0.842 (0.852) |
| Repeats vetoed | 37 of 44 | 26 of 44 |

All of the gain is on CPU faults in the docker containers, the only components the trace rule touches on Telecom:
- **CPU fault:** right top match 16 → 17 of 17, vetoed 16 → 5, right-and-pass 1 → **12**.
- **The other four types are unchanged or within one repeat:**
  - db connection limit: right-and-pass 1 → 0.
  - network loss, network delay and db close: no change.

On Telecom the containers had six constant slots, so trace latency filled roles that carried nothing. On Bank and Market it replaced live proxies.

## Where test agrees with dev, and where it does not

1. **Trace roles: test disagrees with dev in size, not in sign.**
   - On dev the gain was +0.002, a tie, so trace roles were not adopted. On Telecom it is +0.212, about nine repeats' worth.
   - The protocol's rule (opposite sign) does not call this a disagreement, but it should be read as one. On dev, the gain would have had to clear 0.01 to be adopted, and on Telecom the choice it made cost 0.21 J.
   - The two splits differ in what the slots held. On Bank and Market, trace latency replaced live proxy metrics, and R@1 fell on two of three. On Telecom's containers it filled six dead slots, and the veto stopped rejecting most CPU repeats.
   - The lesson is about the mapping, not the engine: **use span latency where a component has no live latency signal, and keep live proxies where it has them.** That rule was not tested on dev, so it is a hypothesis for round 8, not a result.
2. **Auto strictness: neither confirmed nor refuted.** Every variant gives the same J on Telecom, because the ratio veto decides before the novelty term does. Open-set AUROC, which does not select, is lower with auto strictness (0.730 vs 0.834 without traces, 0.842 vs 0.852 with them). The mode flipped from day to day because the library's R@1 sat on the cut.
3. **Gap edges out: agrees** (no effect on dev, none on test).
4. **The round 6 → round 7 default on an unseen system: no change in J** (+0.106 both). The gain on dev came from Market-like systems, and Telecom does not behave like Market: it ranks well (R@1 0.77) but vetoes.

## Query latency, measured alone

Measured with [scripts/v07_latency.py](../scripts/v07_latency.py) on an idle machine ([latency.json](../results/v07/latency.json)). The setup: GAIA, 62 days, 1.11 M history windows, 41,951 library windows and 1,481 incidents, with round 7 defaults.

A profile of the round 6 code put 66 of 136 ms in scoring the incident library and 45 ms in the flat history view. The RaBitQ scan itself took only about 8 ms. So neither of the two planned changes could help much:
- **More scan threads:** 1–16 threads gave p99 140–166 ms, with no gain past 2.
- **IVF over merged weekly segments:** it would only shorten the 8 ms scan.

Three changes remove work without changing the maths instead:
- **Library chaining:** each window of the library, which is scored in full on every query, is scored once. Before, its neighbours were gathered and de-duplicated about 600k times per query.
- **Flat-view distances:** computed in one compiled pass over the fp16 factors, bitwise equal to the old numpy expression, without float32 copies of 1.1M-row arrays.
- **Reranker:** an incident → rows index replaces `np.isin` over an object array.

| GAIA, 62 days | p50 | p99 |
| --- | --- | --- |
| round 6 code, 4 scan threads | 136 ms | 152 ms |
| round 7 code, 4 scan threads | **69 ms** | **79 ms** |
| round 7 code, 1 / 2 / 8 threads | 85 / 75 / 79 ms | 93 / 80 / 87 ms |

- Every probe query returned the same full result as the round 6 code.
- The library score is the same arithmetic per row, but BLAS can round one row's dot product differently depending on its position in the matrix (at most 1 float32 ulp). The old path already varied in the same way with which rows a query gathered.
- p99 is now under the 100 ms target. `DARIUS_SCAN_THREADS` stays 4.

## What did not help

- **Trace roles on Bank and Market.** R@1 fell on Bank (0.312 → 0.289) and Market-1 (0.472 → 0.358), and rose only on Market-2 (0.381 → 0.413). See (b). On Telecom, where they filled dead slots, they helped a lot (test J +0.212).
- **Leaving gap-edge windows out.** It had nothing to act on in OpenRCA, and almost nothing on GAIA.
- **A longer level-correction window for Bank.** The faults it would have recovered do not show in Bank's mapped metrics at all. See (c).
- **More scan threads, and IVF.** The scan was not where query time went.
- **Auto strictness on Telecom.** The library's LOO R@1 sat on the 0.7 cut, and the mode flipped from day to day.

## Bugs found and fixed

- **Market trace statuses.** The first version of the trace rule counted the textual statuses "OK" and "Ok" (about 1.2 M spans) as errors. It was caught while checking the aggregates, before any replay used them. The status check is now case-insensitive and has a test, and the caches were rebuilt.
- **The replay's per-day progress line repeats after a long gap** (the report marker advances one day per batch). Cosmetic: it only affects the log.

## Next

1. **The ratio veto on systems with few live roles.** On Telecom it rejects 37 of 44 repeats without trace roles, and 26 of 44 with them, most of them with the right match. Options: veto against the alert's own service only, or require a margin that scales with the number of live roles. Choose on dev; Telecom is now seen, and is dev from round 8 on.
2. **Trace latency only where a component has no live latency signal** (see "Where test agrees", item 1). This is a mapping rule for the loaders and for `ingest/` mapping, tested on dev first.
3. **Hysteresis on the strictness cut,** so a library at about 0.7 does not flip the mode daily.
4. **Matching on host-level systems** is still the main open problem. Bank and Market R@1 stay at 0.29–0.47 whatever fills the latency slots. A matcher-only benchmark built for "same fault type, not same shape" ([READ-Bench](https://huggingface.co/datasets/c3aiia3c/read-bench), 12 datasets with published baselines) would test the matcher apart from the gate. It needs a channel-agnostic feature path first, and its licence is non-commercial.

# Round 8: the veto, trace roles in dead slots, hysteresis (dev only so far)

Numbers: [dev scores](../results/v08/dev_scores.txt), reports in [dev-base](../results/v08/dev-base/report.md), [dev-traces](../results/v08/dev-traces/report.md) and [dev-deadtraces](../results/v08/dev-deadtraces/report.md). Raw: `replay.json` and `runs/` in each folder.

Round 8 acts on the round 7 next steps. Telecom, the round 7 test set, has been seen and is now dev. No unseen multi-day recording is left, so **this version has no test result yet**. Candidates for a new held-out set are in [test_candidates.md](../results/v08/test_candidates.md); nothing is scored as test until one is picked.

| Split | Recordings | Repeats |
| --- | --- | --- |
| dev | GAIA (62 days), OpenRCA Bank, Market-1, Market-2, Telecom; the four OpenRCA ones also with trace roles under two rules | 1254 + 128 + 53 + 63 + 44 |
| test | not picked | - |

- The protocol was written before any round 8 replay started: [results/v08/dev_protocol.md](../results/v08/dev_protocol.md). Selection is by mean J over the five recordings; margins under 0.01 are ties, and the simpler option wins a tie.
- The variant was chosen on the base recordings first, then the trace rule with that variant.
- The choice is in [results/v08/dev_choice.json](../results/v08/dev_choice.json).

## What changed

1. **Trace roles in dead slots only** (benchmark loaders). In the OpenRCA recordings, span-derived p50/p95/p99, and the error fraction where spans carry a status, now fill only the slots that are missing or constant on a component's first recorded day. Live proxies stay.
   - The rule is `bench.traces.dead_slots`: a slot is dead if it is finite on under 10% of the component's data steps, or constant, counting steps more than 1 h from its faults.
   - The recordings are cached as `<kind>+deadtraces`.
   - **Adopted by the protocol, but on one recording's strength.** See (b).
2. **Nothing changed in the engine's defaults.** The veto options and the hysteresis are in the code (`veto_scope`, `veto_live`, `veto_min_live`, `strict_band`), off by default. Results now report the alert's `live_roles`.

## (a) The ratio veto on alerts with few live roles

The options, fixed before the replays:
- **a1:** veto only against the alert's own service's unlabelled history.
- **a2:** veto limit 1.25 × √(8 / live roles).
- **a3:** no veto below 4 live roles.

A role is live if any |z| in the alert window exceeds 0.01; a dead role z-scores to exactly 0.

| Base recordings, J | GAIA | Bank | Market-1 | Market-2 | Telecom | Mean |
| --- | --- | --- | --- | --- | --- | --- |
| round 7 default | +0.862 | −0.035 | +0.090 | +0.022 | +0.106 | **0.209** |
| a1, own service | +0.869 | **−0.123** | +0.120 | +0.035 | +0.136 | 0.207 |
| a2, margin by live roles | +0.869 | −0.007 | +0.112 | +0.019 | +0.053 | 0.209 |
| a3, off below 4 live roles | +0.862 | −0.048 | +0.090 | +0.022 | +0.068 | 0.199 |

None of the three beats the round 7 default by 0.01, so the veto is unchanged. What happened on Telecom, the system the change was aimed at:
- **The vetoes did fall.** Repeats vetoed went from 37 of 44 to 22 (a1), 23 (a2) and 19 (a3). Under a3, none of the 16 CPU-fault repeats is vetoed any more.
- **τ rose to replace them.** With the veto, almost every calibration window was vetoed too, so τ sat near −100 (the veto offset). With fewer vetoes, τ settles at a real score (about −0.03 to −1), and the score gate rejects the same repeats: right-and-pass is 5–8 of 44, against 6 before.
- **So the veto was hiding the real problem.** On Telecom, unlabelled anomalous windows score as high as the real repeats, so a threshold at their 95th percentile rejects the repeats whichever check fires first.
- **On Bank, a1 is clearly worse, by the same mechanism.**
  - Vetoes fall (74 → 53 of 128 repeats), but the median τ rises from −0.95 to −0.35.
  - Right matches that escape the veto but miss τ go from 8 to 28.
  - Right-and-pass drops from 14 to 2.

**With trace roles, the picture differs.** On the all-slot trace store, a1 and a2 raise mean J by +0.028 and +0.025 (Telecom +0.09 and +0.05, Market-1 +0.06 and +0.02). The protocol chose the variant on the base recordings, so that is a candidate for the next version, not a round 8 change.

## (b) Trace latency only in dead slots

Mean J with the round 7 default:

| | GAIA | Bank | Market-1 | Market-2 | Telecom | Mean | Mean without Telecom |
| --- | --- | --- | --- | --- | --- | --- | --- |
| No traces | +0.862 | −0.035 | +0.090 | +0.022 | +0.106 | 0.209 | 0.235 |
| Every slot (round 7 rule) | +0.862 | +0.035 | +0.040 | +0.010 | **+0.318** | 0.253 | 0.237 |
| Dead slots only (round 8 rule) | +0.862 | −0.028 | +0.037 | +0.050 | **+0.318** | 0.248 | 0.230 |
| R@1 (none / every / dead) | 0.970 | 0.312 / 0.289 / 0.328 | 0.472 / 0.358 / **0.302** | 0.381 / 0.413 / 0.381 | 0.773 / 0.818 / 0.818 | | |

- **Both rules clear the 0.01 bar over no traces, and they tie with each other** (0.005 apart). By the protocol's tie-break, the dead-slot rule wins, since it replaces fewer slots.
- **The whole margin is Telecom's.** There, the two rules give the same recording: every slot on its containers was dead.
  - On Bank, Market-1 and Market-2, the dead-slot rule is slightly worse than no traces (mean J 0.020 vs 0.026).
  - Market-1 R@1 falls further than under the round 7 rule (0.472 → 0.302).
  - On Market, the rule keeps the live p50 proxy (packets out) and fills p95, p99 and the error slot. A packet count next to span percentiles is evidently a worse combination than either alone.
- **The hypothesis from round 7,** "span latency helps where a slot is dead and hurts where it replaces a live proxy", is **half supported.** It helps where everything was dead (Telecom). Where slots are only partly dead (Market), filling them did not help.

## (c) Hysteresis on the strictness cut

- **The band (strict below 0.65, relax at or above 0.75) stopped the flipping.** On Telecom the mode switched 3 times in 15 calibrations without it and never with it: the library never reached 0.75, so it stayed strict. GAIA (1 switch, at the start) and Bank (none) are unchanged.
- **J is the same on every recording**, because on Telecom the veto decides before the novelty term does.
- **Open-set AUROC rose slightly,** 0.750 → 0.752 on the mean, and 0.730 → 0.737 on Telecom.
- A tie, so it was not adopted. It stays available as `strict_band = 0.05`.

## Run time: replays were 4× slower on efficiency cores

- **What happened:** the first hours of the round 8 replays ran at about a quarter of round 7's speed, while the machine sat mostly idle (14% CPU).
- **The cause:** Windows 11 treats background below-normal processes as EcoQoS, which on this hybrid CPU (6 performance and 4 efficiency cores) kept all 14 workers on the 4 efficiency cores. In round 7 the workers had accidentally inherited Normal priority, and so ran on the performance cores.
- **The fix:** switching off power throttling for each replay process (`bench/winproc.py`; `scripts/no_power_throttle.py` for processes already running). Their total went from 3.4 to 14.4 cores, still at below-normal priority, so they still yield to interactive work. Replay workers now do this to themselves at start.
- Results are unaffected: it changes only which cores run them.

## What did not help

- **All three veto options on the base recordings** (a1 −0.002, a2 +0.000, a3 −0.010). Removing the veto on Telecom only moved the rejection to τ.
- **The veto against the alert's own service only (a1) on Bank:** J −0.035 → −0.123.
- **Trace values in Market's dead slots** next to a live packet-count proxy: Market-1 R@1 0.472 → 0.302.
- **Hysteresis:** it fixed the flipping but changed no decision.

## Next

1. **Pick and score a held-out test set** ([test_candidates.md](../results/v08/test_candidates.md)).
2. **Why Telecom's normal windows score like incidents.** The veto and τ are two symptoms of one cause: on containers with two live roles, unlabelled CPU bumps look like CPU faults. Background contrast against the alert's own service, or scoring only live roles, attacks the cause rather than the gate.
3. **Veto options on trace-filled recordings.** a1 and a2 gained +0.025–0.028 there; that should be chosen on dev with the trace store as the base, in a protocol that says so in advance.
4. **The Market trace mapping:** fill all latency slots or none per component, rather than mixing a live proxy with span percentiles.

# Round 9: the cause on Telecom, the veto on trace stores, all-or-nothing traces (dev only: the test set could not be downloaded)

Numbers: [dev scores](../results/v09/dev_scores.txt), reports in [dev-base](../results/v09/dev-base/report.md), [dev-traces](../results/v09/dev-traces/report.md), [dev-deadtraces](../results/v09/dev-deadtraces/report.md) and [dev-aontraces](../results/v09/dev-aontraces/report.md).

The held-out test set was to be the 2025 CCF AIOps Challenge recording (HipsterShop with TiDB, 18 days, 400 faults).
- Its only source is the aiops.cn GitLab (`aiops-live-benchmark/phaseone.git` and `phasetwo.git`, which is where the published solutions clone it from).
- **That server returned HTTP 502 or 504 on every attempt,** from 16:50 to 23:31 on 2026-11-29, for the git endpoint, the project pages and the home page. No login or registration was ever asked for: the server was simply unavailable.
- No mirror was found on Hugging Face, ModelScope or Zenodo.
- **So round 9, like round 8, has dev results only.** Nothing was scored as test.

Dev is the round 8 dev split (GAIA, Bank, Market-1, Market-2, Telecom). The protocol was written before any round 9 replay started: [results/v09/dev_protocol.md](../results/v09/dev_protocol.md).
- **Step 1:** the trace rule, chosen with round 8 scoring. The round 8 dead-slot rule is the incumbent.
- **Step 2:** the scoring variant, chosen on the store from step 1, as fixed in advance.
- The choice: [results/v09/dev_choice.json](../results/v09/dev_choice.json).

## What changed

1. **The ratio veto's limit now scales with the alert's live roles** (`veto_live = "scaled"`): 1.25 × √(8 / live roles). That is 1.25 with all 8 roles live, 1.77 with 4, and 2.5 with 2. This was round 8's option a2, chosen this time with trace roles as the base.
2. **Nothing else.** The dead-slot trace rule stays. The new options are in the code and off: `bg_scope = "own"`, `dtw_roles = "live"`, and the all-or-nothing trace rule (`<kind>+aontraces`).

## Step 1: the trace rule (c)

Mean dev J with round 8 scoring:

| No traces | Every slot (round 7) | Dead slots (round 8, incumbent) | All-or-nothing (round 9) |
| --- | --- | --- | --- |
| 0.209 | 0.253 | **0.248** | 0.238 |

- **No rule beats the incumbent by 0.01,** so the dead-slot rule stays.
- **All-or-nothing turned out to be a Bank-only experiment.** On Market-1, Market-2 and Telecom it gives exactly the round 7 every-slot recording. Every Market pod has a dead p99, so its whole latency group goes to spans, and every Telecom container slot is dead. That was worked out before the replays.
- **On Bank,** where 4 of the 8 traced components keep all their proxies, it is the worst of the three trace rules (Bank J −0.039, against +0.035 every slot and −0.028 dead slots).
- **On Market,** "never mix a proxy with span percentiles" is the round 7 rule, so round 8's comparison already covers it: Market-1 R@1 0.358 against 0.302 for the dead-slot rule and 0.472 for no traces. Per recording, no traces is still the best rule on Market-1.

## Step 2: the scoring variant, on the dead-slot store

| Mean dev J | GAIA | Bank | Market-1 | Market-2 | Telecom | Mean |
| --- | --- | --- | --- | --- | --- | --- |
| round 8 default | +0.862 | −0.028 | +0.037 | +0.050 | +0.318 | 0.248 |
| A1 background own service | **+0.729** | −0.028 | +0.032 | +0.078 | +0.318 | 0.226 |
| A2 DTW on live roles | +0.861 | −0.082 | +0.041 | +0.066 | +0.326 | 0.243 |
| B1 veto own service | +0.869 | −0.116 | +0.060 | +0.063 | +0.409 | 0.257 |
| **B2 veto margin by live roles** | +0.869 | +0.004 | +0.045 | +0.059 | +0.318 | **0.259** |

(A1 + A2 0.215, A1 + B1 0.106, A2 + B2 0.249.)

- **B2 is adopted, by +0.011.** That is barely over the 0.01 bar; see "Run-to-run noise" below.
  - Its gain is not on Telecom, which is unchanged. It is spread across the other four: Bank +0.032, GAIA, Market-1 and Market-2 +0.007 to +0.009.
  - Mean open-set AUROC falls, from 0.772 to 0.758.
- **B1 has the biggest Telecom gain** (+0.091) but costs Bank as much as in round 8 (−0.088). Its net is +0.009, under the bar.

## (a) The cause on Telecom: unlabelled bumps scoring like faults

Telecom without traces, every variant:

| | Repeats vetoed | Right and passes τ | τ median | J |
| --- | --- | --- | --- | --- |
| round 8 default | 37 of 44 | 6 | −100.0 | +0.106 |
| A1 background own service | 37 | 6 | −99.2 | +0.106 |
| A2 DTW on live roles | 34 | **9** | **−2.0** | **+0.174** |
| B1 veto own service | 22 | 7 | −1.2 | +0.114 |
| B2 veto margin | 23 | 5 | −1.3 | +0.038 |

- **A2 is the only option that raises Telecom's J without trace roles** (0.106 → 0.174).
  - Measuring the reranker's and the veto's DTW distances on the alert's live roles only (CPU and memory on a container) makes the repeats closer to their incidents. It also takes τ out of the veto band: −2 instead of −100.
  - It costs Bank (−0.009) and Market-1 (−0.015), and on the dead-slot store it nets −0.005. The metric vector itself cannot drop roles: a random projection mixes them before storage. So A2 changes only the DTW stages, and that may be why it does so little.
- **A1, background contrast against the alert's own service only, did not touch Telecom.** It hurt GAIA badly (0.862 → 0.729 on both stores).
  - Each GAIA service's own history holds fewer look-alikes than the whole fleet does. The median background score falls from 0.822 to 0.712, for repeats and for unlabelled bumps alike, so the median τ rises from −0.002 to 0.038. Right-and-pass falls from 1,097 to 934 of 1,255 repeats.
  - Combined with B1 ("everything against the own service"), mean J halves (0.106).
- **The diagnosis from round 8 stands.** On a component with two live roles, a normal CPU bump and a CPU fault look alike. Neither an own-service background nor live-role DTW separates them well enough to change the outcome; trace latency does (round 7, round 8).

## Run-to-run noise: replays are not bit-reproducible

Round 9 replayed two configurations that round 8 had already run on the same recordings, "veto own service" and "veto margin", plus the default. On Telecom, they came out differently.
- **What differs:** every individual query decision was identical between the two runs. τ was not.
- **Where it starts:** the Telecom stores differed by one window out of 3.5 M.
  - A last-bit float difference changed whether that window was kept at weekly thinning (peak |z| ≥ 3). NumPy and BLAS reductions can round differently depending on memory alignment, and that changes from one process to the next.
  - The calibration sample is drawn by index into the pool of eligible windows. One window more or less shifts every later pick, so τ moves.
- **How big:** on Telecom a variant's J moved by up to 0.046 between runs, and mean dev J by up to 0.009. GAIA, Bank and Market were identical.
- **What it means:** the 0.01 tie margin is about the size of this noise when Telecom is in dev. B2's +0.011 is within noise of the bar. The same comparison gave +0.020 in the round 8 run, so it cleared the bar both times.
- **The fix,** for the next version: draw the calibration sample by a stable hash of (service, window end), not by position in the pool. Then one window more or less changes only that one window's chance of being sampled.

## What did not help

- **Background contrast against the alert's own service (A1):** GAIA J 0.862 → 0.729. With the own-service veto it is worse still.
- **DTW on live roles (A2) on the dead-slot store:** −0.005, despite +0.068 on Telecom without traces.
- **The all-or-nothing trace rule:** identical to the round 7 rule except on Bank, where it was the worst of the three.
- **The veto against the own service (B1):** +0.009 on the trace store, but Bank −0.088 again.

## Next

1. **Get the test set.** When aiops.cn answers, the recording can be downloaded and its structure checked. It is then scored once against `results/v09/dev_choice.json`.
2. **Stable calibration sampling** (see above), before any more selections are decided by margins of about 0.01.
3. **Telecom-like components:** only trace latency has really separated CPU faults from CPU bumps so far. A matcher that scores only live roles in the metric vector would have to recompute vectors from z windows. That is affordable for the library (it already keeps z windows), not for the history scan.

# Round 10: a new baseline, and a last-hour view that failed

The rule was written before any replay: [protocol.md](../results/v10/protocol.md). Results: [summary.json](../results/v10/summary.json), [report.md](../results/v10/replay/report.md), [latency.json](../results/v10/latency.json). All five recordings have been used for tuning, so none of this is a held-out test. A later section has one.

## What changed

- **Calibration sample:** the windows are picked by a stable hash of (service, window end), as round 9 asked. The replay also uses the engine's fixed seed. τ moves, so every earlier number that depends on it is replaced by the ones below.
- **The `confident` mark belongs to each incident.** Before, the best-scoring incident's decision marked every listed one, including incidents the reranker had moved to the front.
- **Three incidents are always listed, one per fault type.** The threshold only decides the mark.
- **A frequency baseline:** "the 3 commonest types so far", using only the incidents labelled at that moment.
- **Two bugs outside scoring:** learned baselines were lost on restart, and `darius import-alerts` kept one firing of a recurring alert.

## The new baseline

| Repeats | GAIA | Telecom | Bank | Market-1 | Market-2 |
| --- | --- | --- | --- | --- | --- |
| n | 1254 | 44 | 128 | 53 | 63 |
| Right type first | 0.970 | 0.773 | 0.312 | 0.472 | 0.381 |
| Same, always the commonest type | 0.925 | 0.386 | 0.219 | 0.057 | 0.111 |
| Right type among the 3 listed | 1.000 | 0.932 | 0.688 | 0.811 | 0.667 |
| Same, the 3 commonest types | 1.000 | 0.636 | 0.656 | 0.245 | 0.238 |
| Right type first and confident | 0.747 | 0.114 | 0.039 | 0.132 | 0.016 |
| New faults with any listed incident confident | 0.023 | 0.061 | 0.028 | 0.008 | 0.021 |

- **The list is worth having on Telecom and both Markets.** On Bank it is not clearly better than the commonest types (25 wins, 21 losses, p = .66).
- **The mark is strict.** On GAIA the old definition (the best-scoring incident passes τ) gives 0.862; the new one gives 0.747. In 144 repeats the first listed incident is right but another one was the one that passed.
- **Telling new faults from known ones is still unsolved.** Open-set AUROC is 0.60 on Bank and 0.67–0.73 on the other OpenRCA sets.

The gate by its old definition, for comparison with rounds 5 to 9:

| Round 9 → round 10 | GAIA | Telecom | Bank | Market-1 | Market-2 |
| --- | --- | --- | --- | --- | --- |
| Right match and passes τ | 0.881 → 0.862 | 0.114 → 0.159 | 0.016 → 0.047 | 0.132 → 0.151 | 0.048 → 0.048 |
| New failures passing τ | 0.012 → 0.024 | 0.076 → 0.061 | 0.022 → 0.033 | 0.020 → 0.061 | 0.029 → 0.025 |

The shipped defaults are the same in both. The difference is the calibration sample.

## The last-hour view: failed, stays off

**The idea:** also score the alert and each incident against the 60 minutes just before them, and merge that order with the seasonal one (`second_view = "last_hour"`). It only re-orders the list. A probe outside the engine had looked promising on OpenRCA.

| Pass rule | Baseline → view | |
| --- | --- | --- |
| GAIA, right type first, at most 0.01 lower | 0.970 → 0.972 | held |
| GAIA, slow burns of 20 / 30 / 40 min, at most 0.01 lower | 0.970 → 0.970 / 0.971 / 0.970 | held |
| GAIA, right type first and confident, at most 0.01 lower | 0.747 → **0.706** | **failed** |
| OpenRCA pooled, right type first, p < .05 | 0.427 → 0.444, 19 wins, 14 losses, p = .49 | **failed** |
| Query p99 under 100 ms on the full GAIA store | 76 → 91 ms | held |

| Right type first | Baseline → view | Wins / losses | p |
| --- | --- | --- | --- |
| GAIA | 0.970 → 0.972 | 7 / 5 | .77 |
| Telecom | 0.773 → 0.795 | 2 / 1 | 1.0 |
| Bank | 0.312 → 0.352 | 12 / 7 | .36 |
| Market-1 | 0.472 → 0.415 | 1 / 4 | .38 |
| Market-2 | 0.381 → 0.413 | 4 / 2 | .69 |

- **Why GAIA loses confidence:** the view moves right incidents to the front that did not pass τ themselves.
- **The fallback was not what saved the slow burns.** It triggered on 98–99% of GAIA's 20–40 minute cases, but without it GAIA still scores 0.968–0.972, because the seasonal order is merged in. The fall to 0.32 belongs to the last-hour view alone.
- **It did help the list of three on OpenRCA:** pooled 0.743 → 0.826, 29 wins, 5 losses. That was not in the pass rule and was seen only afterwards, so it is a lead for recordings darius has not seen, not a reason to turn the view on.
- **Cost when on:** 3,538 B instead of 2,030 B per library window, 13 KB RAM per service, and 30 MB of disk for GAIA. History stays at 60 B per window.

## Next

1. **A recording darius has not been tuned on.** Every recording here has now been used for choices.
2. **No more gate, veto or trace-slot tuning on OpenRCA.** Even a threshold picked in hindsight gains 0.02–0.05 on Bank and Market-2.

# After round 10: a recording darius was not tuned on

The 2025 CCF AIOps Challenge recording, which rounds 8 and 9 could not download, is available again ([Figshare 34723572](https://doi.org/10.6084/m9.figshare.34723572)). The loader ([aiops2025.py](../src/darius/bench/aiops2025.py)) was fixed from file layouts, metric names and the first day's values before anything was scored. The engine and its defaults are those of round 10. Results: [report.md](../results/aiops2025/report.md).

| | AIOps 2025 | The five recordings used for tuning |
| --- | --- | --- |
| Repeats with data | 360 | 44 to 1,254 |
| Right type first | 0.558 | 0.312 to 0.970 |
| Right type among the 3 listed | 0.778 | 0.667 to 1.000 |
| Same, the 3 commonest types | 0.247 | 0.238 to 1.000 |
| Right type first and confident | 0.186 | 0.016 to 0.747 |
| New faults with any listed incident confident | **0.133** | 0.008 to 0.061 |
| Same, each fault counted once | **0.088** | 0.023 to 0.068 |

- **The list carries over.** It shows the right type three times as often as the commonest types do.
- **The confident mark does not.** 18.6% of repeats get it on the right first match, and 8.8% to 13.3% of new faults get it too. Open-set AUROC is 0.716, in the same range as OpenRCA.
- **The usual new-fault count overweights early alerts.** It counts the first fault of each type once per run. On AIOps 2025, three alerts on the first day make up at least 52 of 88 marks. On the Markets it works the other way and hides marks. See [benchmarks.md](benchmarks.md#a-recording-the-settings-were-not-chosen-on-aiops-2025).
- **This recording is now used.** Three ideas for better ranking were also scored on it, and none was adopted. The next change needs another one.
