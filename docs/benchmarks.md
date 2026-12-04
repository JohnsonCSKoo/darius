# Benchmarks

Every result table by round of experiments, newest last, with the commands that reproduce it. The README shows only the latest round. Recorded results call round N `v0.N`. The reasoning behind each version is in [findings.md](findings.md).

Defaults were tuned on a separate synthetic dev fleet; nothing was tuned on the test fleet or on RCAEval.
- **Synthetic** ([report](../results/report.md)): 10 services × 14 days, 10 fault types × 10 occurrences, 140 benign look-alikes (deploys, surges, quiet moments). Thresholds come from dev.
- **RCAEval** ([RE1](../results/rcaeval-re1/rcaeval.md), [RE2](../results/rcaeval-re2/rcaeval.md)): real fault injection on microservice demos, leave-one-case-out. Thresholds are each system's own p10 repeat score.

A hit is relevant when it has the same fault type. Each cell is R@1 / open-set AUROC / look-alikes passing τ.

| Variant | Synthetic test | RE1-OB (125) | RE1-SS (125) | RE2-SS (90, + logs) |
| --- | --- | --- | --- | --- |
| darius round 2 | 0.944 / 0.990 / 0.043 | 0.952 / 0.710 / 0.00 | 0.672 / 0.577 / n/a | 0.567 / 0.625 / 0.00 |
| round 3 default (synthetic-dev tuned) | 0.956 / 0.982 / 0.014 | 0.960 / 0.724 / 0.00 | 0.704 / 0.582 / n/a | 0.578 / 0.634 / 0.00 |
| **round 4 default (RE1-OB tuned)** | 0.933 / 0.952 / 0.014 | *0.984 / 0.908 / 0.00 (dev)* | **0.768 / 0.680** / n/a | **0.622** / 0.616 / 0.00 |
| round 4 without novelty term | 0.933 / 0.976 / 0.014 | *dev* | 0.768 / 0.593 / n/a | 0.622 / 0.646 / 0.00 |
| DTW-kNN | 0.933 / 0.912 / 0.436 | 0.984 / 0.965 / 0.56 | 0.752 / 0.684 / n/a | 0.656 / 0.607 / 0.98 |
| MASS / matrix profile | 0.644 / 0.661 / 0.750 | 0.544 / 0.550 / 0.14 | 0.512 / 0.646 / n/a | 0.278 / 0.548 / 0.28 |

**Product threshold.** Repeats passing the self-calibrated threshold on the synthetic test fleet:

| darius round 2 | round 3 default | round 4 default | Round 4 without novelty term |
| --- | --- | --- | --- |
| 0.92 | 0.90 | 0.81 | 0.87 |

With the round 4 default, held-out look-alikes passing that threshold fall to 0.000.

Notes:
- **RE1-SS** recordings start too close to injection for look-alike queries.
- **Round 4 latency:** p99 6–11 ms on RCAEval and 56 ms on synthetic, against 13–23 ms and 141 ms for DTW-kNN.
- **Full tables:** round 3 in [results/report.md](../results/report.md), round 4 in [results/v04/report.md](../results/v04/report.md).
- **Not re-run for round 6.** The synthetic and RCAEval tables use the round 4 defaults. Round 6 changed the defaults on the replay dev split only.

**Engineering:**

| | Result |
| --- | --- |
| RAM | 60.3 B/window of history; 2,030 B per incident-library window |
| Compression cost | RaBitQ history retrieval matches exact float32 (R@5 0.922 both) |
| Query p99 at 140 daily segments | 64 ms (164 ms per segment in round 1) |
| Nearest-neighbour fidelity | IVF-RaBitQ recall@10 0.958 at 41 B/vec, vs faiss HNSW 0.843 at 1,168 B/vec |

To reproduce RCAEval, download the subsets from [Zenodo 14590730](https://zenodo.org/records/14590730), unzip, then run:

```bash
darius bench-rcaeval RE1-OB=path/RE1-OB RE1-SS=path/RE1-SS --out results/rcaeval-re1
darius bench-rcaeval RE2-SS=path/RE2-SS --out results/rcaeval-re2
darius bench-realdev --dev RE1-OB=path/RE1-OB RE1-SS=path/RE1-SS RE2-SS=path/RE2-SS --out results/v04
```

### Multi-week replays (round 5)

`darius bench-replay` streams a long recording through the real engine in time order. Daily seals, compaction, the incident library and self-calibration all run as they would live. Faults are queried 4 minutes after they start and labelled after they end. One extra run per fault type never labels that type, to measure never-seen failures. Full tables: [results/v05/report.md](../results/v05/report.md).

The GAIA column counts 215 alerts that fired inside recording gaps (no data in the 5 minutes before). Without them, GAIA R@1 is 0.965 and right-match-and-pass is 0.21 / 0.78. See findings, round 6.

| | GAIA MicroSS (62 days, 10 services) | OpenRCA Bank (22 days) | OpenRCA Market (2 × 2 days) |
| --- | --- | --- | --- |
| Faults | 1,481 labelled, 29 benign look-alikes | 136, 8 types | 148, 15 types |
| R@1: round 4 / round 3 / DTW-kNN | 0.961 / 0.969 / 0.951 | 0.312 / 0.312 / 0.297 | 0.40, 0.37 / 0.28, 0.21 / 0.40, 0.37 |
| Right match and passes τ: round 4 default | 0.32 | 0.07 | 0.09, 0.03 |
| Same, with `novelty_gamma = 0` | **0.79** | 0.12 | 0.25, 0.17 |
| New failures passing τ: round 4 / `novelty_gamma = 0` | 0.17 / 0.13 | 0.13 / 0.18 | 0.02, 0.03 / 0.46, 0.43 |
| Open-set AUROC: round 4 / `novelty_gamma = 0` | 0.868 / 0.960 | 0.616 / 0.625 | 0.73, 0.69 / 0.71, 0.63 |
| Background anomaly alerts passing τ (round 4) | 0.03 | 0.12 | 0.18, 0.00 |
| Query latency, measured alone | p50 139 ms / p99 165 ms at 1.29 M windows | p50 32 / p99 50 ms | - |

```bash
darius bench-replay gaia=path/GAIA openrca-bank=path/openrca openrca-market-1=path/openrca     openrca-market-2=path/openrca --cache path/cache --out results/v05 --jobs 12
```

### Dev/test split of the replays (round 6)

Round 6 settings were chosen on dev only: GAIA weeks 1–4 and Market cloudbed-1. Test is GAIA weeks 5–9, Bank and Market cloudbed-2, scored once. Selection score J = right match and passes τ − never-seen failures passing τ. Protocol: [results/v06/dev_protocol.md](../results/v06/dev_protocol.md). Reports: [test](../results/v06/test-shift/report.md), [dev](../results/v06/dev-shift/report.md).

| Test split, round 5 → round 6 | GAIA weeks 5–9 | OpenRCA Bank | OpenRCA Market-2 |
| --- | --- | --- | --- |
| Repeats | 670 | 128 | 63 |
| R@1 | 0.981 → 0.982 | 0.312 → 0.312 | 0.365 → 0.381 |
| Right match and passes τ | 0.32 → **0.93** | 0.07 → 0.14 | 0.03 → 0.24 |
| New failures passing τ | 0.03 → 0.00 | 0.13 → 0.17 | 0.03 → **0.43** |
| J | +0.29 → **+0.93** | −0.06 → −0.03 | +0.00 → −0.19 |
| Open-set AUROC | 0.987 → 0.995 | 0.616 → 0.624 | 0.691 → 0.636 |
| Query latency alone, p50 / p99 | 135 / 153 ms (1.11 M windows) | 35 / 50 ms | - |

Mean test J goes from 0.079 to 0.238 (dev: 0.068 to 0.332). Level correction and the history magnitude term helped on test as on dev. Taking the novelty term out of the gate helped GAIA and hurt Market by about as much; on test, with the new baseline, it is a wash.

```bash
python scripts/v06_replay.py dev  --baseline shift --jobs 12
python scripts/v06_replay.py test --baseline shift --jobs 12 --variants results/v06/dev_choice.json
```

GAIA is the [GAIA-DataSet](https://github.com/CloudWise-OpenSource/GAIA-DataSet) MicroSS folder (metric, business, run; unzipped). OpenRCA is the [Google Drive data](https://github.com/microsoft/OpenRCA) for Bank and Market. The first run builds a cache (about 1 hour for GAIA's 24 GB of logs).

### Self-calibrated strictness and a held-out system (round 7)

Every round 6 recording is dev, and OpenRCA Telecom, never seen before, is test. Protocol: [results/v07/dev_protocol.md](../results/v07/dev_protocol.md). Choice: [results/v07/dev_choice.json](../results/v07/dev_choice.json).

| Dev, round 6 → round 7 default | GAIA (62 days) | Bank | Market-1 | Market-2 |
| --- | --- | --- | --- | --- |
| Repeats | 1254 | 128 | 53 | 63 |
| Library LOO R@1 measured by darius (mode) | 0.83–1.0 (rank) | 0.22–0.40 (gate) | 0.45 (gate) | 0.33 (gate) |
| Right match and passes τ | 0.879 → 0.875 | 0.141 → 0.109 | 0.321 → 0.151 | 0.238 → 0.063 |
| New failures passing τ | 0.009 → 0.013 | 0.167 → 0.144 | 0.461 → 0.061 | 0.426 → 0.041 |
| J | +0.870 → +0.862 | −0.026 → −0.035 | −0.140 → +0.090 | −0.188 → +0.022 |

Mean dev J goes from 0.129 to 0.235. Trace-derived latency and error roles, gap-edge exclusion and a longer level-correction window were tried and not adopted; see findings.

| Test: OpenRCA Telecom (44 repeats), every variant | |
| --- | --- |
| R@1 | 0.773 |
| Right match and passes τ / new failures passing τ | 0.136 / 0.030 |
| J | +0.106 (the same for round 6 and round 7) |
| Repeats vetoed as closer to normal history | 37 of 44 |

With trace-derived latency on Telecom's containers, which otherwise carry only CPU and memory, R@1 is 0.818, right-and-pass 0.364 and J +0.318. Dev had called trace roles a tie (+0.002), so they were not adopted. Test disagrees in size: on Bank and Market traces replaced live proxy metrics, while on Telecom they filled dead slots. See findings, round 7.

| Query latency alone, GAIA 62 days (1.11 M windows) | p50 | p99 |
| --- | --- | --- |
| round 6 | 136 ms | 152 ms |
| round 7, same results | 69 ms | 79 ms |

```bash
python scripts/v07_replay.py dev-base --jobs 8          # and dev-traces; test runs only once dev_choice.json exists
python results/v07/select.py dev
python scripts/v07_latency.py path/cache/gaia path/latency-store
```

### The veto, dead-slot trace roles and hysteresis (round 8, dev only)

Telecom is now dev; no held-out test set has been picked yet ([candidates](../results/v08/test_candidates.md)). Protocol: [results/v08/dev_protocol.md](../results/v08/dev_protocol.md). Choice: [results/v08/dev_choice.json](../results/v08/dev_choice.json).

| Mean dev J (GAIA, Bank, Market-1, Market-2, Telecom) | No traces | Traces in every slot | Traces in dead slots |
| --- | --- | --- | --- |
| round 7 default | 0.209 | 0.253 | **0.248** (chosen) |
| veto against own service only | 0.207 | 0.281 | 0.257 |
| veto margin × √(8 / live roles) | 0.209 | 0.278 | 0.268 |
| no veto below 4 live roles | 0.199 | 0.227 | 0.235 |
| hysteresis on the strictness cut | 0.209 | 0.253 | 0.248 |

- The engine defaults are unchanged; the variant is chosen on the no-traces column first.
- The dead-slot trace rule is adopted for the OpenRCA loaders, but its whole margin is Telecom's. Without Telecom it is slightly worse than no traces.
- Removing vetoes on Telecom moved the rejection to the self-calibrated τ.
- Hysteresis stopped the strictness mode from flipping on Telecom (3 switches → 0) and changed no decision.

```bash
python scripts/v08_replay.py dev-base --jobs 7          # and dev-traces, dev-deadtraces
python results/v08/select.py
```

### Telecom's cause, veto options on trace stores, all-or-nothing traces (round 9, dev only)

Protocol: [results/v09/dev_protocol.md](../results/v09/dev_protocol.md). Choice: [results/v09/dev_choice.json](../results/v09/dev_choice.json). The test set could not be downloaded.

| Mean dev J, trace roles in dead slots | GAIA | Bank | Market-1 | Market-2 | Telecom | Mean |
| --- | --- | --- | --- | --- | --- | --- |
| round 8 default | +0.862 | −0.028 | +0.037 | +0.050 | +0.318 | 0.248 |
| background against the own service only | +0.729 | −0.028 | +0.032 | +0.078 | +0.318 | 0.226 |
| DTW on live roles only | +0.861 | −0.082 | +0.041 | +0.066 | +0.326 | 0.243 |
| veto against the own service only | +0.869 | −0.116 | +0.060 | +0.063 | +0.409 | 0.257 |
| **veto margin by live roles** (round 9) | +0.869 | +0.004 | +0.045 | +0.059 | +0.318 | **0.259** |

- **Trace rule:** no rule beat the round 8 dead-slot rule. The all-or-nothing rule is identical to the round 7 rule except on Bank, where it was the worst.
- **Replays are not bit-reproducible:** a last-bit float difference can change the calibration sample and so τ. On Telecom that moves mean dev J by up to 0.009, about the size of the 0.01 tie margin. See findings, round 9.

```bash
python scripts/v09_replay.py dev-base --jobs 6          # and dev-traces, dev-deadtraces, dev-aontraces
python results/v09/select.py dev
```

### New baseline and the last-hour view (round 10)

Protocol, written before the runs: [results/v10/protocol.md](../results/v10/protocol.md). Full tables: [results/v10/replay/report.md](../results/v10/replay/report.md). These replace every earlier number that depends on the threshold, because the calibration sample changed. The earlier tables above are kept as they were recorded.

| Repeats, default settings | GAIA | Telecom | Bank | Market-1 | Market-2 |
| --- | --- | --- | --- | --- | --- |
| n | 1254 | 44 | 128 | 53 | 63 |
| Right type first | 0.970 | 0.773 | 0.312 | 0.472 | 0.381 |
| Right type among the 3 listed / the 3 commonest types | 1.000 / 1.000 | 0.932 / 0.636 | 0.688 / 0.656 | 0.811 / 0.245 | 0.667 / 0.238 |
| Right type first and confident | 0.747 | 0.114 | 0.039 | 0.132 | 0.016 |
| New faults with any listed incident confident | 0.023 | 0.061 | 0.028 | 0.008 | 0.021 |
| Best-scoring incident right and passes τ (rounds 5 to 9) | 0.862 | 0.159 | 0.047 | 0.151 | 0.048 |
| New failures passing τ (rounds 5 to 9) | 0.024 | 0.061 | 0.033 | 0.061 | 0.025 |
| Open-set AUROC | 0.989 | 0.669 | 0.597 | 0.735 | 0.723 |
| Background alerts passing τ | 0.040 | 0.038 | 0.042 | 0.222 | 0.000 |

The last-hour view (`second_view = "last_hour"`) **failed its pass rule and is off**. Right type first goes from 0.427 to 0.444 on pooled OpenRCA (19 wins, 14 losses, p = .49), and right and confident falls from 0.747 to 0.706 on GAIA.

| Measured alone, GAIA 62 days (1.11 M windows) | Default | Last-hour view |
| --- | --- | --- |
| Query p50 / p99 | 71 / 76 ms | 86 / 91 ms |
| RAM per history window | 60.3 B | 60.3 B |
| RAM per library window | 2,030 B | 3,538 B |

```bash
python scripts/v10_replay.py --jobs 6
python results/v10/evaluate.py
python scripts/latency_probe.py path/cache/gaia - last_hour
```

### A recording the settings were not chosen on (AIOps 2025)

The 2025 CCF AIOps Challenge recording: HipsterShop with TiDB and Redis on Kubernetes, 18 recorded days, 42 components, 400 injected faults of 18 types. Round 10's default settings, unchanged. Full tables: [results/aiops2025/report.md](../results/aiops2025/report.md).

| Repeats | With data (360) | All, without data = miss (382) |
| --- | --- | --- |
| Right type first | 0.558 | 0.526 |
| Right type among the 3 listed / the 3 commonest types | 0.778 / 0.247 | 0.733 / 0.233 |
| Right type first and confident | 0.186 | 0.175 |

| Also | |
| --- | --- |
| First match marked confident that is the right type, repeats only | 67 of 90 |
| New faults with any listed incident confident | 0.133 (88 of 664) |
| Same, each fault counted once | 0.088 (33 of 376) |
| Open-set AUROC | 0.716 |
| DTW-kNN, right type first | 0.544 |

**How new faults are counted.** One run per fault type never labels that type. The first fault of every other type is also new in each run, so the usual figure counts it up to 18 times here. Three of those early alerts, all on the first day, make up at least 52 of the 88 marks. Counted once, each fault is taken from the run that never labels its type, or from the full run if its type is too rare to have one:

| New faults with any listed incident confident | GAIA | Telecom | Bank | Market-1 | Market-2 | AIOps 2025 |
| --- | --- | --- | --- | --- | --- | --- |
| Usual count | 0.023 (28 of 1235) | 0.061 (4 of 66) | 0.028 (5 of 180) | 0.008 (2 of 245) | 0.021 (5 of 242) | 0.133 (88 of 664) |
| Each fault once | 0.023 (28 of 1232) | 0.064 (3 of 47) | 0.038 (5 of 133) | 0.030 (2 of 66) | 0.068 (5 of 73) | 0.088 (33 of 376) |

On AIOps 2025, network corrupt (6 of 17) and dns error (6 of 20) are marked most. Code error, io fault, node cpu stress, node disk fill and target port misconfig are never marked (0 of 110).

```bash
python scripts/aiops2025_replay.py --jobs 6        # skips runs that are already there
```

The data is [Figshare 34723572](https://doi.org/10.6084/m9.figshare.34723572), CC BY-NC 4.0. Unpack each day's archive under `data/` and put `groundtruth.jsonl` beside it. This repository holds only scores, not the data.

## What the benchmarks say

Details and numbers are in [docs/findings.md](findings.md).

1. **Background contrast** cuts synthetic look-alike false matches from 34% to 4%. On RCAEval it is mixed: open-set AUROC goes up on RE2-SS and down on RE1. Set `background_penalty = 0` if your fleet has few routine look-alikes.
2. **Damped deltas.** Step-to-step deltas of real, noisy metrics swamped the level shape. Damping them (weight 0.3) raised RE2-SS R@5 from 0.911 to 0.944 and cross-service R@1 from 0.467 to 0.578. RE2-SS was held out from that decision.
3. **Thresholds must be calibrated per deployment.** A threshold carried from one system to another passed 2% of repeats, so round 2 calibrates itself.
4. **DTW-kNN ranks better on real data but accepts 56–98% of normal look-alikes.** Its advantage is magnitude, not time warping. A magnitude-aware rerank of the top incidents is the clearest next step.
5. **Logs matter on real data.** Fused metrics + logs reaches R@5 0.944 on RE2-SS, against 0.878 for metrics alone.
6. **Round 3: the synthetic dev split cannot tune the reranker.**
   - Dev chose fusion weights under which the reranker never changes the top-1.
   - Letting DTW fully order darius's top 10 (untuned, run after seeing RCAEval) gives R@1 0.984 / 0.760 / 0.633 on RE1-OB / RE1-SS / RE2-SS. That matches or beats DTW-kNN on RE1 while keeping darius's look-alike rejection.
   - The next version should tune on a held-out real system.
7. **Round 3: the magnitude term is a small, consistent gain.** R@1 rises on every test set and synthetic look-alike false matches halve. It costs R@5 on RE2-SS (0.944 → 0.922).
8. **New vs known is unsolved on real data.** At their own thresholds, 65–87% of never-labelled RCAEval fault types pass as repeats; synthetic data shows only 3–6%.
9. **Round 4: tuning on real data makes the reranker matter.**
   - Ranking: R@1 +6.4 points on RE1-SS (above DTW-kNN) and +4.4 on RE2-SS. Cross-service R@1 on RE2-SS beats DTW-kNN.
   - The RE2-SS R@1 target of 0.656 is still not met (0.622).
   - The new novelty term raises open-set AUROC on RE1-SS (+0.087) but lowers it on RE2-SS (−0.030) and synthetic (−0.024).
   - Cost: in the product, about one repeat in five now comes back "may be new" on the synthetic fleet, against one in ten for round 3.
10. **Round 4: RE1-OB alone could not test the product's threshold.**
    - Its best setting would have passed only 46% of synthetic repeats under self-calibration.
    - A check on the synthetic dev fleet now gates the choice. It was added after seeing that failure.
11. **Round 5: under its own threshold, the round 4 novelty term rejects most real repeats.**
    - On every long recording, right-match-and-pass with the term is a fifth to a half of the rate without it. On GAIA it also lowers open-set AUROC (0.960 → 0.868).
    - The default is unchanged, because these recordings are test data. `novelty_gamma = 0` is what the numbers support.
12. **Round 5: over weeks, normal history starts to look like incidents.**
    - Robust z-scores saturate in normal operation: up to 37% of normal steps on Bank sit at the clip.
    - Metric vectors are unit length, so a 0.03 memory flicker points the same way as a 0.12 memory fault.
    - Background contrast then cancels real matches. On GAIA, right-and-pass drops from 0.37 in week 1 to 0.01 in week 2 before partly recovering.
13. **Round 6: correcting the baseline level after a sustained shift is the biggest single gain.**
    - Normal GAIA steps with any |z| ≥ 3 fall from 43% to 11% on the test weeks, with no loss of fault signal.
    - Alert-vs-normal AUROC by window size rises from 0.76 to 0.95.
    - Counting between-hour spread in the scale was weaker, and on dev it cost fault signal.
14. **Round 6: the magnitude term was being bypassed.** An incident's windows found in history carried an unadjusted score, which outranked the adjusted library copy. Applying it to history hits gave a small gain on both splits (test J +0.014 to +0.023). On some systems, slightly more background alerts pass.
15. **Round 6: the novelty term trades one system against another.**
    - Out of the gate: GAIA right-and-pass is 0.76 → 0.92 on test.
    - But never-seen Market failures passing jump from 4% to 43%.
    - Dev chose "off" over "ranking only" by 0.002 AUROC; on test, ranking-only was ahead by 0.019 (all on Market).
16. **Round 7: darius can tell when its own library can't be trusted.** Leave-one-out R@1 over its incident library tracks the replay's R@1 (GAIA 0.83–1.0 vs 0.97; Bank and Market 0.22–0.48 vs 0.31–0.47). Using it to choose strictness raised mean dev J from 0.129 to 0.235. On Market the gain is strictness, not better matching.
17. **Round 7: trace latency helps where it fills dead slots, not where it replaces live proxies.** On Bank and Market-1, R@1 fell when span latency replaced proxy metrics, and dev called it a tie. On Telecom, where the containers had only CPU and memory, it raised J from 0.106 to 0.318.
18. **Round 7: on a held-out system, ranking held up and the veto did not.** On Telecom, 77% of repeats rank right, but the ratio veto rejects 37 of 44 repeats: containers with only CPU and memory look like each other's normal history.
19. **Round 7: query time was not in the scan.** Library chaining and fp16 copies took most of it. Removing them halved latency with the same results; more threads did not help.
20. **Round 8: on Telecom, the veto was hiding a threshold problem.** Three ways to veto less cut vetoed repeats from 37 to 19–23 of 44, but τ rose from about −100 to a real score, and the same repeats failed the threshold instead. Unlabelled CPU bumps on two-metric containers score like CPU faults; that is the cause to fix, not the veto.
21. **Round 8: span latency helps where every latency slot is dead, not where it sits next to a live proxy.** On Telecom it raised J from 0.106 to 0.318. On Market, filling only the dead slots beside a live packet-count proxy lowered Market-1 R@1 from 0.472 to 0.302.
22. **Round 9: contrasting an alert only with its own service's history hurts.** On GAIA it lowered the background score for repeats and bumps alike, the threshold rose, and right-and-pass fell from 0.86 to 0.73.
23. **Round 9: the replay's threshold is sensitive to one stored window.** The calibration sample is drawn by position in a pool; a last-bit float difference that keeps one more window shifts the whole sample. Decisions were identical across runs; τ was not.
24. **Round 10: listing three types is useful even when the threshold is not passed.** The right type is listed for 67–93% of OpenRCA repeats, against 24–66% for the commonest types. On Bank the two are level.
25. **Round 10: a last-hour baseline beside the seasonal one did not pay.** It failed on GAIA's confident matches and gained nothing significant on OpenRCA's first match.
26. **On a recording it was not tuned on, the list held up and the mark did not.** On AIOps 2025 the right type is first for 56% of repeats and listed for 78%, against 10% and 25% for the commonest types. But 13% of new faults are marked confident, against 1–6% on the recordings used for tuning. With each fault counted once it is 9% against 2–7%.

## Limitations in detail

- RCAEval recordings are short (12–70 min), so z-scores use each case's pre-injection period instead of the seasonal baseline. Queries use the root-cause service, which is an oracle choice; real alerts often fire on the frontend.
- On harder systems (Sock Shop, 6 fault types), the top-1 match is the right fault type only 58–70% of the time. The right one is usually in the top 5 (92–95%).
- darius rejects normal traffic on real data, but most never-labelled fault types still clear the threshold (see findings, round 3 and round 4). Treat "matches INC-x" as "looks like an incident of this family", not as proof of the same root cause.
- When its library can't tell its incidents apart (OpenRCA Bank and Market), darius gets strict: few never-seen failures pass, but few real repeats pass either (5–15% on Market). When the library's own R@1 sits near the 0.7 cut (Telecom), the mode can switch from day to day; `strict_band = 0.05` stops that.
- On systems whose components have few live metrics (Telecom containers: CPU and memory only), most repeats are rejected. Loosening the ratio veto (`veto_scope`, `veto_live`) does not help on its own: the self-calibrated threshold then rejects them, because unlabelled windows there score as high as real repeats.
- Round 8 and round 9 were never tested on an unseen recording: the 2025 CCF AIOps Challenge data could not be downloaded then. Round 10's defaults have been, see above.
- On AIOps 2025, the `confident` mark goes to 13% of new faults (9% with each fault counted once), and to the right first match of only 19% of repeats.
- Replays are not bit-reproducible across processes: one stored window can differ. Since round 10 the calibration sample is picked by a stable hash, so that no longer shifts the whole sample.
- On long recordings, the seasonal z-score still saturates for metrics that are flat within an hour but shift between hours. The round 6 level correction cuts this sharply on GAIA, less on Bank (50% of normal steps at |z| ≥ 3, down from 69%). On Bank it also absorbs some faults. See findings, round 5 and round 6.
- Query latency grows linearly with history: p99 76 ms at two months and 1.1 M windows (round 10), under the 100 ms target.
- RE2 logs were capped at 20 lines per service per 10 s and truncated to 200 characters to keep Drain3 tractable. Production ingest has no such cap yet; add one before pointing a chatty service at it.
- No exponential histograms (OTLP), no multi-tenant isolation, single process.
