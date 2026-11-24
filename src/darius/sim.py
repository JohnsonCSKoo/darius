"""Synthetic microservice fleet with fault injection, used by the benchmark and demo.

Every service gets diurnal + weekly load, correlated CPU/latency/saturation, AR(1)
noise and a log stream. Ten fault types are injected repeatedly at random times on
random services, each occurrence with random magnitude, duration, hostnames, IPs,
dependency names and (30% of the time) reworded log messages. Benign look-alikes
(deploys, traffic surges, a nightly batch job) are injected but never labelled.
"""

from __future__ import annotations

import datetime as dt
import random
import uuid
from dataclasses import dataclass, field

import numpy as np

from .config import N_ROLES, ROLES, STEP_S

R = {r: i for i, r in enumerate(ROLES)}
STEPS_PER_MIN = 60 // STEP_S
STEPS_PER_DAY = 86_400 // STEP_S

SERVICES = ["checkout-api", "cart", "payments", "search", "catalog",
            "auth", "shipping", "recommend", "inventory", "gateway"]
DEPS = ["redis-main", "redis-sessions", "pg-orders", "pg-users", "kafka-events", "elastic-search",
        "inventory-svc", "pricing-svc", "auth-svc", "s3-assets"]
RESOURCES = ["items", "orders", "users", "carts", "products", "sessions"]

FAULT_TYPES = ["pool_exhaustion", "memory_leak", "cpu_hog", "network_delay", "packet_loss",
               "bad_deploy", "disk_full", "cache_stampede", "dependency_down", "gc_storm"]


@dataclass
class Dataset:
    ts0: int
    days: int
    services: list[str]
    metrics: dict[str, np.ndarray]                    # svc -> (T, R) float32
    logs: dict[str, list[tuple[int, str]]]            # svc -> [(step, line)]
    incidents: list[dict] = field(default_factory=list)
    confounders: list[dict] = field(default_factory=list)

    @property
    def steps(self) -> int:
        return self.days * STEPS_PER_DAY

    def step_ts(self, step: int) -> int:
        return self.ts0 + step * STEP_S


# ---------------------------------------------------------------------------- helpers

def _ar1_fast(rng, n, phi=0.95):
    """AR(1) noise with unit stationary variance (FFT-filtered white noise)."""
    e = rng.standard_normal(n)
    k = np.arange(min(n, 400))
    kernel = phi ** k
    out = np.convolve(e, kernel)[:n]
    return out * np.sqrt(1 - phi ** 2)


def _ip(r):
    return f"10.{r.randint(0, 255)}.{r.randint(0, 255)}.{r.randint(1, 254)}"


def _host(r):
    return f"{r.choice(['web', 'pod', 'worker', 'node'])}-{r.randint(1, 60)}"


def _pod(r, svc):
    return f"{svc}-{r.randrange(16**8):08x}-{''.join(r.choice('abcdefghjkmnpqrstvwxz2345679') for _ in range(5))}"


def _normal_line(r, svc):
    c = r.random()
    if c < 0.35:
        return f"GET /api/v1/{r.choice(RESOURCES)}/{r.randint(1, 99999)} 200 {r.randint(2, 400)}ms host={_host(r)}"
    if c < 0.55:
        return f"POST /api/v1/{r.choice(RESOURCES)} 201 {r.randint(5, 600)}ms host={_host(r)}"
    if c < 0.7:
        return f"cache hit ratio {r.randint(80, 99)}% for {r.choice(RESOURCES)}"
    if c < 0.82:
        return f"health check ok from {_ip(r)}"
    if c < 0.92:
        return f"flushed {r.randint(100, 5000)} metrics to collector"
    if c < 0.995:
        return f"user {uuid.UUID(int=r.getrandbits(128))} session refreshed"
    return f"WARN slow query {r.randint(500, 3000)}ms on table {r.choice(RESOURCES)}"


# Each fault: (variant A lines, variant B lines). Lines are format strings filled per emission.
FAULT_LOGS = {
    "pool_exhaustion": (["Timeout waiting for connection from pool {dep} after {ms} ms",
                         "Connection pool {dep} exhausted: active={n} idle=0 waiting={n}"],
                        ["Unable to acquire JDBC Connection from {dep} within {ms}ms"]),
    "memory_leak": (["GC overhead high: {pct}% time in GC on {host}",
                     "Container {pod} OOMKilled (exit code 137)"],
                    ["java.lang.OutOfMemoryError: Java heap space in thread worker-{n}"]),
    "cpu_hog": (["CPU throttling: container {pod} throttled {pct}% of periods",
                 "Slow request /api/v1/{res} took {ms}ms"],
                ["Throttled CPU time {ms}ms in cgroup {pod}"]),
    "network_delay": (["Upstream {dep} responded in {ms}ms (slow)"],
                      ["Slow response from dependency {dep}: {ms}ms"]),
    "packet_loss": (["Connection reset by peer {ip}:{port}",
                     "Retrying call to {dep} (attempt {n}/3)"],
                    ["Socket read error from {ip}: ECONNRESET"]),
    "bad_deploy": (["NullPointerException at com.shop.{cls}.handle(line {n})",
                    "Unhandled exception processing request {uuid}"],
                   ["TypeError: Cannot read properties of undefined (reading 'items') at handler.js:{n}"]),
    "disk_full": (["No space left on device writing /var/data/{res}/{n}.log",
                   "Failed to flush WAL segment {n}"],
                  ["write /var/data/{res}: ENOSPC"]),
    "cache_stampede": (["Cache miss storm: {n} misses/s for prefix {res}:",
                        "Recomputing cache entry {res}:{n}"],
                       ["Cache stampede detected on key {res}:{n}"]),
    "dependency_down": (["Circuit breaker OPEN for {dep}",
                         "Fallback served for /api/v1/{res}"],
                        ["{dep} unavailable: 503 Service Unavailable"]),
    "gc_storm": (["GC pause {ms}ms (G1 Evacuation Pause)",
                  "Allocation failure in young generation"],
                 ["Stop-the-world pause of {ms}ms"]),
}

CLASSES = ["CartService", "OrderMapper", "PriceCalculator", "SessionStore", "PaymentClient"]


def _fill(r, tmpl, svc, ctx):
    return tmpl.format(dep=ctx["dep"], ms=r.randint(800, 30000), n=r.randint(1, 500), pct=r.randint(40, 99),
                       host=ctx["host"], pod=ctx["pod"], res=r.choice(RESOURCES), ip=ctx["ip"],
                       port=r.choice([5432, 6379, 9092, 443]), cls=ctx["cls"],
                       uuid=uuid.UUID(int=r.getrandbits(128)))


# ---------------------------------------------------------------------------- generator

def simulate(days: int = 14, n_services: int = 10, per_type: int = 10, seed: int = 42,
             log_rate: float = 1.5, start: str = "2026-01-05") -> Dataset:
    rng = np.random.default_rng(seed)
    r = random.Random(seed)
    ts0 = int(dt.datetime.fromisoformat(start).replace(tzinfo=dt.timezone.utc).timestamp())
    T = days * STEPS_PER_DAY
    t = np.arange(T)
    tod = (t % STEPS_PER_DAY) / STEPS_PER_DAY
    dow = ((t // STEPS_PER_DAY) + dt.date.fromisoformat(start).weekday()) % 7
    services = SERVICES[:n_services]
    ds = Dataset(ts0=ts0, days=days, services=services, metrics={}, logs={})

    profiles = {}
    for svc in services:
        base_rps = rng.uniform(50, 2000)
        amp = rng.uniform(0.3, 0.6)
        weekend = rng.uniform(0.55, 0.85)
        load = base_rps * (1 + amp * np.sin(2 * np.pi * (tod - 0.3))) * np.where(dow >= 5, weekend, 1.0)
        load *= 1 + 0.04 * _ar1_fast(rng, T)
        peak = load.max()
        lat = rng.uniform(15, 80)
        u = load / peak
        m = np.zeros((T, N_ROLES))
        m[:, R["rps"]] = load
        m[:, R["cpu"]] = 0.12 + 0.55 * u + 0.02 * _ar1_fast(rng, T, 0.9)
        m[:, R["mem"]] = rng.uniform(0.35, 0.6) + 0.02 * np.sin(2 * np.pi * t / 360) + 0.004 * _ar1_fast(rng, T, 0.99)
        m[:, R["p50"]] = lat * (1 + 0.3 * u ** 2) * (1 + 0.04 * _ar1_fast(rng, T, 0.8))
        m[:, R["p95"]] = m[:, R["p50"]] * 2.2 * (1 + 0.06 * _ar1_fast(rng, T, 0.7))
        m[:, R["p99"]] = m[:, R["p50"]] * 4.0 * (1 + 0.12 * np.abs(rng.standard_normal(T)))
        m[:, R["error_rate"]] = rng.uniform(0.001, 0.004) * (1 + 0.5 * np.abs(rng.standard_normal(T)))
        m[:, R["saturation"]] = 0.15 + 0.4 * u + 0.02 * _ar1_fast(rng, T, 0.9)
        # nightly batch job at 02:00 for 20 min: seasonal, the baseline should absorb it
        batch = (tod >= 2 / 24) & (tod < 2 / 24 + 20 / 1440)
        m[batch, R["cpu"]] += 0.2
        m[batch, R["saturation"]] += 0.2
        ds.metrics[svc] = m
        profiles[svc] = {"lat": lat}

    busy: dict[str, list[tuple[int, int]]] = {s: [] for s in services}

    def free(svc, s, e, gap=2 * 360):
        return all(e + gap < a or s > b + gap for a, b in busy[svc])

    # ---------------------------------------------------------------- faults
    events = []   # (svc, start_step, end_step, kind, label, ctx)
    occ = 0
    for ftype in FAULT_TYPES:
        for k in range(per_type):
            for _ in range(1000):
                svc = r.choice(services)
                if ftype == "cache_stampede":
                    dur = r.randint(8, 15)
                elif ftype == "memory_leak":
                    dur = r.randint(40, 90)
                else:
                    dur = r.randint(15, 45)
                d = dur * STEPS_PER_MIN
                s = r.randint(STEPS_PER_DAY, T - d - 360)
                if free(svc, s, s + d):
                    break
            busy[svc].append((s, s + d))
            occ += 1
            mag = r.uniform(0.6, 1.6)
            ctx = {"dep": r.choice(DEPS), "host": _host(r), "pod": _pod(r, svc), "ip": _ip(r),
                   "cls": r.choice(CLASSES), "variant": "B" if r.random() < 0.3 else "A", "mag": mag}
            delay = int(min(r.uniform(3, 8) * STEPS_PER_MIN, 0.6 * d))
            events.append((svc, s, s + d, ftype, True, ctx))
            ds.incidents.append({"id": f"INC-{occ:03d}", "service": svc, "type": ftype,
                                 "start": ds.step_ts(s), "end": ds.step_ts(s + d),
                                 "alert_ts": ds.step_ts(s + delay), "variant": ctx["variant"],
                                 "magnitude": round(mag, 3)})

    # ---------------------------------------------------------------- confounders
    for svc in services:
        for day in range(1, days):
            if r.random() < 0.6:     # benign deploy
                s = day * STEPS_PER_DAY + r.randint(8 * 360, 20 * 360)
                if free(svc, s, s + 30, gap=360):
                    busy[svc].append((s, s + 30))
                    events.append((svc, s, s + 30, "deploy", False, {"host": _host(r), "pod": _pod(r, svc)}))
                    ds.confounders.append({"service": svc, "kind": "deploy", "ts": ds.step_ts(s + 18)})
            if r.random() < 0.3:     # traffic surge
                d = r.randint(30, 60) * STEPS_PER_MIN
                s = day * STEPS_PER_DAY + r.randint(9 * 360, 18 * 360)
                if free(svc, s, s + d, gap=360):
                    busy[svc].append((s, s + d))
                    events.append((svc, s, s + d, "surge", False, {"mult": r.uniform(1.4, 1.9)}))
                    ds.confounders.append({"service": svc, "kind": "surge", "ts": ds.step_ts(s + 10 * STEPS_PER_MIN)})
        for _ in range(4):           # random quiet moments
            for _ in range(100):
                s = r.randint(STEPS_PER_DAY, T - 400)
                if free(svc, s - 60, s + 60, gap=360):
                    ds.confounders.append({"service": svc, "kind": "quiet", "ts": ds.step_ts(s)})
                    break

    # ---------------------------------------------------------------- apply + logs
    log_extra: dict[str, list[tuple[int, str]]] = {s: [] for s in services}
    for svc, s, e, kind, labelled, ctx in events:
        _apply(kind, ds.metrics[svc], s, e, ctx, rng, profiles[svc])
        log_extra[svc].extend(_event_logs(kind, svc, s, e, ctx, r, rng))

    for svc in services:
        m = ds.metrics[svc]
        m[:, R["error_rate"]] = np.clip(m[:, R["error_rate"]], 0, 1)
        m[:, R["saturation"]] = np.clip(m[:, R["saturation"]], 0, 1)
        m[:, R["cpu"]] = np.clip(m[:, R["cpu"]], 0, 1)
        m[:, R["mem"]] = np.clip(m[:, R["mem"]], 0, 1)
        ds.metrics[svc] = m.astype(np.float32)
        counts = rng.poisson(log_rate, T)
        lines = [(int(st), _normal_line(r, svc)) for st in np.repeat(t, counts)]
        lines.extend(log_extra[svc])
        lines.sort(key=lambda x: x[0])
        ds.logs[svc] = lines
    return ds


def _env(n, rise=0.3, fall=0.0):
    x = np.linspace(0, 1, n)
    up = np.clip(x / max(rise, 1e-6), 0, 1)
    down = np.clip((1 - x) / fall, 0, 1) if fall > 0 else 1.0
    return up * down


def _apply(kind, m, s, e, ctx, rng, prof):
    n = e - s
    sl = slice(s, e)
    mag = ctx.get("mag", 1.0)
    if kind == "pool_exhaustion":
        v = _env(n, 0.4)
        m[sl, R["saturation"]] += 0.7 * v * mag
        m[sl, R["p99"]] *= 1 + 6 * v * mag
        m[sl, R["p95"]] *= 1 + 2.5 * v * mag
        m[sl, R["p50"]] *= 1 + 0.8 * v * mag
        m[sl, R["error_rate"]] += 0.04 * mag * np.clip(v - 0.5, 0, None) * 2
        m[sl, R["rps"]] *= 1 - 0.1 * v
    elif kind == "memory_leak":
        x = np.linspace(0, 1, n)
        m[sl, R["mem"]] += 0.4 * mag * x
        late = np.clip((x - 0.8) / 0.2, 0, 1)
        m[sl, R["cpu"]] += 0.3 * late
        m[sl, R["p99"]] *= 1 + 2 * late * mag
        end = slice(max(s, e - 6), e)
        m[end, R["error_rate"]] += 0.1 * mag
        m[end, R["rps"]] *= 0.6
    elif kind == "cpu_hog":
        v = _env(n, 0.05)
        m[sl, R["cpu"]] = np.maximum(m[sl, R["cpu"]], 0.9 * v + m[sl, R["cpu"]] * (1 - v))
        m[sl, R["p50"]] *= 1 + 1.2 * v * mag
        m[sl, R["p95"]] *= 1 + 1.5 * v * mag
        m[sl, R["p99"]] *= 1 + 2.0 * v * mag
    elif kind == "network_delay":
        v = _env(n, 0.1)
        m[sl, R["p50"]] += 80 * v * mag
        m[sl, R["p95"]] += 150 * v * mag
        m[sl, R["p99"]] += 300 * v * mag
        m[sl, R["cpu"]] *= 1 - 0.15 * v
        m[sl, R["saturation"]] += 0.2 * v * mag
    elif kind == "packet_loss":
        burst = (rng.random(n) < 0.3).astype(float)
        m[sl, R["error_rate"]] += 0.05 * mag * burst
        m[sl, R["p99"]] *= 1 + 3 * burst * mag
    elif kind == "bad_deploy":
        k = min(n, 12)
        m[s:s + k, R["cpu"]] += 0.4
        m[s + k:e, R["error_rate"]] += rng.uniform(0.08, 0.25) * mag
        m[sl, R["p50"]] *= 0.9
    elif kind == "disk_full":
        v = _env(n, 0.5)
        m[sl, R["error_rate"]] += 0.06 * v * mag
        m[sl, R["p99"]] *= 1 + 1.5 * v
    elif kind == "cache_stampede":
        x = np.linspace(0, 1, n)
        v = np.sin(np.pi * x)
        m[sl, R["rps"]] *= 1 + 1.5 * mag * v
        m[sl, R["cpu"]] += 0.35 * v
        m[sl, R["p99"]] *= 1 + 3 * v
        m[sl, R["saturation"]] += 0.4 * v
    elif kind == "dependency_down":
        v = _env(n, 0.02)
        m[sl, R["error_rate"]] += rng.uniform(0.3, 0.6) * mag * v
        m[sl, R["p50"]] *= 1 - 0.6 * v
        m[sl, R["p95"]] *= 1 - 0.5 * v
        m[sl, R["cpu"]] *= 1 - 0.3 * v
    elif kind == "gc_storm":
        saw = (np.arange(n) % 6) / 5.0
        v = _env(n, 0.1)
        m[sl, R["cpu"]] += 0.35 * mag * saw * v
        m[sl, R["p99"]] *= 1 + 4 * mag * (saw > 0.8) * v
        m[sl, R["mem"]] += 0.05 * np.sin(np.arange(n) / 3.0) * v
    elif kind == "deploy":
        m[s:s + 18, R["cpu"]] += 0.3
        m[s + 6:s + 18, R["p99"]] *= 1.5
        m[s:s + 6, R["rps"]] *= 0.9
    elif kind == "surge":
        v = _env(n, 0.2, 0.2)
        mult = ctx["mult"]
        m[sl, R["rps"]] *= 1 + (mult - 1) * v
        m[sl, R["cpu"]] += 0.25 * (mult - 1) * v
        m[sl, R["saturation"]] += 0.2 * (mult - 1) * v
        m[sl, R["p99"]] *= 1 + 0.3 * (mult - 1) * v


def _event_logs(kind, svc, s, e, ctx, r, rng):
    out = []
    if kind == "deploy":
        out.append((s, f"Starting {svc} version 2.{r.randint(0, 40)}.{r.randint(0, 9)}"))
        out.append((s + 1, f"Shutting down worker {ctx['host']}"))
        out.append((s + 6, f"Readiness probe passed for {ctx['pod']}"))
        return out
    if kind == "surge":
        return out
    a, b = FAULT_LOGS[kind]
    tmpls = b if ctx["variant"] == "B" else a
    if kind == "bad_deploy":
        out.append((s, f"Starting {svc} version 2.{r.randint(0, 40)}.{r.randint(0, 9)}"))
    n = e - s
    counts = rng.poisson(1.5 * ctx["mag"], n)
    for st in range(s, e):
        if kind == "memory_leak" and (st - s) / n < 0.6:
            continue
        for _ in range(counts[st - s]):
            out.append((st, _fill(r, r.choice(tmpls), svc, ctx)))
    return out
