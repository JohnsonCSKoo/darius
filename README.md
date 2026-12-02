# darius

![status: pre-alpha](https://img.shields.io/badge/status-pre--alpha-orange)
![python: 3.10+](https://img.shields.io/badge/python-3.10%2B-blue)
[![license: AGPL-3.0](https://img.shields.io/badge/license-AGPL--3.0-blue)](LICENSE)

darius matches a firing alert to your past incidents. It compares the last five minutes of a service's metrics and logs with every incident you have labelled, then names the one it looks like or says it may be new.

```
[FIRING] checkout-api ServiceDegraded
darius  0.49  INC-008  network delay  cart  2026-01-06 11:04 UTC  https://runbooks.example/network_delay
        0.47  INC-001  pool exhaustion  cart  2026-01-08 11:57 UTC  https://runbooks.example/pool_exhaustion
        0.47  INC-002  pool exhaustion  checkout-api  2026-01-06 19:15 UTC  https://runbooks.example/pool_exhaustion
        (similarity; normal history scores 0.19)
```

> **Pre-alpha.** It works well on one of the five recordings it was tested on and rejects most repeats on the other four. Read [Results](#results) and [Limitations](#limitations) before relying on it.

## Features

- Takes metrics and logs from OpenTelemetry, Prometheus or plain JSON, and alerts from Alertmanager.
- Matches across services: an alert on `checkout-api` can match an incident on `cart`.
- Compares each alert with normal history too, so routine spikes are less likely to look like incidents.
- Sets its own threshold from your data. There is no model to train.
- Keeps months of history in little memory: about 60 bytes of RAM per stored window.
- Runs as one Python process that stores everything in one directory.

## Quick start

Needs Python 3.10 or later.

```bash
git clone https://github.com/JohnsonCSKoo/darius
cd darius
python -m venv .venv && . .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -e ".[fast]"                          # fast adds numba, which speeds up queries

darius demo                                       # simulated services, incidents and alerts
darius serve --data ./data --port 8090            # the real server
```

Or with Docker:

```bash
docker build -t darius .
docker run -p 8090:8090 -v "$PWD/data:/data" -e DARIUS_API_TOKEN=change-me darius
```

The server listens on all interfaces. Without `DARIUS_API_TOKEN` it accepts requests from anyone who can reach it.

## Usage

### 1. Send telemetry

| Source | Endpoint |
| --- | --- |
| OpenTelemetry Collector | `POST /otlp/v1/metrics`, `POST /otlp/v1/logs` |
| Prometheus | `POST /api/v1/write` (remote write) |
| Anything else | `POST /v1/ingest` (JSON) |

Metric names are mapped to eight roles: `cpu mem rps p50 p95 p99 error_rate saturation`. Common OpenTelemetry and Prometheus names work without configuration. [docs/integrations.md](docs/integrations.md) covers custom mappings, and [examples/](examples/) has ready-made configs.

### 2. Label incidents

darius only knows the incidents you tell it about. Times are Unix seconds:

```bash
curl -X POST http://localhost:8090/v1/incidents \
  -H "Authorization: Bearer $DARIUS_API_TOKEN" -H "Content-Type: application/json" \
  -d '{"id": "INC-42", "service": "cart", "start": 1767697200, "end": 1767698400,
       "title": "network delay", "url": "https://runbooks.example/network_delay"}'
```

With the server stopped, `darius label` and `darius import-alerts` write to the data directory directly. An incident can only be matched if darius has telemetry for the time it covers.

### 3. Connect Alertmanager

Point a webhook at `POST /v1/alertmanager`. The response holds the matches, annotations and a ready-made text. Set `DARIUS_SLACK_WEBHOOK` to post that text to Slack.

### Configuration

| Variable | Purpose |
| --- | --- |
| `DARIUS_API_TOKEN` | Require this bearer token on every endpoint except `/healthz` |
| `DARIUS_SLACK_WEBHOOK` | Post alert answers to this Slack webhook |
| `DARIUS_MAPPING` | JSON file with your own metric-to-role rules |
| `DARIUS_SCAN_THREADS` | Threads for the history scan (default 4) |

## How it works

1. **Describe each window.** Every 30 seconds, the last five minutes of each service become one vector. Metrics are scored against the same hour in earlier weeks, and logs are reduced to template counts.
2. **Compress history.** Past windows are kept as 1-bit [RaBitQ](https://arxiv.org/abs/2405.12497) codes in RAM, with the full vectors on disk. Labelled incidents are kept exactly.
3. **Compare twice.** An alert's score is its similarity to the best incident, minus its similarity to the closest normal window.
4. **Decide.** The score must pass a threshold that darius sets from unusual but unlabelled windows in your own history.
5. **Rank.** The top 20 incidents are re-ordered by the shape and size of their raw curves.

[docs/how-it-works.md](docs/how-it-works.md) has the details.

## Results

Five public recordings with known faults, replayed in time order with the default settings:

| Recording | Fault types | First match is the right type | Repeats matched | New faults called repeats |
| --- | --- | --- | --- | --- |
| GAIA MicroSS, 62 days | 3 | 97% | **88%** of 1,254 | 1% |
| OpenRCA Telecom, 51 days | 5 | 77% | 11% of 44 | 8% |
| OpenRCA Bank, 22 days | 8 | 31% | 2% of 128 | 2% |
| OpenRCA Market 1, 2 days | 15 | 47% | 13% of 53 | 2% |
| OpenRCA Market 2, 2 days | 15 | 38% | 5% of 63 | 3% |

- A repeat is matched when the first match has the right fault type and the score passes the threshold.
- The default settings were chosen on these same recordings. The last test on a system darius had not seen was OpenRCA Telecom, with earlier settings. It matched 6 of 44 repeats.
- 93% of GAIA's repeats are memory faults, which match 92% of the time. Its other two types match 50% and 29%.
- Queries take 79 ms at p99 over two months of history from 10 services (1.1 million windows).

[docs/benchmarks.md](docs/benchmarks.md) has every table and the commands to reproduce them. [docs/findings.md](docs/findings.md) explains what was tried and what did not work.

## Limitations

- **A match is a family, not a root cause.** Two faults that move the metrics the same way look the same to darius.
- **It needs more than CPU and memory.** With only those two, normal spikes score as high as real repeats and most repeats are rejected.
- **It can be too strict.** When its labelled incidents are hard to tell apart, it lets few new faults through as repeats, but it also misses most real ones.
- **Log volume has no cap.** Filter very chatty services before sending their logs.
- **One process, one tenant.** There is no clustering and no isolation between teams.
- **No OpenTelemetry exponential histograms.** Use explicit buckets.

More detail is in [docs/benchmarks.md](docs/benchmarks.md#limitations-in-detail).

## Development

```bash
pip install -e ".[fast,dev,bench]"
pytest
```

The [source layout](docs/how-it-works.md#source-layout) lists what each module does. The project page is [docs/index.html](docs/index.html); run `python scripts/site_build.py` after changing the results it shows.

## License

[AGPL-3.0](LICENSE). If you change darius and let others use it over a network, you must offer them your version's source.
