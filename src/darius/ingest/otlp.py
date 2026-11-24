"""OTLP/HTTP receiver payloads (metrics and logs).

JSON encoding is parsed directly. Protobuf encoding needs the optional
`opentelemetry-proto` package and is converted to the same dict shape.
"""

from __future__ import annotations

from collections import defaultdict

from .mapping import Mapper

_CUMULATIVE = {2, "2", "AGGREGATION_TEMPORALITY_CUMULATIVE"}
_DELTA = {1, "1", "AGGREGATION_TEMPORALITY_DELTA"}


def _any(v: dict):
    for k in ("stringValue", "intValue", "doubleValue", "boolValue"):
        if k in v:
            x = v[k]
            return int(x) if k == "intValue" else x
    if "arrayValue" in v or "kvlistValue" in v:
        return str(v)
    return None


def _attrs(lst) -> dict:
    return {a["key"]: _any(a.get("value", {})) for a in (lst or [])}


def _num(dp: dict) -> float | None:
    if "asDouble" in dp:
        return float(dp["asDouble"])
    if "asInt" in dp:
        return float(int(dp["asInt"]))
    return None


def _ts(dp: dict) -> float:
    return int(dp.get("timeUnixNano", 0)) / 1e9


def feed_metrics(payload: dict, mapper: Mapper) -> int:
    """Feed an ExportMetricsServiceRequest (dict form) into the mapper. Returns data points used."""
    used = 0
    for rm in payload.get("resourceMetrics", []):
        res = _attrs(rm.get("resource", {}).get("attributes"))
        for sm in rm.get("scopeMetrics", rm.get("instrumentationLibraryMetrics", [])):
            for m in sm.get("metrics", []):
                name = m.get("name", "")
                if not mapper.wants(name):
                    continue
                if "gauge" in m:
                    for dp in m["gauge"].get("dataPoints", []):
                        v = _num(dp)
                        if v is not None:
                            mapper.gauge(name, {**res, **_attrs(dp.get("attributes"))}, _ts(dp), v); used += 1
                elif "sum" in m:
                    s = m["sum"]
                    temporality = s.get("aggregationTemporality")
                    monotonic = s.get("isMonotonic", False)
                    for dp in s.get("dataPoints", []):
                        v = _num(dp)
                        if v is None:
                            continue
                        labels = {**res, **_attrs(dp.get("attributes"))}
                        if monotonic:
                            mapper.counter(name, labels, _ts(dp), v, delta=temporality in _DELTA)
                        else:
                            mapper.gauge(name, labels, _ts(dp), v)
                        used += 1
                elif "histogram" in m:
                    h = m["histogram"]
                    delta = h.get("aggregationTemporality") in _DELTA
                    for dp in h.get("dataPoints", []):
                        bounds = [float(b) for b in dp.get("explicitBounds", [])] + [float("inf")]
                        counts = [float(int(c)) for c in dp.get("bucketCounts", [])]
                        if len(counts) != len(bounds):
                            continue
                        mapper.histogram(name, {**res, **_attrs(dp.get("attributes"))}, _ts(dp), bounds, counts, delta)
                        used += 1
    return used


def logs_by_service(payload: dict, service_keys=("service.name", "service", "app", "job")) -> dict[str, list[tuple[int, str]]]:
    """ExportLogsServiceRequest (dict form) -> {service: [(ts seconds, line)]}."""
    out: dict[str, list[tuple[int, str]]] = defaultdict(list)
    for rl in payload.get("resourceLogs", []):
        res = _attrs(rl.get("resource", {}).get("attributes"))
        for sl in rl.get("scopeLogs", rl.get("instrumentationLibraryLogs", [])):
            for rec in sl.get("logRecords", []):
                attrs = {**res, **_attrs(rec.get("attributes"))}
                svc = next((str(attrs[k]) for k in service_keys if attrs.get(k)), None)
                body = _any(rec.get("body", {}))
                if svc is None or body is None:
                    continue
                t = int(rec.get("timeUnixNano") or rec.get("observedTimeUnixNano") or 0) // 1_000_000_000
                out[svc].append((t, str(body)))
    return out


def decode_protobuf(kind: str, body: bytes) -> dict:
    """kind: "metrics" | "logs". Requires `pip install opentelemetry-proto`."""
    try:
        from google.protobuf.json_format import MessageToDict
        if kind == "metrics":
            from opentelemetry.proto.collector.metrics.v1.metrics_service_pb2 import ExportMetricsServiceRequest as Req
        else:
            from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import ExportLogsServiceRequest as Req
    except ImportError as e:      # pragma: no cover - optional dependency
        raise RuntimeError("OTLP protobuf needs `pip install opentelemetry-proto`; or export OTLP/HTTP JSON") from e
    msg = Req()
    msg.ParseFromString(body)
    return MessageToDict(msg)
