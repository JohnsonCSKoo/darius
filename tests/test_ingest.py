import math

from fastapi.testclient import TestClient

from darius.ingest.mapping import Mapper, histogram_quantile
from darius.ingest.remote_write import (_snappy_py, decode_write_request, encode_write_request,
                                        snappy_compress_literal)
from darius.server import create_app

T0 = 1_767_571_200


def test_histogram_quantile_matches_prometheus_interpolation():
    # 100 observations: 50 in (0, 0.1], 40 in (0.1, 0.5], 10 in (0.5, +inf)
    bounds = [0.1, 0.5, math.inf]
    counts = [50, 40, 10]
    assert abs(histogram_quantile(0.5, bounds, counts) - 0.1) < 1e-9
    assert abs(histogram_quantile(0.7, bounds, counts) - 0.3) < 1e-9     # halfway through (0.1, 0.5]
    assert histogram_quantile(0.99, bounds, counts) == 0.5          # overflow bucket -> its lower bound


def test_mapper_counter_rate_and_error_ratio():
    m = Mapper()
    lab = {"service": "api", "__name__": "http_requests_total"}
    for ts, ok, err in ((T0, 100, 0), (T0 + 10, 200, 10)):
        m.counter("http_requests_total", {**lab, "code": "200"}, ts, ok)
        m.counter("http_requests_total", {**lab, "code": "500"}, ts, err)
    rows = m.drain()
    (svc, step, vals), = rows
    assert svc == "api" and step == T0 + 10
    assert abs(vals["rps"] - 11.0) < 1e-9
    assert abs(vals["error_rate"] - 1 / 11) < 1e-9


def test_snappy_decoders():
    raw = b"hello darius " * 500
    assert _snappy_py(snappy_compress_literal(raw)) == raw
    # literal "abc" followed by a 1-byte-offset copy (offset 3, length 6)
    block = bytes([9, (3 - 1) << 2]) + b"abc" + bytes([((6 - 4) << 2) | 1, 3])
    assert _snappy_py(block) == b"abcabcabc"


def test_write_request_roundtrip():
    series = [({"__name__": "up", "job": "api"}, [(1.0, 1000), (0.5, 2000)])]
    assert decode_write_request(encode_write_request(series)) == series


def _remote_write_body(ts, cpu_seconds, reqs, errs, buckets):
    series = [({"__name__": "process_cpu_seconds_total", "service": "api"}, [(cpu_seconds, ts * 1000)]),
              ({"__name__": "process_resident_memory_bytes", "service": "api"}, [(5e8, ts * 1000)]),
              ({"__name__": "http_requests_total", "service": "api", "code": "200"}, [(reqs, ts * 1000)]),
              ({"__name__": "http_requests_total", "service": "api", "code": "500"}, [(errs, ts * 1000)])]
    for le, v in buckets.items():
        series.append(({"__name__": "http_request_duration_seconds_bucket", "service": "api", "le": le},
                       [(v, ts * 1000)]))
    return snappy_compress_literal(encode_write_request(series))


def test_remote_write_endpoint_feeds_engine(tmp_path):
    app = create_app(str(tmp_path))
    with TestClient(app) as client:
        for i in range(12):
            n = 100.0 * i
            body = _remote_write_body(T0 + 10 * i, 0.5 * i, n, 0.02 * n,
                                      {"0.05": 0.5 * n, "0.2": 0.9 * n, "1": 0.99 * n, "+Inf": n})
            r = client.post("/api/v1/write", content=body,
                            headers={"Content-Encoding": "snappy", "Content-Type": "application/x-protobuf"})
            assert r.status_code == 200, r.text
        assert r.json()["service_steps"] == 1
        st = app.state.engine.state["api"]
        assert len(st.z) > 5                         # steps were closed into z-scores
        assert st.late_dropped == 0


def _otlp_metrics(ts, count, buckets):
    return {"resourceMetrics": [{
        "resource": {"attributes": [{"key": "service.name", "value": {"stringValue": "cart"}}]},
        "scopeMetrics": [{"metrics": [
            {"name": "http.server.request.duration", "histogram": {
                "aggregationTemporality": 2,
                "dataPoints": [{"timeUnixNano": str(ts * 10**9), "count": str(count),
                                "explicitBounds": [0.05, 0.2, 1.0], "bucketCounts": [str(b) for b in buckets],
                                "attributes": [{"key": "http.response.status_code", "value": {"intValue": "200"}}]}]}},
            {"name": "process.cpu.utilization", "gauge": {
                "dataPoints": [{"timeUnixNano": str(ts * 10**9), "asDouble": 0.4}]}},
        ]}]}]}


def test_otlp_json_metrics_and_logs(tmp_path):
    app = create_app(str(tmp_path))
    with TestClient(app) as client:
        r1 = client.post("/otlp/v1/metrics", json=_otlp_metrics(T0, 100, [50, 40, 9, 1]))
        r2 = client.post("/otlp/v1/metrics", json=_otlp_metrics(T0 + 10, 300, [150, 120, 27, 3]))
        assert r1.status_code == r2.status_code == 200
        assert r2.json()["darius"]["service_steps"] == 1
        mapper_out = app.state.mapper   # state carried between requests
        assert mapper_out._prev
        logs = {"resourceLogs": [{"resource": {"attributes": [{"key": "service.name", "value": {"stringValue": "cart"}}]},
                                  "scopeLogs": [{"logRecords": [
                                      {"timeUnixNano": str((T0 + 12) * 10**9), "body": {"stringValue": "Circuit breaker OPEN for pg-orders"}},
                                      {"timeUnixNano": str((T0 + 13) * 10**9), "body": {"stringValue": "Circuit breaker OPEN for redis-main"}}]}]}]}
        r3 = client.post("/otlp/v1/logs", json=logs)
        assert r3.json()["darius"]["lines"] == 2
        assert len(app.state.engine.templater.miner.drain.clusters) == 1


def test_bearer_token_auth(tmp_path):
    app = create_app(str(tmp_path), token="s3cret")
    with TestClient(app) as client:
        assert client.get("/healthz").status_code == 200
        assert client.get("/v1/stats").status_code == 401
        assert client.get("/v1/stats", headers={"Authorization": "Bearer wrong"}).status_code == 401
        assert client.get("/v1/stats", headers={"Authorization": "Bearer s3cret"}).status_code == 200


def test_example_mapping_loads():
    from pathlib import Path
    from darius.ingest.mapping import load_rules
    rules, keys = load_rules(str(Path(__file__).parent.parent / "examples" / "mapping.json"))
    assert keys[0] == "service.name"
    assert any(r.metric == "grpc_server_handled_total" and r.type == "ratio" for r in rules)
    assert len(rules) > 20                     # defaults included


def test_otlp_protobuf_and_cramjam_snappy(tmp_path):
    import pytest
    pb = pytest.importorskip("opentelemetry.proto.collector.metrics.v1.metrics_service_pb2")
    pytest.importorskip("cramjam")
    import cramjam
    from google.protobuf.json_format import ParseDict
    from darius.ingest.remote_write import snappy_decompress
    raw = b"remote write payload " * 300
    assert snappy_decompress(bytes(cramjam.snappy.compress_raw(raw))) == raw
    msg = ParseDict(_otlp_metrics(T0, 100, [50, 40, 9, 1]), pb.ExportMetricsServiceRequest())
    app = create_app(str(tmp_path))
    with TestClient(app) as client:
        r = client.post("/otlp/v1/metrics", content=msg.SerializeToString(),
                        headers={"Content-Type": "application/x-protobuf"})
        assert r.status_code == 200 and r.json()["darius"]["points_used"] == 2
