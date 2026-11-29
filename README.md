# darius

When an alert fires, darius answers one question: has this failure happened before, and which incident was it?

It embeds 5-minute windows of service metrics and log templates as vectors and keeps months of history as 1-bit RaBitQ codes (about 60 B of RAM per window). It compares the failure against labelled incidents and against normal history, then attaches the closest past incident to the Alertmanager notification, or says it looks new.

**Status: v0.9 prototype. Settings are chosen on multi-week real recordings (GAIA, OpenRCA Bank, Market and Telecom), and each version is meant to be scored once on a system it has not seen. v0.7 was scored on Telecom. The v0.8/v0.9 held-out set (2025 CCF AIOps Challenge) could not be downloaded (its only host returned server errors), so v0.8 and v0.9 have dev results only.** It works end to end.
- On GAIA, it ranks the right fault type first 97% of the time, and 88% of repeats get the right incident type and pass its own threshold.
- It now measures how well its own incident library tells incidents apart, and gets stricter when it can't. On OpenRCA Market that cuts never-seen failure types passing as repeats from 43–46% to 4–6%, but it also passes few real repeats there.
- On host-level metrics, ranking stays at 29–47%.
- On the held-out Telecom system, ranking is 77%, but a veto against normal history rejects most repeats (14% pass, 36% with trace-derived latency on its containers).
- Queries take 79 ms at p99 over two months of history.
- v0.8 tried three ways to loosen that veto on alerts with few live metrics. None helped on the base dev recordings, because the self-calibrated threshold then rejects the same repeats. v0.9 adopts one of them (a veto margin that widens as fewer metrics are live), chosen on the trace-filled recordings, by a margin about the size of replay-to-replay noise.

Read [docs/findings.md](docs/findings.md) before relying on it.

```
[FIRING] checkout-api ServiceDegraded
darius  0.49  INC-008  network delay  cart  2026-01-06 11:04 UTC  https://runbooks.example/network_delay
        0.47  INC-001  pool exhaustion  cart  2026-01-08 11:57 UTC  https://runbooks.example/pool_exhaustion
        0.47  INC-002  pool exhaustion  checkout-api  2026-01-06 19:15 UTC  https://runbooks.example/pool_exhaustion
        (similarity; normal history scores 0.19)
```

That is `darius demo` output: a 3-service, 4-day replay. The first line is the earlier occurrence of the same fault on a different service. In the same demo, a benign deploy on day 1 gets "no confident match" (`vetoed: closer to normal history`).

(v0.4 reported this repeat as "no confident match". That was a bug: self-calibration set the threshold from a different score than the one the gate compares. Fixed in v0.5. In v0.6, normal history scores 0.19 here, down from 0.41, because the magnitude term now applies to it too.)

## Quick start

```bash
python -m venv .venv && . .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -e ".[fast,dev,bench]"                 # fast = numba scan kernel (optional, ~10x faster)

darius demo                                        # replay a simulated fleet, label incidents, fire alerts
darius serve --data ./data --port 8090             # HTTP API (set DARIUS_API_TOKEN to require auth)
darius bench --out results                         # synthetic dev/test benchmark, ~25 min
pytest                                             # 65 tests
```

Docker: `docker build -t darius . && docker run -p 8090:8090 -v $PWD/data:/data -e DARIUS_API_TOKEN=... darius`.

## Getting data in

| Source | Endpoint |
| --- | --- |
| OpenTelemetry Collector | `POST /otlp/v1/metrics`, `POST /otlp/v1/logs` (OTLP/HTTP, JSON or protobuf) |
| Prometheus | `POST /api/v1/write` (remote_write) or `--prometheus prom.json` polling |
| Anything else | `POST /v1/ingest` with `{"service", "samples": [{"ts", "values": {role: v}}], "lines": [{"ts", "line"}]}` |
| Alertmanager | `POST /v1/alertmanager` webhook; returns annotations and Slack text, posts to `DARIUS_SLACK_WEBHOOK` |
| Incidents | `POST /v1/incidents`, `darius label`, `darius import-alerts` |

Metric names map to eight roles (`cpu mem rps p50 p95 p99 error_rate saturation`) through rules: gauges, counter rates, error ratios and histogram quantiles. Defaults cover the OpenTelemetry semantic conventions and common Prometheus client metrics. See [docs/integrations.md](docs/integrations.md) and [examples/](examples/).

## How it works

```
metrics -> 10 s steps -> seasonal robust z-score (level-corrected after a sustained shift)
                         -> 30 levels + 0.3 x 29 deltas per role -> 256-d
logs ----> Drain3 templates (hosts/IPs/IDs masked) -> TF-IDF counts -> hashed 128-d
                 |
   hot tier (exact) -> daily RaBitQ segments -> weekly (thinned) -> dropped at retention
   incident library (labelled windows, exact, permanent)
                 |
alert -> last 3 windows -> library score per incident (fused 0.5 metrics / 0.5 logs, x magnitude term)
      -> minus best score against unlabelled history (one FlatView scan, x magnitude term)
      -> gate: self-calibrated threshold (+ ratio veto)          -> "looks new"
      -> rerank darius's top 20 by DTW on raw z windows          -> Slack / annotations / JSON
```

- **Background contrast:** a failure shape that normal history is full of, such as traffic surges or quiet periods, is not evidence of a repeat. The incident score is reduced by the best match in unlabelled history.
- **Self-calibrated threshold:** darius scores about 200 of its own anomalous-but-unlabelled windows (peak |z| ≥ 3) and sets the threshold at their 95th percentile. It recalibrates after each label and at each daily seal (`POST /v1/admin/calibrate` forces a run). One fixed threshold does not transfer between deployments; see findings.
- **Seasonal baseline** (`baseline = "shift"`, v0.6): when a metric has sat more than 3 scales away from its seasonal baseline on the same side for 3 whole hours (a restart, a redeploy), its level is taken from those hours instead, until the seasonal baseline catches up. A short fault is not absorbed.
- **Hybrid scoring.** Each part is a config switch. v0.4 defaults were chosen on RCAEval RE1-OB, with a self-calibration check on the synthetic dev fleet; v0.6 changed two of them on the replay dev split.
  - **Shortlist rerank** (`rerank = "dtw"`, K = 20, `rerank_alpha = 0.25`): re-orders darius's top 20 by DTW distance on raw z-score windows, using rank fusion that mostly trusts the reranker.
  - **Magnitude term** (`magnitude_beta = 0.5`): penalizes an incident whose window is much bigger or smaller than the alert's. Since v0.6 it also applies to unlabelled history (`history_magnitude = "size"`, from each window's stored size), so a small flicker with a fault's shape cannot cancel the fault.
  - **Novelty term** (`novelty_gamma = 2.0`): lowers the decision by the relative distance to the closest shortlisted incident.
    - `novelty_mode = "auto"` (v0.7): at each calibration, darius measures leave-one-out R@1 over its own incident library. Below 0.7, or with fewer than 5 incidents that share a type, the term is in the gate. Otherwise it only orders alerts.
    - Every result reports `novelty` and the `novelty_mode` in force. `"gate"` and `"rank"` fix the mode by hand.
  - **Ratio veto** (`rerank_ratio_max = 1.25`): turns a match into "looks new" when the alert sits closer to unlabelled normal history than to the best incident. Since v0.9 the limit widens as fewer of the alert window's 8 roles are live: 1.25 × √(8 / live roles) (`veto_live = "scaled"`).
- **Storage:**
  - Segments under 20k windows are flat and zero-centred, so a single lookup table covers every segment. Numba kernels scan them all at once and turn the scan into distance estimates in the same pass.
  - RAM per window: 32 B metric code + 16 B log code + four fp16 factors + 4 B uint32 timestamp. Each window's size (fp16, 2 B) stays on disk, memory-mapped.
  - Float16 vectors for rerank stay on disk, memory-mapped.
  - The incident library keeps each window's z-scores for the reranker: 2,030 B per library window, up from 1,548.
  - A per-step z series on disk (about 48 B per stored window) lets incidents be labelled after their day has been compressed.

## Benchmarks

Defaults were tuned on a separate synthetic dev fleet; nothing was tuned on the test fleet or on RCAEval.
- **Synthetic** ([report](results/report.md)): 10 services × 14 days, 10 fault types × 10 occurrences, 140 benign look-alikes (deploys, surges, quiet moments). Thresholds come from dev.
- **RCAEval** ([RE1](results/rcaeval-re1/rcaeval.md), [RE2](results/rcaeval-re2/rcaeval.md)): real fault injection on microservice demos, leave-one-case-out. Thresholds are each system's own p10 repeat score.

A hit is relevant when it has the same fault type. Each cell is R@1 / open-set AUROC / look-alikes passing τ.

| Variant | Synthetic test | RE1-OB (125) | RE1-SS (125) | RE2-SS (90, + logs) |
| --- | --- | --- | --- | --- |
| darius v0.2 | 0.944 / 0.990 / 0.043 | 0.952 / 0.710 / 0.00 | 0.672 / 0.577 / n/a | 0.567 / 0.625 / 0.00 |
| v0.3 default (synthetic-dev tuned) | 0.956 / 0.982 / 0.014 | 0.960 / 0.724 / 0.00 | 0.704 / 0.582 / n/a | 0.578 / 0.634 / 0.00 |
| **v0.4 default (RE1-OB tuned)** | 0.933 / 0.952 / 0.014 | *0.984 / 0.908 / 0.00 (dev)* | **0.768 / 0.680** / n/a | **0.622** / 0.616 / 0.00 |
| v0.4 without novelty term | 0.933 / 0.976 / 0.014 | *dev* | 0.768 / 0.593 / n/a | 0.622 / 0.646 / 0.00 |
| DTW-kNN | 0.933 / 0.912 / 0.436 | 0.984 / 0.965 / 0.56 | 0.752 / 0.684 / n/a | 0.656 / 0.607 / 0.98 |
| MASS / matrix profile | 0.644 / 0.661 / 0.750 | 0.544 / 0.550 / 0.14 | 0.512 / 0.646 / n/a | 0.278 / 0.548 / 0.28 |

**Product threshold.** Repeats passing the self-calibrated threshold on the synthetic test fleet:

| darius v0.2 | v0.3 default | v0.4 default | v0.4 without novelty term |
| --- | --- | --- | --- |
| 0.92 | 0.90 | 0.81 | 0.87 |

With the v0.4 default, held-out look-alikes passing that threshold fall to 0.000.

Notes:
- **RE1-SS** recordings start too close to injection for look-alike queries.
- **v0.4 latency:** p99 6–11 ms on RCAEval and 56 ms on synthetic, against 13–23 ms and 141 ms for DTW-kNN.
- **Full tables:** v0.3 in [results/report.md](results/report.md), v0.4 in [results/v04/report.md](results/v04/report.md).
- **Not re-run for v0.6.** The synthetic and RCAEval tables use the v0.4 defaults. v0.6 changed the defaults on the replay dev split only.

**Engineering:**

| | Result |
| --- | --- |
| RAM | 60.3 B/window of history; 2,030 B per incident-library window |
| Compression cost | RaBitQ history retrieval matches exact float32 (R@5 0.922 both) |
| Query p99 at 140 daily segments | 64 ms (164 ms per segment in v0.1) |
| Nearest-neighbour fidelity | IVF-RaBitQ recall@10 0.958 at 41 B/vec, vs faiss HNSW 0.843 at 1,168 B/vec |

To reproduce RCAEval, download the subsets from [Zenodo 14590730](https://zenodo.org/records/14590730), unzip, then run:

```bash
darius bench-rcaeval RE1-OB=path/RE1-OB RE1-SS=path/RE1-SS --out results/rcaeval-re1
darius bench-rcaeval RE2-SS=path/RE2-SS --out results/rcaeval-re2
darius bench-realdev --dev RE1-OB=path/RE1-OB RE1-SS=path/RE1-SS RE2-SS=path/RE2-SS --out results/v04
```

### Multi-week replays (v0.5)

`darius bench-replay` streams a long recording through the real engine in time order. Daily seals, compaction, the incident library and self-calibration all run as they would live. Faults are queried 4 minutes after they start and labelled after they end. One extra run per fault type never labels that type, to measure never-seen failures. Full tables: [results/v05/report.md](results/v05/report.md).

The GAIA column counts 215 alerts that fired inside recording gaps (no data in the 5 minutes before). Without them, GAIA R@1 is 0.965 and right-match-and-pass is 0.21 / 0.78. See findings, v0.6.

| | GAIA MicroSS (62 days, 10 services) | OpenRCA Bank (22 days) | OpenRCA Market (2 × 2 days) |
| --- | --- | --- | --- |
| Faults | 1,481 labelled, 29 benign look-alikes | 136, 8 types | 148, 15 types |
| R@1: v0.4 / v0.3 / DTW-kNN | 0.961 / 0.969 / 0.951 | 0.312 / 0.312 / 0.297 | 0.40, 0.37 / 0.28, 0.21 / 0.40, 0.37 |
| Right match and passes τ: v0.4 default | 0.32 | 0.07 | 0.09, 0.03 |
| Same, with `novelty_gamma = 0` | **0.79** | 0.12 | 0.25, 0.17 |
| New failures passing τ: v0.4 / `novelty_gamma = 0` | 0.17 / 0.13 | 0.13 / 0.18 | 0.02, 0.03 / 0.46, 0.43 |
| Open-set AUROC: v0.4 / `novelty_gamma = 0` | 0.868 / 0.960 | 0.616 / 0.625 | 0.73, 0.69 / 0.71, 0.63 |
| Background anomaly alerts passing τ (v0.4) | 0.03 | 0.12 | 0.18, 0.00 |
| Query latency, measured alone | p50 139 ms / p99 165 ms at 1.29 M windows | p50 32 / p99 50 ms | - |

```bash
darius bench-replay gaia=path/GAIA openrca-bank=path/openrca openrca-market-1=path/openrca     openrca-market-2=path/openrca --cache path/cache --out results/v05 --jobs 12
```

### Dev/test split of the replays (v0.6)

v0.6 settings were chosen on dev only: GAIA weeks 1–4 and Market cloudbed-1. Test is GAIA weeks 5–9, Bank and Market cloudbed-2, scored once. Selection score J = right match and passes τ − never-seen failures passing τ. Protocol: [results/v06/dev_protocol.md](results/v06/dev_protocol.md). Reports: [test](results/v06/test-shift/report.md), [dev](results/v06/dev-shift/report.md).

| Test split, v0.5 → v0.6 | GAIA weeks 5–9 | OpenRCA Bank | OpenRCA Market-2 |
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

### Self-calibrated strictness and a held-out system (v0.7)

Every v0.6 recording is dev, and OpenRCA Telecom, never seen before, is test. Protocol: [results/v07/dev_protocol.md](results/v07/dev_protocol.md). Choice: [results/v07/dev_choice.json](results/v07/dev_choice.json).

| Dev, v0.6 → v0.7 default | GAIA (62 days) | Bank | Market-1 | Market-2 |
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
| J | +0.106 (the same for v0.6 and v0.7) |
| Repeats vetoed as closer to normal history | 37 of 44 |

With trace-derived latency on Telecom's containers, which otherwise carry only CPU and memory, R@1 is 0.818, right-and-pass 0.364 and J +0.318. Dev had called trace roles a tie (+0.002), so they were not adopted. Test disagrees in size: on Bank and Market traces replaced live proxy metrics, while on Telecom they filled dead slots. See findings, v0.7.

| Query latency alone, GAIA 62 days (1.11 M windows) | p50 | p99 |
| --- | --- | --- |
| v0.6 | 136 ms | 152 ms |
| v0.7, same results | 69 ms | 79 ms |

```bash
python scripts/v07_replay.py dev-base --jobs 8          # and dev-traces; test runs only once dev_choice.json exists
python results/v07/select.py dev
python scripts/v07_latency.py path/cache/gaia path/latency-store
```

### The veto, dead-slot trace roles and hysteresis (v0.8, dev only)

Telecom is now dev; no held-out test set has been picked yet ([candidates](results/v08/test_candidates.md)). Protocol: [results/v08/dev_protocol.md](results/v08/dev_protocol.md). Choice: [results/v08/dev_choice.json](results/v08/dev_choice.json).

| Mean dev J (GAIA, Bank, Market-1, Market-2, Telecom) | No traces | Traces in every slot | Traces in dead slots |
| --- | --- | --- | --- |
| v0.7 default | 0.209 | 0.253 | **0.248** (chosen) |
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

### Telecom's cause, veto options on trace stores, all-or-nothing traces (v0.9, dev only)

Protocol: [results/v09/dev_protocol.md](results/v09/dev_protocol.md). Choice: [results/v09/dev_choice.json](results/v09/dev_choice.json). The test set could not be downloaded.

| Mean dev J, trace roles in dead slots | GAIA | Bank | Market-1 | Market-2 | Telecom | Mean |
| --- | --- | --- | --- | --- | --- | --- |
| v0.8 default | +0.862 | −0.028 | +0.037 | +0.050 | +0.318 | 0.248 |
| background against the own service only | +0.729 | −0.028 | +0.032 | +0.078 | +0.318 | 0.226 |
| DTW on live roles only | +0.861 | −0.082 | +0.041 | +0.066 | +0.326 | 0.243 |
| veto against the own service only | +0.869 | −0.116 | +0.060 | +0.063 | +0.409 | 0.257 |
| **veto margin by live roles** (v0.9) | +0.869 | +0.004 | +0.045 | +0.059 | +0.318 | **0.259** |

- **Trace rule:** no rule beat the v0.8 dead-slot rule. The all-or-nothing rule is identical to the v0.7 rule except on Bank, where it was the worst.
- **Replays are not bit-reproducible:** a last-bit float difference can change the calibration sample and so τ. On Telecom that moves mean dev J by up to 0.009, about the size of the 0.01 tie margin. See findings, v0.9.

```bash
python scripts/v09_replay.py dev-base --jobs 6          # and dev-traces, dev-deadtraces, dev-aontraces
python results/v09/select.py dev
```

## What the benchmarks say

Details and numbers are in [docs/findings.md](docs/findings.md).

1. **Background contrast** cuts synthetic look-alike false matches from 34% to 4%. On RCAEval it is mixed: open-set AUROC goes up on RE2-SS and down on RE1. Set `background_penalty = 0` if your fleet has few routine look-alikes.
2. **Damped deltas.** Step-to-step deltas of real, noisy metrics swamped the level shape. Damping them (weight 0.3) raised RE2-SS R@5 from 0.911 to 0.944 and cross-service R@1 from 0.467 to 0.578. RE2-SS was held out from that decision.
3. **Thresholds must be calibrated per deployment.** A threshold carried from one system to another passed 2% of repeats, so v0.2 calibrates itself.
4. **DTW-kNN ranks better on real data but accepts 56–98% of normal look-alikes.** Its advantage is magnitude, not time warping. A magnitude-aware rerank of the top incidents is the clearest next step.
5. **Logs matter on real data.** Fused metrics + logs reaches R@5 0.944 on RE2-SS, against 0.878 for metrics alone.
6. **v0.3: the synthetic dev split cannot tune the reranker.**
   - Dev chose fusion weights under which the reranker never changes the top-1.
   - Letting DTW fully order darius's top 10 (untuned, run after seeing RCAEval) gives R@1 0.984 / 0.760 / 0.633 on RE1-OB / RE1-SS / RE2-SS. That matches or beats DTW-kNN on RE1 while keeping darius's look-alike rejection.
   - The next version should tune on a held-out real system.
7. **v0.3: the magnitude term is a small, consistent gain.** R@1 rises on every test set and synthetic look-alike false matches halve. It costs R@5 on RE2-SS (0.944 → 0.922).
8. **New vs known is unsolved on real data.** At their own thresholds, 65–87% of never-labelled RCAEval fault types pass as repeats; synthetic data shows only 3–6%.
9. **v0.4: tuning on real data makes the reranker matter.**
   - Ranking: R@1 +6.4 points on RE1-SS (above DTW-kNN) and +4.4 on RE2-SS. Cross-service R@1 on RE2-SS beats DTW-kNN.
   - The RE2-SS R@1 target of 0.656 is still not met (0.622).
   - The new novelty term raises open-set AUROC on RE1-SS (+0.087) but lowers it on RE2-SS (−0.030) and synthetic (−0.024).
   - Cost: in the product, about one repeat in five now comes back "may be new" on the synthetic fleet, against one in ten for v0.3.
10. **v0.4: RE1-OB alone could not test the product's threshold.**
    - Its best setting would have passed only 46% of synthetic repeats under self-calibration.
    - A check on the synthetic dev fleet now gates the choice. It was added after seeing that failure.
11. **v0.5: under its own threshold, the v0.4 novelty term rejects most real repeats.**
    - On every long recording, right-match-and-pass with the term is a fifth to a half of the rate without it. On GAIA it also lowers open-set AUROC (0.960 → 0.868).
    - The default is unchanged, because these recordings are test data. `novelty_gamma = 0` is what the numbers support.
12. **v0.5: over weeks, normal history starts to look like incidents.**
    - Robust z-scores saturate in normal operation: up to 37% of normal steps on Bank sit at the clip.
    - Metric vectors are unit length, so a 0.03 memory flicker points the same way as a 0.12 memory fault.
    - Background contrast then cancels real matches. On GAIA, right-and-pass drops from 0.37 in week 1 to 0.01 in week 2 before partly recovering.
13. **v0.6: correcting the baseline level after a sustained shift is the biggest single gain.**
    - Normal GAIA steps with any |z| ≥ 3 fall from 43% to 11% on the test weeks, with no loss of fault signal.
    - Alert-vs-normal AUROC by window size rises from 0.76 to 0.95.
    - Counting between-hour spread in the scale was weaker, and on dev it cost fault signal.
14. **v0.6: the magnitude term was being bypassed.** An incident's windows found in history carried an unadjusted score, which outranked the adjusted library copy. Applying it to history hits gave a small gain on both splits (test J +0.014 to +0.023). On some systems, slightly more background alerts pass.
15. **v0.6: the novelty term trades one system against another.**
    - Out of the gate: GAIA right-and-pass is 0.76 → 0.92 on test.
    - But never-seen Market failures passing jump from 4% to 43%.
    - Dev chose "off" over "ranking only" by 0.002 AUROC; on test, ranking-only was ahead by 0.019 (all on Market).
16. **v0.7: darius can tell when its own library can't be trusted.** Leave-one-out R@1 over its incident library tracks the replay's R@1 (GAIA 0.83–1.0 vs 0.97; Bank and Market 0.22–0.48 vs 0.31–0.47). Using it to choose strictness raised mean dev J from 0.129 to 0.235. On Market the gain is strictness, not better matching.
17. **v0.7: trace latency helps where it fills dead slots, not where it replaces live proxies.** On Bank and Market-1, R@1 fell when span latency replaced proxy metrics, and dev called it a tie. On Telecom, where the containers had only CPU and memory, it raised J from 0.106 to 0.318.
18. **v0.7: on a held-out system, ranking held up and the veto did not.** On Telecom, 77% of repeats rank right, but the ratio veto rejects 37 of 44 repeats: containers with only CPU and memory look like each other's normal history.
19. **v0.7: query time was not in the scan.** Library chaining and fp16 copies took most of it. Removing them halved latency with the same results; more threads did not help.
20. **v0.8: on Telecom, the veto was hiding a threshold problem.** Three ways to veto less cut vetoed repeats from 37 to 19–23 of 44, but τ rose from about −100 to a real score, and the same repeats failed the threshold instead. Unlabelled CPU bumps on two-metric containers score like CPU faults; that is the cause to fix, not the veto.
21. **v0.8: span latency helps where every latency slot is dead, not where it sits next to a live proxy.** On Telecom it raised J from 0.106 to 0.318. On Market, filling only the dead slots beside a live packet-count proxy lowered Market-1 R@1 from 0.472 to 0.302.
22. **v0.9: contrasting an alert only with its own service's history hurts.** On GAIA it lowered the background score for repeats and bumps alike, the threshold rose, and right-and-pass fell from 0.86 to 0.73.
23. **v0.9: the replay's threshold is sensitive to one stored window.** The calibration sample is drawn by position in a pool; a last-bit float difference that keeps one more window shifts the whole sample. Decisions were identical across runs; τ was not.

## Limitations

- RCAEval recordings are short (12–70 min), so z-scores use each case's pre-injection period instead of the seasonal baseline. Queries use the root-cause service, which is an oracle choice; real alerts often fire on the frontend.
- On harder systems (Sock Shop, 6 fault types), the top-1 match is the right fault type only 58–70% of the time. The right one is usually in the top 5 (92–95%).
- darius rejects normal traffic on real data, but most never-labelled fault types still clear the threshold (see findings, v0.3 and v0.4). Treat "matches INC-x" as "looks like an incident of this family", not as proof of the same root cause.
- When its library can't tell its incidents apart (OpenRCA Bank and Market), darius gets strict: few never-seen failures pass, but few real repeats pass either (6–15% on Market). When the library's own R@1 sits near the 0.7 cut (Telecom), the mode can switch from day to day; `strict_band = 0.05` stops that.
- On systems whose components have few live metrics (Telecom containers: CPU and memory only), most repeats are rejected. Loosening the ratio veto (`veto_scope`, `veto_live`) does not help on its own: the self-calibrated threshold then rejects them, because unlabelled windows there score as high as real repeats.
- v0.8 and v0.9 have no held-out test result: the 2025 CCF AIOps Challenge data could not be downloaded.
- Replays are not bit-reproducible across processes: the self-calibrated τ can differ when one stored window differs, which on Telecom moved mean dev J by up to 0.009.
- On long recordings, the seasonal z-score still saturates for metrics that are flat within an hour but shift between hours. The v0.6 level correction cuts this sharply on GAIA, less on Bank (50% of normal steps at |z| ≥ 3, down from 69%). On Bank it also absorbs some faults. See findings, v0.5 and v0.6.
- Query latency grows linearly with history: p99 79 ms at two months and 1.1 M windows (v0.7), under the 100 ms target.
- RE2 logs were capped at 20 lines per service per 10 s and truncated to 200 characters to keep Drain3 tractable. Production ingest has no such cap yet; add one before pointing a chatty service at it.
- No exponential histograms (OTLP), no multi-tenant isolation, single process.

## Layout

```
src/darius/
  config.py      geometry, roles, engine defaults (synthetic dev split; RE1-OB; replay dev split)
  featurize.py   seasonal baseline, metric/log vectors (batch + streaming)
  rabitq.py      IVF + 1-bit RaBitQ, LUT scan and distance estimate (numba kernels when available)
  segments.py    exact and RaBitQ segments, FlatView, temporal chain scoring
  store.py       hot/daily/weekly tiers, retention, incident library, z-score series
  query.py       search, background contrast, incident ranking, hybrid gate + rerank
  rerank.py      DTW/Euclidean distances, magnitude term, novelty term, rank fusion, ratio veto
  engine.py      streaming ingest with watermarks, self-calibration, library leave-one-out R@1
  server.py      FastAPI app, auth, OTLP and remote_write receivers
  ingest/        metric-to-role mapping, OTLP and remote_write decoding
  notify.py      Slack text and alert annotations
  sim.py         synthetic fleet + fault injection
  bench/         synthetic dev/test benchmark (+ v0.3 stage), RCAEval harness, v0.4 real-dev tuning,
                 multi-week replay (replay.py, v0.5; dev/test spans and variants, v0.6; v0.7 variants),
                 GAIA/OpenRCA loaders incl. Telecom (recordings.py), trace-derived roles (traces.py, v0.7;
                 dead-slot rule, v0.8), Windows power-throttling helper for replay workers (winproc.py)
docs/            findings, integrations
examples/        OTel Collector, Prometheus, mapping rules
scripts/         one-off tools: latency probes, z-scale probe, v0.6-v0.9 replay drivers, trace caches,
                 Bank fault-length check, v0.8 structure probe (live roles, dead slots), no_power_throttle
results/         reports and raw JSON
```

License: Apache-2.0.
