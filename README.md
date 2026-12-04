# darius

![status: pre-alpha](https://img.shields.io/badge/status-pre--alpha-orange)
![python: 3.10+](https://img.shields.io/badge/python-3.10%2B-blue)
[![license: AGPL-3.0](https://img.shields.io/badge/license-AGPL--3.0-blue)](LICENSE)

darius shows the past incidents most similar to a firing alert. It compares the last five minutes of a service's metrics and logs with every incident you have labelled.

```
[FIRING] checkout-api ServiceDegraded
darius  most similar past incidents
  0.49  INC-008  network delay  cart  2026-01-06 11:04 UTC  https://runbooks.example/network_delay  [confident]
  0.47  INC-001  pool exhaustion  cart  2026-01-08 11:57 UTC  https://runbooks.example/pool_exhaustion  [confident]
  0.35  INC-006  cpu hog  cart  2026-01-07 07:27 UTC  https://runbooks.example/cpu_hog  [confident]
  0.19  closest normal history
```

> **Pre-alpha.** It works well on one of the six recordings it was tested on. On the other five it is rarely confident, even when it is right. On the only one it was not tuned on, it also marked 13% of new faults `confident`. Read [Results](#results) and [Limitations](#limitations) before relying on it.

## Features

- Takes metrics and logs from OpenTelemetry, Prometheus or plain JSON, and alerts from Alertmanager.
- Matches across services: an alert on `checkout-api` can match an incident on `cart`.
- Always lists up to three past incidents, one per fault type, with similarity, time, service and link.
- Compares each alert with normal history too, and marks an incident `confident` when it stands out from it. The bar for that comes from your own data. There is no model to train.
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

darius only compares with the incidents you tell it about. Times are Unix seconds:

```bash
curl -X POST http://localhost:8090/v1/incidents \
  -H "Authorization: Bearer $DARIUS_API_TOKEN" -H "Content-Type: application/json" \
  -d '{"id": "INC-42", "service": "cart", "start": 1767697200, "end": 1767698400,
       "title": "network delay", "url": "https://runbooks.example/network_delay"}'
```

Incidents with the same title count as the same fault type, ignoring case and spacing. To group incidents whose titles differ, set `"tags": {"type": "..."}`.

With the server stopped, `darius label` and `darius import-alerts` write to the data directory directly. The import keeps every firing of a recurring alert. An incident can only be matched if darius has telemetry for the time it covers.

### 3. Connect Alertmanager

Point a webhook at `POST /v1/alertmanager`. The response holds the matches, annotations and a ready-made text. Set `DARIUS_SLACK_WEBHOOK` to post that text to Slack.

darius keeps each alert's labels, severity and start time with the incident you later label for it. They are not used for matching yet. They stay in the data directory and in `GET /v1/incidents`, and are never sent to Slack.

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
4. **Rank.** The top 20 incidents are re-ordered by the shape and size of their raw curves.
5. **Mark.** An incident is `confident` when its own score passes a threshold that darius sets from unusual but unlabelled windows in your history. The others are listed too.

[docs/how-it-works.md](docs/how-it-works.md) has the details.

## Results

Six public recordings with known faults, replayed in time order with the default settings:

| Recording | Repeats | First match is the right type | Right type is in the list of three | First match is right and `confident` | New faults marked `confident` |
| --- | --- | --- | --- | --- | --- |
| GAIA MicroSS, 62 days, 3 fault types | 1,254 | 97% | 100% (100%) | **75%** | 2% |
| OpenRCA Telecom, 51 days, 5 types | 44 | 77% | 93% (64%) | 11% | 6% |
| OpenRCA Bank, 22 days, 8 types | 128 | 31% | 69% (66%) | 4% | 3% |
| OpenRCA Market 1, 2 days, 15 types | 53 | 47% | 81% (25%) | 13% | 1% |
| OpenRCA Market 2, 2 days, 15 types | 63 | 38% | 67% (24%) | 2% | 2% |
| **AIOps 2025, not tuned on**, 18 days, 18 types | 360 | 56% | 78% (25%) | 19% | 13% |

- In brackets is the score for always listing the three commonest fault types so far. On Bank, darius's list is not clearly better than that. On GAIA it can't be, because there are only three types.
- 93% of GAIA's repeats are memory faults. Their first match is right and confident 78% of the time. For its other two types it is 41% and 25%.
- The default settings were chosen on the first five recordings. [AIOps 2025](https://doi.org/10.6084/m9.figshare.34723572) is the only one they were not chosen on, so it is the best guide to a new system.
- On AIOps 2025, the list of three holds up, but `confident` does not: 19% of repeats get it on the right match, and 13% of new faults get it too.
- The last column counts the first fault of each type once per run, so a few early alerts weigh a lot. With every fault counted once, AIOps 2025 is 9% and the other five are 2% to 7%.
- Repeats without data when the alert fired are left out everywhere. AIOps 2025 has 22. Counted as misses, its first three scores are 53%, 73% and 18%.
- Queries take 76 ms at p99 over two months of history from 10 services (1.1 million windows).

[docs/benchmarks.md](docs/benchmarks.md) has every table and the commands to reproduce them. [docs/findings.md](docs/findings.md) explains what was tried and what did not work.

## Limitations

- **It cannot tell you that a fault is new.** Never-seen fault types often look like a known one, and can be marked `confident`. No result here solves that. Read the list as "similar", not as "the same".
- **A match is a family, not a root cause.** Two faults that move the metrics the same way look the same to darius.
- **It needs more than CPU and memory.** With only those two, normal spikes score as high as real repeats, so most repeats are not marked `confident`.
- **It can be too strict.** When its labelled incidents are hard to tell apart, it marks few new faults `confident`, but few real repeats either.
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
