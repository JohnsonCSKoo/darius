# darius

When an alert fires, darius answers one question: has this failure happened before, and which incident was it?

It embeds 5-minute windows of service metrics and log templates as vectors, keeps months of history as 1-bit RaBitQ codes (about 64 B of RAM per window), and attaches the closest past incidents to Alertmanager notifications.

Status: working prototype. Everything below runs, but every number comes from a synthetic fleet, not production traffic. Read [Limitations](#limitations) before relying on it.

```
[FIRING] checkout-api ServiceDegraded
darius  0.59  INC-008  network delay  cart  2026-01-06 11:01 UTC  https://runbooks.example/network_delay
```

## Quick start

```bash
python -m venv .venv && . .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -e ".[dev,bench]"

darius demo                                        # replay a simulated fleet, label incidents, fire alerts
darius serve --data ./data --port 8080             # HTTP API
darius bench --out results                         # full benchmark, ~11 min
pytest
```

Docker: `docker build -t darius . && docker run -p 8080:8080 -v $PWD/data:/data darius`.

## How it works

```
metrics ─► 10 s steps ─► seasonal robust z-score ─► 30 levels + 29 deltas x 8 roles ─► 256-d ─┐
logs ────► Drain3 templates (hosts/IPs/IDs masked) ─► TF-IDF counts ─► hashed 128-d ─────────┤
                                                                                              ▼
                     hot tier (today, exact) ─► daily RaBitQ segments ─► weekly (thinned) ─► dropped at retention
                     incident library (labelled windows, exact, permanent)
                                                                                              ▲
alert ─► last 3 windows of the service ─► search library + history ─► fp16 rerank ─► temporal check
      ─► group by incident ─► threshold ─► Slack / alert annotations / JSON
```

- **Window:** the trailing 5 minutes of one service at 10 s resolution, stored every 30 s.
- **Metric roles:** `cpu mem rps p50 p95 p99 error_rate saturation`. A missing role is z = 0. Matching works per role, never per hostname.
- **Baseline:** median and MAD for the same hour-of-week over the previous 4 weeks. It falls back to the same hour over the previous 3 days, then the previous 3 hours.
- **Fusion:** `0.6 · metric score + 0.4 · log score` (inner products of L2-normalized vectors). A query window with no log lines is scored on metrics alone.
- **Temporal check:** for each candidate, the windows 30 s and 60 s earlier must also match (±2 steps).
- **Threshold:** 0.58, the benchmark's 10th-percentile score of real repeats. Below it, the alert says "no confident match" and shows the closest candidate.
- **Storage:** see the table below. Small segments scan flat. Above 20k windows, a segment uses IVF with √n/2 lists.

| Tier | Contents | Index | Lifetime |
| --- | --- | --- | --- |
| Hot | Current UTC day | Exact float32 | Sealed at day end |
| Daily | One segment per service per day | RaBitQ: 32 B metric code + 16 B log code + fp16 factors in RAM; fp16 vectors memory-mapped from disk for rerank | Merged after 7 days |
| Weekly | Merged days; normal windows (peak \|z\| < 3) thinned 1 in 3 | Same | Dropped after `retention_days` (90) |
| Incident library | Windows from incident start to end + 5 min | Exact float32 | Permanent |

Labelled incidents are always scored from the exact library. RaBitQ history search finds unlabelled look-alikes and serves as the fallback once library windows age out.

## HTTP API

| Endpoint | Body |
| --- | --- |
| `POST /v1/metrics` | `{"service", "samples": [{"ts", "values": {"cpu": 0.7, "p99": 412}}]}` |
| `POST /v1/logs` | `{"service", "lines": [{"ts", "line"}]}` |
| `POST /v1/ingest` | Both of the above in one call (bulk backfill, any order) |
| `POST /v1/alertmanager` | Alertmanager webhook payload. Returns annotations and Slack text per firing alert; posts to `DARIUS_SLACK_WEBHOOK` if set |
| `POST /v1/query` | `{"service", "at"?}` |
| `POST /v1/incidents` / `GET /v1/incidents` | `{"id", "service", "start", "end", "title", "url"}` |
| `GET /v1/stats`, `POST /v1/admin/save`, `GET /healthz` | |

- **Late data:** a step closes once data 30 s newer arrives (`allowed_lateness_s`). Data for an already-closed step is dropped and counted.
- **Prometheus:** `darius serve --prometheus prom.json` polls PromQL per role every 10 s (see `src/darius/prometheus.py`).
- **Bulk labels:** `darius label` and `darius import-alerts` add incidents from the command line.

## Benchmark

Full report: [results/report.md](results/report.md). Raw numbers: [results/results.json](results/results.json).

**Setup:**

- **Fleet:** 10 services × 14 days at 10 s resolution (403k windows, 1.8M log lines).
- **Faults:** 10 fault types × 10 occurrences each. Every occurrence has a random service, magnitude, duration, hostnames, IPs and dependency. 30% use reworded log messages.
- **Look-alikes:** 140 queries on benign deploys, traffic surges and quiet moments, which should not match.
- **Scoring:** a hit counts when it is the same fault type, and only incidents that ended before the alert count.
- **Open-set AUROC:** two fault types at a time are removed from the labels.

| Method | R@1 | R@5 | MRR | Open-set AUROC | False match @τ | p50 ms |
| --- | --- | --- | --- | --- | --- | --- |
| **darius** (fused, temporal) | **0.967** | **0.989** | **0.977** | **0.956** | 0.300 | 23 |
| darius, single window | 0.944 | 0.989 | 0.966 | 0.958 | 0.314 | 3 |
| darius, metrics only | 0.889 | 0.967 | 0.923 | 0.804 | 0.671 | 28 |
| darius, logs only | 0.856 | 0.933 | 0.890 | 0.892 | 1.000 | 27 |
| DTW-kNN (incident windows) | 0.933 | 0.956 | 0.947 | 0.912 | 0.371 | 35 |
| MASS / matrix profile | 0.644 | 0.889 | 0.744 | 0.661 | 0.807 | 210 |
| Drain3 template-set Jaccard | 0.800 | 0.878 | 0.837 | 0.914 | 0.464 | 29 |
| MinHash LSH | 0.800 | 0.889 | 0.836 | 0.911 | 0.450 | 82 |

τ is set so that 90% of real repeats clear it. "False match @τ" is the share of look-alike queries that also clear it.

**Compression and cost**

| Question | Result |
| --- | --- |
| Does RaBitQ lose incidents? | No. History-only retrieval: R@5 0.922 for both exact float32 and tiered RaBitQ + fp16 rerank. Open-set AUROC 0.942 for both. |
| RAM per window | 64.5 B (daily), 64.3 B (tiered). Disk: 835 B. |
| Nearest-neighbour fidelity (incident queries, 403k vectors) | darius IVF-RaBitQ + rerank: recall@10 0.920 at 41 B/vec. faiss `IndexIVFRaBitQ`: 0.919 at 49 B/vec. faiss HNSW M16: 0.735 at 1,168 B/vec, of which about 144 B is graph. HNSW SQ8: 0.729 at 400 B/vec. |
| Fan-out (Python, one thread) | p99 94.5 ms at 90 daily segments; 140 ms at 140 segments. |
| Ingest | 293k windows/s (batch metric featurization), 114k log lines/s (Drain3), 7.6k steps/s (streaming engine, one core). |

## Findings

- **Fusion is what separates repeats from new failures.** Each modality alone ranks reasonably (R@5 0.97 / 0.93), but alone they give open-set AUROC 0.80 / 0.89. Fused, it rises to 0.956. Metrics carry the shape; logs veto look-alikes that have the right shape but the wrong messages.
- **Plain L2 normalization beat the soft-floor variant** (v / max(|v|, floor)). The floor cuts false matches on quiet moments from 0.55 to 0.08, but it drops AUROC to 0.895 and raises deploy false matches to 0.99. The floor is kept as a config option and an ablation row.
- **The temporal check adds little here:** MRR goes from 0.966 to 0.977, and p50 latency from 3 ms to 23 ms. Keep it, but it is not where the accuracy comes from.
- **Fusion weight:** `w_metrics = 0.7` gives the same recall with false matches at 0.19 instead of 0.30. The default stays at 0.6 to avoid tuning on the test set. Re-tune on real data.
- **HNSW is the wrong index for this workload.** Its graph alone costs more RAM than a RaBitQ code plus factors, recall at ef=64 was lower, and builds took 87–290 s against about 2 s. Partitioned flat/IVF RaBitQ scans are enough.

## Limitations

- **Synthetic data only.** The simulator is plausible, but faults are cleaner than production. The next step is RCAEval or chaos runs on the OpenTelemetry Demo.
- **False matches are not solved.** At τ, 55% of quiet moments and 80% of traffic surges still clear the threshold. Surges look like cache stampedes by construction. In production, alert rules gate queries, so quiet moments are rarely queried; surges remain a real risk.
- **Small fleets give weaker scores early.** The demo, with 3 services over 4 days, scores repeats around 0.5–0.6 because log IDF has little history.
- **Latency grows linearly with segment count in Python.** The fix is a single concatenated code array per tier, or a native core.
- **Missing pieces:** no auth on the HTTP API, no Prometheus `remote_write` receiver (polling only), and no OTLP receiver yet.

## Layout

```
src/darius/
  config.py      geometry, roles, engine defaults
  featurize.py   seasonal baseline, metric/log vectors (batch + streaming)
  rabitq.py      IVF + 1-bit RaBitQ, LUT scan
  segments.py    exact and RaBitQ segments, temporal chain scoring
  store.py       hot/daily/weekly tiers, retention, incident library
  query.py       search, incident ranking, thresholds
  engine.py      streaming ingest with watermarks
  server.py      FastAPI app;  notify.py Slack/annotations;  prometheus.py poller
  sim.py         synthetic fleet + fault injection
  bench/         dataset prep, baselines, runner, report
tests/           unit + HTTP end-to-end
results/         benchmark report and raw JSON
```

License: Apache-2.0.
