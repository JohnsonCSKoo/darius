# darius

When an alert fires, darius answers one question: has this failure happened before, and which incident was it?

It embeds 5-minute windows of service metrics and log templates as vectors and keeps months of history as 1-bit RaBitQ codes (about 60 B of RAM per window). It compares the failure against labelled incidents and against normal history, then attaches the closest past incident to the Alertmanager notification, or says it looks new.

**Status: v0.2 prototype, benchmarked on synthetic data and on real fault-injection recordings (RCAEval).** It works end to end, but real-data accuracy is moderate on harder systems. Read [docs/findings.md](docs/findings.md) before relying on it.

```
[FIRING] checkout-api ServiceDegraded
darius  0.49  INC-008  network delay  cart  2026-01-06 11:01 UTC  https://runbooks.example/network_delay
        0.47  INC-001  pool exhaustion  cart  2026-01-08 11:56 UTC  https://runbooks.example/pool_exhaustion
        0.47  INC-002  pool exhaustion  checkout-api  2026-01-06 19:14 UTC  https://runbooks.example/pool_exhaustion
        (similarity; normal history scores 0.41)
```

That is `darius demo` output: a 3-service, 4-day replay. The first line is the earlier occurrence of the same fault on a different service. In the same demo, a benign deploy on day 1 is still reported as `bad deploy` (a bad deploy starts exactly like a deploy), because after one day darius has not yet seen enough routine deploys to discount them.

## Quick start

```bash
python -m venv .venv && . .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -e ".[fast,dev,bench]"                 # fast = numba scan kernel (optional, ~10x faster)

darius demo                                        # replay a simulated fleet, label incidents, fire alerts
darius serve --data ./data --port 8090             # HTTP API (set DARIUS_API_TOKEN to require auth)
darius bench --out results                         # synthetic dev/test benchmark, ~25 min
pytest                                             # 22 tests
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
alert -> last 3 windows -> library score per incident (fused 0.5 metrics / 0.5 logs)
      -> minus best score against unlabelled history (one FlatView scan over all segments)
      -> self-calibrated threshold -> Slack / annotations / JSON
```

- **Background contrast:** a failure shape that normal history is full of, such as traffic surges or quiet periods, is not evidence of a repeat. The incident score is reduced by the best match in unlabelled history.
- **Self-calibrated threshold:** darius scores about 200 of its own anomalous-but-unlabelled windows (peak |z| ≥ 3) and sets the threshold at their 95th percentile. It recalibrates after each label and at each daily seal (`POST /v1/admin/calibrate` forces a run). One fixed threshold does not transfer between deployments; see findings.
- **Storage:**
  - Segments under 20k windows are flat and zero-centred, so a single lookup table covers every segment. A numba kernel scans them all at once.
  - RAM per window: 32 B metric code + 16 B log code + four fp16 factors + 4 B uint32 timestamp.
  - Float16 vectors for rerank stay on disk, memory-mapped.

## Benchmarks

**Synthetic** ([report](results/report.md)): 10 services × 14 days, 10 fault types × 10 occurrences, 140 benign look-alikes (deploys, surges, quiet moments). Everything is tuned on a separate dev fleet and scored on the test fleet at the dev threshold.

| Method | R@1 | R@5 | Open-set AUROC | Repeats pass τ | Look-alikes pass τ |
| --- | --- | --- | --- | --- | --- |
| **darius** | 0.944 | 0.989 | **0.990** | 0.93 | **0.043** |
| darius, no background contrast | 0.944 | 0.989 | 0.947 | 0.86 | 0.343 |
| DTW-kNN | 0.933 | 0.956 | 0.912 | 0.91 | 0.436 |
| Drain3 template-set Jaccard | 0.800 | 0.878 | 0.914 | 0.98 | 0.464 |
| MASS / matrix profile | 0.644 | 0.889 | 0.661 | 0.86 | 0.750 |

With the self-calibrated threshold instead of the dev one, 92% of repeats pass, against 1% of held-out look-alikes and 3% of never-labelled fault types.

**RCAEval**: real fault injection on microservice demos ([RE1](results/rcaeval-re1/rcaeval.md), [RE2](results/rcaeval-re2/rcaeval.md)). Leave-one-case-out; a hit is relevant when it has the same fault type. "Cross-svc" ignores cases on the query's own service. Look-alikes are normal pre-injection windows.

| System (cases) | Method | R@1 | R@5 | Cross-svc R@1 | Open-set AUROC | Look-alikes pass own τ |
| --- | --- | --- | --- | --- | --- | --- |
| RE1-OB (125, metrics) | darius | 0.952 | 0.984 | 0.840 | 0.710 | 0.00 |
| | DTW-kNN | 0.984 | 1.000 | 0.880 | 0.965 | 0.56 |
| RE1-SS (125, metrics) | darius | 0.672 | 0.952 | 0.560 | 0.577 | n/a |
| | DTW-kNN | 0.752 | 0.936 | 0.608 | 0.684 | n/a |
| RE2-SS (90, metrics + logs) | darius | 0.567 | 0.944 | 0.578 | 0.625 | 0.00 |
| | DTW-kNN | 0.656 | 0.944 | 0.611 | 0.607 | 0.98 |
| | MASS | 0.278 | 0.644 | 0.311 | 0.548 | 0.28 |

**Engineering:**

| | Result |
| --- | --- |
| RAM | 60.3 B/window |
| Compression cost | RaBitQ history retrieval matches exact float32 (R@5 0.922 both) |
| Query p99 at 140 daily segments | 64 ms (164 ms per segment in v0.1) |
| Nearest-neighbour fidelity | IVF-RaBitQ recall@10 0.958 at 41 B/vec, vs faiss HNSW 0.843 at 1,168 B/vec |

To reproduce RCAEval, download the subsets from [Zenodo 14590730](https://zenodo.org/records/14590730), unzip, then run:

```bash
darius bench-rcaeval RE1-OB=path/RE1-OB RE1-SS=path/RE1-SS --out results/rcaeval-re1
darius bench-rcaeval RE2-SS=path/RE2-SS --out results/rcaeval-re2
```

## What the benchmarks say

Details and numbers are in [docs/findings.md](docs/findings.md).

1. **Background contrast** cuts synthetic look-alike false matches from 34% to 4%. On RCAEval it is mixed: open-set AUROC goes up on RE2-SS and down on RE1. Set `background_penalty = 0` if your fleet has few routine look-alikes.
2. **Damped deltas.** Step-to-step deltas of real, noisy metrics swamped the level shape. Damping them (weight 0.3) raised RE2-SS R@5 from 0.911 to 0.944 and cross-service R@1 from 0.467 to 0.578. RE2-SS was held out from that decision.
3. **Thresholds must be calibrated per deployment.** A threshold carried from one system to another passed 2% of repeats, so v0.2 calibrates itself.
4. **DTW-kNN ranks better on real data but accepts 56–98% of normal look-alikes.** Its advantage is magnitude, not time warping. A magnitude-aware rerank of the top incidents is the clearest next step.
5. **Logs matter on real data.** Fused metrics + logs reaches R@5 0.944 on RE2-SS, against 0.878 for metrics alone.

## Limitations

- RCAEval recordings are short (12–70 min), so z-scores use each case's pre-injection period instead of the seasonal baseline. Queries use the root-cause service, which is an oracle choice; real alerts often fire on the frontend.
- On harder systems (Sock Shop, 6 fault types), the top-1 match is the right fault type only 57–67% of the time. The right one is usually in the top 5 (94–95%).
- RE2 logs were capped at 20 lines per service per 10 s and truncated to 200 characters to keep Drain3 tractable. Production ingest has no such cap yet; add one before pointing a chatty service at it.
- No exponential histograms (OTLP), no multi-tenant isolation, single process.

## Layout

```
src/darius/
  config.py      geometry, roles, engine defaults (chosen on the synthetic dev split)
  featurize.py   seasonal baseline, metric/log vectors (batch + streaming)
  rabitq.py      IVF + 1-bit RaBitQ, LUT scan (numba kernel when available)
  segments.py    exact and RaBitQ segments, FlatView, temporal chain scoring
  store.py       hot/daily/weekly tiers, retention, incident library
  query.py       search, background contrast, incident ranking
  engine.py      streaming ingest with watermarks, self-calibration
  server.py      FastAPI app, auth, OTLP and remote_write receivers
  ingest/        metric-to-role mapping, OTLP and remote_write decoding
  notify.py      Slack text and alert annotations
  sim.py         synthetic fleet + fault injection
  bench/         synthetic dev/test benchmark, RCAEval harness, diagnostics
docs/            findings, integrations
examples/        OTel Collector, Prometheus, mapping rules
results/         reports and raw JSON
```

License: Apache-2.0.
