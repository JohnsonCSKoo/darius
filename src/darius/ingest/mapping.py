"""Map raw metric series (Prometheus or OTLP) onto darius roles.

Rules decide which series feed which role and how:

    gauge       value as-is, aggregated across series (sum | mean | max)
    counter     per-second rate from consecutive cumulative samples, summed across series
    ratio       rate of the series matching `where` / rate of all series of that metric
                (e.g. 5xx responses / all responses -> error_rate)
    histogram   quantile `q` of the bucket deltas since the previous sample, merged
                across series (Prometheus histogram_quantile interpolation)
    hist_rate   requests per second from a histogram's total count
    hist_ratio  like ratio, using the histogram's count

`where` maps a label/attribute to a regex that must match fully. Unmatched series
are ignored. Values are emitted per (service, 10 s step).
"""

from __future__ import annotations

import json
import math
import re
from collections import defaultdict
from dataclasses import dataclass, field

from ..config import ROLES, STEP_S

SERVICE_KEYS = ("service.name", "service", "app", "app_kubernetes_io_name", "job", "container")


@dataclass
class Rule:
    metric: str
    role: str
    type: str = "gauge"
    agg: str = "sum"
    q: float = 0.99
    scale: float = 1.0
    where: dict = field(default_factory=dict)

    def __post_init__(self):
        if self.role not in ROLES:
            raise ValueError(f"unknown role {self.role!r}; expected one of {ROLES}")
        self._where = {k: re.compile(v) for k, v in self.where.items()}

    def matches(self, labels: dict) -> bool:
        return all(rx.fullmatch(str(labels.get(k, ""))) for k, rx in self._where.items())


# OpenTelemetry semantic conventions (OTLP) and common Prometheus client names.
DEFAULT_RULES = [
    # --- OTLP
    {"metric": "http.server.request.duration", "role": "p50", "type": "histogram", "q": 0.5, "scale": 1000},
    {"metric": "http.server.request.duration", "role": "p95", "type": "histogram", "q": 0.95, "scale": 1000},
    {"metric": "http.server.request.duration", "role": "p99", "type": "histogram", "q": 0.99, "scale": 1000},
    {"metric": "http.server.request.duration", "role": "rps", "type": "hist_rate"},
    {"metric": "http.server.request.duration", "role": "error_rate", "type": "hist_ratio",
     "where": {"http.response.status_code": "5.."}},
    {"metric": "process.cpu.utilization", "role": "cpu", "type": "gauge", "agg": "mean"},
    {"metric": "container.cpu.utilization", "role": "cpu", "type": "gauge", "agg": "mean"},
    {"metric": "process.memory.usage", "role": "mem", "type": "gauge"},
    {"metric": "container.memory.usage", "role": "mem", "type": "gauge"},
    {"metric": "jvm.memory.used", "role": "mem", "type": "gauge"},
    {"metric": "db.client.connection.count", "role": "saturation", "type": "gauge", "where": {"state": "used"}},
    # --- Prometheus
    {"metric": "http_server_requests_seconds_bucket", "role": "p50", "type": "histogram", "q": 0.5, "scale": 1000},
    {"metric": "http_server_requests_seconds_bucket", "role": "p95", "type": "histogram", "q": 0.95, "scale": 1000},
    {"metric": "http_server_requests_seconds_bucket", "role": "p99", "type": "histogram", "q": 0.99, "scale": 1000},
    {"metric": "http_request_duration_seconds_bucket", "role": "p50", "type": "histogram", "q": 0.5, "scale": 1000},
    {"metric": "http_request_duration_seconds_bucket", "role": "p95", "type": "histogram", "q": 0.95, "scale": 1000},
    {"metric": "http_request_duration_seconds_bucket", "role": "p99", "type": "histogram", "q": 0.99, "scale": 1000},
    {"metric": "http_server_requests_seconds_count", "role": "rps", "type": "counter"},
    {"metric": "http_requests_total", "role": "rps", "type": "counter"},
    {"metric": "http_server_requests_seconds_count", "role": "error_rate", "type": "ratio", "where": {"status": "5.."}},
    {"metric": "http_requests_total", "role": "error_rate", "type": "ratio", "where": {"code": "5.."}},
    {"metric": "process_cpu_seconds_total", "role": "cpu", "type": "counter"},
    {"metric": "process_resident_memory_bytes", "role": "mem", "type": "gauge"},
    {"metric": "hikaricp_connections_active", "role": "saturation", "type": "gauge"},
]


def load_rules(path: str | None = None) -> tuple[list[Rule], tuple[str, ...]]:
    if path is None:
        return [Rule(**r) for r in DEFAULT_RULES], SERVICE_KEYS
    with open(path) as f:
        cfg = json.load(f)
    keys = tuple(cfg.get("service_label", SERVICE_KEYS))
    rules = [Rule(**r) for r in cfg.get("rules", [])]
    if cfg.get("include_defaults", True):
        rules += [Rule(**r) for r in DEFAULT_RULES]
    return rules, keys


def histogram_quantile(q: float, bounds: list[float], counts: list[float]) -> float | None:
    """Prometheus-style quantile. bounds: upper bounds (last may be +inf); counts:
    per-bucket (not cumulative) counts, len(counts) == len(bounds)."""
    total = sum(counts)
    if total <= 0:
        return None
    rank = q * total
    cum = 0.0
    lower = 0.0
    for b, c in zip(bounds, counts):
        if cum + c >= rank and c > 0:
            if math.isinf(b):
                return lower                    # in the overflow bucket: report its lower bound
            return lower + (b - lower) * (rank - cum) / c
        cum += c
        if not math.isinf(b):
            lower = b
    return lower


def _key(labels: dict, drop=("le",)) -> tuple:
    return tuple(sorted((k, str(v)) for k, v in labels.items() if k not in drop))


class Mapper:
    """Stateful: keeps the previous cumulative sample of every counter/histogram series."""

    def __init__(self, rules: list[Rule] | None = None, service_keys: tuple[str, ...] = SERVICE_KEYS):
        if rules is None:
            rules, service_keys = load_rules()
        self.rules = rules
        self.service_keys = service_keys
        self.by_metric: dict[str, list[Rule]] = defaultdict(list)
        for r in rules:
            self.by_metric[r.metric].append(r)
        self._prev: dict[tuple, tuple[float, object]] = {}
        self._reset_batch()

    def _reset_batch(self):
        # (service, step) -> role -> list of (agg, value) or ratio parts
        self._gauges = defaultdict(lambda: defaultdict(list))
        self._rates = defaultdict(lambda: defaultdict(float))
        self._ratio = defaultdict(lambda: defaultdict(lambda: [0.0, 0.0]))
        self._hist = defaultdict(lambda: defaultdict(dict))         # -> role -> {bound: count}
        self._hist_q: dict[tuple, Rule] = {}

    def service_of(self, labels: dict) -> str | None:
        for k in self.service_keys:
            if labels.get(k):
                return str(labels[k])
        return None

    def wants(self, metric: str) -> bool:
        return metric in self.by_metric

    # ------------------------------------------------------------------ inputs
    def gauge(self, metric: str, labels: dict, ts: float, value: float):
        svc = self.service_of(labels)
        if svc is None or not math.isfinite(value):
            return
        step = int(ts // STEP_S) * STEP_S
        for r in self.by_metric.get(metric, ()):
            if r.type == "gauge" and r.matches(labels):
                self._gauges[(svc, step)][r.role].append((r.agg, value * r.scale))

    def counter(self, metric: str, labels: dict, ts: float, value: float, delta: bool = False):
        """Cumulative counter sample (or a delta over [prev, ts] when delta=True)."""
        svc = self.service_of(labels)
        rules = self.by_metric.get(metric, ())
        if svc is None or not rules:
            return
        key = (metric, _key(labels))
        if delta:
            prev_ts = self._prev.get(key, (ts - STEP_S, None))[0]
            self._prev[key] = (ts, None)
            inc, dt = value, ts - prev_ts
        else:
            prev = self._prev.get(key)
            self._prev[key] = (ts, value)
            if prev is None or value < prev[1] or ts <= prev[0]:
                return                                   # first sample or counter reset
            inc, dt = value - prev[1], ts - prev[0]
        if dt <= 0:
            return
        step = int(ts // STEP_S) * STEP_S
        rate = inc / dt
        for r in rules:
            if r.type == "counter" and r.matches(labels):
                self._rates[(svc, step)][r.role] += rate * r.scale
            elif r.type == "ratio":
                part = self._ratio[(svc, step)][r.role]
                part[1] += rate
                if r.matches(labels):
                    part[0] += rate

    def histogram(self, metric: str, labels: dict, ts: float, bounds: list[float], counts: list[float],
                  delta: bool = False):
        """Explicit-bucket histogram. counts are per bucket (not cumulative-by-le);
        cumulative over time unless delta=True."""
        svc = self.service_of(labels)
        rules = self.by_metric.get(metric, ())
        if svc is None or not rules:
            return
        key = (metric, _key(labels))
        if delta:
            prev_ts = self._prev.get(key, (ts - STEP_S, None))[0]
            self._prev[key] = (ts, None)
            d, dt = list(counts), ts - prev_ts
        else:
            prev = self._prev.get(key)
            self._prev[key] = (ts, list(counts))
            if prev is None or ts <= prev[0] or len(prev[1]) != len(counts) or any(
                    c < p for c, p in zip(counts, prev[1])):
                return
            d, dt = [c - p for c, p in zip(counts, prev[1])], ts - prev[0]
        if dt <= 0:
            return
        step = int(ts // STEP_S) * STEP_S
        total_rate = sum(d) / dt
        for r in rules:
            if r.type == "histogram" and r.matches(labels):
                acc = self._hist[(svc, step)][r.role]
                for b, c in zip(bounds, d):
                    acc[b] = acc.get(b, 0.0) + c
                self._hist_q[(svc, step, r.role)] = r
            elif r.type == "hist_rate" and r.matches(labels):
                self._rates[(svc, step)][r.role] += total_rate * r.scale
            elif r.type == "hist_ratio":
                part = self._ratio[(svc, step)][r.role]
                part[1] += total_rate
                if r.matches(labels):
                    part[0] += total_rate

    def prom_histogram(self, metric: str, labels_by_le: list[tuple[dict, float]], ts: float):
        """Prometheus classic histogram: cumulative-by-le `_bucket` series of one label set."""
        pts = sorted(((float(l.get("le", "inf").replace("+Inf", "inf")), v) for l, v in labels_by_le),
                     key=lambda x: x[0])
        bounds = [b for b, _ in pts]
        cum = [v for _, v in pts]
        per = [cum[0]] + [max(0.0, cum[i] - cum[i - 1]) for i in range(1, len(cum))]
        base = dict(labels_by_le[0][0]); base.pop("le", None)
        self.histogram(metric, base, ts, bounds, per)

    # ------------------------------------------------------------------ output
    def drain(self) -> list[tuple[str, int, dict[str, float]]]:
        """Role values per (service, step) accumulated since the last drain."""
        out: dict[tuple, dict] = defaultdict(dict)
        for k, roles in self._gauges.items():
            for role, vals in roles.items():
                agg = vals[0][0]
                xs = [v for _, v in vals]
                out[k][role] = sum(xs) if agg == "sum" else max(xs) if agg == "max" else sum(xs) / len(xs)
        for k, roles in self._rates.items():
            for role, v in roles.items():
                out[k][role] = v
        for k, roles in self._ratio.items():
            for role, (num, den) in roles.items():
                if den > 0:
                    out[k][role] = num / den
        for k, roles in self._hist.items():
            for role, acc in roles.items():
                r = self._hist_q[(k[0], k[1], role)]
                bounds = sorted(acc)
                v = histogram_quantile(r.q, bounds, [acc[b] for b in bounds])
                if v is not None:
                    out[k][role] = v * r.scale
        self._reset_batch()
        return [(svc, step, vals) for (svc, step), vals in sorted(out.items(), key=lambda kv: kv[0][1])]
