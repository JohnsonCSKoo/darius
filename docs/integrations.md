# Integrations

darius accepts telemetry four ways. All of them end up in the same per-service, per-role 10 s steps.

| Source | Endpoint | Notes |
| --- | --- | --- |
| OpenTelemetry Collector | `POST /otlp/v1/metrics`, `POST /otlp/v1/logs` | OTLP/HTTP. JSON always works; protobuf needs `pip install opentelemetry-proto` |
| Prometheus | `POST /api/v1/write` | remote_write (snappy + protobuf). `pip install cramjam` speeds up snappy; a pure-Python decoder is the fallback |
| Prometheus HTTP API | `darius serve --prometheus prom.json` | polls one PromQL query per role every 10 s |
| Anything else | `POST /v1/ingest` | `{"service", "samples": [{"ts", "values": {role: value}}], "lines": [{"ts", "line"}]}` |

Alerts come in through `POST /v1/alertmanager`. The service is read from the `service`, `app`, `job` or `container` label, in that order.

## Auth

Set `DARIUS_API_TOKEN` (or `create_app(token=...)`). Every endpoint except `/healthz` then requires `Authorization: Bearer <token>`.

## How metrics become roles

darius works on eight roles: `cpu mem rps p50 p95 p99 error_rate saturation`. Rules map metric names to roles.

| Rule type | Meaning |
| --- | --- |
| `gauge` | Value as-is, aggregated across series (`agg`: `sum`, `mean` or `max`) |
| `counter` | Per-second rate between consecutive cumulative samples, summed across series. Counter resets are skipped |
| `ratio` | Rate of series matching `where` ÷ rate of all series of that metric (e.g. 5xx / all → `error_rate`) |
| `histogram` | Quantile `q` of the bucket increase since the previous sample, merged across series. Interpolates like `histogram_quantile` |
| `hist_rate` | Requests per second from a histogram's count |
| `hist_ratio` | Like `ratio`, using a histogram's count |

`scale` multiplies the value; the defaults use 1000 to turn seconds into milliseconds. `where` maps a label or attribute to a regex that must match fully.

Built-in defaults cover the OpenTelemetry semantic conventions and common Prometheus client metrics:

| Source | Metrics |
| --- | --- |
| OpenTelemetry | `http.server.request.duration`, `process.cpu.utilization`, `process.memory.usage`, `container.*`, `jvm.memory.used`, `db.client.connection.count` |
| Prometheus clients | `http_request_duration_seconds_bucket`, `http_server_requests_seconds_*`, `http_requests_total`, `process_cpu_seconds_total`, `process_resident_memory_bytes`, `hikaricp_connections_active` |

Point `DARIUS_MAPPING` at a JSON file to add your own rules (see [examples/mapping.json](../examples/mapping.json)). Your rules are applied in addition to the defaults unless the file sets `"include_defaults": false`.

The service name comes from the first label or attribute present among: `service.name`, `service`, `app`, `app_kubernetes_io_name`, `job`, `container`. Override the list with `"service_label"`.

## Examples

- [examples/otel-collector.yaml](../examples/otel-collector.yaml): Collector exporting metrics and logs to darius.
- [examples/prometheus.yml](../examples/prometheus.yml): remote_write to darius, plus the Alertmanager webhook.
- [examples/mapping.json](../examples/mapping.json): custom role rules.

## Limitations

- A step's value is the mean of what arrived for it. If one role's series for the same step are split across two requests (e.g. half the pods in each remote_write batch), a `sum` gauge is averaged instead of summed. Prometheus normally sends one scrape's samples together.
- Exponential histograms (OTLP) are not mapped yet; use explicit-bucket histograms.
- Counter and histogram state lives in memory, so the first sample of each series after a restart is used only as a reference point.
