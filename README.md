# darius

When an alert fires, darius answers one question: has this failure happened before, and which incident was it?

It embeds 5-minute windows of service metrics and log templates as vectors and keeps months of history as 1-bit RaBitQ codes (about 60 B of RAM per window). It compares the failure against labelled incidents and against normal history, then attaches the closest past incident to the Alertmanager notification, or says it looks new.

**Status: v0.4 prototype, tuned on real fault-injection recordings (RCAEval RE1-OB) and tested on another application (Sock Shop) and a synthetic fleet.** It works end to end. On real data it reliably rejects normal traffic, but its top-1 match is right only 62–98% of the time, and it does not yet tell a new fault type from a known one. Read [docs/findings.md](docs/findings.md) before relying on it.

```
[FIRING] checkout-api ServiceDegraded
darius  0.49  INC-008  network delay  cart  2026-01-06 11:01 UTC  https://runbooks.example/network_delay
        0.47  INC-001  pool exhaustion  cart  2026-01-08 11:56 UTC  https://runbooks.example/pool_exhaustion
        0.47  INC-002  pool exhaustion  checkout-api  2026-01-06 19:14 UTC  https://runbooks.example/pool_exhaustion
        (similarity; normal history scores 0.41)
```

That is `darius demo` output under the v0.3 defaults: a 3-service, 4-day replay. The first line is the earlier occurrence of the same fault on a different service.

Under the v0.4 defaults, the same demo:
- rejects the benign deploy (`vetoed: closer to normal history`);
- still ranks INC-008 first for the real repeat, but reports `no confident match (decision -0.21 < threshold -0.11)`.

That miss is the trade-off v0.4 makes; see [Findings](#what-the-benchmarks-say).

## Quick start

```bash
python -m venv .venv && . .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -e ".[fast,dev,bench]"                 # fast = numba scan kernel (optional, ~10x faster)

darius demo                                        # replay a simulated fleet, label incidents, fire alerts
darius serve --data ./data --port 8090             # HTTP API (set DARIUS_API_TOKEN to require auth)
darius bench --out results                         # synthetic dev/test benchmark, ~25 min
pytest                                             # 36 tests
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
metrics -> 10 s steps -> seasonal robust z-score -> 30 levels + 0.3 x 29 deltas per role -> 256-d
logs ----> Drain3 templates (hosts/IPs/IDs masked) -> TF-IDF counts -> hashed 128-d
                 |
   hot tier (exact) -> daily RaBitQ segments -> weekly (thinned) -> dropped at retention
   incident library (labelled windows, exact, permanent)
                 |
alert -> last 3 windows -> library score per incident (fused 0.5 metrics / 0.5 logs, x magnitude term)
      -> minus best score against unlabelled history (one FlatView scan over all segments)
      -> minus novelty term (relative DTW mismatch to the closest shortlisted incident)
      -> gate: self-calibrated threshold (+ ratio veto)          -> "looks new"
      -> rerank darius's top 20 by DTW on raw z windows          -> Slack / annotations / JSON
```

- **Background contrast:** a failure shape that normal history is full of, such as traffic surges or quiet periods, is not evidence of a repeat. The incident score is reduced by the best match in unlabelled history.
- **Self-calibrated threshold:** darius scores about 200 of its own anomalous-but-unlabelled windows (peak |z| ≥ 3) and sets the threshold at their 95th percentile. It recalibrates after each label and at each daily seal (`POST /v1/admin/calibrate` forces a run). One fixed threshold does not transfer between deployments; see findings.
- **Hybrid scoring.** Each part is a config switch. v0.4 defaults were chosen on RCAEval RE1-OB, with a self-calibration check on the synthetic dev fleet.
  - **Shortlist rerank** (`rerank = "dtw"`, K = 20, `rerank_alpha = 0.25`): re-orders darius's top 20 by DTW distance on raw z-score windows, using rank fusion that mostly trusts the reranker.
  - **Magnitude term** (`magnitude_beta = 0.5`): penalizes an incident whose window is much bigger or smaller than the alert's.
  - **Novelty term** (`novelty_gamma = 2.0`): lowers the decision by the relative distance to the closest shortlisted incident. Set it to 0 if too many repeats come back "may be new".
  - **Ratio veto** (`rerank_ratio_max = 1.25`): turns a match into "looks new" when the alert sits closer to unlabelled normal history than to the best incident.
- **Storage:**
  - Segments under 20k windows are flat and zero-centred, so a single lookup table covers every segment. A numba kernel scans them all at once.
  - RAM per window: 32 B metric code + 16 B log code + four fp16 factors + 4 B uint32 timestamp.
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

## Limitations

- RCAEval recordings are short (12–70 min), so z-scores use each case's pre-injection period instead of the seasonal baseline. Queries use the root-cause service, which is an oracle choice; real alerts often fire on the frontend.
- On harder systems (Sock Shop, 6 fault types), the top-1 match is the right fault type only 58–70% of the time. The right one is usually in the top 5 (92–95%).
- darius rejects normal traffic on real data, but most never-labelled fault types still clear the threshold (see findings, v0.3 and v0.4). Treat "matches INC-x" as "looks like an incident of this family", not as proof of the same root cause.
- The v0.4 defaults trade repeat recall for strictness. On the synthetic fleet, about one real repeat in five is reported as "may be new"; `novelty_gamma = 0` relaxes this. RCAEval cannot measure the product's self-calibration, because it has no anomalous unlabelled windows.
- RE2 logs were capped at 20 lines per service per 10 s and truncated to 200 characters to keep Drain3 tractable. Production ingest has no such cap yet; add one before pointing a chatty service at it.
- No exponential histograms (OTLP), no multi-tenant isolation, single process.

## Layout

```
src/darius/
  config.py      geometry, roles, engine defaults (chosen on the synthetic dev split)
  featurize.py   seasonal baseline, metric/log vectors (batch + streaming)
  rabitq.py      IVF + 1-bit RaBitQ, LUT scan (numba kernel when available)
  segments.py    exact and RaBitQ segments, FlatView, temporal chain scoring
  store.py       hot/daily/weekly tiers, retention, incident library, z-score series
  query.py       search, background contrast, incident ranking, hybrid gate + rerank
  rerank.py      DTW/Euclidean distances, magnitude term, novelty term, rank fusion, ratio veto
  engine.py      streaming ingest with watermarks, self-calibration
  server.py      FastAPI app, auth, OTLP and remote_write receivers
  ingest/        metric-to-role mapping, OTLP and remote_write decoding
  notify.py      Slack text and alert annotations
  sim.py         synthetic fleet + fault injection
  bench/         synthetic dev/test benchmark (+ v0.3 stage), RCAEval harness, v0.4 real-dev tuning, self-calibration check
docs/            findings, integrations
examples/        OTel Collector, Prometheus, mapping rules
results/         reports and raw JSON
```

License: Apache-2.0.
